# NEXUS Phase 1B Initial Logical Relational Contract

- **Status:** Proposed logical contract for P1B-001 and the prerequisite design input for P1B-011. **No database, DDL, ORM model, Alembic migration, or storage code exists.** This document is not a physical schema and does not select a production store.
- **Owners:** Phase 1B application-state prototype (P1B-011) and architecture.
- **Last reviewed:** 2026-12-16.
- **Reconciles with:** [domain model](domain-model.md), [evidence model](evidence-model.md), [data contracts and schema inventory](data-contracts-and-schema-inventory.md), [ADR-0006](../decisions/ADR-0006-telemetry-state-store-criteria.md), [ADR-0010](../decisions/ADR-0010-agent-view-projection.md), [ADR-0012](../decisions/ADR-0012-temporal-cutoff-integrity.md), `src/nexus_benchmarks/agent_view.py`, the [Phase 1B scenario matrix](../development/phase-1b-scenario-matrix.md), `benchmarks/schema/incident-case.schema.json`, and the original `INC-001`–`INC-010` fixtures.
- **Purpose:** Define the minimum logical entities, relationships, keys, constraints, provenance, deletion, timestamp, JSON-boundary, and prototype index semantics needed so P1B-011 can benchmark ADR-0006's application-state transaction, join, and JSON-query criteria with reproducible synthetic data.

## 1. Scope and non-goals

In scope (logical only):

- Incident-to-evidence and incident-to-hypothesis relationships.
- Explicit supporting and contradicting hypothesis/evidence relationships with a same-incident invariant.
- Project, environment, service, and incident-service associations with project-consistency invariants.
- Normalized source references for deployment, commit, configuration, and telemetry evidence without duplicating raw telemetry.
- Stable mapping from fixture external identifiers (`INC-…`, `env-…`, `svc-…`, `ev-…`, `chg-…`, commit SHAs, deployment IDs) to internal surrogate keys.
- Bounded JSON/JSONB metadata boundaries and representative query semantics.
- Candidate prototype indexes and query patterns for P1B-011 measurement.

Out of scope and not implied by this contract:

- SQL DDL, ORM models, Alembic migrations, database containers, application storage code, or new dependencies (P1B-001 prohibits these).
- Production storage selection, operational ingestion, production authorization, durable telemetry storage, or telemetry-store design (ClickHouse prototype is P1B-010).
- Implemented multi-tenancy, organization hierarchy, user identity, SSO, billing, retention implementation, backup/restore, or encryption. `project` is a single local grouping for the synthetic demo/benchmark; no production tenancy is claimed.
- Phase 2 ingestion/correlation APIs, Phase 3 UI, Phase 4 investigation agent, or Phase 7 remediation.
- Storing raw logs, metric samples, trace/span payloads, queue messages, or heap dumps in the application-state relational store.
- Storing fixture evaluator-only material as investigator-visible runtime data. The complete normative exclusion boundary is defined in §2 and ADR-0010; this contract does not redefine or weaken that projection policy.

## 2. Boundaries and source-of-truth treatment

| Data | Authoritative source | Where it lives | This contract stores |
|---|---|---|---|
| Raw telemetry (logs, metrics, traces/spans) | Telemetry store (future; non-durable debug/stdout in Phase 1A; ClickHouse prototype in P1B-010) | Outside relational application state | Reference only: source, source reference, query reference, bounded metadata, optional pointer to raw payload |
| Evidence items linked to an incident | Application state rows pointing to source (evidence model) | Relational store | Evidence reference, provenance, integrity/availability, timestamps, service/environment association, bounded metadata |
| Deployments | External CI/deployment source; synthetic demo records are explicit synthetic observations | Normalized `deployment_record` | Deployment identifiers, service/environment, time, version/commit FK, actor, source reference, bounded metadata |
| Commits | External Git source; synthetic demo records are explicit synthetic observations | Normalized `commit_record` | Commit SHA, service/repository reference, commit time, summary, source reference, bounded metadata |
| Changes (deployment, config_change, feature_flag, dependency_update, infrastructure) | Fixture `changes[]` / demo change source | Normalized `change_record` | Change ID, type, occurred time, service, summary, bounded details, optional commit/deployment FKs |
| Incidents, hypotheses, links, evidence references | Application state | Relational store | Core transactional rows |
| Runbooks, historical incidents, evaluation results, remediation proposals | Future phases / separate stores | Not modeled here beyond optional metadata references | Nothing required by the minimum P1B-011 workload |

**Change vs telemetry rule:** Deployment/commit/configuration changes come from change sources (CI, Git, config push/audit). Telemetry comes from telemetry instrumentation/stores. Evidence rows may reference either or both, but a change record must not be silently created from telemetry and telemetry must not be duplicated into change records. Demo-synthesized deployment/commit/change records must be labelled (`synthetic_observation` / `harness_assumption`) and must not be presented as collected real Git or CI events.

**Benchmark fixture separation and complete evaluator-only boundary (normative):** [ADR-0010](../decisions/ADR-0010-agent-view-projection.md) and `src/nexus_benchmarks/agent_view.py` define the strict allowlist projection for benchmark cases. This contract stores only investigator-visible application state and must not store fixture answer-key material or evaluator-only metadata in investigator-visible tables or JSON.

The complete evaluator-only fixture root fields, per ADR-0010, are:

`title`, `category`, `scenario_type`, `difficulty`, `description`, `ground_truth`, `expected_diagnosis`, `misleading_or_confounding_signals`, `acceptable_alternatives`, `required_checks`, `remediation_guidance`, and `tags`.

Nested evaluator-only fields are:

- `affected_services[].impact`
- `evidence_catalog[].synthetic_fixture_note`
- `incident_window.end`

`must_not_claim` is nested under `expected_diagnosis` and is evaluator-only with it. No evaluator-only root or nested field may become a column, row, or JSON key in investigator-visible application state. If P1B-011 needs fixture metadata for scoring or generation, keep it in an evaluator-only generation/evaluation input outside investigator-visible tables/queries.

The permitted investigator-visible fixture inputs remain the ADR-0010 allowlisted projection: `schema_version`, `case_id`, `environment`, `incident_window.start` and `investigation_cutoff`, `initial_symptoms`, `affected_services` limited to `service_id` and `service_name`, `evidence_catalog` without `synthetic_fixture_note`, and `changes` limited to their allowlisted fields. This contract does not add a new projection policy; changes to the boundary require an ADR update.

## 3. Identifier strategy

- **Distinct internal versus external names:** Internal surrogate primary keys and external fixture identities use different column names. Fixture identifiers are preserved verbatim in the external identity columns and mapped to internal keys where joins use surrogates:
  - `project`: internal PK `project_id`; readable stable key `project_key` (for example `nexus-phase1b-demo`). There is no fixture project slug.
  - `environment`: internal PK `environment_pk`; external fixture identity `external_environment_id` (for example `env-prod-us-east-1`).
  - `service`: internal PK `service_pk`; external fixture identity `external_service_id` (for example `svc-001-payment`). The separate demo component/application name (for example `payment-service`) is a component attribute (`name`) and is not interchangeable with the fixture service ID.
  - `incident`: internal PK `incident_id`; external fixture identity `case_id` (for example `INC-001`), unique per project.
  - `evidence_reference`: internal PK `evidence_row_id`; external fixture identity `evidence_id` (for example `ev-001-metric-error-rate`), unique within an incident/case, not assumed globally unique.
  - `hypothesis`: internal PK `hypothesis_id`; optional external reference `external_hypothesis_ref`, unique per incident when imported.
  - `change_record`: internal PK `change_record_id`; external fixture identity `change_id` (for example `chg-001-deploy-payment-v231`).
  - `commit_record`: internal PK `commit_record_id`; external source identity `commit_sha` (for example `abc123def456`).
  - `deployment_record`: internal PK `deployment_record_id`; external source identity `external_deployment_id` (for example `deploy-789`).
  - `configuration_record`: internal PK `configuration_record_id`; external source reference preserved in `source_reference`.
  - `hypothesis_evidence_link`: internal PK `hypothesis_evidence_link_id`.
  - `incident_service`, `incident_change`, and `service_dependency` have internal surrogate PK candidates `incident_service_id`, `incident_change_id`, and `service_dependency_id`.

