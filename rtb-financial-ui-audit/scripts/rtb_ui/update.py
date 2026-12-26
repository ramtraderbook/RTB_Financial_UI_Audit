"""Update approved dependencies, including missing installations."""
import datetime
import fnmatch
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat


def normalize_source(source, *, require_url=False):
    if not isinstance(source, str):
        return None
    source = source.rstrip('/')
    if source.lower().endswith('.git'):
        source = source[:-4]
    pattern = r'https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)' if require_url else r'(?:https://github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)'
    match = re.fullmatch(pattern, source, re.IGNORECASE | re.ASCII)
    return match.group(1) if match else None


def full_tree_hash(root):
    """Hash every entry without following links; reject ambiguous trees."""
    digest = hashlib.sha256()
    def visit(path, relative):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('link or reparse point in tree')
        if stat.S_ISDIR(info.st_mode):
            digest.update(b'D' + len(relative).to_bytes(8, 'big') + relative)
            with os.scandir(path) as entries:
                children = sorted((entry.name for entry in entries))
            for name in children:
                child_relative = (relative + b'/' if relative else b'') + os.fsencode(name)
                visit(path / name, child_relative)
        elif stat.S_ISREG(info.st_mode):
            digest.update(b'F' + len(relative).to_bytes(8, 'big') + relative + (info.st_mode & 0o111).to_bytes(2, 'big'))
            with path.open('rb') as stream:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    digest.update(chunk)
            digest.update(info.st_size.to_bytes(8, 'big'))
        else:
            raise ValueError('unsupported tree entry')
    visit(root, b'')
    return digest.digest()


def state_error_description(exc, api):
    description = api['redact_lock_entry'](str(exc))
    description = ''.join(' ' if ord(char) < 32 or ord(char) == 127 else char for char in description)
    return f"{type(exc).__name__}: {' '.join(description.split())}"


