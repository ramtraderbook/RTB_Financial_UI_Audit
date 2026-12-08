from helpers import *


class MissingInstallTests(unittest.TestCase):
    def test_rejected_install_does_not_hash_without_wildcard_candidates(self):
        from rtb_ui import update
        primary = self.home / '.agents/skills/visualization'
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        def runner(command):
            primary.mkdir(parents=True)
            (primary / 'SKILL.md').write_text('rejected', encoding='utf-8')
            lock.write_text('{}', encoding='utf-8')
            return 1
        with mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(update, 'full_tree_hash', side_effect=RecursionError('deep tree')):
            code, result = self.execute_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d['status'] for d in result['deps'] if d['name'] == 'visualization'), 'failed')
        self.assertFalse(primary.exists())
        self.assertEqual(lock.read_bytes(), before)

    def test_rejected_install_preserves_wildcard_when_hash_recurses(self):
        from rtb_ui import update
        manifest = module.read_json(module.MANIFEST, {})
        manifest['candidate_locations'].append('~/wild/*/{name}')
        module.MANIFEST.write_text(json.dumps(manifest), encoding='utf-8')
        primary = self.home / '.agents/skills/visualization'
        independent = self.home / 'wild/independent/visualization'
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        def runner(command):
            for path in (primary, independent):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text('same', encoding='utf-8')
            lock.write_text('{}', encoding='utf-8')
            return 1
        with mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(update, 'full_tree_hash', side_effect=RecursionError('deep tree')):
            code, result = self.execute_update()
        item = next(d for d in result['deps'] if d['name'] == 'visualization')
        self.assertEqual((code, item['status']), (1, 'failed'))
        self.assertEqual(item['preserved_wildcard_matches'], [str(independent)])
        self.assertTrue(independent.exists())
        self.assertFalse(primary.exists())
        self.assertEqual(lock.read_bytes(), before)

    @unittest.skipIf(os.name == 'nt', 'executable mode is not reliable on Windows')
    def test_rejected_install_preserves_wildcard_with_different_executable_bit(self):
        manifest = module.read_json(module.MANIFEST, {})
        manifest['candidate_locations'].append('~/wild/*/{name}')
        module.MANIFEST.write_text(json.dumps(manifest), encoding='utf-8')
        primary = self.home / '.agents/skills/visualization'
        independent = self.home / 'wild/independent/visualization'
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        def runner(command):
            for path in (primary, independent):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text('same', encoding='utf-8')
                (path / 'launcher').write_text('same', encoding='utf-8')
            (primary / 'launcher').chmod(0o644)
            (independent / 'launcher').chmod(0o755)
            lock.write_text('{}', encoding='utf-8')
            return 1
        with mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.execute_update()
        item = next(d for d in result['deps'] if d['name'] == 'visualization')
        self.assertEqual((code, item['status']), (1, 'failed'))
        self.assertEqual(item['preserved_wildcard_matches'], [str(independent)])
        self.assertEqual((independent / 'launcher').read_text(encoding='utf-8'), 'same')
        self.assertFalse(primary.exists())
        self.assertEqual(lock.read_bytes(), before)

    def test_rejected_install_preserves_wildcard_with_mocked_executable_bit(self):
        manifest = module.read_json(module.MANIFEST, {})
        manifest['candidate_locations'].append('~/wild/*/{name}')
        module.MANIFEST.write_text(json.dumps(manifest), encoding='utf-8')
        primary = self.home / '.agents/skills/visualization'
        independent = self.home / 'wild/independent/visualization'
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        original_lstat = Path.lstat
        def lstat(path):
            info = original_lstat(path)
            if path == independent / 'launcher':
                return mock.Mock(st_mode=info.st_mode ^ 0o111, st_size=info.st_size,
                                 st_file_attributes=getattr(info, 'st_file_attributes', 0) or 0)
            return info
        def runner(command):
            for path in (primary, independent):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text('same', encoding='utf-8')
                (path / 'launcher').write_text('same', encoding='utf-8')
            lock.write_text('{}', encoding='utf-8')
            return 1
        with mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(Path, 'lstat', lstat):
            code, result = self.execute_update()
        item = next(d for d in result['deps'] if d['name'] == 'visualization')
        self.assertEqual((code, item['status']), (1, 'failed'))
        self.assertEqual(item['preserved_wildcard_matches'], [str(independent)])
        self.assertEqual((independent / 'launcher').read_text(encoding='utf-8'), 'same')
        self.assertFalse(primary.exists())
        self.assertEqual(lock.read_bytes(), before)

    def test_install_accepts_git_slash_and_case_insensitive_host(self):
        manifest = module.read_json(module.MANIFEST, {})
        next(d for d in manifest['dependencies'] if d['name'] == 'visualization')['upstream_repo'] = 'https://GITHUB.COM/atlassian-labs/data-visualization-skill.git/'
        module.MANIFEST.write_text(json.dumps(manifest), encoding='utf-8')
        lock = self.home / '.agents/.skill-lock.json'
        def runner(command):
            for path in (self.home / '.agents/skills/visualization', self.home / '.claude/skills/visualization'):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text('---\nname: visualization\ndescription: Valid\n---\n', encoding='utf-8')
            data = json.loads(lock.read_text(encoding='utf-8'))
            data['skills']['visualization']['source'] = 'atlassian-labs/data-visualization-skill'
            lock.write_text(json.dumps(data), encoding='utf-8')
            return 0
        with mock.patch.object(module, 'run_command', side_effect=runner) as run, mock.patch.object(module.shutil, 'which', return_value=None):
            code, result = self.execute_update()
        self.assertEqual((code, next(d['status'] for d in result['deps'] if d['name'] == 'visualization')), (0, 'installed'))
        self.assertEqual(run.call_args.args[0][3], 'atlassian-labs/data-visualization-skill')
        state = json.loads((self.home / 'state/state.json').read_bytes())
        self.assertEqual(state['baselines']['visualization'], module.content_hash(self.home / '.agents/skills/visualization'))

    def test_install_rejects_wrong_lock_source(self):
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        state = self.home / 'state/state.json'
        before_state = state.read_bytes() if state.exists() else None
        target = self.home / '.agents/skills/visualization'
        copy = self.home / '.claude/skills/visualization'
        def runner(command):
            for path in (target, copy):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text('---\nname: visualization\ndescription: Valid\n---\n', encoding='utf-8')
            lock.write_text(json.dumps({'skills': {'visualization': {'source': 'wrong/repo'}}}), encoding='utf-8')
            return 0
        with mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.execute_update()
        self.assertEqual((code, next(d['status'] for d in result['deps'] if d['name'] == 'visualization')), (1, 'failed'))
        self.assertFalse(target.exists())
        self.assertFalse(copy.exists())
        self.assertEqual(lock.read_bytes(), before)
        self.assertEqual(state.read_bytes() if state.exists() else None, before_state)

    def test_rejected_install_quarantines_new_wildcard_matches(self):
        manifest = module.read_json(module.MANIFEST, {})
        manifest['candidate_locations'].append('~/wild/*/{name}')
        module.MANIFEST.write_text(json.dumps(manifest), encoding='utf-8')
        new = self.home / 'wild/new/visualization'
        independent = self.home / 'wild/independent/visualization'
        primary = self.home / '.agents/skills/visualization'
        def runner(command):
            for path, content in ((new, 'bad'), (primary, 'bad'), (independent, 'independent')):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text(content, encoding='utf-8')
            return 1
        with mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.execute_update()
        self.assertEqual((code, next(d['status'] for d in result['deps'] if d['name'] == 'visualization')), (1, 'failed'))
        self.assertFalse(new.exists())
        self.assertEqual((independent / 'SKILL.md').read_text(encoding='utf-8'), 'independent')
        self.assertIn(str(independent), next(d for d in result['deps'] if d['name'] == 'visualization')['preserved_wildcard_matches'])
        self.assertTrue(any((self.home / 'state/backups/rejected-installs').rglob('SKILL.md')))

    def test_canonical_location_overrides_wildcard_preservation(self):
        self.check_location_overrides_wildcard(True)

    def test_explicit_location_overrides_wildcard_preservation(self):
        self.check_location_overrides_wildcard(False)

    def check_location_overrides_wildcard(self, canonical):
        for canonical in (canonical,):
            with self.subTest(canonical=canonical):
                manifest = module.read_json(module.MANIFEST, {})
                root = '.agents/skills' if canonical else 'custom/skills'
                manifest['candidate_locations'].extend([f'~/{root}/*', f'~/{root}/{{name}}'])
                module.MANIFEST.write_text(json.dumps(manifest), encoding='utf-8')
                target = self.home / root / 'visualization'
                lock = self.home / '.agents/.skill-lock.json'
                before = lock.read_bytes()
                state = self.home / 'state/state.json'
                before_state = state.read_bytes() if state.exists() else None
                def runner(command):
                    target.mkdir(parents=True)
                    (target / 'SKILL.md').write_text('rejected', encoding='utf-8')
                    if canonical:
                        (target / 'link').symlink_to('SKILL.md')
                    return 1
                with mock.patch.object(module, 'run_command', side_effect=runner):
                    code, result = self.execute_update()
                item = next(d for d in result['deps'] if d['name'] == 'visualization')
                self.assertEqual((code, item['status'], item['reason']), (1, 'failed', 'installation or validation failed'))
                self.assertNotIn(str(target), item.get('preserved_wildcard_matches', []))
                self.assertFalse(target.exists())
                self.assertTrue(any(p.read_text(encoding='utf-8') == 'rejected' for p in (self.home / 'state/backups/rejected-installs').rglob('SKILL.md')))
                self.assertEqual(lock.read_bytes(), before)
                self.assertEqual(state.read_bytes() if state.exists() else None, before_state)

    def test_wildcard_with_extra_excluded_file_is_preserved(self):
        manifest = module.read_json(module.MANIFEST, {})
        manifest['candidate_locations'].append('~/wild/*/{name}')
        module.MANIFEST.write_text(json.dumps(manifest), encoding='utf-8')
        primary = self.home / '.agents/skills/visualization'
        independent = self.home / 'wild/independent/visualization'
        def runner(command):
            for path in (primary, independent):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text('same', encoding='utf-8')
            (independent / '.env').write_text('custom', encoding='utf-8')
            return 1
        with mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.execute_update()
        item = next(d for d in result['deps'] if d['name'] == 'visualization')
        self.assertEqual((code, item['status']), (1, 'failed'))
        self.assertEqual((independent / '.env').read_text(encoding='utf-8'), 'custom')
        self.assertIn(str(independent), item['preserved_wildcard_matches'])
        self.assertFalse(primary.exists())

    def test_state_write_failure_rolls_back_first_install(self):
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        target = self.home / '.agents/skills/visualization'
        copy = self.home / '.claude/skills/visualization'
        expected_hash = []
        def runner(command):
            for path in (target, copy):
                path.mkdir(parents=True)
                (path / 'SKILL.md').write_text('---\nname: visualization\ndescription: Valid\n---\n', encoding='utf-8')
            expected_hash.append(module.content_hash(target))
            lock.write_text(json.dumps({'skills': {'visualization': {'source': 'atlassian-labs/data-visualization-skill'}}}), encoding='utf-8')
            return 0
        with mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module, 'write_state', side_effect=OSError('state failed')) as writer:
            code, result = self.execute_update()
        writer.assert_called_once()
        self.assertEqual(writer.call_args.args[1]['baselines']['visualization'], expected_hash[0])
        self.assertEqual(next(d for d in result['deps'] if d['name'] == 'visualization')['state_error'], 'OSError: state failed')
        self.assertEqual((code, next(d['status'] for d in result['deps'] if d['name'] == 'visualization')), (1, 'failed'))
        self.assertFalse(target.exists())
        self.assertFalse(copy.exists())
        self.assertEqual(lock.read_bytes(), before)

    def setUp(self):
        CheckFixture.setUp(self)
        manifest = module.read_json(module.MANIFEST, {})
        manifest['dependencies'] = [d for d in manifest['dependencies'] if d['name'] in ('visualization', 'gentle-ui-design')]
        path = self.home / 'manifest.json'
        path.write_text(json.dumps(manifest), encoding='utf-8')
        patcher = mock.patch.object(module, 'MANIFEST', path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def execute_update(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update', '--json', *args])
        self.assertEqual(err.getvalue(), '')
        return code, json.loads(out.getvalue())

    def test_missing_install_plan_policy_and_success(self):
        target = self.home / '.agents/skills/visualization'
        expected = ['npx', 'skills@latest', 'add', 'atlassian-labs/data-visualization-skill', '--skill', 'visualization', '-g', '-a', 'codex', '-a', 'claude-code', '-y']
        calls = []
        def runner(command):
            calls.append(command)
            target.mkdir(parents=True)
            (target / 'SKILL.md').write_text('---\nname: visualization\ndescription: Valid\n---\n', encoding='utf-8')
            copy = self.home / '.claude/skills/visualization'
            copy.mkdir(parents=True)
            (copy / 'SKILL.md').write_text('---\nname: visualization\ndescription: Valid\n---\n', encoding='utf-8')
            lock = self.home / '.agents/.skill-lock.json'
            data = json.loads(lock.read_text(encoding='utf-8'))
            data['skills']['visualization']['source'] = 'atlassian-labs/data-visualization-skill'
            lock.write_text(json.dumps(data), encoding='utf-8')
            return 0
        with mock.patch.object(module, 'fetch_tree', return_value={'tree': []}), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            code, result = self.execute_update('--dry-run')
            self.assertEqual(code, 0)
            items = {d['name']: d for d in result['deps']}
            self.assertEqual(items['visualization']['command'], expected)
            self.assertEqual(items['visualization']['status'], 'planned')
            self.assertEqual(items['gentle-ui-design']['status'], 'missing: install/update Gentle Shell (gentle-pi)')
            self.assertEqual(calls, [])
            code, result = self.execute_update('--policy', 'check-only', '--dry-run')
            self.assertEqual(code, 0)
            self.assertEqual(next(d for d in result['deps'] if d['name'] == 'visualization')['update_status'], 'missing (would install)')
            self.assertEqual(calls, [])
            code, result = self.execute_update()
        self.assertEqual(code, 0)
        self.assertEqual(calls, [expected])
        self.assertEqual(next(d for d in result['deps'] if d['name'] == 'visualization')['status'], 'installed')
        state = json.loads((self.home / 'state/state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['baselines']['visualization'], module.content_hash(target))

    def test_rejected_add_quarantines_and_restores_lock(self):
        target = self.home / '.agents/skills/visualization'
        copy = self.home / '.claude/skills/visualization'
        lock = self.home / '.agents/.skill-lock.json'
        before = lock.read_bytes()
        for mode in ('warning', 'nonzero', 'missing-copy', 'missing-lock'):
            with self.subTest(mode=mode):
                def runner(command):
                    for path in ([target] if mode == 'missing-copy' else [target, copy]):
                        path.mkdir(parents=True)
                        (path / 'SKILL.md').write_text('---\nname: visualization\ndescription: Fixture\n---\n', encoding='utf-8')
                    if mode == 'missing-lock':
                        lock.write_text('{"skills": {}}', encoding='utf-8')
                    else:
                        lock.write_text('{"skills": {"visualization": {}}}', encoding='utf-8')
                    return module.CommandResult(1 if mode == 'nonzero' else 0, ['WARNING: unsafe'] if mode == 'warning' else [], ['warning'] if mode == 'warning' else [])
                with mock.patch.object(module, 'fetch_tree', return_value={'tree': []}), mock.patch.object(module, 'run_command', side_effect=runner):
                    code, result = self.execute_update()
                item = next(d for d in result['deps'] if d['name'] == 'visualization')
                self.assertEqual((code, item['status']), (1, 'needs_authorization' if mode == 'warning' else 'failed'))
                self.assertFalse(target.exists())
                self.assertFalse(copy.exists())
                self.assertEqual(lock.read_bytes(), before)
                self.assertTrue(any((self.home / 'state/backups/rejected-installs').rglob('SKILL.md')))

    def test_quarantine_redacts_all_query_credentials(self):
        lock = self.home / '.agents/.skill-lock.json'
        lock.unlink()
        keys = ('auth', 'token', 'access_token', 'key', 'sig', 'password')
        url = 'https://github.com/o/r.git?' + '&'.join(f'{key}=secret-{key}' for key in keys)
        def runner(command):
            lock.write_text(json.dumps({'skills': {'visualization': {'sourceUrl': url, 'urls': [f'https://github.com/o/r.git?{key}=secret-{key}' for key in keys]}}}), encoding='utf-8')
            return 1
        with mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.execute_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d['status'] for d in result['deps'] if d['name'] == 'visualization'), 'failed')
        path = next((self.home / 'state/backups/rejected-installs').rglob('lock-entry.json'))
        text = path.read_text(encoding='utf-8')
        for key in keys:
            self.assertNotIn(f'secret-{key}', text)
        self.assertIn('[REDACTED]', text)
        log = (self.home / 'state/logs/maintenance.log').read_text(encoding='utf-8')
        for key in keys:
            self.assertNotIn(f'secret-{key}', log)

    def test_rejected_new_manager_lock_does_not_store_credentials(self):
        lock = self.home / '.agents/.skill-lock.json'
        lock.unlink()
        def runner(command):
            lock.write_text(json.dumps({'skills': {'visualization': {'sourceUrl': 'https://user:token@github.com/owner/repo'}}}), encoding='utf-8')
            return 1
        with mock.patch.object(module, 'fetch_tree', return_value={'tree': []}), mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.execute_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d for d in result['deps'] if d['name'] == 'visualization')['status'], 'failed')
        self.assertFalse(lock.exists())
        files = [p for p in (self.home / 'state/backups/rejected-installs').rglob('*') if p.is_file()]
        self.assertTrue(files)
        for path in files:
            self.assertNotIn(b'user:token', path.read_bytes())

    def test_invalid_existing_copy_is_not_overwritten(self):
        target = self.home / '.claude/skills/visualization'
        target.mkdir(parents=True)
        content = 'not a valid skill'
        (target / 'SKILL.md').write_text(content, encoding='utf-8')
        with mock.patch.object(module, 'fetch_tree', return_value={'tree': []}), mock.patch.object(module, 'run_command') as runner:
            code, result = self.execute_update()
        self.assertEqual(code, 0)
        item = next(d for d in result['deps'] if d['name'] == 'visualization')
        self.assertEqual(item['status'], 'needs_authorization')
        self.assertEqual(item['reason'], f'invalid existing copy at {target}')
        self.assertEqual((target / 'SKILL.md').read_text(encoding='utf-8'), content)
        runner.assert_not_called()

    def test_warning_and_invalid_frontmatter_fail_closed(self):
        existing = self.home / '.agents/skills/unrelated/SKILL.md'
        existing.parent.mkdir(parents=True)
        existing.write_text('keep', encoding='utf-8')
        target = self.home / '.agents/skills/visualization'
        def runner(command):
            target.mkdir(parents=True, exist_ok=True)
            (target / 'SKILL.md').write_text('invalid', encoding='utf-8')
            return module.CommandResult(0, ['WARNING risk'], ['warning', 'risk'])
        with mock.patch.object(module, 'fetch_tree', return_value={'tree': []}), mock.patch.object(module, 'run_command', side_effect=runner):
            code, result = self.execute_update()
        self.assertEqual(code, 1)
        self.assertEqual(next(d for d in result['deps'] if d['name'] == 'visualization')['status'], 'needs_authorization')
        self.assertEqual(existing.read_text(encoding='utf-8'), 'keep')
        state = json.loads((self.home / 'state/state.json').read_text(encoding='utf-8'))
        self.assertNotIn('visualization', state.get('baselines', {}))


