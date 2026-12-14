"""Gateway resolution fails closed and is scoped to the selected Compose project."""

from __future__ import annotations

import json

import pytest

from scripts import phase1a_gateway, phase1a_smoke


@pytest.mark.parametrize("binding", ["127.0.0.1:49152", "[::1]:49152"])
def test_gateway_url_requires_running_healthy_container_and_loopback(
    monkeypatch: pytest.MonkeyPatch, binding: str
) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run(*args: str) -> str:
        calls.append(args)
        if args[:3] == ("ps", "--format", "json"):
            return json.dumps([{"Service": "api-gateway", "State": "running", "Health": "healthy"}])
        return binding

    monkeypatch.setattr(phase1a_gateway, "_run", fake_run)
    assert phase1a_gateway.gateway_url() == (
        "http://[::1]:49152" if binding.startswith("[") else "http://127.0.0.1:49152"
    )
    assert calls == [
        ("ps", "--format", "json", "api-gateway"),
        ("port", "api-gateway", "8000"),
    ]


@pytest.mark.parametrize(
    ("rows", "binding", "message"),
    [
        ([], "127.0.0.1:49152", "absent"),
        (
            [{"Service": "api-gateway", "State": "exited", "Health": ""}],
            "127.0.0.1:49152",
            "not running",
        ),
        (
            [{"Service": "api-gateway", "State": "running", "Health": "starting"}],
            "127.0.0.1:49152",
            "not healthy",
        ),
        (
            [{"Service": "api-gateway", "State": "running", "Health": "healthy"}],
            "0.0.0.0:49152",
            "loopback",
        ),
        (
            [{"Service": "api-gateway", "State": "running", "Health": "healthy"}],
            "127.0.0.1:0",
            "loopback",
        ),
    ],
)
def test_gateway_resolution_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, str]],
    binding: str,
    message: str,
) -> None:
    monkeypatch.setattr(
        phase1a_gateway,
        "_run",
        lambda *args: json.dumps(rows) if args[0] == "ps" else binding,
    )
    with pytest.raises(RuntimeError, match=message):
        phase1a_gateway.gateway_url()


def test_smoke_compose_commands_are_scoped_to_current_project() -> None:
    assert phase1a_smoke.COMPOSE[-2] == "--project-name"
    assert phase1a_smoke.COMPOSE[-1] == phase1a_smoke.PROJECT_NAME
