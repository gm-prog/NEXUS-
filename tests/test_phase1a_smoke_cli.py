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
REPEAT_ARGUMENT = 2
FINAL_RESET_ATTEMPT = 2
FAILURE_CLEANUP_RESET_COUNT = 2
REPEAT_SUCCESS_RESET_COUNT = 4


class LifecycleStageError(Exception):
    """Expected failure injected into one smoke lifecycle stage."""


class LifecycleCleanupError(Exception):
    """Expected failure injected into smoke cleanup."""

    def __str__(self) -> str:
        return "cleanup unavailable"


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
