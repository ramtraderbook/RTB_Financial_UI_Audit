from helpers import *


class UpdateTests(UpdateFixture, unittest.TestCase):
    def test_restore_copy_failure_preserves_destination_and_cleans_temp(self):
        from rtb_ui.backup import restore_skill
        source = self.home / 'saved'
        source.mkdir()
        (source / 'file.txt').write_bytes(b'saved')
        target = self.home / 'target'
        target.mkdir()
        dest = target / 'file.txt'
        dest.write_bytes(b'original')
        before = set(target.iterdir())
        def fail_copy(src, dst):
            Path(dst).write_bytes(b'partial')
            raise OSError('copy failed')
        with mock.patch('rtb_ui.backup.shutil.copy2', side_effect=fail_copy):
            with self.assertRaisesRegex(OSError, 'copy failed'):
                restore_skill(source, target)
        self.assertEqual(dest.read_bytes(), b'original')
        self.assertEqual(set(target.iterdir()), before)

    def test_restore_long_basename(self):
        from rtb_ui.backup import restore_skill
        source = self.home / 'saved'
        source.mkdir()
        name = 'x' * 230
        try:
            (source / name).write_bytes(b'saved')
            (self.skill / name).write_bytes(b'original')
        except OSError:
            self.skipTest('OS cannot create a 230-byte basename')
        restore_skill(source, self.skill)
        self.assertEqual((self.skill / name).read_bytes(), b'saved')

    def test_rollback_missing_discovery_nested_target_name_validation(self):
        from rtb_ui.backup import rollback_dependency
        manifest = module.read_json(module.MANIFEST, {})
        dep = next(d for d in manifest['dependencies'] if d['name'] == 'design-review')
        dep['aliases'] = ['review-alias']
        manifest_path = self.home / 'manifest.json'
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        root = self.home / '.agents/skills'
        tracked = mock.Mock(return_value=({'resolved_path': None, 'hash': None}, dep))
        for name, expected in [('design-review', 0), ('review-alias', 0), ('wrong', 1)]:
            with self.subTest(name=name):
                target = root / 'one' / 'two' / name
                backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
                metadata_path = backup / 'metadata.json'
                metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
                metadata['resolved_path'] = str(target)
                metadata_path.write_text(json.dumps(metadata), encoding='utf-8')
                code, result = rollback_dependency('design-review', backup.name, dry_run=True, manifest_path=manifest_path, tracked_fn=tracked)
                self.assertEqual((code, result['status']), (expected, 'planned' if expected == 0 else 'failed'))
                self.assertFalse(target.exists())
    def test_corrupt_lock_is_not_empty_inventory(self):
        from rtb_ui.resolver import read_lock
        lock = self.home / '.agents/.skill-lock.json'
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text('{broken', encoding='utf-8')
        with self.assertRaises(ValueError):
            read_lock(self.home)

    def test_restore_does_not_modify_hard_link_peer(self):
        from rtb_ui.backup import restore_skill
        source = self.home / 'saved'
        source.mkdir()
        (source / 'file.txt').write_text('saved', encoding='utf-8')
        peer = self.home / 'peer.txt'
        peer.write_text('original', encoding='utf-8')
        os.link(peer, self.skill / 'file.txt')
        restore_skill(source, self.skill)
        self.assertEqual(peer.read_text(encoding='utf-8'), 'original')
        self.assertEqual((self.skill / 'file.txt').read_text(encoding='utf-8'), 'saved')

    def test_restore_does_not_follow_saved_symlink(self):
        from rtb_ui.backup import restore_skill
        source = self.home / 'saved'
        source.mkdir()
        peer = self.home / 'peer.txt'
        peer.write_text('outside', encoding='utf-8')
        try:
            os.symlink(peer, source / 'linked.txt')
        except OSError:
            self.skipTest('symlinks unavailable')
        restore_skill(source, self.skill)
        self.assertFalse((self.skill / 'linked.txt').exists())
    def test_partial_displacement_replay_preserves_restored_directory(self):
        from rtb_ui.backup import undo_displacements
        first, second = self.home / 'first', self.home / 'second'
        saved_first, saved_second = self.home / 'saved-first', self.home / 'saved-second'
        for path in (saved_first, saved_second):
            path.mkdir()
            (path / 'local.txt').write_text(path.name, encoding='utf-8')
        journal = [(second, saved_second), (first, saved_first)]
        move = shutil.move
        def fail_second(src, dst):
            if src == str(saved_second):
                raise PermissionError('denied')
            return move(src, dst)
        with mock.patch('rtb_ui.backup.shutil.move', side_effect=fail_second):
            with self.assertRaises(PermissionError):
                undo_displacements(journal)
            with self.assertRaises(PermissionError):
                undo_displacements(journal)
        self.assertEqual((first / 'local.txt').read_text(encoding='utf-8'), 'saved-first')
        self.assertEqual(journal, [(second, saved_second)])
        undo_displacements(journal)
        self.assertEqual((second / 'local.txt').read_text(encoding='utf-8'), 'saved-second')
        self.assertEqual(journal, [])

    def test_missing_displacement_copy_does_not_remove_destination(self):
        from rtb_ui.backup import undo_displacements
        dest = self.home / 'destination'
        dest.mkdir()
        (dest / 'local.txt').write_text('local', encoding='utf-8')
        with self.assertRaises(OSError):
            undo_displacements([(dest, self.home / 'missing')])
        self.assertEqual((dest / 'local.txt').read_text(encoding='utf-8'), 'local')

    def test_restore_never_follows_directory_or_file_symlinks(self):
        from rtb_ui.backup import restore_skill
        (self.skill / 'file.txt').write_text('saved', encoding='utf-8')
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        outside = self.home / 'outside'
        outside.mkdir()
        (outside / 'keep.txt').write_text('untouched', encoding='utf-8')
        (self.skill / 'file.txt').unlink()
        try:
            os.symlink(outside, self.skill / 'linked-dir', target_is_directory=True)
            os.symlink(outside / 'keep.txt', self.skill / 'file.txt')
        except OSError:
            self.skipTest('symlinks unavailable')
        restore_skill(backup / 'skill', self.skill)
        self.assertEqual((outside / 'keep.txt').read_text(encoding='utf-8'), 'untouched')
        self.assertFalse((self.skill / 'linked-dir').is_symlink())
        self.assertFalse((self.skill / 'file.txt').is_symlink())
        self.assertEqual((self.skill / 'file.txt').read_text(encoding='utf-8'), 'saved')

    def test_saved_file_replaces_directory_without_losing_contents(self):
        from rtb_ui.backup import restore_backup
        (self.skill / 'reference').write_text('saved', encoding='utf-8')
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        (self.skill / 'reference').unlink()
        (self.skill / 'reference').mkdir()
        (self.skill / 'reference' / 'local.txt').write_text('local', encoding='utf-8')
        restore_backup(backup, self.skill)
        self.assertEqual((self.skill / 'reference').read_text(encoding='utf-8'), 'saved')
        preserved = list((self.home / 'state/backups/replaced-files').rglob('local.txt'))
        self.assertEqual([p.read_text(encoding='utf-8') for p in preserved], ['local'])

    def test_saved_file_rejects_directory_with_nested_excluded_entry(self):
        from rtb_ui.backup import restore_backup
        saved = self.skill / 'reference'
        saved.write_text('saved', encoding='utf-8')
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        saved.unlink()
        (saved / 'nested').mkdir(parents=True)
        secret = saved / 'nested/.env'
        secret.write_text('fixture', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'excluded'):
            restore_backup(backup, self.skill)
        self.assertEqual(secret.read_text(encoding='utf-8'), 'fixture')

    def test_saved_file_replaces_directory_with_external_symlink(self):
        from rtb_ui.backup import restore_backup
        saved = self.skill / 'reference'
        saved.write_text('saved', encoding='utf-8')
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        saved.unlink()
        saved.mkdir()
        outside = self.home / 'outside'
        outside.mkdir()
        secret = outside / '.env'
        secret.write_text('fixture', encoding='utf-8')
        try:
            os.symlink(outside, saved / 'link', target_is_directory=True)
        except OSError:
            self.skipTest('symlinks unavailable')
        restore_backup(backup, self.skill)
        self.assertEqual(saved.read_text(encoding='utf-8'), 'saved')
        self.assertEqual(secret.read_text(encoding='utf-8'), 'fixture')

    def test_backup_without_lock_file(self):
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {'commit': 'abc'}, save_lock=False)
        self.assertFalse((backup / 'lock-entry.json').exists())
        self.assertTrue((backup / 'metadata.json').exists())

    def test_misdirected_and_dangling_links_are_corrected(self):
        from rtb_ui.backup import restore_backup
        link = self.home / '.claude/skills/design-review'
        link.parent.mkdir(parents=True)
        try:
            os.symlink(self.skill, link, target_is_directory=True)
        except OSError:
            self.skipTest('symlinks unavailable')
        info = {'hash': module.content_hash(self.skill), 'locations': [{'path': str(link), 'resolved_path': str(self.skill)}]}
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, info, {})
        other = self.home / 'other'
        other.mkdir()
        for destination in (other, self.home / 'missing'):
            link.unlink()
            os.symlink(destination, link, target_is_directory=True)
            restore_backup(backup, self.skill)
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.resolve(), self.skill.resolve())

    def test_failed_rollback_cleans_up_new_primary(self):
        from rtb_ui import backup as backup_module
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        shutil.rmtree(self.skill)
        frontmatter = backup_module.frontmatter
        def fail_target(path, *args):
            return ['invalid'] if path.resolve() == self.skill.resolve() else frontmatter(path, *args)
        state = (self.home / 'state/state.json').read_bytes()
        lock = (self.home / '.agents/.skill-lock.json').read_bytes()
        with mock.patch.object(backup_module, 'frontmatter', side_effect=fail_target):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = module.main(['rollback', '--json', 'design-review'])
        self.assertEqual((code, err.getvalue(), json.loads(out.getvalue())['status']), (1, '', 'failed'))
        self.assertFalse(self.skill.exists())
        self.assertEqual((self.home / 'state/state.json').read_bytes(), state)
        self.assertEqual((self.home / '.agents/.skill-lock.json').read_bytes(), lock)

    def test_unreadable_primary_hash_is_reported_as_divergence(self):
        from rtb_ui import backup as backup_module
        for error in (FileNotFoundError('missing'), PermissionError('unreadable')):
            with self.subTest(error=type(error).__name__), mock.patch.object(backup_module, 'content_hash', side_effect=error):
                problems = backup_module.divergent_copies({'locations': [], 'agent_copies': []}, self.skill)
                self.assertTrue(problems)
                self.assertIn('unreadable', problems[0])

    def test_rollback_unreadable_discovery_is_clean_failure(self):
        from rtb_ui import backup as backup_module
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        state = (self.home / 'state/state.json').read_bytes()
        lock = (self.home / '.agents/.skill-lock.json').read_bytes()
        for error in (FileNotFoundError('missing'), PermissionError('unreadable')):
            with self.subTest(error=type(error).__name__):
                code, result = backup_module.rollback_dependency('design-review', tracked_fn=mock.Mock(side_effect=error))
                self.assertEqual((code, result['status']), (1, 'failed'))
                self.assertEqual((self.home / 'state/state.json').read_bytes(), state)
                self.assertEqual((self.home / '.agents/.skill-lock.json').read_bytes(), lock)
                self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)

    def test_displaced_directory_returns_after_restore_failure(self):
        from rtb_ui import backup as backup_module
        saved = self.skill / 'reference'
        saved.write_text('saved', encoding='utf-8')
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        saved.unlink()
        saved.mkdir()
        (saved / 'local.txt').write_text('local', encoding='utf-8')
        with mock.patch.object(backup_module.shutil, 'copy2', side_effect=OSError('copy failed')):
            with self.assertRaises(OSError):
                backup_module.restore_backup(backup, self.skill)
        self.assertTrue(saved.is_dir())
        self.assertEqual((saved / 'local.txt').read_text(encoding='utf-8'), 'local')

    def test_restore_preserves_excluded_symlink(self):
        from rtb_ui.backup import restore_skill
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        link = self.skill / '.env'
        try:
            os.symlink(self.home / 'absent', link)
        except OSError:
            self.skipTest('symlinks unavailable')
        original_target = os.readlink(link)
        restore_skill(backup / 'skill', self.skill)
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), original_target)

    def test_failed_discovery_link_replacement_preserves_old_link(self):
        from rtb_ui import backup as backup_module
        link = self.home / '.claude/skills/design-review'
        link.parent.mkdir(parents=True)
        try:
            os.symlink(self.skill, link, target_is_directory=True)
        except OSError:
            self.skipTest('symlinks unavailable')
        info = {'hash': module.content_hash(self.skill), 'locations': [{'path': str(link), 'resolved_path': str(self.skill)}]}
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, info, {})
        link.unlink()
        os.symlink(self.home / 'wrong', link, target_is_directory=True)
        original_target = os.readlink(link)
        with mock.patch.object(backup_module, 'create_discovery_link', side_effect=OSError('failure')):
            with self.assertRaises(OSError):
                backup_module.restore_backup(backup, self.skill)
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), original_target)

    def test_manager_warnings_fail_closed_and_redact(self):
        lock = self.home / '.agents/.skill-lock.json'
        original = lock.read_bytes()
        for command in ('update', 'update-all'):
            def run(args, **kwargs):
                self.assertNotIn('--bypass-audit', args)
                (self.skill / 'SKILL.md').write_text(self.original + 'updated', encoding='utf-8')
                lock.write_text('{"skills": {}}', encoding='utf-8')
                return subprocess.CompletedProcess(args, 0, 'WARNING token=short Bearer abc ghp_fake123', 'Flagged risk password=bad\n' + 'unsafe ' + ('word ' * 60))
            output, error = io.StringIO(), io.StringIO()
            with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module.shutil, 'which', side_effect=lambda n: 'fake-npx' if n == 'npx' else None), mock.patch.object(module.subprocess, 'run', side_effect=run), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = module.main([command, '--json'])
            self.assertEqual(code, 1)
            self.assertEqual(error.getvalue(), '')
            data = json.loads(output.getvalue())
            item = data if command == 'update-all' else next(d for d in data['deps'] if d['name'] == 'design-review')
            self.assertEqual(item['status'], 'needs_authorization')
            self.assertEqual(item.get('reason', item.get('message')), 'manager reported warnings')
            self.assertEqual(set(item['warning_markers']), {'warning', 'flagged', 'risk', 'unsafe'})
            self.assertTrue(all(len(line) <= 200 for line in item['warning_lines']))
            self.assertNotIn('short', output.getvalue())
            self.assertNotIn('ghp_fake123', output.getvalue())
            self.assertNotIn('Bearer abc', output.getvalue())
            self.assertNotIn('password=bad', output.getvalue())
            self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
            self.assertEqual(lock.read_bytes(), original)

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions only')
    def test_backup_excludes_nested_junction_and_contents(self):
        import _winapi
        outside = self.home / 'outside'
        outside.mkdir()
        (outside / 'sentinel.txt').write_text('sentinel', encoding='utf-8')
        nested = self.skill / 'nested'
        nested.mkdir()
        junction = nested / 'junction'
        _winapi.CreateJunction(str(outside), str(junction))
        self.assertTrue((junction / 'sentinel.txt').is_file())
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        saved = backup / 'skill' / 'nested' / 'junction'
        self.assertFalse(os.path.lexists(saved))
        self.assertFalse((saved / 'sentinel.txt').exists())
        self.assertEqual((outside / 'sentinel.txt').read_text(encoding='utf-8'), 'sentinel')

    def test_backup_excludes_credentials_and_symlinks(self):
        (self.skill / '.env').write_text('fixture', encoding='utf-8')
        (self.skill / 'auth.json').write_text('fixture', encoding='utf-8')
        (self.skill / '.git').mkdir()
        (self.skill / '.git/config').write_text('fixture', encoding='utf-8')
        nested = self.skill / 'nested'
        nested.mkdir()
        (nested / 'cert.pem').write_text('fixture', encoding='utf-8')
        link = self.skill / 'link'
        try:
            link.symlink_to(self.skill / 'SKILL.md')
        except OSError:
            link = None
        backup, _ = module.backup_skill(self.home / 'state', 'design-review', self.skill, {'hash': module.content_hash(self.skill)}, {})
        self.assertTrue((backup / 'skill/SKILL.md').is_file())
        for name in ('.env', 'auth.json', '.git', 'nested/cert.pem', 'link'):
            self.assertFalse((backup / 'skill' / name).exists())
        self.assertEqual(module.content_hash(self.skill), module.content_hash(backup / 'skill'))

    def test_update_success_backup_baseline_refresh_and_idempotence(self):
        calls = []
        def runner(command):
            calls.append(command)
            if command[0] == 'npx':
                (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
                lock = self.home / '.agents/.skill-lock.json'
                data = json.loads(lock.read_text(encoding='utf-8'))
                data['skills']['design-review']['skillFolderHash'] = 'new'
                lock.write_text(json.dumps(data), encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner, create=True), mock.patch.object(module.shutil, 'which', side_effect=lambda name: 'gentle-ai' if name == 'gentle-ai' else None):
            code, result = self.run_update()
            self.assertEqual(code, 0)
            self.assertEqual(calls, [['npx', 'skills@latest', 'update', 'design-review', '-g', '-y'], ['gentle-ai', 'skill-registry', 'refresh']])
            self.assertIn('/reload', result['message'])
            backups = list((self.home / 'state/backups/design-review').iterdir())
            self.assertEqual(len(backups), 1)
            self.assertEqual((backups[0] / 'skill/SKILL.md').read_text(encoding='utf-8'), self.original)
            self.assertTrue((backups[0] / 'metadata.json').is_file())
            self.assertEqual(json.loads((self.home / 'state/state.json').read_text(encoding='utf-8'))['baselines']['design-review'], module.content_hash(self.skill))
            log = self.home / 'state/logs/maintenance.log'
            records = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
            self.assertEqual([(r['name'], r['status']) for r in records], [('design-review', 'updated')])
            code, _ = self.run_update()
            self.assertEqual(code, 0)
            self.assertEqual(len(list((self.home / 'state/backups/design-review').iterdir())), 1)
            self.assertEqual(len(calls), 2)

    def test_failed_update_preserves_excluded_files(self):
        secret = self.skill / '.env'
        secret.write_text('fixture', encoding='utf-8')
        def runner(command):
            (self.skill / 'SKILL.md').write_text('invalid', encoding='utf-8')
            (self.skill / 'added.txt').write_text('new', encoding='utf-8')
            return 1
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner):
            code, data = self.run_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d for d in data['deps'] if d['name'] == 'design-review')['status'], 'failed')
        self.assertEqual(secret.read_text(encoding='utf-8'), 'fixture')
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertFalse((self.skill / 'added.txt').exists())

    def test_all_query_credentials_redacted_in_state_backup_and_log(self):
        url = 'https://github.com/o/r.git?' + '&'.join(f'{key}=secret-{key}' for key in ('auth', 'token', 'access_token', 'key', 'sig', 'password'))
        state = self.home / 'state/state.json'
        data = json.loads(state.read_text(encoding='utf-8'))
        data['fixture_url'] = url
        data['fixture_urls'] = [f'https://github.com/o/r.git?{key}=secret-{key}' for key in ('auth', 'token', 'access_token', 'key', 'sig', 'password')]
        state.write_text(json.dumps(data), encoding='utf-8')
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review'].update(sourceUrl=url, skillFolderHash=url, fixture_urls=[f'https://github.com/o/r.git?{key}=secret-{key}' for key in ('auth', 'token', 'access_token', 'key', 'sig', 'password')])
        lock.write_text(json.dumps(data), encoding='utf-8')
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            code, result = self.run_update()
        self.assertEqual(code, 0)
        self.assertEqual(next(d['status'] for d in result['deps'] if d['name'] == 'design-review'), 'updated')
        backup = next((self.home / 'state/backups/design-review').iterdir())
        paths = [state, backup / 'metadata.json', backup / 'lock-entry.json', self.home / 'state/logs/maintenance.log']
        for path in paths:
            text = path.read_text(encoding='utf-8')
            for key in ('auth', 'token', 'access_token', 'key', 'sig', 'password'):
                self.assertNotIn(f'secret-{key}', text, str(path))
        for path in paths[:3]:
            for key in ('auth', 'token', 'access_token', 'key', 'sig', 'password'):
                self.assertIn(f'{key}=[REDACTED]', path.read_text(encoding='utf-8'))

    def test_backup_redacts_url_query_credentials(self):
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['sourceUrl'] = 'https://github.com/o/r.git?auth=fake-secret'
        lock.write_text(json.dumps(data), encoding='utf-8')
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', return_value=0), mock.patch.object(module.shutil, 'which', return_value=None):
            self.assertEqual(self.run_update()[0], 0)
        for path in (self.home / 'state').rglob('*'):
            if path.is_file():
                self.assertNotIn(b'fake-secret', path.read_bytes(), str(path))

    def test_manager_removal_restores_skill_and_lock(self):
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['sourceUrl'] = 'https://user:token@github.com/nexu-io/open-design'
        lock.write_text(json.dumps(data), encoding='utf-8')
        original = lock.read_bytes()
        def runner(command):
            shutil.rmtree(self.skill)
            lock.write_text('{"skills": {}}', encoding='utf-8')
            return 1
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner):
            code, data = self.run_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d for d in data['deps'] if d['name'] == 'design-review')['status'], 'failed')
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual(lock.read_bytes(), original)
        backup = next((self.home / 'state/backups/design-review').iterdir())
        for path in backup.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'user:token', path.read_bytes())
                self.assertNotEqual(path.read_bytes(), original)
        entry = json.loads((backup / 'lock-entry.json').read_text(encoding='utf-8'))
        self.assertTrue(entry['sourceUrl'].startswith('https://[REDACTED]@github.'))

    def test_replaced_discovery_link_is_quarantined_and_restored(self):
        link = self.home / '.claude/skills/design-review'
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(self.skill, target_is_directory=True)
        except OSError:
            self.skipTest('directory symlinks unavailable')
        def runner(command):
            link.unlink()
            link.mkdir()
            (link / 'preserve.txt').write_text('replacement', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.run_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d for d in result['deps'] if d['name'] == 'design-review')['status'], 'failed')
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), self.skill.resolve())
        preserved = list((self.home / 'state/backups/replaced-links').rglob('preserve.txt'))
        self.assertEqual(len(preserved), 1)
        self.assertEqual(preserved[0].read_text(encoding='utf-8'), 'replacement')

    def test_divergence_restores_canonical_and_manager_lock(self):
        copy = self.home / '.claude/skills/design-review'
        copy.mkdir(parents=True)
        (copy / 'SKILL.md').write_text(self.original, encoding='utf-8')
        lock = self.home / '.agents/.skill-lock.json'

        original = lock.read_bytes()
        def runner(command):
            (self.skill / 'SKILL.md').write_text(self.original + 'updated', encoding='utf-8')
            lock.write_text('{"skills": {}}', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner):
            code, data = self.run_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d for d in data['deps'] if d['name'] == 'design-review')['status'], 'failed')
        self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual((copy / 'SKILL.md').read_text(encoding='utf-8'), self.original)
        self.assertEqual(lock.read_bytes(), original)

    def test_failed_validation_restores(self):
        lock = self.home / '.agents/.skill-lock.json'
        original_lock = lock.read_bytes()
        def runner(command):
            (self.skill / 'SKILL.md').write_text('invalid', encoding='utf-8')
            lock.write_text('{"skills": {}}', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner, create=True):
            code, data = self.run_update()
            self.assertNotEqual(code, 0)
            self.assertEqual((self.skill / 'SKILL.md').read_text(encoding='utf-8'), self.original)
            self.assertEqual(lock.read_bytes(), original_lock)
            self.assertEqual(next(d for d in data['deps'] if d['name'] == 'design-review')['status'], 'failed')

    def test_missing_expected_file_triggers_restore(self):
        extra = self.skill / 'reference.md'
        extra.write_text('reference', encoding='utf-8')
        module.collect(no_probes=True)
        state_path = self.home / 'state/state.json'
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state['baselines']['design-review'] = module.content_hash(self.skill)
        state_path.write_text(json.dumps(state), encoding='utf-8')
        def runner(command):
            extra.unlink()
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', side_effect=runner):
            code, data = self.run_update()
            self.assertEqual(code, 1)
            self.assertEqual(extra.read_text(encoding='utf-8'), 'reference')
            self.assertEqual(next(d for d in data['deps'] if d['name'] == 'design-review')['status'], 'failed')

