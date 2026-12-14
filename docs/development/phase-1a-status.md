# Phase 1A Status — Local Deterministic Demo

**Status: PARTIAL — the current Windows Docker Desktop worktree proof passes; exact-head hosted CI and local WSL verification remain pending.** This report does not declare Phase 1A complete or merge-ready. Hosted Compose smoke passed on commit `85fa998` in CI run `49384726745`, but that run does not validate the remediation commit described here; the next exact-head hosted CI run is a pending merge gate. The topology remains four application services (`api-gateway`, `checkout-service`, `order-service`, `payment-service`), the separate `payco-mock`, and one local Collector. Only INC-001, INC-005, and INC-006 are implemented. Phase 1B remains planned.

## Scope and fixture constraints

- Root Phase 0 project and root `uv.lock` are unchanged. Demo dependencies remain isolated in `apps/phase1a/pyproject.toml` and `apps/phase1a/uv.lock`. ADR-0015 remains unchanged; ADR-0016 remains Proposed.
- Only the gateway publishes a dynamically assigned loopback port; backend and mock ports are private. The runtime URL is resolved from the selected Compose project's healthy gateway. App containers run non-root, read-only with `/tmp` tmpfs and `no-new-privileges`. Collector output is ephemeral debug/stdout; there is no persistent volume or remote exporter.
- INC-001 preserves the initial-symptom two-minute versus evidence five-minute discrepancy; the proposed metric uses five minutes only. The controlled Python `ValueError` is not represented as a Java `NullPointerException` or an invented source line. Change/commit references are synthetic, not provider lookups.
- INC-005 calls `payco-mock` directly from checkout; payment-service is not in this causal path. The 30,000 ms value is virtual against the 10,000 ms timeout, with no sleep. The 99.5% → 12% synthetic percentage and per-call timeout evidence remain distinct; no denominator or local change is invented.
- INC-006 retains the 10,000 → 100 requests/minute configuration change and the explicit 95×503 / 3×429 / 2×forwarded harness assumption. The model is not fixture-provided truth. The synthetic model and actual HTTP decisions now use separate instruments and provenance. 429 is not 5xx. Synthetic config time `2024-01-20T07:59:00Z` remains distinct from fixture commit evidence `2024-01-19T15:00:00Z`; fixture trace evidence is absent and app traces are supplemental.

## Remediation implementation and regression coverage

- INC-006 model counts use `nexus.demo.synthetic.gateway.modeled_request_decisions` (`{request}`, `synthetic_harness_assumption`); actual HTTP decisions use `nexus.gateway.http.rate_limit.decisions` (`{request}`, `observed_http_request`) only on gateway proxy traffic. The simulation response labels all modeled values and explicitly says it records no real requests. Synthetic model counts are never added to the observed-request instrument.
- The gateway proxy captures its admission state once, before awaiting the downstream call, and uses that captured value for the local decision and for the metric. A downstream `httpx.HTTPError` now returns HTTP 503 and records that decision once when the request was admitted under an active rate limit. Regression tests cover a downstream failure (one `http_5xx`/503 decision) and a rate-limit reset or activation while the request waits for its response (the captured admission state stays authoritative).
- Status classification is explicit: `429` → `http_429`, 500–599 → `http_5xx`, otherwise → `forwarded`. In-memory metric-reader tests verify values, units, labels, scenario-only vs HTTP-only increments, and separation of the old mixed-counter failure mode.
- INC-005 virtual latency uses `nexus.demo.synthetic.logical_latency` (`ms`), emitted only for a PayCo mock 504; success-rate values remain in the `%` histogram. `nexus.payco.logical_timeouts` increments once per observed 504 and not for success. Tests cover a healthy call and repeated timed-out calls without wall-clock delay.
- Trigger/reset control calls now inspect all downstream responses. Rejected or unreachable services return HTTP 502 with completed/failed service names and partial status; response bodies, request data and tokens are not returned. Success response contracts are covered.
- Logs use `BatchLogRecordProcessor` with asynchronous batch export. No scenario or control HTTP response depends on Collector export or `force_flush()`: request paths no longer call the exporter, so export failure cannot replace a valid scenario response with HTTP 500. Lifecycle shutdown still force-flushes and closes all providers boundedly, reports failures rather than silently ignoring them, and is idempotent. The pinned OpenTelemetry 1.38.0 APIs are used explicitly: `OTLPLogExporter(..., timeout=5.0)` (seconds) bounds one export attempt and `export_timeout_millis=5000` bounds one background batch export. An in-memory exporter test verifies structured attributes, service identity and shutdown; a regression test injects both a failing `flush_logs` and a failing exporter and confirms the INC-001 controlled 500, the healthy routes and the INC-005 504 still respond as designed.
- Collector proof captures a UTC cutoff before smoke traffic, calls Compose logs with `--since` and timestamps, parses `service.name` only within signal resource blocks, and waits boundedly for an explicit service-by-signal matrix. Traces and metrics require all five services; logs require `api-gateway`, `checkout-service`, `payment-service`, and `payco-mock`. `order-service` emits no scenario business log by design. Tests reject stale-only output, absent log/service pairs, wrong-signal identities, and broad marker/name matches without resource associations. These assertions were not weakened.
- Checkout identity is explicit: Windows drive paths, Git Bash `/c/...` paths, and equivalent WSL `/mnt/c/...` paths are normalized to one case-insensitive Windows identity; POSIX paths retain case and distinct directories remain distinct. The gateway port is dynamically assigned on loopback. Reset, scenario/smoke HTTP traffic, Compose resources, and Collector log reads use the same selected project; gateway resolution fails closed when the container is absent, unhealthy, or not loopback-bound. `NEXUS_PHASE1A_COMPOSE_PROJECT` remains the explicit override and invalid values fail. The two-project Docker integration test verifies distinct ports, B-to-A state isolation, and Collector log scope. Unit and contract tests alone are not runtime proof.
- The smoke CLI rejects `--verify-telemetry` unless `--scenario all`, because the Collector matrix covers the complete scenario set and no scenario-specific signal/service expectations exist. The full matrix for `--scenario all` is unchanged.

