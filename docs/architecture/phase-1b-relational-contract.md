# NEXUS Phase 1B Initial Logical Relational Contract

- **Status:** Proposed logical contract for P1B-001 and the prerequisite design input for P1B-011. **No database, DDL, ORM model, Alembic migration, or storage code exists.** This document is not a physical schema and does not select a production store.
- **Owners:** Phase 1B application-state prototype (P1B-011) and architecture.
- **Last reviewed:** 2026-12-16.
- **Reconciles with:** [domain model](domain-model.md), [evidence model](evidence-model.md), [data contracts and schema inventory](data-contracts-and-schema-inventory.md), [ADR-0006](../decisions/ADR-0006-telemetry-state-store-criteria.md), the [Phase 1B scenario matrix](../development/phase-1b-scenario-matrix.md), `benchmarks/schema/incident-case.schema.json`, and the original `INC-001`–`INC-010` fixtures.
- **Purpose:** Define the minimum logical entities, relationships, keys, constraints, provenance, deletion, timestamp, JSON-boundary, and prototype index semantics needed so P1B-011 can benchmark ADR-0006's application-state transaction, join, and JSON-query criteria with reproducible synthetic data.

## 1. Scope and non-goals

In scope (logical only):

- Incident-to-evidence and incident-to-hypothesis relationships.
- Explicit supporting and contradicting hypothesis/evidence relationships.
- Project, environment, service, and incident-service associations.
- Normalized source references for deployment, commit, configuration, and telemetry evidence without duplicating raw telemetry.
- Stable mapping from fixture external identifiers (`INC-…`, `env-…`, `svc-…`, `ev-…`, `chg-…`, commit SHAs, deployment IDs) to internal keys where surrogates are used.
- Bounded JSON/JSONB metadata boundaries and representative query semantics.
- Candidate prototype indexes and query patterns for P1B-011 measurement.

Out of scope and not implied by this contract:

- SQL DDL, ORM models, Alembic migrations, database containers, application storage code, or new dependencies (P1B-001 prohibits these).
- Production storage selection, operational ingestion, production authorization, durable telemetry storage, or telemetry-store design (ClickHouse prototype is P1B-010).
- Implemented multi-tenancy, organization hierarchy, user identity, SSO, billing, retention implementation, backup/restore, or encryption. `project` is a single local grouping for the synthetic demo/benchmark; no production tenancy is claimed.
- Phase 2 ingestion/correlation APIs, Phase 3 UI, Phase 4 investigation agent, or Phase 7 remediation.
- Storing raw logs, metric samples, trace/span payloads, queue messages, or heap dumps in the application-state relational store.
- Storing fixture evaluator-only material (`ground_truth`, `expected_diagnosis`, `title`, `category`, `impact`, `must_not_claim`, `remediation_guidance`, `synthetic_fixture_note`) as investigator-visible runtime data.

## 2. Boundaries and source-of-truth treatment

| Data | Authoritative source | Where it lives | This contract stores |
|---|---|---|---|
| Raw telemetry (logs, metrics, traces/spans) | Telemetry store (future; non-durable debug/stdout in Phase 1A; ClickHouse prototype in P1B-010) | Outside relational application state | Reference only: source, source reference, query reference, bounded metadata, optional pointer to raw payload |
| Evidence items linked to an incident | Application state rows pointing to source (evidence model) | Relational store | Evidence reference, provenance, integrity/availability, timestamps, service/environment association, bounded metadata |
| Deployments | External CI/deployment source; synthetic demo records are explicit synthetic observations | Normalized `deployment_record` | Deployment identifiers, service/environment, time, version/commit ref, actor, source reference, bounded metadata |
| Commits | External Git source; synthetic demo records are explicit synthetic observations | Normalized `commit_record` | Commit SHA, service/repository reference, commit time, summary, source reference, bounded metadata |
| Changes (deployment, config_change, feature_flag, dependency_update, infrastructure) | Fixture `changes[]` / demo change source | Normalized `change_record` | Change ID, type, occurred time, service, summary, bounded details, optional commit/deployment references |
| Incidents, hypotheses, links, evidence references | Application state | Relational store | Core transactional rows |
| Runbooks, historical incidents, evaluation results, remediation proposals | Future phases / separate stores | Not modeled here beyond optional metadata references | Nothing required by the minimum P1B-011 workload |

**Change vs telemetry rule:** Deployment/commit/configuration changes come from change sources (CI, Git, config push/audit). Telemetry comes from telemetry instrumentation/stores. Evidence rows may reference either or both, but a change record must not be silently created from telemetry and telemetry must not be duplicated into change records. Demo-synthesized deployment/commit/change records must be labelled (`synthetic_observation` / `harness_assumption`) and must not be presented as collected real Git or CI events.

