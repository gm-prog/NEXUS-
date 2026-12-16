from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from scripts.phase1a_collector import (
    EXPECTED_SIGNAL_SERVICES,
    CollectorEvidenceTimeout,
    Polling,
    missing_signal_services,
    parse_collector_evidence,
    signal_block_counts,
    wait_for_collector_evidence,
)

SINCE = datetime(2026, 10, 18, 12, 0, tzinfo=UTC)

# Cutoff used for the captured transcript below (the smoke test's `--since` value).
REAL_SINCE = datetime(2026, 12, 14, 19, 42, 29, 224446, tzinfo=UTC)

# Excerpt of `docker compose logs otel-collector` output captured from
# otel/opentelemetry-collector-contrib:0.162.0 with `verbosity: detailed`, project
# `nexus-pr4-otel-inv15010742`, on 2026-12-14. It holds one ResourceLog block per expected
# log-producing service, in capture order, with no lines added or reordered, and blocks
# follow each other directly as they do in the capture (which has no blank lines).
# Normalization applied to the captured text: each block is cut after its `SeverityText:`
# line, trailing spaces are dropped, and the inner log-record fields are omitted. Every
# line kept here is a captured timestamped Collector line with its field text unchanged.
# Note the singular `ResourceLog #N` header, which is what the pinned Collector prints.
REAL_COLLECTOR_LOG_TRANSCRIPT = "\n".join([
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947763745Z 2026-12-14T19:42:29.947Z\tinfo\tResourceLog #0",
    "otel-collector-1  | 2026-12-14T19:42:29.947779676Z Resource SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947782400Z Resource attributes:",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947784312Z      -> telemetry.sdk.language: Str(python)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947786089Z      -> telemetry.sdk.name: Str(opentelemetry)",
    "otel-collector-1  | 2026-12-14T19:42:29.947787741Z      -> telemetry.sdk.version: Str(1.38.0)",
    "otel-collector-1  | 2026-12-14T19:42:29.947789355Z      -> service.name: Str(api-gateway)",
    "otel-collector-1  | 2026-12-14T19:42:29.947791270Z      -> service.version: Str(0.1.0)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947792959Z      -> deployment.environment.name: Str(nexus-local-demo)",
    "otel-collector-1  | 2026-12-14T19:42:29.947794674Z ScopeLogs #0",
    "otel-collector-1  | 2026-12-14T19:42:29.947796381Z ScopeLogs SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947797949Z InstrumentationScope api-gateway",
    "otel-collector-1  | 2026-12-14T19:42:29.947799734Z LogRecord #0",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947801517Z ObservedTimestamp: 2026-12-14 19:42:29.700738206 +0000 UTC",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947803247Z Timestamp: 2026-12-14 19:42:29.700549376 +0000 UTC",
    "otel-collector-1  | 2026-12-14T19:42:29.947804778Z SeverityText: INFO",
    "otel-collector-1  | 2026-12-14T19:42:29.947832506Z ResourceLog #1",
    "otel-collector-1  | 2026-12-14T19:42:29.947834131Z Resource SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947835813Z Resource attributes:",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947837462Z      -> telemetry.sdk.language: Str(python)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947839293Z      -> telemetry.sdk.name: Str(opentelemetry)",
    "otel-collector-1  | 2026-12-14T19:42:29.947841056Z      -> telemetry.sdk.version: Str(1.38.0)",
    "otel-collector-1  | 2026-12-14T19:42:29.947842735Z      -> service.name: Str(payment-service)",
    "otel-collector-1  | 2026-12-14T19:42:29.947844385Z      -> service.version: Str(0.1.0)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947846427Z      -> deployment.environment.name: Str(nexus-local-demo)",
    "otel-collector-1  | 2026-12-14T19:42:29.947848017Z ScopeLogs #0",
    "otel-collector-1  | 2026-12-14T19:42:29.947849675Z ScopeLogs SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947851388Z InstrumentationScope payment-service",
    "otel-collector-1  | 2026-12-14T19:42:29.947853076Z LogRecord #0",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947854705Z ObservedTimestamp: 2026-12-14 19:42:29.73471089 +0000 UTC",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947856387Z Timestamp: 2026-12-14 19:42:29.734502912 +0000 UTC",
    "otel-collector-1  | 2026-12-14T19:42:29.947858194Z SeverityText: ERROR",
    "otel-collector-1  | 2026-12-14T19:42:29.947891841Z ResourceLog #2",
    "otel-collector-1  | 2026-12-14T19:42:29.947893020Z Resource SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947894227Z Resource attributes:",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947895441Z      -> telemetry.sdk.language: Str(python)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947896649Z      -> telemetry.sdk.name: Str(opentelemetry)",
    "otel-collector-1  | 2026-12-14T19:42:29.947897831Z      -> telemetry.sdk.version: Str(1.38.0)",
    "otel-collector-1  | 2026-12-14T19:42:29.947899044Z      -> service.name: Str(payco-mock)",
    "otel-collector-1  | 2026-12-14T19:42:29.947900241Z      -> service.version: Str(0.1.0)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947901287Z      -> deployment.environment.name: Str(nexus-local-demo)",
    "otel-collector-1  | 2026-12-14T19:42:29.947902420Z ScopeLogs #0",
    "otel-collector-1  | 2026-12-14T19:42:29.947903578Z ScopeLogs SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947904600Z InstrumentationScope payco-mock",
    "otel-collector-1  | 2026-12-14T19:42:29.947906025Z LogRecord #0",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947907066Z ObservedTimestamp: 2026-12-14 19:42:29.794105693 +0000 UTC",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947908119Z Timestamp: 2026-12-14 19:42:29.793872896 +0000 UTC",
    "otel-collector-1  | 2026-12-14T19:42:29.947909208Z SeverityText: WARN",
    "otel-collector-1  | 2026-12-14T19:42:29.947925092Z ResourceLog #3",
    "otel-collector-1  | 2026-12-14T19:42:29.947926135Z Resource SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947927388Z Resource attributes:",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947930967Z      -> telemetry.sdk.language: Str(python)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947932170Z      -> telemetry.sdk.name: Str(opentelemetry)",
    "otel-collector-1  | 2026-12-14T19:42:29.947933240Z      -> telemetry.sdk.version: Str(1.38.0)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947934408Z      -> service.name: Str(checkout-service)",
    "otel-collector-1  | 2026-12-14T19:42:29.947935414Z      -> service.version: Str(0.1.0)",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947936492Z      -> deployment.environment.name: Str(nexus-local-demo)",
    "otel-collector-1  | 2026-12-14T19:42:29.947937551Z ScopeLogs #0",
    "otel-collector-1  | 2026-12-14T19:42:29.947938598Z ScopeLogs SchemaURL:",
    "otel-collector-1  | 2026-12-14T19:42:29.947939661Z InstrumentationScope checkout-service",
    "otel-collector-1  | 2026-12-14T19:42:29.947940734Z LogRecord #0",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947941788Z ObservedTimestamp: 2026-12-14 19:42:29.797676731 +0000 UTC",
    "otel-collector-1  | "
    "2026-12-14T19:42:29.947942815Z Timestamp: 2026-12-14 19:42:29.797513216 +0000 UTC",
    "otel-collector-1  | 2026-12-14T19:42:29.947943889Z SeverityText: WARN",
])

