from helpers import *


class DryRunMessageTests(UpdateFixture, unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(list(args))
        self.assertEqual(err.getvalue(), '')
        return code, out.getvalue()

    def run_json(self, *args):
        code, output = self.run_cli(*args)
        return code, json.loads(output)

    def test_update_dry_run_text_reports_dry_run(self):
        before_state = (self.home / 'state/state.json').read_bytes()
        before_skill = (self.skill / 'SKILL.md').read_bytes()
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', create=True) as runner:
            code, output = self.run_cli('update', '--dry-run')
        lines = output.splitlines()
        self.assertEqual(code, 0)
        self.assertEqual(lines[0], 'Dry run: no changes made.')
        self.assertNotIn('Update completed.', output)
        self.assertIn('planned:', output)
        runner.assert_not_called()
        self.assertEqual((self.home / 'state/state.json').read_bytes(), before_state)
        self.assertEqual((self.skill / 'SKILL.md').read_bytes(), before_skill)
        self.assertFalse((self.home / 'state/lock').exists())

    def test_update_dry_run_json_message_keeps_keys(self):
        with mock.patch.object(module, 'fetch_tree', return_value=self.tree), mock.patch.object(module, 'run_command', create=True) as runner:
            code, data = self.run_json('update', '--json', '--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(set(data), {'deps', 'offline', 'message', 'registry_refresh'})
        self.assertEqual(data['message'], 'Dry run: no changes made.')
        self.assertEqual((data['offline'], data['registry_refresh']), (False, 'not needed'))
        self.assertEqual(next(d for d in data['deps'] if d['name'] == 'design-review')['status'], 'planned')
        runner.assert_not_called()

    def test_update_dry_run_offline_message_keeps_offline_notice(self):
        with mock.patch.object(module, 'fetch_tree', side_effect=OSError('offline')), mock.patch.object(module, 'run_command', create=True) as runner:
            code, data = self.run_json('update', '--json', '--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(data['message'], 'Dry run: no changes made. Offline: upstream updates could not be fully checked; unknown updates were skipped.')
        self.assertEqual(data['offline'], True)
        runner.assert_not_called()

    def test_update_without_dry_run_keeps_completion_message(self):
        checked = {'deps': [{'name': 'design-review', 'update_status': 'update_available'}], 'offline': False}
        def runner(command):
            (self.skill / 'SKILL.md').write_text(self.original + 'Updated\n', encoding='utf-8')
            return 0
        with mock.patch.object(module, 'check_updates', return_value=checked), mock.patch.object(module, 'run_command', side_effect=runner), mock.patch.object(module.shutil, 'which', return_value=None):
            code, data = self.run_update()
        self.assertEqual(code, 0)
        self.assertEqual(data['message'], 'Update completed. Pi/Gentle Shell sessions need /reload or restart and /skill-registry:refresh.')
        self.assertEqual(data['registry_refresh'], 'unavailable')

    def test_update_without_dry_run_nothing_planned_keeps_completion_message(self):
        checked = {'deps': [{'name': 'design-review', 'update_status': 'up_to_date'}], 'offline': False}
        with mock.patch.object(module, 'check_updates', return_value=checked), mock.patch.object(module, 'run_command', create=True) as runner:
            code, data = self.run_json('update', '--json')
        self.assertEqual((code, data['message'], data['registry_refresh']), (0, 'Update completed.', 'not needed'))
        runner.assert_not_called()

    def test_update_all_dry_run_does_not_claim_completion(self):
        with mock.patch.object(module, 'run_command', create=True) as runner:
            code, data = self.run_json('update-all', '--json', '--dry-run')
            text_code, output = self.run_cli('update-all', '--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(data['status'], 'planned')
        self.assertEqual(data['message'], 'Global update planned.')
        self.assertNotIn('completed', data['message'].lower())
        self.assertEqual(text_code, 0)
        self.assertEqual(output.splitlines()[0], 'Global update planned.')
        self.assertNotIn('Global update completed.', output)
        runner.assert_not_called()
