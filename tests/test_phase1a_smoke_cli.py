"""Argument-contract checks for the Phase 1A smoke CLI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import phase1a_smoke
from scripts.phase1a_smoke import parse_args

REPO_ROOT = Path(__file__).resolve().parent.parent
ERROR_EXIT = 2
SUCCESS_STATUS = 200
REPEAT_ARGUMENT = 2
FINAL_RESET_ATTEMPT = 2
FAILURE_CLEANUP_RESET_COUNT = 2
REPEAT_SUCCESS_RESET_COUNT = 4
DEGRADED_POLLS_BEFORE_SUCCESS = 2


class LifecycleStageError(Exception):
    """Expected failure injected into one smoke lifecycle stage."""


class LifecycleCleanupError(Exception):
    """Expected failure injected into smoke cleanup."""

    def __str__(self) -> str:
        return "cleanup unavailable"


class StatusTransportError(OSError):
    """Expected transport failure from the INC-003 status request."""

    def __str__(self) -> str:
        return "connection reset"


def test_verify_telemetry_is_accepted_for_the_complete_scenario_set() -> None:
    args = parse_args(["--scenario", "all", "--verify-telemetry", "--repeat", "2"])
    assert args.scenario == "all"
    assert args.verify_telemetry is True
    assert args.repeat == REPEAT_ARGUMENT


@pytest.mark.parametrize("scenario", ["INC-001", "INC-002", "INC-005", "INC-006"])
def test_verify_telemetry_is_rejected_for_a_single_scenario(
    scenario: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["--scenario", scenario, "--verify-telemetry"])
    assert excinfo.value.code == ERROR_EXIT
    assert "requires --scenario all" in capsys.readouterr().err


def test_single_scenario_run_without_telemetry_is_allowed() -> None:
    args = parse_args(["--scenario", "INC-006"])
    assert args.scenario == "INC-006"
    assert args.verify_telemetry is False


def test_repeat_bounds_are_still_enforced(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        parse_args(["--repeat", "6"])
    assert excinfo.value.code == ERROR_EXIT
    assert "--repeat must be between 1 and 5" in capsys.readouterr().err


def test_cli_rejects_the_contract_before_touching_the_stack() -> None:
    env = {key: value for key, value in os.environ.items() if key != "GITHUB_ACTIONS"}
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            sys.executable,
            "scripts/phase1a_smoke.py",
            "--scenario",
            "INC-005",
            "--verify-telemetry",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env=env,
    )
    assert result.returncode == ERROR_EXIT
    assert "requires --scenario all" in result.stderr
    assert "docker" not in result.stderr.lower()


def test_invalid_arguments_exit_before_gateway_or_network_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_gateway_access() -> str:
        pytest.fail("gateway resolution must not run before argument validation")

    monkeypatch.setattr(phase1a_smoke, "gateway_url", unexpected_gateway_access)
    with pytest.raises(SystemExit) as excinfo:
        phase1a_smoke.main(["--scenario", "INC-001", "--verify-telemetry"])
    assert excinfo.value.code == ERROR_EXIT


class FakeClock:
    """Controlled monotonic clock for bounded-polling tests."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _install_fake_clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    clock = FakeClock()
    monkeypatch.setattr(phase1a_smoke, "time", clock)
    return clock


def test_inc003_smoke_waits_for_degraded_measurement(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _install_fake_clock(monkeypatch)
    # Two-phase: first poll measurements until degraded, then fetch full status once
    measurements_responses = [
        (SUCCESS_STATUS, {"measurements": {"degraded": {"plan": "sequential"}}}),
    ]
    status_responses = [(
        SUCCESS_STATUS, {"index_present": True, "plan": "index", "samples_per_measurement": 5}
    )]
    measurements_idx = 0
    status_idx = 0
    timeouts: list[float] = []

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):
        nonlocal measurements_idx, status_idx
        assert control is True
        if path == "/__demo__/inc003/measurements":
            timeouts.append(timeout_seconds)
            resp = measurements_responses[measurements_idx]
            measurements_idx += 1
            return resp
        if path == "/__demo__/inc003/status":
            resp = status_responses[status_idx]
            status_idx += 1
            return resp
        raise AssertionError

    monkeypatch.setattr(phase1a_smoke, "request", request)
    status, state = phase1a_smoke.wait_for_inc003_degraded_measurement()

    assert status == SUCCESS_STATUS
    assert state["index_present"] is True
    assert state["plan"] == "index"
    # After observing degraded, one full status fetch occurred
    assert status_idx == 1
    expected_timeout = min(
        phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS,
        phase1a_smoke.INC003_DEGRADED_WAIT_SECONDS,
    )
    assert timeouts == [expected_timeout]
    assert clock.sleeps == []


