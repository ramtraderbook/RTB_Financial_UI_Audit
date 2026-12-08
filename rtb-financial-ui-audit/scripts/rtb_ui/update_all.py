"""Protected updates of globally managed skills."""
import os
from pathlib import Path, PurePosixPath
import shutil

from .update import state_error_description


def update_all(dry_run=False, offline=False, force=False, *, api):
    if offline:
        return 0, {'status': 'skipped', 'offline': True, 'message': 'Offline: global update skipped.', 'not_covered': []}
    home = api['user_home']()
    state_dir = Path(os.environ.get('RTB_UI_AUDIT_HOME') or home / '.rtb-financial-ui-audit')
    held = None if dry_run else api['maintenance_lock'](state_dir)
    if not dry_run and held is None:
        return 3, {'status': 'failed', 'message': 'Another maintenance operation holds the lock.'}
    try:
        manifest = api['read_json'](api['MANIFEST'], {})
        lock = api['read_lock'](home)
        manager_result = None if dry_run else api['manager_check']()
        checked_sources, updates = api['trusted_manager_results'](manager_result)
        checked_sources = {source.lower() for source in checked_sources}
        state = api['read_json'](state_dir / 'state.json', {})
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
        roots = [Path(api['expand_path'](root, home)) for roots in manifest['agent_discovery'].values()
                 for root in roots if api['expand_path'](root, home)]
        for name, entry in lock.items():
            if not isinstance(name, str) or not name or Path(name).name != name or name in ('.', '..'):
                unsafe.append(str(name)); continue
            info, dep = api['tracked_info'](name, manifest, home, lock)
            locations = [loc for loc in info['locations'] if any(Path(loc['path']).parent == root for root in roots)]
            if not locations:
                continue
            info['locations'] = locations
            selected = locations[0]
            info['resolved_path'], info['hash'] = selected['resolved_path'], selected['hash']
            if (selected['hash'] and baselines.get(name) == selected['hash']
                    and name in tracked_baselines and tracked_baselines[name] != selected['hash']
                    and all(loc['hash'] == selected['hash'] for loc in locations)):
                api['record_baseline'](state, name, selected['hash'])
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
                        trees[source] = api['fetch_tree'](source)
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
            backup, stamp = api['backup_skill'](state_dir, dep['name'], target, info, entry, all_copies=True, save_lock=not backups)
            backups.append((dep, target, expected, backup, stamp, info))
            result['skills'].append({'name': dep['name'], 'backup': str(backup), 'status': 'backed_up' if dep['name'] in tracked_baselines else f'no_baseline (backup at {backup})'})
        warnings = []; warning_markers = []
        try:
            code = api['run_command'](command)
            warnings = getattr(code, 'warning_lines', [])
            warning_markers = getattr(code, 'warning_markers', [])
            valid = code == 0 and not warnings
            for dep, target, expected, _, _, _ in backups:
                valid = valid and not api['frontmatter'](target, dep['name'], dep.get('aliases', [])) and all((target / p).is_file() for p in expected)
            copy_problems = [f"{dep['name']}: {problem}" for dep, target, _, _, _, info in backups for problem in api['divergent_copies'](info, target)] if valid else []
        except Exception:
            valid = False
            copy_problems = []
        if valid and not copy_problems:
            try:
                for dep, target, _, _, _, _ in backups:
                    api['record_baseline'](state, dep['name'], api['content_hash'](target))
                state['tracked_baselines'] = tracked_baselines
                state['baselines'] = baselines
                state.pop('last_check', None)
                api['write_state'](state_dir, state)
            except Exception as exc:
                result['state_error'] = state_error_description(exc, api)
                valid = False
        if copy_problems or not valid:
            for item, (dep, target, _, backup, stamp, _) in zip(result['skills'], backups):
                try:
                    api['restore_backup'](backup, target)
                    item['validation'] = 'restored'
                except Exception as exc:
                    item['validation'] = 'restore_failed'
                    item['restore_error'] = str(exc)
                try:
                    api['append_log'](state_dir, dep['name'], 'update_all_failed', stamp)
                except Exception:
                    pass
            try:
                if original_lock is not None:
                    original_lock_path.write_bytes(original_lock)
                elif os.path.lexists(original_lock_path):
                    original_lock_path.unlink()
                result['lock_recovery'] = 'restored'
            except Exception as exc:
                result['lock_recovery'] = 'restore_failed'
                result['lock_restore_error'] = str(exc)
            if warnings:
                result.update(status='needs_authorization', message='manager reported warnings', warning_lines=warnings, warning_markers=warning_markers)
            else:
                recovered = result['lock_recovery'] == 'restored' and all(item['validation'] == 'restored' for item in result['skills'])
                result.update(status='failed', message='Global update failed; managed backups restored.' if recovered else 'Global update failed; recovery attempted.')
            return 1, result
        for dep, _, _, _, stamp, _ in backups:
            api['append_log'](state_dir, dep['name'], 'updated_all', stamp)
        for item in result['skills']:
            item['validation'] = 'ok'
        refresh = 'unavailable'
        if shutil.which('gentle-ai'):
            try:
                refresh = 'ok' if api['run_command'](['gentle-ai', 'skill-registry', 'refresh']) == 0 else 'failed'
            except OSError:
                refresh = 'failed'
        result.update(status='updated', registry_refresh=refresh, message='Global update completed. Pi/Gentle Shell sessions need /reload or restart and /skill-registry:refresh.')
        return 0, result
    finally:
        if held is not None:
            held.unlink(missing_ok=True)


