---
name: rtb-financial-ui-audit
description: "Trigger: financial dashboard UI audit, auditoría visual, dashboard financiero, trading, backtesting, Monte Carlo, walk forward, order flow, footprint, heatmap, DOM, RTB-MT5, RTB-Flow, RTB-Flow Public. Orchestrate audit, quick, deep, fix, verify, maintenance, doctor and design-system modes."
metadata:
  display_name: RTB_Financial_UI_Audit
  version: "0.1.0"
---

## Activation Contract

Audit financial interfaces and dashboards across projects; use the actual project and its users as the source of truth. Modes are skill arguments, not native commands:
- Codex: `$rtb-financial-ui-audit audit`
- Claude Code: `/rtb-financial-ui-audit audit`
- Pi/Gentle Shell: `/skill:rtb-financial-ui-audit audit`

## Hard Rules

- `audit` (default), `quick`, `deep`, and `design-system` never edit application code. Present findings before seeking approval.
- `fix` changes only explicitly approved items; `verify` only checks. Maintenance is separate from application edits.
- Preserve calculations, trading strategies, statistical and backtesting algorithms, order execution, risk, cache, data construction, databases, API contracts, sources, paper/live logic, production configuration, credentials, data fidelity and cross-mode determinism. Stop and propose separately if a fix needs a protected layer. No real trades, material rounding, or hiding negative values, uncertainty or risk.
- Resolve and READ each selected external skill's actual SKILL.md; a name or summary is not execution. Pass exact paths to subagents. Do not copy external instructions into this skill.
- Resolve conflicts in this order: data integrity and fidelity; preservation of functionality; security and project constraints; financial usability; accessibility and legibility; project design system; performance; aesthetic preferences. Deduplicate findings without inflating severity.

## Argument parsing

Parse `<mode> [target] [--policy auto-safe|check-only] [--profile <profile>] [--apply]`; default mode is `audit`, default policy is `auto-safe`. `maintenance --apply` selects managed updates. `--apply` is honoured only under auto-safe; with check-only, report and do not update. Treat the target and profile as audit scope, not commands; ask for clarification when ambiguous.

## Decision Gates

| Argument | Scope |
|---|---|
| audit | Full read-only application audit |
| quick | One screen or component |
| deep | Multiple modules and states |
| fix | Approved corrections only |
| verify | Check corrections, data and regressions only |
| maintenance | Check dependency sources, updates and compatibility |
| maintenance --apply | Apply permitted managed-dependency updates |
| doctor | Diagnose configuration, paths and dependencies |
| design-system | Document and assess; propose, do not automatically modify |

Select only relevant dependencies; verify their real installed scope before use:

| Phase | Orientative selection |
|---|---|
| Context and visual design | gentle-ui-design, ui-ux-pro-max |
| Visual critique and consistency | impeccable-design-polish, design-taste-frontend; minimalist-ui for controlled noise reduction |
| Technical review | web-design-guidelines |
| Independent review | design-review |
| Financial charts | visualization; use library-neutral principles where not using Plotly |

Browser evidence: Chrome DevTools or Playwright; use axe-core when available. Record unavailable tools and coverage limitations.

## Execution Steps

0. Preflight: run `python <skill-dir>/scripts/rtb_ui_update.py status --json` (or `doctor`) from the audited project root, or pass `--project <frontend dir>`, then `check` under auto-safe or `check --policy check-only` under check-only. Treat project-level tools as facts specific to that project, not global availability. Under auto-safe, `update` also installs missing required dependencies from verified sources and updates approved managed dependencies without local modifications, warnings or incompatibilities; check-only never changes dependencies. `gentle-ui-design` comes with Gentle Shell (gentle-pi) and is maintained through that package. Offline, use the last validated local versions and disclose that updates could not be checked. Missing optional dependencies never block; identify what a missing essential tool prevents verifying. Reuse a recent verifiable result in the same session when applicable. Load [dependency management](references/dependency-management.md).
1. Discover project, users, modules, technologies, tests, constraints and protected behavior; select a profile.
2. Safely capture reproducible before evidence and relevant states.
3. Review visual design using selected loaded skills.
4. Inspect implementation, accessibility, responsive behavior and performance.
5. Apply financial standards and project profile.
6. Deduplicate findings; distinguish evidence, hypotheses and subjective recommendations.
7. Report priorities, evidence and limitations; obtain approval before application changes.
8. Only in fix mode, implement approved, incremental, reversible changes.
9. Verify relevant tests, before/after captures and data fidelity; never auto-update snapshots.
10. Report actual results, scores where supported, remaining issues and limitations.

For `status --json`, read each selected dependency's `deps[].resolved_path` SKILL.md; inspect status and issues first. Do not execute unreviewed sources. Use `python <skill-dir>/scripts/rtb_ui_update.py <status|doctor|check|update|update-all|rollback> [--json] [--dry-run] [--project <dir>] [--no-probes] [--offline] [--max-age <minutes>] [--policy auto-safe|check-only]`; doctor exits 1 on issues. `check` compares Skills CLI lock hashes with GitHub trees and can reuse a recent result with `--max-age`. `update` applies eligible available updates with backups, validation and an exclusive lock; `--policy check-only` checks without updating. `update-all` is explicit and updates global Skills CLI skills; `rollback [<dep>] [--to <timestamp>]` lists or restores backups. Bash, PowerShell and cmd wrapper scripts are provided.

## Output Contract

For every `audit` and `deep` report, start with a Coverage block listing all nine scorecard dimensions and every required methodology check as `verified` (evidence), `partial` (what is missing), `not checked` (reason), or `not applicable` (reason). Count only verified applicable checks in the coverage percentage; exclude justified not-applicable checks and disclose the denominator. A score is final/complete only when every required check is verified or explicitly not applicable with a reason. Otherwise label any score `provisional` with the coverage percentage, never present the report as complete, and end with the missing checks and an offer to complete them. `quick` is always a partial pass and never has a final score. Follow the [methodology](references/audit-methodology.md) and [report template](templates/audit-report.md) for the checklist.

Use Markdown: coverage first for `audit` and `deep`, then executive summary, dependency versions, prioritized findings with evidence and confidence, risks, effort, unevaluated areas and verification plan. After fixes include changed files, actual tests, before/after evidence, regressions and pending work. JSON is optional; never invent scores or test results.

## References

Load only what the task needs:
- [Methodology](references/audit-methodology.md), [financial standards](references/financial-ui-standards.md), [safety](references/security-and-safety.md)
- [Dependency management](references/dependency-management.md), [agent compatibility](references/agent-compatibility.md), [design system](references/design-system.md), [scorecard](references/scorecard.md)
- Profiles: [RTB-MT5](profiles/rtb-mt5.md), [RTB-Flow](profiles/rtb-flow.md), [RTB-Flow Public](profiles/rtb-flow-public.md), [generic](profiles/generic-financial-dashboard.md).
- Templates: [audit](templates/audit-report.md), [maintenance](templates/maintenance-report.md), [verification](templates/verification-report.md), [issue](templates/issue-template.md), [JSON schema](templates/audit-report.schema.json).
