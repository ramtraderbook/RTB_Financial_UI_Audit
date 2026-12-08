# Audit report

## Coverage
- Scope and method; modules, screens, states, browsers and viewports evaluated:
- List all nine [scorecard dimensions](../references/scorecard.md) and every [required methodology check](../references/audit-methodology.md#coverage-checklist): `verified` (evidence), `partial` (what is missing), `not checked` (reason), or `not applicable` (reason).
- Coverage: <verified applicable checks / planned applicable checks> = <%>; disclose counts and justified exclusions. If no checks apply, report coverage as unavailable. Partial and not-checked checks remain in the denominator.

Do not invent scores, test results or evidence. P0 blocks approval regardless of score. Exclude sensitive data from captures, reports and logs. Request approval before any project fix.

## Executive summary
- Project, audience, scope, date, mode and environment:
- Outcome, principal risks and limitations:

## Dependency inventory
| Dependency/tool | Source | Effective version/commit | Used for | Availability/limitations |
|---|---|---|---|---|

## Scorecard
Record the profile and justified weights (sum 100). Grade 0–100 only when supported; mark unevaluated rather than inventing a score. A score is final/complete only if every required check is verified or explicitly not applicable with a reason. Otherwise label any score provisional with coverage; do not present the report as complete. Quick mode is a partial pass and never gives a final score.
| Category | Weight | Score / 100 or not evaluated | Evidence | Evaluated |
|---|---:|---|---|---|
| | | | | |

Interpretation: 95–100 excellent; 90–94 professional; 80–89 good, needs refinement; 70–79 needs improvement; below 70 major intervention. Internal target: at least 90 without critical defects; not a certification.

## Prioritized findings and proposals
Use [issue-template.md](issue-template.md) for each finding; distinguish verified, hypothesis and subjective. List P0–P3, technical and visual evidence, root cause, recommended fix, expected impact, risk and effort. Log data anomalies separately for domain review; never change formulas as a visual fix.

## Reference captures and technical evidence
- Capture locations, date, browser, viewport, theme, data and reproducibility conditions:
- Code locations, measurements, tool outputs and limits:

## Verification plan
- Proposed acceptance tests, data-fidelity and regression checks, capture conditions and responsible owner:
- Risks, effort, dependencies and unresolved questions:

## Approval request
Approve which specific proposed fixes, if any? Do not modify the application before approval.

## Missing checks
For an incomplete audit, list each partial or not-checked check and offer to complete it.
