# Agent compatibility and discovery

Use the repository skill directory as the canonical source and link it into discovered global directories. Confirm current configuration rather than assuming a directory is active.

| Agent | Diagnosed skill discovery | Invocation | Session / MCP |
|---|---|---|---|
| Codex | `~/.agents/skills` | `$rtb-financial-ui-audit audit` | Reload or restart if newly installed skills are not visible. MCP configuration: `~/.codex/config.toml`; use `codex mcp add` with options verified against the installed CLI. |
| Claude Code | `~/.claude/skills` | `/rtb-financial-ui-audit audit` | Reload or restart if needed. Use `claude mcp add -s user` after checking installed CLI syntax; user-scope configuration is managed by Claude. |
| Pi | `~/.agents/skills` in the diagnosed environment | `/skill:rtb-financial-ui-audit audit` | Refresh/reload or restart if needed. Where the MCP integration supports it, use `$PI_CODING_AGENT_DIR/mcp.json`; verify the active agent directory and integration. |
| Gentle Shell | `~/.agents/skills` in the diagnosed environment | `/skill:rtb-financial-ui-audit audit` | Refresh/reload or restart if needed. Its isolated agent directory is `~/.gentle-shell/agent`; MCP config is `$PI_CODING_AGENT_DIR/mcp.json` there when that variable points to it. |

In the diagnosed environment `~/.pi/agent/skills` and `~/.gentle-shell/agent/skills` did not exist. Do not assume `~/.codex/skills`, custom Pi directories or these absent paths are active; inspect current settings.

## MCP discovery contract

Claude Code user-scope discovery checks only server names in `~/.claude.json` `mcpServers`; project entries are not inspected, and values are not reported. If that file cannot be read or parsed, the fallback `claude mcp get NAME` can health-check the server: it has a 15-second timeout and retries once after a timeout or other lookup failure. Successful lookup means configured; recognizable missing-server messages mean not configured; persistent failures mean unknown. Pi uses `PI_CODING_AGENT_DIR/mcp.json` when set, otherwise `~/.pi/agent/mcp.json`; Gentle Shell retains its own configuration path.

## Installation

Run `python rtb-financial-ui-audit/scripts/rtb_ui_update.py install` from the repository. It links the canonical skill into `~/.agents/skills` and `~/.claude/skills`, and installs command shims in `~/bin`. No additional Codex or Pi directory is linked by default, avoiding duplicate discovery. Use repeatable `--agent-dir PATH` for additional skills directories and `--bin-dir PATH` for shims; use the same overrides with `uninstall`. `--dry-run` previews actions, and `--json` emits structured results. `RTB_UI_AUDIT_USER_HOME` overrides the home root.

Existing foreign links conflict unless `--force` is supplied; real directories are never replaced. Shims referencing this canonical scripts directory are updated when needed. Foreign shim files conflict unless `--force` is supplied, which first backs them up under `$RTB_UI_AUDIT_HOME/backups/shims/` (default `~/.rtb-financial-ui-audit/backups/shims/`). Uninstall removes only links and shims belonging to this canonical skill. Windows uses a directory symlink or, if unavailable, a junction. The installer warns if the shim directory is not on PATH and refreshes the Gentle AI registry when available. Start a new Claude Code or Codex session; use `/reload` or restart Pi/Gentle Shell. Verify discovery separately; installation alone does not prove a running agent has loaded the skill.

## Links and verification

- On Windows use permitted symlinks or directory junctions; validate target and permissions. If unavailable, use explicit verifiable synchronization and detect drift instead of silently diverging copies.
- Verify the link resolves to the canonical SKILL.md, then check each agent's actual discovery in a fresh or refreshed session. Distinguish on-disk, indexed, enabled and session-active skills; disclose unverified agents.
- Refresh via `gentle-ai skill-registry refresh` or `/skill-registry:refresh` where applicable. Reload or restart when the active session does not recognize changes.
- Keep agent-specific integration in separate adapters; core frontmatter and workflow remain portable Agent Skills. Do not overwrite unrelated configuration or assume an MCP configured for one agent is available to another.
