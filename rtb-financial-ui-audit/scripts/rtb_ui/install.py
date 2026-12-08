"""Install and uninstall discovery links and command shims."""
import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tempfile
import time

from .paths import MANIFEST, expand_path, same_real_path, user_home
from .state import read_json


def create_discovery_link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, path, target_is_directory=True)
    except OSError:
        if os.name != 'nt':
            raise
        try:
            from _winapi import CreateJunction
        except ImportError as exc:
            raise OSError('Windows junction API is unavailable') from exc
        CreateJunction(str(target), str(path))


def is_junction(path):
    check = getattr(os.path, 'isjunction', None)
    if check is not None:
        return check(path)
    try:
        info = os.lstat(path)
        return bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)) and not path.is_symlink()
    except OSError:
        return False


def shell_shim(target, generated=True):
    quoted = shlex.quote(str(target))
    if os.name == 'nt':
        quoted = '"$(cygpath -u ' + quoted + ')"'
    marker = '# rtb-ui-update shim (generated)\n' if generated else ''
    return '#!/usr/bin/env bash\n' + marker + 'exec ' + ('bash ' if generated else '') + quoted + ' "$@"\n'


def shim_owned(content, target):
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError:
        return False
    target = str(target)
    if target.lower().endswith('.cmd'):
        templates = ['@echo off\r\nREM rtb-ui-update shim (generated)\r\ncall "' + target + '" %*\r\n',
                     '@echo off\r\ncall "' + target + '" %*\r\n', 'call "' + target + '" %*\r\n']
    else:
        text = text.replace('\r\n', '\n')
        variants = [target, target.replace('\\', '/')]
        if os.name == 'nt' and len(target) >= 3 and target[1:3] == ':\\':
            variants.append('/' + target[0].lower() + target[2:].replace('\\', '/'))
        templates = [shell_shim(target), shell_shim(target, False)]
        templates += ['#!/bin/bash\nexec bash "' + value + '" "$@"\n' for value in variants]
    if os.name == 'nt':
        text = text.casefold()
        templates = [item.casefold() for item in templates]
    return text in templates


def backup_shim(path, data, home):
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    backup = state_dir / 'backups' / 'shims' / stamp
    backup.mkdir(parents=True, exist_ok=False)
    destination = backup / path.name
    destination.write_bytes(data)
    return destination


def write_fd(fd, data):
    os.lseek(fd, 0, os.SEEK_SET)
    remaining = memoryview(data)
    while remaining:
        count = os.write(fd, remaining)
        if count <= 0:
            raise OSError('short shim write')
        remaining = remaining[count:]
    os.ftruncate(fd, len(data))
    os.fsync(fd)


