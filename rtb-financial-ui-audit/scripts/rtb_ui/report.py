"""Status and doctor inventory and presentation."""
import datetime
import json
import os
from pathlib import Path
import shutil

from .hashing import content_hash
from .install import pending_shim
from .paths import MANIFEST, user_home
from .probes import project_inventory, tool_status
from .resolver import agent_visibility, read_lock, resolve_dependency
from .state import read_json, record_baseline, write_state


def collect(dry_run=False, project=None, no_probes=False, manifest_path=MANIFEST):
    manifest = read_json(manifest_path, {})
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    state_path = state_dir / 'state.json'
    state = read_json(state_path, {})
    baselines = state.setdefault('baselines', {})
    baseline_paths = state.setdefault('baseline_paths', {})
    lock = read_lock(home)
    deps = [resolve_dependency(dep, manifest, home, lock, baselines, baseline_paths) for dep in manifest['dependencies']]
    changed = False
    inventory_issues = []
    _, issue = pending_shim(home)
    if issue:
        inventory_issues.append(issue)
    for dep in deps:
        if dep['hash'] and dep['name'] not in baselines:
            baselines[dep['name']] = dep['hash']; changed = True
    if not dry_run:
        for dep in deps:
            name, digest = dep['name'], dep['hash']
            if not digest or not dep['resolved_path']:
                continue
            if dep.get('rebaseline') and baselines.get(name) != digest:
                baselines[name] = digest; changed = True
            if dep.get('rebaseline') or name not in baseline_paths:
                baseline_paths[name] = dep['resolved_path']; changed = True
        tracked = state.setdefault('tracked_baselines', {})
        for dep in deps:
            name, digest = dep['name'], dep['hash']
            if (name in lock and name in tracked and digest and baselines.get(name) == digest
                    and tracked[name] != digest and all(loc['hash'] == digest for loc in dep['locations'])):
                record_baseline(state, name, digest); changed = True
        for name in lock:
            if not isinstance(name, str) or not name or Path(name).name != name or name in ('.', '..') or name in tracked:
                continue
            visibility = agent_visibility(name, [], manifest, home)
            locations = [path for agent in visibility.values() for path in agent['locations']]
            if locations:
                try:
                    tracked[name] = content_hash(Path(locations[0]))
                    changed = True
                except OSError:
                    inventory_issues.append(f'{name}: unreadable skill content at {locations[0]}')
        if changed:
            write_state(state_dir, state)
    self_dep = manifest['self']
    disabled = no_probes or 'RTB_UI_AUDIT_USER_HOME' in os.environ or os.environ.get('RTB_UI_AUDIT_NO_PROBES') == '1'
    project_root, package_paths = project_inventory(project)
    return {'generated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'deps': deps,
            'inventory_issues': inventory_issues,
            'project_root': str(project_root) if project_root else None,
            'package_json_paths': [p.relative_to(project_root).as_posix() for p in package_paths],
            'tools': tool_status(manifest, home, disabled, project_root, package_paths),
            'self': {'name': self_dep['name'], 'agents': agent_visibility(self_dep['name'], self_dep.get('aliases', []), manifest, home)},
            'probes_disabled': disabled,
            'runtime': {name: bool(shutil.which(name)) for name in ('python', 'node', 'npx', 'git')}}


def diagnostics(data):
    result = list(data.get('inventory_issues', []))
    for dep in data['deps']:
        for issue in dep['issues']:
            result.append(f"{dep['name']}: {issue}; inspect the installed skill and resolve the issue")
        for agent, visibility in dep['agents'].items():
            for path in visibility['broken_links']:
                result.append(f"{dep['name']}: {agent} broken link at {path}")
            for path in visibility['locations']:
                location = next((loc for loc in dep['locations'] if loc['path'] == path), None)
                if location and location['issues']:
                    result.append(f"{dep['name']}: {agent} sees {', '.join(location['issues'])} at {path}")
                if location and location['hash'] and dep['hash'] and location['hash'] != dep['hash']:
                    result.append(f"{dep['name']}: {agent} sees divergent copy at {path}")
    for agent, visibility in data['self']['agents'].items():
        for path in visibility['broken_links']:
            result.append(f"self: {agent} broken link at {path}")
        if visibility['cli_available'] and not visibility['visible']:
            result.append(f"self: missing {agent} discovery link; install the skill")
    for tool in data['tools']:
        if 'agents' in tool and tool['name'] != 'playwright':
            for agent, status in tool['agents'].items():
                fallback = next((t for t in data['tools'] if t['name'] == 'playwright'), {}).get('agents', {}).get(agent) == 'configured' or any(t['name'] == '@playwright/test' and t.get('status', '').startswith('configured (') for t in data['tools'])
                if status != 'configured' and not fallback and not (status == 'unknown (probes disabled)' and data['probes_disabled'] and agent in ('codex', 'claude-code')):
                    result.append(f"{tool['name']}: {agent} MCP {status}; verify configuration")
    for name, available in data['runtime'].items():
        if not available:
            result.append(f'{name} unavailable on PATH; install or configure it')
    return result


def fallback_warnings(data):
    tools = {tool['name']: tool for tool in data['tools']}
    chrome = tools.get('chrome-devtools-mcp', {}).get('agents', {})
    playwright = tools.get('playwright', {}).get('agents', {})
    project = tools.get('@playwright/test', {}).get('status', '').startswith('configured (')
    return [f'chrome-devtools-mcp: {agent} MCP {status}; Playwright fallback available'
            for agent, status in chrome.items()
            if status == 'not_configured' and (playwright.get(agent) == 'configured' or project)]



def render_report(data, command, json_output=False):
    if command == 'doctor':
        data['diagnostics'] = diagnostics(data)
        data['warnings'] = fallback_warnings(data)
    if json_output:
        print(json.dumps(data, indent=2))
    else:
        def safe_print(line):
            print(''.join(char if char.isprintable() else char.encode('unicode_escape').decode('ascii') for char in line))
        for dep in data['deps']:
            count = sum(copy['identical'] for copy in dep['agent_copies'])
            copies = f" ({count} identical agent {'copy' if count == 1 else 'copies'})" if count else ''
            safe_print(f"{dep['name']:<28} {dep['status']:<18} {dep['resolved_path'] or '-'}{copies}")
        for dep in data['deps']:
            for note in dep.get('notes', []):
                safe_print(f" note: {dep['name']}: {note}")
        for tool in data['tools']:
            availability = tool.get('status') or ', '.join(f'{agent}={status}' for agent, status in tool['agents'].items())
            safe_print(f"{tool['name']:<28} {availability}")
        visible = ', '.join(agent for agent, info in data['self']['agents'].items() if info['visible']) or 'none'
        safe_print(f"{data['self']['name']:<28} visible: {visible}")
        if command != 'doctor':
            for issue in data.get('inventory_issues', []):
                safe_print(' - ' + issue)
        if command == 'doctor':
            for issue in data['diagnostics']:
                safe_print(' - ' + issue)
            for warning in data['warnings']:
                safe_print(' warning: ' + warning)
    return 1 if command == 'doctor' and data['diagnostics'] else 0