## Current isolation remediation validation

Validation was run in the current worktree before commit. Root Ruff lint passes; formatting checks pass for all changed Python files. The repository-wide Ruff format check reports only the protected, untracked `docs/development/phase1a-otel-logs-root-cause.md` code sample, which was intentionally left untouched. Compose `config --quiet` passes. Phase 1A application tests pass (11). The root suite reports 418 passed and 6 setup errors because `uv` is not installed on the host; each error is from the dependency-lock test fixture requiring `uv 0.13.0` on `PATH`.

The actual two-project Docker integration test passes: both Compose projects start with distinct loopback ports; an INC-006 trigger and reset in project B leave project A at its original rate limit; B's scenario-specific Collector records are present in B and absent from A; and B's smoke verifies current-run traces, metrics, and logs. `scripts/phase1a.sh smoke` also passes all three scenarios twice and the full Collector signal/service matrix. The smoke stack was removed with the checkout-scoped `scripts/phase1a.sh down`. These are Windows Docker Desktop results in this worktree, not WSL or hosted exact-head CI results.

## Image pin review

- Python is pinned to `python:3.12.15-slim-bookworm`. CPython’s official `v3.12.15` tag was dated 2026-09-30. The official Docker Library `python` metadata at commit [`2fde087`](https://github.com/docker-library/official-images/commit/2fde087b614c3bfc43eb55eb41133371fcb6260d) records `3.12.15-slim-bookworm` and lists multiple architectures. Compared with the previous 3.12.12 base, upstream CPython changes include security fixes such as CVE-2026-2297, CVE-2026-3644, CVE-2026-4224 and CVE-2026-12003 (see [the official tag comparison](https://github.com/python/cpython/compare/v3.12.12...v3.12.15)). The exact patch tag is retained rather than floating `3.12`/`latest`.
- Collector is pinned to `otel/opentelemetry-collector-contrib:0.162.0`, an official release published 2026-09-29 ([core release notes](https://github.com/open-telemetry/opentelemetry-collector/releases/tag/v0.162.0), [contrib release notes](https://github.com/open-telemetry/opentelemetry-collector-contrib/releases/tag/v0.162.0)). An attempted newer `0.163.0` exact pin was rejected by Docker Hub as `not found` in remediation CI run 45062447730, so it is not retained. Reviewed `0.162.0` breaking changes concern unrelated processor/scraper/helper components; enabled OTLP receiver, batch processor, debug exporter and health-check extension configuration is unchanged. The isolated OTLP SDK/exporter packages remain pinned at 1.38.0; no dependency lock changes were needed. Compose pulled and started `0.162.0` in runs 45062565084 and 45062860923, with traces/metrics received, but neither run completed the log receipt smoke. The full telemetry smoke then passed in run `49384726745` at commit `85fa998`.
- Exact version tags are used, not floating tags. Registry manifest digests were not independently available through the allowed GitHub metadata access, and no image scanner or Docker daemon is available in Arena. GitHub repository advisory endpoints returned 404; this is **not** a claim that either image has no CVEs. The required real image pull/build/start and Compose smoke are delegated to the new hosted Compose CI run; its result is recorded below after completion.

## Validation evidence and provenance

These categories prove different things: unit/contract tests prove local code behavior, not real multi-container behavior; hosted Compose CI proves runtime behavior on its runner, not on Samrat’s machine; only the OpenCode WSL run establishes behavior in the user’s local Docker environment.

| Check | Result | Evidence / limit |
|---|---|---|
| Root lock and dependency sync | PASS | `uv lock --check`; `./scripts/locked_sync.sh` with pinned `uv==0.13.0`. Root `uv.lock` unchanged. |
| Root formatting and lint | PASS | `.venv/bin/ruff format --check .`; `.venv/bin/ruff check .`. |
| Root tests | PASS | `.venv/bin/python -m pytest -v`: 390 passed at the baseline, including Collector transcript/parser regressions; 410 passed after the remediation. On this Windows host one `test_dependency_lock` subprocess test fails because it passes a Windows path to `bash`; it is unrelated to this change and is not covered by the Linux CI result. |
| Phase 0 fixture validation | PASS | `.venv/bin/nexus-benchmark validate`: all 22 cases valid; composition, execution-policy, temporal-integrity and agent-view checks passed. |
| Root wheel smoke | PASS | `./scripts/wheel_smoke_test.sh`: packaged all 22 fixture bytes and installed CLI help/list/validate succeeded outside the checkout. |
| Isolated app lock/sync/tests | PASS | `uv lock --project apps/phase1a --check`; `uv sync --project apps/phase1a --locked --group dev`; app tests: 8 passed at the baseline on Python 3.11.2; 11 passed after the remediation on Python 3.12.5. |
| Five-process HTTP smoke without Docker/OTLP | PASS, limited | Ran all three scenarios twice through five independent local service processes; all assertions passed and all service ports were closed after termination. This does not establish Compose or Collector receipt. |
| Docker/Compose in Arena | NOT RUN — unavailable | `docker` is not installed (`command not found`); `docker version`, `docker compose version`, `scripts/phase1a.sh validate`, and Arena-local `scripts/phase1a.sh smoke` cannot be run here. |
| Remediation tests (uncommitted working tree) | PASS | Root: 409 passed, 1 environmental failure in `test_dependency_lock.py` (its subprocess passes a Windows path to `bash`), 1 skip in the new project-name test on this host (bash resolved through WSL sees `/mnt/c/...`). App: 11 passed, including the new INC-006 accounting, flush-failure and downstream-failure regressions. Root `ruff format --check` and `ruff check` pass for every committed file; one untracked investigation note is not formatted and is not part of this change. |
| Windows Docker Desktop Compose smoke (remediation working tree) | PASS | `scripts/phase1a.sh validate` passed; `scripts/phase1a.sh smoke` passed with all three scenarios twice and current-run traces, metrics and logs verified; `scripts/phase1a.sh down` removed only project `nexus-phase1a-bfc8e606e867` (0 containers left, unrelated projects untouched). This is Docker Desktop on Windows, not WSL and not hosted CI. |
| WSL/Docker on Samrat’s machine | PENDING / NOT RUN | Must be performed by OpenCode in a clean worktree at the exact PR SHA; see handoff below. |

### CI run-to-commit record

Run IDs and full tested SHAs were checked directly against GitHub Actions metadata. Runs before remediation are baselines, not proof that remediation changes passed.

- **Pre-remediation:** [run 45059712352](https://github.com/gm-prog/NEXUS-/actions/runs/45059712352), tested only `f6234369b171be27d0f0d235e52b21b688b83d47`, conclusion **success** (Python 3.11, Python 3.12 including Compose smoke, and wheel smoke).
- **Exact starting-head baseline:** [run 45059855211](https://github.com/gm-prog/NEXUS-/actions/runs/45059855211), tested `6b4fe6ca9350ec7b683c3b033eb8688fe0c6e84d`, conclusion **success** (Python 3.11, Python 3.12 including Compose smoke, and wheel smoke). This was the remediation starting point, not a remediation run.
- **First remediation attempt:** [run 45062447730](https://github.com/gm-prog/NEXUS-/actions/runs/45062447730), tested only `28e2c3acb5b66fdcddde2b84ea14cc732e7c8193`, conclusion **failure**. Python 3.11 validation and wheel smoke passed; Python 3.12 tests/app validation passed, but Compose startup failed because Docker Hub returned `not found` for the newly selected `0.163.0` image. The Python 3.12 cleanup step ran successfully. The base was changed to exact tag `0.162.0`; that tag's runtime pull/build/smoke is still unverified.
- **Second remediation attempt:** [run 45062565084](https://github.com/gm-prog/NEXUS-/actions/runs/45062565084), tested only `de3f4856e802003aca236d1964429ed60d4c57be`, conclusion **failure**. Python 3.11 validation and wheel smoke passed; Python 3.12 tests/app checks and Compose validation passed, and the Compose smoke reached the current-run Collector receipt poll. Traces/metrics were associated, but all expected log-resource pairs were missing; the required cleanup step passed. This rules out the earlier `.163.0` pull failure but does not verify the telemetry smoke. The BatchLogRecordProcessor schedule/export bounds are now explicit and timeout diagnostics include parsed signal/resource counts.
- **Third remediation attempt:** [run 45062860923](https://github.com/gm-prog/NEXUS-/actions/runs/45062860923), tested only `c924bf3ae6ecfa0be1a509c2d205a04d94bdf005`, conclusion **failure**. Python 3.11 validation and wheel smoke passed; Python 3.12 tests/app checks and Compose validation passed, and cleanup passed. The Compose smoke still received no Collector log resource blocks (`logs=0`) while all five trace and metric resources were present. The latest change explicitly force-flushes the critical demo log events off the event loop before their HTTP response; an exact-head runtime rerun is pending.
- **Explicit-flush attempt:** [run 45063295769](https://github.com/gm-prog/NEXUS-/actions/runs/45063295769), tested only `85c4996dfefc25683de7ce7257a0da1a7aaf2ab9`, conclusion **failure**. Wheel smoke and Python 3.11 validation passed; Python 3.12 tests, app checks, and Compose validation passed; Compose telemetry smoke failed after 25s with traces=20, metrics=130, logs=0; cleanup passed. Critical business/control logs now call the SDK force-flush off the async event loop before responding, but this did not resolve the Compose symptom. The exporter wiring or runtime behavior still needs investigation; do not describe the log-export blocker as fixed.
- **Post-documentation exact-head rerun:** [run 45063614376](https://github.com/gm-prog/NEXUS-/actions/runs/45063614376), tested only `3de6fcde58f92fe0a4bb4d374e8875312afe25ce`, conclusion **failure**. Python 3.11 validation and wheel smoke passed; Python 3.12 tests/app checks and Compose validation passed; Compose smoke again timed out with traces=24, metrics=130, logs=0; cleanup passed.
- **Hosted Compose smoke passed at the PR head:** [run 49384726745](https://github.com/gm-prog/NEXUS-/actions/runs/49384726745), pull-request event, tested only commit `85fa998162eb1c98b5b3f60361b9d502ac5f6cbd`, conclusion **success**. All validation jobs, the Phase 1A Compose smoke and cleanup passed at that commit. This run is the last hosted evidence. It does **not** test the remediation commit described in this file, because that commit did not exist when the run started.
- **Next exact-head run after the remediation:** PENDING — an explicit merge gate. Record the full SHA, Actions run ID/link, conclusion, and individual job/step results only after the run finishes. Do not infer the tested SHA from the PR head or a commit message, and do not record this remediation as hosted-CI-verified before that run finishes.

## OpenCode WSL verification handoff

**Run only after Arena pushes the remediation and records the new full PR head SHA in this file.** Use a clean worktree so local edits are preserved. Substitute the exact recorded SHA below; do not checkout a stale branch snapshot.

```bash
# From the existing repository, preserve local edits and create a separate worktree.
git status --short --branch
git fetch origin
git worktree add --detach ../NEXUS-phase1a-verify <EXACT_REMEDIATION_SHA>
cd ../NEXUS-phase1a-verify
git status --short --branch
git rev-parse HEAD
# Confirm HEAD equals the exact SHA recorded above and the worktree is clean.

docker version
docker compose version
scripts/phase1a.sh project   # checkout-specific Compose project name
scripts/phase1a.sh down
scripts/phase1a.sh validate
scripts/phase1a.sh smoke

PROJECT="$(scripts/phase1a.sh project)"
docker compose -f apps/phase1a/compose.yaml --project-directory apps/phase1a --project-name "$PROJECT" ps --all
# Inspect published ports: only api-gateway should publish a loopback port.
docker compose -f apps/phase1a/compose.yaml --project-directory apps/phase1a --project-name "$PROJECT" config --format json
docker compose -f apps/phase1a/compose.yaml --project-directory apps/phase1a --project-name "$PROJECT" logs --no-color --timestamps otel-collector
scripts/phase1a.sh down
docker compose -f apps/phase1a/compose.yaml --project-directory apps/phase1a --project-name "$PROJECT" ps --all
```

Confirm all services became healthy; all scenario passes (three scenarios twice) succeeded; current-run trace/metric/log evidence matches the documented signal/service matrix; only gateway has the loopback host binding; and no project containers/network or generated telemetry remain after scoped `down`. Do not run global Docker prune or delete unrelated resources. Capture command output, report mismatches without local edits, and leave this status PENDING until the result is supplied.

## Remaining gates

1. **Pending merge gate:** the exact-head hosted CI run for the remediation commit, including the Compose build/start/health and telemetry smoke against the two reviewed image pins. The passing run `49384726745` covers the earlier head `85fa998` only.
2. **Pending:** local WSL/Docker verification at the exact remediation SHA, per the handoff above.
3. **Pending:** independent review.

ADR-0016 remains Proposed. No declaration of Phase 1A completion or merge recommendation is made here. Phase 1B and all later services/scenarios remain out of scope.
