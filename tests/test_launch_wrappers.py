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
    @unittest.skipUnless(shutil.which('bash'), 'bash unavailable')
    def test_generated_shim_executes_apostrophe_target(self):
        from rtb_ui import install
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "owner's checkout" / 'launcher.sh'
            target.parent.mkdir()
            target.write_text('printf "<%s>\\n" "$@"\nexit 23\n', encoding='utf-8')
            target.chmod(0o644)
            shim = Path(tmp) / 'shim'
            shim.write_text(install.shell_shim(target), encoding='utf-8')
            result = subprocess.run([shutil.which('bash'), str(shim), 'hello world', 'second' ], capture_output=True, text=True)
            self.assertEqual(result.returncode, 23, result.stderr)
            self.assertEqual(result.stdout, "<hello world>\n<second>\n")
            self.assertEqual(result.stderr.replace('bash.exe: warning: could not find /tmp, please create!\n', ''), '')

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


