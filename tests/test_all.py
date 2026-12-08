from helpers import *


class UpdateTests(UpdateFixture, unittest.TestCase):
    def test_state_error_reported_in_json_and_text(self):
        before = (self.home / 'state/state.json').read_bytes()
        for json_mode in (True, False):
            out, err = io.StringIO(), io.StringIO()
            args = ['update-all'] + (['--json'] if json_mode else [])
            with mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module, 'write_state', side_effect=PermissionError('read-only token=secret\nretry')) as writer, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = module.main(args)
            self.assertEqual((code, err.getvalue()), (1, ''))
            writer.assert_called_once()
            if json_mode:
                data = json.loads(out.getvalue())
                self.assertEqual(data['message'], 'Global update failed; managed backups restored.')
                self.assertEqual(data['state_error'], 'PermissionError: read-only [REDACTED] retry')
            else:
                self.assertIn('State write failed', out.getvalue())
                self.assertIn('permissions', out.getvalue())
                self.assertNotIn('secret', out.getvalue())
            self.assertEqual((self.home / 'state/state.json').read_bytes(), before)
            self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_recovery_continues_after_restore_error_and_state_failure(self):
        lock = self.home / '.agents/.skill-lock.json'
        state = self.home / 'state/state.json'
        other = self.home / '.agents/skills/visualization/SKILL.md'
        for mode in ('restore', 'state'):
            with self.subTest(mode=mode):
                before_lock, before_state, before_other = lock.read_bytes(), state.read_bytes(), other.read_bytes()
                def runner(command):
                    (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
                    other.write_text(before_other.decode() + 'Updated\n', encoding='utf-8')
                    lock.write_text('{}', encoding='utf-8')
                    return 1 if mode == 'restore' else 0
                original_restore = module.restore_backup
                def restore(backup, target):
                    if mode == 'restore' and target.name == 'design-review':
                        raise OSError('inaccessible')
                    return original_restore(backup, target)
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module, 'restore_backup', side_effect=restore), mock.patch.object(module, 'write_state', side_effect=OSError('state failed') if mode == 'state' else module.write_state) as writer, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = module.main(['update-all', '--json'])
                data = json.loads(out.getvalue())
                self.assertEqual((code, err.getvalue(), data['status']), (1, '', 'failed'))
                self.assertEqual(other.read_bytes(), before_other)
                self.assertEqual(lock.read_bytes(), before_lock)
                self.assertEqual(state.read_bytes(), before_state)
                if mode == 'restore':
                    self.assertEqual(data['message'], 'Global update failed; recovery attempted.')
                    items = {item['name']: item for item in data['skills']}
                    self.assertEqual(items['design-review']['validation'], 'restore_failed')
                    self.assertIn('inaccessible', items['design-review']['restore_error'])
                    self.assertEqual(items['visualization']['validation'], 'restored')
                    (self.skill / 'SKILL.md').write_text(self.original, encoding='utf-8')
                else:
                    writer.assert_called_once()
                    self.assertEqual(data['message'], 'Global update failed; managed backups restored.')
                    self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_recovery_continues_when_destination_is_a_file(self):
        lock = self.home / '.agents/.skill-lock.json'
        before_lock = lock.read_bytes()
        other = self.home / '.agents/skills/visualization/SKILL.md'
        before_other = other.read_bytes()
        def runner(command):
            self.skill.rename(self.home / 'displaced-skill')
            self.skill.write_text('replacement file', encoding='utf-8')
            other.write_text('broken', encoding='utf-8')
            lock.write_text('{}', encoding='utf-8')
            return 1
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(module, 'run_command', side_effect=runner), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update-all', '--json'])
        data = json.loads(out.getvalue())
        self.assertEqual((code, err.getvalue(), data['status']), (1, '', 'failed'))
        self.assertEqual(other.read_bytes(), before_other)
        self.assertEqual(lock.read_bytes(), before_lock)
        items = {item['name']: item for item in data['skills']}
        self.assertIn(items['design-review']['validation'], ('restored', 'restore_failed'))
        self.assertEqual(items['visualization']['validation'], 'restored')

    def test_new_lock_removed_on_failed_global_update(self):
        lock = self.home / '.agents/.skill-lock.json'
        lock.unlink()
        def runner(command):
            lock.write_text('{}', encoding='utf-8')
            return 1
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(module, 'run_command', side_effect=runner), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update-all', '--json'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (1, '', 'failed'))
        self.assertFalse(lock.exists())

    def test_rollback_continues_when_logging_fails(self):
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        other = self.home / '.agents/skills/visualization/SKILL.md'
        other_before = other.read_bytes()
        def runner(command):
            (self.skill / 'SKILL.md').write_text('broken', encoding='utf-8')
            other.write_text('broken', encoding='utf-8')
            lock.write_text('{}', encoding='utf-8')
            return 1
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module, 'append_log', side_effect=OSError('log failed')), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update-all', '--json'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (1, '', 'failed'))
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual(other.read_bytes(), other_before)
        self.assertEqual(lock.read_bytes(), before)

    def test_refused_global_update_preserves_baseline_bytes(self):
        path = self.home / 'state/state.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['tracked_baselines']['design-review'] = 'stale'
        path.write_text(json.dumps(data), encoding='utf-8')
        before = path.read_bytes()
        (self.home / '.agents/skills/visualization/SKILL.md').write_text('Locally customized\n', encoding='utf-8')
        with mock.patch.object(module, 'run_command') as run, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(module.main(['update-all']), 1)
        run.assert_not_called()
        self.assertEqual(path.read_bytes(), before)

    def test_global_dry_run_does_not_invoke_manager(self):
        with mock.patch.object(module, 'manager_check') as check, mock.patch.object(module, 'run_command') as run, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(module.main(['update-all', '--dry-run']), 0)
        check.assert_not_called()
        run.assert_not_called()

    def test_update_refreshes_both_baselines_before_global_dry_run(self):
        def runner(command):
            (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            code, result = self.run_update()
            self.assertEqual((code, next(d['status'] for d in result['deps'] if d['name'] == 'design-review')), (0, 'updated'))
            state = json.loads((self.home / 'state/state.json').read_text(encoding='utf-8'))
            self.assertEqual(state['baselines']['design-review'], state['tracked_baselines']['design-review'])
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = module.main(['update-all', '--json', '--dry-run'])
            self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (0, '', 'planned'))

    def test_runtime_error_restores_update_and_update_all(self):
        lock = self.home / '.agents/.skill-lock.json'
        original_lock = lock.read_bytes()
        for command in ('update', 'update-all'):
            def runner(args):
                (self.skill / 'SKILL.md').write_text('invalid', encoding='utf-8')
                lock.write_text('{"skills": {}}', encoding='utf-8')
                raise RuntimeError('manager failed')
            output, error = io.StringIO(), io.StringIO()
            with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = module.main([command, '--json'])
            self.assertEqual(code, 1)
            self.assertEqual(error.getvalue(), '')
            data = json.loads(output.getvalue())
            status = data['status'] if command == 'update-all' else next(d['status'] for d in data['deps'] if d['name'] == 'design-review')
            self.assertEqual(status, 'failed')
            self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
            self.assertEqual(lock.read_bytes(), original_lock)

    def test_update_all_protects_non_manifest_tracked_skill(self):
        skill = self.home / '.agents/skills/custom-skill'
        skill.mkdir(parents=True)
        content = '---\nname: custom-skill\ndescription: Customized\n---\nlocal changes\n'
        (skill / 'SKILL.md').write_text(content, encoding='utf-8')
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['custom-skill'] = {'source': 'owner/repo', 'sourceType': 'github', 'skillFolderHash': '0' * 40}
        lock.write_text(json.dumps(data), encoding='utf-8')
        module.collect(no_probes=True)
        (skill / 'SKILL.md').write_text(content + 'modified\n', encoding='utf-8')
        before = lock.read_bytes()
        def execute(*args):
            output, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = module.main(['update-all', '--json', *args])
            self.assertEqual(error.getvalue(), '')
            return code, json.loads(output.getvalue())
        with mock.patch.object(module, 'run_command', return_value=0) as runner, mock.patch.object(module.shutil, 'which', return_value=None):
            code, result = execute()
            self.assertEqual(code, 1)
            self.assertEqual(result['status'], 'needs_authorization')
            self.assertIn('custom-skill', result['unsafe'])
            runner.assert_not_called()
            self.assertEqual(lock.read_bytes(), before)
            code, result = execute('--force')
            self.assertEqual(code, 0)
            self.assertEqual(result['status'], 'updated')
            self.assertEqual(runner.call_count, 1)
        backup = next((self.home / 'state/backups/custom-skill').iterdir())
        self.assertEqual((backup / 'skill/SKILL.md').read_text(encoding='utf-8'), content + 'modified\n')

    def test_update_all_backs_up_before_global_command_and_dry_run(self):
        manual = self.home / '.agents/skills/manual-skill'
        manual.mkdir()
        (manual / 'SKILL.md').write_text('fixture', encoding='utf-8')
        (self.home / '.agents/skills/.hidden').mkdir()
        (self.home / '.agents/skills/ordinary-directory').mkdir()
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['other-manager'] = {'sourceType': 'local'}
        lock.write_text(json.dumps(data), encoding='utf-8')
        def execute(*args):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = module.main(['update-all', '--json', *args])
            return code, json.loads(output.getvalue())
        def runner(command):
            self.assertEqual(command, ['npx', 'skills@latest', 'update', '-g', '-y'])
            self.assertEqual(len(list((self.home / 'state/backups/design-review').iterdir())), 1)
            (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            code, data = execute('--dry-run')
            self.assertEqual(code, 0)
            self.assertEqual(data['status'], 'planned')
            self.assertFalse((self.home / 'state/backups').exists())
            self.assertIn('gentle-ui-design', data['not_covered'])
            self.assertIn('manual-skill', data['not_covered'])
            self.assertNotIn('.hidden', data['not_covered'])
            self.assertNotIn('ordinary-directory', data['not_covered'])
            self.assertIn('other-manager', data['not_covered'])
            code, data = execute()
            self.assertEqual(code, 0)
            self.assertEqual(data['status'], 'updated')
            self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original + 'Updated\n')

    def test_update_all_unsupported_check_fallback_current_is_noop(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'old'}]}
        output, error = io.StringIO(), io.StringIO()
        result = subprocess.CompletedProcess([], 1, 'unsupported command', '')
        with mock.patch.object(module, 'manager_check', return_value=result), mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch, mock.patch.object(module, 'run_command') as run, contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            code = module.main(['update-all', '--json'])
        self.assertEqual((code, error.getvalue(), json.loads(output.getvalue())['status']), (0, '', 'skipped'))
        fetch.assert_called()
        run.assert_not_called()
        self.assertFalse((self.home / 'state/backups').exists())

    def test_update_all_second_run_is_noop_when_manager_reports_current(self):
        sources = 'Checking skills from source: nexu-io/open-design\nChecking skills from source: owner/repo\n'
        checks = [subprocess.CompletedProcess([], 1, sources + '↑ design-review has an update\n', ''),
                  subprocess.CompletedProcess([], 0, sources + 'All skills are up to date\n', '')]
        def execute():
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = module.main(['update-all', '--json'])
            self.assertEqual(err.getvalue(), '')
            return code, json.loads(out.getvalue())
        with mock.patch.object(module, 'manager_check', side_effect=checks) as manager, mock.patch.object(module, 'run_command', return_value=0) as run, mock.patch.object(module.shutil, 'which', return_value=None):
            code, first = execute()
            self.assertEqual((code, first['status']), (0, 'updated'))
            backups = sorted(str(p) for p in (self.home / 'state/backups').rglob('*'))
            code, second = execute()
            self.assertEqual(code, 0)
            self.assertIn('nothing to update', second['message'].lower())
            self.assertEqual(backups, sorted(str(p) for p in (self.home / 'state/backups').rglob('*')))
            self.assertEqual(run.call_count, 1)
            self.assertEqual(manager.call_count, 2)

    def test_update_all_offline_does_not_run(self):
        output = io.StringIO()
        with mock.patch.object(module, 'run_command') as runner, contextlib.redirect_stdout(output):
            code = module.main(['update-all', '--json', '--offline'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['status'], 'skipped')
        runner.assert_not_called()
        self.assertFalse((self.home / 'state/backups').exists())

    def test_update_all_refuses_local_modifications_and_restores_failed_update(self):
        def execute():
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = module.main(['update-all', '--json'])
            return code, json.loads(output.getvalue())
        (self.skill / 'SKILL.md').write_text(self.original + 'local\n', encoding='utf-8')
        with mock.patch.object(module, 'run_command') as runner:
            code, data = execute()
            self.assertEqual(code, 1)
            self.assertEqual(data['status'], 'needs_authorization')
            runner.assert_not_called()
            self.assertFalse((self.home / 'state/backups').exists())
        (self.skill / 'SKILL.md').write_text(self.original, encoding='utf-8')
        def fail(command):
            (self.skill / 'SKILL.md').write_text('invalid', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'run_command', side_effect=fail):
            code, data = execute()
            self.assertEqual(code, 1)
            self.assertEqual(data['status'], 'failed')
            self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

