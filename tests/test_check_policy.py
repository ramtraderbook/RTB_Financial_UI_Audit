from helpers import *


class CheckPolicyTests(CheckFixture, unittest.TestCase):
    def invoke(self, command, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = module.main([command, '--json', *args])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_check_only_commands_use_github_without_npx(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'},
                         {'path': 'skills/d', 'type': 'tree', 'sha': 'new'}]}
        for name in ('visualization', 'design-review'):
            folder = self.home / '.agents/skills' / name
            folder.mkdir(parents=True)
            (folder / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: fixture\n---\n', encoding='utf-8')
        for command in ('check', 'update', 'update-all'):
            with self.subTest(command=command), mock.patch.object(module, 'manager_check', REAL_MANAGER_CHECK), mock.patch.object(module.shutil, 'which', return_value='fake-npx'), mock.patch.object(module.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run, mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
                code, out, err = self.invoke(command, '--policy', 'check-only')
                self.assertEqual((code, err), (0, ''))
                data = json.loads(out)
                self.assertTrue(data['deps'])
                self.assertTrue(all(dep['check_method'] == 'github' for dep in data['deps']))
                deps = {dep['name']: dep for dep in data['deps']}
                self.assertIn('visualization', deps)
                self.assertIn('design-review', deps)
                self.assertEqual(deps['visualization']['update_status'], 'up_to_date')
                self.assertEqual(deps['design-review']['update_status'], 'update_available')
                self.assertEqual(data['strategy'], 'github')
                fetch.assert_called_once_with('owner/repo')
                run.assert_not_called()
        self.assertFalse((self.home / 'state').exists())

    def test_check_only_does_not_reuse_manager_cache(self):
        manager = subprocess.CompletedProcess([], 0, 'Checking skills from source: owner/repo\n↑ visualization has an update\n', '')
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'},
                         {'path': 'skills/d', 'type': 'tree', 'sha': 'new'}]}
        with mock.patch.object(module, 'manager_check', REAL_MANAGER_CHECK), mock.patch.object(module.shutil, 'which', return_value='fake-npx'), mock.patch.object(module.subprocess, 'run', return_value=manager) as run, mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
            code, out, err = self.invoke('check', '--save-cache')
            self.assertEqual((code, err), (0, ''))
            cached = json.loads(out)
            self.assertEqual(cached['strategy'], 'manager')
            self.assertEqual(next(d for d in cached['deps'] if d['name'] == 'visualization')['update_status'], 'update_available')
            self.assertEqual(next(d for d in cached['deps'] if d['name'] == 'visualization')['check_method'], 'manager')
            run.assert_called_once()
            fetch.assert_not_called()
            run.reset_mock()
            code, out, err = self.invoke('check', '--policy', 'check-only', '--max-age', '10')
            self.assertEqual((code, err), (0, ''))
            data = json.loads(out)
            self.assertFalse(data['reused'])
            self.assertEqual(data['strategy'], 'github')
            self.assertIsNone(data['manager_exit_code'])
            deps = {dep['name']: dep for dep in data['deps']}
            self.assertEqual((deps['visualization']['check_method'], deps['visualization']['update_status']), ('github', 'up_to_date'))
            self.assertEqual((deps['design-review']['check_method'], deps['design-review']['update_status']), ('github', 'update_available'))
            self.assertTrue(all(dep['check_method'] != 'manager' for dep in data['deps']))
            fetch.assert_called_once_with('owner/repo')
            run.assert_not_called()

    def test_default_check_tries_manager_first(self):
        result = subprocess.CompletedProcess([], 0, 'Checking skills from source: owner/repo\n↑ visualization has an update\n', '')
        with mock.patch.object(module, 'manager_check', REAL_MANAGER_CHECK), mock.patch.object(module.shutil, 'which', return_value='fake-npx'), mock.patch.object(module.subprocess, 'run', return_value=result) as run, mock.patch.object(module, 'fetch_tree') as fetch:
            code, out, err = self.invoke('check')
        self.assertEqual((code, err), (0, ''))
        dep = next(d for d in json.loads(out)['deps'] if d['name'] == 'visualization')
        self.assertEqual((dep['check_method'], dep['update_status']), ('manager', 'update_available'))
        self.assertEqual(run.call_args.args[0], ['fake-npx', 'skills@latest', 'check', '-g'])
        fetch.assert_not_called()

    def test_invalid_policy_is_rejected(self):
        code, out, err = self.invoke('check', '--policy', 'unsafe')
        self.assertEqual(code, 2)
        self.assertEqual(out, '')
        self.assertIn("invalid choice: 'unsafe'", err)
        self.assertFalse((self.home / 'state').exists())
