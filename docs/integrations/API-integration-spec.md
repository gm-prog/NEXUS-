# NEXUS API and Integration Specification

- **Status:** Current local demo route inventory for the original Phase 1A demo plus the bounded P1B-003 INC-002 harness extension; future platform APIs are not implemented.
- **Last reviewed:** 2026-12-16.

This is a source-backed inventory, not an externally supported API or generated OpenAPI contract. Confirm current behavior against app source and tests when changing routes.

## Current integrations

| Integration | Current use | Status |
|---|---|---|
| GitHub | Repository hosting, PRs, Actions CI | Engineering workflow only; no NEXUS GitHub App runtime integration |
| OpenTelemetry | Demo services -> local Collector | Traces/metrics/logs, ephemeral debug/stdout |
| PayCo | checkout-service -> payco-mock | Synthetic mock only; no real payment provider |
| Databases, queues, cloud APIs | Isolated PostgreSQL `order-postgres` container for the INC-002 order-service pool-exhaustion harness | Harness infrastructure only on the private Compose network with a project-scoped data volume removed by `down --volumes`; not a durable telemetry store, production database, queue, or cloud API |

## Local demo HTTP route inventory

| Service | Method | Path | Purpose / access |
|---|---|---|---|
| api-gateway | GET | /health/live | Gateway liveness; host access via the loopback-published gateway port and peers on the private Compose network |
| Backend app services, mock, and harness actor | GET | /health/live | Backend/actor liveness; private Compose network only |
| api-gateway | GET | /health/ready | Gateway readiness; host access via the loopback-published gateway port and peers on the private Compose network |
| Backend app services, mock, and harness actor | GET | /health/ready | Backend/actor readiness; private Compose network only |
| api-gateway | POST | /api/v1/checkout | Proxy to checkout-service; gateway only |
| api-gateway | POST | /api/v1/orders | Proxy to order-service; gateway only |
| api-gateway | POST | /api/v1/payments | Proxy to payment-service; gateway only |
| checkout-service | POST | /api/v1/checkout | Checkout; INC-005 calls PayCo mock directly |
| order-service | POST | /api/v1/orders | Synthetic order acceptance; INC-002 acquires a PostgreSQL connection before calling `inventory-timeout-actor` |
| payment-service | POST | /api/v1/charge | Synthetic charge |
| payco-mock | POST | /api/v1/charge | Synthetic PayCo result/timeout |
| inventory-timeout-actor | GET | /api/v1/inventory | Private harness actor inventory call; private Compose network only; returns 503 `actor_busy` at its 20 active-request bound; adds the controlled 300 ms delay when INC-002 timeout is enabled |
| api-gateway | GET | /__demo__/status | Demo mode and state; no demo bearer required |
| api-gateway | GET | /__demo__/inc002/status | INC-002 proxy to order-service pool status and actor status; demo bearer required; loopback/private network only |
| api-gateway | POST | /__demo__/trigger/{case_id} | Synthetic fault trigger for INC-001, INC-002, INC-005, or INC-006; demo bearer required; 404 for unsupported scenario IDs |
| api-gateway | POST | /__demo__/reset | Reset; demo bearer required |
| api-gateway | POST | /__demo__/simulate/inc-006 | Bounded logical traffic; demo bearer required |
| Non-gateway services | POST | /__internal__/scenario | Synthetic state control; demo bearer, private network; payment-service/payco-mock set fault flags, `inventory-timeout-actor` sets actor delay, and order-service enables INC-002 retention or, with a null `case_id`, resets retained connections |
| inventory-timeout-actor | GET | /__internal__/status | Harness actor timeout/active status; demo bearer, private network |
| order-service | GET | /__internal__/pool-status | Order pool capacity/leaked/exhausted/readiness status; demo bearer, private network |

Source: apps/phase1a/src/phase1a_demo/app.py; topology and port binding: apps/phase1a/compose.yaml. Supported scenarios: INC-001, INC-005, INC-006 plus the bounded P1B-003 INC-002 harness extension.

### Response and failure semantics

Implementation/tests are authoritative for actual payloads. Known cases:
- INC-001 controlled synthetic payment failure is HTTP 500.
- INC-005 virtual PayCo latency produces HTTP 504 without a 30-second sleep.
- INC-006 distinguishes 429 rate limit from 5xx; downstream transport failure may return 503.
- INC-002 order dependency or non-timeout pool-acquisition failure returns HTTP 503 `{"error":"order_unavailable"}`; a genuine pool-acquisition timeout increments the order exhaustion counter and emits the synthetic fixture-compatible `ev-002-log-pool-exhausted` log, while other acquisition failures emit only a generic non-exhaustion log. Successful order reset returns HTTP 200 with `reset: true`; partial or readiness-failed order reset returns 503, and gateway reset returns 502 when a downstream control fails.
- Unauthorized mutating demo-control requests and `GET /__demo__/inc002/status` return 403. The gateway route `/__demo__/trigger/{case_id}` returns 404 for unsupported scenario IDs. An authorized `/__internal__/scenario` request returns 200 for the supplied `case_id` on payment-service, payco-mock, `inventory-timeout-actor`, or order-service and may set or clear the mapped local fault/control flag; order-service with a null `case_id` performs reset. That internal state-control route does not validate scenario IDs. Rejected state may return 409; downstream control failure 502.
- Collector failure must not change scenario HTTP behavior.

Do not assume idempotency, retry safety, pagination, compatibility, or public stability where not explicitly specified and tested.

The read-only `GET /__demo__/status` endpoint currently does not require the demo bearer value. Host access is limited to the gateway's loopback-published port; peers on the private Compose network can also reach the gateway over the project network. The route returns demo mode/rate-limit/scenario-index state. `GET /__demo__/inc002/status` requires the demo bearer and proxies private order-service pool-status and actor-status endpoints; it is not a public API either. Do not publish the gateway beyond loopback or treat these routes as supported public APIs.

## Authentication/network boundary

The local demo controls use the synthetic local bearer value configured by Compose (default local-demo-only). It is not a credential or production auth design. Only gateway publishes on 127.0.0.1 with dynamic port. Backend services, `inventory-timeout-actor`, `payco-mock`, and `order-postgres` are private on the Compose network. Internal controls use the same demo token on the Compose network. Collector OTLP receivers are private and not host-published.

## Telemetry protocol

Collector accepts OTLP gRPC 4317 and HTTP 4318. Traces, metrics and logs pass through batch processor and debug exporter to Collector stdout. There is no durable sink. See https://opentelemetry.io/docs/specs/otlp/ for protocol details.

Do not infer end-to-end delivery guarantees from a single OTLP hop acknowledgement; multi-hop delivery requires additional design.

## Future platform API requirements

Before exposing an API to a future UI/external consumer:
- publish a versioned OpenAPI contract;
- define request/response/error schemas, authentication, authorization, quotas, idempotency, pagination, filtering, time semantics and compatibility;
- specify timeout/retry semantics per operation;
- add consumer examples and CI contract tests;
- classify sensitive fields and define redaction/retention;
- threat-model every boundary and verify object/function authorization;
- inventory and deliberately deprecate endpoints.

OpenAPI 3.2.1 is a reviewed reference, not an adopted dependency. Recheck standards and tool support at implementation.

Security references: OWASP API Security Top 10 and ASVS. No conformance claim is made for the current demo.
