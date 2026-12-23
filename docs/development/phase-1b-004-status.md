# P1B-004 Status — INC-003 Slow Query Regression After Index Drop

**State:** Implemented in the isolated feature worktree; Phase 1 and Phase 1B remain partial and in progress. This is one synthetic scenario slice, not the full eleven-application-service topology, a production database design, or the P1B-011 application-state prototype.

## Source and fixture boundary

- Base: `8d1613ae01067935e4e3a7239fe299c9126c4f1d` (`origin/master`, merged P1B-003 INC-002).
- Case and environment: `INC-003`, `env-prod-us-east-1`.
- Fixture service IDs and roles: `svc-004-user` / `user-service` — primary impact; `svc-005-auth` / `auth-service` — downstream impact.
- Synthetic change observation: `chg-001-deploy-migration-drop-index`, commit `mno345pqr678`, deployment `deploy-791`, service `svc-004-user`, `ci-bot`, at the fixture's `2024-01-17T08:45:00Z` and `2024-01-16T14:00:00Z` timestamps.
- Evidence IDs: `ev-001-metric-query-latency`, `ev-002-log-slow-query`, `ev-003-deployment-migration`, `ev-004-commit-migration`, `ev-005-baseline-query-perf`.
- Index: `idx_users_email` on `users.email`.
- Investigation cutoff: `2024-01-17T09:15:00Z`. Emitted fixture event and collection timestamps are at or before that cutoff. Runtime collector timestamps identify when this local synthetic demo emitted the observations, not new fixture events.
- Runtime projection does not read fixture ground truth or evaluator-only fields.

## Implementation and bounds

- Distinct `user-service` and `auth-service` processes added as fixture application services; `index-migration-actor` is a private harness actor without a fixture service ID; `user-postgres` is isolated PostgreSQL infrastructure.
- The existing `/api/v1/auth/login` route on auth-service calls `POST /api/v1/users/lookup` on user-service with a bounded 150 ms client timeout and returns HTTP 504 when that bound trips.
- PostgreSQL image: `postgres:18.7-alpine3.25`. It has no published host port, uses an explicit `pg_isready` health check, a project-scoped data volume (`user-postgres-data`), and distinct least-privilege roles.
- Role separation: `user-service` uses `nexus_user_reader` (SELECT-only on `public.users`); `index-migration-actor` uses `nexus_user_migrator` (executes only fixed drop/restore/analyze functions for the one named index; cannot SELECT, INSERT, UPDATE, or DELETE on `users`; cannot drop unrelated tables); PostgreSQL initialization admin (`postgres`) is used only for provisioning.
- Driver: `psycopg==3.3.6`, `psycopg-binary==3.3.6`, `psycopg-pool==3.3.3`, reused from the existing lock. No lockfile change.
- Dataset: 200,000 synthetic rows with unique email values (`user000000@example.invalid` through `user199999@example.invalid`); the fixture references 2.5 million rows. The reduction is an explicit harness assumption. `ANALYZE` runs after seeding so the planner chooses its plan from real statistics.
- Query: `SELECT user_ref FROM users WHERE email = %s` (parameterized, no interpolation).
- Plan proof: `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` collected before trigger, after trigger, and after reset. `query_plan.py` classifies the plan recursively: `Index Scan`/`Index Only Scan`/`Bitmap Index Scan` → index plan; `Seq Scan` on `users` → sequential plan.
- Timing: 5 samples per measurement using `time.perf_counter()` monotonic clock; `summarize_samples` reports count, min, median, p95, max.
- Trigger sequence: capture baseline plan → verify index present → drop index via migration actor → verify index absent → enable degraded behavior → emit change observations. Components are tracked as completed/failed; partial failure rolls back the index drop.
- Reset sequence: disable degraded behavior → restore index via migration actor → run `ANALYZE` → verify index and healthy plan → clear scenario state and measurements → verify user-service and auth-service health. A failure in one cleanup component does not silently prevent attempts to restore other components.
- Trigger emits synthetic deployment/commit observations for `deploy-791` and `mno345pqr678` with explicit synthetic provenance.
- Auth-service downstream timeout: 150 ms client bound; the real query is fast enough that the bound trips only because the degraded path is enabled (the user lookup executes the sequential scan and then waits for the synthetic harness delay). The 30-second fixture value is recorded separately as a fixture-logical value, not a measured local latency.
- Telemetry: user-service records real measured durations in `nexus.db.query.duration` with `nexus.provenance=actual_harness_measurement`; fixture 5 ms and 30,000 ms p99 values are recorded separately in `nexus.fixture.synthetic.query_latency` with explicit fixture provenance. Auth-service records real 504 downstream-timeout evidence with `nexus.provenance=synthetic_harness_timeout_bound`. No email address, query body, or DSN is logged.
- Bounded-cardinality telemetry: no email, user ID, credential, or arbitrary query text as metric labels.

## Verification record

### Local verification