**Benchmark fixture separation:** Fixture ground truth and answer keys stay evaluator-only. If P1B-011 needs fixture metadata for scoring or generation, keep it outside investigator-visible tables/queries (for example in an evaluator-only generation input, not in the application-state evidence graph exposed to investigation). This contract defines only investigator-visible application state.

## 3. Identifier strategy

- **Stable external identifiers are preserved as first-class keys for lookups and joins:**
  - `case_id`: fixture stable ID (for example `INC-001`), globally stable per benchmark but unique per project in the logical model.
  - `environment_id`: slug (for example `env-prod-us-east-1`).
  - `service_id`: fixture service slug (for example `svc-001-payment`) and, separately, demo component/application name (for example `payment-service`). They are not interchangeable: the fixture ID is the stable external identifier, and the demo name is a component attribute/mapping.
  - `evidence_id`: fixture evidence ID (for example `ev-001-metric-error-rate`). Evidence IDs are unique **within an incident/case**, not guaranteed globally unique because fixtures may reuse readable IDs across cases.
  - `change_id`: fixture change ID (for example `chg-001-deploy-payment-v231`), unique within an incident/case relationship and referenced by external identity where shared.
  - `deployment_id` (for example `deploy-789`), `commit_sha` (for example `abc123def456`), and configuration source references are external identifiers preserved verbatim.
- **Internal surrogate keys:** Each entity may use an internal implementation key (numeric/UUID) as primary key for physical efficiency. If used, every mapping must preserve the external identifier via a unique constraint and be resolvable by external ID queries; the mapping is `internal_pk ↔ external_id` scoped as shown below. P1B-001 does not mandate numeric versus UUID keys; this remains an explicit P1B-011 choice.
- **No invention:** Do not generate a `service_id` for a fixture dependency that has none (for example INC-002 inventory timeout). Represent external dependencies via the nullable `service_id`/`external_ref` fields described below or a dependency reference, not a fabricated service row.

## 4. Logical entities

The attributes below are logical types. Timestamps are timezone-aware instants (`timestamptz`/UTC-normalized instant); JSON means bounded JSON/JSONB. Enumerations are logical value sets; physical enum/check constraints are P1B-011 implementation decisions.

### 4.1 `project`

- **Purpose/ownership:** Grouping root for one demo/benchmark project; owned by application-state prototype. Not multi-tenancy.
- **Keys/external IDs:** `project_id` (PK, surrogate candidate); `project_key` (unique stable readable key, for example `nexus-phase1b-demo`).
- **Attributes:**
  - Required: `project_key` (text, non-null, unique), `name` (text, non-null), `created_at` (timestamptz, non-null).
  - Optional: `description` (text, nullable), `metadata` (bounded JSON, nullable).
- **Relationships/cardinality:** 1—* `environment`, 1—* `service`, 1—* `incident`, 1—* `change_record`, 1—* `commit_record` (if commit rows are project-scoped).
- **Uniqueness:** `project_key` unique.
- **Nullability/deletion:** Restrict deletion while child rows exist; deletion semantics for durable retention are out of scope.
- **Timestamps/provenance:** `created_at` is application-state collection/creation time, not event time.

### 4.2 `environment`

- **Purpose/ownership:** Represents the fixture/application environment (production/staging/development) and region/cluster context.
- **Keys/external IDs:** `environment_id` (PK candidate); `external_environment_id` (unique readable fixture slug such as `env-prod-us-east-1`).
- **Attributes:**
  - Required: `environment_id`, `project_id` (FK → project), `external_environment_id` (text, non-null), `name` (enum: `production`, `staging`, `development`), `created_at` (timestamptz).
  - Optional: `region` (text, nullable), `cluster` (text, nullable), `metadata` (bounded JSON, nullable).
- **Relationships/cardinality:** *—1 `project`; 1—* incidents, deployments, evidence references, change records.
- **Uniqueness:** unique `(project_id, external_environment_id)`.
- **Nullability/deletion:** `region`/`cluster` optional; restrict deletion while referenced.
- **Timestamps/provenance:** Environment row creation time; fixture `environment.name/region/cluster` are case metadata, not event times.

### 4.3 `service`

- **Purpose/ownership:** Registry of stable service/component identities referenced by incidents, evidence, changes, and dependencies.
- **Keys/external IDs:** `service_id` (PK); `external_service_id` (unique fixture slug such as `svc-001-payment`).
- **Attributes:**
  - Required: `service_id`, `project_id` (FK → project), `external_service_id` (text, non-null), `name` (text, non-null; for example `payment-service`), `component_class` (enum: `application`, `infrastructure`, `external_dependency`, `mock`, `harness`; default `application`; allows preserving fixture IDs such as `svc-007-db-primary` without misclassifying them as application services), `created_at` (timestamptz).
  - Optional: `description` (text), `owner_team` (text), `repository_url` (text), `service_tier` (enum: `critical`, `high`, `standard`, `low`), `metadata` (bounded JSON).
