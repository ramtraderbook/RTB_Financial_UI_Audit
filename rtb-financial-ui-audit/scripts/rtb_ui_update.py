#!/usr/bin/env python3
"""Inventory and maintenance for the RTB financial UI audit dependencies."""
import argparse
import datetime
import glob
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import urllib.request

MANIFEST = Path(__file__).resolve().parent.parent / 'manifest' / 'dependencies.json'
AGENT_CLI = {'codex': 'codex', 'claude-code': 'claude', 'pi': 'pi', 'gentle-shell': 'gentle-shell'}


def user_home():
    return Path(os.environ.get('RTB_UI_AUDIT_USER_HOME') or Path.home())


def expand_path(template, home):
    if template.startswith('~/'):
        return str(home / template[2:])
    if template.startswith('$PI_CODING_AGENT_DIR/'):
        root = os.environ.get('PI_CODING_AGENT_DIR')
        return str(Path(root) / template.split('/', 1)[1]) if root else ''
    return template


def read_json(path, default):
    try:
        with path.open(encoding='utf-8') as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def read_lock(home):
    return read_json(home / '.agents' / '.skill-lock.json', {}).get('skills', {})


def content_hash(path):
    """Hash framed paths and bytes; exclude .git, credential-like files and symlinked files."""
    digest = hashlib.sha256()
    for root, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != '.git')
        for name in sorted(files):
            lower = name.lower()
            if lower == 'auth.json' or lower == '.env' or lower.startswith('.env.') or lower.endswith(('.pem', '.key', '.p12', '.pfx')):
                continue
            file = Path(root) / name
            if file.is_symlink():
                continue
            rel = file.relative_to(path).as_posix().encode('utf-8')
            data = file.read_bytes()
            digest.update(len(rel).to_bytes(8, 'big')); digest.update(rel)
            digest.update(len(data).to_bytes(8, 'big')); digest.update(data)
    return digest.hexdigest()


def frontmatter(path, name, aliases):
    try:
        text = (path / 'SKILL.md').read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return ['missing SKILL.md']
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return ['invalid frontmatter']
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == '---')
    except StopIteration:
        return ['invalid frontmatter']
    fields = {}
    for line in lines[1:end]:
        if line and not line[0].isspace() and ':' in line:
            key, value = line.split(':', 1)
            fields[key] = value.strip().strip('"\'')
    issues = []
    if fields.get('name') not in [name] + aliases:
        issues.append('invalid name')
    desc = fields.get('description', '')
    if desc in ('|', '>', '|-', '>-'):
        index = next(i for i, line in enumerate(lines[1:end], 1) if line.startswith('description:'))
        desc = ' '.join(line.strip() for line in lines[index + 1:end] if line.startswith((' ', '\t')))
    if not desc:
        issues.append('missing description')
    if 'catalog-only' in desc.lower():
        issues.append('stub')
    return issues


def agent_visibility(name, aliases, manifest, home):
    result = {}
    for agent, roots in manifest['agent_discovery'].items():
        locations = []
        broken_links = []
        for root in roots:
            expanded = expand_path(root, home)
            if expanded:
                for candidate in [name] + aliases:
                    p = Path(expanded) / candidate
                    if (p / 'SKILL.md').is_file():
                        locations.append(str(p))
                    elif (p.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(p)) and not p.exists():
                        broken_links.append(str(p))
        result[agent] = {'visible': bool(locations), 'locations': locations, 'broken_links': broken_links, 'cli_available': bool(shutil.which(AGENT_CLI[agent]))}
    return result


