"""Install and uninstall discovery links and command shims."""
import datetime
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tempfile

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


def pending_shim(home):
    marker = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit') / 'shim-recovery.json'
    try:
        data = json.loads(marker.read_text(encoding='utf-8'))
        shim, backup = data['shim'], data['backup']
        if not all(isinstance(p, str) and p and Path(p).is_absolute() for p in (shim, backup)):
            raise ValueError('invalid paths')
        return Path(shim), f'Pending shim recovery journal {marker}: verify backup {backup}, copy it over shim {shim}, then delete the journal {marker}.'
    except FileNotFoundError:
        return None, ''
    except (OSError, ValueError, UnicodeError, KeyError, TypeError):
        return None, f'Unparseable or unreadable shim recovery journal: {marker}; inspect it before changing launchers.'


def symlink_target(path):
    target = os.readlink(path)
    if os.name == 'nt' and target.startswith('\\\\?\\'):
        target = ('\\\\' + target[8:]) if target[4:8].upper() == 'UNC\\' else target[4:]
    return path.parent / target


def shim_recovery_protected(path, pending_path, bindir, home, uninstall, explicit_bin_dir):
    """Fail closed on uncertain identity without probing an unrelated missing shim."""
    try:
        if pending_path is None and (uninstall or not explicit_bin_dir or same_real_path(bindir, home / 'bin')):
            return True
        if pending_path is not None and os.path.normcase(path.name) == os.path.normcase(pending_path.name) and same_real_path(path.parent, pending_path.parent):
            return True
        try:
            path_info = path.lstat()
        except FileNotFoundError:
            if pending_path is not None:
                try:
                    return same_real_path(path, symlink_target(pending_path))
                except OSError:
                    pass  # An unrelated missing destination needs no target stat.
            return False
        if pending_path is None:
            return True
        try:
            pending_path.lstat()
        except FileNotFoundError:
            return same_real_path(symlink_target(path) if stat.S_ISLNK(path_info.st_mode) else path, pending_path)
        if same_real_path(path, pending_path):
            return True
        try:
            return os.path.samefile(path, pending_path)
        except FileNotFoundError:
            return False  # A dangling symlink cannot share an existing file.
    except OSError:
        return True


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
    permission_failure = ''
    pending_path, pending_message = pending_shim(home)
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
        if pending_message and shim_recovery_protected(path, pending_path, bindir, home, uninstall, bool(bin_dir)):
            actions.append({'path': str(path), 'status': 'failed', 'reason': pending_message}); failed = True
            continue
        try:
            link = path.is_symlink() or is_junction(path)
            exists = link or path.exists()
        except OSError as exc:
            actions.append({'path': str(path), 'status': 'failed', 'reason': str(exc)}); failed = True
            continue
        try:
            info = path.lstat() if exists and not link else None
            existing = path.read_bytes() if info is not None and stat.S_ISREG(info.st_mode) else None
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
                    backup = backup_shim(path, existing, home)
                    shutil.copystat(path, backup)
                    actions[-1]['backup'] = str(backup)
                path.parent.mkdir(parents=True, exist_ok=True)
                temp_path = None
                stage = 'directory'
                try:
                    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
                    stage = 'temporary file'
                    with temp:
                        temp_path = Path(temp.name)
                        temp.write(content)
                    if path.suffix != '.cmd':
                        temp_path.chmod(0o755)
                    stage = 'destination'
                    os.replace(temp_path, path)
                except PermissionError:
                    permission_failure = f'Shim {path} could not be installed or replaced. ' + ('The existing launcher was left unchanged. ' if exists else 'No launcher existed. ') + f'Check {stage} permissions or choose a writable directory with --bin-dir.'
                    raise
                finally:
                    if temp_path is not None and temp_path.exists():
                        temp_path.unlink()
        except OSError as exc:
            actions.append({'path': str(path), 'status': 'failed', 'reason': str(exc)}); failed = True
    on_path = any(os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(bindir)) for p in os.environ.get('PATH', '').split(os.pathsep) if p)
    warning = '' if on_path or uninstall else f'{bindir} is not on PATH.'
    refresh = 'not run'
    if not uninstall and not dry_run and not failed and shutil.which('gentle-ai'):
        try:
            runner = run_fn or (lambda args: subprocess.run(args, check=False).returncode)
            refresh = 'ok' if runner(['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
        except OSError:
            refresh = 'failed'
    return (1 if failed else 0), {'actions': actions, 'warning': warning, 'registry_refresh': refresh,
        'message': permission_failure or pending_message or 'Pi/Gentle Shell: /reload or restart; Claude Code/Codex: start a new session.'}