- **Relationships/cardinality:** *—1 project; 1—* `incident_service`; 1—* `evidence_reference` (nullable association); 1—* `change_record`; 1—* `deployment_record`; 1—* `commit_record` (optional); participates in `service_dependency` as source/target.
- **Uniqueness:** unique `(project_id, external_service_id)`; additional uniqueness on `(project_id, name)` is a prototype candidate if names are stable.
- **Nullability/deletion:** Optional descriptive fields nullable. Restrict deletion if referenced by incident/evidence/change/dependency rows; evidence association uses nullable FK (`ON DELETE SET NULL` candidate if deletion is ever allowed).
- **Timestamp/provenance:** Registration time `created_at`; fixture service IDs remain unchanged. Mapping between fixture service IDs and the eleven demo application processes is documented in the [scenario matrix](../development/phase-1b-scenario-matrix.md) and must not be encoded by renaming fixture IDs.

### 4.4 `service_dependency` (candidate logical entity)

- **Purpose/ownership:** Represents declared dependency edges for topology and incident→service→dependency joins, including external dependencies that are not application services or fixtures with no service row (for example INC-002 inventory timeout, INC-004 Redis, INC-005 PayCo).
- **Keys/external IDs:** `service_dependency_id` (PK); optional external dependency reference (`external_target_ref`, for example `payco-api`, `redis`, `inventory-service` external actor). For external targets with no fixture service row, `target_service_id` is null and `external_target_ref` identifies the dependency.
- **Attributes:**
  - Required: `service_dependency_id`, `source_service_id` (FK → service, non-null), `dependency_type` (enum: `http`, `grpc`, `message_queue`, `database`, `cache`, `external_api`), `created_at`.
  - Conditional: at least one of `target_service_id` (FK → service, nullable) or `external_target_ref` (text, nullable) must be non-null; both may be set when a service row exists and an external reference is useful.
  - Optional: `criticality` (enum: `required`, `optional`, `fallback`), `slo_ref` (text), `metadata` (bounded JSON).
