"""Gateway resolution fails closed and is scoped to the selected Compose project."""

from __future__ import annotations

import json

import pytest

from scripts import phase1a_gateway, phase1a_smoke


def _gateway_row(**overrides: str) -> dict[str, str]:
    return {
        "Project": phase1a_gateway.PROJECT_NAME,
        "Service": "api-gateway",
        "Name": f"{phase1a_gateway.PROJECT_NAME}-api-gateway-1",
        "State": "running",
        "Health": "healthy",
        **overrides,
    }


@pytest.mark.parametrize("binding", ["127.0.0.1:49152", "[::1]:49152"])
def test_gateway_url_requires_running_healthy_container_and_loopback(
    monkeypatch: pytest.MonkeyPatch, binding: str
) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_run(*args: str) -> str:
        calls.append(args)
        if args[:3] == ("ps", "--format", "json"):
            return json.dumps([_gateway_row()])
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
            [_gateway_row(State="exited", Health="")],
            "127.0.0.1:49152",
            "not running",
        ),
        (
            [_gateway_row(Health="starting")],
            "127.0.0.1:49152",
            "not healthy",
        ),
        (
            [_gateway_row()],
            "0.0.0.0:49152",
            "loopback",
        ),
        (
            [_gateway_row()],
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


def test_gateway_resolution_rejects_multiple_matching_containers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [_gateway_row(), _gateway_row(Name=f"{phase1a_gateway.PROJECT_NAME}-api-gateway-2")]
    monkeypatch.setattr(
        phase1a_gateway,
        "_run",
        lambda *args: json.dumps(rows) if args[0] == "ps" else "127.0.0.1:49152",
    )
    with pytest.raises(RuntimeError, match="2 matching containers"):
        phase1a_gateway.gateway_url()


def test_gateway_accepts_compose_newline_delimited_json(monkeypatch: pytest.MonkeyPatch) -> None:
    row = _gateway_row()
    monkeypatch.setattr(
        phase1a_gateway,
        "_run",
        lambda *args: (
            json.dumps(row) + "\n" + json.dumps({"Service": "other"})
            if args[0] == "ps"
            else "127.0.0.1:49152"
        ),
    )
    assert phase1a_gateway.gateway_url() == "http://127.0.0.1:49152"


@pytest.mark.parametrize(
    "row",
    [
        _gateway_row(Project="another-project"),
        _gateway_row(Name="another-project-api-gateway-1"),
        _gateway_row(Service="checkout-service"),
    ],
)
def test_gateway_requires_selected_project_and_expected_gateway(
    monkeypatch: pytest.MonkeyPatch, row: dict[str, str]
) -> None:
    monkeypatch.setattr(
        phase1a_gateway,
        "_run",
        lambda *args: json.dumps([row]) if args[0] == "ps" else "127.0.0.1:49152",
    )
    with pytest.raises(RuntimeError, match="absent"):
        phase1a_gateway.gateway_url()


def test_smoke_compose_commands_are_scoped_to_current_project() -> None:
    assert phase1a_smoke.COMPOSE[-2] == "--project-name"
    assert phase1a_smoke.COMPOSE[-1] == phase1a_smoke.PROJECT_NAME
