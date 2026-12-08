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
                         {'path': 'skills/d', 'type': 'tree', 'sha': 'old'}]}
        for command in ('check', 'update', 'update-all'):
            with self.subTest(command=command), mock.patch.object(module, 'manager_check', REAL_MANAGER_CHECK), mock.patch.object(module.shutil, 'which', return_value='fake-npx'), mock.patch.object(module.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run, mock.patch.object(module, 'fetch_tree', return_value=tree) as fetch:
                code, out, err = self.invoke(command, '--policy', 'check-only')
                self.assertEqual((code, err), (0, ''))
                data = json.loads(out)
                self.assertTrue(all(dep['check_method'] == 'github' for dep in data['deps']))
                self.assertEqual(data['strategy'], 'github')
                fetch.assert_called_once_with('owner/repo')
                run.assert_not_called()
        self.assertFalse((self.home / 'state').exists())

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
