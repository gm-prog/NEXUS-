"""Parse current-run Collector debug output into signal/service evidence."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# The pinned Collector (otel/opentelemetry-collector-contrib:0.162.0) debug exporter at
# `verbosity: detailed` prints the log resource block header in the singular form
# (`ResourceLog #0`), while traces and metrics stay plural (`ResourceSpans #0`,
# `ResourceMetrics #0`). Both log spellings map to the same logical signal.
SIGNALS = {
    "ResourceSpans": "traces",
    "ResourceMetrics": "metrics",
    "ResourceLogs": "logs",
    "ResourceLog": "logs",
}
SIGNAL_HEADER = re.compile(r"\b(ResourceSpans|ResourceMetrics|ResourceLogs|ResourceLog)\s+#\d+\b")
TIMESTAMP = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)")
SERVICE_NAME = re.compile(r"service\.name:\s*Str\(([^()]*)\)")
RESOURCE_START = re.compile(r"\bResource attributes:\s*")
RESOURCE_END = re.compile(r"\bScope(?:Spans|Metrics|Logs)\b|\b(?:Span|Metric|LogRecord) #\d+")
LOG_RECORD = re.compile(r"\bLogRecord\s+#\d+\b")

EXPECTED_SIGNAL_SERVICES: Mapping[str, frozenset[str]] = {
    "traces": frozenset({
        "api-gateway",
        "checkout-service",
        "order-service",
        "payment-service",
        "payco-mock",
        "inventory-timeout-actor",
        "user-service",
        "auth-service",
    }),
    "metrics": frozenset({
        "api-gateway",
        "checkout-service",
        "order-service",
        "payment-service",
        "payco-mock",
        "inventory-timeout-actor",
        "user-service",
        "auth-service",
    }),
    "logs": frozenset({
        "api-gateway",
        "checkout-service",
        "order-service",
        "payment-service",
        "payco-mock",
        "inventory-timeout-actor",
        "user-service",
        "auth-service",
    }),
}


def _parse_utc(value: str) -> datetime:
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    # Docker may print nanoseconds; datetime accepts at most microsecond precision.
    if "." in normalized:
        head, tail = normalized.split(".", 1)
        fractional, zone = tail.split("+", 1)
        normalized = f"{head}.{fractional[:6]}+{zone}"
    parsed = datetime.fromisoformat(normalized)
    return parsed.astimezone(UTC)


def parse_collector_evidence(
    output: str,
    *,
    since: datetime,
    expected: Mapping[str, frozenset[str]] = EXPECTED_SIGNAL_SERVICES,
) -> dict[str, set[str]]:
    """Return service identities associated with signal resource blocks after ``since``.

    Docker's timestamped log prefix supplies the freshness boundary. A resource identity
    is accepted only inside a Collector signal's `Resource attributes` section. A log
    service is recorded only after a `LogRecord #N` marker within that resource's own
    `ResourceLogs` block.
    """
    found = {signal: set() for signal in expected}
    cutoff = since.astimezone(UTC)
    active_signal: str | None = None
    in_resource_attributes = False
    current_service: str | None = None
    for line in output.splitlines():
        timestamp_match = TIMESTAMP.search(line)
        if timestamp_match is None or _parse_utc(timestamp_match.group(1)) < cutoff:
            active_signal = None
            in_resource_attributes = False
            current_service = None
            continue
        payload = line[timestamp_match.end() :]
        header = SIGNAL_HEADER.search(payload)
        if header:
            active_signal = SIGNALS[header.group(1)]
            in_resource_attributes = False
            current_service = None
            continue
        if active_signal is None:
            continue
        if RESOURCE_START.search(payload.strip()):
            in_resource_attributes = True
            current_service = None
            continue
        if LOG_RECORD.search(payload):
            in_resource_attributes = False
            if active_signal == "logs" and current_service is not None and active_signal in found:
                found[active_signal].add(current_service)
            continue
        if RESOURCE_END.search(payload):
            in_resource_attributes = False
        if in_resource_attributes:
            match = SERVICE_NAME.search(payload)
            if match is None:
                continue
            if active_signal == "logs":
                current_service = match.group(1)
            elif active_signal in found:
                found[active_signal].add(match.group(1))
    return found


def signal_block_counts(output: str) -> dict[str, int]:
    """Count total signal resource blocks per logical signal, merging header aliases.

    ``SIGNALS`` holds one entry per header spelling, so two spellings can share a logical
    signal. Counting per header token would overwrite one count with the other; count per
    logical signal instead.
    """
    counts = dict.fromkeys(SIGNALS.values(), 0)
    for match in SIGNAL_HEADER.finditer(output):
        counts[SIGNALS[match.group(1)]] += 1
    return counts


def missing_signal_services(
    found: Mapping[str, set[str]], expected: Mapping[str, frozenset[str]] = EXPECTED_SIGNAL_SERVICES
) -> dict[str, list[str]]:
    return {
        signal: sorted(services - found.get(signal, set()))
        for signal, services in expected.items()
        if services - found.get(signal, set())
    }


def format_missing(missing: Mapping[str, list[str]]) -> str:
    if not missing:
        return "none"
    return "; ".join(f"{signal}: {', '.join(services)}" for signal, services in missing.items())


@dataclass(frozen=True)
class Polling:
    timeout_seconds: float = 25
    poll_interval: float = 0.5
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


DEFAULT_POLLING = Polling()


class CollectorEvidenceTimeout(AssertionError):
    def __init__(
        self,
        timeout_seconds: float,
        missing: Mapping[str, list[str]],
        found: Mapping[str, set[str]],
        block_counts: Mapping[str, int],
    ) -> None:
        observed = "; ".join(
            f"{signal}={','.join(sorted(services)) or 'none'}" for signal, services in found.items()
        )
        counts = ", ".join(f"{signal}={count}" for signal, count in block_counts.items())
        super().__init__(
            f"Collector current-run evidence timed out after {timeout_seconds:g}s; "
            f"missing signal/service pairs: {format_missing(missing)}; "
            f"associated resources: {observed}; signal blocks: {counts}"
        )


def wait_for_collector_evidence(
    read_logs: Callable[[], str],
    *,
    since: datetime,
    expected: Mapping[str, frozenset[str]] = EXPECTED_SIGNAL_SERVICES,
    polling: Polling = DEFAULT_POLLING,
) -> dict[str, set[str]]:
    """Poll boundedly until all expected current-run signal/service pairs are received."""
    deadline = polling.monotonic() + polling.timeout_seconds
    found = {signal: set() for signal in expected}
    output = ""
    while True:
        output = read_logs()
        found = parse_collector_evidence(output, since=since, expected=expected)
        missing = missing_signal_services(found, expected)
        if not missing:
            return found
        remaining = deadline - polling.monotonic()
        if remaining <= 0:
            block_counts = signal_block_counts(output)
            raise CollectorEvidenceTimeout(polling.timeout_seconds, missing, found, block_counts)
        polling.sleep(min(polling.poll_interval, remaining))