- **Stable external identifiers are preserved as first-class keys for lookups and joins:**
  - `case_id`: fixture stable ID (for example `INC-001`), globally stable per benchmark but unique per project in the logical model.
  - `external_environment_id`, `external_service_id`, `evidence_id`, `change_id`, `external_deployment_id`, and `commit_sha` are the fixture/source identity strings.
  - `evidence_id`: unique **within an incident/case**. Fixtures may reuse readable evidence IDs across cases, so uniqueness is `(incident_id, evidence_id)`.
  - `change_id`: stable external fixture change identity **within a project**, namespaced by `source_system` so external providers may reuse native change IDs without collision. The uniqueness rule is `(project_id, source_system, change_id)`. The current 22-fixture corpus has no duplicate `change_id` values, but the contract does not rely on accidental corpus-wide uniqueness. A future fixture generator must preserve this identity rule and reject accidental collisions within the same `(project_id, source_system, change_id)` key.
  - `commit_sha`, `external_deployment_id`, and configuration source references are external source identifiers preserved verbatim.

- **Internal surrogate keys:** Each entity may use an internal implementation key (numeric `bigint` or UUID) as primary key for physical efficiency. Every mapping must preserve the external identifier via a unique constraint and be resolvable by external ID queries. P1B-001 does not mandate numeric versus UUID keys; this remains an explicit P1B-011 choice.

- **No invention:** Do not generate a `service_pk` or `external_service_id` for a fixture dependency that has none (for example INC-002 inventory timeout). Represent external dependencies via nullable `target_service_pk` and non-null `external_target_ref` on `service_dependency`, or via nullable evidence associations, not by fabricating a service row.

## 4. Logical entities

The attributes below are logical types. Timestamps are timezone-aware instants (`timestamptz`/UTC-normalized instant); JSON means the bounded JSON profile defined in §7. Enumerations are logical value sets; physical enum/check constraints are P1B-011 implementation decisions. Statements about unique keys, composite keys, and foreign keys are **logical constraint requirements for P1B-011, not DDL**.

### 4.1 `project`

- **Purpose/ownership:** Grouping root for one demo/benchmark project; owned by application-state prototype. Not multi-tenancy.
- **Keys/external IDs:** `project_id` (PK, surrogate candidate); `project_key` (unique stable readable key, for example `nexus-phase1b-demo`).
- **Attributes:**
  - Required: `project_key` (text, non-null, unique), `name` (text, non-null), `created_at` (timestamptz, non-null).
  - Optional: `description` (text, nullable), `metadata` (bounded JSON per §7, nullable).
- **Relationships/cardinality:** 1—* `environment`, 1—* `service`, 1—* `incident`, 1—* `change_record`, 1—* `commit_record`, 1—* `deployment_record`, 1—* `service_dependency` (via project key), 1—* `configuration_record` (if introduced).
- **Uniqueness:** `project_key` unique.
- **Nullability/deletion:** Restrict deletion while any child row exists; deletion semantics for durable retention are out of scope.
- **Timestamps/provenance:** `created_at` is application-state collection/creation time, not event time.

### 4.2 `environment`

- **Purpose/ownership:** Represents the fixture/application environment (production/staging/development) and region/cluster context.
- **Keys/external IDs:** `environment_pk` (PK candidate); `external_environment_id` (fixture slug such as `env-prod-us-east-1`).
- **Attributes:**
  - Required: `environment_pk`, `project_id` (FK → `project`), `external_environment_id` (text, non-null), `name` (enum: `production`, `staging`, `development`), `created_at` (timestamptz).
  - Optional: `region` (text, nullable), `cluster` (text, nullable), `metadata` (bounded JSON per §7, nullable).
- **Relationships/cardinality:** *—1 `project`; 1—* incidents, deployments, evidence references, change records, configuration records.
- **Uniqueness:** unique `(project_id, environment_pk)`; unique `(project_id, external_environment_id)`.
- **Nullability/deletion:** `region`/`cluster` optional; restrict deletion while referenced by an incident, evidence, change, deployment, or configuration row.
- **Timestamps/provenance:** Environment row creation time; fixture `environment.name/region/cluster` are case metadata, not event times.

### 4.3 `service`

- **Purpose/ownership:** Registry of stable service/component identities referenced by incidents, evidence, changes, commits, deployments, configuration, and dependencies.
- **Keys/external IDs:** `service_pk` (PK); `external_service_id` (fixture slug such as `svc-001-payment`).
- **Attributes:**
  - Required: `service_pk`, `project_id` (FK → `project`), `external_service_id` (text, non-null), `name` (text, non-null; for example `payment-service`), `component_class` (enum: `application`, `infrastructure`, `external_dependency`, `mock`, `harness`; default `application`; allows preserving fixture IDs such as `svc-007-db-primary` without misclassifying them as application services), `created_at` (timestamptz).
  - Optional: `description` (text), `owner_team` (text), `repository_url` (text), `service_tier` (enum: `critical`, `high`, `standard`, `low`), `metadata` (bounded JSON per §7).
- **Relationships/cardinality:** *—1 project; 1—* `incident_service`; 1—* `evidence_reference` (nullable association); 1—* `change_record`; 1—* `deployment_record`; 1—* `commit_record` (optional); 1—* `configuration_record` (optional); participates in `service_dependency` as source/target.
- **Uniqueness:** unique `(project_id, service_pk)`; unique `(project_id, external_service_id)`; additional uniqueness on `(project_id, name)` is a prototype candidate if names are stable.
- **Nullability/deletion:** Optional descriptive fields nullable. Restrict deletion while referenced by incident, evidence, change, commit, deployment, dependency, or configuration rows; no `ON DELETE SET NULL` dependency cleanup is required for the prototype.
- **Timestamp/provenance:** Registration time `created_at`; fixture service IDs remain unchanged. Mapping between fixture service IDs and the eleven demo application processes is documented in the [scenario matrix](../development/phase-1b-scenario-matrix.md) and must not be encoded by renaming fixture IDs.

### 4.4 `service_dependency` (candidate logical entity)

- **Purpose/ownership:** Represents declared dependency edges for topology and incident→service→dependency joins, including external dependencies that are not application services or fixtures with no service row (for example INC-002 inventory timeout, INC-004 Redis, INC-005 PayCo).
- **Keys/external IDs:** `service_dependency_id` (PK); optional external dependency reference (`external_target_ref`, for example `payco-api`, `redis`, `inventory-service` external actor). For external targets with no fixture service row, `target_service_pk` is null and `external_target_ref` identifies the dependency.
- **Attributes:**
  - Required: `service_dependency_id`, `project_id` (FK → `project`, non-null), `source_service_pk` (FK → `service` within the same project, non-null), `dependency_type` (enum: `http`, `grpc`, `message_queue`, `database`, `cache`, `external_api`), `created_at`.
  - Conditional: at least one of `target_service_pk` (FK → `service` within the same project, nullable) or `external_target_ref` (text, nullable) must be non-null; both may be set when a service row exists and an external reference is useful.
  - Optional: `criticality` (enum: `required`, `optional`, `fallback`), `slo_ref` (text), `metadata` (bounded JSON per §7).
