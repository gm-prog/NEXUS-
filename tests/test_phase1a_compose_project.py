"""Practical checks for checkout-specific Phase 1A Compose project naming."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import phase1a_project
from scripts.phase1a_project import (
    ENV_OVERRIDE,
    canonical_checkout_path,
    normalize_path,
    project_name,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
HASHED_LENGTH = 12


def _environment(**overrides: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != ENV_OVERRIDE}
    env.update(overrides)
    return env


def test_normalize_path_agrees_for_windows_and_posix_spellings() -> None:
    expected = "win:c:/users/name/repo"
    assert normalize_path("C:\\Users\\Name\\Repo", flavor="windows") == expected
    assert normalize_path("/c/Users/Name/Repo", flavor="git-bash") == expected
    assert normalize_path("/mnt/c/Users/Name/Repo", flavor="wsl") == expected
    assert normalize_path("/home/name/repo/", flavor="posix") == "/home/name/repo"
    assert normalize_path("/h/work/Repo", flavor="posix") == "/h/work/Repo"
    assert normalize_path("/mnt/Repo", flavor="posix") == "/mnt/Repo"
    assert normalize_path("/x/Work/Repo", flavor="posix") == "/x/Work/Repo"
    assert normalize_path("/x/Work/Repo", flavor="git-bash") == "win:x:/work/repo"


def test_posix_path_identity_preserves_case_and_distinct_directories() -> None:
    assert normalize_path("/work/Repo", flavor="posix") != normalize_path(
        "/work/repo", flavor="posix"
    )
    assert canonical_checkout_path("/h/Repo", flavor="posix") != canonical_checkout_path(
        "/h/repo", flavor="posix"
    )


def test_runtime_path_flavor_is_detected_from_shell_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(phase1a_project.os, "name", "posix")
    monkeypatch.delenv("MSYSTEM", raising=False)
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.delenv("WSL_INTEROP", raising=False)
    assert normalize_path("/x/Work/Repo") == "/x/Work/Repo"

    monkeypatch.setenv("MSYSTEM", "MINGW64")
    assert normalize_path("/x/Work/Repo") == "win:x:/work/repo"
    monkeypatch.delenv("MSYSTEM")

    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    assert normalize_path("/mnt/c/Work/Repo") == "win:c:/work/repo"


def test_project_name_is_stable_and_valid_for_one_checkout(tmp_path: Path) -> None:
    first = project_name(tmp_path, environ={})
    assert first == project_name(tmp_path, environ={})
    assert first.startswith("nexus-phase1a-")
    suffix = first.removeprefix("nexus-phase1a-")
    assert len(suffix) == HASHED_LENGTH
    assert all(character in "0123456789abcdef" for character in suffix)


def test_project_name_differs_per_checkout(tmp_path: Path) -> None:
    first = tmp_path / "checkout-one"
    second = tmp_path / "checkout-two"
    first.mkdir()
    second.mkdir()
    assert project_name(first, environ={}) != project_name(second, environ={})


def test_windows_git_bash_and_wsl_checkout_names_match() -> None:
    identities = [
        project_name(r"C:\Users\Name\Repo", environ={}, flavor="windows"),
        project_name("/c/Users/Name/Repo", environ={}, flavor="git-bash"),
        project_name("/mnt/c/Users/Name/Repo", environ={}, flavor="wsl"),
    ]
    assert len(set(identities)) == 1


def test_explicit_override_wins_and_invalid_override_fails(tmp_path: Path) -> None:
    override = "nexus-local-check"
    assert project_name(tmp_path, environ={ENV_OVERRIDE: override}) == override
    with pytest.raises(ValueError, match="not a valid Compose project name"):
        project_name(tmp_path, environ={ENV_OVERRIDE: "Invalid Name!"})


def _bash_checkout_path() -> str:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["bash", "-c", "pwd -P"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_environment(),
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_shell_wrapper_prints_a_stable_valid_project_name() -> None:
    def run_project_command() -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["bash", "scripts/phase1a.sh", "project"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            env=_environment(),
        )

    first = run_project_command()
    second = run_project_command()
    assert first.returncode == 0, first.stderr
    assert first.stdout.strip() == second.stdout.strip()
    assert normalize_path(first.stdout.strip()) == first.stdout.strip()
    assert first.stdout.strip().startswith("nexus-phase1a-")


def test_shell_wrapper_and_python_resolver_agree_for_this_checkout() -> None:
    shell_path = normalize_path(_bash_checkout_path())
    if shell_path != canonical_checkout_path(REPO_ROOT):
        pytest.skip(
            "bash sees this checkout through a different filesystem view "
            f"({shell_path}); the same path cannot be hashed identically here"
        )
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["bash", "scripts/phase1a.sh", "project"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_environment(),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == project_name(REPO_ROOT, environ={})


def test_smoke_runner_inherits_the_project_override_from_the_environment() -> None:
    override = "nexus-smoke-inherit-check"
    script = (
        "import sys; sys.path.insert(0, 'scripts'); "
        "import phase1a_smoke; print(phase1a_smoke.PROJECT_NAME); "
        "print('--project-name' in phase1a_smoke.COMPOSE); "
        "print(phase1a_smoke.COMPOSE[-1])"
    )
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_environment(**{ENV_OVERRIDE: override}),
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == override
    assert lines[1] == "True"
    assert lines[2] == override