SIGNAL_HEADERS = {
    "traces": "ResourceSpans",
    "metrics": "ResourceMetrics",
    "logs": "ResourceLogs",
}


def transcript_block(
    signal: str,
    service: str,
    timestamp: datetime = SINCE,
    header: str | None = None,
    *,
    log_record_index: int | None = 0,
) -> str:
    """Build one resource block; log blocks include a LogRecord unless explicitly emptied."""
    stamp = timestamp.isoformat(timespec="seconds").replace("+00:00", "Z")
    scope_type = {"traces": "Spans", "metrics": "Metrics", "logs": "Logs"}[signal]
    lines = [
        f"{stamp} otel-collector-1 | {header or SIGNAL_HEADERS[signal]} #0",
        f"{stamp} otel-collector-1 | Resource attributes:",
        f"{stamp} otel-collector-1 |     -> service.name: Str({service})",
        f"{stamp} otel-collector-1 | Scope{scope_type}",
    ]
    if signal == "logs" and log_record_index is not None:
        lines.append(f"{stamp} otel-collector-1 | LogRecord #{log_record_index}")
    return "\n".join(lines)


def valid_transcript() -> str:
    return "\n".join(
        transcript_block(signal, service)
        for signal, services in EXPECTED_SIGNAL_SERVICES.items()
        for service in sorted(services)
    )