def test_inc003_smoke_polls_until_degraded_measurement_appears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _install_fake_clock(monkeypatch)
    baseline = {"measurements": {"baseline": {"plan": "index"}}}
    degraded = {
        "measurements": {
            "baseline": {"plan": "index"},
            "degraded": {"plan": "sequential"},
        }
    }
    status_after_degraded = {"index_present": True, "plan": "index", "samples_per_measurement": 5}
    measurements_responses = [
        (SUCCESS_STATUS, baseline),
        (SUCCESS_STATUS, baseline),
        (SUCCESS_STATUS, degraded),
    ]
    status_responses = [(SUCCESS_STATUS, status_after_degraded)]
    measurements_idx = 0
    status_idx = 0

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):
        nonlocal measurements_idx, status_idx
        assert control is True
        if path == "/__demo__/inc003/measurements":
            assert timeout_seconds <= phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS
            resp = measurements_responses[measurements_idx]
            measurements_idx += 1
            return resp
        if path == "/__demo__/inc003/status":
            resp = status_responses[status_idx]
            status_idx += 1
            return resp
        raise AssertionError

    monkeypatch.setattr(phase1a_smoke, "request", request)
    status, state = phase1a_smoke.wait_for_inc003_degraded_measurement()

    assert status == SUCCESS_STATUS
    assert state["index_present"] is True
    assert state["plan"] == "index"
    # After observing degraded, one full status fetch occurred
    assert status_idx == 1
    assert all(
        sleep <= phase1a_smoke.INC003_DEGRADED_POLL_INTERVAL_SECONDS for sleep in clock.sleeps
    )
    # Two sleeps before degraded measurement was observed.
    assert clock.sleeps == [
        phase1a_smoke.INC003_DEGRADED_POLL_INTERVAL_SECONDS
    ] * DEGRADED_POLLS_BEFORE_SUCCESS


def test_inc003_smoke_measurement_wait_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _install_fake_clock(monkeypatch)
    latest = {"measurements": {"baseline": {"plan": "index"}}, "marker": "latest"}
    reads = 0
    timeouts: list[float] = []

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):
        nonlocal reads
        reads += 1
        assert path == "/__demo__/inc003/measurements"
        assert control is True
        timeouts.append(timeout_seconds)
        return SUCCESS_STATUS, latest

    monkeypatch.setattr(phase1a_smoke, "request", request)
    with pytest.raises(AssertionError) as excinfo:
        phase1a_smoke.wait_for_inc003_degraded_measurement()

    message = str(excinfo.value)
    assert "not observed within" in message
    assert "marker" in message
    expected_reads = int(
        phase1a_smoke.INC003_DEGRADED_WAIT_SECONDS
        / phase1a_smoke.INC003_DEGRADED_POLL_INTERVAL_SECONDS
    )
    assert reads == expected_reads
    assert clock.now == pytest.approx(phase1a_smoke.INC003_DEGRADED_WAIT_SECONDS)
    assert sum(clock.sleeps) == pytest.approx(phase1a_smoke.INC003_DEGRADED_WAIT_SECONDS)
    assert all(
        sleep <= phase1a_smoke.INC003_DEGRADED_POLL_INTERVAL_SECONDS for sleep in clock.sleeps
    )
    assert all(timeout <= phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS for timeout in timeouts)
    assert timeouts[0] == pytest.approx(
        min(
            phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS,
            phase1a_smoke.INC003_DEGRADED_WAIT_SECONDS,
        )
    )
    assert timeouts[-1] == pytest.approx(phase1a_smoke.INC003_DEGRADED_POLL_INTERVAL_SECONDS)