- **Relationships/cardinality:** *—1 `project`; *—1 `service` source; 0..1—* `service` target.
- **Uniqueness:** deterministic duplicate handling for nullable target identities is required:
  - internal target: unique `(project_id, source_service_pk, dependency_type, target_service_pk)` where `target_service_pk IS NOT NULL` (partial unique index candidate);
  - external-only target: unique `(project_id, source_service_pk, dependency_type, external_target_ref)` where `target_service_pk IS NULL AND external_target_ref IS NOT NULL` (partial unique index candidate).
  - `external_target_ref` is normalized before insertion (trim surrounding whitespace, ASCII case-folding to lowercase, reject empty strings). When both target columns are set, the internal-target identity governs duplicate detection and `external_target_ref` is descriptive metadata. P1B-011 may instead use a non-null canonical `target_identity_key` with the equivalent uniqueness rule, but must document and test the chosen strategy. Tests must verify duplicate rejection for both internal and external targets and for the both-set case.
- **Nullability/deletion:** `target_service_pk` nullable only for external dependencies; restrict deletion of referenced source/target services; no cascade of fixture identities.
- **Timestamp/provenance:** `created_at`; dependency topology is planning/configuration metadata, not telemetry.

### 4.5 `incident`

- **Purpose/ownership:** Investigation incident aggregate for one benchmark case/demo run; owned by application-state store.
- **Keys/external IDs:** `incident_id` (PK); `case_id` (stable fixture external identifier, for example `INC-001`).
- **Attributes:**
  - Required: `incident_id`, `project_id` (FK → `project`), `environment_pk` (FK → `environment` within the same project), `case_id` (text, non-null), `started_at` (timestamptz, fixture incident window start, non-null), `investigation_cutoff_at` (timestamptz, UTC instant, non-null), `created_at` (timestamptz, non-null).
  - Optional/bounded: `status` (logical lifecycle enum from domain model, nullable/pending until lifecycle is implemented; P1B-001 does not require lifecycle behavior), `severity`, `metadata` (bounded JSON per §7).
- **Evaluator-only exclusion:** The complete evaluator-only boundary is defined in §2 and ADR-0010. In particular, `incident_window.end` / resolution time is evaluator-only in fixtures and must not be stored as an investigator-visible incident attribute. Fixture `title`, `category`, `description`, `scenario_type`, `ground_truth`, `expected_diagnosis`, `misleading_or_confounding_signals`, `acceptable_alternatives`, `required_checks`, `remediation_guidance`, `difficulty`, and `tags` are not stored as investigator-visible incident attributes.
- **Relationships/cardinality:** *—1 project; *—1 environment; 1—* `incident_service`; 1—* `evidence_reference`; 1—* `hypothesis`; *—* `change_record` via `incident_change`.
- **Uniqueness:** unique `(project_id, incident_id)`; unique `(project_id, case_id)`.
- **Nullability/deletion:** Core time fields non-null. Deleting an incident requires explicit transaction-controlled deletion of its owned children in dependency order (`hypothesis_evidence_link`, `hypothesis`, `incident_change`, `incident_service`, `evidence_reference`); a bare parent delete while children exist is restricted. No soft-delete requirement is claimed.
- **Timestamps/provenance:** `started_at` = fixture incident window start; `investigation_cutoff_at` = fixture cutoff. Compare instants in UTC, not timestamp strings. `created_at` is collection/creation time.

### 4.6 `incident_service`

- **Purpose/ownership:** Many-to-many association of an incident to affected fixture services; preserves agent-visible service identity without leaking localization answers.
- **Keys/external IDs:** internal surrogate PK candidate `incident_service_id`; unique `(incident_id, service_pk)`.
- **Attributes:**
  - Required: `incident_service_id`, `project_id` (FK → `project`, non-null), `incident_id` (FK → `incident` within the same project), `service_pk` (FK → `service` within the same project), `created_at`.
  - Optional/restricted: fixture `affected_services[].impact` (`primary`/`secondary`/`downstream`/`upstream`) is **evaluator-only** per ADR-0010 and must not be exposed in investigator-visible evidence. If needed for benchmark scoring, store it in a separate evaluator-only field/table, not in investigator-visible `incident_service` queries. A non-leaking association row (`incident` ↔ `service`) is enough for P1B-011 joins.
- **Relationships/cardinality:** *—1 incident; *—1 service. An incident has ≥1 associated service in fixtures; service can appear in many incidents.
- **Uniqueness:** unique `(incident_id, service_pk)`.
- **Nullability/deletion:** All core FKs/`project_id` non-null. Restrict service deletion while associated; incident deletion uses explicit transaction-controlled cleanup only.
- **Timestamp/provenance:** Association collection time `created_at`; fixture service IDs resolve through `service.external_service_id` to `service_pk`.

### 4.7 `evidence_reference`

- **Purpose/ownership:** Incident-scoped evidence item reference pointing to a retrievable source without storing raw telemetry payloads.
- **Keys/external IDs:** `evidence_row_id` (PK candidate); `evidence_id` (fixture external ID, for example `ev-001-metric-error-rate`).
- **Attributes:**
  - Required: `evidence_row_id`, `project_id` (FK → `project`, non-null), `incident_id` (FK → `incident` within the same project), `evidence_id` (text, non-null), `evidence_type` (enum: `metric`, `log`, `trace`, `deployment`, `commit`, `runbook`, `historical_incident`, `configuration`, `dependency_status`, `baseline`, `verification_result`), `source` (enum: `telemetry_storage`, `application_state`, `git_provider`, `ci_system`, `runbook_store`, `manual`), `source_reference` (text, non-null; external query/trace/commit/deployment/config reference), `event_time` (timestamptz, non-null), `collection_time` (timestamptz, non-null), `summary` (text, non-null), `data_provenance` (enum: `direct_observation`, `derived_calculation`, `model_inference`, `manual_entry`, `verification_result`), `integrity_status` (enum: `verified`, `unverified`, `corrupted`, `partial`), `availability_status` (enum: `available`, `partial`, `missing`, `access_denied`), `origin_class` (enum: `fixture_fact`, `synthetic_observation`, `harness_assumption`, `supplemental_instrumentation`; keeps the four provenance categories distinct), `created_at` (timestamptz).
  - Optional: `query_reference` (text, how to reproduce retrieval), `time_window_start_at` (timestamptz), `time_window_end_at` (timestamptz), `service_pk` (FK → `service` within the same project, **nullable**), `environment_pk` (FK → `environment` within the same project, **nullable**), `raw_data_ref` (text pointer to blob/telemetry payload, nullable), `metadata` (bounded JSON per §7, nullable).
