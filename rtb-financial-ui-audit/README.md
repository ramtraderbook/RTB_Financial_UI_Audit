# RTB_Financial_UI_Audit

`rtb-financial-ui-audit` is a portable orchestrator for evidence-based audits of financial interfaces. It selects and reads external skills rather than replacing them, combines browser and code evidence, and protects financial logic and data. Audit modes do not change application code; fixes require explicit approval.

## Quick start

1. On a new machine, clone this repository and run from its root:

   ```bash
   git clone <repository-url> RTB_Financial_UI_Audit
   cd RTB_Financial_UI_Audit
   python rtb-financial-ui-audit/scripts/rtb_ui_update.py install
   rtb-ui-update doctor
   ```

   Ensure the installer's shim directory (default `~/bin`) is on `PATH`; otherwise run `python rtb-financial-ui-audit/scripts/rtb_ui_update.py doctor`. Verify discovery in a fresh or refreshed session. See [agent compatibility](references/agent-compatibility.md).
2. Start an audit from the target project:

   | Agent | Invocation |
   |---|---|
   | Codex | `$rtb-financial-ui-audit audit` |
   | Claude Code | `/rtb-financial-ui-audit audit` |
   | Pi / Gentle Shell | `/skill:rtb-financial-ui-audit audit` |

3. The skill runs dependency preflight, assesses the project and presents evidence and findings before proposing changes. Use `fix` only for approved corrections.

Modes are skill arguments, not native commands: `audit` (default), `quick`, `deep`, `fix`, `verify`, `maintenance`, `maintenance --apply`, `doctor`, and `design-system`. See [SKILL.md](SKILL.md) for scope and safety rules.

### Verified on this machine (2026-12-08)

Discovery was confirmed in Claude Code 2.1.337, Pi 1.7.0 and Gentle Shell. Codex 0.169.0 discovery was confirmed only with `codex exec -s danger-full-access`; its default elevated Windows sandbox fails before loading any skill with ``elevated Windows sandbox requires effective `:root` read access``. The unrestricted sandbox mode has security implications; use it only in a trusted environment. These results do not guarantee discovery on another machine.

## Architecture and dependencies

This repository's `rtb-financial-ui-audit/` directory is the canonical source. Global discovery uses links or Windows junctions into `~/.agents/skills/rtb-financial-ui-audit` and `~/.claude/skills/rtb-financial-ui-audit`; verify the active agent's discovery configuration rather than assuming a path is enabled. External skills remain independent: resolve and read their installed `SKILL.md` by path, never copy them into this repository. Local state, logs and backups live outside the repository in `~/.rtb-financial-ui-audit/`; `RTB_UI_AUDIT_HOME` overrides that location and `RTB_UI_AUDIT_USER_HOME` overrides home-relative roots.

