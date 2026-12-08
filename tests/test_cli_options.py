import contextlib
import importlib.util
import io
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / 'rtb-financial-ui-audit/scripts/rtb_ui_update.py'
spec = importlib.util.spec_from_file_location('cli_options', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CliOptionsTests(unittest.TestCase):
    def test_unsupported_options_are_rejected_before_dispatch(self):
        cases = [
            ('install', '--policy', 'check-only'),
            ('uninstall', '--policy', 'check-only'),
            ('check', '--project', '.'),
            ('update-all', '--max-age', '10'),
            ('status', '--policy', 'auto-safe'),
            ('doctor', '--max-age', '10'),
            ('rollback', '--project', '.'),
            ('install', '--offline'),
        ]
        for command, *option in cases:
            for args in ([command, *option], [*option, command]):
                with self.subTest(args=args):
                    output, error = io.StringIO(), io.StringIO()
                    with mock.patch.object(module, 'install_skill', side_effect=AssertionError('dispatch')), mock.patch.object(module, 'check_updates', side_effect=AssertionError('dispatch')), mock.patch.object(module, 'update_all', side_effect=AssertionError('dispatch')), mock.patch.object(module, 'collect', side_effect=AssertionError('dispatch')), mock.patch.object(module, 'rollback_dependency', side_effect=AssertionError('dispatch')), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                        with self.assertRaises(SystemExit) as result:
                            module.main(args)
                    self.assertEqual(result.exception.code, 2)
                    self.assertEqual(output.getvalue(), '')
                    self.assertIn('not supported', error.getvalue())

    def test_help_matches_command_validation(self):
        options = {
            '--json': [], '--dry-run': [], '--offline': [], '--project': ['.'],
            '--no-probes': [], '--max-age': ['1'], '--policy': ['auto-safe'],
            '--save-cache': [], '--force': [], '--agent-dir': ['.'],
            '--bin-dir': ['.'], '--to': ['timestamp'],
        }
        accepted = {
            'status': {'--json', '--dry-run', '--offline', '--project', '--no-probes'},
            'doctor': {'--json', '--dry-run', '--offline', '--project', '--no-probes'},
            'check': {'--json', '--dry-run', '--offline', '--max-age', '--save-cache', '--policy'},
            'update': {'--json', '--dry-run', '--offline', '--max-age', '--policy'},
            'update-all': {'--json', '--dry-run', '--offline', '--policy', '--force'},
            'install': {'--json', '--dry-run', '--agent-dir', '--bin-dir', '--force'},
            'uninstall': {'--json', '--dry-run', '--agent-dir', '--bin-dir'},
            'rollback': {'--json', '--dry-run', '--to'},
        }
        for command, expected in accepted.items():
            output, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                with self.assertRaises(SystemExit) as result:
                    module.main([command, '--help'])
            self.assertEqual(result.exception.code, 0)
            self.assertEqual(error.getvalue(), '')
            shown = set(re.findall(r'--[a-z][a-z-]+', output.getvalue())) - {'--help'}
            self.assertEqual(shown, expected, command)
            for option, value in options.items():
                with self.subTest(command=command, option=option):
                    args = [command, *(["example"] if command == 'rollback' and option == '--to' else []), option, *value]
                    output, error = io.StringIO(), io.StringIO()
                    with mock.patch.object(module, 'install_skill', side_effect=RuntimeError('dispatch')), mock.patch.object(module, 'check_updates', side_effect=RuntimeError('dispatch')), mock.patch.object(module, 'update_dependencies', side_effect=RuntimeError('dispatch')), mock.patch.object(module, 'update_all', side_effect=RuntimeError('dispatch')), mock.patch.object(module, 'collect', side_effect=RuntimeError('dispatch')), mock.patch.object(module, 'rollback_dependency', side_effect=RuntimeError('dispatch')), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                        if option in expected:
                            with self.assertRaisesRegex(RuntimeError, 'dispatch'):
                                module.main(args)
                            self.assertEqual(error.getvalue(), '')
                        else:
                            with self.assertRaises(SystemExit) as result:
                                module.main(args)
                            self.assertEqual(result.exception.code, 2)
                            self.assertEqual(output.getvalue(), '')
                            self.assertTrue(error.getvalue())

    def test_install_force_help_describes_shim_backup(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as result:
            module.main(['install', '--help'])
        self.assertEqual(result.exception.code, 0)
        help_text = ' '.join(output.getvalue().split())
        self.assertIn('backs up and replaces foreign regular shim files', help_text)
        self.assertIn('never replaces discovery directories or real skill folders', help_text)

    def test_supported_status_option_still_works(self):
        with tempfile.TemporaryDirectory() as directory:
            env = os.environ.copy()
            env.update(RTB_UI_AUDIT_USER_HOME=directory, RTB_UI_AUDIT_HOME=str(Path(directory) / 'state'), RTB_UI_AUDIT_NO_PROBES='1')
            result = subprocess.run([sys.executable, str(SCRIPT), 'status', '--json', '--dry-run', '--project', directory], cwd=directory, env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, '')
            self.assertIn('"project_root"', result.stdout)


if __name__ == '__main__':
    unittest.main()
