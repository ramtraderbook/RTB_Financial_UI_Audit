# RTB_Financial_UI_Audit

A portable orchestrator for evidence-based financial UI audits across Codex, Claude Code, Pi and Gentle Shell. Start with the [skill README](rtb-financial-ui-audit/README.md) for usage, dependencies, maintenance and limitations.

## Repository layout

- `rtb-financial-ui-audit/` — canonical skill, manifest, references, profiles, templates and maintenance scripts.
- `tests/` — automated tests, outside the skill directory.
- `odd/` — local, gitignored task documentation.

External skill copies, secrets and financial data are not committed. Runtime state and backups are kept outside the repository.

## Development

From the repository root, inspect the maintenance CLI and run tests:

```bash
python rtb-financial-ui-audit/scripts/rtb_ui_update.py --help
python -m unittest discover -s tests -v
```