def test_valid_current_run_collector_transcript_associates_service_resources() -> None:
    found = parse_collector_evidence(valid_transcript(), since=SINCE)
    assert missing_signal_services(found) == {}
    assert found == {signal: set(services) for signal, services in EXPECTED_SIGNAL_SERVICES.items()}


def test_missing_log_signal_fails() -> None:
    output = "\n".join(
        transcript_block(signal, service)
        for signal, services in EXPECTED_SIGNAL_SERVICES.items()
        if signal != "logs"
        for service in services
    )
    missing = missing_signal_services(parse_collector_evidence(output, since=SINCE))
    assert missing == {"logs": sorted(EXPECTED_SIGNAL_SERVICES["logs"])}


def test_captured_singular_resourcelog_transcript_attributes_log_services() -> None:
    found = parse_collector_evidence(REAL_COLLECTOR_LOG_TRANSCRIPT, since=REAL_SINCE)
    assert found["logs"] == {
        "api-gateway",
        "checkout-service",
        "payment-service",
        "payco-mock",
    }
    assert "order-service" not in found["logs"]
    # The log blocks must not leak evidence into other signals.
    assert found["traces"] == set()
    assert found["metrics"] == set()
    assert missing_signal_services(found) == {
        "traces": sorted(EXPECTED_SIGNAL_SERVICES["traces"]),
        "metrics": sorted(EXPECTED_SIGNAL_SERVICES["metrics"]),
        "logs": sorted(EXPECTED_SIGNAL_SERVICES["logs"] - found["logs"]),
    }


def test_plural_resourcelogs_header_remains_supported() -> None:
    output = transcript_block("logs", "api-gateway", header="ResourceLogs")
    assert parse_collector_evidence(output, since=SINCE)["logs"] == {"api-gateway"}


def test_empty_log_resource_envelope_does_not_satisfy_log_evidence() -> None:
    output = transcript_block("logs", "api-gateway", log_record_index=None)
    found = parse_collector_evidence(output, since=SINCE)
    assert found["logs"] == set()
    assert missing_signal_services(found)["logs"] == sorted(EXPECTED_SIGNAL_SERVICES["logs"])


def test_log_resource_block_with_log_record_satisfies_its_service() -> None:
    output = transcript_block("logs", "api-gateway", log_record_index=1)
    found = parse_collector_evidence(output, since=SINCE)
    assert found["logs"] == {"api-gateway"}


def test_log_record_does_not_satisfy_a_different_expected_service() -> None:
    output = transcript_block("logs", "api-gateway")
    expected = {"logs": frozenset({"checkout-service"})}
    found = parse_collector_evidence(output, since=SINCE, expected=expected)
    assert found["logs"] == {"api-gateway"}
    assert missing_signal_services(found, expected) == {"logs": ["checkout-service"]}


def test_multiple_log_resource_blocks_keep_service_attribution() -> None:
    output = "\n".join([
        transcript_block("logs", "api-gateway", log_record_index=None),
        transcript_block("logs", "checkout-service"),
        transcript_block("logs", "payment-service", log_record_index=1),
        transcript_block("logs", "payco-mock", log_record_index=None),
    ])
    found = parse_collector_evidence(output, since=SINCE)
    assert found["logs"] == {"checkout-service", "payment-service"}
    assert missing_signal_services(found)["logs"] == sorted(
        EXPECTED_SIGNAL_SERVICES["logs"] - found["logs"]
    )


def test_log_record_without_service_identity_is_not_attributed_to_previous_service() -> None:
    stamp = SINCE.isoformat(timespec="seconds").replace("+00:00", "Z")
    first_empty = transcript_block("logs", "api-gateway", log_record_index=None)
    second_without_service = "\n".join([
        f"{stamp} otel-collector-1 | ResourceLog #1",
        f"{stamp} otel-collector-1 | Resource attributes:",
        f"{stamp} otel-collector-1 | ScopeLogs #0",
        f"{stamp} otel-collector-1 | LogRecord #0",
    ])
    output = "\n".join([first_empty, second_without_service])
    found = parse_collector_evidence(output, since=SINCE)
    assert found["logs"] == set()


