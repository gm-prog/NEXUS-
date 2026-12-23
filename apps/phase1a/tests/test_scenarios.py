from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, Self

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk._logs.export import InMemoryLogExporter, LogExporter
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from psycopg import OperationalError
from psycopg_pool import PoolClosed, PoolTimeout

from phase1a_demo.app import create_app
from phase1a_demo.query_plan import INDEX_PLAN, OTHER_PLAN, SEQUENTIAL_PLAN, classify_plan
from phase1a_demo.telemetry import Telemetry


class FailingLogExporter(LogExporter):
    """Exporter that always fails, like an unreachable Collector endpoint."""

    def export(self, batch: Any) -> None:
        msg = "collector unavailable"
        raise RuntimeError(msg)

    def shutdown(self) -> None:
        return None


class ServiceRouter(httpx.AsyncBaseTransport):
    def __init__(self, apps: dict[str, FastAPI]) -> None:
        self.apps = apps
        self.calls: list[tuple[str, str, str, dict[str, str]]] = []
        self.overrides: dict[tuple[str, str], int] = {}
        self.failures: set[tuple[str, str]] = set()
        self.timeouts: dict[tuple[str, str], float] = {}
        self.response_bodies: dict[tuple[str, str], bytes] = {}
        self.gates: dict[tuple[str, str], tuple[asyncio.Event, asyncio.Event]] = {}
        # One-shot callbacks run immediately before a downstream response is produced,
        # so a test can change gateway state while the request awaits its response.
        self.before_response: list[Callable[[], None]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.before_response:
            self.before_response.pop(0)()
        host = request.url.host
        self.calls.append((host, request.method, request.url.path, dict(request.headers)))
        key = (host, request.url.path)
        if gate := self.gates.pop(key, None):
            started, release = gate
            started.set()
            await release.wait()
        if key in self.failures:
            raise httpx.ConnectError("private test transport failure", request=request)
        if key in self.overrides:
            return httpx.Response(
                self.overrides[key], json={"error": "test_rejection"}, request=request
            )
        if (
            host == "inventory-timeout-actor"
            and request.url.path == "/api/v1/inventory"
            and self.apps[host].state.actor_timeout
        ):
            raise httpx.ReadTimeout("bounded unit-test actor timeout", request=request)
        app = self.apps[host]
        timeout = self.timeouts.get(key)
        if timeout is not None:
            try:
                response = await asyncio.wait_for(
                    httpx.ASGITransport(app=app).handle_async_request(request), timeout
                )
            except TimeoutError as error:
                raise httpx.ReadTimeout(
                    "bounded unit-test client timeout", request=request
                ) from error
        else:
            response = await httpx.ASGITransport(app=app).handle_async_request(request)
        if key in self.response_bodies:
            return httpx.Response(
                response.status_code,
                content=self.response_bodies.pop(key),
                headers={"content-type": "application/json"},
                request=request,
            )
        return response


class ObservableAsyncLock:
    """Expose the second lifecycle waiter without relying on scheduler timing."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.entries = 0
        self.second_waiting = asyncio.Event()

    async def __aenter__(self) -> Self:
        self.entries += 1
        if self.entries == 2:
            self.second_waiting.set()
        await self._lock.acquire()
        return self

    async def __aexit__(self, *_: object) -> None:
        self._lock.release()


async def environment(
    metric_readers: dict[str, InMemoryMetricReader] | None = None,
    log_exporters: dict[str, InMemoryLogExporter] | None = None,
    router_cls: type[ServiceRouter] = ServiceRouter,
) -> tuple[dict[str, FastAPI], ServiceRouter, httpx.AsyncClient]:
    router = router_cls({})
    client = httpx.AsyncClient(transport=router)
    env = {
        "NEXUS_DEMO_MODE": "true",
        "NEXUS_DEMO_TOKEN": "unit-test-token",
        "CHECKOUT_URL": "http://checkout-service:8000",
        "ORDER_URL": "http://order-service:8000",
        "PAYMENT_URL": "http://payment-service:8000",
        "PAYCO_URL": "http://payco-mock:8000",
        "USER_URL": "http://user-service:8000",
        "AUTH_URL": "http://auth-service:8000",
        "MIGRATION_ACTOR_URL": "http://index-migration-actor:8000",
    }
    apps = {
        name: create_app(
            name,
            http_client=client,
            environ=env,
            metric_reader=(metric_readers or {}).get(name),
            log_exporter=(log_exporters or {}).get(name),
        )
        for name in [
            "api-gateway",
            "checkout-service",
            "order-service",
            "payment-service",
            "payco-mock",
            "inventory-timeout-actor",
            "user-service",
            "auth-service",
            "index-migration-actor",
        ]
    }
    router.apps.update(apps)
    return apps, router, client


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class InFlightTimeoutRouter(ServiceRouter):
    """Hold an actor inventory call, then surface the order client's timeout."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        key = (request.url.host or "", request.url.path)
        if key == ("inventory-timeout-actor", "/api/v1/inventory") and (
            gate := self.gates.pop(key, None)
        ):
            started, release = gate
            started.set()
            await release.wait()
            raise httpx.ReadTimeout("synthetic in-flight actor timeout", request=request)
        return await super().handle_async_request(request)


class FakeOrderPool:
    """Twenty reusable fake connections with the same explicit get/put contract."""

    def __init__(self) -> None:
        self.available: asyncio.Queue[FakeConnection] = asyncio.Queue()
        for _ in range(20):
            self.available.put_nowait(FakeConnection())
        self.fail_puts = 0
        self.fail_execute_next = False
        self.getconn_failure: Exception | None = None

    async def getconn(self, *, timeout: float = 0.15) -> FakeConnection:
        if self.getconn_failure is not None:
            failure = self.getconn_failure
            self.getconn_failure = None
            raise failure
        try:
            conn = await asyncio.wait_for(self.available.get(), timeout)
        except TimeoutError as error:
            raise PoolTimeout("synthetic pool acquisition timeout") from error
        if self.fail_execute_next:
            self.fail_execute_next = False
            conn.fail_execute = True
        return conn

    async def putconn(self, conn: FakeConnection) -> None:
        if self.fail_puts:
            self.fail_puts -= 1
            raise RuntimeError("synthetic pool return failure")
        self.available.put_nowait(conn)


class GatedProbePool(FakeOrderPool):
    """Pause the reset readiness probe until the test releases it."""

    def __init__(self) -> None:
        super().__init__()
        self.probe_started = asyncio.Event()
        self.probe_release = asyncio.Event()
        self.acquisitions = 0

    async def getconn(self, *, timeout: float = 0.15) -> FakeConnection:
        self.acquisitions += 1
        if self.acquisitions > 1:
            self.probe_started.set()
            await self.probe_release.wait()
        return await super().getconn(timeout=timeout)


class FakeConnection:
    fail_execute = False

    async def execute(self, _query: str) -> None:
        if self.fail_execute:
            self.fail_execute = False
            raise RuntimeError("synthetic database failure")

    async def close(self) -> None:
        return


class FakeTransaction:
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


class FakeUserDatabase:
    """Shared fake INC-003 state: the index flag, plan shape, and executed SQL."""

    def __init__(self, *, index_present: bool = True, rows: int = 200_000) -> None:
        self.index_present = index_present
        self.rows = rows
        self.statements: list[str] = []
        self.fail_privilege_probe = False

    def explain(self) -> list[dict[str, Any]]:
        if self.index_present:
            plan: dict[str, Any] = {
                "Node Type": "Index Scan",
                "Relation Name": "users",
                "Index Name": "idx_users_email",
                "Plan Rows": 1,
                "Total Cost": 8.5,
            }
        else:
            plan = {
                "Node Type": "Seq Scan",
                "Relation Name": "users",
                "Plan Rows": self.rows,
                "Total Cost": 150000.0,
            }
        return [{"Plan": plan, "Planning Time": 0.1, "Execution Time": 12.0}]


class FakeUserCursor:
    def __init__(self, connection: FakeUserConnection) -> None:
        self.connection = connection
        self.rows: list[tuple[Any, ...]] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
        self.rows = self.connection.rows_for(sql, params)

    async def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self.rows)


