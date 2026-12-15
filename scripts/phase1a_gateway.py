#!/usr/bin/env python3
# ruff: noqa: T201, TRY003
"""Resolve and validate this checkout's published Phase 1A gateway URL."""

from __future__ import annotations

import ipaddress
import json
import subprocess
import sys
from pathlib import Path

if __package__:
    from .phase1a_project import project_name
else:
    from phase1a_project import project_name

ROOT = Path(__file__).resolve().parent.parent
MAX_PORT = 65535
IPV6_VERSION = 6
COMPOSE = [
    "docker",
    "compose",
    "-f",
    str(ROOT / "apps/phase1a/compose.yaml"),
    "--project-directory",
    str(ROOT / "apps/phase1a"),
    "--project-name",
    project_name(ROOT),
]
PROJECT_NAME = project_name(ROOT)


class GatewayResolutionError(RuntimeError):
    """The selected project's gateway cannot safely receive host traffic."""


def _run(*args: str) -> str:
    try:
        result = subprocess.run(
            [*COMPOSE, *args], capture_output=True, text=True, check=False, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GatewayResolutionError(
            f"cannot inspect this Compose project's gateway: {exc}"
        ) from exc
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise GatewayResolutionError(f"cannot inspect this Compose project's gateway: {detail}")
    return result.stdout.strip()


def gateway_url() -> str:
    """Return an HTTP URL only when this project's gateway is healthy and loopback-bound."""
    output = _run("ps", "--format", "json", "api-gateway")
    try:
        rows = _compose_rows(output)
        gateways = [
            row
            for row in rows
            if row.get("Project") == PROJECT_NAME
            and row.get("Service") == "api-gateway"
            and isinstance(row.get("Name"), str)
            and row["Name"].startswith(f"{PROJECT_NAME}-api-gateway-")
        ]
    except (json.JSONDecodeError, AttributeError, TypeError) as exc:
        raise GatewayResolutionError(
            "this Compose project's api-gateway container is absent"
        ) from exc
    if not gateways:
        raise GatewayResolutionError("this Compose project's api-gateway container is absent")
    if len(gateways) != 1:
        raise GatewayResolutionError(
            "this Compose project's api-gateway container is ambiguous "
            f"({len(gateways)} matching containers)"
        )
    gateway = gateways[0]
    if gateway.get("State", "").casefold() != "running":
        raise GatewayResolutionError("this Compose project's api-gateway container is not running")
    if gateway.get("Health", "").casefold() != "healthy":
        raise GatewayResolutionError("this Compose project's api-gateway container is not healthy")

    binding = _run("port", "api-gateway", "8000")
    address, port = _parse_loopback_binding(binding)
    authority = f"[{address}]:{port}" if address.version == IPV6_VERSION else f"{address}:{port}"
    return f"http://{authority}"


def _compose_rows(output: str) -> list[dict[str, object]]:
    """Accept Compose's JSON array/object and newline-delimited object formats."""
    if not output:
        return []
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        parsed = [json.loads(line) for line in output.splitlines() if line.strip()]
    if isinstance(parsed, dict):
        parsed = [parsed]
    if not isinstance(parsed, list) or any(not isinstance(row, dict) for row in parsed):
        raise json.JSONDecodeError("expected Compose JSON objects", output, 0)
    return parsed


def _parse_loopback_binding(
    binding: str,
) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, int]:
    try:
        host, port_text = binding.rsplit(":", 1)
        address = ipaddress.ip_address(host.strip("[]"))
        port = int(port_text)
    except ValueError as exc:
        raise GatewayResolutionError(
            f"this Compose project's gateway has no valid loopback binding: {binding!r}"
        ) from exc
    if not address.is_loopback or not 1 <= port <= MAX_PORT:
        raise GatewayResolutionError(
            f"this Compose project's gateway has no valid loopback binding: {binding!r}"
        )
    return address, port


def main() -> int:
    try:
        print(gateway_url())
    except GatewayResolutionError as exc:
        print(f"phase1a: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
