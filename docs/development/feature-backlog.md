# NEXUS Feature Backlog — Phase 1B

- **Status:** Ordered planning backlog; not implementation authorization.
- **Last reviewed:** 2026-12-15.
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
| P1B-001 | Freeze service/scenario/evidence matrix and initial relational contract for INC-001…010 | PRD, roadmap, fixture review | Roles, dependencies, triggers, signal classes, assumptions, reset and negative assertions per case; define and review the initial relational contract needed by P1B-011 |
| P1B-002 | Reusable health/trigger/reset/smoke contracts | P1B-001 | Contract tests, deterministic reset, repeatability, project isolation, bounded cleanup |
| P1B-003 | Add INC-002 timeout/pool-exhaustion behavior | P1B-001/002 | Inventory timeout represented as an external dependency or harness actor, order impact, correct timeout source and pool evidence; do not invent an inventory application process or fixture service ID |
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

- [ ] Trigger, result, and reset are deterministic and bounded.
- [ ] Relevant signals are received and attributed to resource/service identity.
- [ ] Fixture facts, synthetic observations, assumptions, supplemental instrumentation are labelled separately.
- [ ] Negative and failure paths, including partial dependency failure, are tested.
- [ ] No production endpoints, real third-party credentials, or secrets.
- [ ] Project isolation and scoped cleanup are tested.
- [ ] Locks, Ruff, unit/contract/integration tests and exact-head CI pass.
- [ ] Docs and status evidence update in same PR.

## Definition of done

A package is done only when code/tests/docs agree; positive and negative assertions pass; runtime behavior is verified for cross-process/container/network/storage boundaries; exact-head CI succeeds; PR has no unrelated scope; and status is reconciled after merge.

This is a planning artifact, not a live issue tracker. Link GitHub issues only once created.
