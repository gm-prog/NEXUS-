# NEXUS Phase 1A local deterministic demo

This project is an isolated, synthetic local demo whose original Phase 1A slice comprises exactly four fixture application services—`api-gateway`, `checkout-service`, `order-service`, and `payment-service`—plus `payco-mock` and an OpenTelemetry Collector. The mock is not an application service. As a bounded Phase 1B P1B-003 extension to the local demo harness, INC-002 adds `inventory-timeout-actor` as a private harness actor service and `order-postgres` as isolated PostgreSQL infrastructure; neither is a fixture application service, and the actor has no fixture service ID. Each application and harness service is a separate container/process with its own service identity and health endpoint. This is not an investigator, production system, durable telemetry platform, complete Phase 1B platform, or the full eleven-application-service topology.

## Prerequisites and isolated environment

- Docker Engine and Docker Compose v2 for the complete multi-process demo.
- Python 3.11+ for the script wrapper (Compose project name) and the black-box smoke runner.
- `uv` 0.13.0 for app lock verification/tests. The repository root lock and Phase 0 dependencies are unchanged.

From the repository root:

```bash
python -m pip install --only-binary=:all: --no-deps 'uv==0.13.0'  # tooling install, outside app venv
uv --project apps/phase1a lock --check
uv --project apps/phase1a sync --locked --group dev
apps/phase1a/.venv/bin/python -m pytest apps/phase1a/tests
```

The app owns `apps/phase1a/pyproject.toml` and `apps/phase1a/uv.lock`; no FastAPI, HTTPX, or OpenTelemetry dependency is added to `nexus-benchmarks`.

## Start, inspect, run, reset, and stop

Run commands from the repository root:

```bash
scripts/phase1a.sh validate
scripts/phase1a.sh up
scripts/phase1a.sh status
scripts/phase1a.sh run INC-001
scripts/phase1a.sh reset
scripts/phase1a.sh run INC-002
scripts/phase1a.sh reset
scripts/phase1a.sh run INC-005
scripts/phase1a.sh reset
scripts/phase1a.sh run INC-006
scripts/phase1a.sh run all --repeat 2
scripts/phase1a.sh logs
# Press Ctrl+C to stop following Collector logs, then run the next command.
scripts/phase1a.sh down
```

Each checkout uses its own Compose project name, and the API gateway receives a dynamically assigned host port bound to loopback. `reset`, scenario traffic, and smoke health checks use the gateway URL resolved from that checkout's Compose configuration; the command fails if its gateway is missing, unhealthy, or lacks a loopback binding. Collector reads use the same Compose project name. `scripts/phase1a.sh project` prints `nexus-phase1a-` plus a short hash of the canonical checkout path. Windows drive paths, Git Bash `/c/...`, and equivalent WSL `/mnt/c/...` paths share a case-insensitive identity. POSIX paths preserve case, so `/work/Repo` and `/work/repo` remain distinct. The same project selection is applied to `validate`, `up`, `status`, `logs`, `run`, `smoke` and `down`. To use an explicit name, set it for every command that touches the stack:

```bash
NEXUS_PHASE1A_COMPOSE_PROJECT=nexus-phase1a-shared scripts/phase1a.sh up
```

The override must be a lowercase Compose project name; an invalid value fails instead of silently falling back. Do not use global Docker cleanup commands such as `docker system prune` to remove this stack.

`scripts/phase1a.sh smoke` performs Compose validation by startup, runs all cases twice, checks OTLP signal output, and leaves the stack running for inspection. `down` runs `down --remove-orphans --volumes`, removing this checkout's containers, network, and the project-scoped PostgreSQL data volume (`order-postgres-data`) used by the INC-002 harness. That PostgreSQL volume is scenario infrastructure, not a durable telemetry store, and `down` removes it; the Collector output is ephemeral container stdout. Smoke execution uses bounded HTTP timeouts and virtual scenario timing, not long sleeps. Inspect Collector output with `scripts/phase1a.sh logs` and clear it with `down` followed by a fresh `up`.

The only host-published application port is the gateway's dynamically assigned port on `127.0.0.1`; backend services, `inventory-timeout-actor`, `order-postgres`, and `payco-mock` have no host port. The Compose bridge is private to the project. Demo controls require `NEXUS_DEMO_MODE=true` and the local-only bearer value `local-demo-only`; these are synthetic defaults, not credentials. Do not reuse them outside this demo. Checkout identity, Compose resources, API traffic, and Collector evidence are project-scoped; complete isolation is claimed only when the two-project Docker integration test and full telemetry smoke pass.

