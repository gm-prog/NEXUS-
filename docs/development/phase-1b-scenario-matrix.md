# NEXUS Phase 1B Scenario and Evidence Matrix

- **Status:** Authoritative planning/contract document for P1B-001. This is not runtime evidence and does not imply that Phase 1B runtime behavior is implemented.
- **Owners:** Phase 1B demo and test-harness design.
- **Last reviewed:** 2026-12-16.
- **Fixtures reviewed:** `benchmarks/incidents/INC-001-…INC-010` at commit `54db1363a127d1c26e66ade21bcd78ec32ad3c66` (the fixture bytes are unchanged by P1B-001).
- **Related documents:** [Roadmap](roadmap.md), [Phase 1B backlog](feature-backlog.md), [testing strategy](testing-strategy.md), [domain model](../architecture/domain-model.md), [evidence model](../architecture/evidence-model.md), [relational contract](../architecture/phase-1b-relational-contract.md), [benchmark README](../../benchmarks/README.md), [ADR-0006](../decisions/ADR-0006-telemetry-state-store-criteria.md), [ADR-0010](../decisions/ADR-0010-agent-view-projection.md), [ADR-0012](../decisions/ADR-0012-temporal-cutoff-integrity.md).

This document replaces the earlier proposed ten-scenario mapping table in [testing-strategy.md](testing-strategy.md). It is the single source of truth for the Phase 1B fixture-to-demo mapping. Other documents must link here rather than duplicate the matrix.

## 1. Authority and scope

Original fixture files under `benchmarks/incidents/`, the JSON Schema under `benchmarks/schema/`, accepted ADRs, and implemented source remain authoritative. This matrix records requirements for later Phase 1B work packages (P1B-002 through P1B-013). It does not implement runtime behavior, change fixtures, or add dependencies.

Where this document states a harness bound, timeout, reset procedure, scaled resource limit, or synthetic signal, that item is a **harness assumption or synthetic observation requirement**, not a fixture fact. It must be labelled that way in runtime output.

This document is engineering documentation. It must never be loaded into investigator-visible runtime evidence. Ground-truth, answer-key, and remediation text referenced here is evaluator-only material. Do not copy it into demo telemetry, logs, traces, or runtime evidence bundles.

## 2. Provenance and evidence-integrity rules

Keep these four categories distinct in every scenario, runtime artifact, and assertion:

1. **Original fixture fact** — an attribute, identifier, timestamp, evidence record, or causal statement defined in the original JSON fixture. Fixture IDs, roles, event/collection times, and evidence types must be preserved.
2. **Synthetic observation** — telemetry, configuration, deployment, or state produced by the local demo specifically to represent scenario signals. It is generated data, not a claim about a real production system.
3. **Harness assumption** — an explicit modeling choice used by the demo or assertion harness, such as scaled request counts, shortened delays, reduced memory limits, deterministic queue depth, or an external dependency actor. It must be declared and must not be presented as a fixture fact.
4. **Supplemental instrumentation** — extra observability added by the demo beyond the fixture's evidence catalog. It must be labelled as supplemental. It does not replace or reclassify fixture evidence.

Additional integrity rules for every case:

- Preserve fixture `case_id`, `service_id`, `environment_id`, `evidence_id`, and `change_id` strings exactly. Do not rename or invent identifiers.
- Respect `incident_window.investigation_cutoff`. Do not expose events, collection records, changes, or aggregate windows after the cutoff. Do not expose evaluator-only resolution time (`incident_window.end`), `ground_truth`, `expected_diagnosis`, `remediation_guidance`, fixture `title`/`category`/`description`, `affected_services[].impact`, or `synthetic_fixture_note` as investigator-visible runtime evidence.
- Keep event time, collection time, and optional aggregate-window endpoints distinct. Compare timezone-aware instants in UTC.
- Missing, partial, contradictory, and unavailable evidence must remain representable. Do not silently convert an assumption into a fixture fact.
- Do not call real PayCo/payment providers. Do not use production credentials or production endpoints.

## 3. Application services versus infrastructure, dependencies, and mocks

Phase 1B defines exactly **eleven application services** (processes):

`api-gateway`, `checkout-service`, `order-service`, `payment-service`, `user-service`, `auth-service`, `product-service`, `notification-service`, `analytics-service`, `email-service`, `inventory-service`.

These are not application services:

- **Infrastructure:** PostgreSQL, Redis, Kafka, queue backends, OOM/memory limits, container or process resource limits, OpenTelemetry Collector, and the local demo harness.
- **Dependencies:** external services or systems such as a PostgreSQL primary used by an application, Kafka brokers, queue backends, Redis, or third-party systems.
- **Mocks/harness actors:** the PayCo mock and deterministic fault actors for external dependencies (for example, the INC-002 inventory timeout actor and the INC-009 queue worker stimulus).

Fixture service IDs do not by themselves define an application process. For example, `svc-007-db-primary` (`postgresql-primary`) is an affected fixture service ID in INC-004, but it is database infrastructure/dependency for the demo, not one of the eleven application services. `inventory-service` is named in INC-002 trace/metric summaries but has no separate fixture `service_id` in that case; do not invent one or start an inventory-service process for INC-002. The distinct `inventory-service` process belongs to INC-010 (and to the Phase 1B topology), where the fixture defines `svc-012-inventory`.

A demo process must keep its scenario-specific role. Sharing one process across roles is allowed only when the fixture does not require distinct processes and the mapping states the localization/evidence-scoring loss. INC-003 requires distinct `user-service`/`auth-service`; INC-007/INC-009 require distinct `notification-service`/`email-service`; INC-008 requires a distinct `analytics-service`.

## 4. Common harness requirements

These requirements apply to all ten cases. Per-case sections add specific values and limits.

### Deterministic reset

- A reset returns all scenario-triggered application state, injected faults, queue/backlog state, external failure actors, and demo configuration to a healthy baseline before and after each run.
- Reset must be idempotent, bounded by an explicit timeout, and verified by health checks before a scenario starts.
- Repeated runs of the same case must produce the same required assertions and stable service/evidence identities.

### Timeouts and bounded operations

