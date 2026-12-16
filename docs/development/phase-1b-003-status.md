# P1B-003 Status — INC-002 Order Pool Exhaustion

**State:** Implemented in the isolated feature worktree; Phase 1 and Phase 1B remain partial and in progress. This is one synthetic scenario slice, not the full eleven-application-service topology, a production database design, or the P1B-011 application-state prototype.

## Source and fixture boundary

- Base: `3fe55ad74f321bd70b01217d9b62133f3c7201d7` (`origin/master`, merged P1B-002).
- Original implementation SHA tested by hosted CI (run 49735875096): `630658b5e359ca18f5dc99149c0901b5d0a54928`. That commit was the PR head when the run executed and adds the verification-record update to this file on top of `3756d31b5afcfeb57ac3e847125db82ad5bb6525` (`test: update Collector expectations for INC-002`). That run did not validate the subsequent documentation update `1ed296187eeb684a7d997d1b89f4fa254f8ee9e7` (run 49737975666) or the later runtime remediation `827e4a6095c9c47db6ab52a57600f87085c9e6a4` (run 49746089574).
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

### Hosted CI evidence — original implementation SHA `630658b5e359ca18f5dc99149c0901b5d0a54928`

Hosted GitHub Actions [CI run 49735875096](https://github.com/gm-prog/NEXUS-/actions/runs/49735875096) validated the original implementation SHA `630658b5e359ca18f5dc99149c0901b5d0a54928` and completed with conclusion `success`. That SHA was the PR head when the run executed; the run did not validate the subsequent documentation update `1ed296187eeb684a7d997d1b89f4fa254f8ee9e7` or the later runtime remediation `827e4a6095c9c47db6ab52a57600f87085c9e6a4`.

| Evidence | Hosted result |
|---|---|
| Implementation SHA | `630658b5e359ca18f5dc99149c0901b5d0a54928` |
| CI run | [49735875096](https://github.com/gm-prog/NEXUS-/actions/runs/49735875096) — completed, `success` |
| Root pytest (Python 3.11) | PASS: 448 passed |
| Root pytest (Python 3.12) | PASS: 448 passed |
| Phase 1A application tests (Python 3.11) | PASS: 20 passed |
| Phase 1A application tests (Python 3.12) | PASS: 20 passed |
| Ruff formatting and lint | PASS in both matrix jobs (`ruff format --check .`, `ruff check .`) |
| Benchmark validation | PASS: All 22 cases valid; required composition, execution policy, temporal integrity, and agent-view separation checks passed |
| Python 3.12 Compose configuration validation | PASS (`scripts/phase1a.sh validate`) |
| Python 3.12 Compose integration | PASS: `scripts/phase1a.sh smoke` passed both passes over synthetic scenarios |
| Two-Compose-project isolation test | PASS: `tests/test_phase1a_docker_isolation.py::test_two_compose_projects_keep_gateway_state_and_collector_reads_separate` ran in the hosted root pytest jobs (the 448-passed summaries contain no skips) |
| INC-002 smoke and cleanup | PASS: smoke reported `PASS INC-002 bounded pool leak, exhaustion, and deterministic reset`; the `Always clean up Phase 1A Compose stack` step (`scripts/phase1a.sh down`) succeeded |
| Wheel smoke | PASS: wheel smoke job succeeded and reported `Wheel smoke test PASSED` |
| Python 3.11 Compose-specific steps | SKIPPED by workflow design: `if: matrix.python-version == '3.12'` applies to `Verify Compose integration environment`, `Run Phase 1A Compose integration smoke`, and `Always clean up Phase 1A Compose stack`. No Python 3.11 Compose validation is claimed. |

The INC-002 observations exercised by the smoke run are synthetic scenario telemetry emitted by the local demo stack; they are not production telemetry.

### Hosted CI evidence — subsequent documentation update SHA `1ed296187eeb684a7d997d1b89f4fa254f8ee9e7`

Hosted GitHub Actions [CI run 49737975666](https://github.com/gm-prog/NEXUS-/actions/runs/49737975666) validated documentation-only SHA `1ed296187eeb684a7d997d1b89f4fa254f8ee9e7` and completed with conclusion `success`. That documentation update did not change runtime code or tests and did not validate the later runtime remediation `827e4a6095c9c47db6ab52a57600f87085c9e6a4`.

### Remediation verification — 2026-12-16 — runtime remediation SHA `827e4a6095c9c47db6ab52a57600f87085c9e6a4`

- **Remediation commit:** `827e4a6095c9c47db6ab52a57600f87085c9e6a4`
- **Commit message:** `fix: correct INC-002 failure evidence and reset races`
- **Hosted CI:** [CI run 49746089574](https://github.com/gm-prog/NEXUS-/actions/runs/49746089574) completed with conclusion `success` at the exact remediation SHA `827e4a6095c9c47db6ab52a57600f87085c9e6a4`.

| Check | Result |
|---|---|
| Root pytest, Python 3.11 | 448 passed |
| Root pytest, Python 3.12 | 448 passed |
| Phase 1A application tests, Python 3.11 | 23 passed |
| Phase 1A application tests, Python 3.12 | 23 passed |
| Ruff format and lint | Passed in both matrix jobs |
| Benchmark validation | All 22 cases valid; required checks passed |
| Python 3.12 Compose configuration | Passed |
| Python 3.12 Compose smoke | Passed |
| INC-002 bounded leak/exhaustion/reset smoke | Passed |
| Six-service Collector receipt | Passed, including `order-service` and `inventory-timeout-actor` |
| Compose cleanup | Passed |
| Wheel smoke | Passed |
| Python 3.11 Compose-specific steps | Skipped by workflow design |

The remediation and its verification establish:

- **F1:** Only `psycopg_pool.PoolTimeout` is classified as pool exhaustion. Non-exhaustion acquisition errors produce generic failure logging without false exhaustion evidence.
- **F3:** Retention is disabled before reset's first await, and deterministic gated concurrency regression coverage verifies that an in-flight timeout is not retained after reset.
- The remediation added regression tests for genuine pool timeout, non-timeout acquisition failures and concurrent reset.
- Hosted CI run `49746089574` is the authoritative hosted verification for these fixes. It tested code/test SHA `827e4a6095c9c47db6ab52a57600f87085c9e6a4`, not any later documentation commit.
- The runtime remediation code/test SHA `827e4a6095c9c47db6ab52a57600f87085c9e6a4` remains validated by hosted CI run `49746089574`.
- The subsequent documentation-only commit `41fac88f087ffade89dbb4677f45a7e96cf2b62d` is validated by exact-head hosted CI run `49748958459`.
- A documentation-only CI run validates its own document revision; it does not replace the runtime remediation CI evidence for `827e4a6`. The PR description is authoritative for the exact latest documentation commit SHA and its CI run.

### Local Windows verification for the original implementation (limited; environment-specific)

The following local Windows evidence was collected for the original implementation on 2026-12-16. It is subordinate to the original-implementation hosted CI evidence above and does not claim results for steps the local environment could not execute.

| Check | Local Windows result |
|---|---|
| Repository/worktree preflight | PASS: launch checkout clean and left untouched; fetched `origin/master` equals the base above; isolated worktree started clean. |
| Psycopg lock resolution and locked sync | PASS: `uv lock --project apps/phase1a` resolved the pinned package set without changing the lock cutoff; `uv lock --project apps/phase1a --check` and locked dev sync passed; isolated app wheel build passed. |
| Ruff formatting, lint, benchmark CLI, diff check, Compose config | PASS: Ruff format/lint, `git diff --check`, Compose config validation, and benchmark CLI help/list/validate (all 22 cases valid) passed. |
| Focused INC-002 unit behavior | PASS when directly invoked: actor mode, controlled 20/20 leak, bounded 21st failure, connection return on database/dependency errors and cancellation, partial reset/retry, pool metrics, and safe log provenance. |
| Full Phase 1A application suite (local Windows) | The Windows pytest process reached the 20-test passing progress marker but did not return a final exit status. Superseded by hosted CI: 20 passed on both Python 3.11 and Python 3.12. |
| Full root pytest (local Windows) | The earlier local Windows run collected 447 tests and reached 100% progress with failures/skips, but the runner process did not return a final summary. That 447-test local collection is superseded by hosted CI: 448 passed on both Python 3.11 and Python 3.12. |
| Local Windows Compose smoke, two-project isolation, and root wheel smoke | NOT RUN locally: Docker Desktop's Linux engine named pipe was unavailable, and WSL Bash returned `Bash/Service/CreateInstance/E_ACCESSDENIED` for the root wheel smoke. No local Compose or wheel-smoke pass is claimed; these gaps are covered by the hosted CI results above. |

### Local remediation verification (limited; environment-specific)

The following local Windows remediation evidence is separate from the hosted CI evidence above; hosted CI run `49746089574` remains the authoritative remediation verification.

| Check | Local remediation result |
|---|---|
| Focused INC-002 tests | 7 passed |
| Full Phase 1A application tests | 23 passed |
| Phase 1A smoke/collector unit tests | 39 passed |
| Ruff format and lint | Passed |
| Benchmark validation | Passed |
| Compose config validation | Passed |
| `git diff --check` | Passed |
| Local full-repository pytest | NOT GREEN: local tooling/environment prerequisites (`uv`, installed CLI and shell wrapper compatibility) were unavailable. No local full-repository pass is claimed. |
| Local Compose runtime smoke | NOT RUN: local Docker daemon was unavailable. No local Compose runtime smoke pass is claimed. |

### Historical CI runs

- The first Draft PR workflow run, [49734718324](https://github.com/gm-prog/NEXUS-/actions/runs/49734718324), tested `81f67779b2a09f1a47ab2bb4ee5ea3f6ca884fec` and failed on two stale Collector assertions; those assertions were corrected in `3756d31b5afcfeb57ac3e847125db82ad5bb6525`.
- Run [49735275177](https://github.com/gm-prog/NEXUS-/actions/runs/49735275177) validated `3756d31b5afcfeb57ac3e847125db82ad5bb6525` and succeeded. It is historical evidence for that SHA and did not validate later commits.
- Run [49735875096](https://github.com/gm-prog/NEXUS-/actions/runs/49735875096) validated the original implementation `630658b5e359ca18f5dc99149c0901b5d0a54928` and succeeded; it did not validate the later documentation update or runtime remediation.
- Run [49737975666](https://github.com/gm-prog/NEXUS-/actions/runs/49737975666) validated documentation-only SHA `1ed296187eeb684a7d997d1b89f4fa254f8ee9e7` and succeeded; it did not validate the later remediation commit.
- Run [49746089574](https://github.com/gm-prog/NEXUS-/actions/runs/49746089574) validated runtime remediation SHA `827e4a6095c9c47db6ab52a57600f87085c9e6a4` and succeeded; it is the latest remediation verification and does not validate any later documentation commit.

The separate P1B-002 P3 KeyboardInterrupt smoke-cleanup follow-up remains outside this scenario slice. ADR-0006 remains unchanged: this scenario's isolated PostgreSQL is harness infrastructure and makes no durable telemetry or production application-state store decision.