## HTTP routes

- `GET /health/live` and `GET /health/ready` on each application and harness service.
- `POST /api/v1/checkout` routes gateway → checkout. Normal and INC-001 flows call payment-service; INC-005 calls payco-mock directly.
- `POST /api/v1/orders` routes gateway → order-service. In INC-002, order-service acquires a PostgreSQL connection from its 20-connection pool before calling `GET /api/v1/inventory` on the private `inventory-timeout-actor`.
- `POST /api/v1/payments` routes gateway → payment-service.
- `GET /__demo__/status` (read-only, no bearer), `GET /__demo__/inc002/status` (demo bearer required), `POST /__demo__/trigger/{INC-001|INC-002|INC-005|INC-006}`, `POST /__demo__/reset`, and `POST /__demo__/simulate/inc-006` are demo-only gateway controls. All mutations and `/__demo__/inc002/status` require the local demo token; `/__demo__/inc002/status` proxies the private order-service pool status and actor status endpoints. The trigger route returns 404 for unsupported scenario IDs.
- Private-network internal routes: `POST /__internal__/scenario` on payment-service, payco-mock, `inventory-timeout-actor`, and order-service (demo bearer required; the route does not validate scenario IDs); `GET /__internal__/status` on `inventory-timeout-actor` (demo bearer required); `GET /__internal__/pool-status` on order-service (demo bearer required); and `GET /api/v1/inventory` on `inventory-timeout-actor` (private network only; returns 503 `actor_busy` at its 20 active-request bound).

No request bodies or billing values are logged. The only billing-related log attribute is `billing_address_present`.

## Scenario-to-fixture mapping

| Fixture | Actual demo path and behavior | Signals and provenance | Fixture constraints / limitations |
|---|---|---|---|
| INC-001 | Gateway → checkout → payment. Trigger enables a payment-service controlled Python `ValueError` when `billing_address` is missing; returns HTTP 500. | Real HTTP hops, trace context, error span and structured log; synthetic histogram samples 0.1% and 12% labeled with the 5-minute evidence window; synthetic deployment/commit observation only. | The fixture's initial symptom says 2 minutes while `ev-001-metric-error-rate` describes 5 minutes. Both are preserved; the proposed metric assertion uses 5 minutes, without inventing a second measurement. Python exception semantics are not a Java `NullPointerException` or source line 142. `abc123def456` and deployment IDs are fixture reference data, not a real commit/provider query. |
| INC-002 | Trigger enables the private `inventory-timeout-actor` delay (300 ms) and then order-service retention. Each `/api/v1/orders` request acquires a PostgreSQL connection from a 20-connection pool, calls the actor while holding it, times out at 50 ms, returns HTTP 503, and retains the connection up to 20; the 21st acquisition waits 150 ms and returns HTTP 503 with synthetic exhaustion evidence. Reset disables retention before returning retained connections and verifies readiness. | Real PostgreSQL/order-service pool state and HTTP hops; `ev-001-metric-pool-usage`, `ev-003-trace-inventory-timeout`, and `ev-004-metric-inventory-latency` carry explicit actual-harness, modeled, or fixture-logical provenance; `ev-002-log-pool-exhausted` uses explicitly synthetic fixture-compatible wording, not a HikariCP runtime log; `ev-005-commit-error-handling` and `ev-006-deployment-order-v142` are synthetic change/deployment observations. | Fixture 30,000 ms logical timeout is modeled separately from the 300 ms actor delay, 50 ms order client timeout, and 150 ms acquisition timeout. PostgreSQL is infrastructure, not a fixture application service; the actor has no fixture service ID and is not an invented inventory-service process. No database crash or network-partition claim; fixture ground truth and evaluator-only fields are not read. |
| INC-005 | Gateway → checkout → payco-mock directly; payment-service is not called. Healthy PayCo succeeds. Degraded mock returns immediately with a virtual 30,000 ms logical latency against a 10,000 ms checkout timeout. | Structured timeout log, trace attributes and synthetic 99.5% → 12% payment-success metric samples. Logical latency is not wall-clock sleep. | Fixture `changes` is empty; no local change/deployment record is created. The success-rate metric and per-call timeout are separate facts; no denominator is inferred. |
| INC-006 | Gateway rate-limit state changes from 10,000 to 100 requests/minute. Normal mode routes checkout, orders and payments. | Config observation and synthetic 0% → 95% gateway 5xx rate; supplemental traces are generated by HTTP instrumentation. | Fixture has no trace evidence. The 100-unit harness scales to 5,000 logical requests/minute at 50 requests/unit. Its 95×503, 3×429, 2×forwarded outcome mix per 100 actual requests is an explicit deterministic implementation assumption—not a fixture ratio. 429 is never included in the 5xx metric. |