class FakeUserConnection:
    def __init__(self, database: FakeUserDatabase, role: str) -> None:
        self.database = database
        self.role = role

    def cursor(self) -> FakeUserCursor:
        return FakeUserCursor(self)

    def transaction(self, *, force_rollback: bool = False) -> FakeTransaction:
        return FakeTransaction()

    async def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> None:
        self.rows_for(sql, params)

    async def close(self) -> None:
        return

    def rows_for(self, sql: str, params: tuple[Any, ...] | None = None) -> list[tuple[Any, ...]]:
        self.database.statements.append(sql)
        lowered = sql.lower()
        if "drop table" in lowered:
            raise PermissionError("synthetic DROP TABLE denial")
        if "drop index" in lowered:
            raise PermissionError("synthetic DROP INDEX denial")
        if "insert into" in lowered:
            raise PermissionError("synthetic INSERT denial")
        if "update public.users set" in lowered:
            raise PermissionError("synthetic UPDATE denial")
        if "delete from public.users" in lowered:
            raise PermissionError("synthetic DELETE denial")
        if "create table public." in lowered:
            raise PermissionError("synthetic CREATE TABLE denial")
        if "create index" in lowered:
            if self.database.fail_privilege_probe:
                raise RuntimeError("synthetic non-privilege probe failure")
            raise PermissionError("synthetic CREATE INDEX denial")
        if "select count(*) from public.users" in lowered:
            raise PermissionError("synthetic SELECT denial")
        if "explain" in lowered:
            return [(self.database.explain(),)]
        if "pg_indexes" in lowered:
            return [(self.database.index_present,)]
        if "select user_ref from public.users" in lowered:
            return [("user-000042",)]
        if "pg_roles" in lowered:
            return [(self.role, False, False, False, False, False)]
        if "has_database_privilege" in lowered:
            if "has_function_privilege" in lowered:
                return [(True, True, False, False, False, False)]
            return [(True, True, False)]
        if "has_function_privilege" in lowered or "'maintain'" in lowered:
            if self.role == "nexus_user_reader":
                return [(True, False, False, False, False, False, False, False, False)]
            return [
                (False, False, False, False, False, False, False, False, True, True, True, False)
            ]
        if "has_table_privilege" in lowered:
            if self.role == "nexus_user_reader":
                return [(True, False, False, False, False, False, False, False)]
            return [(False, False, False, False, False, False, False, False)]
        if "pg_get_userbyid(relowner)" in lowered:
            return [("postgres",)]
        if "pg_get_userbyid(datdba)" in lowered:
            return [("postgres",)]
        if "relkind in" in lowered:
            return []
        if "nexus_inc003_drop_users_email_index" in lowered:
            present = self.database.index_present
            self.database.index_present = False
            return [(present,)]
        if "nexus_inc003_restore_users_email_index" in lowered:
            present = self.database.index_present
            self.database.index_present = True
            return [(not present,)]
        if "nexus_inc003_analyze_users" in lowered:
            return [(None,)]
        return [(None,)]


class FakeUserPool:
    def __init__(
        self, database: FakeUserDatabase, *, role: str = "nexus_user_reader", size: int = 4
    ) -> None:
        self.database = database
        self.available: asyncio.Queue[FakeUserConnection] = asyncio.Queue()
        for _ in range(size):
            self.available.put_nowait(FakeUserConnection(database, role))

    async def getconn(self, *, timeout: float = 0.5) -> FakeUserConnection:
        return await self.available.get()

    async def putconn(self, connection: FakeUserConnection) -> None:
        self.available.put_nowait(connection)

    @asynccontextmanager
    async def connection(self, timeout: float | None = None) -> AsyncIterator[FakeUserConnection]:
        """Context manager to obtain a connection from the pool."""
        conn = await self.getconn(timeout=timeout)
        try:
            yield conn
        finally:
            await self.putconn(conn)


def metric_points(reader: InMemoryMetricReader, name: str) -> list[tuple[str, Any, dict[str, Any]]]:
    data = reader.get_metrics_data()
    if data is None:
        return []
    return [
        (metric.unit, point, dict(point.attributes))
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == name
        for point in metric.data.data_points
    ]