def resolve_dependency(dep, manifest, home, lock, baselines):
    name = dep['name']; aliases = dep.get('aliases', [])
    paths = []
    for template in manifest['candidate_locations'] + dep.get('candidate_locations', []):
        for alias in [name] + aliases:
            expanded = expand_path(template.replace('{name}', alias), home)
            if expanded:
                for value in sorted(glob.glob(expanded)):
                    p = Path(value)
                    if p.is_dir() and p not in paths:
                        paths.append(p)
    # Standard directories precede package versions; package candidates are newest first.
    package = [p for p in paths if 'node_modules' in p.parts]
    standard = [p for p in paths if p not in package]
    package.sort(key=lambda p: (p.parents[4].stat().st_mtime, str(p)), reverse=True)
    paths = standard + package
    locations = []; issues = []; hashes = {}; targets = set()
    for p in paths:
        target = p.resolve()
        link = str(target) if p.is_symlink() or str(target) != str(p.absolute()) else None
        try:
            digest = content_hash(target)
            validation = frontmatter(target, name, aliases)
        except OSError:
            digest = None; validation = ['unreadable']
        locations.append({'path': str(p), 'resolved_path': str(target), 'link_target': link, 'hash': digest, 'issues': validation})
        targets.add(str(target))
        if digest:
            hashes[str(target)] = digest
        for issue in validation:
            if issue not in issues:
                issues.append(issue)
    if not locations:
        issues.append('missing')
    comparable = [loc for loc in locations if 'node_modules' not in Path(loc['path']).parts]
    if len({loc['resolved_path'] for loc in comparable}) > 1:
        issues.append('duplicate')
        if len({loc['hash'] for loc in comparable if loc['hash']}) > 1:
            issues.append('divergent')
    selected = locations[0] if locations else None
    digest = selected['hash'] if selected else None
    modified = bool(digest and name in baselines and baselines[name] != digest)
    if modified:
        issues.append('locally_modified')
    entry = lock.get(name, {})
    selected_issues = selected['issues'] if selected else ['missing']
    result = {'name': name, 'required': dep['required'], 'status': selected_issues[0] if selected_issues else 'ok',
              'versions_found': len(package) if dep['install_method'] == 'gentle-pi-package' else None,
              'resolved_path': selected['resolved_path'] if selected else None,
              'link_target': selected['link_target'] if selected else None,
              'source': entry.get('source', 'untracked'), 'sourceUrl': entry.get('sourceUrl'),
              'commit': entry.get('commit'), 'skillFolderHash': entry.get('skillFolderHash'),
              'installedAt': entry.get('installedAt'), 'updatedAt': entry.get('updatedAt'),
              'hash': digest, 'hash_scope': 'Excludes .git, credential-like files and symlinked files',
              'locally_modified': modified, 'locations': locations,
              'agents': agent_visibility(name, aliases, manifest, home), 'issues': issues}
    result['native_discovery'] = {agent: visibility['visible'] for agent, visibility in result['agents'].items()}
    return result


