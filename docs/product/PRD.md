# NEXUS Product Requirements Document

- **Status:** Product-direction baseline; not a launch approval.
- **Last reviewed:** 2026-12-15.
- **Stage:** Pre-alpha. Current implementation is Phase 0 plus the Phase 1A synthetic local demo.
- **Working name:** NEXUS; naming remains unresolved under ADR-0007.

## Product statement

NEXUS is intended to help software engineers investigate incidents by turning runtime telemetry and engineering-change history into reproducible, evidence-backed investigations. It should show what is observed, what supports or contradicts a hypothesis, what remains unknown, and what would verify an explanation. A later phase may help validate a proposed fix in an isolated environment with explicit human oversight.

**Promise:** make technical investigation more traceable and reproducible, not claim to be an autonomous SRE that always knows the root cause.

## Intended users and problem hypotheses

| User hypothesis | Job to be done | Problem to validate |
|---|---|---|
| On-call / SRE / platform engineer | Identify impacted services, sequence events, evaluate causes, and determine next checks | Evidence is fragmented across tools and time-consuming to correlate |
| Service developer | Understand whether a failure relates to code, configuration, deployment, or dependency change | Ownership and change context are split across systems |
| Engineering/platform lead | Review investigation quality and defensibility | Provenance, uncertainty, and auditability are hard to assess |

These are hypotheses, not validated customer research. No validated segment, paid-market positioning, or productivity outcome is claimed.

## Goals

1. Preserve incident evidence with source, timestamp, service, environment, and provenance.
2. Correlate evidence deterministically before model interpretation.
3. Keep supporting and contradicting evidence equally visible.
4. Enforce investigation cutoffs and exclude evaluator-only answers.
5. Allow uncertainty and abstention rather than forcing a diagnosis.
6. Keep investigation read-only; isolate future remediation and require human review.
7. Measure usefulness against frozen benchmark scenarios before claiming accuracy.

## Non-goals and current absences

No production telemetry ingestion, durable telemetry or application-state database, AI investigator, model runtime, RAG/knowledge graph, scoring runner, web UI, real provider integration, production command execution, autonomous remediation, remote Git writes, multi-tenancy, SSO, billing, compliance certification, SLO, cloud deployment, or production hosting choice is implemented.

## Phase scope

| Phase | Outcome | Status |
|---|---|---|
| 0 | Benchmark schemas, 22 incident fixtures, validation CLI, tests, CI | Implemented and verified |
| 1A | Synthetic local demo for INC-001/005/006; four app services, PayCo mock, ephemeral Collector | Implemented; PR #4 merged; post-merge CI passed |
| 1B | Full eleven-service topology, INC-001…INC-010, mapped telemetry and storage measurement prototypes | Planned |
| 2 | Durable ingestion/storage and deterministic evidence correlation | Planned; storage decision follows Phase 1B measurements |
| 3 | Incident detection and initial UI | Planned |
| 4 | Bounded read-only AI investigator and audit trail | Planned |
| 5–6 | Repository intelligence, memory, evaluation hardening | Planned |
| 7–8 | Isolated remediation, then separately gated Git-provider integration | Planned |
| 9 | Self-observability and justified advanced capabilities | Planned |

The roadmap is authoritative for prerequisites and phase gates. This PRD does not authorize starting a new phase.

## Product requirements and evidence

| ID | Requirement | Acceptance evidence | Phase |
|---|---|---|---|
| NXR-001 | Keep fixture ground truth separate from investigator-visible projection | Schema, projection, temporal-integrity, negative tests | 0 |
| NXR-002 | Run supported demo scenarios deterministically and reset/repeat | Scenario tests, Compose/Collector smoke | 1A |
| NXR-003 | Separate fixture facts, harness assumptions, supplemental signals | Provenance map and tests/review | 1A+ |
| NXR-004 | Map all ten incidents to correct service roles and signal evidence | Case-level mapping and verified assertions | 1B |
| NXR-005 | Measure storage candidates before production selection | ADR-0006 measurement battery and ADR update | 1B |
| NXR-006 | Preserve evidence source references and cutoffs in query/bundle APIs | Contract, temporal, integration tests | 2+ |
| NXR-007 | Expose timeline, topology, evidence, and changes accessibly | Usability tests and accessibility verification | 3 |
| NXR-008 | Validate model claims and allow uncertainty | Grounding, anti-leakage, abstention evaluation | 4+ |
| NXR-009 | Keep investigator tools read-only and runtime-authorized | Negative authorization and audit tests | 4 |
| NXR-010 | Run remediation only in isolated sandbox with review package | Isolation, policy, artifact tests | 7 |
| NXR-011 | Restrict provider writes to human-approved feature branch/PR operations | Approval, least-privilege, audit tests | 8 |

A requirement is not complete because a document or checkbox exists. Completion requires reviewed acceptance evidence.

## Quality attributes

- Correctness/provenance: all claims link to retrievable evidence; synthetic assumptions are labelled.
- Reproducibility: record inputs, versions, scenario and test outcomes.
- Temporal integrity: respect investigation cutoff; exclude evaluator-only content.
- Security: validate trust boundaries, minimize privilege, redact secrets.
- Reliability: define timeouts, bounded retries, backpressure and cleanup for integrations.
- Auditability: record actor, policy, evidence, approval, and outcome in future privileged workflows.
- Performance: use ADR-0006 prototype measurements; thresholds are not current SLAs.
- Accessibility: target WCAG 2.2 AA for a future UI; no current conformance claim.
- Maintainability: modular monolith first; split services only when justified by evidence.

## Success and evaluation

Today, success means meeting phase exit criteria and demonstrating reproducible, evidence-grounded behavior. Future benchmark metrics are targets until a separately authorized evaluator is implemented and run. Do not claim diagnosis accuracy, production readiness, or user productivity improvement from fixture validation or the Phase 1A demo.

## Open questions

- Validate user workflow and willingness-to-use before Phase 3 scope is frozen.
- Resolve public product naming via ADR-0007.
- Keep ClickHouse and PostgreSQL as Phase 1B prototypes pending ADR-0006 measurements.
- Select frontend, hosting, and model provider only when their phases and requirements are authorized.
- Define retention, deletion, tenancy, and identity before durable multi-user storage.

See [documentation map](../README.md), [TRD](../architecture/technical-requirements.md), [roadmap](../development/roadmap.md), [backlog](../development/feature-backlog.md), and accepted ADRs.
