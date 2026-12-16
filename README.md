# NEXUS — Foundation, Benchmark, and Phase 1A Demo

> **NEXUS turns software telemetry and engineering change history into a reproducible, evidence-backed investigation, then eventually helps engineers validate a proposed fix in an isolated environment.**

## Overview

NEXUS is an AI-native engineering investigation platform designed to correlate runtime telemetry, service dependencies, source-code changes, and deployment history to produce evidence-backed incident investigations.

**The implemented repository scope is Phase 0, the local Phase 1A deterministic demo, the P1B-003 INC-002 scenario slice, and the P1B-004 INC-003 scenario slice.** Phase 0 provides the foundation, benchmark schemas, 22 incident fixtures, validation CLI, tests and CI. Phase 1A adds a separately locked, synthetic local demo for INC-001, INC-005 and INC-006; P1B-003 adds scenario-scoped PostgreSQL infrastructure for order-service pool exhaustion; P1B-004 adds distinct user-service/auth-service processes and PostgreSQL index-drop scenario infrastructure for INC-003. Phase 1 and Phase 1B remain partial and in progress. This is not the complete eleven-service topology, a production database design, telemetry ingestion, or a production platform; no AI investigator, UI, durable telemetry store, or remediation system is implemented.

## Problem & Intended Workflow

Engineers investigating a failing service need to answer:

- What is failing, and when did it begin?
- Which service or dependency is affected?
- What changed shortly before the failure?
- Which traces, logs, metrics, commits, deployments, and prior incidents are relevant?
- What evidence supports each proposed explanation?
- What evidence contradicts it, and what remains unknown?
- What would verify or disprove the current hypothesis?
- Can a proposed remediation be tested safely before a human reviews it?

NEXUS does not claim to be an all-knowing autonomous SRE. The design favors explicit evidence, deterministic checks, calibrated uncertainty, human oversight, and reproducible evaluation.

## Core Design Principles

| Principle | Engineering Consequence |
|-----------|------------------------|
| Evidence before AI | Deterministic retrieval and correlation run before any model reasoning |
| Deterministic systems do deterministic work | Queries, correlations, and anomaly detection use pure functions |
| AI for interpretation, not replacement | Models propose hypotheses; tools verify them |
| Conclusions reference evidence records | Every claim links to a retrievable source |
| Supporting and contradicting evidence are first-class | Both are stored and surfaced equally |
| Distinguish symptom, factor, trigger, root cause | Structured causal chain, not flat labels |
| Express uncertainty; abstain when insufficient | `unknown` is a valid, scored conclusion |
| Every agent/tool action auditable | Full investigation trace for replay |
| Read-only investigation precedes write-capable workflow | No production mutations in early phases |
| Remediation runs outside production | Sandbox execution with human approval gate |
| Modular monolith until scale justifies separation | Single deployable unit, clear internal boundaries |
| Add infrastructure only when requirement supports it | No Kafka, K8s, vector DB without measured need |
| Evaluate against stable benchmark before claiming improvement | Frozen scenarios, regression detection |

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                            NEXUS SYSTEM ARCHITECTURE                        │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌──────────────┐    ┌──────────────────┐    ┌────────────────────────┐    │
│  │ Applications │    │  Git Provider    │    │  CI/CD Systems         │    │
│  │ (OpenTelemetry)│   │  (commits, PRs)  │    │  (deployments, builds) │    │
│  └──────┬───────┘    └────────┬─────────┘    └───────────┬────────────┘    │
│         │                     │                        │                   │
│         └─────────────────────┼────────────────────────┘                   │
│                               ▼                                            │
│                    ┌────────────────────────┐                              │
│                    │  Collection & Ingestion │  (PLANNED)                  │
│                    │  Validation, Normalize,  │                              │
│                    │  Enrich, Timestamp      │                              │
│                    └───────────┬─────────────┘                              │
│                                │                                           │
│                                ▼                                           │
│         ┌──────────────────────┼──────────────────────┐                   │
│         ▼                      ▼                      ▼                   │
│  ┌───────────────┐    ┌───────────────┐    ┌─────────────────┐           │
│  │ Telemetry     │    │ Application   │    │ Deterministic   │           │
│  │ Storage       │    │ State         │    │ Evidence Intel  │           │
│  │ (logs,metrics,│    │ (projects,    │    │ (correlation,   │           │
│  │  traces)      │    │  services,    │    │  deployment     │           │
│  │  (PLANNED)    │    │  incidents,   │    │  lookup, baselines)        │
│  └───────┬───────┘    │  hypotheses)  │    │  (PLANNED)      │           │
│          │            │  (PLANNED)    │    └────────┬────────┘           │
│          │            └───────┬───────┘             │                    │
│          │                    │                     │                    │
│          └────────────────────┼─────────────────────┘                    │
│                               ▼                                          │
│                    ┌────────────────────────┐                            │
│                    │  Incident Investigation │  (PLANNED)                │
│                    │  Evidence bundle,      │                            │
│                    │  Hypotheses, Tools,    │                            │
│                    │  Verification, Diagnosis│                           │
│                    └───────────┬────────────┘                            │
│                                │                                         │
│                                ▼                                         │
│                    ┌────────────────────────┐                            │
│                    │  Evaluation            │  (PLANNED)                │
│                    │  Frozen scenarios,     │                            │
│                    │  Repeatable runs,      │                            │
│                    │  Regression compare    │                            │
│                    └───────────┬────────────┘                            │
│                                │                                         │
│                                ▼                                         │
│                    ┌────────────────────────┐                            │
│                    │  Remediation (Future)  │  (PLANNED)                │
│                    │  Isolated workspace,   │                            │
│                    │  Tests/scans, Artifacts│                            │
│                    │  Human approval → PR   │                            │
│                    └────────────────────────┘                            │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

 > **Legend:** The diagram describes the future platform target. The bounded Phase 1A demo is implemented separately under `apps/phase1a/`; every unmarked platform component remains planned. The diagram is not a deployment diagram.

