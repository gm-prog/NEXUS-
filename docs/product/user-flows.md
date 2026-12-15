# NEXUS User and Operator Flows

- **Status:** Current developer/operator flows exist; product UI and AI investigation flows are planned.
- **Last reviewed:** 2026-12-15.

This document distinguishes flows executable today from future product behavior. It does not claim that a web UI or investigator exists.

## Current contributor flow — validate the foundation

~~~text
Clone -> install pinned uv -> locked sync -> Ruff format/lint
  -> pytest -> benchmark list/validate -> wheel smoke -> exact-head CI review
~~~

Commands are in CONTRIBUTING.md and the development/release runbook. Expected result: all 22 fixtures validate; CLI output is deterministic; tests and wheel smoke pass. This is not AI quality evidence.

## Current Phase 1A flow — run synthetic scenarios

~~~text
Validate Compose and app lock -> start checkout-specific project
  -> wait for health/readiness -> inspect status -> trigger INC-001/005/006
  -> send traffic through loopback gateway -> inspect response and Collector
  -> reset -> repeat/full smoke -> stop only this project's resources
~~~

From repository root:

~~~bash
scripts/phase1a.sh validate
scripts/phase1a.sh up
scripts/phase1a.sh status
scripts/phase1a.sh run INC-001
scripts/phase1a.sh reset
scripts/phase1a.sh run INC-005
scripts/phase1a.sh reset
scripts/phase1a.sh run INC-006
scripts/phase1a.sh smoke
scripts/phase1a.sh logs
# Press Ctrl+C to stop following Collector logs, then run the next command.
scripts/phase1a.sh down
~~~

The demo is synthetic and bounded. Fixture facts, harness assumptions, and supplemental telemetry must retain distinct provenance. Collector failure must not rewrite the scenario's HTTP result.

## Future operator flow — evidence-backed investigation

~~~text
Incident reported/detected -> establish incident window and investigation cutoff
  -> collect and validate source evidence -> assemble service/dependency/change timeline
  -> identify supporting, contradicting, and missing evidence
  -> form falsifiable hypotheses -> deterministic read-only checks
  -> validate claims against retrievable evidence -> diagnosis OR explicit uncertainty
  -> human reviews conclusions and next steps
~~~

**Planned Phase 2–4.** Storage, incident detection, investigator tools, and agent execution do not exist in the current baseline.

Invariants:
- Never use evidence after the investigation cutoff or reveal ground truth.
- Do not convert chronology/correlation into unsupported causation.
- Keep symptom, contributing factor, trigger/change, and root cause distinct.
- Show source, timestamp, scope, and provenance for each evidence claim.
- Preserve contradictory and missing evidence.
- Model output cannot authorize tools or production mutation.

See evidence-model.md, incident-lifecycle.md, data-flow.md, and permission-model.md.

## Future evaluation/reviewer flow

~~~text
Frozen scenario snapshot -> allowlisted investigator view -> bounded read-only run
  -> validate evidence references and time integrity -> version result/provenance
  -> evaluate against ground truth outside investigator context
  -> compare compatible versions -> review regressions and qualitative output
~~~

Evaluation design is a Phase 4 entry checkpoint. No evaluator/scorer or benchmark accuracy baseline exists.

## Future remediation flow — separate from investigation

~~~text
Human reviews proposal -> sandbox without production credentials
  -> apply patch only inside sandbox -> bounded tests and scans
  -> reproducible artifacts/audit -> human reviews package
  -> separately authorized Phase 8 provider boundary may create feature branch/PR
  -> human merges under normal protection rules
~~~

The roadmap intends sandboxed remediation for Phase 7 and remote provider writes for Phase 8; ADR-0015 proposing this sequence remains Proposed. Tests passing does not grant write permission. Agents must never merge protected branches.

## Failure and abstention behavior

| Condition | Required behavior |
|---|---|
| Missing/stale telemetry | Report evidence gap; do not infer |
| Evidence after cutoff | Exclude from investigator view and retain reason |
| Source unavailable | Bounded partial/failure result; no fabricated response |
| Conflicting observations | Present both and preserve uncertainty |
| Unknown/untrusted identifier | Reject/quarantine at validation boundary |
| Tool denied by policy | Record denial; do not retry with broader privilege |
| Invalid evidence ID from model | Reject claim or require deterministic verification |
| Sandbox/provider unavailable | Stop safely; no production fallback |

No web UI, navigation model, screen implementation, or frontend framework currently exists. Phase 3 should convert the future operator flow into reviewed wireframes and screen-level tests. See UX-design-brief.md.
