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
import shlex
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


def excluded_entry(path):
    name = path.name.lower()
    return (path.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(path)
            or name == '.git' or name == 'auth.json' or name == '.env'
            or name.startswith('.env.') or name.endswith(('.pem', '.key', '.p12', '.pfx')))


def content_hash(path):
    """Hash framed paths and bytes; exclude .git, credential-like files and symlinked files."""
    digest = hashlib.sha256()
    for root, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not excluded_entry(Path(root) / d))
        for name in sorted(files):
            file = Path(root) / name
            if excluded_entry(file):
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
    result['agent_copies'] = [
        {'path': loc['path'], 'agent': agent, 'identical': bool(digest and loc['hash'] == digest)}
        for loc in comparable if selected and loc['resolved_path'] != selected['resolved_path']
        for agent, visibility in result['agents'].items() if loc['path'] in visibility['locations']
    ]
    result['native_discovery'] = {agent: visibility['visible'] for agent, visibility in result['agents'].items()}
    return result


def probe_mcp(cli, name, disabled=False, runner=subprocess.run):
    if disabled or 'RTB_UI_AUDIT_USER_HOME' in os.environ:
        return 'unknown (probes disabled)'
    executable = shutil.which(cli)
    if not executable:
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


def project_inventory(project=None):
    if project is not None:
        root = Path(project).expanduser().resolve()
        candidates = [root / 'package.json']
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


