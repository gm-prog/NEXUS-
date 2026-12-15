# NEXUS API and Integration Specification

- **Status:** Current Phase 1A local demo route inventory; future platform APIs are not implemented.
- **Last reviewed:** 2026-12-15.

This is a source-backed inventory, not an externally supported API or generated OpenAPI contract. Confirm current behavior against app source and tests when changing routes.

## Current integrations

| Integration | Current use | Status |
|---|---|---|
| GitHub | Repository hosting, PRs, Actions CI | Engineering workflow only; no NEXUS GitHub App runtime integration |
| OpenTelemetry | Demo services -> local Collector | Traces/metrics/logs, ephemeral debug/stdout |
| PayCo | checkout-service -> payco-mock | Synthetic mock only; no real payment provider |
| Databases, queues, cloud APIs | None | No durable persistence or external operational ingestion |

## Phase 1A HTTP route inventory

| Service | Method | Path | Purpose / access |
|---|---|---|---|
| api-gateway | GET | /health/live | Gateway liveness; host access via the loopback-published gateway port and peers on the private Compose network |
| Backend app services + mock | GET | /health/live | Backend liveness; private Compose network only |
| api-gateway | GET | /health/ready | Gateway readiness; host access via the loopback-published gateway port and peers on the private Compose network |
| Backend app services + mock | GET | /health/ready | Backend readiness; private Compose network only |
| api-gateway | POST | /api/v1/checkout | Proxy to checkout-service; gateway only |
| api-gateway | POST | /api/v1/orders | Proxy to order-service; gateway only |
| api-gateway | POST | /api/v1/payments | Proxy to payment-service; gateway only |
| checkout-service | POST | /api/v1/checkout | Checkout; INC-005 calls PayCo mock directly |
| order-service | POST | /api/v1/orders | Synthetic order acceptance |
| payment-service | POST | /api/v1/charge | Synthetic charge |
| payco-mock | POST | /api/v1/charge | Synthetic PayCo result/timeout |
| api-gateway | GET | /__demo__/status | Demo mode and state |
| api-gateway | POST | /__demo__/trigger/{case_id} | Synthetic fault trigger; demo bearer required |
| api-gateway | POST | /__demo__/reset | Reset; demo bearer required |
| api-gateway | POST | /__demo__/simulate/inc-006 | Bounded logical traffic; demo bearer required |
| Non-gateway services | POST | /__internal__/scenario | Synthetic state control; demo bearer, private network |

Source: apps/phase1a/src/phase1a_demo/app.py; topology and port binding: apps/phase1a/compose.yaml. Supported scenarios: INC-001, INC-005, INC-006 only.

### Response and failure semantics

Implementation/tests are authoritative for actual payloads. Known cases:
- INC-001 controlled synthetic payment failure is HTTP 500.
- INC-005 virtual PayCo latency produces HTTP 504 without a 30-second sleep.
- INC-006 distinguishes 429 rate limit from 5xx; downstream transport failure may return 503.
- Unauthorized mutating demo-control requests return 403. The gateway route `/__demo__/trigger/{case_id}` returns 404 for unsupported scenario IDs. An authorized `/__internal__/scenario` request returns 200 for the supplied `case_id` and may set or clear the mapped local fault flag on payment-service or payco-mock; that internal state-control route does not validate scenario IDs. Rejected state may return 409; downstream control failure 502.
- Collector failure must not change scenario HTTP behavior.

Do not assume idempotency, retry safety, pagination, compatibility, or public stability where not explicitly specified and tested.

The read-only `GET /__demo__/status` endpoint currently does not require the demo bearer value. Host access is limited to the gateway's loopback-published port; peers on the private Compose network can also reach the gateway over the project network. The route returns demo mode/rate-limit/scenario-index state. Do not publish the gateway beyond loopback or treat this route as a supported public API.

## Authentication/network boundary

The Phase 1A controls use the synthetic local bearer value configured by Compose (default local-demo-only). It is not a credential or production auth design. Only gateway publishes on 127.0.0.1 with dynamic port. Backend and mock are private. Internal controls use same demo token on Compose network. Collector OTLP receivers are private and not host-published.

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