@pytest.mark.parametrize(
    ("status", "body", "expected_exception", "expected_message"),
    [
        (
            502,
            {"error": "inc003_measurement_status_unavailable"},
            AssertionError,
            "INC-003 measurements request failed: HTTP 502",
        ),
        (
            200,
            {"measurements": None},
            TypeError,
            "INC-003 measurements response was invalid: HTTP 200",
        ),
        (
            200,
            {"error": "missing_measurements"},
            TypeError,
            "INC-003 measurements response was invalid: HTTP 200",
        ),
    ],
)
def test_inc003_smoke_status_failures_keep_diagnostics(
    status: int,
    body: dict[str, object],
    expected_exception: type[Exception],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _install_fake_clock(monkeypatch)
    calls = 0

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):
        nonlocal calls
        calls += 1
        assert path == "/__demo__/inc003/measurements"
        assert control is True
        assert timeout_seconds <= phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS
        return status, body

    monkeypatch.setattr(phase1a_smoke, "request", request)
    with pytest.raises(expected_exception) as excinfo:
        phase1a_smoke.wait_for_inc003_degraded_measurement()

    message = str(excinfo.value)
    assert expected_message in message
    assert str(body) in message
    assert calls == 1
    assert clock.sleeps == []


def test_inc003_smoke_status_request_exception_keeps_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _install_fake_clock(monkeypatch)
    calls = 0

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):
        nonlocal calls
        calls += 1
        assert path == "/__demo__/inc003/measurements"
        assert control is True
        assert timeout_seconds <= phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS
        raise StatusTransportError

    monkeypatch.setattr(phase1a_smoke, "request", request)
    with pytest.raises(RuntimeError) as excinfo:
        phase1a_smoke.wait_for_inc003_degraded_measurement()

    message = str(excinfo.value)
    assert "StatusTransportError" in message
    assert "connection reset" in message
    assert "last status: HTTP None" in message
    assert calls == 1
    assert clock.sleeps == []


