"""Install and uninstall discovery links and command shims."""
import datetime
import os
from pathlib import Path
import shlex
import shutil
import subprocess

from .paths import MANIFEST, expand_path, same_real_path, user_home
from .state import read_json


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
            refresh = 'ok' if run_fn(['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
        except OSError:
            refresh = 'failed'
    return (1 if failed else 0), {'actions': actions, 'warning': warning, 'registry_refresh': refresh,
        'message': 'Pi/Gentle Shell: /reload or restart; Claude Code/Codex: start a new session.'}


