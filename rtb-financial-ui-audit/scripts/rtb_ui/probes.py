"""MCP and project-level tool discovery."""
import os
from pathlib import Path
import shutil
import subprocess

from .state import read_json


def probe_mcp(cli, name, disabled=False, runner=subprocess.run):
    if disabled or 'RTB_UI_AUDIT_USER_HOME' in os.environ:
        return 'unknown (probes disabled)'
    executable = shutil.which(cli)
    if not executable:
        return 'unknown'
    try:
        result = runner([executable, 'mcp', 'get', name], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', timeout=3, check=False)
        if result.returncode == 0:
            return 'configured'
        message = (result.stdout or '') + '\n' + (result.stderr or '')
        if any(line.strip().casefold() == f'mcp server not found: {name}'.casefold() for line in message.splitlines()):
            return 'not_configured'
        return 'unknown'
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'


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
            item['agents'] = {'codex': probe_mcp('codex', name, disabled), 'claude-code': probe_mcp('claude', name, disabled),
                              'pi': mcp_json_status(home / '.pi/agent/mcp.json', name),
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
