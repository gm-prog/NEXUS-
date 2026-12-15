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


def test_verify_telemetry_is_accepted_for_the_complete_scenario_set() -> None:
    args = parse_args(["--scenario", "all", "--verify-telemetry", "--repeat", "2"])
    assert args.scenario == "all"
    assert args.verify_telemetry is True
    assert args.repeat == REPEAT_ARGUMENT


@pytest.mark.parametrize("scenario", ["INC-001", "INC-005", "INC-006"])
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
