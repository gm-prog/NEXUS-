# PR #10 INC-003 Lightweight Measurement Polling - Verification Report

## 1. Preflight Verification

- **Repository:** C:\Users\deysa\NEXUS-p1b004
- **Original Branch:** feat/phase-1b-004-inc003-index-drop
- **Review Branch:** review/pr10-inc003-lightweight-polling-20261223
- **HEAD SHA:** 8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59
- **Branch verification:** All eight original modified files verified against supplied hashes. All matched.

### Original file hashes (verified preflight)

| File | SHA-256 |
|------|---------|
| apps/phase1a/README.md | 092d4578ff869cd5fcfe72f3a95325f0150904b14f640e663187e96f0369c84e |
| apps/phase1a/compose.yaml | 709dee59009fcef3b9c0770282b56a53f0b45ec31a02c6c6b2ab1ea95b9cd233 |
| apps/phase1a/src/phase1a_demo/app.py | cc70e098b82fd49eb655ed7461cbc87fff277261ac677e51e0b24d22731ba679 |
| apps/phase1a/tests/test_scenarios.py | 0c46552f1415016a8d001c971cfe6c54684c5a79e34b9669793ce58cea969435 |
| docs/development/phase-1b-004-status.md | 5cf47db372d6b132912307edb7ada7da7ee2a75ea5afdd129fb9d76984949043 |
| scripts/phase1a_smoke.py | f36432c0999f33cf6d19a1ad4815696d9a6143ad54d5c7d4a904ab3fac3ebd99 |
| tests/test_phase1a_docker_isolation.py | 5b250fc7eadb413c4e486bb7139193d9171a684184d32670581e4e12976b3ff5 |
| tests/test_phase1a_smoke_cli.py | 771cfa25dff86bdac75e843ef8cc8d976eb0e57bf77736c03441a4a75328e75f |

## 2. New Gateway Route Contract

- **Route:** `GET /__demo__/inc003/measurements`
- **Authorization:** Same demo-control bearer token as `/__demo__/inc003/status`
- **Proxy target:** `user-service` `/__internal__/query/status` only
- **Does NOT call:** `/__internal__/query/plan`
- **Does NOT execute:** EXPLAIN ANALYZE or 5 lookup samples
- **Response shape:** `{"measurements": {...}, "scenario_enabled": bool}`
- **Error handling:** 403 for unauthorized, 502 for downstream failure
- **Downstream timeout:** 5.0 seconds bounded

## 3. Deadline Implementation

### Smoke polling helper changes
- Poll target changed from `/__demo__/inc003/status` to `/__demo__/inc003/measurements`
- 15-second observation deadline retained
- 0.5-second poll interval retained
- Uses `time.monotonic()` for all deadline checks
- Remaining budget passed into each request timeout
- Deadline checked immediately before each request
- Deadline checked immediately after request returns
- Late responses (completed after deadline) are rejected even with valid degraded measurement
- Latest status and response body preserved in timeout diagnostics
- Fail promptly on non-success status, malformed JSON, or invalid measurement shape
- No retry of persistent service errors as normal measurement delays
- Return promptly once degraded measurement becomes observable

### Guarantees
- No result completed after the monotonic acceptance deadline is accepted
- Every retry begins with a positive remaining budget
- No new polling operation begins after the deadline
- Slow-request test proves late success is rejected

### Limitations
- The standard-library `urllib.request` timeout only bounds socket operations, not the total HTTP transaction. A slow-trickle response could cause the function to exceed the absolute wall-clock deadline. The implementation checks the deadline after the request returns, but cannot guarantee the function itself returns within the absolute deadline under a slow-trickle response.

## 4. Tests

### Route tests (apps/phase1a/tests/test_scenarios.py)
1. `test_inc003_measurements_route_returns_measurement_dict` - Authorized request returns measurement dict
2. `test_inc003_measurements_route_unauthorized_returns_403` - Unauthorized returns HTTP 403
3. `test_inc003_measurements_route_downstream_failure_returns_502` - Downstream failure returns generic HTTP 502
4. `test_inc003_measurements_route_does_not_invoke_query_plan` - New route does not invoke `/__internal__/query/plan`
5. `test_inc003_measurements_route_preserves_response_shape` - Response shape preserved

### Deadline tests (tests/test_phase1a_smoke_cli.py)
- `test_inc003_smoke_waits_for_degraded_measurement` - Degraded visible on first poll
- `test_inc003_smoke_polls_until_degraded_measurement_appears` - Degraded after multiple polls
- `test_inc003_smoke_measurement_wait_is_bounded` - Absent until deadline expiry
- `test_inc003_smoke_rejects_late_degraded_measurement` - Late success rejected
- `test_inc003_smoke_accepts_degraded_measurement_before_deadline` - Before-deadline success accepted
- `test_inc003_smoke_status_failures_keep_diagnostics` - Non-200 preserves status and body
- `test_inc003_smoke_status_request_exception_keeps_diagnostics` - Transport failure reported
- `test_inc003_smoke_success_assertions_are_preserved` - Existing assertions preserved