- **Relationships/cardinality:** *—1 incident; 0..1—* service (nullable association); 0..1—* environment; 1—* `hypothesis_evidence_link`; may be referenced by discovery joins with change/deployment/commit/source records through external `source_reference` text (not a relational FK and not duplicated payloads).
- **Uniqueness:** unique `(incident_id, evidence_id)` (fixture evidence IDs are case-scoped); unique `(incident_id, evidence_row_id)` as the composite FK target for `hypothesis_evidence_link`.
- **Nullability/deletion:** `service_pk` and `environment_pk` nullable so missing service association remains representable (including external/dependency evidence; the fixture schema requires a service ID in current cases, but the logical model must not force a fabricated local service association for future/external evidence). Non-null `service_pk`/`environment_pk` values must belong to the incident's project; null values skip the optional composite FK check rather than bypassing project checks for non-null values. `time_window_start_at` and `time_window_end_at` must be both null or both set and ordered (`start <= end`). Deleting evidence is restricted while hypothesis evidence links exist; explicit transaction cleanup must remove dependent links first. Incident deletion removes owned evidence in the controlled cleanup order in §4.5.
- **Timestamp/provenance:** `event_time` (when observation occurred), `collection_time` (when evidence was retrieved/recorded), and optional aggregate `time_window_start_at`/`time_window_end_at` are distinct columns and must not be collapsed. Preserve original offsets in source metadata if needed, but comparisons use UTC instants. `cutoff` rule: all four time fields must be ≤ incident `investigation_cutoff_at` for investigator-visible evidence; future records are rejected/flagged, not silently filtered. Do not duplicate raw logs/metrics/traces; store `source_reference`/`raw_data_ref`/bounded `metadata` only. `source_reference` is an external text reference resolved through the documented `source` namespace (for example `telemetry_storage` query ID, `git_provider` commit reference, `ci_system` deployment reference), not a relational FK.

### 4.8 `hypothesis`

- **Purpose/ownership:** Falsifiable explanation proposed for an incident (human or agent); supports structured investigation and supporting/contradicting evidence relationships.
- **Keys/external IDs:** `hypothesis_id` (PK candidate); optional `external_hypothesis_ref` (text, unique per incident if imported).
- **Attributes:**
  - Required: `hypothesis_id`, `project_id` (FK → `project`, non-null), `incident_id` (FK → `incident` within the same project), `title` (text), `description` (text), `proposed_by` (enum: `human`, `agent`), `proposed_by_ref` (text; no production identity system implied), `status` (enum: `proposed`, `investigating`, `supported`, `contradicted`, `rejected`, `confirmed`), `created_at` (timestamptz).
  - Optional: `confidence` (numeric, check 0.0–1.0; confidence is not automatically 1.0), `updated_at` (timestamptz), `metadata` (bounded JSON per §7). Causal chains are not stored as unbounded JSON in the prototype; if causal links require evidence relationships, model them relationally or defer to Phase 2 per §10.
- **Relationships/cardinality:** *—1 incident; 1—* `hypothesis_evidence_link`.
- **Uniqueness:** PK `hypothesis_id`; unique `(incident_id, hypothesis_id)` as the composite FK target for `hypothesis_evidence_link`; optional unique `(incident_id, external_hypothesis_ref)`.
- **Nullability/deletion:** `confidence`/`updated_at` optional. Deleting a hypothesis is restricted while links exist; explicit transaction cleanup must remove its `hypothesis_evidence_link` rows first. Evidence deletion is restricted while linked.
- **Timestamp/provenance:** `created_at`/`updated_at` are application-state times; `proposed_by` distinguishes human/agent. No user-account system is claimed.

### 4.9 `hypothesis_evidence_link`

- **Purpose/ownership:** Explicit many-to-many relationship between a hypothesis and an evidence reference, with an explicit support/contradiction relation. Supporting versus contradicting evidence is a relationship, not a text convention. **Same-incident invariant:** a hypothesis belonging to incident A must never reference evidence belonging to incident B; only links whose hypothesis, evidence, and link row share one `incident_id` (and therefore one project) are valid.
- **Keys/external IDs:** `hypothesis_evidence_link_id` (PK candidate).
- **Attributes:**
  - Required: `hypothesis_evidence_link_id`, `project_id` (FK → `project`, non-null), `incident_id` (FK → `incident` within the same project, non-null), `hypothesis_id` (FK to hypothesis within the same incident), `evidence_row_id` (FK to evidence_reference within the same incident), `relation` (enum: `supports`, `contradicts`), `created_at`.
  - Optional: `rationale` (text, bounded explanation), `confidence` (numeric 0.0–1.0 optional), `metadata` (bounded JSON per §7).
- **Relationships/cardinality:** *—1 hypothesis; *—1 evidence_reference; evidence can support one hypothesis and contradict another; same hypothesis/evidence pair can be recorded with both relations only if explicitly justified (unique includes relation), otherwise prefer one per pair.
- **Relationships/constraints:** Required logical composite keys and foreign keys:
  - `hypothesis` must provide unique `(incident_id, hypothesis_id)`;
  - `evidence_reference` must provide unique `(incident_id, evidence_row_id)`;
  - `hypothesis_evidence_link` must have composite FK `(incident_id, hypothesis_id)` referencing `hypothesis(incident_id, hypothesis_id)`;
  - `hypothesis_evidence_link` must have composite FK `(incident_id, evidence_row_id)` referencing `evidence_reference(incident_id, evidence_row_id)`;
  - `hypothesis_evidence_link` must also have FK `(project_id, incident_id)` referencing `incident(project_id, incident_id)`, and its hypothesis/evidence parents must each be project-consistent through their own `(project_id, incident_id)` FK, so all three rows share one incident and one project.
- **Uniqueness:** unique `(incident_id, hypothesis_id, evidence_row_id, relation)`.
- **Nullability/deletion:** All core FKs and `project_id`/`incident_id` are non-null. Deleting a hypothesis or evidence reference is restricted while links exist; explicit transaction cleanup removes links before deleting a parent. Deleting an incident follows the controlled cleanup order in §4.5.
- **Timestamp/provenance:** `created_at` is association creation time; `relation` is explicitly `supports` or `contradicts`, and `relation`/`rationale` are explicit application-state judgments, never inferred from evidence type.

### 4.10 `change_record`

- **Purpose/ownership:** Normalized change event record (deployment, config change, feature flag, dependency update, infrastructure) representing fixture `changes[]`/demo change timeline; source reference for trigger-change joins.
- **Keys/external IDs:** `change_record_id` (PK candidate); `change_id` (external fixture ID, for example `chg-001-config-rate-limit`), namespaced by `source_system` within a project.
- **Attributes:**
  - Required: `change_record_id`, `project_id` (FK → `project`, non-null), `environment_pk` (FK → `environment` within the same project; nullable only if the source is not environment-scoped), `change_id` (text, non-null), `change_type` (enum: `deployment`, `config_change`, `feature_flag`, `dependency_update`, `infrastructure`), `occurred_at` (timestamptz, non-null), `summary` (text, non-null), `source_system` (enum/logical source: `ci_system`, `git_provider`, `application_state`, `manual`, `synthetic_harness`), `source_reference` (text, non-null; external source reference in the `source_system` namespace), `created_at`.
  - Optional: `service_pk` (FK → `service` within the same project, nullable only if fixture/source lacks a local service association), `commit_record_id` (FK → `commit_record` within the same project, nullable), `deployment_record_id` (FK → `deployment_record` within the same project, nullable), `deployed_by` (text nullable), `details` (bounded JSON per §7, nullable; for example `previous_value`/`new_value`), `origin_class` (the four provenance categories), `metadata` (bounded JSON per §7).
  - Commit and deployment relationships are **true relational FKs** via `commit_record_id` and `deployment_record_id`, not interchangeable external-reference fields. Fixture `changes[].commit_sha` is resolved to `commit_record.commit_sha` during generation and stored as `commit_record_id`; raw external source pointers remain only in `source_reference`.