@pytest.mark.parametrize(
    ("final_status_response", "expected_exception", "expected_message"),
    [
        pytest.param(
            (502, {"error": "inc003_measurement_status_unavailable", "detail": "leak-502"}),
            AssertionError,
            "INC-003 full status fetch failed after degraded measurement: HTTP 502",
            id="http_502",
        ),
        pytest.param(
            (200, ["not", "a", "dictionary"]),
            AssertionError,
            "INC-003 full status fetch failed after degraded measurement: HTTP 200",
            id="non_dict_payload",
        ),
        pytest.param(
            None,
            StatusTransportError,
            "connection reset",
            id="transport_exception",
        ),
    ],
)
def test_inc003_smoke_final_full_status_failures_abort(
    final_status_response: tuple[int, object] | None,
    expected_exception: type[Exception],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _install_fake_clock(monkeypatch)
    paths: list[str] = []
    status_timeouts: list[float] = []

    def request(
        path: str,
        *,
        control: bool = False,
        timeout_seconds: float = 3.0,
    ) -> tuple[int, object]:
        assert control is True
        paths.append(path)
        if path == "/__demo__/inc003/measurements":
            return SUCCESS_STATUS, {"measurements": {"degraded": {"plan": "sequential"}}}
        if path == "/__demo__/inc003/status":
            status_timeouts.append(timeout_seconds)
            if final_status_response is None:
                raise StatusTransportError
            return final_status_response
        raise AssertionError

    monkeypatch.setattr(phase1a_smoke, "request", request)
    with pytest.raises(expected_exception) as excinfo:
        phase1a_smoke.wait_for_inc003_degraded_measurement()

    assert expected_message in str(excinfo.value)
    assert paths == ["/__demo__/inc003/measurements", "/__demo__/inc003/status"]
    assert status_timeouts == [phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS]
    assert clock.sleeps == []


def test_inc003_verify_does_not_emit_pass_when_final_status_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock = _install_fake_clock(monkeypatch)
    trigger_result = (
        SUCCESS_STATUS,
        {
            "fault_service": "user-service",
            "downstream_service": "auth-service",
            "service_id": "svc-004-user",
            "downstream_service_id": "svc-005-auth",
            "index_name": "idx_users_email",
            "change_id": "chg-001-deploy-migration-drop-index",
            "deployment_id": "deploy-791",
            "commit_sha": "mno345pqr678",
            "baseline_plan": "index",
            "harness_rows": 200000,
            "fixture_rows": 2500000,
        },
    )
    paths: list[str] = []
    resets: list[bool] = []

    def request(
        path: str,
        body: dict[str, object] | None = None,
        *,
        control: bool = False,
        timeout_seconds: float = 3.0,
    ) -> tuple[int, object]:
        assert body is None
        assert control is True
        paths.append(path)
        if path == "/__demo__/inc003/measurements":
            return SUCCESS_STATUS, {"measurements": {"degraded": {"plan": "sequential"}}}
        if path == "/__demo__/inc003/status":
            assert timeout_seconds == phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS
            return 502, {"error": "inc003_measurement_status_unavailable"}
        raise AssertionError

    def request_with_scenario(
        path: str, body: dict[str, object], case_id: str
    ) -> tuple[int, dict[str, object]]:
        assert path == "/api/v1/auth/login"
        assert body == {"email": "user000042@example.invalid"}
        assert case_id == "INC-003"
        return 504, {
            "downstream_service": "user-service",
            "provenance": "synthetic_harness_timeout_bound",
        }

    monkeypatch.setattr(phase1a_smoke, "request", request)
    monkeypatch.setattr(phase1a_smoke, "request_with_scenario", request_with_scenario)
    monkeypatch.setattr(phase1a_smoke, "reset", lambda: resets.append(True))
    monkeypatch.setattr(phase1a_smoke, "verify_inc003_roles", lambda: None)

    with pytest.raises(AssertionError) as excinfo:
        phase1a_smoke.verify_inc003(trigger_result)

    assert "INC-003 full status fetch failed after degraded measurement: HTTP 502" in str(
        excinfo.value
    )
    assert paths == ["/__demo__/inc003/measurements", "/__demo__/inc003/status"]
    assert resets == []
    assert clock.sleeps == []
    assert "PASS INC-003" not in capsys.readouterr().out


def test_inc003_smoke_rejects_late_degraded_measurement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A request that completes after the deadline is rejected even with valid degraded data."""
    clock = _install_fake_clock(monkeypatch)
    responses = [(SUCCESS_STATUS, {"measurements": {"degraded": {"plan": "sequential"}}})]

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):  # noqa: ARG001
        assert path == "/__demo__/inc003/measurements"
        assert control is True
        # Advance fake monotonic time beyond the deadline during the request.
        clock.now = phase1a_smoke.INC003_DEGRADED_WAIT_SECONDS + 1.0
        return responses.pop(0)

    monkeypatch.setattr(phase1a_smoke, "request", request)
    with pytest.raises(AssertionError) as excinfo:
        phase1a_smoke.wait_for_inc003_degraded_measurement()

    message = str(excinfo.value)
    assert "not observed within" in message
    assert responses == []


def test_inc003_smoke_accepts_degraded_measurement_at_exact_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A request that completes exactly at the deadline is accepted (inclusive policy)."""
    clock = _install_fake_clock(monkeypatch)
    measurements_responses = [(
        SUCCESS_STATUS, {"measurements": {"degraded": {"plan": "sequential"}}}
    )]
    status_responses = [(
        SUCCESS_STATUS, {"index_present": True, "plan": "index", "samples_per_measurement": 5}
    )]
    measurements_idx = 0
    status_idx = 0

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):  # noqa: ARG001
        nonlocal measurements_idx, status_idx
        assert control is True
        # Advance fake monotonic time to exactly the deadline during the request.
        clock.now = phase1a_smoke.INC003_DEGRADED_WAIT_SECONDS
        if path == "/__demo__/inc003/measurements":
            resp = measurements_responses[measurements_idx]
            measurements_idx += 1
            return resp
        if path == "/__demo__/inc003/status":
            resp = status_responses[status_idx]
            status_idx += 1
            return resp
        raise AssertionError

    monkeypatch.setattr(phase1a_smoke, "request", request)
    status, state = phase1a_smoke.wait_for_inc003_degraded_measurement()

    assert status == SUCCESS_STATUS
    assert state["index_present"] is True
    assert state["plan"] == "index"