def test_inc001_checkout_to_payment_failure_and_reset() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            triggered = await gateway.post(
                "http://gateway/__demo__/trigger/INC-001", headers=headers
            )
            assert triggered.status_code == 200
            result = await gateway.post(
                "http://gateway/api/v1/checkout",
                json={},
                headers={"x-nexus-scenario": "INC-001"},
            )
            assert result.status_code == 500
            assert result.json()["service"] == "payment-service"
            calls = [(host, path) for host, _, path, _ in router.calls]
            assert ("checkout-service", "/api/v1/checkout") in calls
            assert ("payment-service", "/api/v1/charge") in calls
            gateway_hop = next(
                headers["traceparent"]
                for host, _, path, headers in router.calls
                if host == "checkout-service" and path == "/api/v1/checkout"
            )
            payment_hop = next(
                headers["traceparent"]
                for host, _, path, headers in router.calls
                if host == "payment-service" and path == "/api/v1/charge"
            )
            gateway_trace, gateway_client_span = gateway_hop.split("-")[1:3]
            payment_trace, payment_client_span = payment_hop.split("-")[1:3]
            assert gateway_trace == payment_trace
            assert gateway_client_span != payment_client_span
            reset = await gateway.post("http://gateway/__demo__/reset", headers=headers)
            assert reset.status_code == 200
            assert reset.json() == {"reset": True, "rate_limit_per_minute": 10000}
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc005_calls_payco_directly_and_models_virtual_timeout() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            healthy = await gateway.post("http://gateway/api/v1/checkout", json={})
            assert healthy.status_code == 200
            router.calls.clear()
            assert (
                await gateway.post("http://gateway/__demo__/trigger/INC-005", headers=headers)
            ).status_code == 200
            result = await gateway.post(
                "http://gateway/api/v1/checkout", json={}, headers={"x-nexus-scenario": "INC-005"}
            )
            assert result.status_code == 504
            assert result.json()["logical_latency_ms"] == 30000
            assert result.json()["timeout_ms"] == 10000
            calls = [(host, path) for host, _, path, _ in router.calls]
            assert ("payco-mock", "/api/v1/charge") in calls
            assert ("payment-service", "/api/v1/charge") not in calls
            await gateway.post("http://gateway/__demo__/reset", headers=headers)
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc006_keeps_5xx_separate_from_429_and_resets() -> None:
    async def scenario() -> None:
        apps, _, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            triggered = await gateway.post(
                "http://gateway/__demo__/trigger/INC-006", headers=headers
            )
            assert triggered.json()["rate_limit_after"] == 100
            measured = await gateway.post(
                "http://gateway/__demo__/simulate/inc-006", headers=headers
            )
            data = measured.json()
            assert data["logical_requests"] == 5000
            assert data["modeled_scaled_status_counts"] == {
                "503": 4750,
                "429": 150,
                "forwarded": 100,
            }
            assert data["modeled_http_5xx_percent"] == 95.0
            assert data["status_mix_is_fixture_fact"] is False
            statuses = Counter()
            paths = ["checkout", "orders", "payments"]
            for index in range(100):
                route = paths[index % len(paths)]
                response = await gateway.post(f"http://gateway/api/v1/{route}", json={})
                statuses[response.status_code] += 1
            assert statuses == Counter({503: 95, 429: 3, 200: 2})
            await gateway.post("http://gateway/__demo__/reset", headers=headers)
            healthy = await gateway.post("http://gateway/api/v1/orders", json={})
            assert healthy.status_code == 200
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc006_metrics_separate_synthetic_model_from_real_http_decisions() -> None:
    async def scenario() -> None:
        reader = InMemoryMetricReader()
        apps, _, client = await environment({"api-gateway": reader})
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            assert (
                await gateway.post("http://gateway/__demo__/trigger/INC-006", headers=headers)
            ).status_code == 200
            modeled = await gateway.post(
                "http://gateway/__demo__/simulate/inc-006", headers=headers
            )
            body = modeled.json()
            assert body["modeled_scaled_status_counts"] == {
                "503": 4750,
                "429": 150,
                "forwarded": 100,
            }
            assert body["telemetry_recorded"].startswith("synthetic_model_counts_only")

            synthetic_before = metric_points(
                reader, "nexus.demo.synthetic.gateway.modeled_request_decisions"
            )
            assert sum(point.value for _, point, _ in synthetic_before) == 5000
            assert all(unit == "{request}" for unit, _, _ in synthetic_before)
            assert all(
                attrs["nexus.provenance"] == "synthetic_harness_assumption"
                for _, _, attrs in synthetic_before
            )
            assert metric_points(reader, "nexus.gateway.http.rate_limit.decisions") == []

            statuses: Counter[int] = Counter()
            routes = ["checkout", "orders", "payments"]
            for index in range(100):
                response = await gateway.post(f"http://gateway/api/v1/{routes[index % 3]}", json={})
                statuses[response.status_code] += 1
            assert statuses == Counter({503: 95, 429: 3, 200: 2})

            operational = metric_points(reader, "nexus.gateway.http.rate_limit.decisions")
            assert sum(point.value for _, point, _ in operational) == 100
            assert all(unit == "{request}" for unit, _, _ in operational)
            actual_by_class = {
                attrs["nexus.decision_class"]: (point.value, attrs["http.response.status_code"])
                for _, point, attrs in operational
            }
            assert actual_by_class == {
                "http_5xx": (95, 503),
                "http_429": (3, 429),
                "forwarded": (2, 200),
            }
            assert all(
                attrs["nexus.provenance"] == "observed_http_request" for _, _, attrs in operational
            )
            synthetic_after = metric_points(
                reader, "nexus.demo.synthetic.gateway.modeled_request_decisions"
            )
            assert [(u, p.value, a) for u, p, a in synthetic_after] == [
                (u, p.value, a) for u, p, a in synthetic_before
            ]
            assert metric_points(reader, "nexus.gateway.rate_limit.decisions") == []
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc005_timeout_counter_and_virtual_latency_have_correct_units() -> None:
    async def scenario() -> None:
        checkout_reader = InMemoryMetricReader()
        apps, _, client = await environment({"checkout-service": checkout_reader})
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            healthy = await gateway.post(
                "http://gateway/api/v1/checkout",
                json={},
                headers={"x-nexus-scenario": "INC-005"},
            )
            assert healthy.status_code == 200
            assert metric_points(checkout_reader, "nexus.payco.logical_timeouts") == []
            assert metric_points(checkout_reader, "nexus.demo.synthetic.logical_latency") == []
            assert metric_points(checkout_reader, "nexus.fixture.synthetic.rate_percent") == []

            assert (
                await gateway.post("http://gateway/__demo__/trigger/INC-005", headers=headers)
            ).status_code == 200
            first_timeout = await gateway.post(
                "http://gateway/api/v1/checkout",
                json={},
                headers={"x-nexus-scenario": "INC-005"},
            )
            assert first_timeout.status_code == 504
            first_latency = metric_points(checkout_reader, "nexus.demo.synthetic.logical_latency")
            assert len(first_latency) == 1
            assert first_latency[0][0] == "ms"
            assert first_latency[0][1].count == 1 and first_latency[0][1].sum == 30000

            second_timeout = await gateway.post(
                "http://gateway/api/v1/checkout",
                json={},
                headers={"x-nexus-scenario": "INC-005"},
            )
            assert second_timeout.status_code == 504

            timeout_points = metric_points(checkout_reader, "nexus.payco.logical_timeouts")
            assert sum(point.value for _, point, _ in timeout_points) == 2
            assert all(
                attrs["nexus.provenance"] == "observed_http_504" for _, _, attrs in timeout_points
            )
            latency_points = metric_points(checkout_reader, "nexus.demo.synthetic.logical_latency")
            assert len(latency_points) == 1
            unit, latency, attrs = latency_points[0]
            assert unit == "ms" and latency.count == 2 and latency.sum == 60000
            assert attrs["nexus.case_id"] == "INC-005"
            assert attrs["nexus.provenance"] == "synthetic_virtual_observation"
            percentage_points = metric_points(
                checkout_reader, "nexus.fixture.synthetic.rate_percent"
            )
            assert all(unit == "%" for unit, _, _ in percentage_points)
            assert sum(point.count for _, point, _ in percentage_points) == 4
            assert all(point.sum != 30000 for _, point, _ in percentage_points)
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_trigger_rejection_and_partial_reset_are_reported_without_secrets() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            router.overrides[("payment-service", "/__internal__/scenario")] = 403
            trigger = await gateway.post("http://gateway/__demo__/trigger/INC-001", headers=headers)
            assert trigger.status_code == 502
            assert trigger.json() == {
                "error": "downstream_control_failed",
                "case_id": "INC-001",
                "completed_services": [],
                "failed_services": ["payment-service"],
                "partial": False,
            }
            assert "unit-test-token" not in trigger.text

            router.overrides.pop(("payment-service", "/__internal__/scenario"))
            router.failures.add(("payment-service", "/__internal__/scenario"))
            failed_trigger = await gateway.post(
                "http://gateway/__demo__/trigger/INC-001", headers=headers
            )
            assert failed_trigger.status_code == 502
            assert failed_trigger.json()["failed_services"] == ["payment-service"]
            router.failures.clear()
            router.overrides[("payco-mock", "/__internal__/scenario")] = 403
            apps["api-gateway"].state.gateway["rate_limit"] = 100
            reset = await gateway.post("http://gateway/__demo__/reset", headers=headers)
            assert reset.status_code == 502
            assert reset.json() == {
                "error": "downstream_control_failed",
                "case_id": "reset",
                "completed_services": [
                    "inventory-timeout-actor",
                    "order-service",
                    "payment-service",
                ],
                "failed_services": ["payco-mock"],
                "partial": True,
            }
            assert apps["api-gateway"].state.gateway["rate_limit"] == 100
            assert "unit-test-token" not in reset.text
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_readiness_checks_required_dependencies_and_keeps_errors_generic() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        try:
            ready = await gateway.get("http://gateway/health/ready")
            assert ready.status_code == 200
            assert ready.json() == {"status": "ready", "service": "api-gateway"}

            router.failures.add(("payco-mock", "/health/live"))
            unavailable = await gateway.get("http://gateway/health/ready")
            assert unavailable.status_code == 503
            assert unavailable.json() == {"status": "not_ready", "service": "api-gateway"}
            assert "unit-test-token" not in unavailable.text
            assert "payco-mock" not in unavailable.text

            live = await gateway.get("http://gateway/health/live")
            assert live.status_code == 200
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_trigger_authorization_registry_duplicate_and_repeatable_reset_contract() -> None:
    async def scenario() -> None:
        apps, _, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        authorized = {"authorization": "Bearer unit-test-token"}
        try:
            denied = await gateway.post("http://gateway/__demo__/trigger/INC-001")
            assert denied.status_code == 403
            unknown = await gateway.post(
                "http://gateway/__demo__/trigger/INC-999", headers=authorized
            )
            assert unknown.status_code == 404

            first = await gateway.post(
                "http://gateway/__demo__/trigger/INC-006", headers=authorized
            )
            second = await gateway.post(
                "http://gateway/__demo__/trigger/INC-006", headers=authorized
            )
            assert first.status_code == second.status_code == 200
            assert first.json()["duplicate_request"] is False
            assert second.json()["duplicate_request"] is True
            assert first.json()["rate_limit_after"] == second.json()["rate_limit_after"]
            assert apps["api-gateway"].state.gateway["config_generation"] == 1

            for _ in range(2):
                reset = await gateway.post("http://gateway/__demo__/reset", headers=authorized)
                assert reset.status_code == 200
                assert reset.json() == {"reset": True, "rate_limit_per_minute": 10000}
            retriggered = await gateway.post(
                "http://gateway/__demo__/trigger/INC-006", headers=authorized
            )
            assert retriggered.json()["duplicate_request"] is False
            assert apps["api-gateway"].state.gateway["config_generation"] == 2
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_concurrent_duplicate_trigger_runs_controls_and_evidence_once() -> None:
    async def scenario() -> None:
        exporter = InMemoryLogExporter()
        apps, router, client = await environment(log_exporters={"api-gateway": exporter})
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        lock = ObservableAsyncLock()
        apps["api-gateway"].state.lifecycle_lock = lock
        control_started = asyncio.Event()
        release_control = asyncio.Event()
        router.gates[("payment-service", "/__internal__/scenario")] = (
            control_started,
            release_control,
        )
        headers = {"authorization": "Bearer unit-test-token"}
        tasks: list[asyncio.Task[httpx.Response]] = []
        try:
            tasks.append(
                asyncio.create_task(
                    gateway.post("http://gateway/__demo__/trigger/INC-001", headers=headers)
                )
            )
            await asyncio.wait_for(control_started.wait(), timeout=2)
            tasks.append(
                asyncio.create_task(
                    gateway.post("http://gateway/__demo__/trigger/INC-001", headers=headers)
                )
            )
            await asyncio.wait_for(lock.second_waiting.wait(), timeout=2)
            release_control.set()
            first, second = await asyncio.gather(*tasks)

            assert first.status_code == second.status_code == 200
            first_body, second_body = first.json(), second.json()
            assert first_body["duplicate_request"] is False
            assert second_body["duplicate_request"] is True
            assert first_body | {"duplicate_request": True} == second_body
            assert apps["api-gateway"].state.active_scenario == "INC-001"
            assert apps["api-gateway"].state.gateway["config_generation"] == 0
            controls = [
                call
                for call in router.calls
                if call[0] == "payment-service" and call[2] == "/__internal__/scenario"
            ]
            assert len(controls) == 1

            await apps["api-gateway"].state.telemetry.flush_logs()
            observations = [
                record.log_record
                for record in exporter.get_finished_logs()
                if record.log_record.body == "scenario.synthetic_change_observation"
            ]
            assert len(observations) == 1
            assert observations[0].attributes["change_id"] == "chg-001-deploy-payment-v231"
            assert (
                observations[0].attributes["provenance"]
                == "synthetic_fixture_observation_not_provider_data"
            )
        finally:
            release_control.set()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_concurrent_reset_waits_for_trigger_and_clears_completed_lifecycle() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        lock = ObservableAsyncLock()
        apps["api-gateway"].state.lifecycle_lock = lock
        control_started = asyncio.Event()
        release_control = asyncio.Event()
        router.gates[("payco-mock", "/__internal__/scenario")] = (
            control_started,
            release_control,
        )
        headers = {"authorization": "Bearer unit-test-token"}
        tasks: list[asyncio.Task[httpx.Response]] = []
        try:
            tasks.append(
                asyncio.create_task(
                    gateway.post("http://gateway/__demo__/trigger/INC-005", headers=headers)
                )
            )
            await asyncio.wait_for(control_started.wait(), timeout=2)
            tasks.append(
                asyncio.create_task(gateway.post("http://gateway/__demo__/reset", headers=headers))
            )
            await asyncio.wait_for(lock.second_waiting.wait(), timeout=2)
            release_control.set()
            trigger_result, reset_result = await asyncio.gather(*tasks)

            assert trigger_result.status_code == reset_result.status_code == 200
            assert trigger_result.json()["duplicate_request"] is False
            assert reset_result.json() == {"reset": True, "rate_limit_per_minute": 10000}
            assert apps["api-gateway"].state.active_scenario is None
            assert apps["api-gateway"].state.trigger_result is None
            assert apps["api-gateway"].state.gateway["rate_limit"] == 10000
            assert apps["payco-mock"].state.faults["payco_degraded"] is False
            control_hosts = [
                host for host, _, path, _ in router.calls if path == "/__internal__/scenario"
            ]
            assert control_hosts == [
                "payco-mock",
                "inventory-timeout-actor",
                "order-service",
                "payment-service",
                "payco-mock",
            ]

            retriggered = await gateway.post(
                "http://gateway/__demo__/trigger/INC-005", headers=headers
            )
            assert retriggered.status_code == 200
            assert retriggered.json()["duplicate_request"] is False
        finally:
            release_control.set()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_partial_reset_keeps_lifecycle_state_and_successful_reset_allows_retrigger() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            first = await gateway.post("http://gateway/__demo__/trigger/INC-006", headers=headers)
            assert first.status_code == 200
            router.overrides[("payco-mock", "/__internal__/scenario")] = 403

            failed_reset = await gateway.post("http://gateway/__demo__/reset", headers=headers)
            assert failed_reset.status_code == 502
            assert failed_reset.json() == {
                "error": "downstream_control_failed",
                "case_id": "reset",
                "completed_services": [
                    "inventory-timeout-actor",
                    "order-service",
                    "payment-service",
                ],
                "failed_services": ["payco-mock"],
                "partial": True,
            }
            assert apps["api-gateway"].state.active_scenario == "INC-006"
            assert apps["api-gateway"].state.trigger_result == first.json()
            assert apps["api-gateway"].state.gateway["rate_limit"] == 100

            duplicate = await gateway.post(
                "http://gateway/__demo__/trigger/INC-006", headers=headers
            )
            assert duplicate.status_code == 200
            assert duplicate.json()["duplicate_request"] is True
            assert apps["api-gateway"].state.gateway["config_generation"] == 1

            router.overrides.clear()
            reset = await gateway.post("http://gateway/__demo__/reset", headers=headers)
            assert reset.status_code == 200
            retrigger = await gateway.post(
                "http://gateway/__demo__/trigger/INC-006", headers=headers
            )
            assert retrigger.status_code == 200
            assert retrigger.json()["duplicate_request"] is False
            assert apps["api-gateway"].state.gateway["config_generation"] == 2
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_real_plan_transition_auth_timeout_and_reset() -> None:
    async def scenario() -> None:
        reader = InMemoryMetricReader()
        exporter = InMemoryLogExporter()
        apps, router, client = await environment(
            metric_readers={"user-service": reader},
            log_exporters={"user-service": exporter},
        )
        database = FakeUserDatabase(index_present=True)
        router.timeouts[("user-service", "/api/v1/users/lookup")] = 0.15
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        migration.state.migration_pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            triggered = await gateway.post("http://gateway/__demo__/trigger/INC-003", headers=auth)
            assert triggered.status_code == 200, triggered.text
            body = triggered.json()
            assert body["baseline_plan"] == "index"
            assert body["index_present_after_drop"] is False
            assert body["completed_components"] == [
                "user-service:baseline-plan",
                "index-migration-actor:index-present",
                "index-migration-actor:drop",
                "index-migration-actor:index-absent",
                "user-service",
                "auth-service",
            ]
            assert body["failed_components"] == []
            assert database.index_present is False
            assert user.state.inc003_enabled is True

            duplicate = await gateway.post("http://gateway/__demo__/trigger/INC-003", headers=auth)
            assert duplicate.json()["duplicate_request"] is True

            login = await gateway.post(
                "http://gateway/api/v1/auth/login",
                json={"email": "user000042@example.invalid"},
                headers={"x-nexus-scenario": "INC-003"},
            )
            assert login.status_code == 504, login.text
            assert login.json()["downstream_service"] == "user-service"
            assert login.json()["provenance"] == "synthetic_harness_timeout_bound"

            status = await gateway.get("http://gateway/__demo__/inc003/status", headers=auth)
            assert status.status_code == 200, status.text
            state = status.json()
            assert state["plan"] == "sequential"
            assert state["index_present"] is False
            assert state["migration_index_present"] is False
            assert state["table_owner"] == "postgres"
            assert state["harness_rows"] == 200_000
            assert state["fixture_rows"] == 2_500_000
            assert state["samples_per_measurement"] == 5
            assert state["measurements"]["baseline"]["plan"] == "index"
            assert state["measurements"]["baseline"]["index_present"] is True
            assert state["measurements"]["degraded"]["plan"] == "sequential"
            assert state["measurements"]["degraded"]["index_present"] is False

            await user.state.telemetry.flush_logs()
            records = [record.log_record for record in exporter.get_finished_logs()]
            serialized = " ".join(f"{record.body} {record.attributes}" for record in records)
            assert "user.query_baseline_observed" in serialized
            assert "user.slow_query_observed" in serialized
            assert "ev-005-baseline-query-perf" in serialized
            assert "ev-002-log-slow-query" in serialized
            assert "Seq Scan" in serialized
            assert "fixture_p99_before" in serialized
            for forbidden in (
                "ground_truth",
                "expected_diagnosis",
                "remediation_guidance",
                "incident_window.end",
                "actionable_remediation",
            ):
                assert forbidden.lower() not in serialized.lower()

            duration_points = metric_points(reader, "nexus.db.query.duration")
            assert {attrs["nexus.measurement"] for _, _, attrs in duration_points} == {
                "baseline",
                "degraded",
            }
            assert all(
                attrs["nexus.provenance"] == "actual_harness_measurement"
                for _, _, attrs in duration_points
            )
            fixture_points = metric_points(reader, "nexus.fixture.synthetic.query_latency")
            by_label = {attrs["nexus.measurement"]: point.sum for _, point, attrs in fixture_points}
            assert by_label["fixture_p99_before"] == 5.0
            assert by_label["fixture_p99_after"] == 30000.0

            reset = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert reset.status_code == 200, reset.text
            assert reset.json() == {"reset": True, "rate_limit_per_minute": 10000}
            assert database.index_present is True
            assert user.state.inc003_enabled is False
            status = await gateway.get("http://gateway/__demo__/inc003/status", headers=auth)
            restored = status.json()
            assert restored["index_present"] is True
            assert restored["plan"] == "index"
            assert restored["scenario_enabled"] is False
            assert restored["measurements"] == {}

            login = await gateway.post(
                "http://gateway/api/v1/auth/login",
                json={"email": "user000042@example.invalid"},
            )
            assert login.status_code == 200, login.text
            assert login.json()["status"] == "authenticated"
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_measurements_route_returns_measurement_dict() -> None:
    """Authorized request returns the user-service measurement dictionary."""

    async def scenario() -> None:
        apps, _, client = await environment()
        database = FakeUserDatabase(index_present=True)
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        user.state.inc003_measurements = {
            "baseline": {
                "plan": "index",
                "plan_node_types": ["Index Scan"],
                "explain_timing": {},
                "timing": {"median_ms": 2.0, "count": 5},
                "index_present": True,
            }
        }
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            response = await gateway.get(
                "http://gateway/__demo__/inc003/measurements", headers=auth
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["measurements"] == {
                "baseline": {
                    "plan": "index",
                    "index_present": True,
                    "median_ms": 2.0,
                    "sample_count": 5,
                }
            }
            assert body["scenario_enabled"] is False
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_measurements_route_unauthorized_returns_403() -> None:
    """Unauthorized request returns HTTP 403."""

    async def scenario() -> None:
        apps, _, client = await environment()
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        try:
            response = await gateway.get("http://gateway/__demo__/inc003/measurements")
            assert response.status_code == 403, response.text
            response_bad = await gateway.get(
                "http://gateway/__demo__/inc003/measurements",
                headers={"authorization": "Bearer wrong-token"},
            )
            assert response_bad.status_code == 403, response_bad.text
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_measurements_route_downstream_failure_returns_502() -> None:
    """Downstream failure returns a generic HTTP 502."""

    async def scenario() -> None:
        apps, router, client = await environment()
        database = FakeUserDatabase(index_present=True)
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        router.failures.add(("user-service", "/__internal__/query/status"))
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            response = await gateway.get(
                "http://gateway/__demo__/inc003/measurements", headers=auth
            )
            assert response.status_code == 502, response.text
            body = response.json()
            assert "error" in body
        finally:
            router.failures.remove(("user-service", "/__internal__/query/status"))
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


@pytest.mark.parametrize(
    ("upstream_body", "marker"),
    [
        pytest.param(
            b'{"scenario_enabled":true,"upstream_marker":"leak-001"}',
            "leak-001",
            id="missing_measurements",
        ),
        pytest.param(
            b'{"measurements":["leak-002"],"scenario_enabled":true}',
            "leak-002",
            id="measurements_not_dict",
        ),
        pytest.param(
            b'{"measurements":{"leak-003":{}}}',
            "leak-003",
            id="missing_scenario_enabled",
        ),
        pytest.param(
            b'{"measurements":{},"scenario_enabled":"leak-004"}',
            "leak-004",
            id="scenario_enabled_not_bool",
        ),
        pytest.param(
            b'["leak-005"]',
            "leak-005",
            id="upstream_json_not_object",
        ),
        pytest.param(
            b"not-json-leak-006",
            "not-json-leak-006",
            id="invalid_upstream_json",
        ),
    ],
)
def test_inc003_measurements_route_rejects_malformed_upstream(
    upstream_body: bytes,
    marker: str,
) -> None:
    """Malformed upstream responses return only the generic HTTP 502 error."""

    async def scenario() -> None:
        apps, router, client = await environment()
        router.response_bodies[("user-service", "/__internal__/query/status")] = upstream_body
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            response = await gateway.get(
                "http://gateway/__demo__/inc003/measurements", headers=auth
            )
            assert response.status_code == 502, response.text
            assert response.json() == {"error": "inc003_measurement_status_unavailable"}
            assert set(response.json()) == {"error"}
            assert marker not in response.text
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_measurements_route_does_not_invoke_query_plan() -> None:
    """The new route does not invoke /__internal__/query/plan."""

    async def scenario() -> None:
        apps, router, client = await environment()
        database = FakeUserDatabase(index_present=True)
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            response = await gateway.get(
                "http://gateway/__demo__/inc003/measurements", headers=auth
            )
            assert response.status_code == 200, response.text
            paths = [call[2] for call in router.calls]
            assert "/__internal__/query/plan" not in paths
            assert "/__internal__/query/status" in paths
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_measurements_route_preserves_response_shape() -> None:
    """The route preserves the expected response shape."""

    async def scenario() -> None:
        apps, _, client = await environment()
        database = FakeUserDatabase(index_present=False)
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        user.state.inc003_enabled = True
        user.state.inc003_measurements = {
            "degraded": {
                "plan": "sequential",
                "plan_node_types": ["Seq Scan"],
                "explain_timing": {},
                "timing": {"median_ms": 25.0, "count": 5},
                "index_present": False,
            }
        }
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            response = await gateway.get(
                "http://gateway/__demo__/inc003/measurements", headers=auth
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert set(body.keys()) == {"measurements", "scenario_enabled"}
            assert body["scenario_enabled"] is True
            measurements = body["measurements"]
            assert isinstance(measurements, dict)
            assert "degraded" in measurements
            assert measurements["degraded"]["plan"] == "sequential"
            assert measurements["degraded"]["median_ms"] == 25.0
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_reader_and_migration_actor_role_boundaries() -> None:
    async def scenario() -> None:
        apps, _, client = await environment()
        database = FakeUserDatabase()
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        migration.state.migration_pool_ready = True
        headers = {"authorization": "Bearer unit-test-token"}
        direct_user = httpx.AsyncClient(transport=httpx.ASGITransport(app=user))
        direct_migration = httpx.AsyncClient(transport=httpx.ASGITransport(app=migration))
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        try:
            unauthorized = await direct_user.get("http://user-service/__internal__/role-status")
            assert unauthorized.status_code == 403

            reader = await direct_user.get(
                "http://user-service/__internal__/role-status", headers=headers
            )
            assert reader.status_code == 200, reader.text
            role = reader.json()
            assert role["role"] == "nexus_user_reader"
            assert role["superuser"] is False
            assert role["create_db"] is False
            assert role["create_role"] is False
            assert role["inherit"] is False
            assert role["bypass_rls"] is False
            assert role["database_connect_allowed"] is True
            assert role["schema_usage_allowed"] is True
            assert role["schema_create_allowed"] is False
            assert role["drop_index_function_allowed"] is False
            assert role["restore_index_function_allowed"] is False
            assert role["analyze_index_function_allowed"] is False
            assert role["select_allowed"] is True
            assert role["insert_allowed"] is False
            assert role["update_allowed"] is False
            assert role["delete_allowed"] is False
            assert role["truncate_allowed"] is False
            assert role["references_allowed"] is False
            assert role["trigger_allowed"] is False
            assert role["maintain_allowed"] is False
            assert role["drop_index_denied"] is True
            assert role["drop_table_denied"] is True
            assert role["insert_denied"] is True
            assert role["update_denied"] is True
            assert role["delete_denied"] is True
            assert role["create_table_denied"] is True
            assert role["unrelated_ddl_denied"] is True
            assert role["probe_rolled_back"] is True

            actor = await direct_migration.get(
                "http://index-migration-actor/__internal__/role-status", headers=headers
            )
            assert actor.status_code == 200, actor.text
            scope = actor.json()
            assert scope["role"] == "nexus_user_migrator"
            assert scope["superuser"] is False
            assert scope["create_db"] is False
            assert scope["create_role"] is False
            assert scope["inherit"] is False
            assert scope["bypass_rls"] is False
            assert scope["owns_database"] is False
            assert scope["owned_relations"] == []
            assert scope["database_connect_allowed"] is True
            assert scope["schema_usage_allowed"] is True
            assert scope["select_allowed"] is False
            assert scope["insert_allowed"] is False
            assert scope["update_allowed"] is False
            assert scope["delete_allowed"] is False
            assert scope["maintain_allowed"] is False
            assert scope["truncate_allowed"] is False
            assert scope["references_allowed"] is False
            assert scope["trigger_allowed"] is False
            assert scope["schema_create_allowed"] is False
            assert scope["drop_index_function_allowed"] is True
            assert scope["restore_index_function_allowed"] is True
            assert scope["analyze_index_function_allowed"] is True
            assert scope["drop_table_denied"] is True
            assert scope["drop_index_denied"] is True
            assert scope["select_denied"] is True
            assert scope["insert_denied"] is True
            assert scope["update_denied"] is True
            assert scope["delete_denied"] is True
            assert scope["create_table_denied"] is True
            assert scope["unrelated_ddl_denied"] is True
            assert scope["probe_rolled_back"] is True

            combined = await gateway.get("http://gateway/__demo__/inc003/roles", headers=headers)
            assert combined.status_code == 200, combined.text
            assert combined.json()["reader"]["role"] == "nexus_user_reader"
            assert combined.json()["migration_actor"]["role"] == "nexus_user_migrator"

            database.fail_privilege_probe = True
            failed_probe = await direct_user.get(
                "http://user-service/__internal__/role-status", headers=headers
            )
            assert failed_probe.status_code == 502, failed_probe.text
        finally:
            await direct_user.aclose()
            await direct_migration.aclose()
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_ambiguous_drop_responses_are_compensated() -> None:
    async def scenario(response_body: bytes) -> None:
        apps, router, client = await environment()
        database = FakeUserDatabase()
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            router.response_bodies[
                ("index-migration-actor", "/__internal__/migration/drop-index")
            ] = response_body
            triggered = await gateway.post("http://gateway/__demo__/trigger/INC-003", headers=auth)
            assert triggered.status_code == 502, triggered.text
            assert "index-migration-actor:drop" in triggered.json()["failed_services"]
            assert database.index_present is True
            assert user.state.inc003_enabled is False
            assert apps["api-gateway"].state.active_scenario is None
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario(b"not-json"))
    run(scenario(b'{"dropped":true,"index_present":true}'))


def test_inc003_reset_fails_closed_on_state_discovery_and_retry_recovers() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        database = FakeUserDatabase()
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            router.failures.add(("index-migration-actor", "/__internal__/migration/status"))
            failed_reset = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert failed_reset.status_code == 502, failed_reset.text
            assert "index-migration-actor:state-discovery" in failed_reset.json()["failed_services"]
            assert failed_reset.json().get("reset") is not True

            router.failures.remove(("index-migration-actor", "/__internal__/migration/status"))
            recovered = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["reset"] is True
            assert database.index_present is True
            assert user.state.inc003_enabled is False
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_reset_fails_closed_on_user_or_auth_discovery_failure() -> None:
    async def scenario(failed_endpoint: tuple[str, str], expected_failure: str) -> None:
        apps, router, client = await environment()
        database = FakeUserDatabase()
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            router.failures.add(failed_endpoint)
            failed_reset = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert failed_reset.status_code == 502, failed_reset.text
            assert expected_failure in failed_reset.json()["failed_services"]
            assert failed_reset.json().get("reset") is not True

            router.failures.remove(failed_endpoint)
            recovered = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["reset"] is True
            assert database.index_present is True
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario(("user-service", "/__internal__/query/status"), "user-service:state-discovery"))
    run(
        scenario(
            ("auth-service", "/__internal__/scenario/status"),
            "auth-service:state-discovery",
        )
    )
    run(scenario(("auth-service", "/health/ready"), "auth-service:health"))


