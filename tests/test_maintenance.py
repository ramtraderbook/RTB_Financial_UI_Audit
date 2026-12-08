import contextlib
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import time
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / 'rtb-financial-ui-audit/scripts/rtb_ui_update.py'
spec = importlib.util.spec_from_file_location('rtb_update', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
REAL_MANAGER_CHECK = module.manager_check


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


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {'RTB_UI_AUDIT_USER_HOME': str(self.home), 'RTB_UI_AUDIT_HOME': str(self.home / 'state'), 'RTB_UI_AUDIT_NO_PROBES': '1', 'PI_CODING_AGENT_DIR': str(self.home / 'pi')})
        self.env.start()
        self.addCleanup(self.env.stop)
        manager = mock.patch.object(module, 'manager_check', return_value=None, create=True)
        manager.start()
        self.addCleanup(manager.stop)
        fetch = mock.patch.object(module, 'fetch_tree', side_effect=OSError('fake offline'))
        fetch.start()
        self.addCleanup(fetch.stop)
        lock = self.home / '.agents/.skill-lock.json'
        lock.parent.mkdir(parents=True)
        lock.write_text(json.dumps({'skills': {
            'visualization': {'source': 'owner/repo', 'skillPath': 'skills/v/SKILL.md', 'skillFolderHash': 'same'},
            'design-review': {'source': 'owner/repo', 'skillPath': 'skills/d/SKILL.md', 'skillFolderHash': 'old'},
        }}), encoding='utf-8')

    def run_check(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['check', '--json', *args])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(err.getvalue(), '')
        return json.loads(out.getvalue())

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


class UpdateTests(unittest.TestCase):
    def setUp(self):
        CheckTests.setUp(self)
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['source'] = 'nexu-io/open-design'
        lock.write_text(json.dumps(data), encoding='utf-8')
        self.skill = self.home / '.agents/skills/design-review'
        self.skill.mkdir(parents=True)
        self.original = '---\nname: design-review\ndescription: Good skill\n---\nOriginal\n'
        (self.skill / 'SKILL.md').write_text(self.original, encoding='utf-8')
        for dep in module.read_json(module.MANIFEST, {})['dependencies']:
            if dep['name'] == 'design-review':
                continue
            folder = self.home / '.agents/skills' / dep['name']
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'SKILL.md').write_text(f"---\nname: {dep['name']}\ndescription: Fixture\n---\n", encoding='utf-8')
        module.collect(no_probes=True)
        self.tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'new'}]}

    def run_update(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update', '--json', *args])
        self.assertEqual(err.getvalue(), '')
        return code, json.loads(out.getvalue())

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

    def test_old_lock_with_live_owner_cannot_be_reclaimed(self):
        state = self.home / 'state'
        lock = module.maintenance_lock(state)
        self.assertIsNotNone(lock)
        age = time.time() - 7300
        os.utime(lock, (age, age))
        self.assertIsNone(module.maintenance_lock(state))
        self.assertEqual(json.loads(lock.read_text(encoding='utf-8'))['pid'], os.getpid())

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
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('offline')), mock.patch.object(module, 'run_command'), mock.patch.object(module, 'process_alive', return_value=False):
            code, _ = self.run_update()
        self.assertEqual(code, 0)
        self.assertFalse(guard.exists())
        self.assertFalse(lock.exists())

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


class MissingInstallTests(unittest.TestCase):
    def setUp(self):
        CheckTests.setUp(self)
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


class LaunchTests(unittest.TestCase):
    def test_run_command_resolves_executable(self):
        with mock.patch.object(module.shutil, 'which', return_value='resolved-tool') as which, mock.patch.object(module.subprocess, 'run') as run:
            run.return_value.returncode = 7
            self.assertEqual(module.run_command(['tool', 'arg']), 7)
        which.assert_called_once_with('tool')
        self.assertEqual(run.call_args.args[0], ['resolved-tool', 'arg'])

    @unittest.skipUnless(os.name == 'nt', 'Windows batch launch')
    def test_run_command_finds_cmd_only_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / 'rtb-fake-launch.cmd'
            script.write_text('@echo off\r\nexit /b 17\r\n', encoding='utf-8')
            with mock.patch.dict(os.environ, {'PATH': tmp}):
                self.assertEqual(module.run_command(['rtb-fake-launch']), 17)


class WrapperTests(unittest.TestCase):
    def test_bash_wrapper_through_external_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            link = home / 'rtb-ui-update.sh'
            wrapper = SCRIPT.parent / 'rtb-ui-update.sh'
            try:
                link.symlink_to(wrapper)
            except OSError:
                self.skipTest('file symlinks unavailable')
            env = os.environ.copy()
            env.update(RTB_UI_AUDIT_USER_HOME=str(home), RTB_UI_AUDIT_HOME=str(home / 'state'), RTB_UI_AUDIT_NO_PROBES='1', PI_CODING_AGENT_DIR=str(home / 'pi'))
            result = subprocess.run(['bash', str(link), 'status', '--json', '--dry-run', '--no-probes'], env=env, cwd=home, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('deps', json.loads(result.stdout))
            self.assertFalse((home / 'state').exists())


if __name__ == '__main__':
    unittest.main()