def probe_mcp(cli, name, disabled=False, runner=subprocess.run):
    executable = shutil.which(cli)
    if disabled or not executable:
        return 'unknown'
    try:
        result = runner([executable, 'mcp', 'get', name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False)
        return 'configured' if result.returncode == 0 else 'not_configured'
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'


def mcp_json_status(path, name):
    if not path.exists():
        return 'not_configured'
    obj = read_json(path, None)
    if not isinstance(obj, dict) or not isinstance(obj.get('mcpServers'), dict):
        return 'unknown'
    return 'configured' if name in obj['mcpServers'] else 'not_configured'


def tool_status(manifest, home, disabled, project=None):
    tools = []
    for tool in manifest['tools']:
        item = {'name': tool['name'], 'required': tool['required']}
        if 'server_name' in tool:
            name = tool['server_name']
            item['agents'] = {'codex': probe_mcp('codex', name, disabled), 'claude-code': probe_mcp('claude', name, disabled),
                              'pi': mcp_json_status(home / '.pi/agent/mcp.json', name),
                              'gentle-shell': mcp_json_status(home / '.gentle-shell/agent/mcp.json', name)}
        else:
            if project is None:
                item['status'] = 'project-level (checked per project)'
            else:
                project = Path(project)
                data = read_json(project / 'package.json', {})
                deps = data.get('devDependencies', {}) if isinstance(data, dict) else {}
                installed = (project / 'node_modules' / tool['name']).is_dir()
                item['status'] = 'configured' if tool['name'] in deps or installed else 'not_configured'
        tools.append(item)
    return tools


def collect(dry_run=False, project=None, no_probes=False):
    manifest = read_json(MANIFEST, {})
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    state_path = state_dir / 'state.json'
    state = read_json(state_path, {})
    baselines = state.setdefault('baselines', {})
    lock = read_lock(home)
    deps = [resolve_dependency(dep, manifest, home, lock, baselines) for dep in manifest['dependencies']]
    changed = False
    for dep in deps:
        if dep['hash'] and dep['name'] not in baselines:
            baselines[dep['name']] = dep['hash']; changed = True
    if changed and not dry_run:
        state_dir.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    self_dep = manifest['self']
    disabled = no_probes or os.environ.get('RTB_UI_AUDIT_NO_PROBES') == '1'
    return {'generated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'deps': deps,
            'tools': tool_status(manifest, home, disabled, project),
            'self': {'name': self_dep['name'], 'agents': agent_visibility(self_dep['name'], self_dep.get('aliases', []), manifest, home)},
            'probes_disabled': disabled,
            'runtime': {name: bool(shutil.which(name)) for name in ('python', 'node', 'npx', 'git')}}


def diagnostics(data):
    result = []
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
                fallback = next((t for t in data['tools'] if t['name'] == 'playwright'), {}).get('agents', {}).get(agent) == 'configured' or any(t['name'] == '@playwright/test' and t.get('status') == 'configured' for t in data['tools'])
                if status != 'configured' and not fallback and not (status == 'unknown' and data['probes_disabled'] and agent in ('codex', 'claude-code')):
                    result.append(f"{tool['name']}: {agent} MCP {status}; verify configuration")
    for name, available in data['runtime'].items():
        if not available:
            result.append(f'{name} unavailable on PATH; install or configure it')
    return result


def fallback_warnings(data):
    tools = {tool['name']: tool for tool in data['tools']}
    chrome = tools.get('chrome-devtools-mcp', {}).get('agents', {})
    playwright = tools.get('playwright', {}).get('agents', {})
    project = tools.get('@playwright/test', {}).get('status') == 'configured'
    return [f'chrome-devtools-mcp: {agent} MCP {status}; Playwright fallback available'
            for agent, status in chrome.items()
            if status == 'not_configured' and (playwright.get(agent) == 'configured' or project)]


def fetch_tree(source):
    """Fetch one GitHub tree; callers can replace this function for tests."""
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', source):
        raise ValueError('invalid GitHub source')
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'rtb-financial-ui-audit'}
    token = os.environ.get('GITHUB_TOKEN')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    url = f'https://api.github.com/repos/{source}/git/trees/HEAD?recursive=1'
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as response:
        result = json.load(response)
    if not isinstance(result, dict) or result.get('truncated') or not isinstance(result.get('tree'), list):
        raise ValueError('invalid or truncated tree')
    return result