- **Relationships/cardinality:** *—1 `service` source; 0..1—* `service` target; *—1 project` indirectly through service.
- **Uniqueness:** candidate unique `(source_service_id, dependency_type, target_service_id, external_target_ref)`, with nulls normalized consistently in P1B-011.
- **Nullability/deletion:** `target_service_id` nullable for external dependencies; restrict deletion of referenced source/target services; no cascade of fixture identities.
- **Timestamp/provenance:** `created_at`; dependency topology is planning/configuration metadata, not telemetry.

### 4.5 `incident`

- **Purpose/ownership:** Investigation incident aggregate for one benchmark case/demo run; owned by application-state store.
- **Keys/external IDs:** `incident_id` (PK); `case_id` (stable fixture external identifier, for example `INC-001`).
- **Attributes:**
  - Required: `incident_id`, `project_id` (FK → project), `environment_id` (FK → environment), `case_id` (text, non-null), `started_at` (timestamptz, fixture incident window start, non-null), `investigation_cutoff_at` (timestamptz, UTC instant, non-null), `created_at` (timestamptz, non-null).
  - Optional/bounded: `status` (logical lifecycle enum from domain model, nullable/pending until lifecycle is implemented; P1B-001 does not require lifecycle behavior), `severity`, `metadata` (bounded JSON).
- **Evaluator-only exclusion:** `incident_window.end` / resolution time is evaluator-only in fixtures. If a resolution/observation-end column is ever needed for evaluation bookkeeping, it must be in an evaluator-only table/projection and excluded from investigator-visible evidence queries; do not expose it as investigator evidence. Fixture `title`, `category`, `description`, `scenario_type`, `ground_truth`, and `expected_diagnosis` are not stored as investigator-visible incident attributes.
- **Relationships/cardinality:** *—1 project; *—1 environment; 1—* `incident_service`; 1—* `evidence_reference`; 1—* `hypothesis`; *—* `change_record` via `incident_change`.
- **Uniqueness:** unique `(project_id, case_id)` (or globally unique `case_id` if one project; composite avoids collisions across synthetic projects).
- **Nullability/deletion:** Core time fields non-null. Deleting an incident removes or restricts owned child rows per application retention semantics; for the prototype, cascade-delete owned children in one transaction or restrict while evidence/hypotheses exist. No soft-delete requirement is claimed.
- **Timestamps/provenance:** `started_at` = fixture incident window start; `investigation_cutoff_at` = fixture cutoff. Compare instants in UTC, not timestamp strings. `created_at` is collection/creation time.

### 4.6 `incident_service`

- **Purpose/ownership:** Many-to-many association of an incident to affected fixture services; preserves agent-visible service identity without leaking localization answers.
- **Keys/external IDs:** composite or surrogate PK; unique `(incident_id, service_id)`.
- **Attributes:**
  - Required: `incident_id` (FK → incident), `service_id` (FK → service), `created_at`.
  - Optional/restricted: fixture `affected_services[].impact` (`primary`/`secondary`/`downstream`/`upstream`) is **evaluator-only** per ADR-0010 and must not be exposed in investigator-visible evidence. If needed for benchmark scoring, store it in a separate evaluator-only field/table, not in investigator-visible `incident_service` queries. A non-leaking association row (`incident` ↔ `service`) is enough for P1B-011 joins.
- **Relationships/cardinality:** *—1 incident; *—1 service. An incident has ≥1 associated service in fixtures; service can appear in many incidents.
- **Uniqueness:** unique `(incident_id, service_id)`.
- **Nullability/deletion:** Both FKs non-null. Restrict service deletion while associated; cascade association rows only with incident deletion in a controlled transaction.
- **Timestamp/provenance:** Association collection time `created_at`; fixture IDs preserved through FKs.

### 4.7 `evidence_reference`

- **Purpose/ownership:** Incident-scoped evidence item reference pointing to a retrievable source without storing raw telemetry payloads.
- **Keys/external IDs:** `evidence_row_id` (PK candidate); `evidence_id` (fixture external ID, for example `ev-001-metric-error-rate`).
- **Attributes:**
  - Required: `evidence_row_id`, `incident_id` (FK → incident), `evidence_id` (text, non-null), `evidence_type` (enum: `metric`, `log`, `trace`, `deployment`, `commit`, `runbook`, `historical_incident`, `configuration`, `dependency_status`, `baseline`, `verification_result`), `source` (enum: `telemetry_storage`, `application_state`, `git_provider`, `ci_system`, `runbook_store`, `manual`), `source_reference` (text, non-null; query/trace/commit/deployment/config reference), `event_time` (timestamptz, non-null), `collection_time` (timestamptz, non-null), `summary` (text, non-null), `data_provenance` (enum: `direct_observation`, `derived_calculation`, `model_inference`, `manual_entry`, `verification_result`), `integrity_status` (enum: `verified`, `unverified`, `corrupted`, `partial`), `availability_status` (enum: `available`, `partial`, `missing`, `access_denied`), `origin_class` (enum: `fixture_fact`, `synthetic_observation`, `harness_assumption`, `supplemental_instrumentation`; keeps the four provenance categories distinct), `created_at` (timestamptz).
  - Optional: `query_reference` (text, how to reproduce retrieval), `time_window_start_at` (timestamptz), `time_window_end_at` (timestamptz), `service_id` (FK → service, **nullable**), `environment_id` (FK → environment, **nullable**), `raw_data_ref` (text pointer to blob/telemetry payload, nullable), `metadata` (bounded JSON, nullable).
- **Relationships/cardinality:** *—1 incident; 0..1—* service (nullable association); 0..1—* environment; 1—* `hypothesis_evidence_link`; may be referenced by discovery joins with change/deployment/commit/source references by external reference attributes (not duplicated payloads).
- **Uniqueness:** unique `(incident_id, evidence_id)`; evidence IDs are case-scoped, not assumed globally unique.
- **Nullability/deletion:** `service_id` and `environment_id` nullable so missing service association remains representable (including external/dependency evidence; the fixture schema requires a service ID in current cases, but the logical model must not force a fabricated local service association for future/external evidence). `time_window_start_at` and `time_window_end_at` must be both null or both set and ordered (`start <= end`). Deleting an incident: cascade or restrict owned evidence reference rows per retention decision; deleting evidence: restrict if linked by hypothesis evidence relationships (or cascade link rows explicitly in transaction).
- **Timestamp/provenance:** `event_time` (when observation occurred), `collection_time` (when evidence was retrieved/recorded), and optional aggregate `time_window_start_at`/`time_window_end_at` are distinct columns and must not be collapsed. Preserve original offsets in source metadata if needed, but comparisons use UTC instants. `cutoff` rule: all four time fields must be ≤ incident `investigation_cutoff_at` for investigator-visible evidence; future records are rejected/flagged, not silently filtered. Do not duplicate raw logs/metrics/traces; store `source_reference`/`raw_data_ref`/bounded `metadata` only.

### 4.8 `hypothesis`

- **Purpose/ownership:** Falsifiable explanation proposed for an incident (human or agent); supports structured investigation and supporting/contradicting evidence relationships.
- **Keys/external IDs:** `hypothesis_id` (PK candidate); optional `external_hypothesis_ref` (text, unique per incident if imported).
- **Attributes:**
  - Required: `hypothesis_id`, `incident_id` (FK → incident), `title` (text), `description` (text), `proposed_by` (enum: `human`, `agent`), `proposed_by_ref` (text; no production identity system implied), `status` (enum: `proposed`, `investigating`, `supported`, `contradicted`, `rejected`, `confirmed`), `created_at` (timestamptz).
  - Optional: `confidence` (numeric, check 0.0–1.0; confidence is not automatically 1.0), `updated_at` (timestamptz), `metadata` (bounded JSON), `causal_chain` (bounded JSON only as a optional representation; if causal links require evidence relationships, model them relationally rather than unbounded JSON).
- **Relationships/cardinality:** *—1 incident; 1—* `hypothesis_evidence_link`.
- **Uniqueness:** PK; optional unique `(incident_id, external_hypothesis_ref)`.
- **Nullability/deletion:** `confidence`/`updated_at` optional; deleting hypothesis cascades/restricts link rows; evidence deletion restricted while referenced (or link cleanup explicit).
- **Timestamp/provenance:** `created_at`/`updated_at` are application-state times; `proposed_by` distinguishes human/agent. No user-account system is claimed.

### 4.9 `hypothesis_evidence_link`

- **Purpose/ownership:** Explicit many-to-many relationship between a hypothesis and an evidence reference, with an explicit support/contradiction relation. Supporting versus contradicting evidence is a relationship, not a text convention.
- **Keys/external IDs:** `hypothesis_evidence_link_id` (PK candidate); unique combination `(hypothesis_id, evidence_id, relation)`.
- **Attributes:**
  - Required: `link_id`, `hypothesis_id` (FK → hypothesis), `evidence_row_id` (FK → evidence_reference), `relation` (enum: `supports`, `contradicts`), `created_at`.
  - Optional: `rationale` (text, bounded explanation), `confidence` (numeric 0.0–1.0 optional), `metadata` (bounded JSON).
- **Relationships/cardinality:** *—1 hypothesis; *—1 evidence_reference; evidence can support one hypothesis and contradict another; same hypothesis/evidence pair can be recorded with both relations only if explicitly justified (unique includes relation), otherwise prefer one per pair.
- **Uniqueness:** unique `(hypothesis_id, evidence_id, relation)`.
- **Nullability/deletion:** Core FKs non-null. Deleting hypothesis removes its links; deleting evidence restricts while links exist (or removes links in a controlled transaction).
- **Timestamp/provenance:** `created_at` is association creation time; `relation` and `rationale` are explicit application-state judgments, never inferred from evidence type.

### 4.10 `change_record`

- **Purpose/ownership:** Normalized change event record (deployment, config change, feature flag, dependency update, infrastructure) representing fixture `changes[]`/demo change timeline; source reference for trigger-change joins.
- **Keys/external IDs:** `change_record_id` (PK candidate); `change_id` (external fixture ID, for example `chg-001-config-rate-limit`).
- **Attributes:**
  - Required: `change_record_id`, `project_id` (FK → project), `environment_id` (FK → environment; nullable only if the source is not environment-scoped), `change_id` (text, non-null), `change_type` (enum: `deployment`, `config_change`, `feature_flag`, `dependency_update`, `infrastructure`), `occurred_at` (timestamptz, non-null), `summary` (text, non-null), `source_system` (enum/logical source: `ci_system`, `git_provider`, `application_state`, `manual`, `synthetic_harness`), `source_reference` (text), `created_at`.
  - Optional: `service_id` (FK → service, nullable only if fixture/source lacks a local service association), `commit_sha` (text external reference, nullable), `deployed_by` (text nullable), `deployment_id` (FK → deployment_record nullable or external ref), `details` (bounded JSON, nullable; for example `previous_value`/`new_value`), `origin_class` (the four provenance categories), `metadata` (bounded JSON).
- **Relationships/cardinality:** *—1 project; *—1 environment; 0..1—* service; *—* incident via `incident_change`; optional reference to `commit_record`/`deployment_record` by external ID/FK.
- **Uniqueness:** unique `(project_id, change_id)` (or `(environment_id, change_id)` if change IDs scope to environment; choose one convention in P1B-011 and enforce consistently).
- **Nullability/deletion:** Service/environment nullable where external/system-initiated records lack a local service; `details` bounded optional. Restrict deletion while incident links exist; delete links with incident in controlled transaction.
- **Timestamp/provenance:** `occurred_at` is event time of the change; distinct from commit time, deployment time, and evidence collection time. Source-of-truth remains external CI/Git/config source; synthetic demo change rows are labelled as synthetic observations. Do not silently conflate changes with telemetry.

### 4.11 `incident_change`

- **Purpose/ownership:** Explicit association between an incident and candidate/related change records; supports join-heavy incident→service→change queries without assuming causality.
- **Keys/external IDs:** `incident_change_id` (PK candidate) or composite.
- **Attributes:**
  - Required: `incident_id` (FK → incident), `change_record_id` (FK → change_record), `created_at`.
  - Optional: `relation` (enum candidate: `candidate`, `trigger`, `unrelated`; evaluator-only trigger designation from ground truth must not be exposed as investigator evidence; keep only non-leaking candidate association or keep evaluator labels outside investigator-visible tables), `metadata` (bounded JSON).
- **Relationships/cardinality:** *—* incident and change_record; unique `(incident_id, change_record_id)`.
- **Nullability/deletion:** FKs non-null; restrict/cleanup with incident or change deletion.
- **Timestamp/provenance:** Association time `created_at`; association does not imply causation. Respect incident cutoff when projecting change candidates (change `occurred_at` ≤ cutoff).

### 4.12 `commit_record`

- **Purpose/ownership:** Normalized source reference for Git commits (fixture evidence `evidence_type=commit` / `changes[].commit_sha`), distinct from changes and telemetry.
- **Keys/external IDs:** `commit_record_id` (PK candidate); `commit_sha` (external identifier, for example `abc123def456`).
- **Attributes:**
  - Required: `commit_record_id`, `project_id` (FK → project), `commit_sha` (text, non-null), `source_system` (logical `git_provider` / `synthetic_harness`), `source_reference` (text), `created_at`.
  - Optional: `service_id` (FK → service, nullable if a commit spans/does not map to one service), `repository_ref` (text; fixture summaries reference repository names such as `payment-service`), `committed_at` (timestamptz, nullable; fixture commit event time), `summary` (text), `origin_class`, `metadata` (bounded JSON).
- **Relationships/cardinality:** *—1 project; 0..1—* service; referenced by change_record/deployment_record via `commit_sha` external reference (or optional FK) and by evidence_reference via external source_reference.
- **Uniqueness:** unique `(project_id, commit_sha)`.
- **Nullability/deletion:** `committed_at` nullable where unknown; `service_id` nullable to represent a missing association. Restrict deletion while referenced by changes/deployments/evidence; historical commits should generally be immutable.
- **Timestamp/provenance:** `committed_at` is commit authoring/commit time from Git/source, distinct from `created_at` (when synthetic/collected record was materialized). Source-of-truth is external Git; demo values are synthetic observations. Do not derive deployment time from commit time.

### 4.13 `deployment_record`

- **Purpose/ownership:** Normalized source reference for deployments (fixture `deployment` evidence and `changes[]` deployments), distinct from commits and telemetry.
- **Keys/external IDs:** `deployment_record_id` (PK candidate); `external_deployment_id` (for example `deploy-789`).
- **Attributes:**
  - Required: `deployment_record_id`, `project_id` (FK → project), `environment_id` (FK → environment, nullable only for environment-agnostic source), `external_deployment_id` (text, non-null), `deployed_at` (timestamptz, nullable if unknown but required in current fixture deployments), `source_system` (`ci_system`/`synthetic_harness`), `source_reference`, `created_at`.
  - Optional: `service_id` (FK → service, nullable to preserve missing association), `version` (text), `commit_sha` (external reference nullable), `deployed_by` (text), `status` (enum: `success`, `failed`, `rolled_back`, nullable), `origin_class`, `metadata` (bounded JSON).
- **Relationships/cardinality:** *—1 project; 0..1—* environment/service; optional relation to commit_record by `commit_sha`; optional relation to change_record by deployment reference.
- **Uniqueness:** unique `(project_id, external_deployment_id)`.
- **Nullability/deletion:** `service_id`/`commit_sha`/`version` optional; restrict deletion while referenced; deployment records are historical change provenance.
- **Timestamp/provenance:** `deployed_at` is deployment event time; distinct from commit time and evidence collection time. Source-of-truth is CI/deployment provider; synthetic demo deployment rows are labelled observations, not real provider events.

### 4.14 `configuration_record` (optional candidate)

- **Purpose/ownership:** Normalized source reference for configuration values/change snapshots where configuration evidence must be queried beyond generic evidence metadata. Minimum alternative: store configuration evidence as `evidence_reference` rows with `evidence_type=configuration`, `source_reference`/`query_reference`, and bounded `metadata`; no separate table is required for P1B-011.
- **Keys/external IDs (if introduced):** `configuration_record_id` (PK); external reference (for example `config:product-service.cache.ttl=300` or source reference `GET /api/v1/config/product-service`).
- **Attributes (if introduced):**
  - Required: `configuration_record_id`, `service_id` (FK → service, nullable), `environment_id` (FK → environment, nullable), `config_key` (text), `source_reference` (text), `observed_at` (timestamptz nullable or required), `created_at`.
  - Optional: `config_value` (text or bounded JSON only; never unbounded secret or raw payload), `is_change` (boolean), `previous_value`/`new_value` (bounded), `origin_class`, `metadata`.
- **Relationships/cardinality:** *—1 service/environment optionally; configuration changes may also be represented in `change_record` with `change_type=config_change`.
- **Uniqueness:** candidate unique `(service_id, environment_id, config_key, observed_at)` if snapshot history is needed.
- **Nullability/deletion:** `service_id` nullable for missing association; config change values bounded.
- **Timestamp/provenance:** `observed_at` is config observation/change time; distinct from collection time. Source-of-truth is config store/audit log; demo values are synthetic observations.

## 5. Relationships and cardinality summary

```text
project 1 ──< environment
project 1 ──< service
project 1 ──< incident
project 1 ──< change_record
project 1 ──< commit_record
project 1 ──< deployment_record