def write_state(state_dir, state):
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / 'state.json').write_text(QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', json.dumps(state, indent=2, sort_keys=True)) + '\n', encoding='utf-8')


def record_baseline(state, name, digest):
    state.setdefault('baselines', {})[name] = digest
    state.setdefault('tracked_baselines', {})[name] = digest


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
    if not dry_run:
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
                    pass
        if changed:
            write_state(state_dir, state)
    self_dep = manifest['self']
    disabled = no_probes or 'RTB_UI_AUDIT_USER_HOME' in os.environ or os.environ.get('RTB_UI_AUDIT_NO_PROBES') == '1'
    project_root, package_paths = project_inventory(project)
    return {'generated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'deps': deps,
            'project_root': str(project_root) if project_root else None,
            'package_json_paths': [p.relative_to(project_root).as_posix() for p in package_paths],
            'tools': tool_status(manifest, home, disabled, project_root, package_paths),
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


def parse_manager_check(output):
    """Extract checked repositories and explicitly reported skill updates."""
    sources, updates = set(), set()
    for line in output.splitlines():
        source = re.fullmatch(r'\s*Checking skills from source: ([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\s*', line)
        update = re.fullmatch(r'\s*↑\s+([^\s]+) has an update\s*', line)
        if source:
            sources.add(source.group(1))
        if update:
            updates.add(update.group(1))
    return sources, updates


def trusted_manager_results(result):
    if result is None or result.returncode not in (0, 1):
        return set(), set()
    sources, updates = parse_manager_check(result.stdout)
    signal = updates or re.search(r'(?im)^\s*(?:\d+\s+skill\(s\) can be updated\b|.*\bup[ -]to[ -]date\b)', result.stdout)
    if not signal or re.search(r'(?im)^\s*(?:fatal|error)\b', result.stderr):
        return set(), set()
    return sources, updates


def manager_check():
    executable = shutil.which('npx')
    if not executable:
        return None
    try:
        result = subprocess.run([executable, 'skills@latest', 'check', '-g'], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                                timeout=180, check=False)
        return result
    except (OSError, subprocess.TimeoutExpired):
        return None


def check_updates(dry_run=False, offline=False, max_age=None, use_manager=True, save_cache=True):
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    state_path = state_dir / 'state.json'
    state = read_json(state_path, {})
    now = datetime.datetime.now(datetime.timezone.utc)
    cached = state.get('last_check')
    lock_path = home / '.agents' / '.skill-lock.json'
    try:
        lock_digest = hashlib.sha256(lock_path.read_bytes()).hexdigest()
    except OSError:
        lock_digest = None
    if max_age is not None and not offline and isinstance(cached, dict) and cached.get('lock_digest') == lock_digest:
        try:
            age = (now - datetime.datetime.fromisoformat(cached['timestamp'])).total_seconds()
            if 0 <= age <= max_age * 60:
                return {'manager_exit_code': None, **cached, 'reused': True}
        except (KeyError, TypeError, ValueError):
            pass
    manifest = read_json(MANIFEST, {})
    lock = read_lock(home)
    inventory = collect(dry_run=True, no_probes=True)
    installed = {dep['name']: dep for dep in inventory['deps']}
    manager_result = manager_check() if use_manager and not offline else None
    checked_sources, updates = trusted_manager_results(manager_result)
    checked_sources = {source.lower() for source in checked_sources}
    trees = {}
    entries = []
    unavailable = bool(offline)
    for dep in manifest['dependencies']:
        name = dep['name']
        item = {'name': name, 'resolved_path': installed[name]['resolved_path'],
                'check_method': 'offline' if offline else 'github'}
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
            if not offline and source and source.lower() in checked_sources:
                item['check_method'] = 'manager'
                item['update_status'] = 'update_available' if name in updates else 'up_to_date'
            elif not offline and source and skill_path and old_hash:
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
    result = {'timestamp': now.isoformat(), 'deps': entries, 'offline': unavailable, 'lock_digest': lock_digest,
              'manager_exit_code': manager_result.returncode if manager_result is not None else None,
              'message': 'Offline: upstream updates could not be fully checked; using local state.' if unavailable else 'Upstream check completed.',
              'reused': False}
    if save_cache and not dry_run and not offline:
        state['last_check'] = result
        write_state(state_dir, state)
    return result


class CommandResult(int):
    def __new__(cls, code, lines, markers):
        value = super().__new__(cls, code)
        value.warning_lines = lines
        value.warning_markers = markers
        return value


QUERY_SECRET_PATTERN = re.compile(r'(?i)([?&](?:auth|token|access_token|key|sig|password)=)[^&#\s"\']*')


SECRET_PATTERN = re.compile(r'(?i)bearer\s+\S+|(?:key|token|password)\s*=\s*\S+|(?:ghp_|gho_|github_pat_|sk-)[A-Za-z0-9_\-]+|[A-Za-z0-9_+/=-]{20,}')


def run_command(command):
    """Capture manager warnings without exposing unredacted output."""
    executable = shutil.which(command[0])
    if not executable:
        raise FileNotFoundError(command[0])
    if command[0] != 'npx' or command[1:3] not in (['skills@latest', 'update'], ['skills@latest', 'add']):
        return subprocess.run([executable, *command[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode
    result = subprocess.run([executable, *command[1:]], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', check=False)
    marker = re.compile(r'warning|flagged|risk|audit|malicious|unsafe', re.I)
    secret = SECRET_PATTERN
    lines, markers = [], set()
    for line in (result.stdout + '\n' + result.stderr).splitlines():
        matches = marker.findall(line)
        if matches:
            markers.update(m.lower() for m in matches)
            lines.append(secret.sub('[REDACTED]', QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', line))[:200])
    return CommandResult(result.returncode, lines, sorted(markers))


def process_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return True
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def maintenance_lock(state_dir):
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / 'lock'

    def create():
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return None
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'pid': os.getpid(), 'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()}, stream)
        return path

    acquired = create()
    if acquired:
        return acquired
    try:
        if datetime.datetime.now().timestamp() - path.stat().st_mtime <= 7200:
            return None
    except FileNotFoundError:
        return create()
    guard = state_dir / 'lock.reclaim'
    fd = os.open(guard, os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            return None
        try:
            try:
                if datetime.datetime.now().timestamp() - path.stat().st_mtime <= 7200:
                    return None
                owner = read_json(path, {})
                if not isinstance(owner, dict) or process_alive(owner.get('pid')):
                    return None
                path.unlink()
            except FileNotFoundError:
                pass
            return create()
        finally:
            if os.name != 'nt':
                guard.unlink(missing_ok=True)
    finally:
        os.close(fd)
        if locked and os.name == 'nt':
            try:
                guard.unlink(missing_ok=True)
            except PermissionError:
                pass


def redact_lock_entry(value, key=''):
    if isinstance(value, dict):
        return {k: redact_lock_entry(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_lock_entry(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r'(https?://)[^/@\s]+@', r'\1[REDACTED]@', value, flags=re.I)
        value = QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', value)
        if key not in ('commit', 'skillFolderHash'):
            value = SECRET_PATTERN.sub('[REDACTED]', value)
    return value


def backup_skill(state_dir, name, target, info, lock_entry, all_copies=False, save_lock=True):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    backup = state_dir / 'backups' / name / stamp
    backup.mkdir(parents=True)
    shutil.copytree(target, backup / 'skill', ignore=lambda root, names: [name for name in names if excluded_entry(Path(root) / name)])
    copies = []
    seen = set()
    for copy in info.get('agent_copies', []):
        path = Path(copy['path'])
        if (all_copies or copy.get('identical')) and str(path) not in seen:
            seen.add(str(path))
            index = len(copies)
            shutil.copytree(path, backup / 'copies' / str(index), ignore=lambda root, names: [n for n in names if excluded_entry(Path(root) / n)])
            copies.append(str(path))
    (backup / 'lock-entry.json').write_text(json.dumps(redact_lock_entry(lock_entry), indent=2) + '\n', encoding='utf-8')
    links = [{'path': loc['path'], 'target': loc['resolved_path']} for loc in info.get('locations', [])
             if Path(loc['path']).is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(loc['path'])]
    metadata = {'name': name, 'resolved_path': str(target), 'hash': info['hash'], 'skillFolderHash': lock_entry.get('skillFolderHash'), 'timestamp': stamp, 'copies': copies, 'links': links}
    (backup / 'metadata.json').write_text(QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', json.dumps(metadata, indent=2)) + '\n', encoding='utf-8')
    return backup, stamp


def restore_skill(source, target):
    """Restore managed files without touching excluded entries in the target."""
    target.mkdir(parents=True, exist_ok=True)
    def remove_managed(directory):
        for entry in directory.iterdir():
            if excluded_entry(entry):
                continue
            if entry.is_dir():
                remove_managed(entry)
                if not any(entry.iterdir()):
                    entry.rmdir()
            else:
                entry.unlink()
    def restore_dir(src, dst):
        for entry in dst.iterdir():
            if excluded_entry(entry):
                continue
            saved = src / entry.name
            if entry.is_dir():
                if saved.is_dir():
                    restore_dir(saved, entry)
                else:
                    remove_managed(entry)
                    if not any(entry.iterdir()):
                        entry.rmdir()
            elif not saved.is_file():
                entry.unlink()
        for saved in src.iterdir():
            dest = dst / saved.name
            if excluded_entry(dest):
                continue
            if saved.is_dir():
                dest.mkdir(exist_ok=True)
                restore_dir(saved, dest)
            else:
                shutil.copy2(saved, dest)
    restore_dir(source, target)


def restore_backup(backup, target):
    metadata = read_json(backup / 'metadata.json', {})
    restore_skill(backup / 'skill', target)
    for index, path in enumerate(metadata.get('copies', [])):
        restore_skill(backup / 'copies' / str(index), Path(path))
    for index, link in enumerate(metadata.get('links', [])):
        path = Path(link['path'])
        is_link = path.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(path)
        if path.is_dir() and not is_link:
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
            quarantine = backup.parents[2] / 'backups' / 'replaced-links' / stamp
            quarantine.mkdir(parents=True)
            shutil.move(str(path), str(quarantine / str(index)))
        if not path.exists() and not is_link:
            create_discovery_link(path, Path(link['target']))


def append_log(state_dir, name, status, stamp):
    log = state_dir / 'logs' / 'maintenance.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'timestamp': stamp, 'name': name, 'status': status}) + '\n')


def create_discovery_link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, path, target_is_directory=True)
    except OSError:
        if os.name != 'nt':
            raise
        result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(path), str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if result.returncode:
            raise OSError('junction creation failed')


def divergent_copies(info, target):
    """Re-hash each previously discovered independent agent copy after an update."""
    digest = content_hash(target)
    problems = []
    for loc in info.get('locations', []):
        if loc.get('link_target') and not (Path(loc['path']).is_dir() and same_real_path(loc['path'], loc['link_target'])):
            problems.append(f"missing or changed discovery link at {loc['path']}")
    for copy in info['agent_copies']:
        try:
            path = Path(copy['path'])
            if not path.is_dir() or content_hash(path) != digest:
                problems.append(f"{copy['agent']} divergent copy at {path}")
        except OSError:
            problems.append(f"{copy['agent']} divergent or unreadable copy at {copy['path']}")
    return problems


def update_dependencies(dry_run=False, offline=False, max_age=None):
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    lock_path = None if dry_run else maintenance_lock(state_dir)
    if not dry_run and lock_path is None:
        return 3, {'message': 'Another maintenance operation holds the lock.', 'deps': []}
    try:
        checked = check_updates(dry_run=dry_run, offline=offline, max_age=max_age)
        inventory = collect(dry_run=True, no_probes=True)
        manifest = read_json(MANIFEST, {})
        state = read_json(state_dir / 'state.json', {})
        baselines = state.setdefault('baselines', {})
        lock = read_lock(home)
        status = {item['name']: item['update_status'] for item in checked['deps']}
        local = {item['name']: item for item in inventory['deps']}
        results = []
        failed = False
        updated = False
        for dep in manifest['dependencies']:
            name = dep['name']
            info = local[name]
            if not info['locations'] and dep.get('required') and dep['install_method'] == 'gentle-pi-package':
                results.append({'name': name, 'status': 'missing: install/update Gentle Shell (gentle-pi)'})
                continue
            if dep['install_method'] != 'skills-cli' or not dep.get('auto_safe'):
                continue
            item = {'name': name}
            results.append(item)
            valid_location = any(not loc['issues'] for loc in info['locations'])
            if not valid_location:
                existing = []
                for template in manifest['candidate_locations'] + dep.get('candidate_locations', []):
                    for alias in [name] + dep.get('aliases', []):
                        expanded = expand_path(template.replace('{name}', alias), home)
                        if expanded:
                            existing.extend(Path(p) for p in sorted(glob.glob(expanded)))
                            candidate = Path(expanded)
                            if not glob.has_magic(expanded) and candidate.is_symlink() and candidate not in existing:
                                existing.append(candidate)
                if existing:
                    item.update(status='needs_authorization', reason=f'invalid existing copy at {existing[0]}')
                    continue
            if not info['locations'] and dep.get('required'):
                source = dep.get('upstream_repo', '')
                match = re.fullmatch(r'https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?', source)
                skill_id = dep.get('skill_id', '')
                agents = [agent for agent in ('codex', 'claude-code') if agent in dep.get('agents', [])]
                if not match or not re.fullmatch(r'[A-Za-z0-9_-]+', skill_id) or not agents or any(v['broken_links'] for v in info['agents'].values()):
                    item.update(status='needs_authorization', reason='unverified source, skill id, agents or conflicting discovery link')
                    continue
                command = ['npx', 'skills@latest', 'add', match.group(1), '--skill', skill_id, '-g']
                for agent in agents:
                    command.extend(['-a', agent])
                command.append('-y')
                item['command'] = command
                if offline:
                    item.update(status='skipped', reason='offline')
                    continue
                if dry_run:
                    item['status'] = 'planned'
                    continue
                candidates = set()
                for template in manifest['candidate_locations'] + dep.get('candidate_locations', []):
                    for alias in [name] + dep.get('aliases', []):
                        expanded = expand_path(template.replace('{name}', alias), home)
                        if expanded and not glob.has_magic(expanded):
                            candidates.add(Path(expanded))
                existed = {p for p in candidates if os.path.lexists(p)}
                manager_lock = home / '.agents/.skill-lock.json'
                original_lock = manager_lock.read_bytes() if manager_lock.is_file() else None
                warnings = []; warning_markers = []
                try:
                    code = run_command(command)
                    warnings = getattr(code, 'warning_lines', [])
                    warning_markers = getattr(code, 'warning_markers', [])
                    new_lock = read_lock(home)
                    installed = resolve_dependency(dep, manifest, home, new_lock, {})
                    valid = (code == 0 and not warnings and installed['resolved_path'] and not installed['issues']
                             and name in new_lock and all(installed['agents'][agent]['visible'] for agent in agents))
                except Exception:
                    valid = False
                if not valid:
                    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
                    quarantine = state_dir / 'backups' / 'rejected-installs' / stamp
                    for index, path in enumerate(sorted(candidates - existed, key=str)):
                        if os.path.lexists(path):
                            quarantine.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(path), str(quarantine / str(index)))
                    if original_lock is not None:
                        manager_lock.parent.mkdir(parents=True, exist_ok=True)
                        manager_lock.write_bytes(original_lock)
                    elif os.path.lexists(manager_lock):
                        quarantine.mkdir(parents=True, exist_ok=True)
                        rejected_entry = read_lock(home).get(name, {})
                        (quarantine / 'lock-entry.json').write_text(json.dumps(redact_lock_entry(rejected_entry), indent=2) + '\n', encoding='utf-8')
                        manager_lock.unlink()
                    item.update(status='needs_authorization' if warnings else 'failed', reason='manager reported warnings' if warnings else 'installation or validation failed')
                    if warnings:
                        item.update(warning_lines=warnings, warning_markers=warning_markers)
                    failed = True
                else:
                    record_baseline(state, name, installed['hash'])
                    state.pop('last_check', None)
                    write_state(state_dir, state)
                    item['status'] = 'installed'
                    updated = True
                append_log(state_dir, name, item['status'], datetime.datetime.now(datetime.timezone.utc).isoformat())
                continue
            if name not in lock or not lock[name].get('skillFolderHash'):
                item.update(status='needs_authorization', reason='lock entry missing')
                continue
            expected_source = dep.get('upstream_repo', '').removeprefix('https://github.com/').removesuffix('.git').rstrip('/')
            if lock[name].get('source', '').lower() != expected_source.lower():
                item.update(status='needs_authorization', reason='lock source does not match verified manifest source')
                continue
            unsafe = [issue for issue in info['issues'] if issue in ('locally_modified', 'stub', 'divergent', 'duplicate', 'missing', 'invalid frontmatter', 'invalid name', 'missing description', 'unreadable')]
            if not info['resolved_path'] or name not in baselines or unsafe:
                item.update(status='needs_authorization', reason=', '.join(unsafe) or 'validated baseline missing')
                continue
            available = status.get(name, 'unknown')
            if available != 'update_available':
                item.update(status='skipped', reason=available)
                continue
            command = ['npx', 'skills@latest', 'update', name, '-g', '-y']
            item['command'] = command
            if dry_run:
                item['status'] = 'planned'
                continue
            target = Path(info['resolved_path'])
            backup, stamp = backup_skill(state_dir, name, target, info, lock[name])
            expected = [p.relative_to(target) for p in target.rglob('*') if p.is_file() and not p.is_symlink()]
            original_lock_path = home / '.agents/.skill-lock.json'
            original_lock = original_lock_path.read_bytes()
            warnings = []; warning_markers = []
            try:
                code = run_command(command)
                warnings = getattr(code, 'warning_lines', [])
                warning_markers = getattr(code, 'warning_markers', [])
                valid = code == 0 and not warnings and not frontmatter(target, name, dep.get('aliases', [])) and all((target / p).is_file() for p in expected)
                copy_problems = divergent_copies(info, target) if valid else []
            except Exception:
                valid = False
                copy_problems = []
            if copy_problems or not valid:
                restore_backup(backup, target)
                original_lock_path.parent.mkdir(parents=True, exist_ok=True)
                original_lock_path.write_bytes(original_lock)
                reason = 'manager reported warnings' if warnings else '; '.join(copy_problems) if copy_problems else 'update or validation failed; backup restored'
                item.update(status='needs_authorization' if warnings else 'failed', reason=reason, backup=str(backup))
                if warnings:
                    item.update(warning_lines=warnings, warning_markers=warning_markers)
                failed = True
            else:
                record_baseline(state, name, content_hash(target))
                state.pop('last_check', None)
                write_state(state_dir, state)
                item.update(status='updated', backup=str(backup))
                updated = True
            append_log(state_dir, name, item['status'], stamp)
        message = 'Update completed.'
        if checked['offline']:
            message += ' Offline: upstream updates could not be fully checked; unknown updates were skipped.'
        refresh = 'not needed'
        if updated:
            refresh = 'unavailable'
            if shutil.which('gentle-ai'):
                try:
                    refresh = 'ok' if run_command(['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
                except OSError:
                    refresh = 'failed'
            message += ' Pi/Gentle Shell sessions need /reload or restart and /skill-registry:refresh.'
        return (1 if failed else 0), {'deps': results, 'offline': checked['offline'], 'message': message, 'registry_refresh': refresh}
    finally:
        if lock_path is not None:
            lock_path.unlink(missing_ok=True)


def tracked_info(name, manifest, home, lock):
    dep = next((d for d in manifest['dependencies'] if d['name'] == name),
               {'name': name, 'required': False, 'install_method': 'skills-cli'})
    return resolve_dependency(dep, manifest, home, lock, {}), dep


def update_all(dry_run=False, offline=False, force=False):
    if offline:
        return 0, {'status': 'skipped', 'offline': True, 'message': 'Offline: global update skipped.', 'not_covered': []}
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    held = None if dry_run else maintenance_lock(state_dir)
    if not dry_run and held is None:
        return 3, {'status': 'failed', 'message': 'Another maintenance operation holds the lock.'}
    try:
        manifest = read_json(MANIFEST, {})
        lock = read_lock(home)
        manager_result = None if dry_run else manager_check()
        checked_sources, updates = trusted_manager_results(manager_result)
        checked_sources = {source.lower() for source in checked_sources}
        state = read_json(state_dir / 'state.json', {})
        baselines = state.setdefault('baselines', {})
        tracked_baselines = state.setdefault('tracked_baselines', {})
        not_covered = {dep['name'] for dep in manifest['dependencies'] if dep['install_method'] != 'skills-cli'}
        not_covered.update(name for name, entry in lock.items() if entry.get('sourceType') not in (None, 'github'))
        for root in (home / '.agents/skills', home / '.claude/skills'):
            if root.is_dir():
                not_covered.update(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith('.')
                                   and (p / 'SKILL.md').is_file() and p.name not in lock)
        targets = []
        unsafe = []
        roots = [Path(expand_path(root, home)) for roots in manifest['agent_discovery'].values()
                 for root in roots if expand_path(root, home)]
        for name, entry in lock.items():
            if not isinstance(name, str) or not name or Path(name).name != name or name in ('.', '..'):
                unsafe.append(str(name)); continue
            info, dep = tracked_info(name, manifest, home, lock)
            locations = [loc for loc in info['locations'] if any(Path(loc['path']).parent == root for root in roots)]
            if not locations:
                continue
            info['locations'] = locations
            selected = locations[0]
            info['resolved_path'], info['hash'] = selected['resolved_path'], selected['hash']
            if (selected['hash'] and baselines.get(name) == selected['hash']
                    and name in tracked_baselines and tracked_baselines[name] != selected['hash']
                    and all(loc['hash'] == selected['hash'] for loc in locations)):
                record_baseline(state, name, selected['hash'])
            if not selected['hash'] or (name in tracked_baselines and any(loc['hash'] != tracked_baselines[name] for loc in locations) and not force):
                unsafe.append(name)
            targets.append((dep, info, entry))
        command = ['npx', 'skills@latest', 'update', '-g', '-y']
        result = {'command': command, 'not_covered': sorted(not_covered),
                  'backups': [dep['name'] for dep, _, _ in targets], 'skills': []}
        if unsafe:
            result.update(status='needs_authorization', message='Unsafe installed dependencies prevent the global update.', unsafe=unsafe)
            return 1, result
        tracked = [(name, entry) for name, entry in lock.items() if entry.get('sourceType') in (None, 'github')]
        if not dry_run and tracked:
            trees = {}
            def current(name, entry):
                source = entry.get('source')
                if isinstance(source, str) and source.lower() in checked_sources:
                    return name not in updates
                path, old = entry.get('skillPath'), entry.get('skillFolderHash')
                if not isinstance(source, str) or not isinstance(path, str) or not old:
                    return False
                if source not in trees:
                    try:
                        trees[source] = fetch_tree(source)
                    except (OSError, ValueError, TypeError):
                        trees[source] = None
                tree = trees[source]
                folder = str(PurePosixPath(path).parent)
                return bool(tree and any(node.get('type') == 'tree' and node.get('path') == folder and node.get('sha') == old for node in tree.get('tree', [])))
            if all(current(name, entry) for name, entry in tracked):
                result.update(status='skipped', message='Nothing to update.', backups=[])
                return 0, result
        if dry_run:
            result.update(status='planned', message='Global update planned.', skills=[{'name': dep['name'], 'status': 'planned' if dep['name'] in tracked_baselines else 'no_baseline (backup planned)'} for dep, _, _ in targets])
            return 0, result
        backups = []
        original_lock_path = home / '.agents/.skill-lock.json'
        original_lock = original_lock_path.read_bytes() if original_lock_path.is_file() else None
        for dep, info, entry in targets:
            target = Path(info['resolved_path'])
            expected = [p.relative_to(target) for p in target.rglob('*') if p.is_file() and not p.is_symlink()]
            backup, stamp = backup_skill(state_dir, dep['name'], target, info, entry, all_copies=True, save_lock=not backups)
            backups.append((dep, target, expected, backup, stamp, info))
            result['skills'].append({'name': dep['name'], 'backup': str(backup), 'status': 'backed_up' if dep['name'] in tracked_baselines else f'no_baseline (backup at {backup})'})
        warnings = []; warning_markers = []
        try:
            code = run_command(command)
            warnings = getattr(code, 'warning_lines', [])
            warning_markers = getattr(code, 'warning_markers', [])
            valid = code == 0 and not warnings
            for dep, target, expected, _, _, _ in backups:
                valid = valid and not frontmatter(target, dep['name'], dep.get('aliases', [])) and all((target / p).is_file() for p in expected)
            copy_problems = [f"{dep['name']}: {problem}" for dep, target, _, _, _, info in backups for problem in divergent_copies(info, target)] if valid else []
        except Exception:
            valid = False
            copy_problems = []
        if copy_problems or not valid:
            for dep, target, _, backup, stamp, _ in backups:
                restore_backup(backup, target)
                append_log(state_dir, dep['name'], 'update_all_failed', stamp)
            if original_lock is not None:
                original_lock_path.write_bytes(original_lock)
            for item in result['skills']:
                item['validation'] = 'restored'
            if warnings:
                result.update(status='needs_authorization', message='manager reported warnings', warning_lines=warnings, warning_markers=warning_markers)
            else:
                result.update(status='failed', message='Global update failed; managed backups restored.')
            return 1, result
        for dep, target, _, _, stamp, _ in backups:
            digest = content_hash(target)
            record_baseline(state, dep['name'], digest)
            append_log(state_dir, dep['name'], 'updated_all', stamp)
        for item in result['skills']:
            item['validation'] = 'ok'
        state['tracked_baselines'] = tracked_baselines
        state['baselines'] = baselines
        state.pop('last_check', None)
        write_state(state_dir, state)
        refresh = 'unavailable'
        if shutil.which('gentle-ai'):
            try:
                refresh = 'ok' if run_command(['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
            except OSError:
                refresh = 'failed'
        result.update(status='updated', registry_refresh=refresh, message='Global update completed. Pi/Gentle Shell sessions need /reload or restart and /skill-registry:refresh.')
        return 0, result
    finally:
        if held is not None:
            held.unlink(missing_ok=True)


def rollback_dependency(name=None, timestamp=None, dry_run=False):
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    manifest = read_json(MANIFEST, {})
    deps = {dep['name']: dep for dep in manifest['dependencies']}
    root = state_dir / 'backups'
    if name is None:
        backups = []
        for folder in sorted(root.iterdir()) if root.is_dir() else []:
            if folder.is_dir() and not folder.is_symlink():
                backups.extend({'name': folder.name, 'timestamp': p.name} for p in sorted(folder.iterdir()) if p.is_dir() and (p / 'metadata.json').is_file())
        return 0, {'message': 'Available backups.', 'backups': backups}
    if not name or Path(name).name != name or name in ('.', '..') or (timestamp is not None and not re.fullmatch(r'\d{8}T\d{6}\.\d{6}Z', timestamp)):
        return 1, {'message': 'Invalid dependency or backup timestamp.', 'status': 'failed'}
    folder = root / name
    candidates = sorted((p for p in folder.iterdir() if p.is_dir() and re.fullmatch(r'\d{8}T\d{6}\.\d{6}Z', p.name)), reverse=True) if folder.is_dir() else []
    chosen = next((p for p in candidates if timestamp is None or p.name == timestamp), None)
    if not chosen:
        return 1, {'message': 'Backup not found.', 'status': 'failed'}
    metadata = read_json(chosen / 'metadata.json', {})
    info, dep = tracked_info(name, manifest, home, read_lock(home))
    target = Path(info['resolved_path']) if info['resolved_path'] else Path(metadata.get('resolved_path', ''))
    roots = [Path(expand_path(root, home)).resolve() for paths in manifest['agent_discovery'].values()
             for root in paths if expand_path(root, home)]
    allowed = any(root.is_relative_to(home.resolve()) and target.resolve().is_relative_to(root) and target.resolve() != root for root in roots)
    if not target.is_absolute() or not allowed or metadata.get('name') != name or metadata.get('resolved_path') != str(target) or chosen.is_symlink() or not (chosen / 'skill').is_dir() or frontmatter(chosen / 'skill', name, dep.get('aliases', [])):
        return 1, {'message': 'Backup or current skill is invalid.', 'status': 'failed'}
    copies = metadata.get('copies', [])
    if not isinstance(copies, list) or any(
            not isinstance(value, str) or not Path(value).is_absolute()
            or Path(value).name != name or Path(value).parent.resolve() not in roots
            or Path(value).is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(value)
            or not (chosen / 'copies' / str(index)).is_dir()
            for index, value in enumerate(copies)):
        return 1, {'message': 'Backup or current skill is invalid.', 'status': 'failed'}
    links = metadata.get('links', [])
    if not isinstance(links, list) or any(
            not isinstance(link, dict) or not isinstance(link.get('path'), str)
            or not isinstance(link.get('target'), str) or not Path(link['path']).is_absolute()
            or Path(link['path']).name != name or Path(link['path']).parent.resolve() not in roots
            or not same_real_path(link['target'], target)
            for link in links):
        return 1, {'message': 'Backup or current skill is invalid.', 'status': 'failed'}
    if dry_run:
        return 0, {'message': 'Rollback planned.', 'status': 'planned', 'name': name, 'timestamp': chosen.name}
    lock_path = maintenance_lock(state_dir)
    if lock_path is None:
        return 3, {'message': 'Another maintenance operation holds the lock.', 'status': 'failed'}
    try:
        latest, _ = tracked_info(name, manifest, home, read_lock(home))
        if latest['resolved_path'] != info['resolved_path'] or latest['hash'] != info['hash']:
            return 1, {'message': 'Current skill changed before the lock was acquired.', 'status': 'failed'}
        current_lock = read_lock(home)
        if target.is_dir():
            backup, stamp = backup_skill(state_dir, name, target, latest, current_lock.get(name, {}), all_copies=True)
        else:
            backup, stamp = None, datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        try:
            restore_backup(chosen, target)
            if frontmatter(target, name, dep.get('aliases', [])):
                raise ValueError('invalid restored skill')
        except (OSError, ValueError):
            if backup is not None:
                restore_backup(backup, target)
            append_log(state_dir, name, 'rollback_failed', stamp)
            return 1, {'message': 'Rollback failed; current version restored.', 'status': 'failed'}
        state = read_json(state_dir / 'state.json', {})
        record_baseline(state, name, content_hash(target))
        state.pop('last_check', None)
        write_state(state_dir, state)
        lock_file = home / '.agents/.skill-lock.json'
        lock_data = read_json(lock_file, {})
        saved_entry = read_json(chosen / 'lock-entry.json', {})
        if not (chosen / 'lock-entry.json').exists():
            saved_entry = {key: metadata[key] for key in ('skillFolderHash', 'commit') if metadata.get(key) is not None}
        if isinstance(saved_entry, dict) and saved_entry:
            current_entry = lock_data.setdefault('skills', {}).setdefault(name, {})
            for key, value in saved_entry.items():
                if '[REDACTED]' not in json.dumps(value):
                    current_entry[key] = value
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            lock_file.write_text(json.dumps(lock_data, indent=2) + '\n', encoding='utf-8')
        append_log(state_dir, name, 'restored', stamp)
        return 0, {'message': 'Backup restored.', 'status': 'restored', 'name': name, 'timestamp': chosen.name, 'backup': str(backup)}
    finally:
        lock_path.unlink(missing_ok=True)


def same_real_path(first, second):
    return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))


def shim_owned(content, target):
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError:
        return False
    target = str(target)
    variants = [target, target.replace('\\', '/')]
    if os.name == 'nt' and len(target) >= 3 and target[1:3] == ':\\':
        variants.append('/' + target[0] + target[2:].replace('\\', '/'))
    if os.name == 'nt':
        text = text.casefold()
        variants = [value.casefold() for value in variants]
    return any(value in text for value in variants)


def install_skill(uninstall=False, dry_run=False, force=False, agent_dirs=None, bin_dir=None):
    home = user_home()
    canonical = Path(__file__).resolve().parent.parent
    manifest = read_json(MANIFEST, {})
    name = manifest['self']['name']
    discovery = manifest['agent_discovery']
    roots = [next(root for root in discovery['codex'] if root == '~/.agents/skills'),
             next(root for root in discovery['claude-code'] if root == '~/.claude/skills')]
    roots = [Path(expand_path(root, home)) for root in roots] + [Path(p).expanduser() for p in (agent_dirs or [])]
    links = list(dict.fromkeys(root.absolute() / name for root in roots))
    bindir = Path(bin_dir).expanduser().absolute() if bin_dir else home / 'bin'
    shell_target = shlex.quote(str(canonical / 'scripts/rtb-ui-update.sh'))
    if os.name == 'nt':
        shell_target = '"$(cygpath -u ' + shell_target + ')"'
    shell = '#!/usr/bin/env bash\nexec ' + shell_target + ' "$@"\n'
    shims = {bindir / 'rtb-ui-update': shell.encode('utf-8')}
    if os.name == 'nt':
        shims[bindir / 'rtb-ui-update.cmd'] = ('@echo off\r\ncall "' + str(canonical / 'scripts/rtb-ui-update.cmd') + '" %*\r\n').encode('utf-8')
    actions = []
    failed = False
    for path in links:
        link = path.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(path)
        exists = link or path.exists()
        ours = link and same_real_path(path, canonical)
        if uninstall:
            status = 'planned' if ours and dry_run else 'removed' if ours else 'unchanged'
        elif ours:
            status = 'unchanged'
        elif exists and (not link or not force):
            status = 'conflict'; failed = True
        else:
            status = 'planned' if dry_run else 'linked'
        actions.append({'path': str(path), 'status': status})
        if status in ('linked', 'removed'):
            try:
                if link:
                    if getattr(os.path, 'isjunction', lambda _: False)(path):
                        os.rmdir(path)
                    else:
                        path.unlink()
                if status == 'linked':
                    create_discovery_link(path, canonical)
            except OSError as exc:
                actions[-1].update(status='failed', reason=str(exc)); failed = True
    for path, content in shims.items():
        link = path.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(path)
        exists = link or path.exists()
        try:
            existing = path.read_bytes() if exists and not link and path.is_file() else None
            target = canonical / 'scripts' / ('rtb-ui-update.cmd' if path.suffix == '.cmd' else 'rtb-ui-update.sh')
            ours = existing is not None and shim_owned(existing, target)
            if uninstall:
                status = 'planned' if ours and dry_run else 'removed' if ours else 'unchanged'
            elif existing == content:
                status = 'unchanged'
            elif exists and (existing is None or (not ours and not force)):
                status = 'conflict'; failed = True
            else:
                status = 'planned' if dry_run else 'updated' if exists else 'created'
            actions.append({'path': str(path), 'status': status})
            if status == 'removed':
                path.unlink()
            elif status in ('created', 'updated'):
                if exists and not ours:
                    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
                    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
                    backup = state_dir / 'backups' / 'shims' / stamp
                    backup.mkdir(parents=True, exist_ok=False)
                    shutil.copy2(path, backup / path.name)
                    actions[-1]['backup'] = str(backup / path.name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                if path.suffix != '.cmd':
                    path.chmod(0o755)
        except OSError as exc:
            actions.append({'path': str(path), 'status': 'failed', 'reason': str(exc)}); failed = True
    on_path = any(os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(bindir)) for p in os.environ.get('PATH', '').split(os.pathsep) if p)
    warning = '' if on_path or uninstall else f'{bindir} is not on PATH.'
    refresh = 'not run'
    if not uninstall and not dry_run and not failed and shutil.which('gentle-ai'):
        try:
            refresh = 'ok' if run_command(['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
        except OSError:
            refresh = 'failed'
    return (1 if failed else 0), {'actions': actions, 'warning': warning, 'registry_refresh': refresh,
        'message': 'Pi/Gentle Shell: /reload or restart; Claude Code/Codex: start a new session.'}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--json', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--dry-run', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--offline', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--project', default=argparse.SUPPRESS, help='inspect this project directory; otherwise detect the current Git repository')
    common.add_argument('--no-probes', action='store_true', default=argparse.SUPPRESS)
    common.add_argument('--max-age', type=float, default=argparse.SUPPRESS, metavar='MINUTES', help='reuse a recent check for up to MINUTES')
    common.add_argument('--policy', choices=['auto-safe', 'check-only'], default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('status', 'doctor', 'check', 'update', 'update-all'):
        command_parser = sub.add_parser(name, parents=[common])
        if name == 'check':
            command_parser.add_argument('--save-cache', action='store_true', help='save the online check for later reuse')
        if name == 'update-all':
            command_parser.add_argument('--force', action='store_true', help='allow backed-up locally modified tracked skills')
    for name in ('install', 'uninstall'):
        install_parser = sub.add_parser(name, parents=[common], help=f'{name} global discovery links and command shims')
        install_parser.add_argument('--agent-dir', action='append', help='additional agent skills directory (repeatable)')
        install_parser.add_argument('--bin-dir', help='directory for command shims')
        if name == 'install':
            install_parser.add_argument('--force', action='store_true', help='replace foreign links, never real files or directories')
    rollback_parser = sub.add_parser('rollback', parents=[common])
    rollback_parser.add_argument('dep', nargs='?', help='dependency to restore; omit to list backups')
    rollback_parser.add_argument('--to', metavar='TIMESTAMP', help='restore a specific backup')
    args = parser.parse_args(argv)
    if getattr(args, 'max_age', 0) < 0:
        parser.error('--max-age must not be negative')
    if args.command in ('install', 'uninstall'):
        code, data = install_skill(args.command == 'uninstall', getattr(args, 'dry_run', False), getattr(args, 'force', False), args.agent_dir, args.bin_dir)
        if getattr(args, 'json', False):
            print(json.dumps(data, indent=2))
        else:
            for action in data['actions']:
                print(f"{action['status']}: {action['path']}" + (f" - {action['reason']}" if 'reason' in action else ''))
            if data['warning']:
                print('warning: ' + data['warning'])
            print(data['message'])
        return code
    if args.command == 'check' or (args.command in ('update', 'update-all') and getattr(args, 'policy', 'auto-safe') == 'check-only'):
        data = check_updates(getattr(args, 'dry_run', False), getattr(args, 'offline', False), getattr(args, 'max_age', None), save_cache=getattr(args, 'save_cache', False))
        if args.command == 'update':
            manifest = read_json(MANIFEST, {})
            by_name = {dep['name']: dep for dep in manifest['dependencies']}
            for item in data['deps']:
                dep = by_name[item['name']]
                if not item['resolved_path'] and dep.get('required'):
                    item['update_status'] = ('missing (would install)' if dep['install_method'] == 'skills-cli' else 'missing: install/update Gentle Shell (gentle-pi)')
        if getattr(args, 'json', False):
            print(json.dumps(data, indent=2))
        else:
            print(data['message'])
            for dep in data['deps']:
                print(f"{dep['name']:<28} {dep['update_status']}" + (f" - {dep['message']}" if 'message' in dep else ''))
        return 0
    if args.command == 'update':
        code, data = update_dependencies(getattr(args, 'dry_run', False), getattr(args, 'offline', False), getattr(args, 'max_age', None))
        if getattr(args, 'json', False):
            print(json.dumps(data, indent=2))
        else:
            print(data['message'])
            for dep in data['deps']:
                detail = ' '.join(dep['command']) if dep.get('status') == 'planned' else dep.get('reason', '')
                print(f"{dep['name']:<28} {dep['status']}: {detail}")
                if dep.get('warning_lines'):
                    print('Markers: ' + ', '.join(dep['warning_markers']))
                    for line in dep['warning_lines']:
                        print(line)
        return code
    if args.command == 'update-all':
        code, data = update_all(getattr(args, 'dry_run', False), getattr(args, 'offline', False), getattr(args, 'force', False))
        if getattr(args, 'json', False):
            print(json.dumps(data, indent=2))
        else:
            print(data['message'])
            print('Not covered: ' + (', '.join(data.get('not_covered', [])) or 'none'))
            if data.get('warning_lines'):
                print('Markers: ' + ', '.join(data['warning_markers']))
                for line in data['warning_lines']:
                    print(line)
            for item in data.get('skills', []):
                print(f"{item['name']}: {item['status']}" + (f"; validation: {item['validation']}" if 'validation' in item else ''))
            if data.get('unsafe'):
                print('Refused: ' + ', '.join(data['unsafe']))
            if data.get('status') == 'planned':
                print('Backups planned: ' + ', '.join(data['backups']))
                print(' '.join(data['command']))
        return code
    if args.command == 'rollback':
        if args.to and not args.dep:
            parser.error('--to requires a dependency')
        code, data = rollback_dependency(args.dep, args.to, getattr(args, 'dry_run', False))
        if getattr(args, 'json', False):
            print(json.dumps(data, indent=2))
        else:
            print(data['message'])
            for backup in data.get('backups', []):
                print(f"{backup['name']} {backup['timestamp']}")
        return code
    if args.command not in ('status', 'doctor'):
        print('not implemented yet'); return 2
    data = collect(getattr(args, 'dry_run', False), getattr(args, 'project', None), getattr(args, 'no_probes', False) or getattr(args, 'offline', False))
    if args.command == 'doctor':
        data['diagnostics'] = diagnostics(data)
        data['warnings'] = fallback_warnings(data)
    if getattr(args, 'json', False):
        print(json.dumps(data, indent=2))
    else:
        for dep in data['deps']:
            count = sum(copy['identical'] for copy in dep['agent_copies'])
            copies = f" ({count} identical agent {'copy' if count == 1 else 'copies'})" if count else ''
            print(f"{dep['name']:<28} {dep['status']:<18} {dep['resolved_path'] or '-'}{copies}")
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