def test_polling_waits_past_empty_log_envelope_until_log_record_arrives() -> None:
    now = [0.0]
    polls: list[int] = []
    responses = iter([
        transcript_block("logs", "api-gateway", log_record_index=None),
        transcript_block("logs", "api-gateway"),
    ])
    expected = {"logs": frozenset({"api-gateway"})}

    def clock() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    def read() -> str:
        polls.append(1)
        return next(responses)

    found = wait_for_collector_evidence(
        read,
        since=SINCE,
        expected=expected,
        polling=Polling(timeout_seconds=5, poll_interval=0.5, monotonic=clock, sleep=sleep),
    )
    assert found == {"logs": {"api-gateway"}}
    expected_poll_count = 2
    expected_elapsed = 0.5
    assert len(polls) == expected_poll_count
    assert now[0] == expected_elapsed


def test_polling_times_out_when_only_empty_log_envelopes_are_present() -> None:
    now = [0.0]
    polls: list[int] = []
    empty = transcript_block("logs", "api-gateway", log_record_index=None)

    def clock() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    def read() -> str:
        polls.append(1)
        return empty

    with pytest.raises(CollectorEvidenceTimeout, match=r"logs: api-gateway"):
        wait_for_collector_evidence(
            read,
            since=SINCE,
            expected={"logs": frozenset({"api-gateway"})},
            polling=Polling(timeout_seconds=1, poll_interval=0.4, monotonic=clock, sleep=sleep),
        )
    expected_poll_count = 4
    expected_elapsed = 1.0
    assert len(polls) == expected_poll_count
    assert now[0] == expected_elapsed


def test_mixed_singular_and_plural_log_blocks_parse_together() -> None:
    fresh = REAL_SINCE + timedelta(seconds=1)
    singular = transcript_block("logs", "api-gateway", fresh, header="ResourceLog")
    plural = transcript_block("logs", "checkout-service", fresh, header="ResourceLogs")
    output = "\n".join([singular, plural])
    expected = {"logs": frozenset({"api-gateway", "checkout-service"})}
    expected_log_blocks = 2

    # Each spelling must work on its own, strictly inside the freshness window.
    assert parse_collector_evidence(singular, since=REAL_SINCE)["logs"] == {"api-gateway"}
    assert parse_collector_evidence(plural, since=REAL_SINCE)["logs"] == {"checkout-service"}

    found = parse_collector_evidence(output, since=REAL_SINCE)
    assert found["logs"] == {"api-gateway", "checkout-service"}
    assert missing_signal_services(found, expected) == {}
    assert signal_block_counts(output)["logs"] == expected_log_blocks


def test_transcript_without_log_resource_blocks_reports_missing_log_services() -> None:
    stamp = SINCE.isoformat(timespec="seconds").replace("+00:00", "Z")
    output = "\n".join([
        # The words appear, but never as a valid `ResourceLog #<number>` header.
        f"{stamp} otel | ResourceLog ResourceLogs ScopeLogs",
        f"{stamp} otel | api-gateway checkout-service payment-service payco-mock",
    ])
    found = parse_collector_evidence(output, since=SINCE)
    assert found["logs"] == set()
    assert missing_signal_services(found)["logs"] == sorted(EXPECTED_SIGNAL_SERVICES["logs"])


def test_singular_resourcelog_block_before_cutoff_is_ignored() -> None:
    stale = REAL_SINCE - timedelta(seconds=1)
    output = "\n".join(
        transcript_block("logs", service, stale, header="ResourceLog")
        for service in sorted(EXPECTED_SIGNAL_SERVICES["logs"])
    )
    found = parse_collector_evidence(output, since=REAL_SINCE)
    assert found["logs"] == set()


def test_log_services_under_other_signals_do_not_satisfy_logs() -> None:
    output = "\n".join(
        transcript_block(signal, service)
        for service in sorted(EXPECTED_SIGNAL_SERVICES["logs"])
        for signal in ("traces", "metrics")
    )
    found = parse_collector_evidence(output, since=SINCE)
    assert found["logs"] == set()
    assert "logs" in missing_signal_services(found)


def test_service_name_outside_resource_attributes_block_is_ignored() -> None:
    stamp = REAL_SINCE.isoformat(timespec="seconds").replace("+00:00", "Z")
    output = "\n".join([
        f"{stamp} otel-collector-1 | ResourceLog #0",
        f"{stamp} otel-collector-1 | Resource attributes:",
        f"{stamp} otel-collector-1 | ScopeLogs #0",
        f"{stamp} otel-collector-1 |      -> service.name: Str(api-gateway)",
    ])
    assert parse_collector_evidence(output, since=REAL_SINCE)["logs"] == set()


