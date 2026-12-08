"""Manager-first upstream update checks."""
import datetime
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import urllib.request

from .paths import MANIFEST, user_home
from .report import collect
from .resolver import read_lock
from .state import read_json, write_state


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
    count = re.search(r'(?im)^\s*(\d+)\s+skill\(s\) can be updated\b', result.stdout)
    signal = updates or count or re.search(r'(?im)^\s*.*\bup[ -]to[ -]date\b', result.stdout)
    if (count and int(count.group(1)) > 0 and not updates) or not signal or re.search(r'(?im)^\s*(?:fatal|error)\b', result.stderr):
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


def check_updates(dry_run=False, offline=False, max_age=None, use_manager=True, save_cache=True, *, manifest_path=MANIFEST, collect_fn=collect, manager_fn=None, fetch_fn=None):
    if manager_fn is None:
        manager_fn = manager_check
    if fetch_fn is None:
        fetch_fn = fetch_tree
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
    strategy = 'manager' if use_manager else 'github'
    if (max_age is not None and not offline and isinstance(cached, dict)
            and cached.get('lock_digest') == lock_digest and state.get('last_check_strategy', cached.get('strategy')) == strategy
            and not cached.get('offline')):
        try:
            age = (now - datetime.datetime.fromisoformat(cached['timestamp'])).total_seconds()
            if 0 <= age <= max_age * 60:
                return {**cached, 'strategy': strategy, 'manager_exit_code': None, 'reused': True}
        except (KeyError, TypeError, ValueError):
            pass
    manifest = read_json(manifest_path, {})
    lock = read_lock(home)
    inventory = collect_fn(dry_run=True, no_probes=True)
    installed = {dep['name']: dep for dep in inventory['deps']}
    manager_result = manager_fn() if use_manager and not offline else None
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
                        trees[source] = fetch_fn(source)
                    except (OSError, EOFError, http.client.HTTPException, ValueError, TypeError):
                        trees[source] = None
                tree = trees[source]
                if tree is None:
                    unavailable = True
                else:
                    folder = str(PurePosixPath(skill_path).parent)
                    match = tree if folder in ('', '.') else next((node for node in tree.get('tree', []) if node.get('type') == 'tree' and node.get('path') == folder), None)
                    if match and match.get('sha'):
                        item['update_status'] = 'up_to_date' if match['sha'] == old_hash else 'update_available'
        entries.append(item)
    result = {'timestamp': now.isoformat(), 'deps': entries, 'offline': unavailable, 'lock_digest': lock_digest,
              'manager_exit_code': manager_result.returncode if manager_result is not None else None,
              'message': 'Offline: upstream updates could not be fully checked; using local state.' if unavailable else 'Upstream check completed.',
              'reused': False, 'strategy': strategy}
    if save_cache and not dry_run:
        if unavailable:
            if 'last_check' in state:
                state.pop('last_check')
                state.pop('last_check_strategy', None)
                try:
                    write_state(state_dir, state)
                except OSError:
                    pass
        else:
            state['last_check'] = result
            state['last_check_strategy'] = strategy
            write_state(state_dir, state)
    return result


