from helpers import *


class UpdateTests(UpdateFixture, unittest.TestCase):
    def test_failed_lock_repair_still_removes_created_primary(self):
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        shutil.rmtree(self.skill)
        lock = self.home / '.agents/.skill-lock.json'
        original_write = Path.write_text
        def partial_write(path, *args, **kwargs):
            if path == lock:
                original_write(path, 'partial', encoding='utf-8')
                raise PermissionError('write denied')
            return original_write(path, *args, **kwargs)
        original_bytes = Path.write_bytes
        def deny_repair(path, data):
            if path == lock:
                raise PermissionError('repair denied')
            return original_bytes(path, data)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(Path, 'write_text', partial_write), mock.patch.object(Path, 'write_bytes', deny_repair), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['message']),
                         (1, '', 'Rollback and recovery failed.'))
        self.assertIn(str(lock), json.loads(out.getvalue())['recovery_errors'])
        self.assertEqual(lock.read_text(encoding='utf-8'), 'partial')
        self.assertFalse(self.skill.exists())

    def test_persistence_failures_restore_skill_state_and_lock(self):
        from rtb_ui import backup as backup_module
        def runner(_):
            (self.skill / 'SKILL.md').write_text(self.original + 'updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        chosen = next((self.home / 'state/backups/design-review').iterdir()).name
        state = self.home / 'state/state.json'
        lock = self.home / '.agents/.skill-lock.json'
        expected_state, expected_lock = state.read_bytes(), lock.read_bytes()
        original_write = Path.write_text
        for failed in ('lock', 'state'):
            with self.subTest(failed=failed):
                def write(path, *args, **kwargs):
                    if failed == 'lock' and path == lock:
                        raise PermissionError('lock denied')
                    return original_write(path, *args, **kwargs)
                state_writer = mock.patch.object(backup_module, 'write_state', side_effect=PermissionError('state denied')) if failed == 'state' else contextlib.nullcontext()
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(Path, 'write_text', write), state_writer, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = module.main(['rollback', '--json', 'design-review', '--to', chosen])
                self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (1, '', 'failed'))
                self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original + 'updated\n')
                self.assertEqual(state.read_bytes(), expected_state)
                self.assertEqual(lock.read_bytes(), expected_lock)

    def test_failed_lock_snapshot_restore_does_not_prevent_skill_recovery(self):
        from rtb_ui import backup as backup_module
        def runner(_):
            (self.skill / 'SKILL.md').write_text(self.original + 'updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['skillFolderHash'] = 'changed'
        lock.write_text(json.dumps(data), encoding='utf-8')
        expected_state = (self.home / 'state/state.json').read_bytes()
        original_write = Path.write_bytes
        def fail_lock(path, data):
            if path == lock:
                raise PermissionError('lock restore denied')
            return original_write(path, data)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(backup_module, 'write_state', side_effect=PermissionError('state denied')), mock.patch.object(Path, 'write_bytes', fail_lock), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['rollback', '--json', 'design-review'])
        result = json.loads(out.getvalue())
        self.assertEqual((code, err.getvalue(), result['status']), (1, '', 'failed'))
        self.assertEqual(result['message'], 'Rollback and recovery failed.')
        self.assertIn(str(lock), result['recovery_errors'])
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original + 'updated\n')
        self.assertEqual((self.home / 'state/state.json').read_bytes(), expected_state)

    def test_timestamp_without_dependency_is_rejected(self):
        from rtb_ui.backup import rollback_dependency
        code, result = rollback_dependency(timestamp='20260101T000000.000000Z')
        self.assertEqual(code, 1)
        self.assertEqual(result['status'], 'failed')

    def test_latest_rollback_skips_incomplete_backup(self):
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        folder = self.home / 'state/backups/design-review'
        complete = next(folder.iterdir())
        (folder / '99991231T235959.999999Z').mkdir()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual((code, err.getvalue()), (0, ''))
        self.assertEqual(json.loads(out.getvalue())['timestamp'], complete.name)
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_rollback_preserves_excluded_files(self):
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=lambda command: 0), mock.patch.object(module.shutil, 'which', return_value=None):
            code, _ = self.run_update()
        self.assertEqual(code, 0)
        secret = self.skill / '.env'
        secret.write_text('fixture', encoding='utf-8')
        (self.skill / 'added.txt').write_text('new', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual(code, 0)
        self.assertEqual(secret.read_text(encoding='utf-8'), 'fixture')
        self.assertFalse((self.skill / 'added.txt').exists())

    def test_rollback_rejects_destination_outside_discovery_roots(self):
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            code, _ = self.run_update()
        self.assertEqual(code, 0)
        backup = next((self.home / 'state/backups/design-review').iterdir())
        metadata_path = backup / 'metadata.json'
        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
        outside = self.home / 'outside' / 'design-review'
        metadata['resolved_path'] = str(outside)
        metadata_path.write_text(json.dumps(metadata), encoding='utf-8')
        shutil.rmtree(self.skill)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())['status'], 'failed')
        self.assertFalse(outside.exists())

    def test_rollback_restores_copies_and_redacted_lock_entry(self):
        copy = self.home / '.claude/skills/design-review'
        copy.mkdir(parents=True)
        (copy / 'SKILL.md').write_text(self.original, encoding='utf-8')
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        entry = data['skills']['design-review']
        entry.update(sourceUrl='https://user:token@github.com/owner/repo', commit='oldcommit', updatedAt='oldtime')
        lock.write_text(json.dumps(data), encoding='utf-8')
        def runner(command):
            for path in (self.skill, copy):
                (path / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
            data = json.loads(lock.read_text(encoding='utf-8'))
            data['skills']['design-review'].update(sourceUrl='https://current.example/repo', commit='newcommit', skillFolderHash='new', updatedAt='newtime')
            lock.write_text(json.dumps(data), encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            code, _ = self.run_update()
        self.assertEqual(code, 0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (0, '', 'restored'))
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual((copy / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        entry = json.loads(lock.read_text(encoding='utf-8'))['skills']['design-review']
        self.assertEqual((entry['sourceUrl'], entry['commit'], entry['skillFolderHash'], entry['updatedAt']), ('https://current.example/repo', 'oldcommit', 'old', 'oldtime'))
        state = json.loads((self.home / 'state/state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['baselines']['design-review'], module.content_hash(self.skill))
        self.assertEqual(state['tracked_baselines']['design-review'], module.content_hash(self.skill))

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions only')
    def test_rollback_retargets_stale_discovery_junction(self):
        import _winapi
        link = self.home / '.claude/skills/design-review'
        link.parent.mkdir(parents=True)
        _winapi.CreateJunction(str(self.skill), str(link))
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        stale = self.home / 'stale'
        stale.mkdir()
        (stale / 'sentinel.txt').write_text('untouched', encoding='utf-8')
        os.rmdir(link)
        _winapi.CreateJunction(str(stale), str(link))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (0, '', 'restored'))
        from rtb_ui.install import is_junction
        self.assertTrue(is_junction(link) or link.is_symlink())
        self.assertEqual(link.resolve(), self.skill.resolve())
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual((stale / 'sentinel.txt').read_text(encoding='utf-8'), 'untouched')

    def test_legacy_rollback_restores_hash_commit_and_missing_link(self):
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['commit'] = 'oldcommit'
        lock.write_text(json.dumps(data), encoding='utf-8')
        link = self.home / '.claude/skills/design-review'
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(self.skill, target_is_directory=True)
        except OSError:
            self.skipTest('directory symlinks unavailable')
        def runner(_):
            data = json.loads(lock.read_text(encoding='utf-8'))
            data['skills']['design-review'].update(skillFolderHash='new', commit='newcommit')
            lock.write_text(json.dumps(data), encoding='utf-8')
            (self.skill / 'SKILL.md').write_text(self.original + 'new\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        backup = next((self.home / 'state/backups/design-review').iterdir())
        metadata = json.loads((backup / 'metadata.json').read_text(encoding='utf-8'))
        metadata['commit'] = 'oldcommit'
        (backup / 'metadata.json').write_text(json.dumps(metadata), encoding='utf-8')
        (backup / 'lock-entry.json').unlink()
        link.unlink()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (0, '', 'restored'))
        entry = json.loads(lock.read_text(encoding='utf-8'))['skills']['design-review']
        self.assertEqual((entry['skillFolderHash'], entry['commit']), ('old', 'oldcommit'))
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), self.skill.resolve())
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_rollback_restores_missing_folder(self):
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            code, _ = self.run_update()
        self.assertEqual(code, 0)
        shutil.rmtree(self.skill)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['status'], 'restored')
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_update_all_no_baseline_rollback_and_validation(self):
        skill = self.home / '.agents/skills/custom-skill'
        skill.mkdir(parents=True)
        content = '---\nname: custom-skill\ndescription: Customized\n---\nlocal changes\n'
        (skill / 'SKILL.md').write_text(content, encoding='utf-8')
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['custom-skill'] = {'source': 'owner/repo', 'skillFolderHash': 'old'}
        lock.write_text(json.dumps(data), encoding='utf-8')
        def execute(command, *args):
            output, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = module.main([command, '--json', *args])
            self.assertEqual(error.getvalue(), '')
            return code, json.loads(output.getvalue())
        def update(command):
            (skill / 'SKILL.md').write_text(content + 'updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'run_command', side_effect=update), mock.patch.object(module.shutil, 'which', return_value=None):
            code, result = execute('update-all')
        self.assertEqual(code, 0)
        self.assertIn('no_baseline', json.dumps(result))
        self.assertIn('backup at ', json.dumps(result))
        code, result = execute('rollback', 'custom-skill')
        self.assertEqual(code, 0)
        self.assertEqual(result['status'], 'restored')
        self.assertEqual((skill / 'SKILL.md').read_text(encoding='utf-8'), content)
        def invalid(command):
            (skill / 'SKILL.md').write_text('invalid', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'run_command', side_effect=invalid):
            code, result = execute('update-all')
        self.assertEqual(code, 1)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual((skill / 'SKILL.md').read_text(encoding='utf-8'), content)

    def test_rollback_list_dry_run_and_restore(self):
        def runner(command):
            (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            code, _ = self.run_update()
        self.assertEqual(code, 0)
        backup = next((self.home / 'state/backups/design-review').iterdir()).name
        def rollback(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = module.main(['rollback', '--json', *args])
            return result, json.loads(out.getvalue())
        code, data = rollback()
        self.assertEqual(code, 0)
        self.assertTrue(any(x['timestamp'] == backup for x in data['backups']))
        code, data = rollback('design-review', '--to', backup, '--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(data['status'], 'planned')
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original + 'Updated\n')
        self.assertEqual(len(list((self.home / 'state/backups/design-review').iterdir())), 1)
        code, data = rollback('design-review', '--to', backup)
        self.assertEqual(code, 0)
        self.assertEqual(data['status'], 'restored')
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual(len(list((self.home / 'state/backups/design-review').iterdir())), 2)
        state = json.loads((self.home / 'state/state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['baselines']['design-review'], module.content_hash(self.skill))

