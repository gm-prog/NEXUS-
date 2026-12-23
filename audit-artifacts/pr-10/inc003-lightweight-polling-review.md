# PR #10 INC-003 Lightweight Measurement Polling - Verification Report

## 1. Preflight Verification

- **Repository:** `gm-prog/NEXUS-` (`origin` = `https://github.com/gm-prog/NEXUS-.git`)
- **PR #10 baseline:** `8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`
- **Original feature branch:** `feat/phase-1b-004-inc003-index-drop` at `8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59` (PR #10 head; unchanged)
- **Review branch:** `review/pr10-inc003-lightweight-polling-20261223`
- **Review branch HEAD at preflight:** `05178c03e2f02dafa4678b6ea671c62b850bf3e8` (matches expected corrective HEAD)
- **Working tree and index at preflight:** clean
- **PR #10 state at preflight:** OPEN, DRAFT, unmerged (base `master`, head `feat/phase-1b-004-inc003-index-drop` at `8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`)

PR #10's head is the original feature branch, not the review branch. Publishing
this report to the review branch does not modify PR #10.

## 1A. Arena Review Remediation (2026-12-23)

- **Starting review branch HEAD:** `b78db6eccd6c5de56758477d5a1a0dd9ea81f9ce`
- **Preflight:** worktree and index clean at `b78db6e...`; PR #10 was OPEN,
  DRAFT, unmerged at `8b91b6f...`; remote `master` was `8d1613a...`
- **Scope:** tests and report only; no production code changed
- **Publication:** one commit on `review/pr10-inc003-lightweight-polling-20261223`
  on top of `b78db6e...` changing only
  `apps/phase1a/tests/test_scenarios.py`,
  `tests/test_phase1a_smoke_cli.py`, and this report

### Findings disposition

- **ARENA-001 — FIXED.** Added parameterized real-gateway test
  `test_inc003_measurements_route_rejects_malformed_upstream` (6 cases:
  `missing_measurements`, `measurements_not_dict`, `missing_scenario_enabled`,
  `scenario_enabled_not_bool`, `upstream_json_not_object`,
  `invalid_upstream_json`). The test controls downstream responses through
  `ServiceRouter.response_bodies[("user-service", "/__internal__/query/status")]`,
  calls `GET /__demo__/inc003/measurements` through the gateway ASGI app, and
  asserts HTTP 502 with exactly `{"error": "inc003_measurement_status_unavailable"}`,
  only the `error` key, and no leaked marker from the malformed upstream body.
- **ARENA-002 — FIXED.** Added parameterized test
  `test_inc003_smoke_final_full_status_failures_abort` (3 cases: `http_502`,
  `non_dict_payload`, `transport_exception`) exercising the real
  `wait_for_inc003_degraded_measurement()` with a mocked transport. The first
  lightweight poll returns a valid degraded measurement, then the single final
  full-status fetch fails. The test asserts the explicit failure, exactly one
  `/__demo__/inc003/measurements` call and one `/__demo__/inc003/status` call
  (with the 35-second full-status timeout), and no extra sleeps or polls. Added
  `test_inc003_verify_does_not_emit_pass_when_final_status_fails` to assert
  `verify_inc003` raises and emits no `PASS INC-003` or reset after that failure.
- **ARENA-004 — FIXED.** Corrected the Section 2 validation wording from
  `type(...) is bool` to the implemented
  `isinstance(scenario_enabled, bool)` check in
  `apps/phase1a/src/phase1a_demo/app.py`.
- **ARENA-005 — FIXED (evidence reconciled 2026-12-23; see Section 5.2).**
  The initial remediation report overstated ARENA-005 as FIXED because its
  environment provenance was incomplete: `/tmp/nexus-pr10-phase1a-venv` is
  sync-only evidence with no passing test result explicitly tied to it;
  `/tmp/nexus-pr10-p1a-native-venv` has 43 passing tests recorded but its exact
  creating sync command was not recorded; the pre-existing Windows `.venv` is
  supplemental evidence only; and the WSL `/mnt/c` result of 42 passed and 1
  timing-sensitive failure is preserved as recorded. The fresh native-Linux
  reproduction from committed source `a900b563e13f93ff72c6dec999c0fe16192786a8`
  with matching lockfile SHA-256 and a complete sync-to-test evidence chain in
  Section 5.2 produced **43 passed, exit code 0**. Lockfiles were not modified
  and no packages were manually installed or upgraded.

## 2. Gateway Route Contract

- **Route:** `GET /__demo__/inc003/measurements`
- **Authorization:** Same demo-control bearer token as `/__demo__/inc003/status`
- **Proxy target:** `user-service` `/__internal__/query/status` only
- **Does NOT call:** `/__internal__/query/plan`
- **Does NOT execute:** EXPLAIN ANALYZE or 5 lookup samples
- **Response shape:** `{"measurements": {...}, "scenario_enabled": bool}`
- **Validation:** `measurements` must exist and be a `dict`; `scenario_enabled`
  must exist and satisfy `isinstance(scenario_enabled, bool)`. Missing or wrong
  types return a generic HTTP 502 with no silent defaulting or coercion.
- **Error handling:** 403 for unauthorized, 502 for downstream failure
- **Downstream timeout:** 5.0 seconds bounded

## 3. Deadline Implementation and Timeout Semantics

### Lightweight degraded-measurement observation

- Poll target changed from `/__demo__/inc003/status` to `/__demo__/inc003/measurements`
- **15-second monotonic deadline** (`INC003_DEGRADED_WAIT_SECONDS = 15.0`) applies
  to lightweight degraded-measurement observation
- 0.5-second poll interval (`INC003_DEGRADED_POLL_INTERVAL_SECONDS = 0.5`)
- Uses `time.monotonic()` for all deadline checks
- Remaining budget is passed into each polling request timeout
  (`min(INC003_STATUS_TIMEOUT_SECONDS, remaining)`)
- Deadline checked immediately before each request and immediately after request
  returns
- Late responses (completed after deadline) are rejected even with a valid
  degraded measurement
- Latest status and response body preserved in timeout diagnostics
- Fails promptly on non-success status, malformed JSON, or invalid measurement shape
- No retry of persistent service errors as normal measurement delays
- Returns promptly once the degraded measurement becomes observable

### Full-status fetch after observation

- After observing the degraded measurement, the smoke helper performs exactly
  one full-status fetch to `GET /__demo__/inc003/status`
- That single full-status fetch has its own **35-second timeout**
  (`INC003_STATUS_TIMEOUT_SECONDS = 35.0`) and is not part of the 15-second
  lightweight observation deadline
- The returned full verification payload is passed to `verify_inc003` and
  supplies `index_present`, `migration_index_present`, `plan`, `table_owner`,
  `harness_rows`, `samples_per_measurement`, and related fields

### Guarantees

- No result completed after the monotonic acceptance deadline is accepted
- Every retry begins with a positive remaining budget
- No new polling operation begins after the deadline
- Slow-request test proves late success is rejected
- Exact-deadline completion is accepted (inclusive policy)

### Limitations

- The standard-library `urllib.request` timeout only bounds socket operations,
  not the total HTTP transaction. A slow-trickle response could cause the
  observation helper to exceed the absolute wall-clock deadline. The
  implementation checks the deadline after the request returns, but cannot
  guarantee the function itself returns within the absolute deadline under a
  slow-trickle response. The same urllib limitation applies to the subsequent
  full-status fetch's 35-second timeout.

## 4. Tests

### Route tests (`apps/phase1a/tests/test_scenarios.py`)

1. `test_inc003_measurements_route_returns_measurement_dict` - Authorized request returns measurement dict
2. `test_inc003_measurements_route_unauthorized_returns_403` - Unauthorized returns HTTP 403
3. `test_inc003_measurements_route_downstream_failure_returns_502` - Downstream failure returns generic HTTP 502
4. `test_inc003_measurements_route_does_not_invoke_query_plan` - New route does not invoke `/__internal__/query/plan`
5. `test_inc003_measurements_route_preserves_response_shape` - Response shape preserved
6. `test_inc003_measurements_route_rejects_malformed_upstream` (parameterized, 6 cases) - Malformed upstream responses return only the generic HTTP 502 with no leaked payload (ARENA-001)

After this remediation, `apps/phase1a/tests/test_scenarios.py` collects 43 tests
(37 previous + 6 new parameterized cases). The previous tautological assertion
(`... or True`) was replaced with an exact projected-shape assertion matching
`{plan, index_present, median_ms, sample_count}`.

### Smoke/deadline tests (`tests/test_phase1a_smoke_cli.py`)

1. `test_inc003_smoke_waits_for_degraded_measurement` - Degraded visible on first poll
2. `test_inc003_smoke_polls_until_degraded_measurement_appears` - Degraded after multiple polls
3. `test_inc003_smoke_measurement_wait_is_bounded` - Absent until deadline expiry
4. `test_inc003_smoke_status_failures_keep_diagnostics` - Non-200 preserves status and body
5. `test_inc003_smoke_status_request_exception_keeps_diagnostics` - Transport failure reported
6. `test_inc003_smoke_rejects_late_degraded_measurement` - Late success rejected
7. `test_inc003_smoke_accepts_degraded_measurement_at_exact_deadline` - Response completing exactly at deadline accepted (inclusive policy)
8. `test_inc003_smoke_accepts_degraded_measurement_before_deadline` - Before-deadline success accepted
9. `test_inc003_smoke_success_assertions_are_preserved` - Existing assertions preserved
10. `test_inc003_smoke_final_full_status_failures_abort` (parameterized, 3 cases) - Final full-status failure after a degraded lightweight observation raises explicitly, calls full status exactly once, and does not poll again (ARENA-002)
11. `test_inc003_verify_does_not_emit_pass_when_final_status_fails` - Verification failure after the final full-status fetch does not emit `PASS INC-003` or run reset (ARENA-002)

After this remediation, `tests/test_phase1a_smoke_cli.py` collects 33 tests
(29 previous + 4 new test items: 3 parameterized cases and 1 standalone test).

## 5. Locked Local Verification

### Historical verification at `05178c0` (preserved)

All results below are **local verification results** recorded for the corrective
state at `05178c03e2f02dafa4678b6ea671c62b850bf3e8`; they are **not CI
results**.

### Root environment

- **Interpreter:** `C:\Program Files\Python312\python.exe` (Python 3.12.5)
- **pytest:** 9.1.1
- **Command:** `python -m pytest tests/test_phase1a_smoke_cli.py`
- **Result:** 29 passed, 0 failed, exit code 0

### Phase 1A environment

- **Interpreter:** `/tmp/phase1a_venv/Scripts/python.exe` (Python 3.12.5)
- **pytest:** 8.4.2 (separate locked Phase 1A environment)
- **Command:** `PYTHONPATH=src python -m pytest tests/test_scenarios.py`
- **Result:** 37 passed, 0 failed, exit code 0

### Ruff checks

- **Command:** `python -m ruff check scripts/phase1a_smoke.py apps/phase1a/src/phase1a_demo/app.py apps/phase1a/tests/test_scenarios.py tests/test_phase1a_smoke_cli.py`
- **Result:** All checks passed, 0 errors (all four authorized files passed)

### CI status

No GitHub Actions run was found for corrective commit
`05178c03e2f02dafa4678b6ea671c62b850bf3e8`. Test and Ruff results above are
local verification results, not CI results.

### 5.1 Remediation locked verification (2026-12-23, on top of `b78db6e`)

> **Provenance reconciliation (2026-12-23):** the earlier Phase 1A environment
> records in this subsection are retained as historical evidence, and their
> evidence limits are explicitly identified below and in Section 5.2. The fresh,
> fully traceable native-Linux reproduction is recorded in Section 5.2.

All results below are **local verification results** recorded for this
remediation; they are **not CI results**.

- **Tooling:** WSL Ubuntu, `uv 0.13.0`, Python 3.12.16.
- **Lockfile checks:** `uv lock --check` exit 0;
  `uv lock --project apps/phase1a --check` exit 0. Neither lockfile was modified.
- **Root locked sync:** ran the `scripts/locked_sync.sh` commands directly
  because the Windows checkout's CRLF line endings prevented direct bash execution
  of the script. With `UV_PROJECT_ENVIRONMENT="$PWD/.venv"`, ran
  `uv sync --locked --extra dev --no-install-project --no-build` (exit 0), the
  build-requires mirror check (`unlocked_build_requires []`, exit 0), then
  `uv sync --locked --extra dev --no-build-isolation` (exit 0). This synced the
  pre-existing Linux `.venv` from pytest 9.2.0 to locked pytest 9.1.1.
  - **Interpreter:** `/mnt/c/Users/deysa/NEXUS-p1b004/.venv/bin/python`
  - **Python:** 3.12.16
  - **pytest:** 9.1.1
  - **Command:** `python -m pytest tests/test_phase1a_smoke_cli.py` from the repository root
  - **Result:** 33 passed, 0 failed, exit code 0 (`23.15s`)
- **Phase 1A separate locked environment:**
  `UV_PROJECT_ENVIRONMENT=/tmp/nexus-pr10-phase1a-venv uv sync --project apps/phase1a --locked --group dev`
  (exit 0).
  - **Interpreter:** `/tmp/nexus-pr10-phase1a-venv/bin/python`
  - **Python:** 3.12.16
  - **pytest:** 8.4.2 (separate from root `.venv`)
  - **Evidence status:** sync-only evidence; no passing test result is
    explicitly tied to `/tmp/nexus-pr10-phase1a-venv` in this report.
  - **Native-copy check:** copied `apps/phase1a` to
    `/tmp/nexus-pr10-p1a-native` excluding virtualenv/cache directories, verified
    `uv.lock` SHA-256 matched
    (`7fb7cf4440a322a4f207b9301b4a8711f55050ee3e83f7673890d1b921aa8cec`),
    synced a fresh `/tmp/nexus-pr10-p1a-native-venv` from that lock, and ran
    `PYTHONPATH=src python -m pytest tests/test_scenarios.py` from the copy:
    **43 passed, 0 failed, exit code 0** (`31.60s`). Interpreter
    `/tmp/nexus-pr10-p1a-native-venv/bin/python`, Python 3.12.16, pytest 8.4.2.
  - **Evidence status:** the 43-passing result is recorded for
    `/tmp/nexus-pr10-p1a-native-venv`, but the exact sync command that created
    that environment was not recorded and is not reconstructed from memory.
  - **Project-directory Windows check:** existing separate `apps/phase1a/.venv`
    (interpreter `C:\Users\deysa\NEXUS-p1b004\apps\phase1a\.venv\Scripts\python.exe`,
    Python 3.12.5, pytest 8.4.2), command
    `PYTHONPATH=src python -m pytest tests/test_scenarios.py` from
    `apps/phase1a`: **43 passed, 0 failed, exit code 0** (`15.09s`).
  - **Evidence status:** pre-existing Windows `.venv` is supplemental evidence
    only; it is not proof of a fresh locked sync.
  - **WSL filesystem note:** running the fresh WSL locked environment directly
    against the `/mnt/c` checkout produced 42 passed and 1 failure in the
    pre-existing timing-sensitive `test_inc003_real_plan_transition_auth_timeout_and_reset`
    (`KeyError: 'degraded'`); the byte-identical source and lockfile on the
    native Linux copy and the project-directory Windows run both passed 43/43.
    No production code was changed. This historical WSL result is preserved and
    not hidden or reclassified.
- **Ruff checks (root locked environment):**
  - **Version:** `ruff 0.17.0`
  - **Command:** `python -m ruff check scripts/phase1a_smoke.py apps/phase1a/src/phase1a_demo/app.py apps/phase1a/tests/test_scenarios.py tests/test_phase1a_smoke_cli.py`
  - **Result:** `All checks passed!`, exit code 0
  - **Note:** `ruff format --check` on the same four files reports pre-existing
    formatting differences in untouched hunks of
    `tests/test_phase1a_smoke_cli.py` (lines 134, 217, 499, 536); the
    remediation's added lines are not flagged, and unrelated formatting was left
    unchanged.

### 5.2 ARENA-005 evidence reconciliation and fresh native-Linux reproduction (2026-12-23)

All results below are **local verification results**; they are **not CI
results**. This run is the complete provenance chain for ARENA-005.

#### Committed source and native copy

- **Committed source:** review branch HEAD
  `a900b563e13f93ff72c6dec999c0fe16192786a8`, verified locally and remotely
  before copying; worktree and index clean.
- **Source archive command (Windows `git`):**
  `git archive --format=tar HEAD apps/phase1a -o "C:\Users\deysa\AppData\Local\Temp\opencode\nexus-pr10-arena005-phase1a-a900b56.tar"`
  (exit 0; archive SHA-256
  `bead950ba5c0f3cdda836de02aee1b7fd8cdab8226dd471faeffa7fbc0984ca9`).
  Windows `git` was used because WSL `git` cannot resolve this Windows
  worktree's `.git` gitdir pointer; the failed WSL attempt stopped before creating
  either target path, and both target paths were verified absent before the
  fresh run.
- **Fresh paths:** `/tmp/nexus-pr10-arena005-native-20261223` (native copy) and
  `/tmp/nexus-pr10-arena005-native-20261223-venv` (environment); neither existed
  before creation, and no existing environment was overwritten or deleted.
- **Extraction command (in WSL):**
  `NATIVE_COPY=/tmp/nexus-pr10-arena005-native-20261223; ARCHIVE=/mnt/c/Users/deysa/AppData/Local/Temp/opencode/nexus-pr10-arena005-phase1a-a900b56.tar; mkdir -p "$NATIVE_COPY" && tar -xf "$ARCHIVE" -C "$NATIVE_COPY" --strip-components=2`
  (exit 0).
- **Lockfile SHA-256 verification:**
  - Expected: `7fb7cf4440a322a4f207b9301b4a8711f55050ee3e83f7673890d1b921aa8cec`
  - Source worktree `apps/phase1a/uv.lock` (clean at `a900b56`): `7fb7cf4440a322a4f207b9301b4a8711f55050ee3e83f7673890d1b921aa8cec`
  - Copied lockfile before run: `7fb7cf4440a322a4f207b9301b4a8711f55050ee3e83f7673890d1b921aa8cec`
  - Copied lockfile after run: `7fb7cf4440a322a4f207b9301b4a8711f55050ee3e83f7673890d1b921aa8cec`
  - All hashes matched; the lockfile was not edited or regenerated.

#### Locked sync and interpreter

- **Working directory:** `/tmp/nexus-pr10-arena005-native-20261223`
- **Exact environment setup and commands:**
  ```bash
  cd /tmp/nexus-pr10-arena005-native-20261223
  export UV_PROJECT_ENVIRONMENT=/tmp/nexus-pr10-arena005-native-20261223-venv
  uv --version
  uv lock --check
  uv sync --locked --group dev
  ```
- **Observed toolchain:** `uv 0.13.0 (x86_64-unknown-linux-gnu)`; `uv --version`
  exit 0; `uv lock --check` exit 0; `uv sync --locked --group dev` exit 0.
- **Sync result:** installed 39 packages, including `pytest==8.4.2` and
  `nexus-phase1a-demo==0.1.0` from
  `file:///tmp/nexus-pr10-arena005-native-20261223`.
- **Environment path:** `/tmp/nexus-pr10-arena005-native-20261223-venv`
- **Interpreter (absolute path):**
  `/tmp/nexus-pr10-arena005-native-20261223-venv/bin/python`
- **Interpreter metadata command:**
  `/tmp/nexus-pr10-arena005-native-20261223-venv/bin/python -c 'import sys, pytest; print("interpreter:", sys.executable); print("python:", sys.version); print("pytest:", pytest.__version__)'`
- **Interpreter metadata output:** `interpreter:
  /tmp/nexus-pr10-arena005-native-20261223-venv/bin/python`; `python: 3.12.16
  (main, Nov 11 2026, 00:15:59) [Clang 23.1.3 ]`; `pytest: 8.4.2` (exit 0).

#### Test run and result

- **Exact pytest command (absolute environment interpreter):**
  ```bash
  cd /tmp/nexus-pr10-arena005-native-20261223
  PYTHONPATH=src /tmp/nexus-pr10-arena005-native-20261223-venv/bin/python -m pytest tests/test_scenarios.py
  ```
- **Observed result:** `collected 43 items`; `43 passed in 13.21s`;
  **test process exit code 0** (`PYTEST_EXIT:0`, `RESULT_EXIT:0`). Wrapper elapsed
  time: `15.39s`.
- **Post-run lockfile verification:** copied `uv.lock` SHA-256 remained
  `7fb7cf4440a322a4f207b9301b4a8711f55050ee3e83f7673890d1b921aa8cec`.
- No application/test code, dependency, or lockfile changes were made.

#### Explicit distinction from earlier environment records

- **`/tmp/nexus-pr10-phase1a-venv`:** a successful sync was recorded
  (`UV_PROJECT_ENVIRONMENT=/tmp/nexus-pr10-phase1a-venv uv sync --project apps/phase1a --locked --group dev`,
  exit 0), but **no passing test result is explicitly tied to this interpreter**;
  treat it as sync-only evidence.
- **`/tmp/nexus-pr10-p1a-native-venv`:** 43 passing tests were recorded, but the
  **exact sync command that created this environment is missing**; it is not
  reconstructed from memory and does not by itself provide a complete locked-sync
  chain.
- **Pre-existing Windows `apps/phase1a/.venv`:** supplemental evidence only, not
  proof of a fresh locked sync.
- **Historical WSL `/mnt/c` direct run:** preserved as 42 passed and 1
  timing-sensitive failure in
  `test_inc003_real_plan_transition_auth_timeout_and_reset` (`KeyError: 'degraded'`);
  it is not hidden or reclassified.

The Section 5.2 environment and run are the only records in this report with the
complete chain from committed source through matching lockfile, exact locked
sync, absolute interpreter, package versions, exact pytest command, and observed
result. ARENA-005 is marked **FIXED** on that basis.

## 6. Publication and Evidence Status

### Historical publication at `05178c0` (preserved)

- **Corrective commit in prior publication:** `05178c03e2f02dafa4678b6ea671c62b850bf3e8`
- **Review branch:** `review/pr10-inc003-lightweight-polling-20261223`
- **PR baseline:** `8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`
- **Publication:** this report is published on the review branch by a
  report-only commit on top of `05178c03e2f02dafa4678b6ea671c62b850bf3e8` that
  changes only `audit-artifacts/pr-10/inc003-lightweight-polling-review.md`
- **Report URL:** `https://github.com/gm-prog/NEXUS-/blob/review/pr10-inc003-lightweight-polling-20261223/audit-artifacts/pr-10/inc003-lightweight-polling-review.md`
- **GitHub Actions:** no run found for `05178c03e2f02dafa4678b6ea671c62b850bf3e8`
- **Docker/Compose integration and repeatability testing:** not performed
- **Independent Arena review:** pending
- **PR #10:** OPEN, DRAFT, unmerged

### Remediation publication (2026-12-23)

- **Base:** `b78db6eccd6c5de56758477d5a1a0dd9ea81f9ce`
- **Publication:** one commit on `review/pr10-inc003-lightweight-polling-20261223`
  on top of `b78db6e...` changing only the two test files and this report
- **Report URL:** `https://github.com/gm-prog/NEXUS-/blob/review/pr10-inc003-lightweight-polling-20261223/audit-artifacts/pr-10/inc003-lightweight-polling-review.md`
- **GitHub Actions:** no CI run is claimed for the remediation commit; Sections 5
  and 5.1 are local verification only
- **Docker/Compose integration and repeatability testing:** still not performed
  (including the inherited Compose timeout changes)
- **Independent Arena review:** not started or requested by this remediation;
  pending
- **PR #10:** still OPEN, DRAFT, unmerged; head remains
  `feat/phase-1b-004-inc003-index-drop` at
  `8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`

### ARENA-005 evidence-reconciliation publication (2026-12-23)

- **Base:** `a900b563e13f93ff72c6dec999c0fe16192786a8`
- **Publication:** one report-only commit on
  `review/pr10-inc003-lightweight-polling-20261223` on top of `a900b56...`,
  changing only `audit-artifacts/pr-10/inc003-lightweight-polling-review.md`
- **GitHub Actions:** no CI run is claimed for this evidence-reconciliation
  commit; Section 5.2 is local verification only
- **PR #10:** unchanged; still OPEN, DRAFT, unmerged, with head
  `feat/phase-1b-004-inc003-index-drop` at
  `8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`

## 7. Change Inventories and Inherited Provenance

### 7.1 Branch-wide delta (9 paths)

`git diff --name-status 8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59 05178c03e2f02dafa4678b6ea671c62b850bf3e8`

| Path | Status | Classification |
|------|--------|----------------|
| apps/phase1a/README.md | M | Latest-commit path (updated by `05178c0`; also contains earlier `c379425` changes) |
| apps/phase1a/compose.yaml | M | Inherited path (introduced by `c379425`; not touched by `05178c0`) |
| apps/phase1a/src/phase1a_demo/app.py | M | Latest-commit path (updated by `05178c0`; also contains earlier `c379425` changes) |
| apps/phase1a/tests/test_scenarios.py | M | Latest-commit path (updated by `05178c0`; also contains earlier `c379425` changes) |
| audit-artifacts/pr-10/inc003-lightweight-polling-review.md | A | Added in `f9974f2`, modified in `05178c0`, reconciled by the report-only publication commit |
| docs/development/phase-1b-004-status.md | M | Inherited path (introduced by `c379425`; not touched by `05178c0`) |
| scripts/phase1a_smoke.py | M | Latest-commit path (updated by `05178c0`; also contains earlier `c379425` changes) |
| tests/test_phase1a_docker_isolation.py | M | Inherited path (introduced by `c379425`; not touched by `05178c0`) |
| tests/test_phase1a_smoke_cli.py | M | Latest-commit path (updated by `05178c0`; also contains earlier `c379425` changes) |

**Total: 9 paths.**

### 7.2 Latest-commit delta (6 paths)

`git diff-tree --no-commit-id --name-status -r 05178c03e2f02dafa4678b6ea671c62b850bf3e8`
(relative to parent `f9974f2d662e1a3f2f87a4e8618e7684e8d4f505`)

| Path | Status |
|------|--------|
| apps/phase1a/README.md | M |
| apps/phase1a/src/phase1a_demo/app.py | M |
| apps/phase1a/tests/test_scenarios.py | M |
| audit-artifacts/pr-10/inc003-lightweight-polling-review.md | M |
| scripts/phase1a_smoke.py | M |
| tests/test_phase1a_smoke_cli.py | M |

**Total: 6 paths.**

Corrections delivered in `05178c0` include the D1 wiring fix (one final
`/__demo__/inc003/status` fetch after lightweight observation), D2 gateway
response validation, removal of the route-test tautology, the exact-deadline
boundary test, and the README update documenting
`GET /__demo__/inc003/measurements`.

### 7.3 Inherited modifications (3 paths)

Inherited paths are present in the branch-wide delta but absent from the
latest-commit delta, and their earlier introduction is verified through commit
history:

`git log --reverse --format="%H %s" 8b91b6f..05178c0 -- apps/phase1a/compose.yaml docs/development/phase-1b-004-status.md tests/test_phase1a_docker_isolation.py`

| Path | Diff evidence vs. PR baseline | Introducing commit | Status at review HEAD | Touched by `05178c0`? |
|------|-------------------------------|--------------------|-----------------------|-----------------------|
| apps/phase1a/compose.yaml | +2/-2: healthcheck timeouts changed from 2s to 10s and 3s to 10s | `c379425a5af2bc81e6feb331e2d7dc86c73c19a6` | Modified; unchanged since `c379425` | No (empty latest-commit diff-tree) |
| docs/development/phase-1b-004-status.md | +25/-0: added the 2026-12-16 CI evidence correction section for PR CI run 49866382010 | `c379425a5af2bc81e6feb331e2d7dc86c73c19a6` | Modified; unchanged since `c379425` | No (empty latest-commit diff-tree) |
| tests/test_phase1a_docker_isolation.py | +10/-4: added `timeout_seconds` parameter to `_json_post` and 60s reset timeout at two call sites | `c379425a5af2bc81e6feb331e2d7dc86c73c19a6` | Modified; unchanged since `c379425` | No (empty latest-commit diff-tree) |

**Total inherited paths: 3.**

Path-level inheritance applies only to the three paths above. Other files
modified by `05178c0` (`apps/phase1a/README.md`,
`apps/phase1a/src/phase1a_demo/app.py`,
`apps/phase1a/tests/test_scenarios.py`, `scripts/phase1a_smoke.py`, and
`tests/test_phase1a_smoke_cli.py`) also contain earlier hunks introduced by
`c379425`; those earlier hunks are inherited content inside files also modified
by the latest commit, not path-level inheritance. They are not attributed to
`05178c0`. The report file was added by `f9974f2` and modified by `05178c0`.

### 7.4 Remediation delta (3 paths)

Changes in the remediation commit on top of
`b78db6eccd6c5de56758477d5a1a0dd9ea81f9ce`:

| Path | Change |
|------|--------|
| apps/phase1a/tests/test_scenarios.py | Add ARENA-001 malformed-upstream real-gateway route tests |
| audit-artifacts/pr-10/inc003-lightweight-polling-review.md | Correct ARENA-004 wording and record ARENA-001/002/005 evidence |
| tests/test_phase1a_smoke_cli.py | Add ARENA-002 final full-status failure tests |

**Total: 3 paths.** No production code or lockfile changed. The branch-wide
delta against the PR #10 baseline remains 9 paths as recorded in Section 7.1.

## 8. Limitations and Outstanding Blockers

1. Standard-library HTTP timeout only bounds socket operations, not the total
   transaction (slow-trickle limitation described in Section 3).
2. Docker/Compose integration and repeatability testing have not been performed;
   this remediation did not run Docker or Compose. The inherited
   `apps/phase1a/compose.yaml` healthcheck timeout changes from `c379425`
   therefore remain unverified at runtime by this report.
3. No GitHub Actions run was found for corrective commit `05178c0`, and no CI
   run is claimed for the remediation commit on top of `b78db6e` or the
   ARENA-005 evidence-reconciliation commit on top of `a900b56`; test and Ruff
   results are local verification only.
4. Independent Arena re-review has not been requested or performed; it remains
   pending.
5. PR #10 remains OPEN, DRAFT, and unmerged; CI evidence on the exact eventual
   published review head has not been obtained.
6. The pre-existing `test_inc003_real_plan_transition_auth_timeout_and_reset`
   timing test failed once under the WSL `/mnt/c` filesystem and passed in both
   native-Linux and project-directory Windows runs; local filesystem timing can
   affect that test.

## 9. PR #10 Status

PR #10 remains **OPEN**, **DRAFT**, and **unmerged**. Its head remains the
original feature branch `feat/phase-1b-004-inc003-index-drop` at
`8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`. The original feature branch and
`master` were not modified; only the review branch was updated.
