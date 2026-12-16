# NEXUS Documentation Map

**Baseline:** 2026-12-15. **Implemented:** Phase 0 benchmark foundation, bounded Phase 1A local synthetic demo, and the INC-002 Phase 1B scenario slice. Phase 1/1B remain partial and in progress. NEXUS remains pre-alpha; no production deployment or customer-facing UI is claimed.

## Ten-document operating model

The ten-document framework is a coverage model, not a reason to duplicate existing material.

| # | Concern | NEXUS source of truth | State |
|---:|---|---|---|
| 1 | Product requirements | [PRD](product/PRD.md) | Added |
| 2 | Technical requirements | [TRD](architecture/technical-requirements.md), accepted ADRs | Added |
| 3 | User/system flows | [Flows](product/user-flows.md), [incident lifecycle](architecture/incident-lifecycle.md), [data flow](architecture/data-flow.md) | Added/linked |
| 4 | UX brief | [UX brief](product/UX-design-brief.md) | Added; no UI implied |
| 5 | Data/schema | [Contract inventory](architecture/data-contracts-and-schema-inventory.md), [domain model](architecture/domain-model.md), [Phase 1B relational contract](architecture/phase-1b-relational-contract.md), [schema strategy](architecture/schema-strategy.md), `benchmarks/schema/` | Added/linked; no DB implied |
| 6 | API/integrations | [API specification](integrations/API-integration-spec.md) | Added; current demo only |
| 7 | Security/access | [SECURITY.md](../SECURITY.md), [threat model](security/threat-model.md), [permission model](security/permission-model.md) | Existing documents remain authoritative |
| 8 | AI coding rules | [AGENTS.md](../AGENTS.md), [Claude](../CLAUDE.md), [Copilot](../.github/copilot-instructions.md) | Added |
| 9 | Feature backlog | [Phase 1B backlog](development/feature-backlog.md), [roadmap](development/roadmap.md), [Phase 1B scenario matrix](development/phase-1b-scenario-matrix.md), [P1B-002 status](development/phase-1b-002-status.md), [P1B-003 status](development/phase-1b-003-status.md), [P1B-004 status](development/phase-1b-004-status.md) | Added |
| 10 | Test/release runbook | [Runbook](operations/development-and-release-runbook.md), [testing strategy](development/testing-strategy.md) | Added; no deployment environment exists |

## Source-of-truth and status rules

1. Executable source, schemas, lockfiles, tests, and workflow configuration establish what the current revision does.
2. Accepted ADRs establish architecture decisions; Proposed ADRs are not settled.
3. Phase status reports establish what was verified, at which exact SHA and environment.
4. The roadmap establishes planned work and gates; it does not prove implementation.
5. PRD/TRD/flows/UX/backlog/runbook describe intent or procedure and cannot override implementation evidence.
6. External references inform decisions; they do not establish NEXUS compliance.

Label claims as implemented and verified, implemented but not fully verified, proposed, planned, or not in scope. A checkbox or document is not acceptance evidence.

## Change control

- Update the owning document in the same PR as a material behavior, schema, phase, security, or operational change.
- Create/update an ADR for an architectural selection, security boundary, durable contract, or costly-to-reverse dependency.
- Link requirements and backlog items to tests, CI, or runtime evidence.
- Preserve historical status meaning; add dated corrections instead of silently rewriting past claims.
- Avoid duplicate source-of-truth tables. Link to the owning document.
- Review links, status, and standards at phase gates.

## External references

These inform this baseline; they are not certifications or claims of conformance:

- [Atlassian PRD guidance](https://www.atlassian.com/agile/product-management/requirements)
- [C4 model](https://c4model.com/diagrams)
- [NIST SP 800-218 SSDF 1.1](https://csrc.nist.gov/pubs/sp/800/218/final)
- [Microsoft SDL threat modelling](https://www.microsoft.com/en-us/securityengineering/sdl/threatmodeling)
- [OWASP ASVS 5.0.0](https://asvs.owasp.org/) and [OWASP API Security Top 10](https://owasp.org/www-project-api-security/)
- [OpenAPI 3.2.1](https://spec.openapis.org/oas/v3.2.1.html)
- [OpenTelemetry OTLP](https://opentelemetry.io/docs/specs/otlp/)
- [NIST AI RMF GenAI Profile](https://www.nist.gov/publications/artificial-intelligence-risk-management-framework-generative-artificial-intelligence) and [OWASP LLM Application Top 10 (2026)](https://genai.owasp.org/resource/owasp-genai-llm-top-10-2026/); [OWASP Top 10 for Agentic Applications (2026)](https://genai.owasp.org/top-10-for-agentic-applications-2026/); [OWASP Agent Control Standard](https://genai.owasp.org/resource/agent-control-standard-acs/)
- [W3C WCAG 2.2](https://www.w3.org/TR/WCAG22/)
- [Google SRE launch checklist](https://sre.google/sre-book/launch-checklist/)
- [GitHub Copilot custom instructions](https://docs.github.com/en/copilot/concepts/prompting-and-context/custom-instructions)

Recheck standards and tooling compatibility before adoption.
