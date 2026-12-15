# NEXUS UX Design Brief

- **Status:** Future Phase 3 experience principles; no UI implemented.
- **Last reviewed:** 2026-12-15.
- **Brand:** NEXUS remains a working codename; visual identity is not approved.

## Experience objective and users

Help engineers understand incident evidence quickly without hiding uncertainty or overstating system knowledge. Primary user hypothesis: on-call engineers, SREs, platform engineers, and service developers operating under time pressure. Validate this through research before freezing interaction patterns.

## Core principles

1. Evidence before explanation: show source observations, timestamps, scope, provenance beside conclusions.
2. Make uncertainty visible: distinguish observed, inferred, contradicted, unknown, and insufficient evidence.
3. Show supporting and contradicting evidence with equal prominence.
4. Preserve time: expose incident window, investigation cutoff, event time, collection time, and timezone.
5. Separate correlation from causation: nearby changes are candidates until evidenced.
6. Keep each claim's source one action away.
7. Use progressive disclosure for raw attributes, queries, and diagnostic detail.
8. Make human control and read-only versus privileged actions unambiguous.
9. Surface partial failures, stale sources, and unavailable integrations.
10. Make the experience accessible; never use color alone to convey state.

## Candidate information architecture (not committed screens)

| View | User question | Candidate content |
|---|---|---|
| Incident overview | What is affected? | Incident status, time window, services, data freshness |
| Timeline | What happened, in what order? | Telemetry, config/deployment/commit events, timestamps, provenance |
| Service topology | Which dependencies matter? | Service nodes, dependency edges, observed vs inferred links |
| Evidence detail | What supports this claim? | Source record, query/reference, attributes, time, limitations |
| Investigation journal | How did reasoning change? | Hypotheses, checks, results, support/contradiction, audit |
| Change comparison | What changed near onset? | Code/config diff, source identity, timing |
| Review package | What is proposed and verified? | Later-phase diff, sandbox tests/scans, artifacts, human decision |

Do not build every view automatically. Validate usefulness, data availability, and feasibility first.

## Interaction/content rules

- Use explicit evidence states supported by the underlying contract.
- Keep raw measurement and interpretation distinct; label synthetic values.
- Display units, aggregation window, denominator/sample count where available, and freshness.
- Explain why evidence was excluded due to cutoff.
- Never display a generated causal chain as established fact without validated links.
- Every long-running action needs running, complete, partial, timed-out, and failed states.
- Make source identifiers and timestamps easy to copy without exposing secrets.

## Visual direction intentionally open

Do not freeze palette, fonts, logo, illustration, or animation yet. No validated brand, customer research, or frontend stack exists. In Phase 3 explore options against evidence density, legibility, themes, color vision, and high-pressure incident use. Prefer calm, information-dense visual language over decorative dashboard tiles.

## Accessibility baseline

Target WCAG 2.2 AA for future UI, including manual keyboard and screen-reader testing plus automated checks. This is a design target, not a present conformance claim. Recheck requirements at Phase 3.

Reference: https://www.w3.org/TR/WCAG22/

## UX validation gate

Before Phase 3 completion:
- Test core investigation tasks with representative engineers and synthetic cases.
- Verify users can distinguish observation, inference, contradiction, and missing evidence.
- Ensure every displayed evidence claim opens its source.
- Verify incident window/cutoff comprehension.
- Test keyboard, focus, semantics, contrast, zoom, responsive behavior, and assistive technology.
- Record findings and feed unresolved issues to the backlog.

Related: PRD.md, user-flows.md, evidence-model.md, roadmap.md.