def test_inc003_reset_recovers_after_unavailable_restoration() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        database = FakeUserDatabase()
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            router.failures.add(("index-migration-actor", "/__internal__/migration/restore-index"))
            router.overrides[("auth-service", "/__internal__/scenario")] = 403
            triggered = await gateway.post("http://gateway/__demo__/trigger/INC-003", headers=auth)
            assert triggered.status_code == 502, triggered.text
            assert database.index_present is False
            assert "index-migration-actor:restore" in triggered.json()["failed_services"]

            router.failures.remove(
                ("index-migration-actor", "/__internal__/migration/restore-index")
            )
            router.overrides.pop(("auth-service", "/__internal__/scenario"))
            recovered = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["reset"] is True
            assert database.index_present is True
            restored_status = await gateway.get(
                "http://gateway/__demo__/inc003/status", headers=auth
            )
            assert restored_status.status_code == 200, restored_status.text
            assert restored_status.json()["plan"] == "index"
            assert restored_status.json()["scenario_enabled"] is False
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_trigger_rolls_back_index_when_downstream_control_fails() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        database = FakeUserDatabase(index_present=True)
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        migration.state.migration_pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            router.overrides[("auth-service", "/__internal__/scenario")] = 403
            triggered = await gateway.post("http://gateway/__demo__/trigger/INC-003", headers=auth)
            assert triggered.status_code == 502, triggered.text
            failure = triggered.json()
            assert failure["case_id"] == "INC-003"
            assert failure["failed_services"] == ["auth-service"]
            assert "user-service" in failure["completed_services"]
            assert database.index_present is True
            assert user.state.inc003_enabled is False
            assert apps["api-gateway"].state.active_scenario is None
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_reset_repairs_a_stale_dropped_index() -> None:
    async def scenario() -> None:
        apps, _, client = await environment()
        database = FakeUserDatabase(index_present=False)
        user = apps["user-service"]
        user.state.user_database_required = True
        user.state.user_pool = FakeUserPool(database)
        user.state.user_pool_ready = True
        migration = apps["index-migration-actor"]
        migration.state.migration_database_required = True
        migration.state.migration_pool = FakeUserPool(database, role="nexus_user_migrator", size=1)
        migration.state.migration_pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            triggered = await gateway.post("http://gateway/__demo__/trigger/INC-003", headers=auth)
            assert triggered.status_code == 502
            assert triggered.json()["failed_services"] == ["user-service:baseline-plan"]

            reset = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert reset.status_code == 200, reset.text
            assert database.index_present is True
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_batch_log_export_flushes_at_shutdown_and_shutdown_is_idempotent() -> None:
    exporter = InMemoryLogExporter()
    telemetry = Telemetry("checkout-service", log_exporter=exporter)
    telemetry.log(
        30,
        "checkout.external_timeout",
        case_id="INC-005",
        logical_latency_ms=30000,
        timeout_ms=10000,
    )
    run(telemetry.flush_logs())
    assert len(exporter.get_finished_logs()) == 1
    telemetry.shutdown()
    telemetry.shutdown()
    finished = exporter.get_finished_logs()
    assert len(finished) == 1
    record = finished[0].log_record
    assert record.body == "checkout.external_timeout"
    assert record.attributes["case_id"] == "INC-005"
    assert record.attributes["logical_latency_ms"] == 30000
    assert record.resource.attributes["service.name"] == "checkout-service"


