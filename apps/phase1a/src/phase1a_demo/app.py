"""Service factory for the independently run Phase 1A HTTP processes."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Mapping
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
}
CONTROL_CASES = {"INC-001", "INC-002", "INC-005", "INC-006"}


class ControlRejected(RuntimeError):
    """A downstream service rejected a demo control request."""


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
                    timeout=httpx.Timeout(1.0, connect=0.5),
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
            "api-gateway": ["checkout-service", "order-service", "payment-service", "payco-mock"],
            "checkout-service": ["payment-service", "payco-mock"],
            "order-service": ["inventory-timeout-actor"],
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

        statuses = await asyncio.gather(*(healthy(name) for name in dependencies))
        if not all(statuses) or (
            service_name == "order-service"
            and app.state.order_database_required
            and not await order_pool_healthy()
        ):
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

        async def execute_trigger(case_id: str) -> JSONResponse:
            if app.state.active_scenario == case_id and app.state.trigger_result is not None:
                return JSONResponse(app.state.trigger_result | {"duplicate_request": True})

            def triggered(payload: dict[str, Any]) -> JSONResponse:
                result = payload | {"duplicate_request": False}
                app.state.active_scenario = case_id
                app.state.trigger_result = result
                return JSONResponse(result)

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
            return JSONResponse({"service": service_name, "case_id": case_id, "updated": True})

    return app