- Phase 1A application tests: 28 passed (including 5 INC-003 tests and 1 plan-classification test).
- Root collector/gateway tests: 35 passed.
- Ruff formatting and lint: passed.
- Benchmark validation: pending.
- Compose config validation: pending.
- Docker smoke: not run locally (Docker daemon availability unknown).

### F2/F3/F4/F7 remediation (commit `170aa0a`)

- F2 trigger recovery: `restore_after_failure` now queries migration status to
  determine actual index state; restoration attempted regardless of local dropped flag.
- F2 reset: `reset_inc003` always attempts restoration even if service disable fails;
  verifies index presence via status query and healthy plan after restoration.
- F3: migration role status extended with INSERT/UPDATE/DELETE/MAINTAIN SELECT
  privilege checks, schema CREATE check, and additional privilege probes.
  `maintain_allowed` is now `false` for `nexus_user_migrator`.
- F4: smoke script role verification extension in progress.
- F7: Docker root cause identified (`CREATE INDEX` inside PL/pgSQL function is invalid
  syntax; fixed with `EXECUTE`); user-postgres container now healthy.
- All 28 tests pass after remediation.

### Pending

- Hosted CI verification on the exact PR head SHA `170aa0a`.
- Docker/Compose runtime smoke with scoped cleanup: pending local Docker availability.
- Two-project isolation test: pending local Docker availability.

## Limitations and deferred items

- The 200,000-row dataset is a harness assumption; the fixture references 2.5 million rows. `ANALYZE` runs so the planner chooses its plan from real statistics, but the smaller dataset may not reproduce the exact production plan cost.
- Measured local query latencies are not the fixture's production 30-second value. The fixture's 5 ms and 30,000 ms p99 values are recorded as separately labelled fixture values.
- The auth-service 150 ms client timeout is a synthetic harness bound, not a fixture value.
- The `index-migration-actor` is a synthetic harness actor, not a fixture application service; it has no fixture service ID.
- PostgreSQL is scenario infrastructure, not a fixture application service or the P1B-011 application-state prototype.
- ADR-0006 remains unchanged: this scenario's isolated PostgreSQL is harness infrastructure and makes no durable telemetry or production application-state store decision.
- No Phase 2, 3, 4, or 7 work included. No remediation code. No AI model or investigator tooling.

## Final remediation update (2026-12-16)

### Changes made in this remediation pass

1. **F2 trigger reconciliation**: `restore_after_failure()` now treats every submitted drop request as potentially committed. `index_absent` defaults to `True` (assume potentially committed). Status establishment is tracked separately. Timeout and non-200 branches in step 3 now invoke `restore_after_failure()` before returning failure. Status-unavailable case records `index-migration-actor:index-status` in failed components.

2. **F2 reset fail-open**: `reset_inc003()` status check now uses collapsed if/elif/else for proper failure reporting. `execute_reset()` probe logic preserved: inc003_needed is True when scenario is active or when probe returns index_present=False. Probe failures do not auto-trigger reset_inc003() in non-INC-003 environments.

3. **F3 DDL boundary**: `unrelated_ddl_denied` probe changed from `DROP INDEX IF EXISTS public.idx_users_email` to `CREATE INDEX public.unrelated_idx ON public.users (email)` — testing an actually unrelated object. Test fake updated to raise PermissionError for `CREATE INDEX` statements. Ruff noqa directive removed (unused).

4. **Ruff**: `ruff format` and `ruff check` pass on `app.py` with zero issues.

### Test results

- Phase 1A scenario tests: 28/28 passed
- Smoke CLI tests: 17/17 passed
- Root test suite: 339 passed, 6 skipped, 2 environment-related failures (bash pipefail, Docker availability), 101 environment-related errors (missing CLI tools, installed CLI not built)
- Ruff format/lint: 0 issues

### Verification status

- Compose smoke: requires Docker daemon (not available in this environment)
- Two-project Docker isolation: requires Docker daemon (not available)
- Hosted CI on exact PR head: pending commit and push

## CI evidence correction (2026-12-16)

The pending statements above describe the local verification checkpoint and were
superseded by PR CI run
[49866382010](https://github.com/gm-prog/NEXUS-/actions/runs/49866382010) on
the exact then-current PR head `8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`.
The workflow completed successfully from `2026-12-16T18:01:08Z` through
`2026-12-16T18:03:40Z`.

- `Validate (Python 3.12)`, job `153664577463`, passed. It executed Compose
  environment validation and the Phase 1A Compose integration smoke
  (`18:03:04Z`–`18:03:35Z`), followed by scoped stack cleanup; all three steps
  succeeded.
- `Validate (Python 3.11)`, job `153664578003`, passed its Python tests,
  benchmark/CLI checks, and isolated Phase 1A application tests. Compose
  environment validation, Compose smoke, and Compose cleanup (steps 14–16)
  were **skipped by the workflow's Python 3.12 condition**; they were not run
  under Python 3.11.
- `Wheel smoke test`, job `153664578134`, passed.

This CI run verifies the original P1B-004 PR head only. It does not verify
subsequent remediation commits or replace the focused failure-injection,
role-boundary, Compose-smoke, Collector, and Docker-isolation evidence required
for this remediation pass.
