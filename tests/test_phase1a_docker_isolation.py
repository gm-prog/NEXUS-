"""Runtime isolation proof using two real Compose projects when Docker is available."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = ROOT / "apps/phase1a/compose.yaml"
BASE_RATE_LIMIT = 10000
TRIGGERED_RATE_LIMIT = 100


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
    assert not failures, "\n".join(failures)


def test_two_compose_projects_keep_gateway_state_and_collector_reads_separate() -> None:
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
    try:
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
    finally:
        _teardown_projects((project_b, project_a))
