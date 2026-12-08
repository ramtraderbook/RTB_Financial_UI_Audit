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

# Path-based imports (including importlib-loaded tests) need the script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rtb_ui.paths import AGENT_CLI, MANIFEST, expand_path, same_real_path, user_home
from rtb_ui.hashing import QUERY_SECRET_PATTERN, SECRET_PATTERN, content_hash, excluded_entry, redact_lock_entry
from rtb_ui.state import append_log, process_alive, read_json, record_baseline, write_state
from rtb_ui.state import maintenance_lock as _maintenance_lock
from rtb_ui.probes import probe_mcp, mcp_json_status, project_inventory, tool_status
from rtb_ui.resolver import frontmatter, agent_visibility, read_lock, resolve_dependency
from rtb_ui.report import collect as _collect, diagnostics, fallback_warnings, render_report
from rtb_ui.check import fetch_tree, manager_check, parse_manager_check, trusted_manager_results
from rtb_ui.check import check_updates as _check_updates


def maintenance_lock(state_dir):
    # Keep process_alive patchable on the entrypoint for existing callers.
    return _maintenance_lock(state_dir, alive=process_alive)


def collect(dry_run=False, project=None, no_probes=False):
    return _collect(dry_run, project, no_probes, manifest_path=MANIFEST)


def check_updates(dry_run=False, offline=False, max_age=None, use_manager=True, save_cache=True):
    return _check_updates(dry_run, offline, max_age, use_manager, save_cache,
                          manifest_path=MANIFEST, collect_fn=collect,
                          manager_fn=manager_check, fetch_fn=fetch_tree)


class CommandResult(int):
    def __new__(cls, code, lines, markers):
        value = super().__new__(cls, code)
        value.warning_lines = lines
        value.warning_markers = markers
        return value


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
    return render_report(data, args.command, getattr(args, 'json', False))


if __name__ == '__main__':
    sys.exit(main())
