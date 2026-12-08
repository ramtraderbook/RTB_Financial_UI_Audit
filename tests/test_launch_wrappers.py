from helpers import *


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


