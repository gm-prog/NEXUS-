"""Service factory for the independently run Phase 1A HTTP processes."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk._logs.export import LogExporter
from opentelemetry.sdk.metrics.export import MetricReader
from opentelemetry.trace import SpanKind, Status, StatusCode
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from phase1a_demo.query_plan import (
    INDEX_PLAN,
    PlanShapeError,
    classify_plan,
    plan_entries,
    plan_timing,
    summarize_samples,
)
from phase1a_demo.telemetry import (
    Telemetry,
    instrument_request,
    record_fixture_rate,
    record_gateway_http_decision,
)

SERVICE_NAMES = {
    "api-gateway",
    "checkout-service",
    "order-service",
    "payment-service",
    "payco-mock",
    "inventory-timeout-actor",
    "user-service",
    "auth-service",
    "index-migration-actor",
}
CONTROL_CASES = {"INC-001", "INC-002", "INC-003", "INC-005", "INC-006"}

# INC-003 harness constants. Only the row count and the auth-side client timeout are
# reduced from the fixture's production values; both are recorded as harness assumptions.
INC003_INDEX_NAME = "idx_users_email"
INC003_QUERY_SAMPLES = 5
INC003_SYNTHETIC_EMAIL = "user000042@example.invalid"
INC003_AMPLIFICATION_SECONDS = 0.3
INC003_AUTH_TIMEOUT_MS = 150
INC003_EMAIL_MAX_LENGTH = 254
_EMAIL_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}@[a-z0-9.-]{1,190}$")
INDEX_PRESENT_SQL = (
    "SELECT EXISTS (SELECT 1 FROM pg_indexes "
    "WHERE schemaname = 'public' AND indexname = 'idx_users_email')"
)
PLAN_SQL = (
    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT user_ref FROM public.users WHERE email = %s"
)
LOOKUP_SQL = "SELECT user_ref FROM public.users WHERE email = %s"
DROP_INDEX_SQL = "SELECT public.nexus_inc003_drop_users_email_index()"
CREATE_INDEX_SQL = "SELECT public.nexus_inc003_restore_users_email_index()"
ANALYZE_SQL = "SELECT public.nexus_inc003_analyze_users()"
READER_DROP_PROBE_SQL = "DROP INDEX IF EXISTS public.idx_users_email"
INSERT_PROBE_SQL = (
    "INSERT INTO public.users (user_ref, email, display_name) "
    "VALUES ('role-probe', 'role-probe@example.invalid', 'role probe')"
)
INC003_HARNESS_ROWS = 200_000
INC003_FIXTURE_ROWS = 2_500_000


def valid_demo_email(value: object) -> bool:
    """Bound and validate a synthetic lookup value without echoing it anywhere."""
    return (
        isinstance(value, str)
        and len(value) <= INC003_EMAIL_MAX_LENGTH
        and _EMAIL_PATTERN.match(value) is not None
    )


class ControlRejected(RuntimeError):
    """A downstream service rejected a demo control request."""


class DemoDatabaseUnavailable(RuntimeError):
    """A scenario database is not configured or cannot be reached."""


def create_app(
    service_name: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    environ: Mapping[str, str] | None = None,
    metric_reader: MetricReader | None = None,
    log_exporter: LogExporter | None = None,
    pool_factory: Any | None = None,
) -> FastAPI:
    """Create a service app. ``http_client`` is injectable for in-process contract tests."""
    if service_name not in SERVICE_NAMES:
        raise ValueError(f"Unknown Phase 1A service: {service_name}")
    env = os.environ if environ is None else environ

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        if application.state.client is None:
            application.state.client = httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=1.0))
        if service_name == "order-service" and env.get("ORDER_DATABASE_DSN"):
            factory = pool_factory or AsyncConnectionPool
            application.state.pool = factory(
                conninfo=env["ORDER_DATABASE_DSN"],
                min_size=20,
                max_size=20,
                max_waiting=20,
                timeout=0.15,
                reconnect_timeout=5,
                kwargs={
                    "connect_timeout": 1,
                    "tcp_user_timeout": 1000,
                    "options": "-c statement_timeout=1000",
                },
                open=False,
            )
            try:
                await application.state.pool.open()
                await application.state.pool.wait(timeout=5)
            except Exception:  # noqa: BLE001 - startup must fail readiness without exposing DB details
                application.state.pool_ready = False
                application.state.telemetry.log(logging.ERROR, "order.pool_startup_failed")
            else:
                application.state.pool_ready = True
        if service_name == "user-service" and env.get("USER_DATABASE_DSN"):
            factory = pool_factory or AsyncConnectionPool
            application.state.user_pool = factory(
                conninfo=env["USER_DATABASE_DSN"],
                min_size=1,
                max_size=4,
                max_waiting=4,
                timeout=0.5,
                reconnect_timeout=5,
                kwargs={
                    "connect_timeout": 1,
                    "options": "-c statement_timeout=2000 -c lock_timeout=1000",
                },
                open=False,
            )
            try:
                await application.state.user_pool.open()
                await application.state.user_pool.wait(timeout=10)
            except Exception:  # noqa: BLE001 - readiness must fail closed without DB detail leakage
                application.state.user_pool_ready = False
                application.state.telemetry.log(logging.ERROR, "user.pool_startup_failed")
            else:
                application.state.user_pool_ready = True
        if service_name == "index-migration-actor" and env.get("MIGRATION_DATABASE_DSN"):
            factory = pool_factory or AsyncConnectionPool
            application.state.migration_pool = factory(
                conninfo=env["MIGRATION_DATABASE_DSN"],
                min_size=1,
                max_size=2,
                max_waiting=2,
                timeout=1.0,
                reconnect_timeout=5,
                kwargs={
                    "connect_timeout": 1,
                    "options": "-c statement_timeout=15000 -c lock_timeout=2000",
                },
                open=False,
            )
            try:
                await application.state.migration_pool.open()
                await application.state.migration_pool.wait(timeout=10)
            except Exception:  # noqa: BLE001 - readiness must fail closed without DB detail leakage
                application.state.migration_pool_ready = False
                application.state.telemetry.log(logging.ERROR, "migration.pool_startup_failed")
            else:
                application.state.migration_pool_ready = True
        try:
            yield
        finally:
            if service_name == "order-service" and getattr(application.state, "pool", None):
                for conn in list(application.state.leaked_connections):
                    try:
                        await application.state.pool.putconn(conn)
                    except Exception:  # noqa: BLE001 - try remaining shutdown cleanup safely
                        try:
                            await conn.close()
                        except Exception:  # noqa: BLE001 - process shutdown closes its socket
                            application.state.telemetry.log(
                                logging.ERROR, "order.pool_shutdown_discard_failed"
                            )
                await application.state.pool.close(timeout=5)
            if service_name == "user-service" and application.state.user_pool is not None:
                await application.state.user_pool.close(timeout=5)
            if (
                service_name == "index-migration-actor"
                and application.state.migration_pool is not None
            ):
                await application.state.migration_pool.close(timeout=5)
            if application.state.owns_client and application.state.client is not None:
                await application.state.client.aclose()
            application.state.telemetry.shutdown()

    app = FastAPI(title=f"NEXUS {service_name}", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.service_name = service_name
    app.state.demo_mode = env.get("NEXUS_DEMO_MODE", "false").lower() == "true"
    app.state.demo_token = env.get("NEXUS_DEMO_TOKEN", "local-demo-only")
    app.state.telemetry = Telemetry(
        service_name, metric_reader=metric_reader, log_exporter=log_exporter
    )
    app.state.client = http_client
    app.state.owns_client = http_client is None
    app.state.faults = {"payment_null": False, "payco_degraded": False}
    app.state.gateway = {"rate_limit": 10000, "config_generation": 0, "scenario_index": 0}
    app.state.active_scenario = None
    app.state.inc002_enabled = False
    app.state.actor_timeout = False
    app.state.actor_active = 0
    app.state.leaked_connections = []
    app.state.pool = None
    app.state.pool_ready = False
    app.state.order_database_required = bool(env.get("ORDER_DATABASE_DSN"))
    app.state.order_pool_counters = {"requests": 0, "exhausted": 0}
    app.state.pool_factory = pool_factory
    app.state.trigger_result = None
    app.state.inc003_enabled = False
    app.state.inc003_measurements = {}
    app.state.user_pool = None
    app.state.user_pool_ready = False
    app.state.user_database_required = bool(env.get("USER_DATABASE_DSN"))
    app.state.migration_pool = None
    app.state.migration_pool_ready = False
    app.state.migration_database_required = bool(env.get("MIGRATION_DATABASE_DSN"))
    # This lock coordinates lifecycle operations within this service process only.
    app.state.lifecycle_lock = asyncio.Lock()
    app.state.urls = {
        "checkout-service": env.get("CHECKOUT_URL", "http://checkout-service:8000"),
        "order-service": env.get("ORDER_URL", "http://order-service:8000"),
        "payment-service": env.get("PAYMENT_URL", "http://payment-service:8000"),
        "payco-mock": env.get("PAYCO_URL", "http://payco-mock:8000"),
        "inventory-timeout-actor": env.get(
            "INVENTORY_ACTOR_URL", "http://inventory-timeout-actor:8000"
        ),
        "user-service": env.get("USER_URL", "http://user-service:8000"),
        "auth-service": env.get("AUTH_URL", "http://auth-service:8000"),
        "index-migration-actor": env.get(
            "MIGRATION_ACTOR_URL", "http://index-migration-actor:8000"
        ),
    }

    @app.middleware("http")
    async def observe_requests(request: Request, call_next: Any) -> JSONResponse:
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > 16384:
            return JSONResponse({"error": "request_too_large"}, status_code=413)
        route = request.url.path
        parent_context = extract(dict(request.headers))
        start = time.perf_counter()
        status = 500
        with app.state.telemetry.tracer.start_as_current_span(
            f"{request.method} {route}", context=parent_context, kind=SpanKind.SERVER
        ) as span:
            span.set_attribute("http.request.method", request.method)
            span.set_attribute("http.route", route)
            span.set_attribute("service.name", service_name)
            try:
                response = await call_next(request)
                status = response.status_code
                span.set_attribute("http.response.status_code", status)
                if status >= 500:
                    span.set_status(Status(StatusCode.ERROR))
                return response
            except Exception as exc:  # noqa: BLE001 - fail closed at the HTTP boundary
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                app.state.telemetry.log(
                    logging.ERROR, "request.unhandled_error", error_type=type(exc).__name__
                )
                return JSONResponse({"error": "internal_error"}, status_code=500)
            finally:
                instrument_request(
                    app.state.telemetry,
                    request.method,
                    route,
                    status,
                    (time.perf_counter() - start) * 1000,
                )

    def authorized(token: str | None) -> bool:
        return bool(app.state.demo_mode and token == f"Bearer {app.state.demo_token}")

    async def remote_request(
        destination: str,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        scenario: str | None = None,
        control: bool = False,
        timeout_seconds: float = 1.0,
    ) -> httpx.Response:
        base = app.state.urls[destination].rstrip("/")
        parts = urlsplit(base)
        headers = {"content-type": "application/json"}
        if scenario:
            headers["x-nexus-scenario"] = scenario
        if control:
            headers["authorization"] = f"Bearer {app.state.demo_token}"
        url = f"{base}{path}"
        with app.state.telemetry.tracer.start_as_current_span(
            f"HTTP {method} {destination}", kind=SpanKind.CLIENT
        ) as span:
            span.set_attribute("server.address", parts.hostname or destination)
            span.set_attribute("http.request.method", method)
            span.set_attribute("http.route", path)
            carrier: dict[str, str] = {}
            inject(carrier)
            headers.update(carrier)
            try:
                response = await app.state.client.request(
                    method,
                    url,
                    json=body,
                    headers=headers,
                    timeout=httpx.Timeout(timeout_seconds, connect=min(0.5, timeout_seconds)),
                )
                span.set_attribute("http.response.status_code", response.status_code)
                if response.status_code >= 500:
                    span.set_status(Status(StatusCode.ERROR))
                return response
            except httpx.HTTPError as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                raise

    async def internal_control(destination: str, enabled_case: str | None) -> None:
        response = await remote_request(
            destination,
            "POST",
            "/__internal__/scenario",
            body={"case_id": enabled_case},
            control=True,
        )
        if not 200 <= response.status_code < 300:
            raise ControlRejected(destination)

    async def apply_controls(
        destinations: list[str], enabled_case: str | None
    ) -> tuple[list[str], list[str]]:
        completed: list[str] = []
        failed: list[str] = []
        for destination in destinations:
            try:
                await internal_control(destination, enabled_case)
            except (ControlRejected, httpx.HTTPError):
                failed.append(destination)
            else:
                completed.append(destination)
        return completed, failed

    def control_failure(case_id: str, completed: list[str], failed: list[str]) -> JSONResponse:
        return JSONResponse(
            {
                "error": "downstream_control_failed",
                "case_id": case_id,
                "completed_services": completed,
                "failed_services": failed,
                "partial": bool(completed),
            },
            status_code=502,
        )

    @app.get("/health/live")
    async def liveness() -> dict[str, str]:
        return {"status": "alive", "service": service_name}

    @app.get("/health/ready")
    async def readiness() -> dict[str, str]:
        dependencies = {
            "api-gateway": [
                "checkout-service",
                "order-service",
                "payment-service",
                "payco-mock",
                "auth-service",
            ],
            "checkout-service": ["payment-service", "payco-mock"],
            "order-service": ["inventory-timeout-actor"],
            "auth-service": ["user-service"],
        }.get(service_name, [])

        async def healthy(destination: str) -> bool:
            try:
                response = await app.state.client.get(
                    f"{app.state.urls[destination].rstrip('/')}/health/live",
                    timeout=httpx.Timeout(1.0, connect=0.5),
                )
                return response.status_code == 200
            except httpx.HTTPError:
                return False

        async def pool_ready(pool: Any) -> bool:
            if pool is None:
                return False
            try:
                conn = await pool.getconn(timeout=0.5)
            except Exception:  # noqa: BLE001 - readiness fails closed for any pool error
                return False
            try:
                await conn.execute("SELECT 1")
            except Exception:  # noqa: BLE001 - readiness fails closed for any query error
                return False
            finally:
                try:
                    await pool.putconn(conn)
                except Exception:  # noqa: BLE001 - a return failure must not crash readiness
                    return False
            return True

        statuses = await asyncio.gather(*(healthy(name) for name in dependencies))
        ready = all(statuses)
        if service_name == "order-service" and app.state.order_database_required:
            ready = ready and await order_pool_healthy()
        if service_name == "user-service" and app.state.user_database_required:
            # The dropped index is an intentional INC-003 scenario state, so readiness
            # proves read-only database connectivity only, never index presence.
            ready = ready and await pool_ready(app.state.user_pool)
        if service_name == "index-migration-actor" and app.state.migration_database_required:
            ready = ready and await pool_ready(app.state.migration_pool)
        if not ready:
            return JSONResponse({"status": "not_ready", "service": service_name}, status_code=503)
        return {"status": "ready", "service": service_name}

    if service_name == "payment-service":

        @app.post("/api/v1/charge")
        async def charge(request: Request) -> JSONResponse:
            payload = await request.json()
            billing_present = payload.get("billing_address") is not None
            case_id = request.headers.get("x-nexus-scenario", "")
            app.state.telemetry.payments.add(
                1, {"service.name": service_name, "outcome": "attempt"}
            )
            with app.state.telemetry.tracer.start_as_current_span("payment.charge") as span:
                span.set_attribute("nexus.billing_address_present", billing_present)
                if (
                    app.state.faults["payment_null"]
                    and case_id == "INC-001"
                    and not billing_present
                ):
                    exc = ValueError("billing_address was null")
                    span.record_exception(exc)
                    span.set_status(Status(StatusCode.ERROR, "null billing address"))
                    app.state.telemetry.payments.add(
                        1, {"service.name": service_name, "outcome": "failure"}
                    )
                    app.state.telemetry.log(
                        logging.ERROR,
                        "payment.charge_failed",
                        case_id="INC-001",
                        exception_type="ValueError",
                        billing_address_present=False,
                    )
                    return JSONResponse(
                        {"error": "payment_charge_failed", "service": service_name}, status_code=500
                    )
            app.state.telemetry.payments.add(
                1, {"service.name": service_name, "outcome": "success"}
            )
            return JSONResponse({"status": "charged", "service": service_name}, status_code=200)

    elif service_name == "inventory-timeout-actor":

        @app.get("/health/live")
        async def actor_health() -> dict[str, str]:
            return {"status": "alive", "actor": service_name}

        @app.post("/__internal__/scenario")
        async def actor_control(
            payload: dict[str, Any], authorization: str | None = Header(default=None)
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            app.state.actor_timeout = payload.get("case_id") == "INC-002"
            return JSONResponse({"controlled": True})

        @app.get("/__internal__/status")
        async def actor_status(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            return JSONResponse(
                {"timeout_enabled": app.state.actor_timeout, "active": app.state.actor_active}
            )

        @app.get("/api/v1/inventory")
        async def actor_inventory() -> JSONResponse:
            if app.state.actor_active >= 20:
                return JSONResponse({"error": "actor_busy"}, status_code=503)
            app.state.actor_active += 1
            try:
                if app.state.actor_timeout:
                    app.state.telemetry.log(
                        logging.WARNING,
                        "inventory_timeout_actor.delayed",
                        case_id="INC-002",
                        actor="inventory-timeout-actor",
                        actual_harness_delay_ms=300,
                        fixture_logical_latency_ms=30000,
                        provenance="synthetic_harness_actor_observation",
                    )
                    await asyncio.sleep(0.3)
                return JSONResponse({"status": "available", "harness_actor": service_name})
            finally:
                app.state.actor_active -= 1

    elif service_name == "payco-mock":

        @app.post("/api/v1/charge")
        async def payco_charge() -> JSONResponse:
            if app.state.faults["payco_degraded"]:
                app.state.telemetry.log(
                    logging.WARNING,
                    "payco.logical_timeout",
                    case_id="INC-005",
                    logical_latency_ms=30000,
                    timeout_ms=10000,
                    wall_clock_sleep_ms=0,
                )
                return JSONResponse(
                    {
                        "error": "external_dependency_timeout",
                        "dependency": "payco-mock",
                        "logical_latency_ms": 30000,
                        "timeout_ms": 10000,
                        "wall_clock_sleep_ms": 0,
                        "provenance": "synthetic_virtual_observation",
                    },
                    status_code=504,
                )
            return JSONResponse({"status": "approved", "dependency": "payco-mock"})

    elif service_name == "checkout-service":

        @app.post("/api/v1/checkout")
        async def checkout(request: Request) -> JSONResponse:
            payload = await request.json()
            case_id = request.headers.get("x-nexus-scenario", "")
            if case_id == "INC-005":
                app.state.telemetry.payments.add(
                    1, {"service.name": service_name, "outcome": "attempt"}
                )
                with app.state.telemetry.tracer.start_as_current_span(
                    "checkout.payco_dependency"
                ) as span:
                    span.set_attribute("peer.service", "payco-mock")
                    span.set_attribute("nexus.demo.logical_latency_ms", 30000)
                    span.set_attribute("nexus.demo.timeout_ms", 10000)
                    response = await remote_request(
                        "payco-mock", "POST", "/api/v1/charge", body={}, scenario="INC-005"
                    )
                    if response.status_code == 504:
                        span.set_status(Status(StatusCode.ERROR, "logical external timeout"))
                        app.state.telemetry.payco_timeouts.add(
                            1,
                            {
                                "dependency": "payco-mock",
                                "nexus.provenance": "observed_http_504",
                            },
                        )
                        app.state.telemetry.logical_latency.record(
                            30000,
                            {
                                "nexus.case_id": "INC-005",
                                "nexus.provenance": "synthetic_virtual_observation",
                                "nexus.timeout_ms": 10000,
                            },
                        )
                        app.state.telemetry.payments.add(
                            1, {"service.name": service_name, "outcome": "failure"}
                        )
                        app.state.telemetry.log(
                            logging.WARNING,
                            "checkout.external_timeout",
                            case_id="INC-005",
                            dependency="payco-mock",
                            logical_latency_ms=30000,
                            timeout_ms=10000,
                            wall_clock_sleep_ms=0,
                        )
                        record_fixture_rate(
                            app.state.telemetry, "INC-005", "payment_success_rate", 99.5
                        )
                        record_fixture_rate(
                            app.state.telemetry, "INC-005", "payment_success_rate", 12.0
                        )
                        return JSONResponse(
                            {
                                "error": "external_dependency_timeout",
                                "dependency": "payco-mock",
                                "payment_success_rate_before_percent": 99.5,
                                "payment_success_rate_after_percent": 12.0,
                                "timeout_ms": 10000,
                                "logical_latency_ms": 30000,
                                "provenance": "synthetic_virtual_observation",
                            },
                            status_code=504,
                        )
                    app.state.telemetry.payments.add(
                        1, {"service.name": service_name, "outcome": "success"}
                    )
                    return JSONResponse({"status": "checked_out", "payment": response.json()})

            response = await remote_request(
                "payment-service",
                "POST",
                "/api/v1/charge",
                body={"billing_address": payload.get("billing_address")},
                scenario=case_id or None,
            )
            if response.status_code >= 400:
                return JSONResponse(response.json(), status_code=response.status_code)
            return JSONResponse({"status": "checked_out", "payment": response.json()})

    elif service_name == "order-service":

        async def order_pool_healthy() -> bool:
            if not app.state.order_database_required:
                return True
            if not app.state.pool_ready or app.state.pool is None:
                return False
            try:
                conn = await app.state.pool.getconn(timeout=0.1)
                try:
                    await conn.execute("SELECT 1")
                finally:
                    await app.state.pool.putconn(conn)
                return True
            except Exception:  # noqa: BLE001 - readiness fails closed for all DB failures
                app.state.telemetry.log(logging.WARNING, "order.pool_probe_failed")
                return False

        app.state.order_pool_healthy = order_pool_healthy

        @app.post("/__internal__/scenario")
        async def order_control(
            payload: dict[str, Any], authorization: str | None = Header(default=None)
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            if payload.get("case_id") is None:
                app.state.inc002_enabled = False
                failures = 0
                for conn in list(app.state.leaked_connections):
                    try:
                        await app.state.pool.putconn(conn)
                        app.state.leaked_connections.remove(conn)
                    except Exception:  # noqa: BLE001 - report partial recovery and keep retryable state
                        failures += 1
                healthy = failures == 0 and await order_pool_healthy()
                return JSONResponse(
                    {"reset": healthy, "leaked": len(app.state.leaked_connections)},
                    status_code=200 if healthy else 503,
                )
            app.state.inc002_enabled = payload.get("case_id") == "INC-002"
            return JSONResponse({"controlled": True})

        @app.get("/__internal__/pool-status")
        async def pool_status(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            return JSONResponse(
                {
                    "capacity": 20,
                    "checked_out": len(app.state.leaked_connections),
                    "leaked": len(app.state.leaked_connections),
                    "exhausted": app.state.order_pool_counters["exhausted"],
                    "ready": await order_pool_healthy(),
                }
            )

        @app.post("/api/v1/orders")
        async def place_order() -> JSONResponse:
            if not app.state.order_database_required:
                return JSONResponse(
                    {"status": "accepted", "service": "order-service", "order_ref": "demo-order"}
                )
            if not app.state.pool_ready or app.state.pool is None:
                return JSONResponse({"error": "order_unavailable"}, status_code=503)
            try:
                conn = await app.state.pool.getconn(timeout=0.15)
            except PoolTimeout:
                app.state.order_pool_counters["exhausted"] += 1
                app.state.telemetry.log(
                    logging.ERROR,
                    "synthetic fixture-compatible wording: Pool exhausted - Timeout waiting for connection after 30000ms",
                    case_id="INC-002",
                    evidence_id="ev-002-log-pool-exhausted",
                    actual_wait_ms=150,
                    fixture_logical_wait_ms=30000,
                    service_id="svc-003-order",
                    fixture_event_time="2024-01-16T14:35:00Z",
                    fixture_collection_time="2024-01-16T14:45:00Z",
                    provenance="synthetic_fixture_compatible_observation_not_hikaricp_runtime_log",
                )
                return JSONResponse({"error": "order_unavailable"}, status_code=503)
            except Exception:  # noqa: BLE001 - non-exhaustion acquisition failures stay generic and safe
                app.state.telemetry.log(
                    logging.ERROR, "order.pool_acquisition_failed", case_id="INC-002"
                )
                return JSONResponse({"error": "order_unavailable"}, status_code=503)
            app.state.order_pool_counters["requests"] += 1
            retain = False
            try:
                await conn.execute("SELECT 1")
                with app.state.telemetry.tracer.start_as_current_span(
                    "order.inventory_dependency", kind=SpanKind.CLIENT
                ) as span:
                    span.set_attribute("nexus.case_id", "INC-002")
                    span.set_attribute("nexus.actor", "inventory-timeout-actor")
                    span.set_attribute("nexus.evidence_id", "ev-003-trace-inventory-timeout")
                    span.set_attribute("peer.service", "inventory-service")
                    started = time.perf_counter()
                    try:
                        carrier: dict[str, str] = {}
                        inject(carrier)
                        response = await app.state.client.get(
                            f"{app.state.urls['inventory-timeout-actor']}/api/v1/inventory",
                            headers=carrier,
                            timeout=httpx.Timeout(0.05, connect=0.05),
                        )
                    except httpx.TimeoutException:
                        actual_ms = (time.perf_counter() - started) * 1000
                        app.state.telemetry.logical_latency.record(
                            200,
                            {
                                "nexus.case_id": "INC-002",
                                "nexus.evidence_id": "ev-004-metric-inventory-latency",
                                "nexus.provenance": "fixture_compatible_modeled_value",
                            },
                        )
                        app.state.telemetry.logical_latency.record(
                            30000,
                            {
                                "nexus.case_id": "INC-002",
                                "nexus.evidence_id": "ev-004-metric-inventory-latency",
                                "nexus.provenance": "fixture_logical_value",
                            },
                        )
                        app.state.telemetry.log(
                            logging.WARNING,
                            "order.inventory_timeout",
                            case_id="INC-002",
                            evidence_id="ev-003-trace-inventory-timeout",
                            actor="inventory-timeout-actor",
                            actual_order_client_elapsed_ms=actual_ms,
                            actor_delay_ms=300,
                            client_timeout_ms=50,
                            fixture_logical_latency_ms=30000,
                            fixture_event_time="2024-01-16T14:32:00Z",
                            fixture_collection_time="2024-01-16T14:45:00Z",
                            fixture_commit_evidence_id="ev-005-commit-error-handling",
                            provenance="synthetic_harness_observation",
                        )
                        span.set_status(Status(StatusCode.ERROR, "dependency timeout"))
                        retain = app.state.inc002_enabled and len(app.state.leaked_connections) < 20
                        if retain:
                            app.state.leaked_connections.append(conn)
                            span.set_attribute("nexus.connection.returned_to_pool", False)
                            app.state.telemetry.pool_usage.record(
                                len(app.state.leaked_connections),
                                {
                                    "nexus.case_id": "INC-002",
                                    "service.name": "order-service",
                                    "outcome": "leaked",
                                    "nexus.provenance": "actual_harness_pool_state",
                                },
                            )
                            if len(app.state.leaked_connections) == 20:
                                app.state.telemetry.log(
                                    logging.INFO,
                                    "order.pool_saturated",
                                    case_id="INC-002",
                                    evidence_id="ev-001-metric-pool-usage",
                                    used=20,
                                    capacity=20,
                                    fixture_usage_percent=100,
                                    fixture_window_start="2024-01-16T14:30:00Z",
                                    fixture_collection_time="2024-01-16T14:45:00Z",
                                    provenance="synthetic_harness_observation",
                                )
                        return JSONResponse({"error": "order_unavailable"}, status_code=503)
                    if response.status_code >= 500:
                        raise httpx.HTTPStatusError(
                            "dependency failure", request=response.request, response=response
                        )
                return JSONResponse(
                    {"status": "accepted", "service": "order-service", "order_ref": "demo-order"}
                )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - keep internal failures generic at HTTP boundary
                app.state.telemetry.log(logging.ERROR, "order.request_failed", case_id="INC-002")
                return JSONResponse({"error": "order_unavailable"}, status_code=503)
            finally:
                if not retain:
                    try:
                        await app.state.pool.putconn(conn)
                    except Exception:  # noqa: BLE001 - do not replace the safe request response
                        try:
                            await conn.close()
                        except Exception:  # noqa: BLE001 - pool shutdown closes the socket
                            app.state.telemetry.log(
                                logging.ERROR, "order.connection_discard_failed"
                            )

    elif service_name == "user-service":

        async def connection_index_present(conn: Any) -> bool:
            async with conn.cursor() as cursor:
                await cursor.execute(INDEX_PRESENT_SQL)
                row = await cursor.fetchone()
            return bool(row and row[0])

        async def measure_with_connection(conn: Any) -> dict[str, Any]:
            async with conn.cursor() as cursor:
                await cursor.execute(PLAN_SQL, (INC003_SYNTHETIC_EMAIL,))
                plan_row = await cursor.fetchone()
            explain = plan_row[0] if plan_row else None
            samples: list[float] = []
            for _ in range(INC003_QUERY_SAMPLES):
                started = time.perf_counter()
                async with conn.cursor() as cursor:
                    await cursor.execute(LOOKUP_SQL, (INC003_SYNTHETIC_EMAIL,))
                    await cursor.fetchone()
                samples.append((time.perf_counter() - started) * 1000)
            return {
                "plan": classify_plan(explain),
                "plan_node_types": [entry["node_type"] for entry in plan_entries(explain)],
                "explain_timing": plan_timing(explain),
                "timing": summarize_samples(samples),
                "index_present": await connection_index_present(conn),
            }

        async def user_measure_payload() -> dict[str, Any]:
            if not app.state.user_database_required or app.state.user_pool is None:
                raise DemoDatabaseUnavailable
            conn = await app.state.user_pool.getconn(timeout=0.5)
            try:
                return await measure_with_connection(conn)
            finally:
                await app.state.user_pool.putconn(conn)

        async def user_index_present_now() -> bool:
            if not app.state.user_database_required or app.state.user_pool is None:
                raise DemoDatabaseUnavailable
            conn = await app.state.user_pool.getconn(timeout=0.5)
            try:
                return await connection_index_present(conn)
            finally:
                await app.state.user_pool.putconn(conn)

        def record_inc003_measurement(label: str, measured: dict[str, Any]) -> None:
            timing = measured["timing"]
            plan = measured["plan"]
            app.state.telemetry.db_query_duration.record(
                timing["median_ms"],
                {
                    "nexus.case_id": "INC-003",
                    "nexus.query": "select_by_email",
                    "nexus.measurement": label,
                    "service.name": service_name,
                    "nexus.provenance": "actual_harness_measurement",
                },
            )
            if label == "baseline":
                app.state.telemetry.fixture_query_latency.record(
                    5.0,
                    {
                        "nexus.case_id": "INC-003",
                        "nexus.evidence_id": "ev-001-metric-query-latency",
                        "nexus.measurement": "fixture_p99_before",
                        "nexus.provenance": "fixture_compatible_modeled_value",
                    },
                )
                app.state.telemetry.log(
                    logging.INFO,
                    "user.query_baseline_observed",
                    case_id="INC-003",
                    evidence_id="ev-005-baseline-query-perf",
                    query_name="select_by_email",
                    plan=plan,
                    actual_median_ms=round(timing["median_ms"], 3),
                    fixture_measurement="fixture_p99_before",
                    fixture_p50_ms=3,
                    fixture_p95_ms=8,
                    fixture_p99_ms=12,
                    fixture_window_start="2024-01-10T09:00:00Z",
                    fixture_window_end="2024-01-17T09:00:00Z",
                    provenance="derived_fixture_calculation_with_actual_harness_measurement",
                )
                return
            app.state.telemetry.fixture_query_latency.record(
                30000.0,
                {
                    "nexus.case_id": "INC-003",
                    "nexus.evidence_id": "ev-001-metric-query-latency",
                    "nexus.measurement": "fixture_p99_after",
                    "nexus.provenance": "fixture_logical_value",
                },
            )
            app.state.telemetry.log(
                logging.WARNING,
                "user.slow_query_observed",
                case_id="INC-003",
                evidence_ids="ev-001-metric-query-latency,ev-002-log-slow-query",
                query_name="select_by_email",
                plan=plan,
                plan_node_types=", ".join(measured["plan_node_types"]),
                index_name=INC003_INDEX_NAME,
                index_present=measured["index_present"],
                harness_rows=INC003_HARNESS_ROWS,
                fixture_rows=INC003_FIXTURE_ROWS,
                actual_query_duration_ms=round(timing["median_ms"], 3),
                fixture_event_time="2024-01-17T09:02:00Z",
                fixture_collection_time="2024-01-17T09:15:00Z",
                provenance="synthetic_runtime_observation",
            )

        async def probe_statement_denied(conn: Any, statement: str) -> bool:
            """Prove a privilege denial by attempting the statement in a forced rollback."""
            try:
                async with conn.transaction(force_rollback=True):
                    await conn.execute(statement)
            except Exception as exc:
                message = str(exc).lower()
                if (
                    isinstance(exc, PermissionError)
                    or getattr(exc, "sqlstate", None) == "42501"
                    or "permission denied" in message
                    or "insufficient privilege" in message
                    or "must be owner" in message
                ):
                    return True
                raise
            return False

        @app.post("/api/v1/users/lookup")
        async def user_lookup(request: Request) -> JSONResponse:
            payload = await request.json()
            email = payload.get("email")
            if not valid_demo_email(email):
                return JSONResponse({"error": "invalid_lookup_request"}, status_code=400)
            if not app.state.user_database_required or app.state.user_pool is None:
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            scenario = request.headers.get("x-nexus-scenario", "none")
            try:
                conn = await app.state.user_pool.getconn(timeout=0.5)
            except Exception:  # noqa: BLE001 - acquisition failure stays generic
                app.state.telemetry.log(
                    logging.ERROR, "user.pool_acquisition_failed", case_id=scenario
                )
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            try:
                async with conn.cursor() as cursor:
                    await cursor.execute(LOOKUP_SQL, (email,))
                    row = await cursor.fetchone()
                if row is None:
                    app.state.telemetry.log(logging.INFO, "user.lookup_not_found", case_id=scenario)
                    return JSONResponse({"error": "user_not_found"}, status_code=404)
                plan = INDEX_PLAN
                duration_ms = 0.0
                if app.state.inc003_enabled:
                    measured = await measure_with_connection(conn)
                    plan = measured["plan"]
                    duration_ms = measured["timing"]["median_ms"]
                    app.state.inc003_measurements["degraded"] = measured
                    record_inc003_measurement("degraded", measured)
                    # Bounded synthetic amplification: the real sequential scan of the
                    # reduced dataset is milliseconds, so the fixture's 30 s downstream
                    # impact is modelled with an explicit harness delay.
                    await asyncio.sleep(INC003_AMPLIFICATION_SECONDS)
                app.state.telemetry.log(
                    logging.INFO, "user.lookup_succeeded", case_id=scenario, plan=plan
                )
                return JSONResponse(
                    {
                        "service": service_name,
                        "user_ref": str(row[0]),
                        "plan": plan,
                        "query_duration_ms": round(duration_ms, 3),
                    }
                )
            except PlanShapeError:
                app.state.telemetry.log(logging.ERROR, "user.plan_unavailable", case_id=scenario)
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            except Exception:  # noqa: BLE001 - keep internal failures generic at the boundary
                app.state.telemetry.log(logging.ERROR, "user.lookup_failed", case_id=scenario)
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            finally:
                try:
                    await app.state.user_pool.putconn(conn)
                except Exception:  # noqa: BLE001 - do not replace the safe response
                    app.state.telemetry.log(logging.ERROR, "user.connection_return_failed")

        @app.post("/__internal__/query/measure")
        async def query_measure(
            payload: dict[str, Any], authorization: str | None = Header(default=None)
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            label = payload.get("label", "baseline")
            if label not in {"baseline", "degraded"}:
                return JSONResponse({"error": "unsupported_measurement_label"}, status_code=400)
            try:
                measured = await user_measure_payload()
            except PlanShapeError:
                app.state.telemetry.log(logging.ERROR, "user.plan_unavailable", case_id="INC-003")
                return JSONResponse({"error": "plan_unavailable"}, status_code=502)
            except Exception:  # noqa: BLE001 - measurement failure stays generic
                app.state.telemetry.log(logging.ERROR, "user.measure_failed", case_id="INC-003")
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            app.state.inc003_measurements[label] = measured
            record_inc003_measurement(label, measured)
            return JSONResponse(
                {
                    "service": service_name,
                    "label": label,
                    "plan": measured["plan"],
                    "plan_node_types": measured["plan_node_types"],
                    "index_present": measured["index_present"],
                    "timing": measured["timing"],
                    "explain_timing": measured["explain_timing"],
                    "harness_rows": INC003_HARNESS_ROWS,
                    "fixture_rows": INC003_FIXTURE_ROWS,
                    "index_name": INC003_INDEX_NAME,
                }
            )

        @app.get("/__internal__/query/plan")
        async def query_plan(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                measured = await user_measure_payload()
            except PlanShapeError:
                return JSONResponse({"error": "plan_unavailable"}, status_code=502)
            except Exception:  # noqa: BLE001 - plan check failure stays generic
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            return JSONResponse(
                {
                    "plan": measured["plan"],
                    "plan_node_types": measured["plan_node_types"],
                    "index_present": measured["index_present"],
                }
            )

        @app.get("/__internal__/query/status")
        async def query_status(
            authorization: str | None = Header(default=None),
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            if not app.state.user_database_required:
                return JSONResponse(
                    {
                        "service": service_name,
                        "database_configured": False,
                        "database_verified": False,
                        "scenario_enabled": app.state.inc003_enabled,
                        "index_name": INC003_INDEX_NAME,
                        "index_present": None,
                        "measurements": app.state.inc003_measurements,
                        "harness_rows": INC003_HARNESS_ROWS,
                        "fixture_rows": INC003_FIXTURE_ROWS,
                        "samples_per_measurement": INC003_QUERY_SAMPLES,
                    }
                )
            try:
                present = await user_index_present_now()
            except Exception:  # noqa: BLE001 - status reporting stays generic
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            measurements = {
                label: {
                    "plan": measured["plan"],
                    "index_present": measured["index_present"],
                    "median_ms": round(measured["timing"]["median_ms"], 3),
                    "sample_count": int(measured["timing"]["count"]),
                }
                for label, measured in app.state.inc003_measurements.items()
            }
            return JSONResponse(
                {
                    "service": service_name,
                    "database_configured": True,
                    "database_verified": True,
                    "scenario_enabled": app.state.inc003_enabled,
                    "index_name": INC003_INDEX_NAME,
                    "index_present": present,
                    "measurements": measurements,
                    "harness_rows": INC003_HARNESS_ROWS,
                    "fixture_rows": INC003_FIXTURE_ROWS,
                    "samples_per_measurement": INC003_QUERY_SAMPLES,
                }
            )

        @app.get("/__internal__/role-status")
        async def role_status(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            if not app.state.user_database_required or app.state.user_pool is None:
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            try:
                conn = await app.state.user_pool.getconn(timeout=0.5)
            except Exception:  # noqa: BLE001 - acquisition failure stays generic
                return JSONResponse({"error": "user_unavailable"}, status_code=503)
            try:
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT current_user, rolsuper, rolcreatedb, rolcreaterole, "
                        "rolinherit, rolbypassrls "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                    role_row = await cursor.fetchone()
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT has_database_privilege(current_user, current_database(), 'CONNECT'), "
                        "has_schema_privilege(current_user, 'public', 'USAGE'), "
                        "has_schema_privilege(current_user, 'public', 'CREATE'), "
                        "has_function_privilege(current_user, "
                        "'public.nexus_inc003_drop_users_email_index()', 'EXECUTE'), "
                        "has_function_privilege(current_user, "
                        "'public.nexus_inc003_restore_users_email_index()', 'EXECUTE'), "
                        "has_function_privilege(current_user, "
                        "'public.nexus_inc003_analyze_users()', 'EXECUTE')"
                    )
                    boundary_row = await cursor.fetchone()
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT has_table_privilege(current_user, 'public.users', 'SELECT'), "
                        "has_table_privilege(current_user, 'public.users', 'INSERT'), "
                        "has_table_privilege(current_user, 'public.users', 'UPDATE'), "
                        "has_table_privilege(current_user, 'public.users', 'DELETE'), "
                        "has_table_privilege(current_user, 'public.users', 'TRUNCATE'), "
                        "has_table_privilege(current_user, 'public.users', 'REFERENCES'), "
                        "has_table_privilege(current_user, 'public.users', 'TRIGGER'), "
                        "has_table_privilege(current_user, 'public.users', 'MAINTAIN')"
                    )
                    privilege_row = await cursor.fetchone()
                drop_denied = await probe_statement_denied(conn, READER_DROP_PROBE_SQL)
                drop_table_denied = await probe_statement_denied(conn, "DROP TABLE public.users")
                insert_denied = await probe_statement_denied(conn, INSERT_PROBE_SQL)
                update_denied = await probe_statement_denied(
                    conn, "UPDATE public.users SET email = email WHERE false"
                )
                delete_denied = await probe_statement_denied(
                    conn, "DELETE FROM public.users WHERE false"
                )
                create_table_denied = await probe_statement_denied(
                    conn, "CREATE TABLE public.reader_probe_table (id int)"
                )
                unrelated_ddl_denied = await probe_statement_denied(
                    conn, "CREATE INDEX reader_probe_idx ON public.users (email)"
                )
            except Exception:  # noqa: BLE001 - self-check failure stays generic
                return JSONResponse({"error": "role_check_failed"}, status_code=502)
            finally:
                try:
                    await app.state.user_pool.putconn(conn)
                except Exception:  # noqa: BLE001 - do not replace the safe response
                    app.state.telemetry.log(logging.ERROR, "user.connection_return_failed")
            if role_row is None or boundary_row is None or privilege_row is None:
                return JSONResponse({"error": "role_check_failed"}, status_code=502)
            return JSONResponse(
                {
                    "service": service_name,
                    "role": str(role_row[0]),
                    "superuser": bool(role_row[1]),
                    "create_db": bool(role_row[2]),
                    "create_role": bool(role_row[3]),
                    "inherit": bool(role_row[4]),
                    "bypass_rls": bool(role_row[5]),
                    "database_connect_allowed": bool(boundary_row[0]),
                    "schema_usage_allowed": bool(boundary_row[1]),
                    "schema_create_allowed": bool(boundary_row[2]),
                    "drop_index_function_allowed": bool(boundary_row[3]),
                    "restore_index_function_allowed": bool(boundary_row[4]),
                    "analyze_index_function_allowed": bool(boundary_row[5]),
                    "select_allowed": bool(privilege_row[0]),
                    "insert_allowed": bool(privilege_row[1]),
                    "update_allowed": bool(privilege_row[2]),
                    "delete_allowed": bool(privilege_row[3]),
                    "truncate_allowed": bool(privilege_row[4]),
                    "references_allowed": bool(privilege_row[5]),
                    "trigger_allowed": bool(privilege_row[6]),
                    "maintain_allowed": bool(privilege_row[7]),
                    "drop_index_denied": drop_denied,
                    "drop_table_denied": drop_table_denied,
                    "insert_denied": insert_denied,
                    "update_denied": update_denied,
                    "delete_denied": delete_denied,
                    "create_table_denied": create_table_denied,
                    "unrelated_ddl_denied": unrelated_ddl_denied,
                    "probe_rolled_back": True,
                }
            )

    elif service_name == "auth-service":

        @app.get("/__internal__/scenario/status")
        async def auth_scenario_status(
            authorization: str | None = Header(default=None),
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            return JSONResponse(
                {"service": service_name, "scenario_enabled": app.state.inc003_enabled}
            )

        @app.post("/api/v1/login")
        async def login(request: Request) -> JSONResponse:
            payload = await request.json()
            email = payload.get("email")
            if not valid_demo_email(email):
                return JSONResponse({"error": "invalid_login_request"}, status_code=400)
            scenario = request.headers.get("x-nexus-scenario", "none")
            try:
                response = await remote_request(
                    "user-service",
                    "POST",
                    "/api/v1/users/lookup",
                    body={"email": email},
                    scenario=None if scenario == "none" else scenario,
                    timeout_seconds=INC003_AUTH_TIMEOUT_MS / 1000,
                )
            except httpx.TimeoutException:
                app.state.telemetry.log(
                    logging.WARNING,
                    "auth.downstream_timeout",
                    case_id=scenario,
                    downstream_service="user-service",
                    client_timeout_ms=INC003_AUTH_TIMEOUT_MS,
                    provenance="observed_client_timeout_with_synthetic_bound",
                )
                app.state.telemetry.auth_timeouts.add(
                    1,
                    {
                        "nexus.case_id": scenario,
                        "nexus.downstream_service": "user-service",
                        "nexus.provenance": "observed_client_timeout",
                    },
                )
                return JSONResponse(
                    {
                        "error": "user_service_timeout",
                        "service": service_name,
                        "downstream_service": "user-service",
                        "timeout_ms": INC003_AUTH_TIMEOUT_MS,
                        "provenance": "synthetic_harness_timeout_bound",
                    },
                    status_code=504,
                )
            except httpx.HTTPError:
                app.state.telemetry.log(
                    logging.ERROR,
                    "auth.downstream_unavailable",
                    case_id=scenario,
                    downstream_service="user-service",
                )
                return JSONResponse(
                    {"error": "user_service_unavailable", "service": service_name},
                    status_code=502,
                )
            if response.status_code == 404:
                return JSONResponse(
                    {"error": "invalid_credentials", "service": service_name}, status_code=401
                )
            if response.status_code != 200:
                return JSONResponse(
                    {"error": "user_service_unavailable", "service": service_name},
                    status_code=502,
                )
            app.state.telemetry.log(
                logging.INFO,
                "auth.login_completed",
                case_id=scenario,
                downstream_service="user-service",
            )
            return JSONResponse(
                {
                    "status": "authenticated",
                    "service": service_name,
                    "user_ref": response.json().get("user_ref"),
                }
            )

    elif service_name == "index-migration-actor":

        async def migration_probe_denied(conn: Any, statement: str) -> bool:
            """Prove a privilege denial by attempting the statement in a forced rollback.

            Returns True only when the statement is rejected with an
            insufficient-privilege / permission-denied error.  Other errors
            (connection, syntax, etc.) are re-raised so they are not
            mistaken for a successful privilege probe.
            """
            try:
                async with conn.transaction(force_rollback=True):
                    await conn.execute(statement)
            except Exception as exc:
                message = str(exc).lower()
                if (
                    isinstance(exc, PermissionError)
                    or "permission denied" in message
                    or "insufficient privilege" in message
                    or "must be owner" in message
                ):
                    return True
                raise
            return False

        async def migration_status_payload() -> dict[str, Any]:
            if not app.state.migration_database_required:
                return {
                    "service": service_name,
                    "database_configured": False,
                    "database_verified": False,
                    "index_name": INC003_INDEX_NAME,
                    "index_present": None,
                    "table": "public.users",
                    "table_owner": "",
                }
            if app.state.migration_pool is None:
                raise DemoDatabaseUnavailable
            conn = await app.state.migration_pool.getconn(timeout=1.0)
            try:
                async with conn.cursor() as cursor:
                    await cursor.execute(INDEX_PRESENT_SQL)
                    index_row = await cursor.fetchone()
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT pg_get_userbyid(relowner) FROM pg_class "
                        "WHERE oid = 'public.users'::regclass"
                    )
                    owner_row = await cursor.fetchone()
            finally:
                await app.state.migration_pool.putconn(conn)
            return {
                "service": service_name,
                "database_configured": True,
                "database_verified": True,
                "index_name": INC003_INDEX_NAME,
                "index_present": bool(index_row and index_row[0]),
                "table": "public.users",
                "table_owner": str(owner_row[0]) if owner_row else "",
            }

        @app.get("/__internal__/migration/status")
        async def migration_status(
            authorization: str | None = Header(default=None),
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                return JSONResponse(await migration_status_payload())
            except Exception:  # noqa: BLE001 - status reporting stays generic
                return JSONResponse({"error": "migration_unavailable"}, status_code=503)

        @app.post("/__internal__/migration/drop-index")
        async def migration_drop(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                before = await migration_status_payload()
                async with app.state.migration_pool.connection(timeout=1.0) as conn:
                    if before["index_present"]:
                        await conn.execute(DROP_INDEX_SQL)
                after = await migration_status_payload()
            except Exception:  # noqa: BLE001 - migration failure stays generic
                app.state.telemetry.log(
                    logging.ERROR, "migration.index_drop_failed", case_id="INC-003"
                )
                return JSONResponse({"error": "index_drop_failed"}, status_code=502)
            app.state.telemetry.log(
                logging.INFO,
                "migration.index_dropped",
                case_id="INC-003",
                evidence_ids="ev-003-deployment-migration,ev-004-commit-migration",
                change_id="chg-001-deploy-migration-drop-index",
                index_name=INC003_INDEX_NAME,
                dropped=bool(before["index_present"]),
                provenance="synthetic_fixture_observation_with_real_ddl",
            )
            return JSONResponse(
                {
                    "service": service_name,
                    "index_name": INC003_INDEX_NAME,
                    "dropped": bool(before["index_present"]),
                    "index_present": bool(after["index_present"]),
                }
            )

        @app.post("/__internal__/migration/restore-index")
        async def migration_restore(
            authorization: str | None = Header(default=None),
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                before = await migration_status_payload()
                async with app.state.migration_pool.connection(timeout=1.0) as conn:
                    await conn.execute(CREATE_INDEX_SQL)
                    await conn.execute(ANALYZE_SQL)
                after = await migration_status_payload()
            except Exception:  # noqa: BLE001 - migration failure stays generic
                app.state.telemetry.log(
                    logging.ERROR, "migration.index_restore_failed", case_id="INC-003"
                )
                return JSONResponse({"error": "index_restore_failed"}, status_code=502)
            app.state.telemetry.log(
                logging.INFO,
                "migration.index_restored",
                case_id="INC-003",
                index_name=INC003_INDEX_NAME,
                index_created=not bool(before["index_present"]),
                analyzed=True,
                provenance="synthetic_harness_reset_with_real_ddl",
            )
            return JSONResponse(
                {
                    "service": service_name,
                    "index_name": INC003_INDEX_NAME,
                    "created": not bool(before["index_present"]),
                    "index_present": bool(after["index_present"]),
                    "analyzed": True,
                }
            )

        @app.get("/__internal__/role-status")
        async def migration_role_status(
            authorization: str | None = Header(default=None),
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                conn = await app.state.migration_pool.getconn(timeout=1.0)
            except Exception:  # noqa: BLE001 - acquisition failure stays generic
                return JSONResponse({"error": "migration_unavailable"}, status_code=503)
            try:
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT current_user, rolsuper, rolcreatedb, rolcreaterole, "
                        "rolinherit, rolbypassrls "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                    role_row = await cursor.fetchone()
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT has_database_privilege(current_user, current_database(), 'CONNECT'), "
                        "has_schema_privilege(current_user, 'public', 'USAGE'), "
                        "has_schema_privilege(current_user, 'public', 'CREATE')"
                    )
                    boundary_row = await cursor.fetchone()
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT pg_get_userbyid(datdba) FROM pg_database "
                        "WHERE datname = current_database()"
                    )
                    database_row = await cursor.fetchone()
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT relname FROM pg_class c JOIN pg_namespace n "
                        "ON n.oid = c.relnamespace WHERE n.nspname = 'public' "
                        "AND c.relkind IN ('r', 'i') "
                        "AND pg_get_userbyid(c.relowner) = current_user ORDER BY relname"
                    )
                    owned_rows = await cursor.fetchall()
                async with conn.cursor() as cursor:
                    await cursor.execute(
                        "SELECT has_table_privilege(current_user, 'public.users', 'SELECT'), "
                        "has_table_privilege(current_user, 'public.users', 'INSERT'), "
                        "has_table_privilege(current_user, 'public.users', 'UPDATE'), "
                        "has_table_privilege(current_user, 'public.users', 'DELETE'), "
                        "has_table_privilege(current_user, 'public.users', 'MAINTAIN'), "
                        "has_table_privilege(current_user, 'public.users', 'TRUNCATE'), "
                        "has_table_privilege(current_user, 'public.users', 'REFERENCES'), "
                        "has_table_privilege(current_user, 'public.users', 'TRIGGER'), "
                        "has_function_privilege(current_user, "
                        "'public.nexus_inc003_drop_users_email_index()', 'EXECUTE'), "
                        "has_function_privilege(current_user, "
                        "'public.nexus_inc003_restore_users_email_index()', 'EXECUTE'), "
                        "has_function_privilege(current_user, "
                        "'public.nexus_inc003_analyze_users()', 'EXECUTE'), "
                        "has_schema_privilege(current_user, 'public', 'CREATE')"
                    )
                    privilege_row = await cursor.fetchone()
                drop_table_denied = await migration_probe_denied(conn, "DROP TABLE public.users")
                drop_index_denied = await migration_probe_denied(
                    conn, "DROP INDEX public.idx_users_email"
                )
                select_denied = await migration_probe_denied(
                    conn, "SELECT count(*) FROM public.users"
                )
                insert_denied = await migration_probe_denied(
                    conn, "INSERT INTO public.users (email) VALUES ('probe@example.invalid')"
                )
                update_denied = await migration_probe_denied(
                    conn, "UPDATE public.users SET email = email WHERE false"
                )
                delete_denied = await migration_probe_denied(
                    conn, "DELETE FROM public.users WHERE false"
                )
                create_table_denied = await migration_probe_denied(
                    conn, "CREATE TABLE public.probe_table (id int)"
                )
                unrelated_ddl_denied = await migration_probe_denied(
                    conn, "CREATE INDEX unrelated_idx ON public.users (email)"
                )
            except Exception:  # noqa: BLE001 - self-check failure stays generic
                return JSONResponse({"error": "role_check_failed"}, status_code=502)
            finally:
                try:
                    await app.state.migration_pool.putconn(conn)
                except Exception:  # noqa: BLE001 - do not replace the safe response
                    app.state.telemetry.log(logging.ERROR, "migration.connection_return_failed")
            if (
                role_row is None
                or database_row is None
                or boundary_row is None
                or privilege_row is None
            ):
                return JSONResponse({"error": "role_check_failed"}, status_code=502)
            role = str(role_row[0])
            database_owner = str(database_row[0])
            return JSONResponse(
                {
                    "service": service_name,
                    "role": role,
                    "superuser": bool(role_row[1]),
                    "create_db": bool(role_row[2]),
                    "create_role": bool(role_row[3]),
                    "inherit": bool(role_row[4]),
                    "bypass_rls": bool(role_row[5]),
                    "database_owner": database_owner,
                    "owns_database": database_owner == role,
                    "owned_relations": sorted(str(row[0]) for row in owned_rows),
                    "database_connect_allowed": bool(boundary_row[0]),
                    "schema_usage_allowed": bool(boundary_row[1]),
                    "select_allowed": bool(privilege_row[0]),
                    "insert_allowed": bool(privilege_row[1]),
                    "update_allowed": bool(privilege_row[2]),
                    "delete_allowed": bool(privilege_row[3]),
                    "maintain_allowed": bool(privilege_row[4]),
                    "truncate_allowed": bool(privilege_row[5]),
                    "references_allowed": bool(privilege_row[6]),
                    "trigger_allowed": bool(privilege_row[7]),
                    "drop_index_function_allowed": bool(privilege_row[8]),
                    "restore_index_function_allowed": bool(privilege_row[9]),
                    "analyze_index_function_allowed": bool(privilege_row[10]),
                    "schema_create_allowed": bool(privilege_row[11]),
                    "drop_table_denied": drop_table_denied,
                    "drop_index_denied": drop_index_denied,
                    "select_denied": select_denied,
                    "insert_denied": insert_denied,
                    "update_denied": update_denied,
                    "delete_denied": delete_denied,
                    "create_table_denied": create_table_denied,
                    "unrelated_ddl_denied": unrelated_ddl_denied,
                    "probe_rolled_back": True,
                }
            )

    if service_name == "api-gateway":

        @app.get("/__demo__/status")
        async def demo_status() -> JSONResponse:
            return JSONResponse(
                {
                    "demo_mode": app.state.demo_mode,
                    "service": service_name,
                    "rate_limit_per_minute": app.state.gateway["rate_limit"],
                    "scenario_index": app.state.gateway["scenario_index"],
                }
            )

        @app.get("/__demo__/inc002/status")
        async def inc002_status(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                response = await app.state.client.get(
                    f"{app.state.urls['order-service'].rstrip('/')}/__internal__/pool-status",
                    headers={"authorization": f"Bearer {app.state.demo_token}"},
                    timeout=httpx.Timeout(1.0, connect=0.5),
                )
            except httpx.HTTPError:
                return JSONResponse({"error": "order_status_unavailable"}, status_code=502)
            try:
                actor = await app.state.client.get(
                    f"{app.state.urls['inventory-timeout-actor'].rstrip('/')}/__internal__/status",
                    headers={"authorization": f"Bearer {app.state.demo_token}"},
                    timeout=httpx.Timeout(1.0, connect=0.5),
                )
            except httpx.HTTPError:
                return JSONResponse({"error": "actor_status_unavailable"}, status_code=502)
            return JSONResponse(
                response.json()
                | {"actor_timeout_enabled": actor.json().get("timeout_enabled", False)},
                status_code=response.status_code,
            )

        @app.get("/__demo__/inc003/status")
        async def inc003_status(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                return JSONResponse(await inc003_status_payload())
            except (ControlRejected, httpx.HTTPError):
                return JSONResponse({"error": "inc003_status_unavailable"}, status_code=502)

        @app.get("/__demo__/inc003/measurements")
        async def inc003_measurements(
            authorization: str | None = Header(default=None),
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            try:
                status_response = await remote_request(
                    "user-service",
                    "GET",
                    "/__internal__/query/status",
                    control=True,
                    timeout_seconds=5.0,
                )
            except httpx.HTTPError:
                return JSONResponse(
                    {"error": "inc003_measurement_status_unavailable"}, status_code=502
                )
            if status_response.status_code != 200:
                return JSONResponse(
                    {"error": "inc003_measurement_status_unavailable"}, status_code=502
                )
            try:
                status_body = status_response.json()
            except ValueError:
                return JSONResponse(
                    {"error": "inc003_measurement_status_unavailable"}, status_code=502
                )
            if not isinstance(status_body, dict):
                return JSONResponse(
                    {"error": "inc003_measurement_status_unavailable"}, status_code=502
                )
            measurements = status_body.get("measurements")
            if not isinstance(measurements, dict):
                return JSONResponse(
                    {"error": "inc003_measurement_status_unavailable"}, status_code=502
                )
            scenario_enabled = status_body.get("scenario_enabled")
            if not isinstance(scenario_enabled, bool):
                return JSONResponse(
                    {"error": "inc003_measurement_status_unavailable"}, status_code=502
                )
            return JSONResponse(
                {
                    "measurements": measurements,
                    "scenario_enabled": scenario_enabled,
                }
            )

        def finalize_trigger(case_id: str, payload: dict[str, Any]) -> JSONResponse:
            result = payload | {"duplicate_request": False}
            app.state.active_scenario = case_id
            app.state.trigger_result = result
            return JSONResponse(result)

        async def inc003_status_payload() -> dict[str, Any]:
            status_response = await remote_request(
                "user-service",
                "GET",
                "/__internal__/query/status",
                control=True,
                timeout_seconds=5.0,
            )
            plan_response = await remote_request(
                "user-service",
                "GET",
                "/__internal__/query/plan",
                control=True,
                timeout_seconds=30.0,
            )
            migration_response = await remote_request(
                "index-migration-actor",
                "GET",
                "/__internal__/migration/status",
                control=True,
                timeout_seconds=5.0,
            )
            if status_response.status_code != 200 or plan_response.status_code != 200:
                raise ControlRejected("user-service")
            if migration_response.status_code != 200:
                raise ControlRejected("index-migration-actor")
            status_body = status_response.json()
            plan_body = plan_response.json()
            migration_body = migration_response.json()
            return {
                "case_id": "INC-003",
                "index_name": INC003_INDEX_NAME,
                "scenario_enabled": bool(status_body.get("scenario_enabled")),
                "index_present": bool(plan_body.get("index_present")),
                "plan": plan_body.get("plan"),
                "plan_node_types": plan_body.get("plan_node_types", []),
                "measurements": status_body.get("measurements", {}),
                "harness_rows": status_body.get("harness_rows"),
                "fixture_rows": status_body.get("fixture_rows"),
                "samples_per_measurement": status_body.get("samples_per_measurement"),
                "table_owner": migration_body.get("table_owner"),
                "migration_index_present": bool(migration_body.get("index_present")),
            }

        def response_object(response: httpx.Response) -> dict[str, Any] | None:
            try:
                payload = response.json()
            except ValueError:
                return None
            return payload if isinstance(payload, dict) else None

        @app.get("/__demo__/inc003/roles")
        async def inc003_roles(
            authorization: str | None = Header(default=None),
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            roles: dict[str, dict[str, Any]] = {}
            for destination, role_name in (
                ("user-service", "reader"),
                ("index-migration-actor", "migration_actor"),
            ):
                try:
                    response = await remote_request(
                        destination,
                        "GET",
                        "/__internal__/role-status",
                        control=True,
                        timeout_seconds=5.0,
                    )
                except httpx.HTTPError:
                    return JSONResponse({"error": f"{role_name}_role_check_unavailable"}, 502)
                payload = response_object(response)
                if response.status_code != 200 or payload is None:
                    return JSONResponse({"error": f"{role_name}_role_check_failed"}, 502)
                roles[role_name] = payload
            return JSONResponse(roles)

        async def restore_inc003_index() -> dict[str, Any]:
            response = await remote_request(
                "index-migration-actor",
                "POST",
                "/__internal__/migration/restore-index",
                control=True,
                timeout_seconds=60.0,
            )
            if response.status_code != 200:
                raise ControlRejected("index-migration-actor")
            payload = response_object(response)
            if payload is None or payload.get("index_present") is not True:
                raise ControlRejected("index-migration-actor")
            return payload

        async def verify_inc003_restored_state(completed: list[str], failed: list[str]) -> None:
            async def check(
                destination: str,
                path: str,
                component: str,
                verify: Callable[[dict[str, Any]], bool],
                *,
                timeout_seconds: float = 5.0,
            ) -> None:
                try:
                    response = await remote_request(
                        destination,
                        "GET",
                        path,
                        control=True,
                        timeout_seconds=timeout_seconds,
                    )
                except httpx.HTTPError:
                    failed.append(component)
                    return
                payload = response_object(response)
                if response.status_code != 200 or payload is None or not verify(payload):
                    failed.append(component)
                else:
                    completed.append(component)

            await check(
                "index-migration-actor",
                "/__internal__/migration/status",
                "index-migration-actor:index-present",
                lambda payload: (
                    payload.get("database_configured") is True
                    and payload.get("database_verified") is True
                    and payload.get("index_present") is True
                ),
            )
            await check(
                "user-service",
                "/__internal__/query/status",
                "user-service:state-restored",
                lambda payload: (
                    payload.get("database_configured") is True
                    and payload.get("database_verified") is True
                    and payload.get("scenario_enabled") is False
                    and payload.get("index_present") is True
                    and payload.get("measurements") == {}
                ),
            )
            await check(
                "user-service",
                "/__internal__/query/plan",
                "user-service:healthy-plan",
                lambda payload: (
                    payload.get("plan") == INDEX_PLAN and payload.get("index_present") is True
                ),
                timeout_seconds=30.0,
            )
            await check(
                "auth-service",
                "/__internal__/scenario/status",
                "auth-service:scenario-disabled",
                lambda payload: payload.get("scenario_enabled") is False,
            )
            for destination in ("user-service", "auth-service"):
                await check(
                    destination,
                    "/health/ready",
                    f"{destination}:health",
                    lambda payload, service=destination: (
                        payload.get("status") == "ready" and payload.get("service") == service
                    ),
                )

        async def execute_inc003_trigger() -> JSONResponse:
            completed: list[str] = []
            failed: list[str] = []
            dropped = False

            async def restore_after_failure() -> None:
                nonlocal dropped
                index_absent = True
                try:
                    status = await remote_request(
                        "index-migration-actor",
                        "GET",
                        "/__internal__/migration/status",
                        control=True,
                        timeout_seconds=5.0,
                    )
                    if status.status_code == 200:
                        status_body = response_object(status)
                        if (
                            status_body is not None
                            and status_body.get("database_configured") is True
                            and status_body.get("database_verified") is True
                            and type(status_body.get("index_present")) is bool
                        ):
                            index_absent = not status_body["index_present"]
                except httpx.HTTPError:
                    pass

                if index_absent:
                    dropped = True
                try:
                    disabled, disable_failed = await apply_controls(
                        ["user-service", "auth-service"], None
                    )
                    for d in disabled:
                        if d not in completed:
                            completed.append(d)
                    for f in disable_failed:
                        if f not in failed:
                            failed.append(f)
                except Exception:  # noqa: BLE001
                    if "user-service" not in failed:
                        failed.append("user-service:restore-disable")
                    if "auth-service" not in failed:
                        failed.append("auth-service:restore-disable")

                restore_failed = False
                if index_absent:
                    try:
                        await restore_inc003_index()
                    except (ControlRejected, httpx.HTTPError, ValueError):
                        restore_failed = True
                        app.state.telemetry.log(
                            logging.ERROR,
                            "migration.failed_trigger_restore_failed",
                            case_id="INC-003",
                        )

                before_verification_failures = len(failed)
                await verify_inc003_restored_state(completed, failed)
                if (
                    restore_failed
                    and "index-migration-actor:index-present" in failed
                    and "index-migration-actor:restore" not in failed
                ):
                    failed.append("index-migration-actor:restore")
                if len(failed) == before_verification_failures:
                    dropped = False

            # 1. Capture the real baseline plan while the index is known to exist.
            try:
                baseline_response = await remote_request(
                    "user-service",
                    "POST",
                    "/__internal__/query/measure",
                    body={"label": "baseline"},
                    control=True,
                    timeout_seconds=30.0,
                )
            except httpx.HTTPError:
                failed.append("user-service:baseline")
                return control_failure("INC-003", completed, failed)
            if baseline_response.status_code != 200:
                failed.append("user-service:baseline")
                return control_failure("INC-003", completed, failed)
            baseline = baseline_response.json()
            if baseline.get("plan") != INDEX_PLAN or baseline.get("index_present") is not True:
                failed.append("user-service:baseline-plan")
                return control_failure("INC-003", completed, failed)
            completed.append("user-service:baseline-plan")

            # 2. Verify the index exists before the migration runs.
            try:
                before = await remote_request(
                    "index-migration-actor",
                    "GET",
                    "/__internal__/migration/status",
                    control=True,
                    timeout_seconds=5.0,
                )
            except httpx.HTTPError:
                failed.append("index-migration-actor:index-present")
                return control_failure("INC-003", completed, failed)
            if before.status_code != 200 or before.json().get("index_present") is not True:
                failed.append("index-migration-actor:index-present")
                return control_failure("INC-003", completed, failed)
            completed.append("index-migration-actor:index-present")

            # 3. Drop the index through the private migration controller only.
            try:
                drop = await remote_request(
                    "index-migration-actor",
                    "POST",
                    "/__internal__/migration/drop-index",
                    control=True,
                    timeout_seconds=30.0,
                )
            except httpx.HTTPError:
                failed.append("index-migration-actor:drop")
                await restore_after_failure()
                return control_failure("INC-003", completed, failed)
            drop_body = response_object(drop)
            if (
                drop.status_code != 200
                or drop_body is None
                or drop_body.get("dropped") is not True
                or drop_body.get("index_present") is not False
            ):
                failed.append("index-migration-actor:drop")
                await restore_after_failure()
                return control_failure("INC-003", completed, failed)
            dropped = True
            completed.append("index-migration-actor:drop")

            # 4. Verify the index is absent after the migration.
            try:
                after = await remote_request(
                    "index-migration-actor",
                    "GET",
                    "/__internal__/migration/status",
                    control=True,
                    timeout_seconds=5.0,
                )
            except httpx.HTTPError:
                failed.append("index-migration-actor:index-absent")
                await restore_after_failure()
                return control_failure("INC-003", completed, failed)
            after_body = response_object(after)
            if (
                after.status_code != 200
                or after_body is None
                or after_body.get("database_configured") is not True
                or after_body.get("database_verified") is not True
                or after_body.get("index_present") is not False
            ):
                failed.append("index-migration-actor:index-absent")
                await restore_after_failure()
                return control_failure("INC-003", completed, failed)
            completed.append("index-migration-actor:index-absent")

            # 5. Enable observable downstream behavior in the user and auth processes.
            enabled, enable_failed = await apply_controls(
                ["user-service", "auth-service"], "INC-003"
            )
            completed.extend(enabled)
            if enable_failed:
                failed.extend(enable_failed)
                await restore_after_failure()
                return control_failure("INC-003", completed, failed)

            # 6. Emit the synthetic change observations from the fixture metadata.
            app.state.telemetry.log(
                logging.INFO,
                "scenario.synthetic_change_observation",
                case_id="INC-003",
                evidence_ids="ev-003-deployment-migration,ev-004-commit-migration",
                change_id="chg-001-deploy-migration-drop-index",
                change_type="deployment",
                fixture_commit_reference="mno345pqr678",
                deployment_id="deploy-791",
                service_id="svc-004-user",
                downstream_service_id="svc-005-auth",
                service_name="user-service",
                downstream_service_name="auth-service",
                index_name=INC003_INDEX_NAME,
                occurred_at="2024-01-17T08:45:00Z",
                commit_occurred_at="2024-01-16T14:00:00Z",
                deployed_by="ci-bot",
                provenance="synthetic_fixture_observation_not_provider_data",
            )

            # 7. Report the completed and failed components with the measured baseline.
            return finalize_trigger(
                "INC-003",
                {
                    "case_id": "INC-003",
                    "triggered": True,
                    "fault_service": "user-service",
                    "downstream_service": "auth-service",
                    "service_id": "svc-004-user",
                    "downstream_service_id": "svc-005-auth",
                    "index_name": INC003_INDEX_NAME,
                    "change_id": "chg-001-deploy-migration-drop-index",
                    "deployment_id": "deploy-791",
                    "commit_sha": "mno345pqr678",
                    "baseline_plan": baseline.get("plan"),
                    "index_present_after_drop": False,
                    "harness_rows": baseline.get("harness_rows"),
                    "fixture_rows": baseline.get("fixture_rows"),
                    "completed_components": completed,
                    "failed_components": failed,
                    "provenance": "synthetic_harness_assumptions",
                },
            )

        async def reset_inc003() -> tuple[list[str], list[str]]:
            """Disable behavior, restore the index, prove a healthy plan, clear and verify state.

            Always attempts every independent cleanup action even when one fails.
            Restoration is attempted regardless of whether disabling services succeeds.
            """
            completed: list[str] = []
            failed: list[str] = []

            # 1. Disable user-service and auth-service; accumulate outcomes.
            disabled, disable_failed = await apply_controls(["user-service", "auth-service"], None)
            completed.extend(disabled)
            failed.extend(disable_failed)

            # 2. Attempt restoration even if service disablement failed. The
            # response is advisory; the following database and plan checks prove state.
            try:
                await restore_inc003_index()
            except (ControlRejected, httpx.HTTPError, ValueError):
                app.state.telemetry.log(
                    logging.ERROR, "migration.reset_restore_response_failed", case_id="INC-003"
                )

            # 3. Independently prove DB state, user-service state, a healthy plan,
            # and both service health checks before considering cleanup complete.
            await verify_inc003_restored_state(completed, failed)

            return completed, failed

        async def execute_trigger(case_id: str) -> JSONResponse:
            if app.state.active_scenario == case_id and app.state.trigger_result is not None:
                return JSONResponse(app.state.trigger_result | {"duplicate_request": True})

            def triggered(payload: dict[str, Any]) -> JSONResponse:
                return finalize_trigger(case_id, payload)

            if case_id == "INC-001":
                completed, failed = await apply_controls(["payment-service"], case_id)
                if failed:
                    return control_failure(case_id, completed, failed)
                record_fixture_rate(app.state.telemetry, case_id, "payment_error_rate", 0.1)
                record_fixture_rate(app.state.telemetry, case_id, "payment_error_rate", 12.0)
                app.state.telemetry.log(
                    logging.INFO,
                    "scenario.synthetic_change_observation",
                    case_id=case_id,
                    change_id="chg-001-deploy-payment-v231",
                    fixture_commit_reference="abc123def456",
                    version="2.3.1",
                    occurred_at="2024-01-15T09:55:00Z",
                    provenance="synthetic_fixture_observation_not_provider_data",
                )
                return triggered(
                    {
                        "case_id": case_id,
                        "triggered": True,
                        "fault_service": "payment-service",
                        "metric": {
                            "before_percent": 0.1,
                            "after_percent": 12,
                            "window": "synthetic 5-minute evidence window",
                        },
                        "source_discrepancy": "fixture symptom says 2 minutes; ev-001-metric-error-rate says 5 minutes",
                        "change_observation": "synthetic; no Git/deployment provider queried",
                    }
                )
            if case_id == "INC-002":
                completed, failed = await apply_controls(["inventory-timeout-actor"], case_id)
                if failed:
                    return control_failure(case_id, completed, failed)
                order_done, order_failed = await apply_controls(["order-service"], case_id)
                completed.extend(order_done)
                failed.extend(order_failed)
                if failed:
                    return control_failure(case_id, completed, failed)
                app.state.telemetry.log(
                    logging.INFO,
                    "scenario.synthetic_change_observation",
                    case_id=case_id,
                    evidence_ids="ev-005-commit-error-handling,ev-006-deployment-order-v142",
                    change_id="chg-001-deploy-order-v142",
                    fixture_commit_reference="ghi789jkl012",
                    deployment_id="deploy-790",
                    service_id="svc-003-order",
                    version="1.4.2",
                    deployed_by="ci-bot",
                    occurred_at="2024-01-16T14:00:00Z",
                    commit_occurred_at="2024-01-15T10:00:00Z",
                    provenance="synthetic_fixture_observation_not_provider_data",
                )
                app.state.telemetry.log(
                    logging.INFO,
                    "order.pool_baseline",
                    case_id=case_id,
                    evidence_id="ev-001-metric-pool-usage",
                    fixture_baseline_percent=40,
                    fixture_compatible_used=8,
                    actual_harness_used=0,
                    capacity=20,
                    fixture_window_start="2024-01-16T14:30:00Z",
                    fixture_collection_time="2024-01-16T14:45:00Z",
                    provenance="synthetic_fixture_compatible_observation",
                )
                app.state.telemetry.pool_usage.record(
                    0,
                    {
                        "nexus.case_id": "INC-002",
                        "service.name": "order-service",
                        "outcome": "baseline",
                        "nexus.provenance": "actual_harness_pool_state",
                    },
                )
                app.state.telemetry.pool_usage.record(
                    8,
                    {
                        "nexus.case_id": "INC-002",
                        "service.name": "order-service",
                        "outcome": "fixture_baseline",
                        "nexus.provenance": "fixture_compatible_modeled_value",
                    },
                )
                return triggered(
                    {
                        "case_id": case_id,
                        "triggered": True,
                        "fault_service": "order-service",
                        "actor": "inventory-timeout-actor",
                        "capacity": 20,
                        "fixture_timeout_ms": 30000,
                        "actual_client_timeout_ms": 50,
                        "actual_actor_delay_ms": 300,
                        "provenance": "synthetic_harness_assumptions",
                    }
                )
            if case_id == "INC-003":
                return await execute_inc003_trigger()
            if case_id == "INC-005":
                completed, failed = await apply_controls(["payco-mock"], case_id)
                if failed:
                    return control_failure(case_id, completed, failed)
                return triggered(
                    {
                        "case_id": case_id,
                        "triggered": True,
                        "path": "checkout-service -> payco-mock",
                        "logical_latency_ms": 30000,
                        "timeout_ms": 10000,
                        "wall_clock_sleep_ms": 0,
                        "changes": "none; fixture has no local change record",
                    }
                )
            app.state.gateway.update(rate_limit=100, scenario_index=0)
            app.state.gateway["config_generation"] += 1
            app.state.telemetry.log(
                logging.WARNING,
                "gateway.synthetic_config_change",
                case_id=case_id,
                previous_value=10000,
                new_value=100,
                unit="requests_per_minute",
                fixture_change_id="chg-001-config-rate-limit",
                config_changed_at="2024-01-20T07:59:00Z",
                fixture_commit_reference="stu901vwx234",
                fixture_commit_time="2024-01-19T15:00:00Z",
                provenance="synthetic_fixture_observation_not_provider_data",
            )
            record_fixture_rate(app.state.telemetry, case_id, "gateway_5xx_rate", 0.0)
            record_fixture_rate(app.state.telemetry, case_id, "gateway_5xx_rate", 95.0)
            return triggered(
                {
                    "case_id": case_id,
                    "triggered": True,
                    "primary_service": "api-gateway",
                    "rate_limit_before": 10000,
                    "rate_limit_after": 100,
                    "fixture_http_5xx_rate_percent": 95,
                    "traffic_model": "5000 logical requests/minute; 100 actual requests stand for 5000 virtual requests",
                    "status_mix_assumption": "95 503, 3 429, 2 forwarded per 100 actual requests; illustrative harness mix, not fixture ratio",
                    "trace_evidence": "supplemental instrumentation; fixture has no trace evidence",
                }
            )

        @app.post("/__demo__/trigger/{case_id}")
        async def trigger(
            case_id: str, authorization: str | None = Header(default=None)
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            if case_id not in CONTROL_CASES:
                return JSONResponse({"error": "unsupported_scenario"}, status_code=404)
            async with app.state.lifecycle_lock:
                return await execute_trigger(case_id)

        async def execute_reset() -> JSONResponse:
            destinations = [
                "inventory-timeout-actor",
                "order-service",
                "payment-service",
                "payco-mock",
            ]
            completed: list[str] = []
            failed: list[str] = []
            for destination in destinations:
                done, errors = await apply_controls([destination], None)
                completed.extend(done)
                failed.extend(errors)

            # Discover actual INC-003 state independently of the gateway lifecycle
            # marker. Explicitly unconfigured services are the only safe skip case.
            inc003_active = app.state.active_scenario == "INC-003"
            inc003_needed = inc003_active
            discovery: dict[str, tuple[httpx.Response | None, dict[str, Any] | None]] = {}
            for destination, path, component in (
                (
                    "user-service",
                    "/__internal__/query/status",
                    "user-service:state-discovery",
                ),
                (
                    "index-migration-actor",
                    "/__internal__/migration/status",
                    "index-migration-actor:state-discovery",
                ),
            ):
                try:
                    response = await remote_request(
                        destination,
                        "GET",
                        path,
                        control=True,
                        timeout_seconds=5.0,
                    )
                except httpx.HTTPError:
                    response = None
                body = response_object(response) if response is not None else None
                valid_state = (
                    response is not None
                    and response.status_code == 200
                    and body is not None
                    and (
                        body.get("database_configured") is True
                        or body.get("database_configured") is False
                    )
                    and (
                        body.get("database_verified") is True
                        or body.get("database_verified") is False
                    )
                )
                if not valid_state:
                    failed.append(component)
                    discovery[destination] = (response, None)
                    continue
                discovery[destination] = (response, body)
                if body["database_configured"] is True:
                    if body["database_verified"] is not True:
                        failed.append(component)
                    else:
                        inc003_needed = True
                if destination == "user-service" and (
                    body.get("scenario_enabled") is True or body.get("index_present") is False
                ):
                    inc003_needed = True
                if destination == "index-migration-actor" and body.get("index_present") is False:
                    inc003_needed = True

            try:
                auth_state_response = await remote_request(
                    "auth-service",
                    "GET",
                    "/__internal__/scenario/status",
                    control=True,
                    timeout_seconds=5.0,
                )
            except httpx.HTTPError:
                auth_state_response = None
            auth_state = (
                response_object(auth_state_response) if auth_state_response is not None else None
            )
            if (
                auth_state_response is None
                or auth_state_response.status_code != 200
                or auth_state is None
                or auth_state.get("service") != "auth-service"
                or type(auth_state.get("scenario_enabled")) is not bool
            ):
                failed.append("auth-service:state-discovery")
            elif auth_state["scenario_enabled"]:
                inc003_needed = True

            auth_health, auth_body = None, None
            try:
                auth_health = await remote_request(
                    "auth-service", "GET", "/health/ready", timeout_seconds=5.0
                )
            except httpx.HTTPError:
                pass
            if auth_health is not None:
                auth_body = response_object(auth_health)
            if (
                auth_health is None
                or auth_health.status_code != 200
                or auth_body is None
                or auth_body.get("service") != "auth-service"
            ):
                failed.append("auth-service:health")

            user_state = discovery["user-service"][1]
            migration_state = discovery["index-migration-actor"][1]
            if (
                user_state is not None
                and migration_state is not None
                and user_state.get("database_configured")
                is not migration_state.get("database_configured")
            ):
                failed.append("inc003:database-configuration-mismatch")

            if inc003_needed:
                inc003_completed, inc003_failed = await reset_inc003()
                completed.extend(inc003_completed)
                failed.extend(inc003_failed)

            if failed:
                return control_failure("reset", completed, failed)

            app.state.gateway.update(rate_limit=10000, scenario_index=0)
            app.state.active_scenario = None
            app.state.trigger_result = None
            return JSONResponse({"reset": True, "rate_limit_per_minute": 10000})

        @app.post("/__demo__/reset")
        async def reset(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            async with app.state.lifecycle_lock:
                return await execute_reset()

        @app.post("/__demo__/simulate/inc-006")
        async def simulate_inc006(authorization: str | None = Header(default=None)) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            if app.state.gateway["rate_limit"] != 100:
                return JSONResponse({"error": "INC-006_not_triggered"}, status_code=409)
            # 100 request units model 5,000 requests/minute at 50 requests per unit.
            # The 503/429 split is a documented deterministic harness assumption.
            counts = {"503": 0, "429": 0, "forwarded": 0}
            for _ in range(100):
                index = app.state.gateway["scenario_index"] % 100
                app.state.gateway["scenario_index"] += 1
                if index < 95:
                    counts["503"] += 1
                elif index < 98:
                    counts["429"] += 1
                else:
                    counts["forwarded"] += 1
            scaled = {key: value * 50 for key, value in counts.items()}
            for status, count in (
                (503, counts["503"]),
                (429, counts["429"]),
                (200, counts["forwarded"]),
            ):
                modeled_class = (
                    "http_429" if status == 429 else "http_5xx" if status >= 500 else "forwarded"
                )
                app.state.telemetry.modeled_rate_decisions.add(
                    count * 50,
                    {
                        "nexus.case_id": "INC-006",
                        "nexus.decision_class": modeled_class,
                        "nexus.provenance": "synthetic_harness_assumption",
                        "http.response.status_code": status,
                    },
                )
            return JSONResponse(
                {
                    "modeled_request_units": 100,
                    "logical_requests": 5000,
                    "logical_requests_per_minute": 5000,
                    "modeled_scaled_status_counts": scaled,
                    "modeled_http_5xx_percent": 95.0,
                    "modeled_http_429_percent": 3.0,
                    "modeled_forwarded_percent": 2.0,
                    "status_mix_is_fixture_fact": False,
                    "telemetry_recorded": "synthetic_model_counts_only; no real requests counted",
                }
            )

        async def gateway_proxy(
            request: Request, destination: str, path: str, body: dict[str, Any]
        ) -> JSONResponse:
            # Capture the admission state once: it must not change when the downstream
            # await yields to a reset or trigger that rewrites the gateway configuration.
            rate_limited = app.state.gateway["rate_limit"] == 100
            if rate_limited:
                index = app.state.gateway["scenario_index"] % 100
                app.state.gateway["scenario_index"] += 1
                if index < 95:
                    record_gateway_http_decision(app.state.telemetry, 503)
                    app.state.telemetry.log(
                        logging.WARNING,
                        "gateway.rate_limit_exceeded",
                        case_id="INC-006",
                        configured_limit_per_minute=100,
                        logical_status=503,
                    )
                    return JSONResponse(
                        {"error": "rate_limit_upstream_unavailable"}, status_code=503
                    )
                if index < 98:
                    record_gateway_http_decision(app.state.telemetry, 429)
                    return JSONResponse({"error": "rate_limit_exceeded"}, status_code=429)
            scenario = request.headers.get("x-nexus-scenario")
            try:
                response = await remote_request(
                    destination, "POST", path, body=body, scenario=scenario
                )
            except httpx.HTTPError:
                if rate_limited:
                    record_gateway_http_decision(app.state.telemetry, 503)
                return JSONResponse({"error": "downstream_unavailable"}, status_code=503)
            if rate_limited:
                record_gateway_http_decision(app.state.telemetry, response.status_code)
            return JSONResponse(response.json(), status_code=response.status_code)

        @app.post("/api/v1/checkout")
        async def gateway_checkout(request: Request) -> JSONResponse:
            payload = await request.json()
            return await gateway_proxy(request, "checkout-service", "/api/v1/checkout", payload)

        @app.post("/api/v1/orders")
        async def gateway_orders(request: Request) -> JSONResponse:
            payload = await request.json()
            return await gateway_proxy(request, "order-service", "/api/v1/orders", payload)

        @app.post("/api/v1/payments")
        async def gateway_payments(request: Request) -> JSONResponse:
            payload = await request.json()
            return await gateway_proxy(request, "payment-service", "/api/v1/charge", payload)

        @app.post("/api/v1/auth/login")
        async def gateway_login(request: Request) -> JSONResponse:
            payload = await request.json()
            return await gateway_proxy(request, "auth-service", "/api/v1/login", payload)

    if service_name != "api-gateway":

        @app.post("/__internal__/scenario")
        async def internal_scenario(
            request: Request, authorization: str | None = Header(default=None)
        ) -> JSONResponse:
            if not authorized(authorization):
                return JSONResponse({"error": "demo_control_not_authorized"}, status_code=403)
            payload = await request.json()
            case_id = payload.get("case_id")
            if service_name == "payment-service":
                app.state.faults["payment_null"] = case_id == "INC-001"
            elif service_name == "payco-mock":
                app.state.faults["payco_degraded"] = case_id == "INC-005"
            elif service_name in {"user-service", "auth-service"}:
                app.state.inc003_enabled = case_id == "INC-003"
                if service_name == "user-service" and case_id is None:
                    app.state.inc003_measurements = {}
            return JSONResponse({"service": service_name, "case_id": case_id, "updated": True})

    return app