def test_block_counts_aggregate_singular_and_plural_log_headers() -> None:
    output = "\n".join([
        transcript_block("traces", service)
        for service in sorted(EXPECTED_SIGNAL_SERVICES["traces"])
    ])
    output += "\n" + "\n".join([
        transcript_block("metrics", service)
        for service in sorted(EXPECTED_SIGNAL_SERVICES["metrics"])
    ])
    output += "\n" + "\n".join([
        transcript_block("logs", "api-gateway", header="ResourceLog"),
        transcript_block("logs", "checkout-service", header="ResourceLogs"),
    ])

    assert signal_block_counts(output) == {
        "traces": len(EXPECTED_SIGNAL_SERVICES["traces"]),
        "metrics": len(EXPECTED_SIGNAL_SERVICES["metrics"]),
        "logs": 2,
    }

    with pytest.raises(CollectorEvidenceTimeout) as excinfo:
        wait_for_collector_evidence(
            lambda: output,
            since=SINCE,
            polling=Polling(timeout_seconds=0, monotonic=lambda: 0.0, sleep=lambda _: None),
        )
    message = str(excinfo.value)
    assert (
        f"signal blocks: traces={len(EXPECTED_SIGNAL_SERVICES['traces'])}, "
        f"metrics={len(EXPECTED_SIGNAL_SERVICES['metrics'])}, logs=2"
    ) in message


def test_required_service_missing_from_signal_fails() -> None:
    output = "\n".join(
        transcript_block(signal, service)
        for signal, services in EXPECTED_SIGNAL_SERVICES.items()
        for service in services
        if not (signal == "metrics" and service == "order-service")
    )
    missing = missing_signal_services(parse_collector_evidence(output, since=SINCE))
    assert missing == {"metrics": ["order-service"]}


def test_service_name_under_wrong_signal_does_not_satisfy_matrix() -> None:
    output = "\n".join(
        transcript_block(signal, service)
        for signal, services in EXPECTED_SIGNAL_SERVICES.items()
        for service in services
        if not (signal == "traces" and service == "payment-service")
    )
    output += "\n" + transcript_block("metrics", "payment-service")
    missing = missing_signal_services(parse_collector_evidence(output, since=SINCE))
    assert missing == {"traces": ["payment-service"]}


def test_only_pre_cutoff_stale_evidence_fails() -> None:
    stale = SINCE - timedelta(seconds=1)
    output = "\n".join(
        transcript_block(signal, service, stale)
        for signal, services in EXPECTED_SIGNAL_SERVICES.items()
        for service in services
    )
    missing = missing_signal_services(parse_collector_evidence(output, since=SINCE))
    assert set(missing) == set(EXPECTED_SIGNAL_SERVICES)


def test_markers_and_names_without_associated_resource_blocks_fail() -> None:
    stamp = SINCE.isoformat(timespec="seconds").replace("+00:00", "Z")
    output = "\n".join([
        f"{stamp} otel | ResourceSpans #0 ResourceMetrics #0 ResourceLogs #0",
        f"{stamp} otel | api-gateway checkout-service order-service payment-service payco-mock",
    ])
    missing = missing_signal_services(parse_collector_evidence(output, since=SINCE))
    assert missing == {
        signal: sorted(services) for signal, services in EXPECTED_SIGNAL_SERVICES.items()
    }


def test_bounded_polling_error_names_missing_signal_and_service() -> None:
    now = [0.0]
    polls: list[int] = []

    def clock() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    def read() -> str:
        polls.append(1)
        return transcript_block("traces", "api-gateway")

    expected_missing_logs = sorted(EXPECTED_SIGNAL_SERVICES["logs"])
    with pytest.raises(
        AssertionError, match=rf"logs: {', '.join(expected_missing_logs)}"
    ):
        wait_for_collector_evidence(
            read,
            since=SINCE,
            polling=Polling(timeout_seconds=1, poll_interval=0.4, monotonic=clock, sleep=sleep),
        )
    expected_poll_count = 4
    assert len(polls) == expected_poll_count
    assert now[0] == 1.0