- **Relationships/cardinality:** *—1 project; 0..1—* environment; 0..1—* service; *—* incident via `incident_change`; 0..1—* commit_record; 0..1—* deployment_record.
- **Uniqueness:** unique `(project_id, source_system, change_id)`. `change_id` remains a stable external identity within its project and source namespace; `incident_change` permits one shared change to relate to multiple incidents without duplicating the change row.
- **Nullability/deletion:** Service/environment/commit/deployment nullable where external/system-initiated records lack a local association; `details` bounded optional per §7. Restrict deletion while `incident_change` rows or other records reference the change; historical identities are immutable for the prototype. Incident deletion does not delete shared `change_record` rows.
- **Timestamp/provenance:** `occurred_at` is event time of the change; distinct from commit time, deployment time, and evidence collection time. Source-of-truth remains external CI/Git/config source; synthetic demo change rows are labelled as synthetic observations. Do not silently conflate changes with telemetry.

### 4.11 `incident_change`

- **Purpose/ownership:** Explicit association between an incident and candidate/related change records; supports join-heavy incident→service→change queries without assuming causality.
- **Keys/external IDs:** `incident_change_id` (PK candidate) or composite.
- **Attributes:**
  - Required: `incident_change_id`, `project_id` (FK → `project`, non-null), `incident_id` (FK → `incident` within the same project), `change_record_id` (FK → `change_record` within the same project), `created_at`.
  - Optional: `relation` (enum: `candidate` as the sole investigator-visible value; evaluator-only trigger/unrelated designations from ground truth must be stored outside investigator-visible tables, not in this column), `metadata` (bounded JSON per §7).
- **Relationships/cardinality:** *—* incident and change_record; unique `(incident_id, change_record_id)`. A shared change may be related to multiple incidents.
- **Nullability/deletion:** FKs and `project_id` non-null. Restrict deletion of an incident while associations exist unless removed in the controlled transaction cleanup in §4.5; restrict change deletion while associations exist.
- **Timestamp/provenance:** Association time `created_at`; association does not establish causation. Respect incident cutoff when projecting change candidates (change `occurred_at` ≤ cutoff).

### 4.12 `commit_record`

- **Purpose/ownership:** Normalized source reference for Git commits (fixture evidence `evidence_type=commit` / `changes[].commit_sha`), distinct from changes and telemetry.
- **Keys/external IDs:** `commit_record_id` (PK candidate); `commit_sha` (external source identifier, for example `abc123def456`).
- **Attributes:**
  - Required: `commit_record_id`, `project_id` (FK → `project`, non-null), `commit_sha` (text, non-null), `source_system` (logical `git_provider` / `synthetic_harness`), `source_reference` (text, non-null; external Git/source pointer, not a relational FK), `created_at`.
  - Optional: `service_pk` (FK → `service` within the same project, nullable if a commit spans/does not map to one service), `repository_ref` (text; fixture summaries reference repository names such as `payment-service`), `committed_at` (timestamptz, nullable; fixture commit event time), `summary` (text), `origin_class`, `metadata` (bounded JSON per §7). Commits are environment-agnostic in this contract and have no environment association.
- **Relationships/cardinality:** *—1 project; 0..1—* service; referenced by `change_record.commit_record_id` and `deployment_record.commit_record_id` as a true relational FK; referenced by `evidence_reference.source_reference` only as an external text source reference.
- **Uniqueness:** unique `(project_id, commit_record_id)` as composite FK target; unique `(project_id, commit_sha)`.
- **Nullability/deletion:** `committed_at` nullable where unknown; `service_pk` nullable to represent a missing association. Restrict deletion while referenced by changes/deployments; historical commits are immutable/append-only for the prototype.
- **Timestamp/provenance:** `committed_at` is commit authoring/commit time from Git/source, distinct from `created_at` (when synthetic/collected record was materialized). Source-of-truth is external Git; demo values are synthetic observations. Do not derive deployment time from commit time.

### 4.13 `deployment_record`

- **Purpose/ownership:** Normalized source reference for deployments (fixture `deployment` evidence and `changes[]` deployments), distinct from commits and telemetry.
- **Keys/external IDs:** `deployment_record_id` (PK candidate); `external_deployment_id` (for example `deploy-789`).
- **Attributes:**
  - Required: `deployment_record_id`, `project_id` (FK → `project`, non-null), `environment_pk` (FK → `environment` within the same project, nullable only for environment-agnostic source), `external_deployment_id` (text, non-null), `source_system` (`ci_system`/`synthetic_harness`), `source_reference` (text, non-null; external CI/deployment source pointer, not a relational FK), `created_at`.
  - Optional: `service_pk` (FK → `service` within the same project, nullable to preserve missing association), `deployed_at` (timestamptz, nullable only when source timestamp is unknown; required in current fixture deployments), `version` (text), `commit_record_id` (FK → `commit_record` within the same project, nullable), `deployed_by` (text), `status` (enum: `success`, `failed`, `rolled_back`, nullable), `origin_class`, `metadata` (bounded JSON per §7).
  - The deployment-to-commit relationship is a **true relational FK** via `commit_record_id`; `source_reference` is an external text pointer in the documented source namespace.
- **Relationships/cardinality:** *—1 project; 0..1—* environment/service; 0..1—* commit_record.
- **Uniqueness:** unique `(project_id, deployment_record_id)` as composite FK target; unique `(project_id, external_deployment_id)`.
- **Nullability/deletion:** `service_pk`/`commit_record_id`/`version`/`deployed_at` optional as above; restrict deletion while referenced; deployment records are historical change provenance and immutable/append-only for the prototype.
- **Timestamp/provenance:** `deployed_at` is deployment event time; distinct from commit time and evidence collection time. Source-of-truth is CI/deployment provider; synthetic demo deployment rows are labelled observations, not real provider events.

### 4.14 `configuration_record` (optional candidate)

- **Purpose/ownership:** Normalized source reference for configuration values/change snapshots where configuration evidence must be queried beyond generic evidence metadata. Minimum alternative: store configuration evidence as `evidence_reference` rows with `evidence_type=configuration`, `source_reference`/`query_reference`, and bounded `metadata`; no separate table is required for P1B-011.
- **Keys/external IDs (if introduced):** `configuration_record_id` (PK); external reference (for example `config:product-service.cache.ttl=300` or source reference `GET /api/v1/config/product-service`) preserved in `source_reference`.
- **Attributes (if introduced):**
  - Required: `configuration_record_id`, `project_id` (FK → `project`, non-null), `service_pk` (FK → `service` within the same project, nullable), `environment_pk` (FK → `environment` within the same project, nullable), `config_key` (text, non-null), `source_reference` (text, non-null; external text reference in config source namespace), `observed_at` (timestamptz, non-null whenever snapshot history is stored), `configuration_identity_key` (text, non-null canonical identity), `created_at`.
  - Optional: `config_value` (text or scalar bounded JSON per §7 only; never unbounded secret or raw payload), `is_change` (boolean), `previous_value`/`new_value` (text or scalar bounded JSON per §7), `origin_class`, `metadata` (bounded JSON per §7).
- **Relationships/cardinality:** *—1 service/environment optionally; configuration changes may also be represented in `change_record` with `change_type=config_change`.
- **Uniqueness:** deterministic duplicate handling with nullable service/environment is required. `configuration_identity_key` is a non-null canonical serialization of `(service identity: service_pk when present or literal '<no-service>' sentinel; environment identity: environment_pk when present or literal '<environment-agnostic>' sentinel; config_key; observed_at normalized to UTC)`; unique `(project_id, configuration_identity_key)`. P1B-011 may instead use a database `NULLS NOT DISTINCT` unique constraint on `(project_id, service_pk, environment_pk, config_key, observed_at)` or equivalent partial unique indexes for each null combination, but must document and test duplicate rejection for null and non-null service/environment cases.
- **Nullability/deletion:** `service_pk`/`environment_pk` nullable for missing associations; config change values bounded per §7; restrict deletion if referenced.
- **Timestamp/provenance:** `observed_at` is config observation/change time; distinct from collection time. Source-of-truth is config store/audit log; demo values are synthetic observations.

