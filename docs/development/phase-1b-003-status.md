# P1B-003 Status — INC-002 Order Pool Exhaustion

**State:** Implemented in the isolated feature worktree; Phase 1 and Phase 1B remain partial and in progress. This is one synthetic scenario slice, not the full eleven-application-service topology, a production database design, or the P1B-011 application-state prototype.

## Source and fixture boundary

- Base: `3fe55ad74f321bd70b01217d9b62133f3c7201d7` (`origin/master`, merged P1B-002).
- Tested implementation head: `3756d31b5afcfeb57ac3e847125db82ad5bb6525`.
- Case and environment: `INC-002`, `env-prod-us-east-1`.
- The only affected fixture application service is `svc-003-order` / `order-service`. PostgreSQL is infrastructure. `inventory-service` is only a named downstream dependency; the timeout actor has no fixture service ID and is not an application inventory service.
- Synthetic change observation: `chg-001-deploy-order-v142`, commit `ghi789jkl012`, deployment `deploy-790`, version `1.4.2`, `svc-003-order`, `ci-bot`, at the fixture's `2024-01-16T14:00:00Z` and `2024-01-15T10:00:00Z` timestamps.
- Evidence IDs: `ev-001-metric-pool-usage`, `ev-002-log-pool-exhausted`, `ev-003-trace-inventory-timeout`, `ev-004-metric-inventory-latency`, `ev-005-commit-error-handling`, and `ev-006-deployment-order-v142`.
- Runtime projection does not read fixture ground truth or evaluator-only fields. Fixture cutoff is `2024-01-16T14:45:00Z`; emitted fixture event and collection timestamps are at or before that cutoff. Runtime collector timestamps identify when this local synthetic demo emitted the observations, not new fixture events.

## Implementation and bounds

- The existing `/api/v1/orders` route and order-service process now acquire a PostgreSQL connection, run `SELECT 1`, then call the private inventory-timeout actor while holding the connection.
- PostgreSQL image: `postgres:18.7-alpine3.25`. It has no published host port, uses an explicit `pg_isready` health check, a project-scoped data volume, and a least-privilege `nexus_order` role with a 20-connection limit. Local demo-only credentials stay in Compose configuration and are not returned or logged.
- Driver/pool: `psycopg==3.3.6`, `psycopg-binary==3.3.6`, `psycopg-pool==3.3.3`, locked under the existing `2026-10-18T00:00:00Z` cutoff. The cutoff was not changed. Psycopg's explicit `getconn()` / `putconn()` API implements the one modeled INC-002 timeout leak; healthy, database-error, non-timeout dependency-error, cancellation, and shutdown paths return or discard their checked-out connection.
- Pool: `min_size=20`, `max_size=20`, `max_waiting=20`, bounded startup/reconnect waits of 5 seconds, one-second connection and SQL statement timeouts, 1000 ms TCP user timeout, acquisition timeout of 150 ms, and readiness probe acquisition timeout of 100 ms. The retained-connection list is capped at 20.
- Harness assumption: actor delay is 300 ms; order-service client timeout is 50 ms; exhausted-pool acquisition waits at most 150 ms. The fixture's logical timeout values remain 30,000 ms and are labelled separately. No real 30-second wait is used.
- Trigger first enables the actor, then enables the order-service path. Reset first disables actor delays, then returns retained connections, attempts all other downstream cleanup, and verifies readiness. Partial reset reports failed components and retains failed connections for a retry.
- Trace context propagates order-service to the `inventory-timeout-actor`; span attributes label the external dependency `inventory-service` and explicitly record the missing pool return. Pool metrics distinguish actual checked-out state from fixture-compatible 40% / 100% modeled values. HikariCP-style exhaustion wording is explicitly synthetic, not an actual HikariCP runtime log.
- Negative evidence assertions exclude invented inventory service IDs/processes, Redis, database crash, network partition, evaluator-only fixture fields, and a claim that the dependency timeout itself is the order-service defect.