def check_updates(dry_run=False, offline=False, max_age=None):
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    state_path = state_dir / 'state.json'
    state = read_json(state_path, {})
    now = datetime.datetime.now(datetime.timezone.utc)
    cached = state.get('last_check')
    if max_age is not None and not offline and isinstance(cached, dict):
        try:
            age = (now - datetime.datetime.fromisoformat(cached['timestamp'])).total_seconds()
            if 0 <= age <= max_age * 60:
                return {**cached, 'reused': True}
        except (KeyError, TypeError, ValueError):
            pass
    manifest = read_json(MANIFEST, {})
    lock = read_lock(home)
    inventory = collect(dry_run=True, no_probes=True)
    installed = {dep['name']: dep for dep in inventory['deps']}
    trees = {}
    entries = []
    unavailable = bool(offline)
    for dep in manifest['dependencies']:
        name = dep['name']
        item = {'name': name, 'resolved_path': installed[name]['resolved_path']}
        if dep['install_method'] != 'skills-cli':
            path = item['resolved_path']
            parts = Path(path).parts if path else ()
            try:
                index = parts.index('node_modules')
                item['installed_version'] = parts[index - 2]
            except (ValueError, IndexError):
                item['installed_version'] = None
            item.update(update_status='not_managed', message='Updates come from gentle-shell/gentle-pi, not managed here')
        else:
            entry = lock.get(name, {})
            source, skill_path, old_hash = entry.get('source'), entry.get('skillPath'), entry.get('skillFolderHash')
            item['update_status'] = 'unknown'
            if not offline and source and skill_path and old_hash:
                if source not in trees:
                    try:
                        trees[source] = fetch_tree(source)
                    except (OSError, ValueError, TypeError):
                        trees[source] = None
                tree = trees[source]
                if tree is None:
                    unavailable = True
                else:
                    folder = str(PurePosixPath(skill_path).parent)
                    match = next((node for node in tree.get('tree', []) if node.get('type') == 'tree' and node.get('path') == folder), None)
                    if match and match.get('sha'):
                        item['update_status'] = 'up_to_date' if match['sha'] == old_hash else 'update_available'
        entries.append(item)
    result = {'timestamp': now.isoformat(), 'deps': entries, 'offline': unavailable,
              'message': 'Offline: upstream updates could not be fully checked; using local state.' if unavailable else 'Upstream check completed.',
              'reused': False}
    if not dry_run:
        state['last_check'] = result
        state_dir.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return result


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--json', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--dry-run', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--offline', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--project', default=argparse.SUPPRESS)
    common.add_argument('--no-probes', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--max-age', type=float, default=argparse.SUPPRESS, metavar='MINUTES', help='reuse a recent check for up to MINUTES')
    common.add_argument('--policy', choices=['auto-safe', 'check-only'], default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('status', 'doctor', 'check', 'update', 'update-all', 'rollback'):
        sub.add_parser(name, parents=[common])
    args = parser.parse_args(argv)
    if getattr(args, 'max_age', 0) < 0:
        parser.error('--max-age must not be negative')
    if args.command == 'check' or (args.command in ('update', 'update-all') and getattr(args, 'policy', 'auto-safe') == 'check-only'):
        data = check_updates(getattr(args, 'dry_run', False), getattr(args, 'offline', False), getattr(args, 'max_age', None))
        if getattr(args, 'json', False):
            print(json.dumps(data, indent=2))
        else:
            print(data['message'])
            for dep in data['deps']:
                print(f"{dep['name']:<28} {dep['update_status']}" + (f" - {dep['message']}" if 'message' in dep else ''))
        return 0
    if args.command not in ('status', 'doctor'):
        print('not implemented yet'); return 2
    data = collect(getattr(args, 'dry_run', False), getattr(args, 'project', None), getattr(args, 'no_probes', False))
    if args.command == 'doctor':
        data['diagnostics'] = diagnostics(data)
        data['warnings'] = fallback_warnings(data)
    if getattr(args, 'json', False):
        print(json.dumps(data, indent=2))
    else:
        for dep in data['deps']:
            print(f"{dep['name']:<28} {dep['status']:<18} {dep['resolved_path'] or '-'}")
        for tool in data['tools']:
            availability = tool.get('status') or ', '.join(f'{agent}={status}' for agent, status in tool['agents'].items())
            print(f"{tool['name']:<28} {availability}")
        visible = ', '.join(agent for agent, info in data['self']['agents'].items() if info['visible']) or 'none'
        print(f"{data['self']['name']:<28} visible: {visible}")
        if args.command == 'doctor':
            for issue in data['diagnostics']:
                print(' - ' + issue)
            for warning in data['warnings']:
                print(' warning: ' + warning)
    return 1 if args.command == 'doctor' and data['diagnostics'] else 0


if __name__ == '__main__':
    sys.exit(main())