def verified_shim_fd(path, info, read=False, readonly=False):
    fd = os.open(path, (os.O_RDONLY if readonly else os.O_RDWR if read else os.O_WRONLY) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0))
    current = os.fstat(fd)
    if not stat.S_ISREG(current.st_mode) or current.st_nlink != 1 or (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
        os.close(fd)
        raise OSError('shim identity or link count changed')
    return fd


def remove_shim_lock(lock):
    owner = lock / 'owner.json'
    if owner.exists():
        owner.unlink()
    os.rmdir(lock)


def refresh_owned_shim(path, content, existing, info, home):
    backup = backup_shim(path, existing, home)
    marker = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit') / 'shim-recovery.json'
    fd = verified_shim_fd(path, info)
    temp_path = None
    lock = marker.with_suffix('.lock')
    locked = False
    try:
        temp_fd, temp_name = tempfile.mkstemp(dir=marker.parent, prefix='shim-recovery-')
        temp_path = Path(temp_name)
        with os.fdopen(temp_fd, 'w', encoding='utf-8') as journal:
            json.dump({'shim': str(path), 'backup': str(backup), 'st_dev': info.st_dev, 'st_ino': info.st_ino,
                       'st_size': info.st_size, 'st_mtime_ns': info.st_mtime_ns,
                       'original_sha256': hashlib.sha256(existing).hexdigest(), 'original_length': len(existing),
                       'new_sha256': hashlib.sha256(content).hexdigest(), 'new_length': len(content)}, journal)
            journal.flush()
            os.fsync(journal.fileno())
        try:
            os.link(temp_path, marker)
        except FileExistsError:
            raise
        except OSError as exc:
            if exc.errno not in (errno.EXDEV, errno.ENOSYS, errno.ENOTSUP, errno.EPERM) and getattr(exc, 'winerror', None) not in (1, 50):
                raise
            os.mkdir(lock)
            locked = True
            (lock / 'owner.json').write_text(json.dumps({'pid': os.getpid(), 'created': time.time()}), encoding='utf-8')
            if marker.exists():
                raise FileExistsError(f'journal already exists: {marker}')
            os.replace(temp_path, marker)
    except BaseException:
        if locked:
            remove_shim_lock(lock)
        os.close(fd)
        raise
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()
    try:
        try:
            write_fd(fd, content)
            if path.suffix != '.cmd':
                if hasattr(os, 'fchmod'):
                    os.fchmod(fd, 0o755)
                else:
                    os.chmod(path, 0o755)
        except OSError as exc:
            try:
                write_fd(fd, existing)
            except OSError as restore_exc:
                raise OSError(f'{exc}; shim restoration failed: {restore_exc}; backup: {backup}') from exc
            marker.unlink()
            raise
        marker.unlink()
    finally:
        os.close(fd)
        if locked:
            remove_shim_lock(lock)
    return backup


def install_skill(uninstall=False, dry_run=False, force=False, agent_dirs=None, bin_dir=None, *, manifest_path=MANIFEST, run_fn=None):
    home = user_home()
    canonical = Path(__file__).resolve().parents[2]
    manifest = read_json(manifest_path, {})
    name = manifest['self']['name']
    discovery = manifest['agent_discovery']
    roots = [next(root for root in discovery['codex'] if root == '~/.agents/skills'),
             next(root for root in discovery['claude-code'] if root == '~/.claude/skills')]
    roots = [Path(expand_path(root, home)) for root in roots] + [Path(p).expanduser() for p in (agent_dirs or [])]
    links = list(dict.fromkeys(root.absolute() / name for root in roots))
    bindir = Path(bin_dir).expanduser().absolute() if bin_dir else home / 'bin'
    shell = shell_shim(canonical / 'scripts/rtb-ui-update.sh')
    shims = {bindir / 'rtb-ui-update': shell.encode('utf-8')}
    if os.name == 'nt':
        shims[bindir / 'rtb-ui-update.cmd'] = ('@echo off\r\nREM rtb-ui-update shim (generated)\r\ncall "' + str(canonical / 'scripts/rtb-ui-update.cmd') + '" %*\r\n').encode('utf-8')
    actions = []
    failed = False
    marker = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit') / 'shim-recovery.json'
    restored = None
    replaced = None
    warnings = []
    lock = marker.with_suffix('.lock')
    stale_lock = False
    if not uninstall and lock.exists():
        try:
            stale_lock = lock.is_dir() and time.time() - lock.stat().st_mtime >= 600
            if not stale_lock:
                raise OSError('shim recovery in progress')
            if not dry_run:
                remove_shim_lock(lock)
        except OSError as exc:
            return 1, {'actions': [{'path': str(lock), 'status': 'failed', 'reason': str(exc)}], 'warning': '', 'registry_refresh': 'not run', 'message': 'Shim recovery failed.'}
    if not uninstall and marker.exists():
        try:
            try:
                journal = json.loads(marker.read_text(encoding='utf-8'))
                if not isinstance(journal, dict): raise ValueError('invalid journal')
            except (ValueError, UnicodeError):
                safe = all((not p.exists() and not p.is_symlink()) or (p.is_file() and not p.is_symlink() and shim_owned(p.read_bytes(), canonical / 'scripts' / ('rtb-ui-update.cmd' if p.suffix == '.cmd' else 'rtb-ui-update.sh'))) for p in shims)
                if not safe or not stale_lock:
                    raise ValueError(f'unparseable shim recovery journal: {marker}')
                if not dry_run:
                    marker.unlink()
                journal = None
            if journal is None:
                raise StopIteration
            path = Path(journal['shim'])
            backup = Path(journal['backup'])
            if path not in shims or backup.name != path.name or not backup.resolve().is_relative_to((marker.parent / 'backups/shims').resolve()):
                raise ValueError('invalid shim recovery paths')
            target = canonical / 'scripts' / ('rtb-ui-update.cmd' if path.suffix == '.cmd' else 'rtb-ui-update.sh')
            if not path.exists() and not path.is_symlink():
                if not dry_run:
                    marker.unlink()
                raise StopIteration
            if not path.is_symlink() and path.is_file() and shim_owned(path.read_bytes(), target):
                if not dry_run:
                    marker.unlink()
                raise StopIteration
            data = backup.read_bytes()
            if not shim_owned(data, target):
                raise ValueError('invalid shim recovery backup')
            if 'st_dev' not in journal or 'st_ino' not in journal:
                if not force:
                    raise ValueError(f'pending legacy recovery; rerun install --force: {marker}')
                if not dry_run:
                    info = path.lstat()
                    fd = verified_shim_fd(path, info, read=True)
                    try:
                        current = b''
                        while chunk := os.read(fd, 65536):
                            current += chunk
                        saved = backup_shim(path, current, home)
                        write_fd(fd, data)
                    finally:
                        os.close(fd)
                    marker.unlink()
                    actions.append({'path': str(path), 'status': 'restored', 'backup': str(saved)})
                else:
                    actions.append({'path': str(path), 'status': 'planned', 'reason': 'pending legacy recovery'})
                restored = path
                raise StopIteration
            info = path.lstat()
            fd = verified_shim_fd(path, info, readonly=True)
            try:
                current_info = os.fstat(fd)
                if (current_info.st_dev, current_info.st_ino) != (journal.get('st_dev'), journal.get('st_ino')):
                    if not force:
                        raise ValueError(f'shim was replaced by someone else: {path}')
                    replaced = path
                    raise StopIteration
                chunks = []
                while chunk := os.read(fd, 65536):
                    chunks.append(chunk)
                current = b''.join(chunks)
                new = shims[path]
                proof = (journal.get('original_length') == len(data) and journal.get('original_sha256') == hashlib.sha256(data).hexdigest()
                         and journal.get('new_length') == len(new) and journal.get('new_sha256') == hashlib.sha256(new).hexdigest())
                possible = current == data or current == new or any(current == new[:k] + data[k:] for k in range(len(new) + 1))
                if not proof or not possible:
                    if not force:
                        raise ValueError(f'shim was replaced by someone else: {path}')
                    replaced = path
                    raise StopIteration
                if dry_run:
                    actions.append({'path': str(path), 'status': 'planned', 'reason': 'pending shim recovery'})
                    restored = path
                else:
                    if not shim_owned(current, target):
                        writable = verified_shim_fd(path, current_info, read=True)
                        try:
                            check = b''
                            while chunk := os.read(writable, 65536):
                                check += chunk
                            if check != current:
                                raise OSError('shim changed during recovery')
                            write_fd(writable, data)
                        finally:
                            os.close(writable)
                        actions.append({'path': str(path), 'status': 'restored', 'backup': str(backup)})
                        restored = path
                    marker.unlink()
            finally:
                os.close(fd)
        except StopIteration:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return 1, {'actions': [{'path': str(marker), 'status': 'failed', 'reason': str(exc)}], 'warning': '', 'registry_refresh': 'not run', 'message': 'Shim recovery failed.'}
    for path in links:
        link = path.is_symlink() or is_junction(path)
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
                    if is_junction(path):
                        os.rmdir(path)
                    else:
                        path.unlink()
                if status == 'linked':
                    create_discovery_link(path, canonical)
            except OSError as exc:
                actions[-1].update(status='failed', reason=str(exc)); failed = True
    for path, content in shims.items():
        if path == restored:
            continue
        link = path.is_symlink() or is_junction(path)
        exists = link or path.exists()
        try:
            info = path.lstat() if exists and not link else None
            existing = path.read_bytes() if info is not None and stat.S_ISREG(info.st_mode) else None
            target = canonical / 'scripts' / ('rtb-ui-update.cmd' if path.suffix == '.cmd' else 'rtb-ui-update.sh')
            ours = existing is not None and shim_owned(existing, target) and path != replaced
            if uninstall:
                status = 'planned' if ours and dry_run else 'removed' if ours else 'unchanged'
            elif existing == content and path != replaced:
                status = 'unchanged'
            elif exists and (existing is None or (not ours and not force)):
                status = 'conflict'; failed = True
            else:
                status = 'planned' if dry_run else 'updated' if exists else 'created'
            actions.append({'path': str(path), 'status': status})
            if status == 'removed':
                path.unlink()
                if marker.exists():
                    try:
                        journal = json.loads(marker.read_text(encoding='utf-8'))
                        if isinstance(journal, dict) and isinstance(journal.get('shim'), str) and journal['shim'] == str(path):
                            marker.unlink()
                    except OSError as exc:
                        warnings.append(f'Could not clean shim recovery journal {marker}: {exc}')
                    except (ValueError, TypeError, UnicodeError):
                        pass
            elif status in ('created', 'updated'):
                if exists and not ours:
                    backup = backup_shim(path, existing, home)
                    shutil.copystat(path, backup)
                    actions[-1]['backup'] = str(backup)
                    if path == replaced:
                        marker.unlink()
                path.parent.mkdir(parents=True, exist_ok=True)
                temp_path = None
                try:
                    try:
                        temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
                    except PermissionError:
                        if not (exists and ours):
                            raise
                        actions[-1]['backup'] = str(refresh_owned_shim(path, content, existing, info, home))
                    else:
                        with temp:
                            temp_path = Path(temp.name)
                            temp.write(content)
                        if path.suffix != '.cmd':
                            temp_path.chmod(0o755)
                        try:
                            os.replace(temp_path, path)
                        except PermissionError:
                            if not (exists and ours):
                                raise
                            temp_path.unlink()
                            temp_path = None
                            actions[-1]['backup'] = str(refresh_owned_shim(path, content, existing, info, home))
                finally:
                    if temp_path is not None and temp_path.exists():
                        temp_path.unlink()
        except OSError as exc:
            actions.append({'path': str(path), 'status': 'failed', 'reason': str(exc)}); failed = True
    on_path = any(os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(bindir)) for p in os.environ.get('PATH', '').split(os.pathsep) if p)
    warning = ' '.join(warnings + ([] if on_path or uninstall else [f'{bindir} is not on PATH.']))
    refresh = 'not run'
    if not uninstall and not dry_run and not failed and shutil.which('gentle-ai'):
        try:
            runner = run_fn or (lambda args: subprocess.run(args, check=False).returncode)
            refresh = 'ok' if runner(['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
        except OSError:
            refresh = 'failed'
    return (1 if failed else 0), {'actions': actions, 'warning': warning, 'registry_refresh': refresh,
        'message': 'Pi/Gentle Shell: /reload or restart; Claude Code/Codex: start a new session.'}


