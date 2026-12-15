# NEXUS Data Contracts and Schema Inventory

- **Status:** Implemented benchmark contracts plus conceptual future models.
- **Last reviewed:** 2026-12-15.
- **Database:** No application database or migration set exists.

## Source-of-truth inventory

| Data area | Authority | Status | Boundary |
|---|---|---|---|
| Incident case | benchmarks/schema/incident-case.schema.json | Implemented and validated | Fixture contains both investigator evidence and evaluator-only material |
| Evaluation result | benchmarks/schema/evaluation-result.schema.json | Schema implemented; scorer is not | Shape only; no metric semantics or running evaluator implied |
| Incident corpus | benchmarks/incidents/INC-001…INC-022 | 22 synthetic cases | Preserve IDs, causal roles, source limits, answer-key separation |
| Investigator view | src/nexus_benchmarks/agent_view.py | Implemented and tested | Allowlisted projection; never pass whole fixture to agent |
| Temporal rules | src/nexus_benchmarks/temporal.py, ADR-0012 | Implemented/tested for fixtures | investigation_cutoff is the boundary |
| Domain model | docs/architecture/domain-model.md | Conceptual, not persisted | Not SQL schema or ORM model |
| Phase 1B logical relational contract | [phase-1b-relational-contract.md](phase-1b-relational-contract.md) | Proposed/logical only; P1B-001 design input for P1B-011 | Not DDL, ORM, or migration; no database exists |
| Evidence model | docs/architecture/evidence-model.md | Conceptual | Source/provenance guidance |
| Schema evolution | schema-strategy.md and ADRs | Documented | Explicit version/compatibility review |
| Phase 1A state | apps/phase1a/src/phase1a_demo/ | In-memory synthetic state | Not a durable store |
| Phase 1A telemetry | SDK -> local Collector debug exporter | Ephemeral stdout | No retention/query backend |

## Data invariants

- Fixture/evidence IDs are stable; do not rename or invent identifiers casually.
- Investigator-visible data is an allowlisted projection. Ground truth, remediation guidance, evaluator-only fields, and answer keys must never cross that boundary.
- Respect investigation_cutoff; incident resolution time and post-cutoff events are not investigator evidence.
- Keep event time, collection time, and source time distinct; preserve offsets and provenance before normalization.
- Fixture fact, synthetic observation, harness assumption, and supplemental signal are distinct provenance classes.
- Evidence references must resolve to a retrievable source; a model-generated ID is not evidence.
- Unknown, contradictory, incomplete, stale, and absent evidence must remain representable.
- JSON Schema does not supply persistence, runtime authorization, or business correctness.

See ADR-0008, ADR-0010, ADR-0012 and evidence-model.md.

## Database and migrations

There is no PostgreSQL, ClickHouse, Redis, Kafka, queue database, ORM schema, Alembic migration, or durable telemetry store in the current platform. Phase 1A Collector exports to debug/stdout only.

The [Phase 1B initial logical relational contract](phase-1b-relational-contract.md) (P1B-001) is proposed logical design input for the P1B-011 PostgreSQL prototype. No database, SQL DDL, ORM model, or Alembic migration exists, and no production store is selected by it.

Phase 1B prototypes:
| Concern | Prototype | Measure | Not implied |
|---|---|---|---|
| Telemetry | Single-node ClickHouse + OTel Collector | Time/service/trace queries, aggregation, throughput, compression, cost | Not production selection |
| Application state | Single-node PostgreSQL + SQLAlchemy/Alembic | Transactions, joins, JSON queries, migrations, p99 | Not production commitment |
| Redis/Kafka/queue | Add only where scenario mapping needs it | Specific dependency/consumer/backlog behavior | Not platform-wide default |

Follow ADR-0006. Record raw results, environment, load profile, commands, resource budgets, limitations, and repeatability. Update ADR before Phase 2 storage selection.

## Contract change policy

For durable/external contracts: identify owners/consumers; define compatibility and field semantics; add valid/invalid examples and tests; version explicitly; define migration/backfill/rollback before persistence; preserve benchmark comparability; update schema strategy, data flow, domain/evidence model, API spec, and ADR as needed.

This inventory authorizes no DDL, ORM models, or production migration. Those are future scoped tasks.

## Future persistence design requirements

Before persistence, specify tenancy/query isolation, keys/relationships/deletion, event/observed/ingest time, retention/deletion/export, backup/restore/DR, access/encryption/redaction/audit, migration and rollback, data volume/index/partition, load profile and cost.

Related: domain-model.md, evidence-model.md, schema-strategy.md, ADR-0006.