## Implementation Status

| Component | Status |
|-----------|--------|
| Architecture documentation | ✅ IMPLEMENTED |
| Benchmark schemas (JSON Schema) | ✅ IMPLEMENTED |
| 22 incident scenario fixtures | ✅ IMPLEMENTED |
| Validation CLI (`nexus-benchmark`) | ✅ IMPLEMENTED (installed console script) |
| Agent-view / ground-truth separation | ✅ IMPLEMENTED (allowlisted projection + temporal cutoff, tested) |
| Verification-step execution policy | ✅ IMPLEMENTED (`read_only` / `staging_experiment` / `human_approval_required`, registered-tool allowlist) |
| Automated tests (pytest) | ✅ VERIFIED (439 root tests at the Phase 1A implementation verification SHA; 11 Phase 1A app tests; see exact provenance in the status report) |
| Linting/formatting (Ruff) | ✅ IMPLEMENTED |
| CI (GitHub Actions) | ✅ IMPLEMENTED (triggers on `master`) |
| Dependency lockfile | ✅ COMMITTED (`uv.lock`; strict runtime/dev/build installs and hash-checked wheel smoke) |
| Phase 1A local synthetic demo and non-durable OTLP proof sink | ✅ IMPLEMENTED; PR #4 merged at `a01fe314c2518b14e34beb1de98d8e2fba02e330`; exact merge-commit CI run `49600396408` passed; WSL/Docker evidence is recorded in [Phase 1A status](docs/development/phase-1a-status.md) |
| Operational telemetry ingestion pipeline | ❌ PLANNED (Phase 2+) |
| AI investigation agent | ❌ PLANNED (Phase 4+) |
| UI / Dashboard | ❌ PLANNED (Phase 3+) |
| Database integrations | ❌ PLANNED (Phase 2+) |
| Remediation sandbox | ❌ PLANNED (Phase 7+) |
| GitHub App integration | ❌ PLANNED (Phase 8+) |

For commands and verification provenance, see the [Phase 0 status](docs/development/phase-0-status.md), [Phase 1A status](docs/development/phase-1a-status.md), and [development/release runbook](docs/operations/development-and-release-runbook.md).