## 5. Relationships, cardinality, and integrity constraints

```text
project 1 ──< environment
project 1 ──< service
project 1 ──< incident
project 1 ──< change_record
project 1 ──< commit_record
project 1 ──< deployment_record
project 1 ──< service_dependency

service 1 ──< service_dependency >── 0..1 service (or external_target_ref)

environment 1 ──< incident
incident 1 ──< incident_service >── 1 service
incident 1 ──< evidence_reference
incident 1 ──< hypothesis
incident 1 ──< incident_change >── 1 change_record
change_record 0..1 ── 0..1 commit_record (commit_record_id FK)
change_record 0..1 ── 0..1 deployment_record (deployment_record_id FK)
change_record 0..1 ── 0..1 service
deployment_record 0..1 ── 0..1 service/environment
deployment_record 0..1 ── 0..1 commit_record (commit_record_id FK)
commit_record 0..1 ── 0..1 service (environment-agnostic)
evidence_reference 0..1 ── 0..1 service (nullable association)
evidence_reference 0..1 ── 0..1 environment (nullable association)
hypothesis 1 ──< hypothesis_evidence_link >── 1 evidence_reference
  link.relation ∈ {supports, contradicts}
```

### Required composite keys and foreign keys (logical requirements for P1B-011, not DDL)

- `environment`: unique `(project_id, environment_pk)`; unique `(project_id, external_environment_id)`.
- `service`: unique `(project_id, service_pk)`; unique `(project_id, external_service_id)`.
- `incident`: unique `(project_id, incident_id)`; unique `(project_id, case_id)`; FK `(project_id, environment_pk)` → `environment(project_id, environment_pk)`.
- `incident_service`: non-null `project_id`; FKs `(project_id, incident_id)` → `incident(project_id, incident_id)` and `(project_id, service_pk)` → `service(project_id, service_pk)`; unique `(incident_id, service_pk)`.
- `evidence_reference`: non-null `project_id`; FK `(project_id, incident_id)` → `incident(project_id, incident_id)`; optional FKs `(project_id, service_pk)` → `service(project_id, service_pk)` and `(project_id, environment_pk)` → `environment(project_id, environment_pk)` that enforce the composite key when the nullable association is non-null and skip the check when it is null; unique `(incident_id, evidence_id)`; unique `(incident_id, evidence_row_id)`.
- `hypothesis`: non-null `project_id`; FK `(project_id, incident_id)` → `incident(project_id, incident_id)`; unique `(incident_id, hypothesis_id)`.
- `hypothesis_evidence_link`: non-null `project_id` and `incident_id`; FK `(project_id, incident_id)` → `incident(project_id, incident_id)`; composite FK `(incident_id, hypothesis_id)` → `hypothesis(incident_id, hypothesis_id)`; composite FK `(incident_id, evidence_row_id)` → `evidence_reference(incident_id, evidence_row_id)`; unique `(incident_id, hypothesis_id, evidence_row_id, relation)`. The same-incident invariant is therefore enforced by keys/FKs, not only by application checks.
- `change_record`: non-null `project_id`; optional FKs `(project_id, environment_pk)` → `environment(project_id, environment_pk)`, `(project_id, service_pk)` → `service(project_id, service_pk)`, `(project_id, commit_record_id)` → `commit_record(project_id, commit_record_id)`, and `(project_id, deployment_record_id)` → `deployment_record(project_id, deployment_record_id)`; unique `(project_id, source_system, change_id)`.
- `incident_change`: non-null `project_id`; FKs `(project_id, incident_id)` → `incident(project_id, incident_id)` and `(project_id, change_record_id)` → `change_record(project_id, change_record_id)`; unique `(incident_id, change_record_id)`.
- `commit_record`: non-null `project_id`; optional FK `(project_id, service_pk)` → `service(project_id, service_pk)`; unique `(project_id, commit_record_id)`; unique `(project_id, commit_sha)`.
- `deployment_record`: non-null `project_id`; optional FKs `(project_id, environment_pk)` → `environment(project_id, environment_pk)`, `(project_id, service_pk)` → `service(project_id, service_pk)`, and `(project_id, commit_record_id)` → `commit_record(project_id, commit_record_id)`; unique `(project_id, deployment_record_id)`; unique `(project_id, external_deployment_id)`.
- `service_dependency`: non-null `project_id`; FKs `(project_id, source_service_pk)` → `service(project_id, service_pk)` and optional `(project_id, target_service_pk)` → `service(project_id, service_pk)`; uniqueness follows the partial/canonical strategy in §4.4.
- `configuration_record`: non-null `project_id`; optional FKs `(project_id, service_pk)` → `service(project_id, service_pk)` and `(project_id, environment_pk)` → `environment(project_id, environment_pk)`; uniqueness follows the canonical-identity or equivalent strategy in §4.14.

Every `project_id` column listed above also has a foreign key to `project(project_id)`. Project-consistency invariant: every non-null project-scoped association above must resolve to rows with the same `project_id`; nullable optional associations may be absent, but a non-null association pointing to another project is rejected by the composite FK/unique constraint. P1B-011 must verify both positive same-project cases and negative cross-project rejection cases; application-layer validation is not a substitute for the database invariant.

Key invariants:

- Internal PK/surrogate names and external fixture/source names are distinct: `environment_pk`/`external_environment_id`, `service_pk`/`external_service_id`, `incident_id`/`case_id`, `evidence_row_id`/`evidence_id`, `change_record_id`/`change_id`, `deployment_record_id`/`external_deployment_id`, and `commit_record_id`/`commit_sha`.
- Evidence IDs are unique within an incident: `(incident_id, evidence_id)`. Change IDs are unique within a project and source namespace: `(project_id, source_system, change_id)`.
- Supporting and contradicting relationships are explicit rows in `hypothesis_evidence_link`; a hypothesis may have zero or more links; the relation is required (`supports` or `contradicts`) and never encoded only in free text. A link must share one `incident_id` and one `project_id` across its hypothesis and evidence rows.
- A service association may be absent (`evidence_reference.service_pk` nullable; `service_dependency.target_service_pk` nullable with `external_target_ref`), representing fixtures/external dependencies without a local service row.
- One incident may relate to zero or more changes; one change may relate to multiple incidents via `incident_change`; association is candidate/temporal, not automatically causal.
- Every evidence row references an incident and project; raw telemetry is referenced, not stored.

## 6. Timestamp, cutoff, and provenance semantics

- **Types:** All time attributes are timezone-aware instants. The prototype must use a timezone-aware column (for example `timestamptz`) or normalize to UTC instants at the application boundary; never compare timestamp strings lexically. Original RFC 3339 offsets may be retained in source metadata but comparisons use UTC instants (ADR-0012).
- **Distinct times:**
  - `incident.started_at`: incident window start (event timeline reference).
  - `incident.investigation_cutoff_at`: frozen snapshot boundary.
  - `evidence_reference.event_time`: when the observation occurred.
  - `evidence_reference.collection_time`: when evidence was retrieved/recorded.
  - `evidence_reference.time_window_start_at` / `time_window_end_at`: optional aggregate window endpoints (both or neither, ordered).
  - `change_record.occurred_at`: change event time.
  - `commit_record.committed_at`: commit time.
  - `deployment_record.deployed_at`: deployment time.
  - `configuration_record.observed_at` (if used): config observation/change time.
  - `created_at`/`updated_at`: application-state row creation/update time; not event time.
