#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

# Checkout-specific project name: one shared implementation, so validate, up, status,
# logs, run, smoke and down all address this checkout's stack and nothing else.
if ! PROJECT_NAME="$(python3 "$ROOT/scripts/phase1a_project.py")"; then
    printf 'phase1a: cannot derive a Compose project name; Python 3.11+ is required\n' >&2
    exit 1
fi
export NEXUS_PHASE1A_COMPOSE_PROJECT="$PROJECT_NAME"
COMPOSE=(docker compose -f apps/phase1a/compose.yaml --project-directory apps/phase1a --project-name "$PROJECT_NAME")

show_diagnostics() {
    local description output status
    for description in "Compose status" "Compose logs"; do
        if [[ "$description" == "Compose status" ]]; then
            if output=$("${COMPOSE[@]}" ps --all 2>&1); then
                printf '%s\n' "$output" >&2
            else
                status=$?
                printf '%s failed (exit %s):\n%s\n' "$description" "$status" "$output" >&2
            fi
        else
            if output=$("${COMPOSE[@]}" logs --no-color 2>&1); then
                printf '%s\n' "$output" >&2
            else
                status=$?
                printf '%s failed (exit %s):\n%s\n' "$description" "$status" "$output" >&2
            fi
        fi
    done
}

usage() {
    cat <<'EOF'
Usage: scripts/phase1a.sh COMMAND [ARG]
  validate              Validate the Compose file
  up                    Build and start the complete local topology, wait for health
  status                Show service health/status
  run INC-001|INC-002|INC-003|INC-005|INC-006|all [--repeat N]
  reset                 Clear demo fault state
  logs                  Follow OpenTelemetry Collector stdout proof
  smoke                 Run all scenarios twice and assert Collector signals
  down                  Stop and remove this checkout's stack
  project               Print this checkout's Compose project name

Every command uses a checkout-specific Compose project name.
Override it with NEXUS_PHASE1A_COMPOSE_PROJECT=<name> (lowercase letters, digits,
hyphens or underscores). The override must be used for every command that touches
the stack; scripts/phase1a_smoke.py inherits it from the environment. The gateway
uses a dynamically assigned loopback port resolved from this project's Compose stack.
EOF
}

command="${1:-help}"
case "$command" in
    validate)
        "${COMPOSE[@]}" config --quiet
        ;;
    up)
        "${COMPOSE[@]}" up --build --detach --wait --wait-timeout 180
        ;;
    status)
        "${COMPOSE[@]}" ps --all
        ;;
    run)
        shift
        scenario="${1:-all}"
        if (($# > 0)); then
            shift
        fi
        python3 scripts/phase1a_smoke.py --scenario "$scenario" "$@"
        ;;
    reset)
        gateway_url="$(python3 scripts/phase1a_gateway.py)"
        python3 - "$gateway_url" <<'PY'
import json
import sys
import urllib.request
base_url = sys.argv[1]
request = urllib.request.Request(
    f"{base_url}/__demo__/reset",
    data=b"{}",
    headers={"content-type": "application/json", "authorization": "Bearer local-demo-only"},
    method="POST",
)
with urllib.request.urlopen(request, timeout=3) as response:
    print(json.dumps(json.load(response), sort_keys=True))
PY
        ;;
    logs)
        "${COMPOSE[@]}" logs --follow --no-color otel-collector
        ;;
    smoke)
        if ! output=$("${COMPOSE[@]}" up --build --detach --wait --wait-timeout 180 2>&1); then
            printf '%s\n' "$output" >&2
            summary=$(printf '%s\n' "$output" | tail -n 8 | tr '\n' ';')
            printf '::error title=Phase 1A Compose startup failed::%s\n' "$summary" >&2
            show_diagnostics
            exit 1
        fi
        printf '%s\n' "$output"
        if ! python3 scripts/phase1a_smoke.py --scenario all --repeat 2 --verify-telemetry; then
            printf '::error title=Phase 1A smoke failed::Check the smoke failure annotation and following Compose logs.\n' >&2
            show_diagnostics
            exit 1
        fi
        ;;
    down)
        "${COMPOSE[@]}" down --remove-orphans --volumes
        ;;
    project)
        printf '%s\n' "$PROJECT_NAME"
        ;;
    help|-h|--help)
        usage
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
