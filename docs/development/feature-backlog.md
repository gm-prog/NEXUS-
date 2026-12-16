# NEXUS Feature Backlog — Phase 1B

- **Status:** Ordered planning backlog; not implementation authorization.
- **Last reviewed:** 2026-12-16.
- **Parent:** roadmap.md. **Product requirements:** ../product/PRD.md.

This decomposes the roadmap's full eleven-application-service topology and ten-scenario target into reviewable work packages.

## Backlog rules

- One PR delivers one bounded vertical slice or one prerequisite.
- Prefer deterministic scenario assertions over infrastructure-first work.
- Preserve fixture IDs, service roles, causal roles, temporal facts, and evaluator-only boundaries.
- Add only infrastructure required by mapping.
- PayCo, Redis, PostgreSQL, Kafka, and queue backends are dependencies/infrastructure, not app services.
- ClickHouse and PostgreSQL remain Phase 1B prototypes; no production choice before ADR-0006 update.
- No Phase 2 durable ingestion, Phase 3 UI, Phase 4 model integration, or remediation is included.

## Ordered work packages

| ID | Work | Dependencies | Acceptance evidence |
|---|---|---|---|
| P1B-001 | Freeze service/scenario/evidence matrix and initial relational contract for INC-001…010. Deliverables: [Phase 1B Scenario and Evidence Matrix](phase-1b-scenario-matrix.md) and [Initial Logical Relational Contract](../architecture/phase-1b-relational-contract.md) | PRD, roadmap, fixture review | Roles, dependencies, triggers, signal classes, assumptions, reset and negative assertions per case; define and review the initial relational contract needed by P1B-011 |
| P1B-002 | Reusable health/trigger/reset/smoke contracts | P1B-001 | Contract tests, deterministic reset, repeatability, project isolation, bounded cleanup; implementation evidence: [P1B-002 status](phase-1b-002-status.md) |
| P1B-003 | Add INC-002 timeout/pool-exhaustion behavior | P1B-001/002 | Implemented in [P1B-003 status](phase-1b-003-status.md); order-service pool leak and reset, bounded timeout actor, fixture-mapped evidence. Original implementation SHA `630658b5e359ca18f5dc99149c0901b5d0a54928` passed hosted CI run `49735875096` (20 Phase 1A application tests); the subsequent documentation-only SHA `1ed296187eeb684a7d997d1b89f4fa254f8ee9e7` passed run `49737975666`. Latest remediation verification: code/test SHA `827e4a6095c9c47db6ab52a57600f87085c9e6a4` passed hosted CI run `49746089574` with `448` root tests and `23` Phase 1A application tests on Python 3.11 and 3.12; Python 3.12 Compose validation, INC-002 bounded leak/exhaustion/reset smoke, six-service Collector receipt and scoped cleanup passed, while Python 3.11 Compose-specific steps were skipped by workflow design. Earlier runs did not test later commits. |
| P1B-004 | Add distinct user-service/auth-service and INC-003 index-drop scenario | P1B-001/002 | Two processes, DB/index/query evidence, correct roles |
| P1B-005 | Add product-service and INC-004 Redis/cache-storm scenario | P1B-001/002 | Distinct process, Redis outage/failover evidence, external/system trigger preserved |
| P1B-006 | Add notification-service and INC-007 memory/OOM behavior | P1B-001/002 | Distinct worker, bounded pressure, OOM/restart evidence, safe cleanup |
| P1B-007 | Add analytics-service and INC-008 CPU/recursion diagnostics | P1B-001/002 | Distinct process, bounded stress, attributable diagnostic evidence |
| P1B-008 | Add email-service and INC-009 queue backlog | P1B-001/002 | Separate worker from notification-service, queue depth/backlog/stuck-job evidence |
| P1B-009 | Complete inventory-service/Kafka consumer and INC-010 poison message | P1B-002 | Consumer crash/lag/message evidence; do not invent producer role; deterministic cleanup |
| P1B-010 | ClickHouse telemetry measurement prototype | P1B-001 and representative generation | ADR-0006 telemetry battery, raw results, commands and load profile |
| P1B-011 | PostgreSQL application-state measurement prototype | P1B-001 (including its defined and reviewed initial relational contract) | ADR-0006 transaction/query/JSON battery and SQLAlchemy/Alembic migration evidence |
| P1B-012 | Cross-scenario integration and clean-checkout smoke | P1B-003…011 | All ten cases pass mapped assertions, no cross-project leakage, scoped resource cleanup |
| P1B-013 | Publish Phase 1B evidence and ADR-0006 recommendation | P1B-010…012 | Exact SHA, tests, runtime results, measurements, limitations and reversible decision rationale |

Reorder only for a documented dependency or measured constraint; update the PR and backlog rationale.

## Cross-cutting acceptance

- [ ] For scenario packages that introduce trigger/result/reset behavior, those operations are deterministic and bounded.
- [ ] Relevant signals are received and attributed to resource/service identity where the package introduces or changes that behavior.
- [ ] Fixture facts, synthetic observations, assumptions, and supplemental instrumentation are labelled separately.
- [ ] Positive and negative assertions cover the behavior introduced or changed by the package, including applicable failure paths.
- [ ] Runtime-boundary verification, process/container/network/storage checks, project isolation, and scoped cleanup apply when a package introduces or changes those boundaries.
- [ ] Matrix-only or contract/planning prerequisites (including P1B-001) satisfy their documented planning/contract acceptance evidence; they do not require artificial runtime tests for behavior they do not implement.
- [ ] No production endpoints, real third-party credentials, or secrets are introduced.
- [ ] Applicable locks, Ruff, unit/contract/integration tests, and exact-head CI pass.
- [ ] Docs and status evidence update in the same PR.

## Definition of done

A package is done only when its code/tests/docs agree; positive and negative assertions pass for the behavior it introduces or changes; runtime behavior is verified at cross-process/container/network/storage boundaries when that package introduces or changes those boundaries; planning/contract-only packages satisfy their stated non-runtime acceptance evidence; exact-head CI succeeds; the PR has no unrelated scope; and status is reconciled after merge.

This is a planning artifact, not a live issue tracker. Link GitHub issues only once created.
