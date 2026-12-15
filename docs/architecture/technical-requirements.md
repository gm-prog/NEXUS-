# NEXUS Technical Requirements Document

- **Status:** Current engineering baseline plus deferred choices.
- **Last reviewed:** 2026-12-15.
- **Authority:** Executable manifests, lockfiles, CI, accepted ADRs, and phase-specific status evidence.

This document prevents agents and contributors from inventing stack decisions. A prototype or candidate is not a production commitment.

## Architecture constraints

1. Keep the benchmark package a stable, separately testable foundation.
2. Prefer modular monolith until measurements justify independent services (ADR-0003).
3. Perform deterministic validation, retrieval, correlation, and arithmetic outside model reasoning.
4. Require source-linked, time-bounded, provenance-aware evidence.
5. Investigation is read-only under accepted ADR-0004. The roadmap intends separate Phase 7 sandbox remediation and Phase 8 remote provider writes; ADR-0015 proposing this sequencing remains Proposed and is not an accepted architecture decision.
6. Add infrastructure only for an explicit scenario, measurement, or operational requirement.
7. Preserve fixture IDs, causal roles, temporal facts, and evaluator-only boundaries.

## Implemented technology baseline

| Area | Current implementation | Source of truth |
|---|---|---|
| Language | Python >=3.11; CI on 3.11 and 3.12 | root pyproject.toml, CI |
| Dependency tool | uv exactly 0.13.0; separate root and Phase 1A locks | pyproject.toml, uv.lock, apps/phase1a/uv.lock |
| Root package | nexus-benchmarks: JSON Schema fixture validator and CLI | src/nexus_benchmarks |
| Root direct runtime dependencies | jsonschema, referencing, PyYAML, Click, rfc3339-validator, rpds-py; locked closure is maintained separately | root pyproject.toml and uv.lock |
| Quality | Ruff format/lint, pytest, benchmark validation, wheel smoke | .github/workflows/ci.yml |
| Phase 1A app | Separate FastAPI/Uvicorn, HTTPX and OpenTelemetry project | apps/phase1a/pyproject.toml |
| Demo runtime | Compose: gateway, checkout, order, payment, PayCo mock, Collector | apps/phase1a/compose.yaml |
| Telemetry proof | OTLP receiver, debug exporter, ephemeral Collector stdout | apps/phase1a/otel-collector.yaml |
| Hosted CI | GitHub Actions; Python matrix, Compose smoke on 3.12, wheel smoke | .github/workflows/ci.yml |

Update source manifests/locks and run full checks for version changes; do not edit this table as a substitute.

## Current runtime boundaries

- Phase 0 is an installed Python CLI and static benchmark corpus.
- Phase 1A is a synthetic local Compose demo with four app processes, a non-app PayCo mock, and Collector.
- Only gateway is host-published, loopback-bound; backend/mock services are on a project-private network.
- Demo app containers use non-root, read-only filesystem, /tmp tmpfs, and no-new-privileges. This is not a production isolation certification.
- Collector output is ephemeral debug/stdout; no volume, durable telemetry store, production ingestion service, or application-state database exists.
- No cloud, staging, production release pipeline, or customer deployment is configured.

## Deferred technology decisions

| Concern | Current direction | Decision gate |
|---|---|---|
| Telemetry store | ClickHouse is Phase 1B prototype, not final choice | ADR-0006 measurement battery and ADR update |
| Application state | PostgreSQL + SQLAlchemy/Alembic prototype | ADR-0006 transaction/query/JSON measurements |
| Query interface | SQL vs custom API open | Phase 1B workload evidence |
| Frontend | Not selected | Phase 3 UX/user validation |
| Hosting provider | Not selected | Deployment, cost, security, operations requirements |
| Model/provider | Not selected or integrated | Phase 4 quality/safety/privacy/cost evaluation |
| Queues/streaming | Only if scenario mapping requires them | Measured requirement |
| Multi-tenancy/identity | Not implemented | Before durable multi-user data/external access |

## Interfaces and contracts

- Benchmark incident and evaluation-result records use JSON Schema Draft 2020-12 in benchmarks/schema/.
- Phase 1A HTTP routes are local demo endpoints, inventoried in the [API/integration spec](../integrations/API-integration-spec.md), not a public platform API.
- OTLP is used inside the local Compose project; current receiver ports are documented in the integration spec.
- No formal OpenAPI artifact is published. Before a stable API is exposed to external consumers or a future UI, publish a versioned OpenAPI contract and contract tests.
- The domain model is conceptual design, not SQL DDL, ORM mappings, or applied migrations.

## Security and privacy requirements

Treat telemetry, source, tickets, commits, model outputs, and user strings as untrusted until validated. Enforce authorization at runtime boundaries; model output cannot authorize. Keep ground truth and post-cutoff records outside investigator view. Use typed inputs, bounded sizes/time, parameterized database access, allowlists, and redaction. Never put production credentials into demo or remediation containers. Investigation remains read-only; remediation requires isolated human-reviewed execution; provider writes are later and separately authorized.

These are requirements unless current implementation and exact verification evidence are cited. Reference baselines: NIST SSDF 1.1; OWASP ASVS 5.0.0; OWASP API Security Top 10; NIST AI RMF Generative AI Profile (NIST AI 600-1); OWASP LLM Application Top 10 (2026); OWASP Top 10 for Agentic Applications (2026); and OWASP Agent Control Standard (ACS). These are design/review references, not proof of implementation or conformance. Recheck the relevant version when that phase begins.

## Reliability and architecture views

Every new I/O boundary needs explicit timeouts, retry/idempotency behavior, payload limits, auth, quotas, graceful failure, telemetry, and cleanup. Phase 1B prototypes must record load profile, commands, raw results, p50/p95/p99 where applicable, throughput, resource use, limitations, and repeatability.

Use C4 context/container views where they clarify responsibilities. Add component, sequence, data-flow, deployment, or state diagrams only where they answer a concrete design question. Keep architecture, data-flow, domain/evidence models, and relevant ADRs in sync.
