"""MCP and project-level tool discovery."""
import os
import re
from pathlib import Path
import shutil
import subprocess

from .state import read_json


def probe_mcp(cli, name, disabled=False, runner=subprocess.run):
    """Query CLI MCP registration; Claude get can health-check and take 15s.

    Success means configured. Known missing-server messages identify absence;
    other failures (including timeouts) are retried once for Claude and remain
    unknown if the retry fails. CLI output and configuration values are not reported.
    """
    if disabled or 'RTB_UI_AUDIT_USER_HOME' in os.environ:
        return 'unknown (probes disabled)'
    executable = shutil.which(cli)
    if not executable:
        return 'unknown'
    escaped = re.escape(name)
    missing = re.compile(rf'(?:mcp\s+server\s+not\s+found\s*:\s*[\"\']?{escaped}[\"\']?|no\s+mcp\s+server\s+found\s+with\s+name\s*:\s*[\"\']?{escaped}[\"\']?|server\s+[\"\']?{escaped}[\"\']?\s+not\s+found)\.?[ \t]*$', re.I | re.M)
    for _ in range(2 if cli == 'claude' else 1):
        try:
            result = runner([executable, 'mcp', 'get', name], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', timeout=15 if cli == 'claude' else 3, check=False)
            if result.returncode == 0:
                return 'configured'
            message = (result.stdout or '') + '\n' + (result.stderr or '')
            if (missing.search(message) if cli == 'claude' else any(line.strip().casefold() in (f'mcp server not found: {name}'.casefold(), f'mcp server not found: {name}.'.casefold()) for line in message.splitlines())):
                return 'not_configured'
        except (OSError, subprocess.TimeoutExpired):
            continue
    return 'unknown'


def claude_config_status(home, name):
    """Inspect only user-scope server keys; None means the CLI must be used."""
    obj = read_json(home / '.claude.json', None)
    if not isinstance(obj, dict):
        return None
    servers = obj.get('mcpServers', {})
    if not isinstance(servers, dict):
        return None
    return 'configured' if name in servers else 'not_configured'


def mcp_json_status(path, name):
    if not path.exists():
        return 'not_configured'
    obj = read_json(path, None)
    if not isinstance(obj, dict) or not isinstance(obj.get('mcpServers'), dict):
        return 'unknown'
    return 'configured' if name in obj['mcpServers'] else 'not_configured'


def project_inventory(project=None):
    if project is not None:
        root = Path(project).expanduser().resolve()
    else:
        cwd = Path.cwd().resolve()
        root = next((p for p in (cwd, *cwd.parents) if (p / '.git').exists()), None)
        if root is None:
            return None, []
    try:
        children = sorted((p for p in root.iterdir() if not p.name.startswith('.')
                           and p.name != 'node_modules' and p.is_dir() and not p.is_symlink()), key=lambda p: p.name)[:50]
    except OSError:
        children = []
    candidates = [root / 'package.json'] + [p / 'package.json' for p in children]
    return root, [p for p in candidates if p.is_file()]


def tool_status(manifest, home, disabled, project_root=None, package_paths=()):
    tools = []
    for tool in manifest['tools']:
        item = {'name': tool['name'], 'required': tool['required']}
        if 'server_name' in tool:
            name = tool['server_name']
            claude_status = claude_config_status(home, name)
            try:
                pi_dir = Path(os.environ['PI_CODING_AGENT_DIR']).expanduser() if os.environ.get('PI_CODING_AGENT_DIR') else home / '.pi/agent'
                pi_status = mcp_json_status(pi_dir / 'mcp.json', name)
            except RuntimeError:
                pi_status = 'unknown'
            item['agents'] = {'codex': probe_mcp('codex', name, disabled), 'claude-code': claude_status if claude_status is not None else probe_mcp('claude', name, disabled),
                              'pi': pi_status,
                              'gentle-shell': mcp_json_status(home / '.gentle-shell/agent/mcp.json', name)}
        else:
            if project_root is None:
                item['status'] = 'project-level (no project detected)'
            else:
                item['status'] = 'not found in project'
                for package in package_paths:
                    data = read_json(package, {})
                    sections = (data.get('dependencies', {}), data.get('devDependencies', {})) if isinstance(data, dict) else ()
                    if any(isinstance(deps, dict) and tool['name'] in deps for deps in sections):
                        item['status'] = f'configured ({package.relative_to(project_root).as_posix()})'
                        break
                else:
                    installed = project_root / 'node_modules' / tool['name']
                    if installed.is_dir():
                        item['status'] = f'configured ({installed.relative_to(project_root).as_posix()})'
        tools.append(item)
    return tools