**Readiness:** Phase 0 is the validated benchmark foundation. Phase 1A is merged and verified as a local synthetic demo, not an operational telemetry ingestion platform. The post-merge push workflow [49600396408](https://github.com/gm-prog/NEXUS-/actions/runs/49600396408) passed on exact merge commit `a01fe314c2518b14e34beb1de98d8e2fba02e330`. Phase 1B and later phases remain planned. No diagnosis-accuracy result, production readiness, or production deployment is claimed. See the [Phase 1A status report](docs/development/phase-1a-status.md) for the separate implementation-SHA WSL/Docker verification and the historical CI chronology.

## Quick Start

### Prerequisites

- Python 3.11+
- `uv` **0.13.0** on PATH, installed outside the project `.venv`
- Bash (Windows: WSL2)

### Installation

```bash
# Clone and enter repository
git clone https://github.com/gm-prog/NEXUS-.git
cd NEXUS-

# Enforce uv.lock, stage the locked build backend, then install editable
# without build isolation. See CONTRIBUTING.md for pinned uv setup.
./scripts/locked_sync.sh
source .venv/bin/activate
```

### Validate Benchmarks

```bash
# List all incident cases
nexus-benchmark list

# Validate all cases
nexus-benchmark validate

# Validate a specific case
nexus-benchmark validate --case INC-001
```

`validate` checks schema compliance (with `date-time`/`uuid` format checking
enabled), cross-file composition, the ambiguity-coverage ratio, the execution
metadata policy of every verification step, the temporal cutoff of every typed
investigation timestamp, and a tested allowlist excluding evaluator-only fields
(including `incident_window.end`). Future/malformed evidence is rejected, not
filtered. Schema-invalid cases have dependent checks explicitly marked NOT RUN.
This is fixture validation, not runtime authorization or AI diagnosis evaluation.

### Run Tests & Checks

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=nexus_benchmarks

# Lint and format check
ruff check .
ruff format --check .

# Build a wheel, install it in a clean environment and run the CLI from a
# directory outside the checkout
./scripts/wheel_smoke_test.sh
```

### Phase 1A Local Demo

The separate synthetic demo project and Compose topology are documented in [apps/phase1a](apps/phase1a/README.md). With Docker Compose installed, use:

```bash
scripts/phase1a.sh validate
scripts/phase1a.sh up
scripts/phase1a.sh run all --repeat 2
scripts/phase1a.sh logs
# Press Ctrl+C to stop following Collector logs, then run the next command.
scripts/phase1a.sh down
```

Every command uses a checkout-specific Compose project name (`scripts/phase1a.sh project` prints it; `NEXUS_PHASE1A_COMPOSE_PROJECT` overrides it). Windows drive, Git Bash `/c/...`, and equivalent WSL `/mnt/c/...` spellings share an identity; case-distinct POSIX paths remain distinct. The gateway uses a dynamically assigned loopback port resolved from that project's healthy Compose service, and reset, scenario traffic, and telemetry log reads remain scoped to the same project. The smoke runner keeps its bounded Collector checks and accepts `--verify-telemetry` only with `--scenario all`. Telemetry export is asynchronous and is not coupled to HTTP responses; a Collector failure degrades evidence but does not change a scenario response. Isolation is considered complete only after API traffic, Compose resources, and Collector evidence are verified together by the two-project Docker integration test and full telemetry smoke.

The original Phase 1A scenario slice covers INC-001, INC-005 and INC-006; the bounded P1B-003 extension adds INC-002; the bounded P1B-004 extension adds INC-003 with distinct user-service/auth-service processes and a PostgreSQL index-drop scenario. Both extensions reuse the same local demo harness. The demo exports ephemeral OTLP evidence to local Collector stdout. It does not change the Phase 0 benchmark CLI contract. WSL/Docker runtime verification at implementation commit `d85a62faef33f5c1af32d1173e5869ff726e6672` passed the full Phase 1A smoke and scoped cleanup. The exact PR merge commit was separately validated by post-merge CI run `49600396408`; Python 3.12 ran Compose smoke and cleanup, while Python 3.11 skipped those Compose-specific steps by workflow design. This is not a production-readiness or AI-investigation claim. See [Phase 1A status](docs/development/phase-1a-status.md) for provenance and older failed attempts.

### Command Contract

`nexus-benchmark` is installed as a real console script
(`nexus_benchmarks.cli:main`). The benchmark schemas and fixtures ship inside
the wheel, so all three commands work from any directory:

```bash
nexus-benchmark --help
nexus-benchmark list
nexus-benchmark validate
```

## Documentation

- [Documentation map](docs/README.md)
- [Product requirements](docs/product/PRD.md)
- [Technical requirements](docs/architecture/technical-requirements.md)
- [User and operator flows](docs/product/user-flows.md)
- [UX design brief](docs/product/UX-design-brief.md)
- [API and integration specification](docs/integrations/API-integration-spec.md)
- [Data-contract inventory](docs/architecture/data-contracts-and-schema-inventory.md)
- [Feature backlog](docs/development/feature-backlog.md)
- [Development and release runbook](docs/operations/development-and-release-runbook.md)
- [Architecture Overview](docs/architecture/system-architecture.md)
- [Design Principles](docs/architecture/principles.md)
- [Domain Model](docs/architecture/domain-model.md)
- [Evidence Model](docs/architecture/evidence-model.md)
- [Incident Lifecycle](docs/architecture/incident-lifecycle.md)
- [Data Flow](docs/architecture/data-flow.md)
- [Schema Strategy](docs/architecture/schema-strategy.md)
- [Threat Model](docs/security/threat-model.md)
- [Permission Model](docs/security/permission-model.md)
- [ADRs](docs/decisions/)
- [Roadmap](docs/development/roadmap.md)
- [Testing Strategy](docs/development/testing-strategy.md)
- [Benchmark Details](benchmarks/README.md)
- [Phase 0 Status](docs/development/phase-0-status.md)
- [Phase 1A Demo](apps/phase1a/README.md)
- [Phase 1A Status](docs/development/phase-1a-status.md)

## Non-Goals / Current Limitations

- `uv.lock` pins dependency versions and artifact hashes, not the OS image or
  Python patch release; this is not a byte-for-byte build or security guarantee
- The answer-text scan detects verbatim copies, not semantic/paraphrased leaks;
  two exact reviewed observation overlaps are documented in ADR-0014
- No operational or durable telemetry ingestion/storage; Phase 1A only has an
  ephemeral local Collector proof sink
- No AI model integration or agent framework; no benchmark diagnosis accuracy has
  been measured. Passing validation establishes fixture/schema hygiene only
- No UI or dashboard; Phase 1A's HTTP routes are synthetic demo service APIs only
- No database (PostgreSQL, Redis, ClickHouse, etc.)
- No message queue (Kafka, etc.)
- No embeddings, RAG, or knowledge graph
- No code patching, shell execution, or PR creation
- No Kubernetes, Terraform, or cloud deployment
- No claims about detection/root-cause accuracy without executed evaluation
- **Public product naming is unresolved** — "NEXUS" is a working codename with known market collision (incident.io's Nexus)

## License

MIT License — see [LICENSE](LICENSE).
