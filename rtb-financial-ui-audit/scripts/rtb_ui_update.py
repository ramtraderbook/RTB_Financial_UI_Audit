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
from rtb_ui.backup import backup_skill, restore_skill, restore_backup, divergent_copies, tracked_info
from rtb_ui.backup import rollback_dependency as _rollback_dependency
from rtb_ui.install import create_discovery_link, shim_owned, install_skill as _install_skill
from rtb_ui.update import update_dependencies as _update_dependencies
from rtb_ui.update_all import update_all as _update_all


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


def update_dependencies(dry_run=False, offline=False, max_age=None):
    return _update_dependencies(dry_run, offline, max_age, api=globals())


def update_all(dry_run=False, offline=False, force=False):
    return _update_all(dry_run, offline, force, api=globals())


def rollback_dependency(name=None, timestamp=None, dry_run=False):
    return _rollback_dependency(name, timestamp, dry_run, manifest_path=MANIFEST,
                                lock_fn=maintenance_lock, tracked_fn=tracked_info)


def install_skill(uninstall=False, dry_run=False, force=False, agent_dirs=None, bin_dir=None):
    return _install_skill(uninstall, dry_run, force, agent_dirs, bin_dir,
                          manifest_path=MANIFEST, run_fn=run_command)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')
    supported = {
        'json': set(('status', 'doctor', 'check', 'update', 'update-all', 'install', 'uninstall', 'rollback')),
        'dry_run': set(('status', 'doctor', 'check', 'update', 'update-all', 'install', 'uninstall', 'rollback')),
        'offline': set(('status', 'doctor', 'check', 'update', 'update-all')),
        'project': set(('status', 'doctor')),
        'no_probes': set(('status', 'doctor')),
        'max_age': set(('check', 'update')),
        'policy': set(('check', 'update', 'update-all')),
    }

    def common_options(command=None):
        common = argparse.ArgumentParser(add_help=False)
        def add(option, **kwargs):
            key = option[2:].replace('-', '_')
            if command is not None and command not in supported[key]:
                kwargs['help'] = argparse.SUPPRESS
            common.add_argument(option, default=argparse.SUPPRESS, **kwargs)
        add('--json', action='store_true')
        add('--dry-run', action='store_true')
        add('--offline', action='store_true')
        add('--project', help='inspect this project directory; otherwise detect the current Git repository')
        add('--no-probes', action='store_true')
        add('--max-age', type=float, metavar='MINUTES', help='reuse a recent check for up to MINUTES')
        add('--policy', choices=['auto-safe', 'check-only'], help='auto-safe (default) or check-only (GitHub comparison; never run Skills CLI)')
        return common

    parser = argparse.ArgumentParser(description=__doc__, parents=[common_options()])
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('status', 'doctor', 'check', 'update', 'update-all'):
        command_parser = sub.add_parser(name, parents=[common_options(name)])
        if name == 'check':
            command_parser.add_argument('--save-cache', action='store_true', help='save the online check for later reuse')
        if name == 'update-all':
            command_parser.add_argument('--force', action='store_true', help='allow backed-up locally modified tracked skills')
    for name in ('install', 'uninstall'):
        install_parser = sub.add_parser(name, parents=[common_options(name)], help=f'{name} global discovery links and command shims')
        install_parser.add_argument('--agent-dir', action='append', help='additional agent skills directory (repeatable)')
        install_parser.add_argument('--bin-dir', help='directory for command shims')
        if name == 'install':
            install_parser.add_argument('--force', action='store_true', help='replace foreign discovery links; backs up and replaces foreign regular shim files; never replaces discovery directories or real skill folders')
    rollback_parser = sub.add_parser('rollback', parents=[common_options('rollback')])
    rollback_parser.add_argument('dep', nargs='?', help='dependency to restore; omit to list backups')
    rollback_parser.add_argument('--to', metavar='TIMESTAMP', help='restore a specific backup')
    args = parser.parse_args(argv)
    for option, commands in supported.items():
        if hasattr(args, option) and args.command not in commands:
            parser.error(f"--{option.replace('_', '-')} is not supported for {args.command}")
    if getattr(args, 'policy', None) == 'check-only' and getattr(args, 'force', False):
        parser.error('--force is not supported with --policy check-only')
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
        data = check_updates(getattr(args, 'dry_run', False), getattr(args, 'offline', False), getattr(args, 'max_age', None), use_manager=getattr(args, 'policy', 'auto-safe') != 'check-only', save_cache=getattr(args, 'save_cache', False))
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
                if dep.get('state_error'):
                    print('State write failed; check state-directory permissions: ' + dep['state_error'])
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
            if data.get('state_error'):
                print('State write failed; check state-directory permissions: ' + data['state_error'])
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
    try:
        data = collect(getattr(args, 'dry_run', False), getattr(args, 'project', None), getattr(args, 'no_probes', False) or getattr(args, 'offline', False))
    except ValueError as error:
        if not str(error).startswith('Invalid skill lock:'):
            raise
        print(str(error), file=sys.stderr)
        return 2
    return render_report(data, args.command, getattr(args, 'json', False))


if __name__ == '__main__':
    sys.exit(main())
