# Evidence-led audit methodology

## Discover the actual project

- [ ] Identify the current repository and read applicable AGENTS.md, CLAUDE.md and relevant documentation.
- [ ] Locate PRODUCT.md and DESIGN.md when present.
- [ ] Identify product goals and intended users.
- [ ] Inventory modules and routes, frontend technologies and chart libraries.
- [ ] Identify components, design tokens and existing tests.
- [ ] Identify operating constraints and local, demo or test execution.
- [ ] List functionality that must be preserved and select the audit scope.

Use actual code and project documentation as truth. RTB profiles are guides, not immutable architecture descriptions; adapt to current project changes.

## Phases 0–10

| Phase | Inputs and action | Output / evidence |
|---|---|---|
| 0 Preflight | Identify, check, install/update per policy; record versions | Status, issues, sources, effective versions and coverage gaps |
| 1 Context | Discover users, goals, modules, technology and constraints | Selected screens, scope and preservation constraints |
| 2 Baseline | Open safely; capture relevant data and interaction states before edits | Screenshots and reproducibility metadata |
| 3 Visual | Load relevant real skills; assess hierarchy, typography, color, spacing, density, tables and charts | Visual findings linked to captures |
| 4 Technical | Inspect DOM, CSS, components, accessibility, responsive behavior and performance | Technical evidence and code locations where possible |
| 5 Financial | Apply the selected profile and financial fidelity checks | Data and financial visualization findings |
| 6 Consolidate | Deduplicate; assess root cause, impact, severity and effort | Prioritized findings with confidence classification |
| 7 Report | Present results before code changes; seek approval | Report and explicit approved correction scope |
| 8 Fix | Only fix approved items in small, reversible increments | Changed files and trace to approval |
| 9 Verify | Repeat relevant checks and compare baselines and represented data | Actual results, before/after evidence and regressions |
| 10 Final | Summarize actual changes and checks | Evidence, scores when supported, pending items and limitations |

Audit-only modes stop before application edits; verification checks without editing.

## Capture protocol

- [ ] Capture before any modification in a safe environment at 1920 × 1080, 2560 × 1440, 1440 × 900 and 1366 × 768 as relevant; add mobile viewports when appropriate and adapt to the product.
- [ ] Capture relevant interaction and data states. Record viewport, browser, theme, date and data set, plus state and environment needed to reproduce.
- [ ] Freeze data, time and state when possible; use historical data, snapshots or deterministic replay. Disclose uncontrolled changes; normal market movement is not necessarily a visual regression.
- [ ] Supplement DOM inspection with real captures, visual tests and appropriate profiling: Canvas, WebGL and SVG defects may not be detected by DOM-only tooling.
- [ ] Scrub sensitive information from captures and evidence.

## Coverage checklist

For `audit` and `deep`, start the report with Coverage. List each of the nine [scorecard](scorecard.md) dimensions and each check below, plus every other applicable check in this methodology and the selected scope. Give each a status: `verified` with evidence, `partial` with what is missing, `not checked` with a reason, or `not applicable` with a reason. Do not infer verification from a tool being available.

- Project discovery: repository, instructions, product goals and users, modules and routes, technologies and charts, components and tokens, tests, operating constraints, preservation requirements and scope.
- Preflight: dependency status, sources, issues and effective versions.
- Baseline: safe before captures and reproducibility metadata; data, time and state control; sensitive-data scrubbing; DOM and rendered Canvas, WebGL or SVG evidence as applicable.
- Visual and technical review: hierarchy, typography, color, spacing, density, tables, charts, DOM, CSS and components; selected profile and financial standards.
- Interaction states: sorting, hover, focus and keyboard operation where applicable.
- Themes: light and dark when the product supports them.
- Accessibility: axe-core automated checks and manual contrast review.
- Responsive widths: 1920 × 1080, 2560 × 1440, 1440 × 900 and 1366 × 768 as relevant, plus mobile where appropriate.
- Performance: actual measurement or profiling.
- Financial fidelity: verify displayed data against its payload or source.
- Consolidation: deduplication, root cause, impact, severity, effort, confidence and evidence classification.

Percentage = verified applicable checks / planned applicable checks × 100; exclude only checks explicitly marked not applicable with a reason. Disclose counts and exclusions; if no checks are applicable, report coverage as unavailable rather than inventing a percentage. Partial and not-checked checks remain in the denominator. A final/complete score requires every required check verified or explicitly not applicable with a reason; otherwise any score is provisional with coverage, and the report ends with missing checks and an offer to complete them. `quick` is a partial pass and never gives a final score.

## Tool routing

| Need | Route and limitation |
|---|---|
| Browser inspection | Prefer Chrome DevTools MCP for rendered page, DOM, styles, dimensions, console and profiling; if unavailable use Playwright; otherwise use available browser tooling and disclose limitations. |
| Functional and visual verification | Use Playwright or existing equivalent for interactions, responsive captures and comparison. |
| Accessibility | Use axe-core when available plus manual checks; a clean automated result does not establish WCAG conformance. |

## Findings and verification

Deduplicate observations referring to the same defect without increasing severity merely because several tools found it. Label each as **verified** (supported by reproducible evidence), **hypothesis** (plausible but unconfirmed) or **subjective** (recommendation or preference); state confidence and missing evidence.

After changes, run relevant build, type checking, lint, existing unit tests, functional tests, interaction tests, visual tests, screenshot comparison, accessibility, responsive, performance and displayed-data fidelity checks. Use previously approved visual baselines and reproducible capture conditions. Never auto-update snapshots to make a test pass; review and approve a difference before it becomes a new baseline. A code change alone does not establish a fix: report actual verification evidence or mark it unverified.