- **Cutoff semantics:** For investigator-visible queries, reject or exclude records whose event_time, collection_time, window endpoint, or change/commit/deployment time is after `incident.investigation_cutoff_at`. Validate at ingest/query boundary; never silently transform post-cutoff data into valid data. Fixture `incident_window.end` and resolution metadata are evaluator-only and must not be returned by investigator-visible views.
- **Provenance classes:** `origin_class` distinguishes fixture facts, synthetic observations, harness assumptions, and supplemental instrumentation. `data_provenance` separately records direct observation, derived calculation, model inference, manual entry, or verification result. Neither field should be inferred silently; both are required/recorded for evidence rows. No provenance field makes a claim verified: `integrity_status`/`availability_status` remain independent, and confidence never defaults to 1.0 merely because a row exists.

## 7. JSON/JSONB boundaries and query semantics

The values in this section are **proposed P1B-011 prototype validation limits**, not production guarantees. P1B-011 must enforce these limits at the application/storage write boundary, test rejection of violations before benchmarking, and record actual measurements and any justified deviation in its results or design record.

### Prototype JSON validation envelope

- Maximum serialized JSON object size: **16 KiB UTF-8** (16,384 bytes, measured on the serialized value).
- Maximum nesting depth: **4** (the root JSON object is depth 1; each nested object increments depth).
- Maximum total object keys: **32** across the entire JSON value, including keys in nested objects.
- Arrays: at most **16 scalar elements**; no nested arrays and no arrays of objects. Arrays are permitted only where explicitly allowlisted.
- Maximum scalar string length: **2 KiB UTF-8** (2,048 bytes). JSON `null`, boolean, and numeric scalars are permitted only where the table allowlist states them.
- Table-specific allowlisted keys and value types are closed sets; an unknown key or disallowed scalar type is rejected (fail closed). Key names are ASCII identifiers. Nested objects are permitted only when a table allowlist explicitly defines nested keys; none are required in the initial set, but the depth limit applies if an allowlist is extended.
- JSON must contain no raw telemetry, metric series, trace/spans, queue messages, heap dumps, unbounded documents, ground truth, answer keys, or evaluator-only fields. JSON must not replace relational relationships.

### Initial table-specific JSON allowlists

| JSON field | Prototype-candidate allowlisted keys and value types |
|---|---|
| `project.metadata` | `benchmark_profile` (string), `synthetic_only` (boolean), `prototype_labels` (array of up to 16 strings, each within the scalar string limit; not fixture evaluator tags) |
| `environment.metadata` | `fixture_region_class` (string), `fixture_cluster` (string) |
| `service.metadata` | `fixture_role_class` (string), `fixture_domain` (string) |
| `service_dependency.metadata` | `dependency_source_format` (string), `topology_note_class` (string) |
| `incident.metadata` | `fixture_schema_version` (string), `synthetic_run_id` (string) |
| `hypothesis.metadata` | `rationale_code` (string), `review_state` (string) |
| `hypothesis_evidence_link.metadata` | `link_source_format` (string), `review_state` (string) |
| `evidence_reference.metadata` | `source_format` (string), `time_precision` (string) |
| `change_record.metadata` | `source_channel` (string), `fixture_change_class` (string) |
| `change_record.details` | `previous_value` (string or number or boolean or null), `new_value` (string or number or boolean or null), `unit` (string), `config_key` (string) |
| `deployment_record.metadata` | `source_format` (string), `artifact_kind` (string) |
| `commit_record.metadata` | `source_format` (string), `branch_ref` (string) |
| `configuration_record.metadata` | `source_format` (string), `redaction_status` (string) |

For `configuration_record`, `config_value`/`previous_value`/`new_value` are text or scalar JSON only within the envelope above, never secrets or raw payloads. Per-table allowlists may be narrowed or extended by P1B-011 only with a recorded justification; the envelope limits themselves must not be silently relaxed.

### Permitted bounded JSON usage

- `metadata` on the entities listed above: a small bounded object with the listed allowlisted keys and scalar value types per the envelope; no raw logs, metric series, trace spans, heap dumps, or unbounded nested documents.
- `change_record.details` (`previous_value`/`new_value`, config diff summary) within the same envelope.
- `configuration_record` scalar values within the same envelope where introduced.
- JSON is for bounded attributes and provenance metadata only; it must not replace relational relationships. Incident/evidence/hypothesis links, service associations, change relationships, and support/contradiction relations remain explicit relational rows/columns.

### Prohibited JSON usage

- Serialized evidence catalogs, arrays of evidence IDs, or hypothesis/evidence links hidden inside JSON.
- Raw telemetry payloads or logs in JSON columns.
- Unbounded or free-form JSON search as a substitute for FK joins.
- Ground truth, answer keys, evaluator-only fields, or remediation guidance in investigator-visible JSON.
- Unknown keys, nested arrays, arrays of objects, or values outside the declared type allowlists.

### Representative bounded JSON query semantics for P1B-011

- Enforce and test the validation envelope first: accept a conforming value at the limits, then reject oversized (for example 16 KiB + 1 byte), over-depth (depth 5), over-key-count (33 keys), over-array-length (17 scalars), nested-array/object-array, over-length string (2 KiB + 1 byte), unknown-key, and disallowed-type values.
- Extract a bounded scalar from `metadata` or `details` on an indexed/identified row (for example `change_record.details->>'new_value'`, `evidence_reference.metadata->>'source_format'`) with the table/path allowlist.
- Containment/equality checks on a small, indexed metadata key for a single incident or evidence set; measure p99 against ADR-0006's `<50 ms` JSON query threshold using only envelope-conforming rows.
- Do not benchmark unbounded full-text or deep nested JSON scans as supported relational queries. Any deviation from the prototype envelope or allowlists must be explicitly labelled, justified, recorded with the measurement results, and reviewed before use.

## 8. Prototype index and query candidates (not final tuning)

All indexes below are **prototype candidates** for P1B-011 measurement only; they are not DDL, not production tuning decisions, and must be measured and redesigned with real load.

| Query pattern | Prototype index candidate |
|---|---|
| Resolve incident by stable `case_id` in project | unique `(project_id, case_id)` on `incident` |
| Incident → affiliated services | unique `(incident_id, service_pk)` on `incident_service`; index `incident_service(project_id, service_pk)` |
| Service → incidents/evidence/changes | indexes on `evidence_reference(project_id, service_pk)`, `change_record(project_id, service_pk)`, `incident_change(project_id, change_record_id)` |
| Incident → evidence ordered by event time | `evidence_reference(incident_id, event_time)`; unique `(incident_id, evidence_id)` and `(incident_id, evidence_row_id)` |
| Evidence by type/service/window | `evidence_reference(incident_id, evidence_type)`, `evidence_reference(project_id, service_pk, event_time)` |
| Incident → hypotheses and their evidence links | `hypothesis(incident_id, status)`; unique `(incident_id, hypothesis_id, evidence_row_id, relation)`; reverse index `hypothesis_evidence_link(incident_id, evidence_row_id)` |
| Supporting vs contradicting evidence join | index on `hypothesis_evidence_link(hypothesis_id, relation)` and `(incident_id, relation)` |
| Incident → service → change join | `incident_change(incident_id)` and `(project_id, change_record_id)`; `change_record(project_id, service_pk, occurred_at)` |
| Resolve change by external identity in project/source | unique `(project_id, source_system, change_id)` on `change_record` |
| Deployment/commit source lookup | unique `(project_id, external_deployment_id)` on `deployment_record`; unique `(project_id, commit_sha)` on `commit_record`; FK indexes on `change_record(project_id, commit_record_id)` and `(project_id, deployment_record_id)` where used |
| Cutoff-filtered incident evidence | composite `(incident_id, event_time, collection_time)` candidate; enforce cutoff in query/boundary, not solely by index |
| Bounded JSON metadata lookup | expression/GIN index only on measured allowlisted keys within the §7 envelope (prototype experiment), not a blanket JSON index |