- Every network call, startup wait, health wait, trigger, and reset has an explicit timeout.
- External dependency failures are simulated locally; do not use real provider calls and do not require a real 30-second or multi-minute wait to satisfy an assertion.
- Assertions that expect timeouts may use logical durations or shortened harness delays, provided the modeled fixture value is labelled (for example, INC-005's 10,000 ms configured client timeout versus 30,000 ms modeled PayCo latency).
- Stop conditions must fail closed on timeout or missing expected evidence.

### Resource bounds and cleanup

- Faults must be bounded: no unbounded recursion, unbounded queue growth, unbounded memory allocation, or unbounded retry loops in the demo process.
- Resource limits (container/process CPU, memory, queue depth, retry count) must be explicit parameters, and any reduction from fixture scale (for example, INC-007's 2 GB OOM scale) must be labelled a harness assumption.
- Cleanup must remove only resources created by the current Compose project/checkout and scenario run. Never use global Docker cleanup or delete other worktrees/stacks.
- Cleanup runs even after a failed assertion. No durable database, queue, or telemetry store is implied; Phase 1A's debug/stdout Collector sink remains non-durable.

### Evidence and assertion hygiene

- Every required assertion is paired with at least one negative assertion that would fail if the wrong service, wrong cause, wrong signal, or leaked evaluator-only material appeared.
- HTTP 429 responses are not HTTP 5xx. Keep 4xx/rate-limit accounting separate from server-error accounting.
- A successful restart or signal observation is not proof of recovery, poison-message handling, or DLQ handling unless the fixture evidence asserts it.

---

## 5. INC-001 — Null pointer dereference in payment service

- **Stable case ID:** `INC-001`
- **Fixture path:** `benchmarks/incidents/INC-001-null-pointer-payment.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:**
  - `svc-001-payment` / `payment-service` — primary impact, fault-site role.
  - `svc-002-checkout` / `checkout-service` — downstream impact, caller role.
- **Required application processes:** `payment-service`, `checkout-service`. `api-gateway` may front the request path if the topology includes it, but it is not a fixture service ID for this case and must not change the fixture causal roles.
- **Infrastructure, dependencies, mocks, harness actors:** local OTel Collector (proof sink), harness trigger/reset actor, synthetic deployment/CI event source. No external third-party mock is required. Payment is an application service; do not mock it for this case.
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-deploy-payment-v231`; type `deployment`; timestamp `2024-01-15T09:55:00Z`; service `svc-001-payment`; commit SHA `abc123def456`; deployed by `ci-bot`.
  - Evidence `ev-003-deployment-new-version` (`deploy-789`, v2.3.1 at 09:55 UTC) and `ev-004-commit-billing-change` (`abc123def456`, `2024-01-14T16:30:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-error-rate` — metric; payment-service error rate increased 0.1% to 12% over 5 minutes starting 10:00 UTC; `direct_observation`.
  - `ev-002-log-null-pointer` — log; NullPointerException in `PaymentService.charge()` line 142 (null `billing_address.getZipCode()`).
  - `ev-003-deployment-new-version` — deployment; `deploy-789` v2.3.1.
  - `ev-004-commit-billing-change` — commit; `abc123def456`.
  - `ev-005-trace-failed-request` — trace; `trace_id=abc123`, failed 500 request with error span at `PaymentService.charge`.
- **Required harness behavior and observable signals:**
  - Trigger a payment request path where checkout calls payment and a payment request has an omitted/null billing address, producing a controlled payment-service HTTP 500 and an error log/span.
  - Represent deployment `deploy-789` and commit `abc123def456` as synthetic change metadata before incident start.
  - Emit error-rate metric evidence consistent with `ev-001`, error log evidence consistent with `ev-002`, and a failed payment trace consistent with `ev-005`.
  - Keep the caller span in checkout visibly downstream of the payment fault site. Reset restores healthy payment behavior.
- **Provenance split:**
  - *Fixture facts:* IDs, roles, 09:55/10:00 timestamps, 0.1%→12% over 5-minute evidence window, deployment/commit identifiers, line 142 exception semantics.
  - *Synthetic observations:* demo HTTP 500 responses, generated metric samples, structured error log, failing trace, synthetic deployment/commit records.
  - *Harness assumptions:* request counts, 5-second metric resolution, abbreviated error-rate window shape, null-billing-address trigger selection.
  - *Supplemental instrumentation:* any extra route metrics or gateway spans not listed in the fixture catalog; label them supplemental.
- **Positive assertions:** checkout reaches payment; controlled payment HTTP 500 occurs; error log names `PaymentService.charge`/billing address null path; trace shows failed payment span and caller/downstream relationship; error-rate signal rises from low baseline to elevated; synthetic deployment/commit evidence exists with fixture IDs; reset restores healthy responses.
- **Negative assertions:** payment-service is not healthy during the trigger; checkout is not reported as the primary fault site; no Redis outage or database pool exhaustion evidence is generated or claimed; no trace/log leaks `ground_truth`, `expected_diagnosis`, remediation text, or `must_not_claim` strings; no post-cutoff data appears.
- **Investigation cutoff and temporal constraints:** window `start=2024-01-15T10:00:00Z`, `end=2024-01-15T10:45:00Z` (evaluator-only; never expose), `investigation_cutoff=2024-01-15T10:15:00Z`. All projected evidence event/collection/window times and change times must be ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** bounded startup/health/trigger/reset timeouts (for example ≤30 s each); bounded request concurrency; no real deployment or Git call; clean up only the current Compose project; reset clears synthetic change records and restores v2.3.0/healthy behavior.
- **Known limitations / must not invent:** `initial_symptoms` says the error rate rose "in 2 minutes" while `ev-001-metric-error-rate` says "over 5 minutes"; preserve the discrepancy and do not invent a second measurement. Python exception text is not Java stack evidence; if the demo uses Python, the modeled stack/line semantics must be labelled a synthetic representation of the fixture. Do not claim checkout caused the fault.

---

## 6. INC-002 — Database connection pool exhaustion in order service

- **Stable case ID:** `INC-002`
- **Fixture path:** `benchmarks/incidents/INC-002-db-pool-exhaustion.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:**
  - `svc-003-order` / `order-service` — primary impact.
  - No fixture `service_id` exists for inventory. The chain names `inventory-service` as a downstream dependency called by order-service; it is not an `affected_services[]` entry and has no stable fixture service ID in this case.
- **Required application processes:** `order-service`.
- **Infrastructure, dependencies, mocks, harness actors:** PostgreSQL (bounded connection pool) is infrastructure; an inventory timeout external dependency/harness actor simulates the slow/failing inventory call; local OTel Collector; synthetic deployment/CI event source. **Do not start or invent an `inventory-service` fixture service process/ID for INC-002.**
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-deploy-order-v142`; type `deployment`; timestamp `2024-01-16T14:00:00Z`; service `svc-003-order`; commit `ghi789jkl012`; deployed by `ci-bot`.
  - Evidence `ev-006-deployment-order-v142` (`deploy-790`, v1.4.2) and `ev-005-commit-error-handling` (`ghi789jkl012`, `2024-01-15T10:00:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-pool-usage` — metric; pool usage 40%→100% over 10 minutes; 20/20 connection limit shown in initial symptoms.
  - `ev-002-log-pool-exhausted` — log; HikariCP "Pool exhausted - Timeout waiting for connection after 30000ms".
  - `ev-003-trace-inventory-timeout` — trace; order calls inventory, inventory times out, DB connection not released; `trace_id=def456`.
  - `ev-004-metric-inventory-latency` — metric; inventory call p99 200 ms→30 s (timeout) from 14:30 UTC.
  - `ev-005-commit-error-handling` — commit; missing `connection.close()` in catch block.
  - `ev-006-deployment-order-v142` — deployment; `deploy-790` v1.4.2.
- **Required harness behavior and observable signals:**
  - Trigger inventory call timeouts through the external dependency/harness actor, and model the order-service error path leaking DB connections rather than returning them to the bounded pool.
  - Observe pool usage growth toward exhaustion, pool-wait timeout logs, order HTTP 503 behavior, and traces showing inventory timeout followed by no connection release.
  - Represent synthetic deployment and commit evidence with fixture IDs.
- **Provenance split:**
  - *Fixture facts:* order as primary/sole fixture affected service, inventory named only as called dependency with no fixture service ID, 20-connection/30000 ms HikariCP wording, pool 40%→100% over 10 minutes, inventory latency 200 ms→30 s, deployment/commit IDs and timestamps.
  - *Synthetic observations:* generated pool gauge series, HikariCP-style log lines, traces, inventory latency metric, deployment/commit records.
  - *Harness assumptions:* scaled request load, actual pool size (bounded), timeout shortening for test execution, synthetic leak implementation in the demo order-service error path.
  - *Supplemental instrumentation:* extra DB server metrics, harness logs, or spans beyond the fixture catalog; label them supplemental.
- **Positive assertions:** inventory timeout occurs as external dependency behavior; order-service pool usage rises after timeout onset; pool reaches exhaustion; pool-exhausted timeout log appears; order returns HTTP 503/controlled failure on affected requests; trace shows inventory timeout and missing connection release; deployment/commit evidence is present; reset restores pool health and inventory actor availability.
- **Negative assertions:** no invented `svc-…-inventory` fixture ID or inventory application service is required/claimed for INC-002; database server did not crash; no network-partition claim; inventory timeout is not mislabeled as the order-service leak root cause; no Redis or unrelated fault evidence; no evaluator-only leakage; no post-cutoff data.
- **Investigation cutoff and temporal constraints:** `start=2024-01-16T14:30:00Z`, `end=2024-01-16T15:30:00Z` (evaluator-only), `investigation_cutoff=2024-01-16T14:45:00Z`. All evidence/change times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** bounded DB pool size; deterministic request concurrency; inventory timeout actor has explicit timeout and reset; no real inventory or DB cluster; reset closes leaked test connections, restores pool, and stops the failure actor; clean up only current project resources.
- **Known limitations / must not invent:** do not create an inventory-service application process or fixture service ID for this case. Do not claim the database server crashed or network partition caused pool exhaustion. `inventory-service` is a named external dependency only.

---

## 7. INC-003 — Slow query regression in user service after index drop

- **Stable case ID:** `INC-003`
- **Fixture path:** `benchmarks/incidents/INC-003-slow-query-index-drop.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:**
  - `svc-004-user` / `user-service` — primary impact.
  - `svc-005-auth` / `auth-service` — downstream impact.
- **Required application processes:** distinct `user-service` and `auth-service` processes; do not fold auth-service into user-service.
- **Infrastructure, dependencies, mocks, harness actors:** PostgreSQL (infrastructure) with the `users` table and an index-drop migration harness, local OTel Collector, synthetic deployment/CI event source. Auth calls user-service; keep that call relation observable.
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-deploy-migration-drop-index`; type `deployment`; timestamp `2024-01-17T08:45:00Z`; service `svc-004-user`; commit `mno345pqr678`; deployed by `ci-bot`.
  - Evidence `ev-003-deployment-migration` (`deploy-791`) and `ev-004-commit-migration` (`mno345pqr678`, `2024-01-16T14:00:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-query-latency` — metric; `SELECT * FROM users WHERE email = ?` p99 5 ms→30 s.
  - `ev-002-log-slow-query` — log; PostgreSQL slow query log shows sequential scan on `users` (rows=2.5M, cost=150000).
  - `ev-003-deployment-migration` — deployment; `deploy-791` ran migration dropping `idx_users_email`.
  - `ev-004-commit-migration` — commit; `mno345pqr678`, migration adds `DROP INDEX idx_users_email` (mistakenly marked unused).
  - `ev-005-baseline-query-perf` — baseline; derived calculation; 7-day window `2024-01-10T09:00:00Z`–`2024-01-17T09:00:00Z`; p50=3 ms, p95=8 ms, p99=12 ms.
- **Required harness behavior and observable signals:**
  - Start from baseline with index present and measured query performance. Apply the synthetic index-drop migration and commit/deployment metadata at the fixture times.
  - Emit slow-query behavior showing sequential scan on `users` for email filters, query latency regression, and baseline measurement evidence.
  - Auth-service calls user-service and experiences downstream timeout/error symptoms; auth must remain a separate process from user.
  - Preserve index-drop and query-performance evidence as distinct signals.
- **Provenance split:**
  - *Fixture facts:* distinct user/auth service IDs and roles, `idx_users_email`, 2.5M rows, 5 ms→30 s latency, 08:45 migration time, commit/deployment IDs, 7-day baseline values and window, derived-calculation provenance of baseline.
  - *Synthetic observations:* demo query latency metrics, PostgreSQL slow-query log entries, migration/deployment/commit records, baseline calculation artifact, auth→user error traces.
  - *Harness assumptions:* reduced dataset row count and scaled scan duration for local execution (must be labelled), synthetic seed query workload, deterministic timing compression.
  - *Supplemental instrumentation:* extra query spans, plan details, or PostgreSQL metrics beyond the fixture catalog; label them supplemental.
- **Positive assertions:** user-service and auth-service run as distinct processes; index exists before migration and is absent after; email-filter query latency increases versus baseline; slow-query log records sequential scan; baseline evidence is marked derived calculation with the 7-day window; auth-service shows downstream errors/timeouts while calling user-service; deployment/commit evidence present; reset recreates the index, clears migration state, restores baseline performance, and returns auth to healthy behavior.
- **Negative assertions:** auth-service is not reported as the primary root cause; no database hardware failure; no network-latency explanation; no goal leakage; no post-cutoff data; index-drop evidence is not replaced by a generic "slow database" signal without query-level evidence.
- **Investigation cutoff and temporal constraints:** `start=2024-01-17T09:00:00Z`, `end=2024-01-17T10:00:00Z` (evaluator-only), `investigation_cutoff=2024-01-17T09:15:00Z`. Baseline window ends at 09:00 UTC, within cutoff. All evidence/change times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** bounded DB size/row count and query concurrency; bounded migration/reset timeout; migration is repeatable (index drop/recreate) and idempotent; reset removes test records/index changes and restores healthy tables; clean up only current project resources.
- **Known limitations / must not invent:** keep user and auth roles distinct. Database querying is a future candidate capability; this matrix does not authorize investigator DB access. Do not claim real EXPLAIN output beyond what the harness generates. Row count/time scaling must be labelled synthetic if reduced.

---

## 8. INC-004 — Redis outage causes cache miss storm in product service

- **Stable case ID:** `INC-004`
- **Fixture path:** `benchmarks/incidents/INC-004-redis-outage-cache-storm.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:**
  - `svc-006-product` / `product-service` — primary impact.
  - `svc-007-db-primary` / `postgresql-primary` — downstream impact; this fixture ID identifies database infrastructure, not an application service.
- **Required application processes:** `product-service`.
- **Infrastructure, dependencies, mocks, harness actors:** Redis (external dependency with deterministic outage/failover actor), PostgreSQL primary (infrastructure/dependency), local OTel Collector. No local change trigger exists.
- **Existing change/deployment/configuration metadata:** `changes` is empty (`[]`); `trigger_change_id` is empty. Configuration evidence `ev-005-config-cache-ttl` records `product-service.cache.ttl=300` and no circuit breaker/fallback. There is **no local deployment or config change trigger** for this case; do not invent one.
- **Original evidence IDs and types:**
  - `ev-001-metric-cache-hit-rate` — metric; cache hit rate 95%→5% at 16:00 UTC.
  - `ev-002-log-redis-failover` — log; Redis primary failure/failover election starting 16:00:15 UTC, 45-second failover in fixture description; `service_id=svc-006-product`, source reference `redis-cluster-logs`.
  - `ev-003-metric-db-cpu` — metric; `svc-007-db-primary` CPU 40%→100% within 30 s of failover.
  - `ev-004-trace-cache-miss` — trace; Redis GET connection error followed by DB query for same key; `trace_id=ghi789`.
  - `ev-005-config-cache-ttl` — configuration; TTL 300 s, no circuit breaker/fallback.
- **Required harness behavior and observable signals:**
  - Trigger a deterministic Redis outage/partition/failover simulation. Product requests miss cache and fall through to PostgreSQL, raising DB load/CPU and product latency.
  - Emit cache-hit-rate drop, Redis failover logs, DB CPU spike, cache-miss fallback traces, and configuration evidence.
  - Redis failure is the initiating cause. Preserve absence of local deployment/change trigger.
- **Provenance split:**
  - *Fixture facts:* product primary role, `svc-007-db-primary` downstream DB role, Redis failover timing, cache hit 95%→5%, DB CPU 40%→100%, 45-second failover duration, TTL 300 s, no local changes.
  - *Synthetic observations:* demo cache hit/miss metrics, Redis failover log lines, PostgreSQL load/CPU metrics, fallback traces, config record.
  - *Harness assumptions:* simulated outage duration, bounded cache keys/request rates, shortened/logical failover timing if scaled, synthetic Redis actor (no real Redis cluster required if behavior is deterministically modeled and labelled).
  - *Supplemental instrumentation:* extra cache/Redis client spans or DB metrics beyond fixture catalog; label supplemental.
- **Positive assertions:** Redis failure actor triggers; cache hit rate drops sharply; product requests fall through to PostgreSQL; DB CPU rises after cache miss onset; trace shows Redis error then DB query; configuration evidence present; no change/deployment evidence is invented; reset restores Redis availability, cache behavior, DB load, and healthy product latency.
- **Negative assertions:** no local product code change or database schema change is claimed as root cause; `postgresql-primary` is not mislabeled an application service; product latency/DB CPU are downstream symptoms, not primary cause; no fabricated deployment/config change; no evaluator-only leakage; no post-cutoff data.
- **Investigation cutoff and temporal constraints:** `start=2024-01-18T16:00:00Z`, `end=2024-01-18T16:30:00Z` (evaluator-only), `investigation_cutoff=2024-01-18T16:10:00Z`. All evidence times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** bounded request load, bounded cache keyspace, bounded DB connection/CPU simulation; explicit outage actor start/stop timeouts; reset restores Redis healthy state, warms/clears cache deterministically, and returns DB load to baseline; clean up only current project resources.
- **Known limitations / must not invent:** no local deployment/change trigger; external Redis outage is causal. Evidence `ev-002` is attributed to `svc-006-product` in the fixture even though its source reference is `redis-cluster-logs`; preserve that fixture attribution and do not invent a `svc-…-redis` service ID. Do not claim real Redis cluster deployment unless implemented.

---

## 9. INC-005 — Downstream payment gateway timeout causes checkout failures

- **Stable case ID:** `INC-005`
- **Fixture path:** `benchmarks/incidents/INC-005-downstream-timeout.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:** `svc-002-checkout` / `checkout-service` — primary impact (sole fixture affected service).
- **Required application processes:** `checkout-service` only for this scenario's causal path. **Do not insert `payment-service` into INC-005's causal path**; checkout calls the PayCo mock directly.
- **Infrastructure, dependencies, mocks, harness actors:** PayCo mock (external dependency/harness actor, no real provider call), local OTel Collector. No database or local change trigger required.
- **Existing change/deployment/configuration metadata:** `changes` is empty (`[]`); `trigger_change_id` is empty. Configuration evidence `ev-005-config-timeout` records `checkout-service.payment.timeout=10000` (10 s). Misleading fixture signal notes an unrelated deployment to checkout-service 2 hours prior; do not convert it into a causal change or inject it as a fixture change record.
- **Original evidence IDs and types:**
  - `ev-001-metric-payment-success` — metric; payment success rate 99.5%→12% at 11:00 UTC.
  - `ev-002-log-payco-timeout` — log; "PayCo API timeout after 10000ms"; `trace_id=jkl012`.
  - `ev-003-trace-payco-call` — trace; checkout calls PayCo `/charge`, span duration 10 s (timeout), status=error; `trace_id=jkl012`.
  - `ev-004-dependency-status-payco` — dependency status; PayCo degraded, p99 30 s, error rate 5%.
  - `ev-005-config-timeout` — configuration; checkout PayCo timeout 10,000 ms.
- **Required harness behavior and observable signals:**
  - Healthy checkout first; then trigger PayCo mock degradation with modeled 30,000 ms latency versus checkout's 10,000 ms configured timeout.
  - Checkout calls the PayCo mock directly and returns timeout/failure for payment attempts. Observe payment success drop, timeout logs, timed-out external call span, PayCo dependency status, and config evidence.
  - Reset restores healthy payment success and PayCo mock state.
- **Provenance split:**
  - *Fixture facts:* checkout as primary, PayCo degraded p99 30 s vs 10 s configured timeout, success 99.5%→12%, evidence IDs/types, no local change.
  - *Synthetic observations:* demo success-rate metric, timeout log, timed-out span, dependency-status record, config record.
  - *Harness assumptions:* logical timeout modeling (no real 30 s wait), mocked PayCo latency/error behavior, request counts and shortened window.
  - *Supplemental instrumentation:* extra checkout route metrics or spans beyond the fixture catalog; label supplemental.
- **Positive assertions:** PayCo mock is called directly by checkout; the downstream call times out at the modeled client timeout; payment success signal falls; timeout log and error span appear; PayCo dependency status shows degraded; timeout config is observable; payment-service is not called; reset restores healthy checkout/PayCo state.
- **Negative assertions:** payment-service is not on the causal path and is not invoked as the fixture dependency; no local deployment/config change is claimed as trigger; no database failure claim; no real PayCo network call; no evaluator-only leakage; no post-cutoff data.
- **Investigation cutoff and temporal constraints:** `start=2024-01-19T11:00:00Z`, `end=2024-01-19T11:45:00Z` (evaluator-only), `investigation_cutoff=2024-01-19T11:10:00Z`. All evidence times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** explicit bounded mock latency/timeout parameters; no real 30 s delay; bounded request concurrency; deterministic PayCo mock healthy/degraded reset; clean up only current project resources.
- **Known limitations / must not invent:** external PayCo degradation is the initiating cause; mock latency is simulation. Do not invent a local change record. Do not claim Payment service involvement.

---

## 10. INC-006 — HTTP 5xx burst after config change in API gateway

- **Stable case ID:** `INC-006`
- **Fixture path:** `benchmarks/incidents/INC-006-http-5xx-config-typo.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:**
  - `svc-008-gateway` / `api-gateway` — primary impact.
  - `svc-001-payment` / `payment-service` — downstream.
  - `svc-002-checkout` / `checkout-service` — downstream.
  - `svc-003-order` / `order-service` — downstream.
- **Required application processes:** `api-gateway`, `payment-service`, `checkout-service`, `order-service`, retaining their distinct fixture roles (gateway primary; payment/checkout/order downstream).
- **Infrastructure, dependencies, mocks, harness actors:** local OTel Collector; synthetic config-push/CI change source. Gateway rate limiter is part of the gateway application behavior. No external mock is required.
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-config-rate-limit`; type `config_change`; timestamp `2024-01-20T07:59:00Z`; service `svc-008-gateway`; details `previous_value=10000`, `new_value=100`.
  - Evidence `ev-003-config-change` (rate limit 10000→100 at 07:59 UTC) and `ev-004-commit-config` (`stu901vwx234`, `2024-01-19T15:00:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-5xx-rate` — metric; gateway 5xx rate 0%→95% at 08:00 UTC.
  - `ev-002-log-rate-limit` — log; "Rate limit exceeded: 100 req/min" for incoming requests.
  - `ev-003-config-change` — configuration; rate limit changed 10000→100 at 07:59 UTC.
  - `ev-004-commit-config` — commit; `stu901vwx234`, missing zero typo.
  - **No trace evidence exists in the original fixture.**
- **Required harness behavior and observable signals:**
  - Start healthy with rate limit 10000 req/min. Apply config change to 100 req/min at 07:59 UTC via synthetic config push and commit evidence.
  - Gateway rejects traffic above the new limit; generate gateway 5xx and rate-limit signals. Preserve the distinction between HTTP 429 rate-limit responses and HTTP 5xx server errors: **HTTP 429 must never be counted as HTTP 5xx.**
  - Downstream payment/checkout/order show downstream impact/errors from gateway rejection; keep roles distinct.
  - Reset restores rate limit 10000 and healthy routes.
- **Provenance split:**
  - *Fixture facts:* gateway primary and three downstream service roles, config 10000→100 at 07:59 UTC, earlier commit at 2024-01-19T15:00 UTC, 5xx rate 0%→95%, rate-limit log text, no fixture trace.
  - *Synthetic observations:* gateway metric samples, rate-limit log records, config-change and commit records, downstream error responses, optional demo traces.
  - *Harness assumptions:* request-volume model and 429/503 outcome mix (for example, the Phase 1A 95×503/3×429/2-forwarded logical model is an implementation assumption, not a fixture ratio); shortened window/concurrency.
  - *Supplemental instrumentation:* **any newly generated trace is supplemental instrumentation**, because the original fixture contains no trace evidence. Label it supplemental and do not assert it as fixture evidence.
- **Positive assertions:** config change is observable at 07:59 UTC with 10000→100 values; rate-limit logs appear after change; gateway 5xx signal rises; downstream roles receive gateway rejection; 429 and 503/5xx are counted in separate instruments; request accounting preserves the distinction (a request cannot be both 429 and 5xx); reset restores config and healthy routes.
- **Negative assertions:** 429 responses are never included in http_5xx counts; no database outage or service-code deployment is claimed as cause; no trace evidence is claimed as original fixture evidence; gateway remains primary, downstream services are not misreported as primary; no post-cutoff data or evaluator-only leakage.
- **Investigation cutoff and temporal constraints:** `start=2024-01-20T08:00:00Z`, `end=2024-01-20T08:20:00Z` (evaluator-only), `investigation_cutoff=2024-01-20T08:05:00Z`. Earlier commit at 2024-01-19T15:00Z and config change at 07:59 UTC are within cutoff. All evidence/change times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** bounded request generation/rate; explicit gateway/upstream health timeouts; config reset idempotent; no permanent config mutation outside current demo instance; clean up only current project resources.
- **Known limitations / must not invent:** fixture has no trace evidence. Do not invent fixture trace IDs. The 95% 5xx target is a synthetic observed metric separate from 429 counts; explain request mix as harness assumption, not fixture ratio. Preserve config-change and earlier-commit evidence separately.

---

## 11. INC-007 — Memory leak in notification service causes OOM kills

- **Stable case ID:** `INC-007`
- **Fixture path:** `benchmarks/incidents/INC-007-memory-leak-notification.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:** `svc-009-notification` / `notification-service` — primary impact.
- **Required application processes:** distinct `notification-service` process. Do not fold it into another worker such as email-service.
- **Infrastructure, dependencies, mocks, harness actors:** memory-limited worker/container and OOM/restart harness actor (bounded), local OTel Collector, synthetic deployment/CI event source, WebSocket connection stimulus harness.
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-deploy-notif-v321`; type `deployment`; timestamp `2024-01-21T12:30:00Z`; service `svc-009-notification`; commit `yza567bcd890`; deployed by `ci-bot`.
  - Evidence `ev-003-deployment-notif-v321` (`deploy-792`, v3.2.1) and `ev-004-commit-websocket` (`yza567bcd890`, `2024-01-20T10:00:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-memory-sawtooth` — metric; 200 MB→2 GB growth over ~10 min then restart drop.
  - `ev-002-log-oom-killed` — log; Kubernetes OOMKilled events every 10–15 min.
  - `ev-003-deployment-notif-v321` — deployment; `deploy-792` v3.2.1.
  - `ev-004-commit-websocket` — commit; `yza567bcd890`, WebSocket map cleanup missing.
  - `ev-005-metric-websocket-connections` — metric; active connections increase monotonically, never decrease on disconnect.
  - `ev-006-heap-dump` — verification result; 1.8 GB retained in `WebSocketConnectionManager.connections` map with 50k stale entries; `2024-01-21T13:25:00Z`.
- **Required harness behavior and observable signals:**
  - Trigger bounded WebSocket connect/disconnect cycles where the demo notification-service retains stale connection entries (leak path) and memory grows.
  - Under an explicit bounded memory limit/OOM actor, produce memory-growth/sawtooth metric, OOM/restart log, increasing WebSocket connection metric, deployment/commit evidence, and a heap-dump analysis result.
  - Reset clears retained entries, stops stimulus, restores healthy memory/connection counts.
- **Provenance split:**
  - *Fixture facts:* notification primary, 2 GB OOM scale, 10–15 min restart cadence, 50k stale entries/1.8 GB heap dump, deploy/commit IDs and times, evidence types including heap dump as `verification_result`.
  - *Synthetic observations:* memory/WebSocket metrics, OOM/restart logs, synthetic heap-dump analysis result, deployment/commit records.
  - *Harness assumptions:* scaled container memory limit and bounded connection count/stimulus duration (label the scale reduction), synthetic OOM/restart simulation, modeled heap-dump content.
  - *Supplemental instrumentation:* extra GC metrics/traces beyond fixture catalog; label supplemental.
- **Positive assertions:** bounded leak stimulus increases retained WebSocket connections; memory grows toward the configured bound; OOM/restart event is observable; heap-dump evidence reports retained connection structure; deployment/commit evidence present; reset clears leak state and restores baseline memory/connections.
- **Negative assertions:** OOM/memory pressure stays bounded (no uncontrolled host memory exhaustion); heap-dump evidence of retained connections is not represented as proof of recovery, cleanup, or resolved leak; no database memory leak or GC misconfiguration claim; other services are not mislocalized; no evaluator-only leakage; no post-cutoff data.
- **Investigation cutoff and temporal constraints:** `start=2024-01-21T13:00:00Z`, `end=2024-01-21T14:30:00Z` (evaluator-only), `investigation_cutoff=2024-01-21T13:30:00Z`. Heap dump at 13:25 UTC is within cutoff. All evidence/change times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** explicit bounded container/process memory limit; bounded connection count and retained-entry cap; explicit OOM/restart simulation timeout; reset destroys retained connections/state and restarts cleanly; clean up only current project resources; never let OOM pressure affect the host.
- **Known limitations / must not invent:** `ev-006-heap-dump` is diagnostic evidence of retained connections, not proof of recovery. Do not claim the heap dump proves the pod recovered or memory was released. Do not invent Java-specific runtime proof if the demo is Python; label the synthetic representation.

---

## 12. INC-008 — CPU saturation in analytics service due to unbounded recursion

- **Stable case ID:** `INC-008`
- **Fixture path:** `benchmarks/incidents/INC-008-cpu-saturation-recursion.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:** `svc-010-analytics` / `analytics-service` — primary impact.
- **Required application processes:** distinct `analytics-service` process, kept separate so CPU/recursion/thread-dump diagnostics are attributable to that service.
- **Infrastructure, dependencies, mocks, harness actors:** bounded CPU stress/recursion harness actor (explicit CPU/time bounds), local OTel Collector, synthetic deployment/CI event source.
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-deploy-analytics-v210`; type `deployment`; timestamp `2024-01-22T09:45:00Z`; service `svc-010-analytics`; commit `efg345hij678`; deployed by `ci-bot`.
  - Evidence `ev-003-deployment-analytics-v210` (`deploy-793`, v2.1.0) and `ev-004-commit-filter-parser` (`efg345hij678`, `2024-01-21T14:00:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-cpu-100` — metric; analytics CPU 100% across pods since 10:00 UTC.
  - `ev-002-log-recursion` — log; thread dump shows 200+ threads stuck in `QueryBuilder.buildFilter()` recursive calls (depth > 10000); source reference `thread-dump:analytics-pod-1`.
  - `ev-003-deployment-analytics-v210` — deployment; `deploy-793` v2.1.0.
  - `ev-004-commit-filter-parser` — commit; `efg345hij678`, recursive filter parser without depth limit.
  - `ev-005-trace-recursive` — trace; single nested-filter request consumes 30 s CPU in `QueryBuilder.buildFilter`; `trace_id=klm789`.
- **Required harness behavior and observable signals:**
  - Trigger a bounded nested-filter request that exercises the recursive demo path, with explicit recursion-depth/time/CPU caps so the harness cannot hang or saturate the host.
  - Emit CPU saturation metric, recursion thread-dump/analysis log, deployment/commit evidence, and a CPU-intensive trace.
  - Attribute CPU/recursion diagnostics to the distinct analytics-service process; reset stops the trigger, clears recursion state, and restores normal CPU/latency.
- **Provenance split:**
  - *Fixture facts:* analytics primary role, CPU 100%, latency p99 200 ms→60 s (initial symptoms), recursion depth > 10000 in evidence summary, 200+ threads, 30 s trace duration, deployment/commit IDs/times, evidence types.
  - *Synthetic observations:* demo CPU metric, synthetic thread-dump/analysis log, trace span, deployment/commit records.
  - *Harness assumptions:* reduced recursion depth, bounded CPU time/thread count, accelerated timing, synthetic thread-dump text (label scaling and synthetic nature).
  - *Supplemental instrumentation:* extra process/CPU metrics or stack samples beyond fixture catalog; label supplemental.
- **Positive assertions:** bounded recursive filter trigger originates in analytics-service; CPU signal rises to saturation bound; stack/thread diagnostic shows recursive `QueryBuilder.buildFilter` path; trace reflects CPU-intensive nested-filter request; deployment/commit evidence present; reset stops trigger and restores CPU/latency.
- **Negative assertions:** CPU stress/recursion is bounded and attributed to analytics-service (never unresponsive harness/host); database or external API is not blamed for CPU; no uncontrolled infinite recursion; no evaluator-only leakage; no post-cutoff data.
- **Investigation cutoff and temporal constraints:** `start=2024-01-22T10:00:00Z`, `end=2024-01-22T10:45:00Z` (evaluator-only), `investigation_cutoff=2024-01-22T10:15:00Z`. All evidence/change times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** explicit hard cap on recursion depth/call count, CPU time, and request concurrency; bounded thread/process limits; trigger timeout; reset terminates recursive work and clears state; clean up only current project resources.
- **Known limitations / must not invent:** fixture evidence says recursion depth > 10000 while `chk-001-thread-dump` expected outcome says > 1000; preserve both fixture texts and do not silently reconcile them. Do not claim a real Java thread dump if the demo uses another runtime; label synthetic diagnostic representation. Analytics must remain distinct for process/thread-dump localization.

---

## 13. INC-009 — Background queue backlog in email service due to stuck jobs

- **Stable case ID:** `INC-009`
- **Fixture path:** `benchmarks/incidents/INC-009-queue-backlog-email.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:** `svc-011-email` / `email-service` — primary impact.
- **Required application processes:** distinct `email-service` worker process, separate from `notification-service`.
- **Infrastructure, dependencies, mocks, harness actors:** queue backend (infrastructure/dependency), deterministic stuck-job/retry harness actor with bounded queue depth, local OTel Collector, synthetic deployment/CI event source.
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-deploy-email-templates`; type `deployment`; timestamp `2024-01-22T20:00:00Z`; service `svc-011-email`; commit `opq123rst456`; deployed by `ci-bot`.
  - Evidence `ev-003-deployment-template-change` (`deploy-794`) and `ev-004-commit-template` (`opq123rst456`, `2024-01-22T15:00:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-queue-depth` — metric; queue depth 10k→500k over 2 hours.
  - `ev-002-log-template-error` — log; "Template rendering failed: undefined variable user.referral_code" repeating for same message ID.
  - `ev-003-deployment-template-change` — deployment; `deploy-794` updated email templates including referral email.
  - `ev-004-commit-template` — commit; `opq123rst456`, added referral_code to welcome template.
  - `ev-005-metric-retry-rate` — metric; job retry rate 0.1%→95% as same failed messages retry indefinitely.
- **Required harness behavior and observable signals:**
  - Model a malformed/undefined-variable email template causing jobs to fail and retry deterministically (bounded retry cap in the harness to prevent unbounded growth), growing queue depth/backlog and dead-letter behavior, with queue depth/retry metrics, worker error logs, deployment/commit evidence, and a bounded synthetic dead-letter queue growth signal consistent with the fixture's initial symptom.
  - Keep `email-service` distinct from `notification-service`; assign email/queue signals to email-service.
  - Reset drains bounded synthetic queue/backlog state, clears stuck jobs, restores healthy worker/template behavior, and stops stimulus.
- **Provenance split:**
  - *Fixture facts:* email primary role, queue depth 10k→500k over 2h, retry 0.1%→95%, undefined `user.referral_code`, same message retried, **initial symptom "Dead letter queue growing rapidly"** (`initial_symptoms[3]`), deployment/commit IDs/times, 06:00–08:00 evidence window.
  - *Synthetic observations:* queue depth/retry metrics, worker error logs, synthetic queue/DLQ state, deployment/commit records.
  - *Harness assumptions:* capped queue depth/backlog size and retry count (deterministic model), reduced message volume, simulated queue backend.
  - *Supplemental instrumentation:* extra worker/queue metrics or traces beyond fixture catalog; label supplemental.
- **Positive assertions:** malformed template job fails deterministically; same message retries and queue depth/backlog grows within bound; retry-rate signal rises; bounded synthetic dead-letter queue growth is observable consistent with the fixture initial symptom; worker error log identifies template rendering/undefined variable; deployment/commit evidence present; email-service stays distinct; reset clears queue/stuck jobs and restores healthy throughput.
- **Negative assertions:** queue/backlog and DLQ growth are bounded (no unbounded real queue); notification-service is not the primary worker/source of email signals; no email provider outage (for example SendGrid) or database cause claim; no evaluator-only leakage; no post-cutoff data; INC-009's initial DLQ symptom is not generalized into a claim of real DLQ handling or recovery beyond the fixture's assertion.
- **Investigation cutoff and temporal constraints:** `start=2024-01-23T06:00:00Z`, `end=2024-01-23T12:00:00Z` (evaluator-only), `investigation_cutoff=2024-01-23T08:00:00Z`. Queue metric window `06:00`–`08:00` ends at cutoff. All evidence/change times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** bounded queue size, retry count, worker concurrency, and processing timeout; deterministic stuck-job stimulus; reset drains/clears synthetic queue and DLQ, restores templates/workers; clean up only current project resources.
- **Known limitations / must not invent:** email-service is distinct from notification-service. Queue backlog, stuck-job behavior, and DLQ growth are deterministic simulations; do not claim a real queue backend or real email delivery if not present. Do not conflate INC-009's fixture initial symptom with INC-010, whose poison-message verification result does not prove DLQ handling or recovery. Preserve deployment/commit evidence as separate deployment and commit sources.

---

## 14. INC-010 — Message consumer crash in inventory service due to poison message

- **Stable case ID:** `INC-010`
- **Fixture path:** `benchmarks/incidents/INC-010-consumer-crash-kafka.json`
- **Fixture environment:** `production`, `us-east-1`, `prod-cluster-1`; evidence environment ID `env-prod-us-east-1`.
- **Fixture service IDs and roles:**
  - `svc-012-inventory` / `inventory-service` — primary impact.
  - `svc-003-order` / `order-service` — downstream impact.
- **Required application processes:** distinct `inventory-service` consumer process and `order-service`; inventory-service is a distinct process for the Kafka-consumer scenario.
- **Infrastructure, dependencies, mocks, harness actors:** Kafka broker/topic `stock-updates` (infrastructure/dependency), poison-message stimulus/harness actor producing the malformed/null payload at a deterministic offset, local OTel Collector, synthetic deployment/CI event source. **Do not invent a producer role for order-service.** The fixture does not establish order-service as the producer.
- **Existing change/deployment/configuration metadata:**
  - Change `chg-001-deploy-inventory-v150`; type `deployment`; timestamp `2024-01-24T14:30:00Z`; service `svc-012-inventory`; commit `uvw789xyz012`; deployed by `ci-bot`.
  - Evidence `ev-003-deployment-inventory-v150` (`deploy-795`, v1.5.0) and `ev-004-commit-message-handler` (`uvw789xyz012`, `2024-01-23T11:00:00Z`).
- **Original evidence IDs and types:**
  - `ev-001-metric-consumer-lag` — metric; Kafka consumer lag for `inventory-service` on topic `stock-updates` 0→100k.
  - `ev-002-log-npe-crash` — log; NullPointerException "Cannot read field 'sku' from null message payload".
  - `ev-003-deployment-inventory-v150` — deployment; `deploy-795` v1.5.0.
  - `ev-004-commit-message-handler` — commit; `uvw789xyz012`, handler assumes `sku` always present.
  - `ev-005-kafka-message` — verification result; poison message at topic `stock-updates`, partition 3, offset 456789, value null; `2024-01-24T14:55:00Z`.
- **Required harness behavior and observable signals:**
  - Provide a deterministic pipeline with a malformed/poison Kafka message at a stable topic/partition/offset (modeled deterministically) consumed by distinct `inventory-service`.
  - Consumer crashes on null payload, restarts, and encounters the same poison message (modeled crash loop without requiring a real unbounded restart loop); consumer lag grows; order-service is downstream and unable to reserve inventory.
  - Preserve Kafka consumer/poison-message evidence. Reset removes poison message/test offsets, restores consumer health/lag, and returns order/inventory behavior to healthy state.
- **Provenance split:**
  - *Fixture facts:* inventory primary, order downstream, Kafka topic `stock-updates`, partition 3, offset 456789, null payload/poison message, lag 0→100k, crash every 30 s, deployment/commit IDs/times, evidence types (poison message inspection is `verification_result`).
  - *Synthetic observations:* demo consumer-lag metric, crash logs, deterministic poison message/offset inspection result, deployment/commit records.
  - *Harness assumptions:* simulated Kafka broker/topic/partition/offset behavior, bounded crash/restart count, reduced lag/message volume, no real Kafka cluster required if deterministically modeled and labelled.
  - *Supplemental instrumentation:* extra consumer spans/broker metrics beyond fixture catalog; label supplemental.
- **Positive assertions:** poison message with null payload is observable at the deterministic topic/partition/offset; distinct inventory-service consumer crashes on it and models a crash/restart loop; consumer lag increases; crash log identifies null payload/sku access; order-service shows downstream reservation failure; deployment/commit evidence present; reset clears poison message/test state and restores consumer/order health.
- **Negative assertions:** no Kafka broker outage or network-partition claim; inventory is primary, order is downstream (not mislocalized); no producer role is invented for order-service; `ev-005-kafka-message` is not represented as proof of recovery or DLQ handling; no real Kafka cleanup beyond current project; no evaluator-only leakage; no post-cutoff data.
- **Investigation cutoff and temporal constraints:** `start=2024-01-24T15:00:00Z`, `end=2024-01-24T15:45:00Z` (evaluator-only), `investigation_cutoff=2024-01-24T15:10:00Z`. Poison message event 14:55 UTC is within cutoff. All evidence/change times ≤ cutoff.
- **Deterministic reset, timeout, resource bounds, cleanup:** bounded crash/restart loop count and lag simulation; explicit consumer/restart timeouts; deterministic topic/partition/offset setup; reset removes test messages/offsets and restores healthy consumer state; clean up only current project resources; never use global container/broker cleanup.
- **Known limitations / must not invent:** no producer role for order-service; no DLQ/recovery proof from poison-message evidence; do not claim a real Kafka broker if modeled deterministically. Keep order-service downstream distinct from inventory-service primary.

---

## 15. Case coverage summary

| Case | Primary fixture role | Distinct required application processes | External dependency / mock / trigger | Fixture trace evidence? | Local change record? |
|---|---|---|---|---|---|
| INC-001 | `svc-001-payment` payment-service | payment-service, checkout-service | none (payment is app service) | yes (`ev-005`) | yes (`chg-001`, deployment) |
| INC-002 | `svc-003-order` order-service | order-service | inventory timeout external dependency/actor; PostgreSQL infra | yes (`ev-003`) | yes (`chg-001`, deployment) |
| INC-003 | `svc-004-user` user-service | user-service, auth-service | PostgreSQL infra + index-drop migration | no trace evidence | yes (`chg-001`, deployment/migration) |
| INC-004 | `svc-006-product` product-service | product-service | Redis outage/failover; PostgreSQL infra (`svc-007-db-primary` fixture ID) | yes (`ev-004`) | none (`changes: []`) |
| INC-005 | `svc-002-checkout` checkout-service | checkout-service | PayCo mock direct; exclude payment-service | yes (`ev-003`) | none (`changes: []`) |
| INC-006 | `svc-008-gateway` api-gateway | api-gateway, payment-service, checkout-service, order-service | gateway rate limiter/config push | **no** (any trace is supplemental) | yes (`chg-001`, config_change) |
| INC-007 | `svc-009-notification` notification-service | notification-service | bounded OOM/memory limit actor | no trace evidence | yes (`chg-001`, deployment) |
| INC-008 | `svc-010-analytics` analytics-service | analytics-service | bounded CPU/recursion stress actor | yes (`ev-005`) | yes (`chg-001`, deployment) |
| INC-009 | `svc-011-email` email-service | email-service (distinct from notification-service) | queue backend + stuck-job actor | no trace evidence | yes (`chg-001`, deployment) |
| INC-010 | `svc-012-inventory` inventory-service | inventory-service, order-service | Kafka infra + poison-message actor; no order-service producer claim | no trace evidence | yes (`chg-001`, deployment) |

The table is a navigation aid; the per-case sections above are authoritative for IDs, evidence types, assertions, and limitations.