| External skill | Upstream | Install / update mechanism |
|---|---|---|
| `gentle-ui-design` | [Gentle Shell](https://github.com/Gentleman-Programming/gentle-shell) | Bundled in `gentle-pi`; update the package via Gentle Shell, not Skills CLI |
| `impeccable-design-polish` | [nexu-io/open-design](https://github.com/nexu-io/open-design) | Skills CLI |
| `web-design-guidelines` | [nexu-io/open-design](https://github.com/nexu-io/open-design) | Skills CLI |
| `minimalist-ui` | [nexu-io/open-design](https://github.com/nexu-io/open-design) | Skills CLI |
| `design-review` | [nexu-io/open-design](https://github.com/nexu-io/open-design) | Skills CLI |
| `design-taste-frontend` | [nexu-io/open-design](https://github.com/nexu-io/open-design) | Skills CLI |
| `ui-ux-pro-max` | [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | Skills CLI |
| `visualization` | [atlassian-labs/data-visualization-skill](https://github.com/atlassian-labs/data-visualization-skill) | Skills CLI |

The manifest describes expected sources, not proof of installation. Run `status` and inspect the resolved paths and issues before loading selected skills. See [dependency management](references/dependency-management.md).

## Inspection tools

Chrome DevTools MCP is intended for Codex, Claude Code, Pi and Gentle Shell; Playwright MCP is available in the diagnosed Codex and Gentle Shell configurations. MCP setup is agent-specific: check actual configuration and session availability, and do not assume configuration for one agent enables another. Use Chrome DevTools or Playwright for browser evidence and disclose unavailable coverage.

When needed, install `@playwright/test` and `@axe-core/playwright` as devDependencies in the audited project, not production dependencies. Reuse an equivalent existing solution where possible.

## Terminal maintenance

After a PATH wrapper is installed, use `rtb-ui-update`; without one, replace it in the examples with `python <skill-dir>/scripts/rtb_ui_update.py`. Bash, PowerShell and cmd wrappers are also provided in `scripts/`.

| Command | Purpose |
|---|---|
| `rtb-ui-update install` | Install skill links and command shims |
| `rtb-ui-update uninstall` | Remove the managed installation |
| `rtb-ui-update status` | Inventory sources, resolved paths and availability |
| `rtb-ui-update doctor` | Diagnose issues; exits 1 when issues are found |
| `rtb-ui-update check` | Compare recorded hashes with upstream; report unknown when offline or requests fail |
| `rtb-ui-update update` | Update eligible managed dependencies with backups and validation |
| `rtb-ui-update update-all` | Explicitly update global Skills CLI skills; skips a global update when the manager confirms all tracked sources are current |
| `rtb-ui-update rollback [<dep>] [--to <timestamp>]` | List backups, or restore a dependency's selected or latest backup |

See the [per-command flag matrix](references/dependency-management.md#command-options) for supported options. `--project` enables project-level tool checks for `status` and `doctor`; `check --save-cache` explicitly saves an online check, and `--max-age` reuses a recent saved check when the lock is unchanged. Plain `check` does not write files. `check-only` does not update dependencies. Use `--dry-run` to preview changes. Review warnings, local modifications and compatibility before updating; `update` exits 3 on lock contention.

`install --force` replaces foreign discovery links and backs up then replaces foreign regular files at command-shim paths. It never replaces discovery directories or real skill folders. `install` and `uninstall` accept `--agent-dir <dir>` (repeatable) and `--bin-dir <dir>`. For example:

```bash
rtb-ui-update install --dry-run --agent-dir <dir> --bin-dir <dir>
rtb-ui-update uninstall --dry-run --agent-dir <dir> --bin-dir <dir>
```

Use the same custom directories when uninstalling. Use `<command> --help` for command-specific options, and consult the flag matrix for supported combinations.

### Recovery

Run `rtb-ui-update rollback` to list backups, then `rtb-ui-update rollback <dep> [--to <timestamp>]` to restore one; the current skill is backed up first. Check the restored skill and links before resuming. Keep any manual backups under `~/.rtb-financial-ui-audit/backups/manual/`; inspect and restore them manually when applicable. If `RTB_UI_AUDIT_HOME` is set, use its corresponding `backups/manual/` directory instead.

If shim installation fails due to permissions, check the reported directory or destination permissions, or use `install --bin-dir <writable-dir>`. A pending legacy shim recovery journal is reported by `status` and `doctor`; verify the named backup, copy it over the named shim, then delete the named journal manually. The protected shim cannot be replaced through an alias or with `--force`. If the journal is unreadable or malformed, existing launchers remain protected; missing launchers can be installed in an explicitly selected unrelated `--bin-dir` while the diagnostic remains visible.

### Refresh discovery

After installation or updates, use `/reload` or restart Pi/Gentle Shell, then `/skill-registry:refresh` as appropriate; alternatively run `gentle-ai skill-registry refresh` from the project. Start a new Claude Code or Codex session. Verify actual session discovery: refresh alone does not execute a skill.

## Limitations

- By default this tool tries Skills CLI `check` first and falls back to the GitHub trees API when the manager fails or does not report a source; `--policy check-only` uses GitHub directly without executing npx for `check`, `update`, and `update-all`; unauthenticated GitHub requests are limited to 60 per hour. Offline or failed checks are unknown, not up to date.
- Skills CLI can create separate per-agent copies on Windows. Divergent copies or stubs need attention and can block updates.
- `gentle-ui-design` is not natively available to Codex or Claude Code; resolve and load its actual package path where available.
- DOM-based inspection can miss Canvas and WebGL content; supplement it with screenshots, visual checks and profiling.
- A clean axe-core scan is not WCAG certification or proof of complete accessibility.

## Development

From the repository root, run the tests:

```bash
python -m unittest discover -s tests -v
```

See the [repository overview](../README.md) and [changelog](CHANGELOG.md).
