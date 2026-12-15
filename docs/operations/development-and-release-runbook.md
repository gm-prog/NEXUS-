# NEXUS Development, Testing, and Release Runbook

- **Status:** Current local-development and GitHub CI procedures.
- **Last reviewed:** 2026-12-15.
- **Staging:** Not configured. **Production deployment:** Not configured.

This describes real current procedures. It does not invent cloud deployment, staging approval, production rollback, or on-call processes.

## Prerequisites

- Linux/macOS Bash or Windows via WSL2.
- Python 3.11 or 3.12.
- uv exactly 0.13.0, installed outside project venv.
- Docker Engine/Compose v2 only for Phase 1A multi-container runtime.

Install tooling separately:

~~~bash
python -m pip install --only-binary=:all: --no-deps "uv==0.13.0"
uv --version
~~~

## Root project validation

From a clean checkout:

~~~bash
./scripts/locked_sync.sh
source .venv/bin/activate
uv lock --check
ruff format --check .
ruff check .
python -m pytest -v
nexus-benchmark list
nexus-benchmark validate
./scripts/wheel_smoke_test.sh
~~~

The locked sync checks manifests and installs committed dependencies without build isolation. For intentional upgrades, follow CONTRIBUTING.md, regenerate only the relevant lock, inspect the diff, and run all gates.

## Phase 1A lock and runtime

~~~bash
uv --project apps/phase1a lock --check
uv --project apps/phase1a sync --locked --group dev
apps/phase1a/.venv/bin/python -m pytest apps/phase1a/tests
scripts/phase1a.sh validate
scripts/phase1a.sh up
scripts/phase1a.sh status
scripts/phase1a.sh run all --repeat 2
scripts/phase1a.sh smoke
scripts/phase1a.sh logs
# Press Ctrl+C to stop following Collector logs, then run the next command.
scripts/phase1a.sh down
~~~

Use the wrapper to scope resources to this checkout; only gateway is loopback-published on a dynamic port. Never use global Docker cleanup or stop other projects. Smoke checks current-run signal/resource identities. Collector is ephemeral stdout; down removes project containers/network.

## CI and PR gate

Workflow: .github/workflows/ci.yml. Current required status names:
- Wheel smoke test
- Validate (Python 3.11)
- Validate (Python 3.12)

Python 3.12 runs Compose smoke and scoped cleanup; Python 3.11 skips Compose-only steps by workflow design.

For every PR:
1. Start from current protected master; use dedicated branch.
2. Inspect status, staged/untracked changes and preserve user files.
3. Keep scope bounded; document assumptions and limits.
4. Run relevant local checks; never weaken assertions for green CI.
5. Verify all required statuses on exact PR head SHA.
6. Resolve review feedback; recheck diff and branch head.
7. Merge only through repository protections with explicit human authorization. No auto-merge or bypass.
8. Verify post-merge push workflow on exact merge SHA.

No merge is implied by this runbook.

## Current Phase 1A reference evidence

PR #4 merged at a01fe314c2518b14e34beb1de98d8e2fba02e330. Post-merge Actions run 49600396408 tested that exact SHA and succeeded:
- Wheel smoke test — success.
- Validate (Python 3.11) — success.
- Validate (Python 3.12) — success, including Compose integration smoke and cleanup.

See phase-1a-status.md for exact local WSL/Docker evidence, tests, earlier failed attempts, and provenance.

## Troubleshooting

| Symptom | First check | Safe action |
|---|---|---|
| Locked sync fails | Python/uv versions, manifest/lock drift | No blind lock refresh; follow deliberate upgrade process |
| uv-related test setup errors | uv 0.13.0 visible to subprocesses on PATH | Correct environment and rerun focused + full suite |
| Phase 1A service unhealthy | phase1a.sh status/logs | Inspect only this project's resources |
| Gateway resolution fails | Compose project and gateway health/loopback binding | Re-run validate/status; never hard-code stale port |
| Collector receipt timeout | Current-run logs and service/signal attribution | Treat missing evidence as failure; do not accept stale output |
| Partial scenario control | Completed/failed services and project health | Scoped reset; collect logs and stop only project if unhealthy |
| Exact-head CI failure | Failing job/step for that run | Fix cause, push new commit, verify new head |

## Deployment and rollback limits

No staging/production environment, provider, production database, or public service is configured. Do not claim a runtime rollback exists. Source rollback should be a reviewed Git revert with CI on the revert; never force-push or rewrite protected history. Runtime rollback, backup/restore, alerting, on-call escalation, and migration rollback must be designed before deployment exists.

## Future pre-deployment gate

Before deployment, specify and verify environment/identity/secrets; threat model; sizing/capacity/cost; health, dashboards, alerts, ownership and escalation; backup/restore/DR; migrations/rollback; dependency/image scanning and artifact provenance; staged rollout/rollback criteria/post-deploy verification; data retention/deletion/privacy; and human release approval.

Reference: Google SRE launch checklist at https://sre.google/sre-book/launch-checklist/