## Verification record

| Check | Result |
|---|---|
| Repository/worktree preflight | PASS: launch checkout clean and left untouched; target branch/path absent; fetched `origin/master` contains P1B-002 anchor and equals the base above; isolated worktree starts clean at that SHA. |
| Psycopg lock resolution | PASS: `python -m uv lock --project apps/phase1a` resolved the pinned package set without changing the lock cutoff. |
| Phase 1A lock check and locked sync | PASS: `python -m uv lock --project apps/phase1a --check`; `python -m uv sync --project apps/phase1a --locked --group dev` installed 38 locked packages and built the local editable app. |
| Focused INC-002 unit behavior | PASS when directly invoked: actor mode, controlled 20/20 leak, bounded 21st failure, connection return on database/dependency errors and cancellation, partial reset/retry, pool metrics and safe log provenance. |
| Full Phase 1A app suite | 20 tests reached the all-passing progress marker; the Windows runner process remained alive after test completion, so no final pytest exit status was captured. |
| Full root pytest | 447 collected; execution reached 100% with failures and skips, but the Windows runner process remained alive before the final summary. Exact pass/fail counts are unavailable from this run. This is not recorded as a pass. |
| Ruff | PASS: exact-head Python 3.11 and 3.12 CI jobs. |
| Compose config | PASS: local validation and both exact-head CI jobs. |
| Docker Compose smoke and two-project isolation | BLOCKED: Docker Desktop client is installed, but its Linux engine named pipe is unavailable (`docker info` cannot connect). No runtime integration result is claimed. |
| Benchmark CLI, wheel smoke | PASS: all 22 benchmark cases validate; hosted wheel smoke passes. |
| Exact-head hosted CI | PASS: [run 49735275177](https://github.com/gm-prog/NEXUS-/actions/runs/49735275177), head `3756d31b5afcfeb57ac3e847125db82ad5bb6525`; Python 3.11, Python 3.12 (including Compose integration), and wheel smoke all succeeded. |
| Push and Draft PR | PASS: branch pushed; [Draft PR #8](https://github.com/gm-prog/NEXUS-/pull/8). |

The separate P1B-002 P3 KeyboardInterrupt smoke-cleanup follow-up remains outside this scenario slice. ADR-0006 remains unchanged: this scenario's isolated PostgreSQL is harness infrastructure and makes no durable telemetry or production application-state store decision.

### Verification update — 2026-12-16

- App lock now also includes the exact `hatchling==1.27.0` build backend already required by `pyproject.toml`; `uv lock --check`, locked app sync, and isolated `uv build --wheel` passed. The lock cutoff remains unchanged.
- Repository Ruff format check, Ruff lint, `git diff --check`, Compose config validation, and benchmark help/list/validate passed; all 22 cases validate.
- Four focused INC-002 unit test functions passed when invoked directly. The full app pytest run reached 20/20 passing progress markers, but the Windows pytest process did not return an exit status. The root run collected 447 tests and reached 100% with failures/skips, then likewise failed to return a summary; it is not counted as a pass.
- Compose smoke and two-project runtime isolation are blocked because Docker Desktop's Linux engine named pipe is unavailable. Root wheel smoke could not start because WSL Bash returned `Bash/Service/CreateInstance/E_ACCESSDENIED`.
- Exact-head hosted CI run 49735275177 passed for Python 3.11, Python 3.12 (including Compose integration), and wheel smoke. It tested `3756d31b5afcfeb57ac3e847125db82ad5bb6525`, the current Draft PR head.

The first Draft PR workflow run, [49734718324](https://github.com/gm-prog/NEXUS-/actions/runs/49734718324), tested `81f67779b2a09f1a47ab2bb4ee5ea3f6ca884fec`. It exposed two stale Collector assertions; these were corrected. The subsequent exact-head workflow run listed above passed all jobs.
