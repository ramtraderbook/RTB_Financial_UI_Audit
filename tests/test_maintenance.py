from helpers import *
from http.client import IncompleteRead


class ManagerParserTests(unittest.TestCase):
    def test_manager_check_sample(self):
        output = '''Checking skills from source: nexu-io/open-design
Checking skills from source: nextlevelbuilder/ui-ux-pro-max-skill
  5 new skills available from nextlevelbuilder/ui-ux-pro-max-skill: banner-design, brand, design-system, design, ui-styling
Checking skills from source: atlassian-labs/data-visualization-skill
↑ d3-visualization has an update
↑ visualization has an update

105 skill(s) can be updated; run npx skills update to install
'''
        sources, updates = module.parse_manager_check(output)
        self.assertEqual(sources, {'nexu-io/open-design', 'nextlevelbuilder/ui-ux-pro-max-skill', 'atlassian-labs/data-visualization-skill'})
        self.assertEqual(updates, {'d3-visualization', 'visualization'})


class CheckTests(CheckFixture, unittest.TestCase):
    def test_cache_results_keep_public_shape(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}]}
        with mock.patch.object(module, 'fetch_tree', return_value=tree):
            dry = self.run_check('--dry-run')
            fresh = self.run_check('--save-cache')
            reused = self.run_check('--max-age', '10')
        self.assertFalse(dry['reused'])
        self.assertFalse(fresh['reused'])
        self.assertTrue(reused['reused'])
        for result in (dry, fresh, reused):
            self.assertEqual(result['strategy'], 'manager')
            self.assertEqual(set(result), {'timestamp', 'deps', 'offline', 'lock_digest', 'manager_exit_code', 'message', 'reused', 'strategy'})

    def test_failed_refresh_invalidates_previous_success(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}]}
        with mock.patch.object(module, 'fetch_tree', side_effect=[tree, OSError('unavailable'), tree]) as fetch:
            self.assertFalse(self.run_check('--save-cache')['offline'])
            failed = self.run_check('--save-cache')
            self.assertTrue(failed['offline'])
            self.assertFalse(failed['reused'])
            retried = self.run_check('--max-age', '10')
            self.assertFalse(retried['reused'])
            self.assertFalse(retried['offline'])
            self.assertEqual(fetch.call_count, 3)

    def test_failed_eviction_write_returns_offline_result(self):
        from rtb_ui import check
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}]}
        with mock.patch.object(module, 'fetch_tree', return_value=tree):
            self.run_check('--save-cache')
        state = self.home / 'state/state.json'
        before = state.read_bytes()
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('offline')), mock.patch.object(check, 'write_state', side_effect=PermissionError('denied')):
            result = self.run_check('--save-cache')
        self.assertTrue(result['offline'])
        self.assertFalse(result['reused'])
        self.assertEqual(state.read_bytes(), before)

    def test_legacy_cache_strategy_is_reused(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}]}
        with mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
            self.run_check('--save-cache')
            path = self.home / 'state/state.json'
            data = json.loads(path.read_text(encoding='utf-8'))
            data.pop('last_check_strategy')
            data['last_check']['strategy'] = 'manager'
            path.write_text(json.dumps(data), encoding='utf-8')
            result = self.run_check('--max-age', '10')
        self.assertTrue(result['reused'])
        self.assertEqual(result['strategy'], 'manager')
        self.assertEqual(fetch.call_count, 1)

    def test_failed_refresh_without_prior_cache_does_not_create_state(self):
        state = self.home / 'state/state.json'
        self.assertFalse(state.exists())
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('unavailable')) as fetch:
            result = self.run_check('--save-cache')
        self.assertTrue(result['offline'])
        self.assertFalse(result['reused'])
        self.assertFalse(state.exists())
        fetch.assert_called_once()

    def test_manager_exit_codes_and_unparseable_fallback(self):
        output = 'Checking skills from source: owner/repo\n↑ visualization has an update\n'
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}]}
        for exit_code, text, method in ((0, output, 'manager'), (1, output, 'manager'), (1, 'unsupported command', 'github')):
            with self.subTest(exit_code=exit_code, method=method), mock.patch.object(module.shutil, 'which', return_value='fake-npx'), mock.patch.object(module.subprocess, 'run', return_value=subprocess.CompletedProcess([], exit_code, text, '')) as run, mock.patch.object(module, 'manager_check', REAL_MANAGER_CHECK), mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
                data = self.run_check('--dry-run')
                dep = next(d for d in data['deps'] if d['name'] == 'visualization')
                self.assertEqual((dep['check_method'], dep['update_status']), (method, 'update_available' if method == 'manager' else 'up_to_date'))
                self.assertEqual(data['manager_exit_code'], exit_code)
                self.assertEqual(run.call_args.kwargs['encoding'], 'utf-8')
                self.assertEqual(run.call_args.kwargs['errors'], 'replace')
                self.assertEqual(fetch.call_count, 0 if method == 'manager' else 1)

    def test_cp1252_cli_with_utf8_manager_output(self):
        home = self.home / '↑'
        home.mkdir()
        lock = home / '.agents/.skill-lock.json'
        lock.parent.mkdir()
        lock.write_text(json.dumps({'skills': {'visualization': {'source': 'owner/repo'}}}), encoding='utf-8')
        skill = home / '.agents/skills/visualization'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text('---\nname: visualization\ndescription: fixture\n---\n', encoding='utf-8')
        code = """import importlib.util, subprocess, sys
spec = importlib.util.spec_from_file_location('update', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.shutil.which = lambda name: 'fake-npx' if name == 'npx' else None
def fake_run(args, **kw):
    raw = b'Checking skills from source: owner/repo\\n\\xe2\\x86\\x91 visualization has an update\\n'
    return subprocess.CompletedProcess(args, 1, raw.decode(kw['encoding'], kw['errors']), '')
m.subprocess.run = fake_run
sys.exit(m.main(sys.argv[2:]))
"""
        env = os.environ.copy()
        env.update(RTB_UI_AUDIT_USER_HOME=str(home), RTB_UI_AUDIT_HOME=str(home / 'state'), PYTHONIOENCODING='cp1252')
        for args in (['check', '--json', '--dry-run'], ['status', '--dry-run', '--no-probes']):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, '-c', code, str(SCRIPT), *args], env=env, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, b'')
                if '--json' in args:
                    data = json.loads(result.stdout.decode('cp1252'))
                    dep = next(d for d in data['deps'] if d['name'] == 'visualization')
                    self.assertEqual((dep['check_method'], dep['update_status'], data['manager_exit_code']), ('manager', 'update_available', 1))
                else:
                    self.assertIn(b'visualization', result.stdout)
        self.assertFalse((home / 'state').exists())

    def test_manager_first_and_fallback(self):
        output = 'Checking skills from source: atlassian-labs/data-visualization-skill\n↑ visualization has an update\nChecking skills from source: nexu-io/open-design\n'
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['visualization']['source'] = 'atlassian-labs/data-visualization-skill'
        data['skills']['design-review']['source'] = 'nexu-io/open-design'
        lock.write_text(json.dumps(data), encoding='utf-8')
        with mock.patch.object(module, 'manager_check', return_value=subprocess.CompletedProcess([], 0, output, '')), mock.patch.object(module, 'fetch_tree') as fetch:
            result = self.run_check('--dry-run')
            deps = {d['name']: d for d in result['deps']}
            self.assertEqual((deps['visualization']['update_status'], deps['visualization']['check_method']), ('update_available', 'manager'))
            self.assertEqual((deps['design-review']['update_status'], deps['design-review']['check_method']), ('up_to_date', 'manager'))
            fetch.assert_not_called()
        with mock.patch.object(module, 'manager_check', return_value=None), mock.patch.object(module, 'fetch_tree', return_value={'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}]}):
            result = self.run_check('--dry-run')
            dep = next(d for d in result['deps'] if d['name'] == 'visualization')
            self.assertEqual((dep['update_status'], dep['check_method']), ('up_to_date', 'github'))
        result = self.run_check('--offline', '--dry-run')
        self.assertEqual(next(d for d in result['deps'] if d['name'] == 'visualization')['check_method'], 'offline')

    def test_manager_header_and_fatal_fall_back_to_github(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'new'}]}
        for code, output, error in ((1, 'Checking skills from source: owner/repo\n', 'fatal: repository unavailable'),
                                    (0, 'Checking skills from source: owner/repo\n', ''),
                                    (0, 'Checking skills from source: owner/repo\n↑ visualization has an update\n', 'error: failed')):
            with self.subTest(code=code, error=error), mock.patch.object(module, 'manager_check', return_value=subprocess.CompletedProcess([], code, output, error)), mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
                item = next(d for d in self.run_check('--dry-run')['deps'] if d['name'] == 'visualization')
                self.assertEqual((item['check_method'], item['update_status']), ('github', 'update_available'))
                fetch.assert_called()

    def test_failed_manager_check_does_not_trust_source_header(self):
        result = subprocess.CompletedProcess([], 2, 'Checking skills from source: owner/repo\n', 'fatal')
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'new'}]}
        with mock.patch.object(module, 'manager_check', return_value=result), mock.patch.object(module, 'fetch_tree', return_value=tree):
            data = self.run_check('--dry-run')
        item = next(d for d in data['deps'] if d['name'] == 'visualization')
        self.assertEqual((item['check_method'], item['update_status']), ('github', 'update_available'))

    def test_online_check_preserves_state_bytes(self):
        state = self.home / 'state/state.json'
        state.parent.mkdir()
        original = b'{"other": 1}\n'
        state.write_bytes(original)
        with mock.patch.object(module, 'fetch_tree', return_value={'tree': []}):
            self.run_check()
        self.assertEqual(state.read_bytes(), original)

    def test_offline_check_preserves_state_bytes(self):
        state = self.home / 'state/state.json'
        state.parent.mkdir()
        original = b'{"last_check": {"timestamp": "earlier"}, "other": 1}\n'
        state.write_bytes(original)
        with mock.patch.object(module, 'fetch_tree') as fetch:
            data = self.run_check('--offline')
        self.assertTrue(data['offline'])
        self.assertEqual(state.read_bytes(), original)
        fetch.assert_not_called()

    def test_check_compares_tree_hashes_once_per_source_and_reuses(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'new'}]}
        with mock.patch.object(module, 'fetch_tree', return_value=tree, create=True) as fetch:
            data = self.run_check('--save-cache')
            self.assertEqual(fetch.call_count, 1)
            deps = {d['name']: d for d in data['deps']}
            self.assertEqual(deps['visualization']['update_status'], 'up_to_date')
            self.assertEqual(deps['design-review']['update_status'], 'update_available')
            self.assertTrue((self.home / 'state/state.json').is_file())
            again = self.run_check('--max-age', '10')
            self.assertTrue(again['reused'])
            self.assertEqual(fetch.call_count, 1)

    def test_offline_and_error_are_explicit_and_unknown(self):
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('unavailable'), create=True) as fetch:
            data = self.run_check('--dry-run')
            self.assertTrue(data['offline'])
            self.assertEqual(next(d for d in data['deps'] if d['name'] == 'visualization')['update_status'], 'unknown')
            self.assertFalse((self.home / 'state').exists())
            self.assertEqual(fetch.call_count, 1)
            data = self.run_check('--offline', '--dry-run')
            self.assertTrue(data['offline'])
            self.assertIn('offline', data['message'].lower())
            self.assertEqual(fetch.call_count, 1)

    def test_cache_strategy_and_legacy_entries(self):
        output = 'Checking skills from source: owner/repo\n↑ visualization has an update\n'
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'old'}]}
        with mock.patch.object(module, 'manager_check', return_value=subprocess.CompletedProcess([], 1, output, '')), mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
            module.check_updates(save_cache=True)
            result = module.check_updates(max_age=10, use_manager=False)
            self.assertFalse(result['reused'])
            self.assertEqual(next(d for d in result['deps'] if d['name'] == 'visualization')['update_status'], 'up_to_date')
            self.assertEqual(fetch.call_count, 1)
            state_path = self.home / 'state/state.json'
            state = json.loads(state_path.read_text(encoding='utf-8'))
            state.pop('last_check_strategy', None)
            state['last_check'].pop('strategy', None)
            state_path.write_text(json.dumps(state), encoding='utf-8')
            result = module.check_updates(max_age=10, use_manager=False)
            self.assertFalse(result['reused'])
            self.assertEqual(fetch.call_count, 2)

    def test_positive_manager_count_without_details_falls_back(self):
        output = 'Checking skills from source: owner/repo\n2 skill(s) can be updated\n'
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'new'}]}
        with mock.patch.object(module, 'manager_check', return_value=subprocess.CompletedProcess([], 0, output, '')), mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
            result = self.run_check('--dry-run')
        item = next(d for d in result['deps'] if d['name'] == 'visualization')
        self.assertEqual((item['check_method'], item['update_status']), ('github', 'update_available'))
        fetch.assert_called_once_with('owner/repo')

    def test_root_skill_uses_top_level_sha(self):
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['visualization']['skillPath'] = 'SKILL.md'
        data['skills']['design-review']['skillPath'] = './SKILL.md'
        lock.write_text(json.dumps(data), encoding='utf-8')
        with mock.patch.object(module, 'fetch_tree', return_value={'sha': 'same', 'tree': []}):
            result = self.run_check('--dry-run')
        deps = {d['name']: d for d in result['deps']}
        self.assertEqual(deps['visualization']['update_status'], 'up_to_date')
        self.assertEqual(deps['design-review']['update_status'], 'update_available')

    def test_incomplete_read_does_not_stop_other_repositories(self):
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['source'] = 'other/repo'
        lock.write_text(json.dumps(data), encoding='utf-8')
        def fetch(source):
            if source == 'owner/repo':
                raise IncompleteRead(b'partial')
            return {'tree': [{'path': 'skills/d', 'type': 'tree', 'sha': 'old'}]}
        with mock.patch.object(module, 'fetch_tree', side_effect=fetch) as mocked:
            result = self.run_check('--dry-run')
        deps = {d['name']: d for d in result['deps']}
        self.assertTrue(result['offline'])
        self.assertEqual(deps['visualization']['update_status'], 'unknown')
        self.assertEqual(deps['design-review']['update_status'], 'up_to_date')
        self.assertEqual(mocked.call_count, 2)

    def test_transient_failure_is_not_reused(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'old'}]}
        with mock.patch.object(module, 'fetch_tree', side_effect=[OSError('temporary'), tree]) as fetch:
            first = self.run_check('--save-cache')
            self.assertTrue(first['offline'])
            second = self.run_check('--max-age', '10')
            self.assertFalse(second['reused'])
            self.assertEqual(next(d for d in second['deps'] if d['name'] == 'visualization')['update_status'], 'up_to_date')
            self.assertEqual(fetch.call_count, 2)

    def test_cache_hit_has_no_manager_exit_code(self):
        output = 'Checking skills from source: owner/repo\n↑ visualization has an update\n'
        with mock.patch.object(module, 'manager_check', return_value=subprocess.CompletedProcess([], 1, output, '')) as manager:
            first = self.run_check('--save-cache')
            second = self.run_check('--max-age', '10')
        self.assertEqual(first['manager_exit_code'], 1)
        self.assertTrue(second['reused'])
        self.assertIsNone(second['manager_exit_code'])
        manager.assert_called_once()

    def test_check_cache_invalidated_by_lock_change(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'new'}]}
        with mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
            self.run_check('--save-cache')
            lock = self.home / '.agents/.skill-lock.json'
            data = json.loads(lock.read_text(encoding='utf-8'))
            data['skills']['design-review']['skillFolderHash'] = 'new'
            lock.write_text(json.dumps(data), encoding='utf-8')
            result = self.run_check('--max-age', '10')
            self.assertFalse(result['reused'])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(next(d for d in result['deps'] if d['name'] == 'design-review')['update_status'], 'up_to_date')