def test_controls_are_disabled_without_explicit_demo_mode() -> None:
    async def scenario() -> None:
        app = create_app("api-gateway", environ={"NEXUS_DEMO_MODE": "false"})
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app))
        try:
            response = await client.post(
                "http://gateway/__demo__/trigger/INC-001",
                headers={"authorization": "Bearer local-demo-only"},
            )
            assert response.status_code == 403
        finally:
            await client.aclose()
            app.state.telemetry.shutdown()

    run(scenario())


def test_gateway_downstream_failure_records_one_observed_503_decision() -> None:
    async def scenario() -> None:
        reader = InMemoryMetricReader()
        apps, router, client = await environment({"api-gateway": reader})
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        try:
            apps["api-gateway"].state.gateway.update(rate_limit=100, scenario_index=98)
            router.failures.add(("order-service", "/api/v1/orders"))
            response = await gateway.post("http://gateway/api/v1/orders", json={})
            assert response.status_code == 503
            assert response.json() == {"error": "downstream_unavailable"}
            decisions = metric_points(reader, "nexus.gateway.http.rate_limit.decisions")
            assert [
                (attrs["nexus.decision_class"], attrs["http.response.status_code"], point.value)
                for _, point, attrs in decisions
            ] == [("http_5xx", 503, 1)]
            assert all(
                attrs["nexus.provenance"] == "observed_http_request" for _, _, attrs in decisions
            )
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_gateway_keeps_admission_rate_limit_state_across_downstream_await() -> None:
    async def scenario() -> None:
        reader = InMemoryMetricReader()
        apps, router, client = await environment({"api-gateway": reader})
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        state = apps["api-gateway"].state.gateway
        try:
            # Admitted while the rate limit is active, then reset during the downstream call.
            state.update(rate_limit=100, scenario_index=98)
            router.before_response.append(lambda: state.update(rate_limit=10000))
            response = await gateway.post("http://gateway/api/v1/orders", json={})
            assert response.status_code == 200
            decisions = metric_points(reader, "nexus.gateway.http.rate_limit.decisions")
            assert [
                (attrs["nexus.decision_class"], attrs["http.response.status_code"], point.value)
                for _, point, attrs in decisions
            ] == [("forwarded", 200, 1)]
            assert state["rate_limit"] == 10000

            # Admitted while the rate limit is inactive: the later activation must not
            # retroactively count this request as a rate-limited decision.
            state.update(rate_limit=10000, scenario_index=0)
            router.before_response.append(lambda: state.update(rate_limit=100))
            healthy = await gateway.post("http://gateway/api/v1/orders", json={})
            assert healthy.status_code == 200
            after = metric_points(reader, "nexus.gateway.http.rate_limit.decisions")
            assert sum(point.value for _, point, _ in after) == 1
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_telemetry_flush_failure_cannot_replace_scenario_response(monkeypatch: Any) -> None:
    async def failing_flush(self: Telemetry) -> None:
        msg = "OpenTelemetry log force-flush did not complete"
        raise RuntimeError(msg)

    monkeypatch.setattr(Telemetry, "flush_logs", failing_flush)

    async def scenario() -> None:
        exporters = {
            name: FailingLogExporter()
            for name in [
                "api-gateway",
                "checkout-service",
                "order-service",
                "payment-service",
                "payco-mock",
            ]
        }
        apps, _, client = await environment(log_exporters=exporters)
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            triggered = await gateway.post(
                "http://gateway/__demo__/trigger/INC-001", headers=headers
            )
            assert triggered.status_code == 200
            controlled = await gateway.post(
                "http://gateway/api/v1/checkout",
                json={},
                headers={"x-nexus-scenario": "INC-001"},
            )
            assert controlled.status_code == 500
            assert controlled.json() == {
                "error": "payment_charge_failed",
                "service": "payment-service",
            }

            assert (await gateway.post("http://gateway/api/v1/orders", json={})).status_code == 200

            assert (
                await gateway.post("http://gateway/__demo__/trigger/INC-005", headers=headers)
            ).status_code == 200
            timeout = await gateway.post(
                "http://gateway/api/v1/checkout",
                json={},
                headers={"x-nexus-scenario": "INC-005"},
            )
            assert timeout.status_code == 504
            assert timeout.json()["logical_latency_ms"] == 30000
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc002_authorized_trigger_leaks_twenty_then_bounded_exhaustion_and_reset() -> None:
    async def scenario() -> None:
        reader = InMemoryMetricReader()
        exporter = InMemoryLogExporter()
        apps, router, client = await environment(
            metric_readers={"order-service": reader},
            log_exporters={"order-service": exporter},
        )
        order = apps["order-service"]
        order.state.order_database_required = True
        order.state.pool = FakeOrderPool()
        order.state.pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            unauthorized = await gateway.post("http://gateway/__demo__/trigger/INC-002")
            unknown = await gateway.post("http://gateway/__demo__/trigger/INC-999", headers=auth)
            assert unauthorized.status_code == 403
            assert unknown.status_code == 404
            triggered = await gateway.post("http://gateway/__demo__/trigger/INC-002", headers=auth)
            assert triggered.status_code == 200
            assert triggered.json()["capacity"] == 20
            duplicate = await gateway.post("http://gateway/__demo__/trigger/INC-002", headers=auth)
            assert duplicate.json()["duplicate_request"] is True

            for _ in range(20):
                response = await gateway.post("http://gateway/api/v1/orders", json={})
                assert response.status_code == 503
            assert len(order.state.leaked_connections) == 20
            assert order.state.pool.available.empty()
            exhausted = await gateway.post("http://gateway/api/v1/orders", json={})
            assert exhausted.status_code == 503
            assert order.state.order_pool_counters["exhausted"] == 1
            assert len(order.state.leaked_connections) == 20
            usage = metric_points(reader, "nexus.db.pool.used")
            actual_usage = [
                point
                for _, point, attributes in usage
                if attributes["nexus.provenance"] == "actual_harness_pool_state"
            ]
            assert actual_usage and max(point.max for point in actual_usage) == 20
            assert all(
                "request.id" not in attributes and "trace_id" not in attributes
                for _, _, attributes in usage
            )
            await order.state.telemetry.flush_logs()
            order_logs = [record.log_record for record in exporter.get_finished_logs()]
            bodies = [record.body for record in order_logs]
            assert "order.pool_saturated" in bodies
            assert any("Pool exhausted" in str(body) for body in bodies)
            assert all(
                record.resource.attributes["service.name"] == "order-service"
                for record in order_logs
            )
            serialized = " ".join(f"{record.body} {record.attributes}" for record in order_logs)
            assert "ev-002-log-pool-exhausted" in serialized
            assert "order.pool_acquisition_failed" not in serialized
            for forbidden in (
                "ground_truth",
                "expected_diagnosis",
                "remediation_guidance",
                "incident_window.end",
                "affected_services.impact",
                "synthetic_fixture_note",
                "Redis",
                "network partition",
                "database server crash",
            ):
                assert forbidden.lower() not in serialized.lower()

            reset = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert reset.status_code == 200 and reset.json()["reset"] is True, (
                reset.text,
                router.calls[-5:],
                apps["inventory-timeout-actor"].state.actor_timeout,
            )
            assert len(order.state.leaked_connections) == 0
            assert order.state.pool.available.qsize() == 20
            repeated = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert repeated.status_code == 200 and repeated.json()["reset"] is True
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc002_inventory_actor_healthy_and_controlled_delay() -> None:
    async def scenario() -> None:
        apps, _, client = await environment()
        actor = apps["inventory-timeout-actor"]
        direct = httpx.AsyncClient(transport=httpx.ASGITransport(app=actor))
        headers = {"authorization": "Bearer unit-test-token"}
        try:
            healthy = await direct.get("http://actor/api/v1/inventory")
            assert healthy.status_code == 200
            control = await direct.post(
                "http://actor/__internal__/scenario",
                json={"case_id": "INC-002"},
                headers=headers,
            )
            assert control.status_code == 200
            started = asyncio.get_running_loop().time()
            delayed = await direct.get("http://actor/api/v1/inventory")
            elapsed = asyncio.get_running_loop().time() - started
            assert delayed.status_code == 200
            assert elapsed >= 0.25
        finally:
            await direct.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc002_error_and_cancellation_paths_return_connections() -> None:
    async def scenario() -> None:
        apps, router, client = await environment()
        order = apps["order-service"]
        order.state.order_database_required = True
        order.state.pool = FakeOrderPool()
        order.state.pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        try:
            order.state.pool.fail_execute_next = True
            failed_db = await gateway.post("http://gateway/api/v1/orders", json={})
            assert failed_db.status_code == 503
            assert order.state.pool.available.qsize() == 20

            router.failures.add(("inventory-timeout-actor", "/api/v1/inventory"))
            failed_dependency = await gateway.post("http://gateway/api/v1/orders", json={})
            assert failed_dependency.status_code == 503
            assert order.state.pool.available.qsize() == 20
            router.failures.clear()

            started, release = asyncio.Event(), asyncio.Event()
            router.gates[("inventory-timeout-actor", "/api/v1/inventory")] = (started, release)
            task = asyncio.create_task(gateway.post("http://gateway/api/v1/orders", json={}))
            await asyncio.wait_for(started.wait(), timeout=1)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            assert order.state.pool.available.qsize() == 20
            assert order.state.leaked_connections == []
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc002_partial_reset_reports_leak_and_retry_recovers() -> None:
    async def scenario() -> None:
        apps, _, client = await environment()
        order = apps["order-service"]
        order.state.order_database_required = True
        pool = FakeOrderPool()
        order.state.pool = pool
        order.state.pool_ready = True
        order.state.leaked_connections = [pool.available.get_nowait()]
        pool.fail_puts = 1
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        try:
            partial = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert partial.status_code == 502
            assert partial.json()["partial"] is True
            assert partial.json()["failed_services"] == ["order-service"]
            assert len(order.state.leaked_connections) == 1
            restored = await gateway.post("http://gateway/__demo__/reset", headers=auth)
            assert restored.status_code == 200 and restored.json()["reset"] is True
            assert order.state.leaked_connections == []
            assert pool.available.qsize() == 20
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc002_genuine_pool_timeout_emits_exhaustion_evidence() -> None:
    async def scenario() -> None:
        exporter = InMemoryLogExporter()
        apps, _, client = await environment(log_exporters={"order-service": exporter})
        order = apps["order-service"]
        pool = FakeOrderPool()
        order.state.order_database_required = True
        order.state.pool = pool
        order.state.pool_ready = True
        order.state.leaked_connections = [pool.available.get_nowait() for _ in range(20)]
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        try:
            response = await gateway.post("http://gateway/api/v1/orders", json={})
            assert response.status_code == 503
            assert response.json() == {"error": "order_unavailable"}
            assert order.state.order_pool_counters == {"requests": 0, "exhausted": 1}
            await order.state.telemetry.flush_logs()
            records = [record.log_record for record in exporter.get_finished_logs()]
            serialized = " ".join(f"{record.body} {record.attributes}" for record in records)
            assert "Pool exhausted" in serialized
            assert "ev-002-log-pool-exhausted" in serialized
            assert "order.pool_acquisition_failed" not in serialized
            assert all(
                record.resource.attributes["service.name"] == "order-service" for record in records
            )
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc002_non_timeout_pool_acquisition_failure_is_not_exhaustion() -> None:
    async def scenario() -> None:
        exporter = InMemoryLogExporter()
        apps, _, client = await environment(log_exporters={"order-service": exporter})
        order = apps["order-service"]
        pool = FakeOrderPool()
        order.state.order_database_required = True
        order.state.pool = pool
        order.state.pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        try:
            failures = (
                PoolClosed("synthetic pool closed"),
                OperationalError("synthetic database unavailable"),
            )
            for failure in failures:
                pool.getconn_failure = failure
                response = await gateway.post("http://gateway/api/v1/orders", json={})
                assert response.status_code == 503
                assert response.json() == {"error": "order_unavailable"}
            assert order.state.order_pool_counters == {"requests": 0, "exhausted": 0}
            await order.state.telemetry.flush_logs()
            records = [record.log_record for record in exporter.get_finished_logs()]
            serialized = " ".join(f"{record.body} {record.attributes}" for record in records)
            assert serialized.count("order.pool_acquisition_failed") == len(failures)
            assert "Pool exhausted" not in serialized
            assert "ev-002-log-pool-exhausted" not in serialized
            assert "synthetic pool closed" not in serialized
            assert "synthetic database unavailable" not in serialized
        finally:
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc002_reset_race_does_not_retain_in_flight_timeout() -> None:
    async def scenario() -> None:
        apps, router, client = await environment(router_cls=InFlightTimeoutRouter)
        order = apps["order-service"]
        pool = GatedProbePool()
        order.state.order_database_required = True
        order.state.pool = pool
        order.state.pool_ready = True
        gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=apps["api-gateway"]))
        auth = {"authorization": "Bearer unit-test-token"}
        actor_started, actor_release = asyncio.Event(), asyncio.Event()
        router.gates[("inventory-timeout-actor", "/api/v1/inventory")] = (
            actor_started,
            actor_release,
        )
        try:
            triggered = await gateway.post("http://gateway/__demo__/trigger/INC-002", headers=auth)
            assert triggered.status_code == 200
            assert order.state.inc002_enabled is True

            order_request = asyncio.create_task(
                gateway.post("http://gateway/api/v1/orders", json={})
            )
            await asyncio.wait_for(actor_started.wait(), timeout=1)
            assert pool.available.qsize() == 19

            reset_task = asyncio.create_task(
                gateway.post("http://gateway/__demo__/reset", headers=auth)
            )
            await asyncio.wait_for(pool.probe_started.wait(), timeout=1)
            assert order.state.inc002_enabled is False

            actor_release.set()
            request_response = await order_request
            assert request_response.status_code == 503
            assert request_response.json() == {"error": "order_unavailable"}

            pool.probe_release.set()
            reset_response = await reset_task
            assert reset_response.status_code == 200
            assert reset_response.json()["reset"] is True
            assert order.state.leaked_connections == []
            assert pool.available.qsize() == 20
            assert order.state.inc002_enabled is False
        finally:
            actor_release.set()
            pool.probe_release.set()
            await gateway.aclose()
            await client.aclose()
            for app in apps.values():
                app.state.telemetry.shutdown()

    run(scenario())


def test_inc003_plan_classification_rejects_unrelated_index() -> None:
    unrelated = [
        {
            "Plan": {
                "Node Type": "Index Scan",
                "Relation Name": "users",
                "Index Name": "idx_users_other",
            },
            "Planning Time": 0.1,
            "Execution Time": 12.0,
        }
    ]
    assert classify_plan(unrelated) == OTHER_PLAN

    correct = [
        {
            "Plan": {
                "Node Type": "Index Scan",
                "Relation Name": "users",
                "Index Name": "idx_users_email",
            },
            "Planning Time": 0.1,
            "Execution Time": 12.0,
        }
    ]
    assert classify_plan(correct) == INDEX_PLAN

    seq = [
        {
            "Plan": {
                "Node Type": "Seq Scan",
                "Relation Name": "users",
            },
            "Planning Time": 0.1,
            "Execution Time": 12.0,
        }
    ]
    assert classify_plan(seq) == SEQUENTIAL_PLAN
