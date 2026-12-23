"""Runtime isolation proof using two real Compose projects when Docker is available."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = ROOT / "apps/phase1a/compose.yaml"
BASE_RATE_LIMIT = 10000
TRIGGERED_RATE_LIMIT = 100
ORDER_POOL_CAPACITY = 20
HTTP_SERVICE_UNAVAILABLE = 503


def _compose(project: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(COMPOSE_FILE),
            "--project-directory",
            str(COMPOSE_FILE.parent),
            "--project-name",
            project,
            *args,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def _url(project: str) -> str:
    env = os.environ | {"NEXUS_PHASE1A_COMPOSE_PROJECT": project}
    result = subprocess.run(
        ["python", "scripts/phase1a_gateway.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _json_request(url: str, path: str, *, token: bool = False) -> dict[str, object]:
    headers = {"content-type": "application/json"}
    if token:
        headers["authorization"] = "Bearer local-demo-only"
    request = urllib.request.Request(
        url + path,
        data=b"{}" if token else None,
        headers=headers,
        method="POST" if token else "GET",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def _json_get(url: str, path: str, *, token: bool = False) -> dict[str, object]:
    headers = {"authorization": "Bearer local-demo-only"} if token else {}
    request = urllib.request.Request(url + path, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def _json_post(
    url: str,
    path: str,
    *,
    token: bool = False,
    timeout_seconds: float = 5.0,
) -> tuple[int, dict[str, object]]:
    headers = {"content-type": "application/json"}
    if token:
        headers["authorization"] = "Bearer local-demo-only"
    request = urllib.request.Request(url + path, data=b"{}", headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def _teardown_projects(projects: tuple[str, str]) -> None:
    failures: list[str] = []
    for project in projects:
        stopped = _compose(project, "down", "--remove-orphans", "--volumes")
        if stopped.returncode:
            failures.append(f"teardown failed for {project}: {stopped.stdout}{stopped.stderr}")
    for project in projects:
        remaining = _compose(project, "ps", "--all", "--quiet")
        if remaining.returncode:
            failures.append(
                f"container check failed for {project}: {remaining.stdout}{remaining.stderr}"
            )
        elif remaining.stdout.strip():
            failures.append(f"containers remain in Compose project {project}: {remaining.stdout}")
        volumes = _project_volumes(project)
        if volumes.returncode:
            failures.append(f"volume check failed for {project}: {volumes.stdout}{volumes.stderr}")
        elif volumes.stdout.strip():
            failures.append(f"named volumes remain in Compose project {project}: {volumes.stdout}")
    assert not failures, "\n".join(failures)


def _project_volumes(project: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "docker",
            "volume",
            "ls",
            "--quiet",
            "--filter",
            f"label=com.docker.compose.project={project}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def _container_snapshot() -> set[str]:
    result = subprocess.run(
        ["docker", "ps", "--all", "--quiet"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return set(result.stdout.splitlines())


def _run_with_teardown(projects: tuple[str, str], check: Callable[[], None]) -> None:
    try:
        check()
    except BaseException as test_error:
        try:
            _teardown_projects(projects)
        except (AssertionError, OSError, subprocess.SubprocessError) as cleanup_error:
            test_error.add_note(f"Cleanup also failed:\n{cleanup_error}")
        raise
    else:
        _teardown_projects(projects)


def _verify_inc002_project_isolation(url_a: str, url_b: str) -> None:
    _json_post(url_b, "/__demo__/trigger/INC-002", token=True)
    state_b = _json_get(url_b, "/__demo__/inc002/status", token=True)
    state_a = _json_get(url_a, "/__demo__/inc002/status", token=True)
    assert state_b["actor_timeout_enabled"] is True
    assert state_a["actor_timeout_enabled"] is False
    for _ in range(ORDER_POOL_CAPACITY):
        status, _ = _json_post(url_b, "/api/v1/orders")
        assert status == HTTP_SERVICE_UNAVAILABLE
    state_b = _json_get(url_b, "/__demo__/inc002/status", token=True)
    state_a = _json_get(url_a, "/__demo__/inc002/status", token=True)
    assert state_b["leaked"] == ORDER_POOL_CAPACITY and state_b["ready"] is False
    assert state_a["leaked"] == 0 and state_a["ready"] is True
    _json_post(url_b, "/__demo__/reset", token=True, timeout_seconds=60.0)
    state_b = _json_get(url_b, "/__demo__/inc002/status", token=True)
    assert state_b["leaked"] == 0 and state_b["ready"] is True
    assert state_b["actor_timeout_enabled"] is False
    assert _json_get(url_a, "/__demo__/inc002/status", token=True)["leaked"] == 0


def test_teardown_failure_does_not_replace_integration_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = AssertionError("integration assertion failed")
    cleanup = AssertionError("teardown failed for project-a")

    def fail_cleanup(_projects: tuple[str, str]) -> None:
        raise cleanup

    def fail_integration() -> None:
        raise original

    monkeypatch.setattr(
        sys.modules[__name__],
        "_teardown_projects",
        fail_cleanup,
    )

    with pytest.raises(AssertionError, match="integration assertion failed") as excinfo:
        _run_with_teardown(("project-b", "project-a"), fail_integration)

    assert excinfo.value is original
    assert excinfo.value.__notes__ == ["Cleanup also failed:\nteardown failed for project-a"]


def test_teardown_checks_both_projects_even_when_cleanup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_compose(project: str, *args: str) -> subprocess.CompletedProcess[str]:
        calls.append((project, *args))
        if args[0] == "down" and project == "project-b":
            return subprocess.CompletedProcess(args, 1, "", "down failed")
        if args[0] == "ps" and project == "project-a":
            return subprocess.CompletedProcess(args, 0, "remaining-container\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(sys.modules[__name__], "_compose", fake_compose)
    monkeypatch.setattr(
        sys.modules[__name__],
        "_project_volumes",
        lambda _project: subprocess.CompletedProcess([], 0, "", ""),
    )

    with pytest.raises(AssertionError, match="teardown failed for project-b"):
        _teardown_projects(("project-b", "project-a"))

    assert calls == [
        ("project-b", "down", "--remove-orphans", "--volumes"),
        ("project-a", "down", "--remove-orphans", "--volumes"),
        ("project-b", "ps", "--all", "--quiet"),
        ("project-a", "ps", "--all", "--quiet"),
    ]


def test_two_compose_projects_keep_gateway_state_and_collector_reads_separate() -> None:  # noqa: PLR0915
    if shutil.which("docker") is None:
        pytest.skip("Docker executable is unavailable; runtime isolation proof not run")
    try:
        available = subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"Docker Compose cannot be started: {exc}")
    if available.returncode:
        pytest.skip(f"Docker Compose is unavailable: {available.stderr.strip()}")
    try:
        daemon = subprocess.run(
            ["docker", "info"], capture_output=True, text=True, check=False, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"Docker daemon is unavailable: {exc}")
    if daemon.returncode:
        pytest.skip(f"Docker daemon is unavailable: {daemon.stderr.strip()}")

    suffix = uuid.uuid4().hex[:10]
    project_a = f"nexus-iso-a-{suffix}"
    project_b = f"nexus-iso-b-{suffix}"
    unrelated_containers = _container_snapshot()

    def check_isolation() -> None:
        for project in (project_a, project_b):
            started = _compose(
                project, "up", "--build", "--detach", "--wait", "--wait-timeout", "240"
            )
            assert started.returncode == 0, started.stdout + started.stderr

        url_a, url_b = _url(project_a), _url(project_b)
        assert url_a != url_b
        state_a = _json_request(url_a, "/__demo__/status")
        state_b = _json_request(url_b, "/__demo__/status")
        assert (
            state_a["rate_limit_per_minute"] == state_b["rate_limit_per_minute"] == BASE_RATE_LIMIT
        )

        _json_request(url_b, "/__demo__/trigger/INC-006", token=True)
        assert (
            _json_request(url_b, "/__demo__/status")["rate_limit_per_minute"]
            == TRIGGERED_RATE_LIMIT
        )
        assert _json_request(url_a, "/__demo__/status")["rate_limit_per_minute"] == BASE_RATE_LIMIT
        _json_post(url_b, "/__demo__/reset", token=True, timeout_seconds=60.0)

        _verify_inc002_project_isolation(url_a, url_b)
        _json_request(url_b, "/__demo__/reset", token=True)
        assert _json_request(url_a, "/__demo__/status")["rate_limit_per_minute"] == BASE_RATE_LIMIT

        # Run the actual telemetry smoke in B. It reads Collector logs through B's
        # project-specific Compose command; A receives only startup/health traffic.
        env = os.environ | {"NEXUS_PHASE1A_COMPOSE_PROJECT": project_b}
        smoke = subprocess.run(
            ["python", "scripts/phase1a_smoke.py", "--scenario", "all", "--verify-telemetry"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
            env=env,
        )
        assert smoke.returncode == 0, smoke.stdout + smoke.stderr
        assert "PASS Collector traces" in smoke.stdout
        assert "PASS Collector metrics" in smoke.stdout
        assert "PASS Collector logs" in smoke.stdout
        collector_b = _compose(project_b, "logs", "--no-color", "otel-collector")
        collector_a = _compose(project_a, "logs", "--no-color", "otel-collector")
        assert collector_b.returncode == 0, collector_b.stderr
        assert collector_a.returncode == 0, collector_a.stderr
        assert "scenario.synthetic_change_observation" in collector_b.stdout
        assert "scenario.synthetic_change_observation" not in collector_a.stdout
        assert "gateway.synthetic_config_change" in collector_b.stdout
        assert "gateway.synthetic_config_change" not in collector_a.stdout
        assert "order.pool_saturated" in collector_b.stdout
        assert "order.pool_saturated" not in collector_a.stdout

    _run_with_teardown((project_b, project_a), check_isolation)
    assert _container_snapshot() == unrelated_containers
