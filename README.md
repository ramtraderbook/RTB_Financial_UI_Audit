# RTB_Financial_UI_Audit

A portable orchestrator for evidence-based financial UI audits across Codex, Claude Code, Pi and Gentle Shell. Start with the [skill README](rtb-financial-ui-audit/README.md) for usage, dependencies, maintenance and limitations.

## First-time setup

Clone this repository, then from its root install the skill and check its configuration:

```bash
git clone https://github.com/ramtraderbook/RTB_Financial_UI_Audit.git
cd RTB_Financial_UI_Audit
python rtb-financial-ui-audit/scripts/rtb_ui_update.py install
rtb-ui-update doctor
```

Ensure the installer's shim directory (default `~/bin`) is on `PATH`; otherwise use the Python script to run `doctor`. To remove the installation, run `rtb-ui-update uninstall`. For install and uninstall options, see the [skill README](rtb-financial-ui-audit/README.md#terminal-maintenance).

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

## License

MIT — see [LICENSE](LICENSE).
