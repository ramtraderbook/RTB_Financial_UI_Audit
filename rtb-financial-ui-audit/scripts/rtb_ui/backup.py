"""Backup, restore and rollback managed skills."""
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

from .hashing import QUERY_SECRET_PATTERN, content_hash, excluded_entry, redact_lock_entry
from .install import create_discovery_link, is_junction
from .paths import MANIFEST, expand_path, same_real_path, user_home
from .resolver import frontmatter, read_lock, resolve_dependency
from .state import append_log, maintenance_lock, read_json, record_baseline, write_state


def tracked_info(name, manifest, home, lock):
    dep = next((d for d in manifest['dependencies'] if d['name'] == name),
               {'name': name, 'required': False, 'install_method': 'skills-cli'})
    return resolve_dependency(dep, manifest, home, lock, {}), dep


def backup_skill(state_dir, name, target, info, lock_entry, all_copies=False, save_lock=True):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    backup = state_dir / 'backups' / name / stamp
    backup.mkdir(parents=True)
    shutil.copytree(target, backup / 'skill', ignore=lambda root, names: [name for name in names if excluded_entry(Path(root) / name) or is_junction(Path(root) / name)])
    copies = []
    seen = set()
    for copy in info.get('agent_copies', []):
        path = Path(copy['path'])
        if (all_copies or copy.get('identical')) and str(path) not in seen:
            seen.add(str(path))
            index = len(copies)
            shutil.copytree(path, backup / 'copies' / str(index), ignore=lambda root, names: [n for n in names if excluded_entry(Path(root) / n) or is_junction(Path(root) / n)])
            copies.append(str(path))
    if save_lock:
        (backup / 'lock-entry.json').write_text(json.dumps(redact_lock_entry(lock_entry), indent=2) + '\n', encoding='utf-8')
    links = [{'path': loc['path'], 'target': loc['resolved_path']} for loc in info.get('locations', [])
             if Path(loc['path']).is_symlink() or is_junction(Path(loc['path']))]
    metadata = {'name': name, 'resolved_path': str(target), 'hash': info['hash'], 'skillFolderHash': lock_entry.get('skillFolderHash'), 'timestamp': stamp, 'copies': copies, 'links': links}
    (backup / 'metadata.json').write_text(QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', json.dumps(metadata, indent=2)) + '\n', encoding='utf-8')
    return backup, stamp


def is_link(path):
    return os.path.islink(path) or is_junction(path)


def unlink_link(path):
    if is_junction(path):
        path.rmdir()
    else:
        path.unlink()


def restore_skill(source, target, recovery=None, displaced=None):
    """Restore managed files without touching excluded entries in the target."""
    if is_link(target):
        raise ValueError('restore target is a link')
    target.mkdir(parents=True, exist_ok=True)
    def remove_managed(directory):
        for entry in directory.iterdir():
            if excluded_entry(source / entry.name):
                continue
            if is_link(entry):
                unlink_link(entry)
                continue
            if entry.is_dir():
                remove_managed(entry)
                if not any(entry.iterdir()):
                    entry.rmdir()
            else:
                entry.unlink()
    def restore_dir(src, dst):
        for entry in dst.iterdir():
            saved = src / entry.name
            if excluded_entry(saved) or is_junction(saved):
                continue
            if is_link(entry):
                unlink_link(entry)
                continue
            if entry.is_dir():
                if saved.is_dir():
                    restore_dir(saved, entry)
                elif saved.is_file():
                    def scan_error(error):
                        raise error
                    for root, dirs, files in os.walk(entry, followlinks=False, onerror=scan_error):
                        for name in dirs + files:
                            child = Path(root) / name
                            # Check the corresponding backup path for name-based exclusions;
                            # links themselves are movable and must never be traversed.
                            if excluded_entry(source / child.relative_to(target)):
                                raise ValueError(f'Cannot replace directory containing excluded entry: {child}')
                        dirs[:] = [name for name in dirs if not is_link(Path(root) / name)]
                    area = recovery or source.parent / 'replaced-files'
                    area.mkdir(parents=True, exist_ok=True)
                    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
                    moved = area / stamp
                    shutil.move(str(entry), str(moved))
                    if displaced is not None:
                        displaced.append((entry, moved))
                else:
                    remove_managed(entry)
                    if not any(entry.iterdir()):
                        entry.rmdir()
            elif not saved.is_file():
                entry.unlink()
        for saved in src.iterdir():
            dest = dst / saved.name
            if excluded_entry(saved) or is_junction(saved) or excluded_entry(dest):
                continue
            if is_link(dest):
                unlink_link(dest)
            if saved.is_dir():
                if dest.exists() and not dest.is_dir():
                    dest.unlink()
                dest.mkdir(exist_ok=True)
                restore_dir(saved, dest)
            else:
                fd, temporary = tempfile.mkstemp(prefix='.rtb-', suffix='.tmp', dir=dst)
                os.close(fd)
                try:
                    shutil.copy2(saved, temporary)
                    os.replace(temporary, dest)
                finally:
                    if os.path.lexists(temporary):
                        os.unlink(temporary)
    restore_dir(source, target)


def undo_displacements(displaced):
    while displaced:
        path, saved = displaced[-1]
        if not os.path.lexists(saved):
            raise FileNotFoundError(f'displaced copy missing: {saved}')
        if is_link(path):
            unlink_link(path)
        elif path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
        shutil.move(str(saved), str(path))
        displaced.pop()


def restore_backup(backup, target, displaced=None):
    journal = [] if displaced is None else displaced
    try:
        _restore_backup(backup, target, journal)
    except (OSError, ValueError):
        undo_displacements(journal)
        raise


def _restore_backup(backup, target, displaced):
    metadata = read_json(backup / 'metadata.json', {})
    recovery = backup.parents[2] / 'backups' / 'replaced-files'
    restore_skill(backup / 'skill', target, recovery, displaced)
    for index, path in enumerate(metadata.get('copies', [])):
        restore_skill(backup / 'copies' / str(index), Path(path), recovery, displaced)
    for index, link in enumerate(metadata.get('links', [])):
        path = Path(link['path'])
        is_link = path.is_symlink() or is_junction(path)
        if path.is_dir() and not is_link:
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
            quarantine = backup.parents[2] / 'backups' / 'replaced-links' / stamp
            quarantine.mkdir(parents=True)
            moved = quarantine / str(index)
            shutil.move(str(path), str(moved))
            displaced.append((path, moved))
        if is_link and (not path.exists() or not same_real_path(path, link['target'])):
            temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                create_discovery_link(temporary, Path(link['target']))
                try:
                    os.replace(temporary, path)
                except PermissionError:
                    if os.name != 'nt':
                        raise
                    previous = path.with_name(path.name + '.' + uuid.uuid4().hex + '.old')
                    os.rename(path, previous)
                    try:
                        os.rename(temporary, path)
                    except OSError:
                        os.rename(previous, path)
                        raise
                    unlink_link(previous)
            finally:
                if os.path.lexists(temporary):
                    unlink_link(temporary)
        elif not path.exists() and not is_link:
            create_discovery_link(path, Path(link['target']))
        if not path.exists() or not (path.is_symlink() or is_junction(path)) or not same_real_path(path, link['target']):
            raise ValueError('discovery link could not be restored')


def divergent_copies(info, target):
    """Re-hash each previously discovered independent agent copy after an update."""
    try:
        digest = content_hash(target)
    except OSError:
        return [f'missing or unreadable primary skill at {target}']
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


def rollback_dependency(name=None, timestamp=None, dry_run=False, *, manifest_path=MANIFEST, lock_fn=maintenance_lock, tracked_fn=tracked_info):
    home = user_home()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    manifest = read_json(manifest_path, {})
    deps = {dep['name']: dep for dep in manifest['dependencies']}
    root = state_dir / 'backups'
    if name is None and timestamp is not None:
        return 1, {'message': 'Invalid dependency or backup timestamp.', 'status': 'failed'}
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
    chosen = next((p for p in candidates if (p / 'metadata.json').is_file() and (timestamp is None or p.name == timestamp)), None)
    if not chosen:
        return 1, {'message': 'Backup not found.', 'status': 'failed'}
    metadata = read_json(chosen / 'metadata.json', {})
    try:
        info, dep = tracked_fn(name, manifest, home, read_lock(home))
    except OSError:
        return 1, {'message': 'Current skill is missing or unreadable.', 'status': 'failed'}
    target = Path(info['resolved_path']) if info['resolved_path'] else Path(metadata.get('resolved_path', ''))
    roots = [Path(expand_path(root, home)).resolve() for paths in manifest['agent_discovery'].values()
             for root in paths if expand_path(root, home)]
    allowed = any(root.is_relative_to(home.resolve()) and target.resolve().is_relative_to(root) and target.resolve() != root for root in roots)
    if not info['resolved_path'] and target.name not in [name] + dep.get('aliases', []):
        allowed = False
    if not target.is_absolute() or not allowed or metadata.get('name') != name or metadata.get('resolved_path') != str(target) or chosen.is_symlink() or not (chosen / 'skill').is_dir() or frontmatter(chosen / 'skill', name, dep.get('aliases', [])):
        return 1, {'message': 'Backup or current skill is invalid.', 'status': 'failed'}
    copies = metadata.get('copies', [])
    if not isinstance(copies, list) or any(
            not isinstance(value, str) or not Path(value).is_absolute()
            or Path(value).name != name or Path(value).parent.resolve() not in roots
            or Path(value).is_symlink() or is_junction(Path(value))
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
    lock_path = lock_fn(state_dir)
    if lock_path is None:
        return 3, {'message': 'Another maintenance operation holds the lock.', 'status': 'failed'}
    try:
        try:
            latest, _ = tracked_fn(name, manifest, home, read_lock(home))
            if latest['resolved_path'] != info['resolved_path'] or latest['hash'] != info['hash']:
                return 1, {'message': 'Current skill changed before the lock was acquired.', 'status': 'failed'}
            current_lock = read_lock(home)
            if target.is_dir():
                backup, stamp = backup_skill(state_dir, name, target, latest, current_lock.get(name, {}), all_copies=True)
            else:
                backup, stamp = None, datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        except OSError:
            return 1, {'message': 'Current skill is missing or unreadable.', 'status': 'failed'}
        destinations = [target] + [Path(path) for path in copies] + [Path(link['path']) for link in links]
        created = [path for path in destinations if not os.path.lexists(path)]
        lock_file = home / '.agents/.skill-lock.json'
        state_file = state_dir / 'state.json'
        try:
            snapshots = {path: path.read_bytes() if path.exists() else None for path in (lock_file, state_file)}
        except OSError:
            return 1, {'message': 'Cannot snapshot persistence files.', 'status': 'failed'}
        displaced = []
        try:
            restore_backup(chosen, target, displaced)
            if frontmatter(target, name, dep.get('aliases', [])):
                raise ValueError('invalid restored skill')
            state = read_json(state_dir / 'state.json', {})
            record_baseline(state, name, content_hash(target))
            state.pop('last_check', None)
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
            write_state(state_dir, state)
        except (OSError, ValueError):
            recovery_errors = []
            for path, original in snapshots.items():
                try:
                    if original is None:
                        if path.exists():
                            path.unlink()
                    elif not path.exists() or path.read_bytes() != original:
                        path.write_bytes(original)
                except (OSError, ValueError):
                    recovery_errors.append(str(path))
            try:
                undo_displacements(displaced)
                for path in reversed(created):
                    if is_link(path):
                        unlink_link(path)
                    elif path.is_dir():
                        shutil.rmtree(path)
                    elif path.exists():
                        path.unlink()
                if backup is not None:
                    restore_backup(backup, target)
            except (OSError, ValueError):
                recovery_errors.append('skill files')
            if recovery_errors:
                return 1, {'message': 'Rollback and recovery failed; could not restore: ' + ', '.join(recovery_errors), 'status': 'failed'}
            append_log(state_dir, name, 'rollback_failed', stamp)
            return 1, {'message': 'Rollback failed; current version restored.', 'status': 'failed'}
        append_log(state_dir, name, 'restored', stamp)
        return 0, {'message': 'Backup restored.', 'status': 'restored', 'name': name, 'timestamp': chosen.name, 'backup': str(backup)}
    finally:
        lock_path.unlink(missing_ok=True)