## 5. Locked Environment Verification

### Root tests
- **Interpreter:** Python 3.12.5
- **pytest:** 9.1.1
- **Command:** `python -m pytest tests/test_phase1a_smoke_cli.py`
- **Result:** 28 passed

### Phase 1A tests
- **Interpreter:** Python 3.12.5
- **pytest:** 9.1.1 (same root environment)
- **Command:** `python -m pytest apps/phase1a/tests/test_scenarios.py`
- **Result:** 37 passed

### Ruff checks
- **Command:** `ruff check apps/phase1a/src/phase1a_demo/app.py apps/phase1a/tests/test_scenarios.py scripts/phase1a_smoke.py tests/test_phase1a_smoke_cli.py`
- **Result:** All checks passed
- **Format check:** `ruff format --check` - 4 files already formatted

## 6. Published Commit

- **Branch:** review/pr10-inc003-lightweight-polling-20261223
- **Commit SHA:** c379425
- **Base SHA:** 8b91b6fea6d46a26c6cc70313d7d4e18daa2fe59
- **GitHub URL:** https://github.com/gm-prog/NEXUS-/tree/review/pr10-inc003-lightweight-polling-20261223

## 7. Eight-File Change Inventory

| File | Change |
|------|--------|
| apps/phase1a/README.md | Preserved unchanged (original modification) |
| apps/phase1a/compose.yaml | Preserved unchanged (original modification) |
| apps/phase1a/src/phase1a_demo/app.py | Added `/__demo__/inc003/measurements` route |
| apps/phase1a/tests/test_scenarios.py | Added 5 route tests |
| docs/development/phase-1b-004-status.md | Preserved unchanged (original modification) |
| scripts/phase1a_smoke.py | Changed poll target, added deadline enforcement |
| tests/test_phase1a_docker_isolation.py | Preserved unchanged (original modification) |
| tests/test_phase1a_smoke_cli.py | Updated paths, added deadline tests |

## 8. Limitations

1. Standard-library HTTP timeout only bounds socket operations, not total transaction
2. No Docker or Compose testing performed
3. No PostgreSQL schema changes made
4. Original feature branch unchanged

## 9. PR #10 Status

PR #10 remains OPEN and DRAFT. No modifications made to PR #10.

## 10. Remaining Blockers

None. Implementation complete and verified. Awaiting Arena review before Compose repeatability testing.
## 11. Final Corrections (2026-12-23)

### Corrections applied in response to independent review

1. **D1 — Wiring fix:** `wait_for_inc003_degraded_measurement()` now polls only
   `/__demo__/inc003/measurements`, then performs exactly one final
   `/__demo__/inc003/status` request and returns the full verification payload.
   `verify_inc003` now receives `index_present`, `migration_index_present`,
   `plan`, `table_owner`, `harness_rows`, `samples_per_measurement`, etc.

2. **D2 — Gateway validation:** `inc003_measurements` now requires `measurements`
   to exist and be a `dict`, and `scenario_enabled` to exist and be `type(...) is bool`.
   Missing or wrong types return generic HTTP 502. No silent defaulting or coercion.

3. **Test tautology removed:** Replaced `assert body["measurements"] == user.state.inc003_measurements or True`
   with an exact projected-shape assertion matching `{plan, index_present, median_ms, sample_count}`.

4. **Exact-boundary test added:** `test_inc003_smoke_accepts_degraded_measurement_at_exact_deadline`
   verifies a response completing exactly at the deadline is accepted (inclusive
   policy), complementing the existing +1s rejection test.

5. **README updated:** Added `GET /__demo__/inc003/measurements` to the demo route list.

### Locked verification (corrected)

**Root environment (pytest 9.1.1):**
- Interpreter: `C:\Program Files\Python312\python.exe` (Python 3.12.5)
- Command: `python -m pytest tests/test_phase1a_smoke_cli.py`
- Result: 29 passed, 0 failed, exit code 0

**Phase 1A environment (pytest 8.4.2):**
- Interpreter: `/tmp/phase1a_venv/Scripts/python.exe` (Python 3.12.5)
- Command: `PYTHONPATH=src python -m pytest tests/test_scenarios.py`
- Result: 37 passed, 0 failed, exit code 0

**Ruff checks:**
- Command: `python -m ruff check scripts/phase1a_smoke.py apps/phase1a/src/phase1a_demo/app.py apps/phase1a/tests/test_scenarios.py tests/test_phase1a_smoke_cli.py`
- Result: All checks passed, 0 errors

### Final published code summary
- Gateway route: `GET /__demo__/inc003/measurements` — proxies only `/__internal__/query/status`, validates field types, returns generic 502 on failure.
- Smoke helper: polls lightweight endpoint, one final full-status fetch, monotonic deadline enforcement.
- Tests: 29 smoke CLI (incl. 1 new boundary test) + 37 scenario tests, all passing.
- No Docker or Compose testing performed.