def update_dependencies(dry_run=False, offline=False, max_age=None, *, api):
    home = api['user_home']()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    lock_path = None if dry_run else api['maintenance_lock'](state_dir)
    if not dry_run and lock_path is None:
        return 3, {'message': 'Another maintenance operation holds the lock.', 'deps': []}
    try:
        checked = api['check_updates'](dry_run=dry_run, offline=offline, max_age=max_age)
        inventory = api['collect'](dry_run=True, no_probes=True)
        manifest = api['read_json'](api['MANIFEST'], {})
        state = api['read_json'](state_dir / 'state.json', {})
        baselines = state.setdefault('baselines', {})
        lock = api['read_lock'](home)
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
            expected_source = normalize_source(dep.get('upstream_repo'), require_url=True)
            def approved_lock(entries):
                entry = entries.get(name)
                actual = normalize_source(entry.get('source')) if isinstance(entry, dict) else None
                return bool(expected_source and actual and actual.lower() == expected_source.lower())
            item = {'name': name}
            results.append(item)
            valid_location = any(not loc['issues'] for loc in info['locations'])
            if not valid_location:
                existing = []
                for template in manifest['candidate_locations'] + dep.get('candidate_locations', []):
                    for alias in [name] + dep.get('aliases', []):
                        expanded = api['expand_path'](template.replace('{name}', alias), home)
                        if expanded:
                            existing.extend(Path(p) for p in sorted(glob.glob(expanded)))
                            candidate = Path(expanded)
                            if not glob.has_magic(expanded) and candidate.is_symlink() and candidate not in existing:
                                existing.append(candidate)
                if existing:
                    item.update(status='needs_authorization', reason=f'invalid existing copy at {existing[0]}')
                    continue
            if not info['locations'] and dep.get('required'):
                skill_id = dep.get('skill_id', '')
                agents = [agent for agent in ('codex', 'claude-code') if agent in dep.get('agents', [])]
                if not expected_source or not re.fullmatch(r'[A-Za-z0-9_-]+', skill_id) or not agents or any(v['broken_links'] for v in info['agents'].values()):
                    item.update(status='needs_authorization', reason='unverified source, skill id, agents or conflicting discovery link')
                    continue
                command = ['npx', 'skills@latest', 'add', expected_source, '--skill', skill_id, '-g']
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
                patterns = set()
                for template in manifest['candidate_locations'] + dep.get('candidate_locations', []):
                    for alias in [name] + dep.get('aliases', []):
                        expanded = api['expand_path'](template.replace('{name}', alias), home)
                        if expanded:
                            patterns.add(expanded)
                            if not glob.has_magic(expanded):
                                candidates.add(Path(expanded))
                explicit = candidates.copy()
                candidates.update(Path(p) for pattern in patterns for p in glob.glob(pattern))
                existed = {p for p in candidates if os.path.lexists(p)}
                manager_lock = home / '.agents/.skill-lock.json'
                original_lock = manager_lock.read_bytes() if manager_lock.is_file() else None
                warnings = []; warning_markers = []
                try:
                    code = api['run_command'](command)
                    warnings = getattr(code, 'warning_lines', [])
                    warning_markers = getattr(code, 'warning_markers', [])
                    new_lock = api['read_lock'](home)
                    installed = api['resolve_dependency'](dep, manifest, home, new_lock, {})
                    valid = (code == 0 and not warnings and installed['resolved_path'] and not installed['issues']
                             and approved_lock(new_lock) and all(installed['agents'][agent]['visible'] for agent in agents))
                except Exception:
                    valid = False
                if valid:
                    try:
                        api['record_baseline'](state, name, installed['hash'])
                        state.pop('last_check', None)
                        api['write_state'](state_dir, state)
                    except Exception as exc:
                        item['state_error'] = state_error_description(exc, api)
                        valid = False
                        state = api['read_json'](state_dir / 'state.json', {})
                        baselines = state.setdefault('baselines', {})
                if not valid:
                    candidates.update(Path(p) for pattern in patterns for p in glob.glob(pattern))
                    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
                    quarantine = state_dir / 'backups' / 'rejected-installs' / stamp
                    primary = home / '.agents' / 'skills' / name
                    new_candidates = [path for path in sorted(candidates - existed, key=str) if os.path.lexists(path)]
                    wildcard_candidates = {path for path in new_candidates if path != primary and path not in explicit
                                           and any(glob.has_magic(pattern) and fnmatch.fnmatch(str(path), pattern) for pattern in patterns)}
                    try:
                        primary_hash = full_tree_hash(primary) if wildcard_candidates and primary not in existed else None
                    except (OSError, ValueError, RecursionError):
                        primary_hash = None
                    preserved = []
                    for index, path in enumerate(new_candidates):
                        if os.path.lexists(path):
                            wildcard = path in wildcard_candidates
                            if wildcard:
                                try:
                                    matches = primary_hash is not None and full_tree_hash(path) == primary_hash
                                except (OSError, ValueError, RecursionError):
                                    matches = False
                                if not matches:
                                    preserved.append(str(path))
                                    continue
                            quarantine.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(path), str(quarantine / str(index)))
                    if preserved:
                        item['preserved_wildcard_matches'] = preserved
                    if original_lock is not None:
                        manager_lock.parent.mkdir(parents=True, exist_ok=True)
                        manager_lock.write_bytes(original_lock)
                    elif os.path.lexists(manager_lock):
                        quarantine.mkdir(parents=True, exist_ok=True)
                        rejected_entry = api['read_lock'](home).get(name, {})
                        (quarantine / 'lock-entry.json').write_text(json.dumps(api['redact_lock_entry'](rejected_entry), indent=2) + '\n', encoding='utf-8')
                        manager_lock.unlink()
                    item.update(status='needs_authorization' if warnings else 'failed', reason='manager reported warnings' if warnings else 'installation or validation failed')
                    if warnings:
                        item.update(warning_lines=warnings, warning_markers=warning_markers)
                    failed = True
                else:
                    item['status'] = 'installed'
                    updated = True
                api['append_log'](state_dir, name, item['status'], datetime.datetime.now(datetime.timezone.utc).isoformat())
                continue
            if name not in lock or not lock[name].get('skillFolderHash'):
                item.update(status='needs_authorization', reason='lock entry missing')
                continue
            if not approved_lock(lock):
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
            if offline:
                item.update(status='skipped', reason='offline')
                continue
            command = ['npx', 'skills@latest', 'update', name, '-g', '-y']
            item['command'] = command
            if dry_run:
                item['status'] = 'planned'
                continue
            target = Path(info['resolved_path'])
            backup, stamp = api['backup_skill'](state_dir, name, target, info, lock[name])
            expected = [p.relative_to(target) for p in target.rglob('*') if p.is_file() and not p.is_symlink()]
            original_lock_path = home / '.agents/.skill-lock.json'
            original_lock = original_lock_path.read_bytes()
            warnings = []; warning_markers = []
            try:
                code = api['run_command'](command)
                warnings = getattr(code, 'warning_lines', [])
                warning_markers = getattr(code, 'warning_markers', [])
                valid = code == 0 and not warnings and approved_lock(api['read_lock'](home)) and not api['frontmatter'](target, name, dep.get('aliases', [])) and all((target / p).is_file() for p in expected)
                copy_problems = api['divergent_copies'](info, target) if valid else []
            except Exception:
                valid = False
                copy_problems = []
            if valid and not copy_problems:
                try:
                    api['record_baseline'](state, name, api['content_hash'](target))
                    state.pop('last_check', None)
                    api['write_state'](state_dir, state)
                except Exception as exc:
                    item['state_error'] = state_error_description(exc, api)
                    valid = False
                    state = api['read_json'](state_dir / 'state.json', {})
                    baselines = state.setdefault('baselines', {})
            if copy_problems or not valid:
                api['restore_backup'](backup, target)
                try:
                    original_lock_path.parent.mkdir(parents=True, exist_ok=True)
                    original_lock_path.write_bytes(original_lock)
                except OSError as exc:
                    item.update(lock_recovery='restore_failed', lock_restore_error=str(exc))
                reason = 'manager reported warnings' if warnings else '; '.join(copy_problems) if copy_problems else 'update or validation failed; backup restored'
                item.update(status='needs_authorization' if warnings else 'failed', reason=reason, backup=str(backup))
                if warnings:
                    item.update(warning_lines=warnings, warning_markers=warning_markers)
                failed = True
            else:
                item.update(status='updated', backup=str(backup))
                updated = True
            api['append_log'](state_dir, name, item['status'], stamp)
        message = 'Dry run: no changes made.' if dry_run else 'Update completed.'
        if checked['offline']:
            message += ' Offline: upstream updates could not be fully checked; unknown updates were skipped.'
        refresh = 'not needed'
        if updated:
            refresh = 'unavailable'
            if shutil.which('gentle-ai'):
                try:
                    refresh = 'ok' if api['run_command'](['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
                except OSError:
                    refresh = 'failed'
            message += ' Pi/Gentle Shell sessions need /reload or restart and /skill-registry:refresh.'
        return (1 if failed else 0), {'deps': results, 'offline': checked['offline'], 'message': message, 'registry_refresh': refresh}
    finally:
        if lock_path is not None:
            lock_path.unlink(missing_ok=True)


