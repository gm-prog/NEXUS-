# P1B-002 Status — Reusable Lifecycle Contracts

**State:** Implemented on the P1B-002 feature branch; verification results are recorded at the exact branch head below. This work extends the Phase 1A demo lifecycle and does not add Phase 1B application services or scenarios.

## Scope delivered

- Readiness checks the bounded health endpoints of required upstream services and returns a generic 503 response when a dependency is unavailable. Liveness remains process-local.
- Registered scenario triggers require demo authorization. Repeating the active trigger returns the original deterministic result with `duplicate_request: true` and does not reapply the scenario or duplicate its synthetic change evidence. Reset clears this deduplication state.
- Reset keeps the existing bounded, project-scoped downstream operations and reports completed and failed services without exposing credentials or exception details.
- The smoke runner shares reset, setup, trigger, verification, and cleanup steps while keeping INC-001/005/006 assertions scenario-specific. Cleanup runs after setup, trigger, and verification failures.
- Existing Compose isolation tests use unique project names and scoped teardown; the two-project runtime test verifies state and Collector separation.

## Evidence boundary

No fixture IDs, provenance labels, timestamps, fixture evidence types, or Phase 1B-001 scenario contracts were changed. INC-001 deployment evidence and INC-006 config evidence remain explicitly synthetic; INC-005 remains without a local change record. Scenario assertions continue to treat extra traces as supplemental, and runtime controls do not expose fixture ground truth, `incident_window.end`, or other ADR-0010 evaluator-only fields.

## Verification record

| Check | Result |
|---|---|
| Base | `0abca38b81994f0bfa7570b11d5734a5bac63f6e` (`origin/master`) |
| Tested source snapshot | `835e2e3fc970e99b16225722fa8d99bcd1b29364` (exact source/test tree; this verification table was updated afterward) |
| Phase 1A app tests | 13 passed |
| Full root pytest | 441 passed, 1 skipped, 2 failed. The skip is the existing Windows-vs-WSL checkout-path comparison. Failures are existing Windows/bash path and CRLF incompatibilities in `test_build_system_only_drift_cannot_bypass_locked_setup` and `test_shell_wrapper_prints_a_stable_valid_project_name` |
| Ruff | Repository-wide format check and lint passed |
| Compose integration/isolation | Two project runtime isolation passed, including scenario smoke/Collector evidence and scoped teardown; temporary project containers were absent after teardown, and unrelated containers remained running |
| CLI/benchmark | `nexus-benchmark --help`, `list`, and `validate` passed; all 22 benchmark cases valid. Phase 1A lock check and Compose config validation passed |
| Hosted CI / Draft PR | [Draft PR #7](https://github.com/gm-prog/NEXUS-/pull/7), open against `master`; [CI run 49656846948](https://github.com/gm-prog/NEXUS-/actions/runs/49656846948) passed on head `f264cfdc9667848a68ebb7d2e713e2399850769e`: both Python validation jobs and wheel smoke passed, including Python 3.12 Compose smoke and scoped cleanup |

The Phase 1A smoke remains the runtime integration boundary: it exercises only INC-001, INC-005, and INC-006, with bounded virtual fault behavior and ephemeral Collector output. This package does not implement INC-002 through INC-010 or durable telemetry/state storage.

## Remediation evidence — PR #7

This addendum preserves the original P1B-002 delivery evidence above and records the three findings remediated afterward.

| Item | Result |
|---|---|
| Verified base | `0abca38b81994f0bfa7570b11d5734a5bac63f6e` |
| Vulnerable source snapshot | `eff7655c94f90b0e9703069af1e66134ef7c1b41` |
| Remediation source/test commit | `dc57545bdc7a9c27fa2aae046f144088f8a8186b` |
| Lifecycle synchronization | Per-API-gateway-app `asyncio.Lock` covers trigger duplicate check, downstream execution, evidence/state recording, and reset controls/state clearing. It is process-local; it does not provide cross-process or multi-worker idempotency. |
| Trigger/reset concurrency regressions | Passed in the remediation tree; both tests fail against detached vulnerable snapshot `eff7655` because the second operation does not enter the shared lock while the first downstream request is gated. |
| Reset failure/reporting regressions | Initial reset retry, retry failure note, setup/trigger/verify cleanup, successful repeat, and final cleanup failure tests pass. |
| Phase 1A app suite | 16 passed |
| Smoke CLI lifecycle suite | 16 passed |
| Full root pytest | 444 passed, 1 skipped, 2 failed. Both failures were reproduced on the detached verified base: `test_build_system_only_drift_cannot_bypass_locked_setup` exits 127 because Git Bash cannot resolve the Windows temp path; `test_shell_wrapper_prints_a_stable_valid_project_name` exits 2 because bash reads CRLF and rejects `set -euo pipefail`. The skip is the Windows/WSL path comparison. |
| Runtime/integration | Two-project Compose isolation, smoke, Collector evidence, and scoped cleanup passed in the full root suite. The temporary projects were removed; unrelated projects remained running. |
| Ruff and repository checks | Ruff check/format and `git diff --check` passed. Phase 1A lock and Compose config passed. Benchmark CLI help/list/validate passed; 22 fixtures valid. |
| Cross-project test invocation | A combined run under global Python used a nonlocked OpenTelemetry SDK and failed two existing exporter tests (`LogRecord.resource` mismatch and missing exporter `force_flush`). The suites were rerun in their respective locked app/root environments and passed; this mixed-environment run is not counted as a suite pass. |
| Exact-head hosted CI | [Run 49662234430](https://github.com/gm-prog/NEXUS-/actions/runs/49662234430) passed on source/test SHA `dc57545bdc7a9c27fa2aae046f144088f8a8186b`: Python 3.11, Python 3.12, and wheel smoke all passed; Python 3.12 Compose smoke and scoped cleanup passed. |

The source/test snapshot is distinct from this later evidence-only documentation update. The final PR head must receive its own CI run after this documentation commit. The PR description is updated separately and remains a draft; no review approval or merge was performed.
