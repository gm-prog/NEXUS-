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

## 2. Gateway Route Contract

- **Route:** `GET /__demo__/inc003/measurements`
- **Authorization:** Same demo-control bearer token as `/__demo__/inc003/status`
- **Proxy target:** `user-service` `/__internal__/query/status` only
- **Does NOT call:** `/__internal__/query/plan`
- **Does NOT execute:** EXPLAIN ANALYZE or 5 lookup samples
- **Response shape:** `{"measurements": {...}, "scenario_enabled": bool}`
- **Validation:** `measurements` must exist and be a `dict`; `scenario_enabled`
  must exist and satisfy `type(...) is bool`. Missing or wrong types return a
  generic HTTP 502 with no silent defaulting or coercion.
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

The previous tautological assertion (`... or True`) was replaced with an exact
projected-shape assertion matching `{plan, index_present, median_ms, sample_count}`.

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

## 5. Locked Local Verification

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

## 6. Publication and Evidence Status

- **Current corrective commit:** `05178c03e2f02dafa4678b6ea671c62b850bf3e8`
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

## 8. Limitations and Outstanding Blockers

1. Standard-library HTTP timeout only bounds socket operations, not the total
   transaction (slow-trickle limitation described in Section 3).
2. Docker/Compose integration and repeatability testing have not been performed.
3. No GitHub Actions run was found for corrective commit `05178c0`; test and
   Ruff results are local verification only.
4. Independent Arena review is pending.
5. PR #10 remains OPEN, DRAFT, and unmerged; CI evidence on the exact eventual
   published review head has not been obtained.

## 9. PR #10 Status

PR #10 remains **OPEN**, **DRAFT**, and **unmerged**. Its head remains the
original feature branch `feat/phase-1b-004-inc003-index-drop` at
`8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59`. The original feature branch and
`master` were not modified; only the review branch was updated.