Representative **transactional** workloads for P1B-011:

- Atomic incident setup: insert incident, incident_service associations, evidence rows, hypotheses, and supporting/contradicting links in a transaction; verify rollback on constraint violation, including cross-incident link rejection and cross-project association rejection.
- Atomic investigation step update: add a hypothesis, evidence link, and status/confidence update in one transaction; verify no partial writes.
- Concurrent-type interleavings: simultaneous hypothesis/evidence-link writes to the same incident with deterministic test harness (measure transaction throughput against ADR-0006's `>1k txn/sec` criterion as a benchmark, not a production claim).

Representative **join-heavy** workloads:

- Incident → evidence → hypothesis → evidence-link → evidence back-reference.
- Incident → affiliated services → changes/deployments/commits → evidence.
- Cutoff-filtered evidence-and-hypothesis bundle assembly (compare with ADR-0006 `<100 ms p99` query-complexity criterion).

## 9. Deletion, nullability, and lifecycle expectations

- **Deterministic prototype behavior:** The following is the single proposed behavior for P1B-011; no alternatives are implied. Physical FK actions should be `RESTRICT`/`NO ACTION`, with explicit transaction cleanup for incident-owned test data rather than cascading deletes.
- **Parent/child ownership:** `project` → environments/services/incidents/changes/commits/deployments/dependencies/configuration; `incident` → incident_service/evidence_reference/hypothesis/incident_change; `hypothesis` → hypothesis_evidence_link; evidence → hypothesis_evidence_link.
- **Project, environment, and service deletion:** `RESTRICT` while any child row exists. Do not delete a project while it has environments, services, incidents, changes, commits, deployments, dependencies, or configuration rows. Do not delete an environment or service while referenced by any incident, service association, evidence, change, deployment, commit, dependency, or configuration row. No `SET NULL` cleanup of shared masters is allowed.
- **Incident deletion:** Deleting an incident is a controlled transaction that first removes owned rows in this order: `hypothesis_evidence_link` → `hypothesis` → `incident_change` → `incident_service` → `evidence_reference` → `incident`. A bare incident delete with remaining children is rejected (`RESTRICT`). Shared environment/service/change/commit/deployment rows are not deleted with the incident.
- **Evidence deletion:** `RESTRICT` while any `hypothesis_evidence_link` references the evidence row. Test-data cleanup must delete dependent links first in the same transaction, then the evidence row; never leave dangling evidence IDs in hypothesis claims.
- **Hypothesis deletion:** `RESTRICT` while any `hypothesis_evidence_link` references the hypothesis. Cleanup must delete dependent links first in the same transaction, then the hypothesis.
- **Change, deployment, and commit deletion or correction:** Historic change/deployment/commit source rows are immutable/append-only for the prototype. Deletion is `RESTRICT` while referenced by `incident_change`, `change_record.deployment_record_id`, `change_record.commit_record_id`, or `deployment_record.commit_record_id`. Correction of a source record is represented by a new labeled synthetic observation with a new source identifier (new change/deployment event or new commit SHA), not in-place mutation or silent replacement of the old identity. Isolated synthetic test cleanup may remove unreferenced rows, but never rows referenced by surviving incidents.
- **Operational updates:** For an incident, only `status`, `severity`, and bounded `metadata` may be updated; identity (`incident_id`, `project_id`, `environment_pk`, `case_id`), time anchors (`started_at`, `investigation_cutoff_at`), and `created_at` are immutable. For a hypothesis, `status`, `confidence`, `updated_at`, and bounded `metadata` may be updated; `hypothesis_id`, `project_id`, `incident_id`, `proposed_by`, `proposed_by_ref`, and `created_at` are immutable. Evidence reference rows are immutable after creation for the prototype (corrections require deleting/reinserting only in controlled synthetic setup with no surviving links). Link rows are append-only except controlled deletion and reinsertion for correction; `relation`/`rationale` are never silently rewritten.
- **Nullability:** Missing service/environment association remains representable on evidence/changes/deployments/commits/configuration where the source or dependency has no local service row; time-window endpoints must be both-or-neither and ordered; optional descriptions/metadata are nullable. Null optional associations skip only their own composite FK check; they never bypass required project/incident consistency.
- **Retention/backup/restore:** Not implemented or specified by this contract; listed below as unresolved design choices.

## 10. Unresolved design choices

1. **Surrogate key type:** numeric bigint versus UUID; external-ID mapping and composite-key/FK rules are required either way. Decide during P1B-011 with measurement/simplicity evidence.
2. **Configuration representation:** keep configuration as `evidence_reference` rows with `evidence_type=configuration` + bounded metadata versus adding `configuration_record` with snapshot history/joins and the uniqueness rules in §4.14.
3. **Causal chain representation:** relationally modeled causal links/evidence edges versus a future bounded representation; the minimum contract keeps support/contradiction relationships relational, and causal-chain modeling can be added in P1B-011/Phase 2 based on query needs.
4. **ServiceDependency inclusion:** whether the initial P1B-011 prototype seeds dependency edges or handles them as future Phase 2 topology data; the nullable external-target design is the safe candidate.
5. **Incident lifecycle/status:** whether the prototype models lifecycle transitions or leaves incident status minimal/absent; P1B-001 does not authorize lifecycle implementation.
6. **Evaluator-only storage boundary:** where/whether P1B-011 stores fixture ground truth/answer-key/impact metadata outside investigator-visible tables. This contract requires only that it is not exposed as investigator-visible runtime evidence, per §2 and ADR-0010.
7. **Retention, backup/restore, encryption/redaction, audit, load profile, and partitioning:** required before any future persistence phase, but explicitly out of scope for P1B-001 and not solved by this logical contract.
8. **Multi-tenancy/identity/authorization:** not implemented or claimed; future tenancy/query isolation and user identity must be designed before durable multi-user storage.
9. **JSON index strategy:** the §7 prototype envelope and table allowlists are fixed unless a documented, justified deviation is recorded. Which expression/GIN indexes are justified and measured within that envelope remains a P1B-011 measurement decision.

## 11. P1B-011 measurement hooks

This contract is sufficient for P1B-011 to generate reproducible synthetic rows and benchmark:

- **Transaction throughput:** atomic incident/evidence/hypothesis/link writes and rollbacks against ADR-0006's `>1k txn/sec`, including same-incident and project-consistency rejection tests.
- **Join-heavy query latency:** incident→evidence→hypothesis→link and incident→service→change/deployment/commit queries against `<100 ms p99`.
- **Bounded JSON query latency:** allowlisted metadata/scalar extraction on identified envelope-conforming rows against `<50 ms p99`.
- **Migration tooling:** SQLAlchemy/Alembic can be measured against these logical entities/relationships without this contract dictating physical DDL.

Measurements must record raw results, environment, load profile, commands, resource budgets, limitations, and repeatability as required by ADR-0006 and the roadmap. No measurement result or production-store selection is claimed by P1B-001.