All scenario observations are marked synthetic. The demo does not query GitHub, a deployment platform, status pages, or real PayCo. `required_checks` and `TOOL_REGISTRY` remain fixture/Phase 0 metadata, not callable tools implemented here.

## Telemetry

The services export OTLP gRPC to the pinned Collector on the private Compose network. The Collector enables traces, metrics, and logs pipelines and the `debug` exporter only. Its output is visible through `docker compose logs`; no remote exporter, file sink, database, or persistent volume is configured.

Service resources include `service.name`, `service.version`, and `deployment.environment.name=nexus-local-demo`. Log export uses a batch processor that exports asynchronously; no scenario or control HTTP response depends on Collector export success. The OTLP log exporter uses an explicit five-second export timeout (`timeout=5.0`, seconds) and each background batch export is bounded by `export_timeout_millis=5000`, both from the pinned OpenTelemetry 1.38.0 API. Provider shutdown force-flushes the remaining queue within its own bound. Telemetry export failure therefore degrades evidence, and cannot replace a valid scenario response with HTTP 500. Server middleware creates spans and bounded request-count/duration metrics. Explicit client spans inject W3C Trace Context on actual HTTP requests. Structured JSON logs carry `service.name` and active `trace_id`/`span_id`; request payloads are not logged. Synthetic percentage observations remain in `nexus.fixture.synthetic.rate_percent` (unit `%`); INC-005 virtual latency uses the separate `nexus.demo.synthetic.logical_latency` histogram (unit `ms`) and is recorded only when PayCo mock returns 504. Its 30,000 ms sample is logical, not elapsed wall time, and no success-rate denominator is inferred. For INC-006, the 95/3/2 model distribution is recorded only in `nexus.demo.synthetic.gateway.modeled_request_decisions` with explicit synthetic provenance; real gateway decisions are separately counted by `nexus.gateway.http.rate_limit.decisions` only on actual HTTP proxy requests. 429 and 5xx classifications are separate. For INC-002, `order-service` and `inventory-timeout-actor` emit scenario logs and traces/metrics with explicit synthetic or fixture-compatible provenance; the `nexus.db.pool.used` histogram labels actual retained pool observations separately from fixture-compatible modeled baseline observations, the saturation log records the fixture's 100% value as a separately labeled attribute, and runtime code does not read fixture ground truth.

A complete proof run is:

```bash
scripts/phase1a.sh smoke
scripts/phase1a.sh logs
# Press Ctrl+C to stop following Collector logs, then run the next command.
scripts/phase1a.sh down
```

`--verify-telemetry` is only accepted with `--scenario all`, because the Collector matrix is defined for the complete scenario set; a single-scenario run has no scenario-specific signal or service expectations. The command exits with status 2 before touching the stack when the combination is invalid.

Before any health/scenario traffic, the smoke runner captures a UTC cutoff and polls timestamped Collector output with Compose `logs --since` for this checkout's project. It parses service resources inside each OTLP signal block and requires the explicit matrix: all six services (`api-gateway`, `checkout-service`, `order-service`, `payment-service`, `payco-mock`, and `inventory-timeout-actor`) for traces, metrics, and logs. Missing, stale, or wrongly associated signal/service evidence fails the bounded poll.

## Reset and limitations

Reset disables the actor delay and INC-002 retention, returns retained order-pool connections, verifies readiness, and clears the gateway rate-limit scenario and payment/PayCo injected faults; the telemetry SDK's monotonic counters and the order pool's request/exhaustion counters are not reset. Run deltas or start a fresh stack for a clean telemetry stream. The scenario response bodies and smoke assertions are deterministic, but the Collector's timestamps and trace IDs naturally vary. Docker/Compose behavior must be verified in an environment with Docker; a unit-test pass alone does not prove topology or Collector receipt. The rest of Phase 1B, all other fixtures, persistent telemetry stores, evaluation, production deployment, and diagnosis scoring remain out of scope.
