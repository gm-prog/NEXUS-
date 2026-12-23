#!/usr/bin/env python3
# Ruff exceptions are local to this user-facing CLI: it prints results, compares
# HTTP/status literals, and reports assertion detail at the command boundary.
# ruff: noqa: PLR2004, PLW0717, T201, TRY003, TRY300
"""Black-box smoke runner for the loopback-published Phase 1A Compose stack."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from phase1a_collector import wait_for_collector_evidence  # noqa: E402
from phase1a_gateway import gateway_url  # noqa: E402
from phase1a_project import project_name  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Callable

TOKEN = os.environ.get("NEXUS_DEMO_TOKEN", "local-demo-only")
RESET_TIMEOUT_SECONDS = 60.0
INC003_STATUS_TIMEOUT_SECONDS = 35.0
COLLECTOR_LOG_TIMEOUT_SECONDS = 30.0
# The 150 ms auth timeout can return before user-service records the degraded
# measurement. Wait with one monotonic deadline and poll the lightweight
# measurements endpoint at a modest interval so the total wait stays bounded.
INC003_DEGRADED_WAIT_SECONDS = 15.0
INC003_DEGRADED_POLL_INTERVAL_SECONDS = 0.5
PROJECT_NAME = project_name(REPO_ROOT)
COMPOSE = [
    "docker",
    "compose",
    "-f",
    str(REPO_ROOT / "apps/phase1a/compose.yaml"),
    "--project-directory",
    str(REPO_ROOT / "apps/phase1a"),
    "--project-name",
    PROJECT_NAME,
]


def request(
    path: str,
    body: dict[str, Any] | None = None,
    *,
    control: bool = False,
    timeout_seconds: float = 3.0,
) -> tuple[int, dict[str, Any]]:
    data = None if body is None else json.dumps(body).encode()
    headers = {"content-type": "application/json"}
    if control:
        headers["authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(
        os.environ["NEXUS_PHASE1A_URL"] + path,
        data=data,
        headers=headers,
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def wait_ready(timeout: int = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            code, data = request("/health/ready")
            if code == 200 and data.get("service") == "api-gateway":
                return
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.5)
    raise RuntimeError("gateway did not become ready within 120 seconds")


def reset() -> None:
    status, payload = request(
        "/__demo__/reset", {}, control=True, timeout_seconds=RESET_TIMEOUT_SECONDS
    )
    if status != 200 or payload.get("reset") is not True:
        raise AssertionError(f"reset failed: HTTP {status} {payload}")


def run_lifecycle(
    setup: Callable[[], None],
    trigger: Callable[[], Any],
    verify: Callable[[Any], None],
) -> None:
    """Run shared reset/setup/trigger/assertion/cleanup around scenario callbacks."""
    try:
        reset()
        setup()
        result = trigger()
        verify(result)
    except Exception as error:
        try:
            reset()
        except Exception as cleanup_error:
            error.add_note(f"Lifecycle cleanup also failed: {cleanup_error}")
        raise
    else:
        reset()


def verify_inc002(trigger_result: tuple[int, dict[str, Any]]) -> None:
    status, payload = trigger_result
    assert status == 200, payload
    assert payload["fault_service"] == "order-service" and payload["capacity"] == 20, payload
    assert payload["fixture_timeout_ms"] == 30000, payload
    assert payload["actual_client_timeout_ms"] == 50 and payload["actual_actor_delay_ms"] == 300
    for _ in range(20):
        status, body = request("/api/v1/orders", {})
        assert status == 503 and body.get("error") == "order_unavailable", body
    status, state = request("/__demo__/inc002/status", control=True)
    assert status == 200 and state["capacity"] == 20 and state["leaked"] == 20, state
    assert state["ready"] is False, state
    status, body = request("/api/v1/orders", {})
    assert status == 503, body
    _, state = request("/__demo__/inc002/status", control=True)
    assert state["exhausted"] >= 1 and state["leaked"] == 20, state
    reset()
    status, state = request("/__demo__/inc002/status", control=True)
    assert status == 200 and state["leaked"] == 0 and state["ready"] is True, state
    print("PASS INC-002 bounded pool leak, exhaustion, and deterministic reset")


def verify_inc003(trigger_result: tuple[int, dict[str, Any]]) -> None:
    status, payload = trigger_result
    assert status == 200, payload
    assert payload["fault_service"] == "user-service", payload
    assert payload["downstream_service"] == "auth-service", payload
    assert payload["service_id"] == "svc-004-user", payload
    assert payload["downstream_service_id"] == "svc-005-auth", payload
    assert payload["index_name"] == "idx_users_email", payload
    assert payload["change_id"] == "chg-001-deploy-migration-drop-index", payload
    assert payload["deployment_id"] == "deploy-791", payload
    assert payload["commit_sha"] == "mno345pqr678", payload
    assert payload["baseline_plan"] == "index", payload
    assert payload["harness_rows"] == 200000 and payload["fixture_rows"] == 2500000, payload

    # Exercise the real auth -> user call relation; the downstream user lookup is
    # slow enough that auth's bounded client timeout trips.
    status, body = request_with_scenario(
        "/api/v1/auth/login", {"email": "user000042@example.invalid"}, "INC-003"
    )
    assert status == 504, body
    assert body["downstream_service"] == "user-service", body
    assert body["provenance"] == "synthetic_harness_timeout_bound", body

    status, state = wait_for_inc003_degraded_measurement()
    assert state["index_present"] is False, state
    assert state["migration_index_present"] is False, state
    assert state["plan"] == "sequential", state
    assert state["table_owner"] != "nexus_user_migrator", state
    measurements = state["measurements"]
    assert measurements["baseline"]["plan"] == "index", state
    assert measurements["baseline"]["index_present"] is True, state
    assert measurements["degraded"]["plan"] == "sequential", state
    assert measurements["degraded"]["index_present"] is False, state
    assert measurements["degraded"]["median_ms"] > measurements["baseline"]["median_ms"], state
    assert measurements["degraded"]["median_ms"] < 30000, state
    assert state["harness_rows"] == 200000 and state["fixture_rows"] == 2500000, state
    assert state["samples_per_measurement"] == 5, state

    reset()

    status, restored = request(
        "/__demo__/inc003/status",
        control=True,
        timeout_seconds=INC003_STATUS_TIMEOUT_SECONDS,
    )
    assert status == 200, restored
    assert restored["index_present"] is True, restored
    assert restored["plan"] == "index", restored
    assert restored["scenario_enabled"] is False, restored
    assert restored["measurements"] == {}, restored

    verify_inc003_roles()

    status, body = request("/api/v1/auth/login", {"email": "user000042@example.invalid"})
    assert status == 200 and body["status"] == "authenticated", body
    print(
        "PASS INC-003 real index -> Seq Scan -> index plan transition, auth downstream "
        "timeout, and deterministic index restore"
    )


def wait_for_inc003_degraded_measurement() -> tuple[int, dict[str, Any]]:
    """Poll the new lightweight measurements endpoint until the degraded measurement is recorded.

    The auth timeout can return while user-service is still measuring. Only a
    missing degraded measurement is polled. Invalid responses and service
    failures stop immediately with their status code and body.

    The function polls GET /__demo__/inc003/measurements, which proxies the
    user-service lightweight /__internal__/query/status operation without invoking
    the expensive /__internal__/query/plan endpoint. No EXPLAIN ANALYZE or five
    lookup samples are performed.
    """
    deadline = time.monotonic() + INC003_DEGRADED_WAIT_SECONDS
    last_status: int | None = None
    last_state: Any = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(
                "INC-003 degraded measurement was not observed within "
                f"{INC003_DEGRADED_WAIT_SECONDS:g}s; "
                f"last status: HTTP {last_status} {last_state}"
            )
        try:
            status, state = request(
                "/__demo__/inc003/measurements",
                control=True,
                timeout_seconds=min(INC003_STATUS_TIMEOUT_SECONDS, remaining),
            )
        except (OSError, ValueError) as exc:
            raise RuntimeError(
                "INC-003 measurements request failed while waiting for the "
                f"degraded measurement: {type(exc).__name__}: {exc}; "
                f"last status: HTTP {last_status} {last_state}"
            ) from exc
        last_status, last_state = status, state
        # Check the deadline immediately after the request returns. A response
        # that completed after the monotonic acceptance deadline is never
        # accepted, even if it carries a valid degraded measurement.
        if time.monotonic() > deadline:
            raise AssertionError(
                "INC-003 degraded measurement was not observed within "
                f"{INC003_DEGRADED_WAIT_SECONDS:g}s; "
                f"last status: HTTP {last_status} {last_state}"
            )
        if status != 200:
            raise AssertionError(f"INC-003 measurements request failed: HTTP {status} {state}")
        measurements = state.get("measurements") if isinstance(state, dict) else None
        if not isinstance(measurements, dict):
            raise TypeError(f"INC-003 measurements response was invalid: HTTP {status} {state}")
        if "degraded" in measurements:
            # Fetch the full /__demo__/inc003/status once so verify_inc003
            # receives the complete payload (index_present, plan, table_owner,
            # harness_rows, samples_per_measurement, etc.) without polling it.
            status, full_state = request(
                "/__demo__/inc003/status",
                control=True,
                timeout_seconds=INC003_STATUS_TIMEOUT_SECONDS,
            )
            if status != 200 or not isinstance(full_state, dict):
                raise AssertionError(
                    f"INC-003 full status fetch failed after degraded measurement: "
                    f"HTTP {status} {full_state}"
                )
            return status, full_state
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(INC003_DEGRADED_POLL_INTERVAL_SECONDS, remaining))


def verify_inc003_roles() -> None:
    status, roles = request("/__demo__/inc003/roles", control=True)
    assert status == 200, roles
    reader = roles["reader"]
    reader_expected = {
        "role": "nexus_user_reader",
        "superuser": False,
        "create_db": False,
        "create_role": False,
        "inherit": False,
        "bypass_rls": False,
        "database_connect_allowed": True,
        "schema_usage_allowed": True,
        "schema_create_allowed": False,
        "drop_index_function_allowed": False,
        "restore_index_function_allowed": False,
        "analyze_index_function_allowed": False,
        "select_allowed": True,
        "insert_allowed": False,
        "update_allowed": False,
        "delete_allowed": False,
        "truncate_allowed": False,
        "references_allowed": False,
        "trigger_allowed": False,
        "maintain_allowed": False,
        "drop_index_denied": True,
        "drop_table_denied": True,
        "insert_denied": True,
        "update_denied": True,
        "delete_denied": True,
        "create_table_denied": True,
        "unrelated_ddl_denied": True,
        "probe_rolled_back": True,
    }
    assert all(reader.get(key) == value for key, value in reader_expected.items()), reader
    actor = roles["migration_actor"]
    actor_expected = {
        "role": "nexus_user_migrator",
        "superuser": False,
        "create_db": False,
        "create_role": False,
        "inherit": False,
        "bypass_rls": False,
        "owns_database": False,
        "owned_relations": [],
        "database_connect_allowed": True,
        "schema_usage_allowed": True,
        "select_allowed": False,
        "insert_allowed": False,
        "update_allowed": False,
        "delete_allowed": False,
        "maintain_allowed": False,
        "truncate_allowed": False,
        "references_allowed": False,
        "trigger_allowed": False,
        "schema_create_allowed": False,
        "drop_index_function_allowed": True,
        "restore_index_function_allowed": True,
        "analyze_index_function_allowed": True,
        "drop_table_denied": True,
        "drop_index_denied": True,
        "select_denied": True,
        "insert_denied": True,
        "update_denied": True,
        "delete_denied": True,
        "create_table_denied": True,
        "unrelated_ddl_denied": True,
        "probe_rolled_back": True,
    }
    assert all(actor.get(key) == value for key, value in actor_expected.items()), actor
    print("PASS INC-003 live PostgreSQL reader/migration privileges and denied DDL/DML probes")


def run_case(case_id: str) -> None:
    if case_id not in {"INC-001", "INC-002", "INC-003", "INC-005", "INC-006"}:
        raise ValueError(f"unsupported case: {case_id}")

    def setup() -> None:
        if case_id == "INC-005":
            status, _ = request("/api/v1/checkout", {"billing_address": {"synthetic": True}})
            assert status == 200, "healthy checkout should work before fault injection"
        if case_id == "INC-002":
            status, data = request("/api/v1/orders", {})
            assert status == 200 and data.get("service") == "order-service", data

    def trigger() -> tuple[int, dict[str, Any]]:
        return request(f"/__demo__/trigger/{case_id}", {}, control=True)

    def verify(trigger_result: tuple[int, dict[str, Any]]) -> None:
        status, payload = trigger_result
        assert status == 200, payload
        if case_id == "INC-001":
            assert payload["metric"]["window"] == "synthetic 5-minute evidence window", payload
            # The scenario header marks the controlled request; the omitted billing
            # address is not logged.
            status, body = request_with_scenario("/api/v1/checkout", {}, "INC-001")
            assert status == 500 and body.get("service") == "payment-service", body
            print(
                "PASS INC-001 gateway -> checkout -> payment; controlled HTTP 500; "
                "synthetic 5m metric"
            )
        elif case_id == "INC-005":
            assert payload["path"] == "checkout-service -> payco-mock", payload
            status, body = request_with_scenario("/api/v1/checkout", {}, "INC-005")
            assert status == 504, body
            assert body["logical_latency_ms"] == 30000 and body["timeout_ms"] == 10000, body
            assert body["payment_success_rate_before_percent"] == 99.5
            assert body["payment_success_rate_after_percent"] == 12.0
            print("PASS INC-005 direct checkout -> payco-mock; virtual 30s vs 10s timeout")
        elif case_id == "INC-002":
            verify_inc002(trigger_result)
        elif case_id == "INC-003":
            verify_inc003(trigger_result)
        else:
            assert payload["rate_limit_after"] == 100, payload
            status, modeled = request("/__demo__/simulate/inc-006", {}, control=True)
            assert status == 200 and modeled["modeled_http_5xx_percent"] == 95.0, modeled
            statuses: Counter[int] = Counter()
            routes = ["checkout", "orders", "payments"]
            for index in range(100):
                status, _ = request(f"/api/v1/{routes[index % len(routes)]}", {})
                statuses[status] += 1
            assert statuses == Counter({503: 95, 429: 3, 200: 2}), dict(statuses)
            print("PASS INC-006 95/3/2 synthetic model plus separate real HTTP decision sample")

    run_lifecycle(setup, trigger, verify)


def request_with_scenario(
    path: str, body: dict[str, Any], case_id: str
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        os.environ["NEXUS_PHASE1A_URL"] + path,
        data=data,
        headers={"content-type": "application/json", "x-nexus-scenario": case_id},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def verify_topology() -> None:
    status, _ = request("/api/v1/checkout", {"billing_address": {"synthetic": True}})
    assert status == 200, "healthy checkout route failed"
    status, data = request("/api/v1/orders", {})
    assert status == 200 and data["service"] == "order-service", data
    status, data = request("/api/v1/payments", {"billing_address": {"synthetic": True}})
    assert status == 200 and data["service"] == "payment-service", data
    print("PASS healthy gateway routes reach checkout, order, and payment services")


def verify_collector(since: datetime) -> None:
    since_value = since.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def read_current_run_logs() -> str:
        try:
            result = subprocess.run(
                [
                    *COMPOSE,
                    "logs",
                    "--no-color",
                    "--timestamps",
                    "--since",
                    since_value,
                    "otel-collector",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=COLLECTOR_LOG_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "Compose Collector log read exceeded its "
                f"{COLLECTOR_LOG_TIMEOUT_SECONDS:g}-second bound"
            ) from exc
        if result.returncode:
            raise RuntimeError(f"Compose Collector log read failed: {result.stderr[-1000:]}")
        return result.stdout

    found = wait_for_collector_evidence(read_current_run_logs, since=since)
    for signal, services in found.items():
        print(f"PASS Collector {signal}: {', '.join(sorted(services))}")
    print(
        "PASS current-run Collector receipt matches required signal/service pairs, including "
        "INC-002 order-service/inventory-timeout-actor and "
        "INC-003 user-service/auth-service evidence"
    )


def verify_database_ports_private() -> None:
    for service in ("order-postgres", "user-postgres"):
        containers = subprocess.run(
            [*COMPOSE, "ps", "--quiet", service],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if containers.returncode or not containers.stdout.strip():
            raise RuntimeError(
                f"Compose container lookup failed for {service}: {containers.stderr}"
            )
        container_ids = containers.stdout.splitlines()
        if len(container_ids) != 1:
            raise RuntimeError(f"expected one {service} container, found {len(container_ids)}")
        inspected = subprocess.run(
            [
                "docker",
                "inspect",
                "--format={{json .NetworkSettings.Ports}}",
                container_ids[0],
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if inspected.returncode:
            raise RuntimeError(
                f"container port inspection failed for {service}: {inspected.stderr}"
            )
        ports = json.loads(inspected.stdout)
        if not isinstance(ports, dict) or any(
            bindings for bindings in ports.values() if bindings is not None
        ):
            raise AssertionError(f"{service} exposes a host-published port: {ports}")
        print(f"PASS {service} PostgreSQL port is not host-published")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and validate the CLI contract before any network or Docker access."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=["INC-001", "INC-002", "INC-003", "INC-005", "INC-006", "all"],
        default="all",
    )
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--verify-telemetry", action="store_true")
    args = parser.parse_args(argv)
    if args.repeat < 1 or args.repeat > 5:
        parser.error("--repeat must be between 1 and 5")
    # The Collector matrix requires the complete five-scenario demo run; a single-scenario
    # run cannot produce the full signal/service evidence set required for telemetry verification.
    if args.verify_telemetry and args.scenario != "all":
        parser.error(
            "--verify-telemetry requires --scenario all; "
            "the Collector matrix is defined for the complete scenario set"
        )
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        os.environ["NEXUS_PHASE1A_URL"] = gateway_url()
        wait_ready()
        verify_database_ports_private()
        # Set the freshness cutoff immediately before topology/scenario smoke traffic.
        smoke_started_at = datetime.now(UTC)
        if args.scenario == "all":
            verify_topology()
            scenarios = ["INC-001", "INC-002", "INC-003", "INC-005", "INC-006"]
        else:
            scenarios = [args.scenario]
        for repetition in range(args.repeat):
            print(f"Scenario pass {repetition + 1}/{args.repeat}")
            for case_id in scenarios:
                run_case(case_id)
        if args.verify_telemetry:
            verify_collector(smoke_started_at)
        print("Phase 1A smoke checks passed")
        return 0
    except (AssertionError, RuntimeError, OSError, TypeError, ValueError) as error:
        details = [str(error), *getattr(error, "__notes__", [])]
        message = "Phase 1A smoke check failed: " + "\n".join(details)
        print(message, file=sys.stderr)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            annotation = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error title=Phase 1A smoke failure::{annotation}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
