from helpers import *


class UpdateTests(UpdateFixture, unittest.TestCase):
    def test_state_error_reported_in_json_and_text(self):
        checked = {'deps': [{'name': 'design-review', 'update_status': 'update_available'}], 'offline': False}
        before = (self.home / 'state/state.json').read_bytes()
        for json_mode in (True, False):
            out, err = io.StringIO(), io.StringIO()
            args = ['update'] + (['--json'] if json_mode else [])
            with mock.patch.object(module, 'check_updates', return_value=checked), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module, 'write_state', side_effect=PermissionError('read-only token=secret\nretry')) as writer, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = module.main(args)
            self.assertEqual((code, err.getvalue()), (1, ''))
            writer.assert_called_once()
            if json_mode:
                item = next(d for d in json.loads(out.getvalue())['deps'] if d['name'] == 'design-review')
                self.assertEqual(item['reason'], 'update or validation failed; backup restored')
                self.assertEqual(item['state_error'], 'PermissionError: read-only [REDACTED] retry')
            else:
                self.assertIn('State write failed', out.getvalue())
                self.assertIn('permissions', out.getvalue())
                self.assertNotIn('secret', out.getvalue())
            self.assertEqual((self.home / 'state/state.json').read_bytes(), before)
            self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_lookalike_lock_host_is_rejected(self):
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_bytes())
        data['skills']['design-review']['source'] = 'https://g\u0131thub.com/nexu-io/open-design'
        lock.write_text(json.dumps(data), encoding='utf-8')
        before = lock.read_bytes()
        baseline = json.loads((self.home / 'state/state.json').read_bytes())['baselines']
        checked = {'deps': [{'name': 'design-review', 'update_status': 'update_available'}], 'offline': False}
        with mock.patch.object(module, 'check_updates', return_value=checked), mock.patch.object(module, 'run_command', return_value=0) as run:
            code, result = self.run_update()
        item = next(d for d in result['deps'] if d['name'] == 'design-review')
        self.assertEqual((code, item['status'], item['reason']), (0, 'needs_authorization', 'lock source does not match verified manifest source'))
        run.assert_not_called()
        self.assertEqual(lock.read_bytes(), before)
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual(json.loads((self.home / 'state/state.json').read_bytes())['baselines'], baseline)

    def test_manifest_source_forms_allow_updates(self):
        manifest = module.read_json(module.MANIFEST, {})
        path = self.home / 'manifest.json'
        dep = next(d for d in manifest['dependencies'] if d['name'] == 'design-review')
        checked = {'deps': [{'name': 'design-review', 'update_status': 'update_available'}], 'offline': False}
        for source in ('https://github.com/nexu-io/open-design', 'https://github.com/nexu-io/open-design.git', 'https://GITHUB.COM/nexu-io/open-design.git/'):
            with self.subTest(source=source):
                dep['upstream_repo'] = source
                path.write_text(json.dumps(manifest), encoding='utf-8')
                with mock.patch.object(module, 'MANIFEST', path), mock.patch.object(module, 'check_updates', return_value=checked), mock.patch.object(module, 'run_command', return_value=0) as run, mock.patch.object(module.shutil, 'which', return_value=None):
                    code, result = self.run_update()
                self.assertEqual((code, next(d['status'] for d in result['deps'] if d['name'] == 'design-review')), (0, 'updated'))
                run.assert_called_once()
                self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_lock_restore_permission_error_is_reported_as_json(self):
        lock = self.home / '.agents/.skill-lock.json'
        state = self.home / 'state/state.json'
        baseline = json.loads(state.read_bytes())['baselines']['design-review']
        real_write = Path.write_bytes
        def write(path, data):
            if path == lock:
                raise PermissionError('lock is read-only')
            return real_write(path, data)
        def runner(command):
            (self.skill / 'SKILL.md').write_text('invalid', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(Path, 'write_bytes', write):
            code, result = self.run_update()
        item = next(d for d in result['deps'] if d['name'] == 'design-review')
        self.assertEqual((code, item['status']), (1, 'failed'))
        self.assertEqual(item['lock_recovery'], 'restore_failed')
        self.assertIn('lock is read-only', item['lock_restore_error'])
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual(json.loads(state.read_bytes())['baselines']['design-review'], baseline)

    def test_rejects_changed_or_missing_manager_source_and_state_failure(self):
        lock = self.home / '.agents/.skill-lock.json'
        state = self.home / 'state/state.json'
        for mode in ('missing', 'changed', 'state'):
            with self.subTest(mode=mode):
                before_lock, before_state = lock.read_bytes(), state.read_bytes()
                def runner(command):
                    (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
                    data = json.loads(before_lock)
                    if mode == 'missing':
                        del data['skills']['design-review']
                    elif mode == 'changed':
                        data['skills']['design-review']['source'] = 'wrong/repo'
                    lock.write_text(json.dumps(data), encoding='utf-8')
                    return 0
                with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module, 'write_state', side_effect=OSError('state failed') if mode == 'state' else module.write_state):
                    code, result = self.run_update()
                self.assertEqual((code, next(d['status'] for d in result['deps'] if d['name'] == 'design-review')), (1, 'failed'))
                self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
                self.assertEqual(lock.read_bytes(), before_lock)
                self.assertEqual(json.loads(state.read_bytes())['baselines'], json.loads(before_state)['baselines'])
                self.assertEqual(json.loads(state.read_bytes())['tracked_baselines'], json.loads(before_state)['tracked_baselines'])

    def test_offline_cached_update_does_not_run_manager(self):
        checked = {'deps': [{'name': 'design-review', 'update_status': 'update_available'}], 'offline': True}
        before = (self.skill / 'SKILL.md').read_bytes()
        with mock.patch.object(module, 'check_updates', return_value=checked), mock.patch.object(module, 'run_command', return_value=0) as run:
            code, result = self.run_update('--offline')
        item = next(d for d in result['deps'] if d['name'] == 'design-review')
        self.assertEqual((code, item['status'], item['reason']), (0, 'skipped', 'offline'))
        self.assertEqual((self.skill / 'SKILL.md').read_bytes(), before)
        run.assert_not_called()

    def test_diverged_legacy_baseline_is_reconciled_without_masking_modifications(self):
        state_path = self.home / 'state/state.json'
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state['tracked_baselines']['design-review'] = 'old-hash'
        state_path.write_text(json.dumps(state), encoding='utf-8')
        before = state_path.read_bytes()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update-all', '--json', '--dry-run'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (0, '', 'planned'))
        self.assertEqual(state_path.read_bytes(), before)
        module.collect(no_probes=True)
        state = json.loads(state_path.read_text(encoding='utf-8'))
        self.assertEqual(state['tracked_baselines']['design-review'], state['baselines']['design-review'])
        (self.skill / 'SKILL.md').write_text(self.original + 'local', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update-all', '--json', '--dry-run'])
        self.assertEqual(code, 1)
        self.assertIn('design-review', json.loads(out.getvalue())['unsafe'])

    def test_update_uses_manager_when_github_unavailable(self):
        output = 'Checking skills from source: nexu-io/open-design\n↑ design-review has an update\n'
        def runner(command):
            (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'manager_check', return_value=subprocess.CompletedProcess([], 1, output, '')) as manager, mock.patch.object(module, 'fetch_tree', side_effect=OSError('unavailable')), mock.patch.object(module, 'run_command', side_effect=runner) as run, mock.patch.object(module.shutil, 'which', return_value=None):
            code, result = self.run_update()
        self.assertEqual(code, 0)
        self.assertEqual(next(d for d in result['deps'] if d['name'] == 'design-review')['status'], 'updated')
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original + 'Updated\n')
        manager.assert_called_once()
        run.assert_called_once_with(['npx', 'skills@latest', 'update', 'design-review', '-g', '-y'])

    def test_old_lock_with_live_owner_cannot_be_reclaimed(self):
        state = self.home / 'state'
        lock = module.maintenance_lock(state)
        self.assertIsNotNone(lock)
        age = time.time() - 7300
        os.utime(lock, (age, age))
        self.assertIsNone(module.maintenance_lock(state))
        self.assertEqual(json.loads(lock.read_text(encoding='utf-8'))['pid'], os.getpid())

    def test_modified_and_unknown_are_skipped(self):
        (self.skill / 'SKILL.md').write_text(self.original + 'local', encoding='utf-8')
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', create=True) as runner:
            code, data = self.run_update()
            self.assertEqual(code, 0)
            result = next(d for d in data['deps'] if d['name'] == 'design-review')
            self.assertEqual(result['status'], 'needs_authorization')
            runner.assert_not_called()
            self.assertFalse((self.home / 'state/backups').exists())

    def test_unverified_source_is_not_updated(self):
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['source'] = 'unexpected/repo'
        lock.write_text(json.dumps(data), encoding='utf-8')
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', create=True) as runner:
            code, result = self.run_update()
            self.assertEqual(code, 0)
            item = next(d for d in result['deps'] if d['name'] == 'design-review')
            self.assertEqual(item['status'], 'needs_authorization')
            self.assertIn('source', item['reason'])
            runner.assert_not_called()

    def test_stub_divergent_missing_lock_and_unknown_are_never_updated(self):
        stub = self.home / '.claude/skills/design-review'
        stub.mkdir(parents=True)
        (stub / 'SKILL.md').write_text('---\nname: design-review\ndescription: Catalog-only\n---\n', encoding='utf-8')
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills'].pop('visualization')
        lock.write_text(json.dumps(data), encoding='utf-8')
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', create=True) as runner:
            code, result = self.run_update()
            self.assertEqual(code, 0)
            deps = {d['name']: d for d in result['deps']}
            self.assertEqual(deps['design-review']['status'], 'needs_authorization')
            self.assertIn('stub', deps['design-review']['reason'])
            self.assertIn('divergent', deps['design-review']['reason'])
            self.assertEqual(deps['visualization']['status'], 'needs_authorization')
            runner.assert_not_called()
            self.assertFalse((self.home / 'state/backups').exists())

    def test_unknown_and_check_only_do_not_run_update(self):
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('offline')), mock.patch.object(module, 'run_command', create=True) as runner:
            code, data = self.run_update()
            self.assertEqual(code, 0)
            dep = next(d for d in data['deps'] if d['name'] == 'design-review')
            self.assertEqual((dep['status'], dep['reason']), ('skipped', 'unknown'))
            code, data = self.run_update('--policy', 'check-only', '--dry-run')
            self.assertEqual(code, 0)
            self.assertTrue(data['offline'])
            runner.assert_not_called()

    def test_stale_reclamation_guard_is_self_healing(self):
        lock = self.home / 'state/lock'
        guard = self.home / 'state/lock.reclaim'
        lock.write_text(json.dumps({'pid': 99999999}), encoding='utf-8')
        guard.write_text('{}', encoding='utf-8')
        os.utime(lock, (time.time() - 7300, time.time() - 7300))
        os.utime(guard, (time.time() - 7300, time.time() - 7300))
        guard_identity = (guard.stat().st_dev, guard.stat().st_ino)
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('offline')), mock.patch.object(module, 'run_command') as runner, mock.patch.object(module, 'process_alive', return_value=False):
            for attempt in range(2):
                if attempt:
                    lock.write_text(json.dumps({'pid': 99999999}), encoding='utf-8')
                    os.utime(lock, (time.time() - 7300, time.time() - 7300))
                code, _ = self.run_update()
                self.assertEqual(code, 0)
                self.assertFalse(lock.exists())
                self.assertTrue(guard.exists())
                self.assertEqual((guard.stat().st_dev, guard.stat().st_ino), guard_identity)
            runner.assert_not_called()

    def test_stale_lock_is_reclaimed(self):
        import time
        lock = self.home / 'state/lock'
        lock.write_text(json.dumps({'pid': 99999999}), encoding='utf-8')
        os.utime(lock, (time.time() - 7300, time.time() - 7300))
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('offline')), mock.patch.object(module, 'run_command', create=True) as runner, mock.patch.object(module, 'process_alive', return_value=False):
            code, _ = self.run_update()
            self.assertEqual(code, 0)
            self.assertFalse(lock.exists())
            runner.assert_not_called()

    def test_dry_run_and_lock_contention(self):
        state = self.home / 'state'
        before = (state / 'state.json').read_bytes()
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', create=True) as runner:
            code, data = self.run_update('--dry-run')
            self.assertEqual(code, 0)
            self.assertEqual(next(d for d in data['deps'] if d['name'] == 'design-review')['status'], 'planned')
            self.assertEqual((state / 'state.json').read_bytes(), before)
            self.assertFalse((state / 'backups').exists())
            (state / 'lock').write_text(json.dumps({'pid': 123, 'timestamp': '2099-01-01T00:00:00+00:00'}), encoding='utf-8')
            code, _ = self.run_update()
            self.assertEqual(code, 3)
            runner.assert_not_called()