def test_inc003_smoke_accepts_degraded_measurement_before_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A request that completes before the deadline and returns degraded may succeed."""
    clock = _install_fake_clock(monkeypatch)
    measurements_responses = [(
        SUCCESS_STATUS, {"measurements": {"degraded": {"plan": "sequential"}}}
    )]
    status_responses = [(
        SUCCESS_STATUS, {"index_present": True, "plan": "index", "samples_per_measurement": 5}
    )]
    measurements_idx = 0
    status_idx = 0

    def request(path: str, *, control: bool = False, timeout_seconds: float = 3.0):  # noqa: ARG001
        nonlocal measurements_idx, status_idx
        assert control is True
        # Advance time partially but remain within the deadline.
        clock.now += 1.0
        if path == "/__demo__/inc003/measurements":
            resp = measurements_responses[measurements_idx]
            measurements_idx += 1
            return resp
        if path == "/__demo__/inc003/status":
            resp = status_responses[status_idx]
            status_idx += 1
            return resp
        raise AssertionError

    monkeypatch.setattr(phase1a_smoke, "request", request)
    status, state = phase1a_smoke.wait_for_inc003_degraded_measurement()

    assert status == SUCCESS_STATUS
    assert state["index_present"] is True
    assert state["plan"] == "index"


def test_inc003_smoke_success_assertions_are_preserved(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    trigger_result = (
        SUCCESS_STATUS,
        {
            "fault_service": "user-service",
            "downstream_service": "auth-service",
            "service_id": "svc-004-user",
            "downstream_service_id": "svc-005-auth",
            "index_name": "idx_users_email",
            "change_id": "chg-001-deploy-migration-drop-index",
            "deployment_id": "deploy-791",
            "commit_sha": "mno345pqr678",
            "baseline_plan": "index",
            "harness_rows": 200000,
            "fixture_rows": 2500000,
        },
    )
    state = {
        "index_present": False,
        "migration_index_present": False,
        "plan": "sequential",
        "table_owner": "nexus_user_reader",
        "measurements": {
            "baseline": {"plan": "index", "index_present": True, "median_ms": 2.0},
            "degraded": {"plan": "sequential", "index_present": False, "median_ms": 25.0},
        },
        "harness_rows": 200000,
        "fixture_rows": 2500000,
        "samples_per_measurement": 5,
    }
    restored = {
        "index_present": True,
        "plan": "index",
        "scenario_enabled": False,
        "measurements": {},
    }
    resets: list[bool] = []

    def request_with_scenario(
        path: str, body: dict[str, object], case_id: str
    ) -> tuple[int, dict[str, object]]:
        assert path == "/api/v1/auth/login"
        assert body == {"email": "user000042@example.invalid"}
        assert case_id == "INC-003"
        return 504, {
            "downstream_service": "user-service",
            "provenance": "synthetic_harness_timeout_bound",
        }

    def request(
        path: str,
        body: dict[str, object] | None = None,
        *,
        control: bool = False,
        timeout_seconds: float = 3.0,
    ) -> tuple[int, dict[str, object]]:
        if path == "/__demo__/inc003/status":
            assert body is None
            assert control is True
            assert timeout_seconds == phase1a_smoke.INC003_STATUS_TIMEOUT_SECONDS
            return SUCCESS_STATUS, restored
        assert path == "/api/v1/auth/login"
        assert body == {"email": "user000042@example.invalid"}
        assert control is False
        return SUCCESS_STATUS, {"status": "authenticated"}

    monkeypatch.setattr(phase1a_smoke, "request", request)
    monkeypatch.setattr(phase1a_smoke, "request_with_scenario", request_with_scenario)
    monkeypatch.setattr(
        phase1a_smoke,
        "wait_for_inc003_degraded_measurement",
        lambda: (SUCCESS_STATUS, state),
    )
    monkeypatch.setattr(phase1a_smoke, "reset", lambda: resets.append(True))
    monkeypatch.setattr(phase1a_smoke, "verify_inc003_roles", lambda: None)

    phase1a_smoke.verify_inc003(trigger_result)

    assert resets == [True]
    assert "PASS INC-003" in capsys.readouterr().out


def test_reset_allows_time_for_database_state_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def request(
        path: str,
        body: dict[str, object],
        *,
        control: bool = False,
        timeout_seconds: float = 3.0,
    ):
        assert path == "/__demo__/reset"
        assert body == {}
        assert control is True
        assert timeout_seconds == phase1a_smoke.RESET_TIMEOUT_SECONDS
        return SUCCESS_STATUS, {"reset": True}

    monkeypatch.setattr(phase1a_smoke, "request", request)
    phase1a_smoke.reset()


@pytest.mark.parametrize("failing_stage", ["setup", "trigger", "verify"])
def test_lifecycle_resets_after_each_failure_stage(
    failing_stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    resets = 0

    def reset() -> None:
        nonlocal resets
        resets += 1

    def stage(name: str):
        def run_stage(*_args):
            if failing_stage == name:
                raise LifecycleStageError

        return run_stage

    monkeypatch.setattr(phase1a_smoke, "reset", reset)
    with pytest.raises(LifecycleStageError):
        phase1a_smoke.run_lifecycle(stage("setup"), stage("trigger"), stage("verify"))
    assert resets == FAILURE_CLEANUP_RESET_COUNT  # initial and finally-path resets


def test_lifecycle_can_repeat_and_cleans_each_successful_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resets = 0
    events: list[str] = []

    def reset() -> None:
        nonlocal resets
        resets += 1

    monkeypatch.setattr(phase1a_smoke, "reset", reset)
    for _ in range(2):
        phase1a_smoke.run_lifecycle(
            lambda: events.append("setup"),
            lambda: events.append("trigger") or {"ok": True},
            lambda result: events.append("verify") if result == {"ok": True} else None,
        )
    assert resets == REPEAT_SUCCESS_RESET_COUNT
    assert events == ["setup", "trigger", "verify"] * 2


def test_lifecycle_reports_cleanup_failure_without_masking_scenario_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resets = 0

    def reset() -> None:
        nonlocal resets
        resets += 1
        if resets == FINAL_RESET_ATTEMPT:
            raise LifecycleCleanupError

    def verify_failure(_result: object) -> None:
        raise LifecycleStageError

    monkeypatch.setattr(phase1a_smoke, "reset", reset)
    with pytest.raises(LifecycleStageError) as excinfo:
        phase1a_smoke.run_lifecycle(
            lambda: None,
            lambda: None,
            verify_failure,
        )
    assert excinfo.value.__notes__ == ["Lifecycle cleanup also failed: cleanup unavailable"]


def test_initial_reset_failure_retries_cleanup_and_preserves_original_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_calls = 0
    partial_state = {"payment-service": True, "payco-mock": True}
    initial_failure = LifecycleStageError()

    def reset() -> None:
        nonlocal reset_calls
        reset_calls += 1
        if reset_calls == 1:
            partial_state["payment-service"] = False
            raise initial_failure
        partial_state.update({"payment-service": False, "payco-mock": False})

    monkeypatch.setattr(phase1a_smoke, "reset", reset)
    with pytest.raises(LifecycleStageError) as excinfo:
        phase1a_smoke.run_lifecycle(lambda: None, lambda: None, lambda _result: None)
    assert excinfo.value is initial_failure
    assert reset_calls == FAILURE_CLEANUP_RESET_COUNT
    assert partial_state == {"payment-service": False, "payco-mock": False}


def test_initial_and_retry_reset_failures_keep_primary_and_cleanup_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_calls = 0
    initial_failure = LifecycleStageError()

    def reset() -> None:
        nonlocal reset_calls
        reset_calls += 1
        if reset_calls == 1:
            raise initial_failure
        raise LifecycleCleanupError

    monkeypatch.setattr(phase1a_smoke, "reset", reset)
    with pytest.raises(LifecycleStageError) as excinfo:
        phase1a_smoke.run_lifecycle(lambda: None, lambda: None, lambda _result: None)
    assert excinfo.value is initial_failure
    assert excinfo.value.__notes__ == ["Lifecycle cleanup also failed: cleanup unavailable"]
    assert reset_calls == FAILURE_CLEANUP_RESET_COUNT


def test_final_cleanup_failure_surfaces_after_successful_scenario(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_calls = 0
    events: list[str] = []

    def reset() -> None:
        nonlocal reset_calls
        reset_calls += 1
        if reset_calls == FINAL_RESET_ATTEMPT:
            raise LifecycleCleanupError
        events.append("reset")

    monkeypatch.setattr(phase1a_smoke, "reset", reset)
    with pytest.raises(LifecycleCleanupError, match="cleanup unavailable"):
        phase1a_smoke.run_lifecycle(
            lambda: events.append("setup"),
            lambda: events.append("trigger") or {"ok": True},
            lambda _result: events.append("verify"),
        )
    assert reset_calls == FINAL_RESET_ATTEMPT
    assert events == ["reset", "setup", "trigger", "verify"]