service 1 ──< service_dependency >── 0..1 service (or external_target_ref)

environment 1 ──< incident
incident 1 ──< incident_service >── 1 service
incident 1 ──< evidence_reference
incident 1 ──< hypothesis
incident 1 ──< incident_change >── 1 change_record
change_record 0..1 ── 0..1 commit_record (by commit_sha)
change_record 0..1 ── 0..1 deployment_record (by deployment_id)
change_record 0..1 ── 0..1 service
deployment_record 0..1 ── 0..1 service/environment
commit_record 0..1 ── 0..1 service
evidence_reference 0..1 ── 0..1 service (nullable association)
evidence_reference 0..1 ── 0..1 environment (nullable association)
hypothesis 1 ──< hypothesis_evidence_link >── 1 evidence_reference
  link.relation ∈ {supports, contradicts}
```

Key invariants:

- Evidence IDs are unique within an incident; service IDs/environment IDs are stable fixture slugs.
- Supporting and contradicting relationships are explicit rows in `hypothesis_evidence_link`; a hypothesis may have zero or more links; the relation is required and never encoded only in free text.
- A service association may be absent (`evidence_reference.service_id` nullable; `service_dependency.target_service_id` nullable with `external_target_ref`), representing fixtures/external dependencies without a local service row.
- One incident may relate to zero or more changes; a change may relate to multiple incidents; relation is candidate/temporal, not automatically causal.
- Every evidence row references an incident; raw telemetry is referenced, not stored.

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

Permitted bounded JSON usage:

- `metadata` on project/environment/service/incident/hypothesis/evidence/change/deployment/commit/configuration rows: bounded object with allowlisted keys and explicit max size/depth; no raw logs, metric series, trace spans, heap dumps, or unbounded nested documents.
- `change_record.details` (`previous_value`/`new_value`, config diff summary) and a small `hypothesis` metadata field.
- JSON is for bounded attributes and provenance metadata; it must not replace relational relationships. Incident/evidence/hypothesis links, service associations, change relationships, and support/contradiction relations remain explicit relational rows/columns.

Prohibited JSON usage:

- Serialized evidence catalogs, arrays of evidence IDs, or hypothesis/evidence links hidden inside JSON.
- Raw telemetry payloads or logs in JSON columns.
- Unbounded or free-form JSON search as a substitute for FK joins.
- Ground truth, answer keys, evaluator-only fields, or remediation guidance in investigator-visible JSON.

Representative bounded JSON query semantics for P1B-011:

- Extract a bounded scalar from `metadata` or `details` on an indexed/identified row (for example `change_record.details->>'new_value'`, `evidence_reference.metadata->>'source_format'`) with a path allowlist.
- Containment/equality checks on a small, indexed metadata key for a single incident or evidence set; measure p99 against ADR-0006's `<50 ms` JSON query threshold.
- Do not benchmark unbounded full-text or deep nested JSON scans as if they were supported relationally without an explicit experimental label.

## 8. Prototype index and query candidates (not final tuning)

All indexes below are **prototype candidates** for P1B-011 measurement only; they are not DDL, not production tuning decisions, and must be measured and redesigned with real load.

| Query pattern | Prototype index candidate |
|---|---|
| Resolve incident by stable `case_id` in project | unique `(project_id, case_id)` on `incident` |
| Incident → affiliated services | unique `(incident_id, service_id)` on `incident_service`; index `incident_service(service_id)` |
| Service → incidents/evidence/changes | indexes on `evidence_reference(service_id)`, `change_record(service_id)`, `incident_change(change_record_id)` |
| Incident → evidence ordered by event time | `evidence_reference(incident_id, event_time)`; unique `(incident_id, evidence_id)` |
| Evidence by type/service/window | `evidence_reference(incident_id, evidence_type)`, `evidence_reference(service_id, event_time)` |
| Incident → hypotheses and their evidence links | `hypothesis(incident_id, status)`; unique `(hypothesis_id, evidence_id, relation)`; reverse index `hypothesis_evidence_link(evidence_row_id)` |
| Supporting vs contradicting evidence join | index on `hypothesis_evidence_link(hypothesis_id, relation)` |
| Incident → service → change join | `incident_change(incident_id)` and `(change_record_id)`; `change_record(service_id, occurred_at)` |
| Deployment/commit source lookup | unique `(project_id, external_deployment_id)` on `deployment_record`; unique `(project_id, commit_sha)` on `commit_record`; note `change_record(commit_sha)` optional |
| Cutoff-filtered incident evidence | composite `(incident_id, event_time, collection_time)` candidate; enforce cutoff in query/boundary, not solely by index |
| Bounded JSON metadata lookup | expression/GIN index only on measured allowlisted keys (prototype experiment), not a blanket JSON index |

Representative **transactional** workloads for P1B-011:

- Atomic incident setup: insert incident, incident_service associations, evidence rows, hypotheses, and supporting/contradicting links in a transaction; verify rollback on constraint violation.
- Atomic investigation step update: add a hypothesis, evidence link, and status/confidence update in one transaction; verify no partial writes.
- Concurrent-type interleavings: simultaneous hypothesis/evidence-link writes to the same incident with deterministic test harness (measure transaction throughput against ADR-0006's `>1k txn/sec` criterion as a benchmark, not a production claim).

Representative **join-heavy** workloads:

- Incident → evidence → hypothesis → evidence-link → evidence back-reference.
- Incident → affiliated services → changes/deployments/commits → evidence.
- Cutoff-filtered evidence-and-hypothesis bundle assembly (compare with ADR-0006 `<100 ms p99` query-complexity criterion).

## 9. Deletion, nullability, and lifecycle expectations

- **Parent/child ownership:** `project` → environments/services/incidents/changes/commits/deployments; `incident` → incident_service/evidence_reference/hypothesis/incident_change; `hypothesis` → hypothesis_evidence_link. Prototype behavior must be explicit per relationship: `RESTRICT` for shared master/reference rows and owned-child cascade/transaction deletion for incident-owned rows. No physical DDL is specified here.
- **Evidence deletion:** Restring deletion while hypothesis evidence links exist, or delete dependent links and evidence in one controlled application transaction; never leave dangling evidence IDs in hypothesis claims.
- **Nullability:** Missing service/environment association remains representable on evidence/changes/deployments/commits/configuration where the source or dependency has no local service row; time-window endpoints must be both-or-neither and ordered; optional descriptions/metadata are nullable.
- **Immutability:** Historical commit/deployment/change source rows should be append-only or restrict updates in the prototype; evidence reference rows should preserve source identifiers and provenance rather than silently mutating IDs.
- **Retention/backup/restore:** Not implemented or specified by this contract; listed below as unresolved design choices.

## 10. Unresolved design choices

1. **Surrogate key type:** numeric bigint versus UUID; external-ID mapping is required either way. Decide during P1B-011 with measurement/simplicity evidence.
2. **Change ID uniqueness scope:** unique per project versus per environment/incident; fixture `change_id` readability is case-scoped in practice but deployments are environment-scoped. P1B-011 must choose and document the constraint.
3. **Configuration representation:** keep configuration as `evidence_reference` rows with `evidence_type=configuration` + bounded metadata versus adding `configuration_record` with snapshot history/joins.
4. **Causal chain representation:** relationally modeled causal links/evidence edges versus bounded JSON structure; the minimum contract keeps support/contradiction relationships relational, and causal-chain modeling can be added in P1B-011/Phase 2 based on query needs.
5. **ServiceDependency inclusion:** whether the initial P1B-011 prototype seeds dependency edges or handles them as future Phase 2 topology data; the nullable external-target design is the safe candidate.
6. **Incident lifecycle/status:** whether the prototype models lifecycle transitions or leaves incident status minimal/absent; P1B-001 does not authorize lifecycle implementation.
7. **Evaluator-only storage boundary:** where/whether P1B-011 stores fixture ground truth/answer-key/impact metadata outside investigator-visible tables. This contract requires only that it is not exposed as investigator-visible runtime evidence.
8. **Retention, deletion, backup/restore, encryption/redaction, audit, load profile, and partitioning:** required before any future persistence phase, but explicitly out of scope for P1B-001 and not solved by this logical contract.
9. **Multi-tenancy/identity/authorization:** not implemented or claimed; future tenancy/query isolation and user identity must be designed before durable multi-user storage.
10. **JSON index strategy and size/depth limits:** exact bounded-JSON limits and whether any GIN/expression index is justified must be measured in P1B-011; unbounded JSON remains prohibited.

## 11. P1B-011 measurement hooks

This contract is sufficient for P1B-011 to generate reproducible synthetic rows and benchmark:

- **Transaction throughput:** atomic incident/evidence/hypothesis/link writes and rollbacks against ADR-0006's `>1k txn/sec`.
- **Join-heavy query latency:** incident→evidence→hypothesis→link and incident→service→change/deployment/commit queries against `<100 ms p99`.
- **Bounded JSON query latency:** allowlisted metadata/scalar extraction on identified rows against `<50 ms p99`.
- **Migration tooling:** SQLAlchemy/Alembic can be measured against these logical entities/relationships without this contract dictating physical DDL.

Measurements must record raw results, environment, load profile, commands, resource budgets, limitations, and repeatability as required by ADR-0006 and the roadmap. No measurement result or production-store selection is claimed by P1B-001.
