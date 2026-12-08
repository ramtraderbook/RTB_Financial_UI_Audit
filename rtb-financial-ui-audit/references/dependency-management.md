# Dependency preflight and maintenance

Run `python <skill-dir>/scripts/rtb_ui_update.py <command> [options]` using the supported options in the table below. For `status` and `doctor`, without `--project`, the current Git repository is detected when possible; dependencies, devDependencies and node_modules are inspected. `check` consults Skills CLI first and falls back to comparing lock hashes against GitHub trees; it does not write files by default; `check --save-cache` records online results in local state unless dry-run, and `--max-age` can reuse a recent result if the lock is unchanged. Offline or failed requests are reported as unknown. `update` backs up eligible skills, validates updates and restores failures; it exits 3 on lock contention. `--policy check-only` checks without updating. `update-all` is explicit and checks the manager first. When all tracked sources are confirmed current, it reports nothing to update without backups or a global update; otherwise it backs up discovered lock-tracked skills before invoking the global Skills CLI update. It refuses locally modified tracked skills with a recorded baseline unless `--force` is supplied; skills without a baseline are backed up and reported as `no_baseline (backup at <path>)`. `--dry-run` previews backups and refusals without invoking the manager. Other managers are reported as not covered. `rollback` lists backups; `rollback <skill> [--to <timestamp>]` backs up the current skill and restores a selected or latest backup. Bash, PowerShell and cmd wrapper scripts are provided. Local state, backups and logs are under `~/.rtb-financial-ui-audit/`, overridden by `RTB_UI_AUDIT_HOME`.

## Command options

All commands accept `-h` / `--help`, `--json` and `--dry-run`. Additional supported options are:

| Command | Additional options |
|---|---|
| `status` | `--offline`, `--project <dir>`, `--no-probes` |
| `doctor` | `--offline`, `--project <dir>`, `--no-probes` |
| `check` | `--offline`, `--max-age <minutes>`, `--save-cache` |
| `update` | `--offline`, `--max-age <minutes>`, `--policy auto-safe\|check-only` |
| `update-all` | `--offline`, `--policy auto-safe\|check-only`, `--force` |
| `install` | `--agent-dir <dir>` (repeatable), `--bin-dir <dir>`, `--force` |
| `uninstall` | `--agent-dir <dir>` (repeatable), `--bin-dir <dir>` |
| `rollback [<dep>]` | `--to <timestamp>` (requires `<dep>`) |

`--max-age` must be non-negative. `update-all --force` cannot be combined with `--policy check-only`. For install, `--force` replaces foreign discovery links and backs up then replaces foreign regular files at command-shim paths; discovery directories and real skill folders are never replaced.

## Shim recovery

When a bin directory prevents atomic replacement but an existing owned shim is writable, `install` can back it up under the state directory's `backups/shims/` and refresh it in place after verifying its identity, regular-file type and single-link count. This fallback does not apply to foreign shims. It writes and syncs `shim-recovery.json` in the state directory before writing the shim, and attempts to restore the original bytes if the write fails.

An interrupted refresh leaves the journal for recovery. `status` reports it and `doctor` diagnoses it; run `install` with the original `--bin-dir` to validate the journal and backup and restore the shim if needed. `install --dry-run` reports the planned recovery without performing it. If validation or recovery fails, installation reports failure; retain the journal and backup for inspection.

## Dependency recovery

On a rejected install, newly found wildcard matches are quarantined only when their full contents match the newly installed primary skill. Other matches are preserved and reported in `preserved_wildcard_matches`; pre-existing paths are not quarantined. Rejected files are retained under `backups/rejected-installs/`.

If persisting update state fails, `update --json` can report a per-dependency `state_error`, and `update-all --json` can report a top-level `state_error`. The redacted error describes the state-write failure; the update is treated as failed and recovery is attempted. Text output also reports the error. Check state-directory permissions and inspect recovery results before retrying.

Backups contain the canonical managed skill files, recorded agent copies and discovery links, metadata, and only that skill's redacted lock entry—not the full manager lock. Credential-like files and symlinks within skills are excluded. Full lock bytes are retained only in memory for automatic recovery during the current update. Explicit rollback restores the canonical folder and recorded copies, restores unredacted lock-entry values while retaining current values where the backup is redacted, and resets the content baseline. A real directory replacing a discovery link during a failed update is retained under `backups/replaced-links/<timestamp>/` before the link is recreated.

CLI probes are disabled by `RTB_UI_AUDIT_USER_HOME`, `--offline`, or `--no-probes` (also by `RTB_UI_AUDIT_NO_PROBES=1`). Redirecting only OS `HOME` or `USERPROFILE` does not disable probes.

A first non-dry-run `status` or `doctor` records the current bytes of discovered lock-tracked skills as their baseline; it cannot detect modifications made before that first baseline. Run `rtb-ui-update status` immediately after installing or updating skills.

## Each new audit

Reuse a recent verifiable result in the same session if applicable; otherwise:
1. Identify required and optional dependencies.
2. Check installation.
3. Check discovery by the active agent.
4. Verify original sources.
5. Check upstream updates.
6. Under auto-safe, install missing required dependencies only when sources are verified and approved.
7. Under auto-safe, update approved managed dependencies only when compatible and safe.
8. Validate resulting SKILL.md, references, scripts and links.
9. Detect conflicts, duplicates and local modifications.
10. Refresh registry when appropriate.
11. Record actual versions, hashes, sources, status and limitations.

Skills CLI may install independent per-agent copies. Identical copies are informational in status; divergent copies and stubs require attention and block updates. After an update, copies are rehashed and an unrefreshed copy is reported without deleting it; inspect the retained backup and resolve the divergence before further maintenance.

## Decision and safety gates

1. Run `status --json` (or `doctor`) first, then `check`; use `--dry-run` to preview.
2. Inspect `deps[]` fields `name, required, status, resolved_path, source, commit, hash, locally_modified, agents, issues` and `tools[]`. Read each selected real resolved SKILL.md before use. `doctor` exits 1 on issues.
3. Under `auto-safe`, use `update` only for required/approved managed dependencies without local changes, warnings or incompatibility. `check-only` changes no dependencies.
4. Retain the prior version and request authorization for customization, security warnings or incompatibility. Review new source and content before execution; never bypass security.
5. Before updating, record version, commit or hash, preserve a recoverable reference, detect local modifications, check security and compatibility, and prevent conflicting concurrent runs.
6. After updating, validate SKILL.md files, links, scripts, references and availability for the agents; log changes and run basic checks. Restore the prior version if validation fails and a backup exists.

Offline, use only the last validated local version and state that updates could not be checked. Missing optional dependencies never block the audit; for missing essential tools state precisely what cannot be verified. `update` touches only dependencies managed by this skill; `update-all` is explicit-only, never normal preflight. Recommend new tools rather than adding dependencies automatically. Runtime updates for Codex, Claude Code, Pi, Gentle Shell and Gentle AI are out of scope.

`check` tries `npx skills@latest check -g` first and falls back to GitHub trees when the manager fails, produces no update or summary result, reports a fatal/error line on stderr, or does not report a source. `update-all` also uses this fallback and skips the update only when every tracked GitHub skill is confirmed current. Each dependency reports its check method. Never bypass manager security. Other managers, including bundled gentle-ui-design, retain their own update mechanism. Run `gentle-ai skill-registry refresh` from the project when appropriate, or `/skill-registry:refresh` in Gentle Shell/Pi. Refresh does not itself execute a skill.
