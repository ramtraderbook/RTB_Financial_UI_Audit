import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / 'rtb-financial-ui-audit/scripts/rtb_ui_update.py'
spec = importlib.util.spec_from_file_location('install_module', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        patch = mock.patch.dict(os.environ, {'RTB_UI_AUDIT_USER_HOME': str(self.home), 'RTB_UI_AUDIT_HOME': str(self.home / 'state'), 'PATH': ''})
        patch.start()
        self.addCleanup(patch.stop)

    def run_cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = module.main([*args, '--json'])
        return code, json.loads(output.getvalue())

    def test_install_idempotent_uninstall(self):
        code, result = self.run_cli('install')
        self.assertEqual(code, 0)
        links = [self.home / '.agents/skills/rtb-financial-ui-audit', self.home / '.claude/skills/rtb-financial-ui-audit']
        for path in links:
            self.assertEqual(path.resolve(), SCRIPT.parent.parent)
        shim = self.home / 'bin/rtb-ui-update'
        self.assertIn('rtb-ui-update.sh', shim.read_text())
        paths = links + [shim] + ([self.home / 'bin/rtb-ui-update.cmd'] if os.name == 'nt' else [])
        times = [p.lstat().st_mtime_ns for p in paths]
        code, result = self.run_cli('install')
        self.assertEqual(code, 0)
        self.assertTrue(all(x['status'] == 'unchanged' for x in result['actions']))
        self.assertEqual(times, [p.lstat().st_mtime_ns for p in paths])
        code, result = self.run_cli('uninstall')
        self.assertEqual(code, 0)
        self.assertTrue(all(not p.exists() for p in paths))

    def test_conflict_force_and_dry_run(self):
        link = self.home / '.agents/skills/rtb-financial-ui-audit'
        link.mkdir(parents=True)
        code, result = self.run_cli('install', '--force')
        self.assertEqual(code, 1)
        self.assertTrue(link.is_dir())
        self.assertTrue(any(x['status'] == 'conflict' for x in result['actions']))

    def test_foreign_link_and_uninstall(self):
        other = self.home / 'other'
        other.mkdir()
        link = self.home / '.agents/skills/rtb-financial-ui-audit'
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(other, target_is_directory=True)
        except OSError:
            self.skipTest('directory symlink unavailable')
        self.assertEqual(self.run_cli('uninstall')[0], 0)
        self.assertEqual(link.resolve(), other.resolve())
        self.assertEqual(self.run_cli('install', '--force')[0], 0)
        self.assertEqual(link.resolve(), SCRIPT.parent.parent)

    def test_junction_accepts_shell_metacharacters_without_subprocess(self):
        path = self.home / 'link (x86)&%'
        target = self.home / 'target (x86)&%'
        api = mock.Mock()
        with mock.patch('rtb_ui.install.os.symlink', side_effect=OSError), \
             mock.patch('rtb_ui.install.os.name', 'nt'), \
             mock.patch.dict('sys.modules', {'_winapi': api}), \
             mock.patch('rtb_ui.install.subprocess.run') as run:
            module.create_discovery_link(path, target)
        api.CreateJunction.assert_called_once_with(str(target), str(path))
        run.assert_not_called()

    def test_missing_junction_api_fails_without_subprocess(self):
        path = self.home / 'link'
        target = self.home / 'target'
        with mock.patch('rtb_ui.install.os.symlink', side_effect=OSError), \
             mock.patch('rtb_ui.install.os.name', 'nt'), \
             mock.patch.dict('sys.modules', {'_winapi': None}), \
             mock.patch('rtb_ui.install.subprocess.run') as run:
            with self.assertRaisesRegex(OSError, 'junction.*unavailable'):
                module.create_discovery_link(path, target)
        run.assert_not_called()
        self.assertFalse(path.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions only')
    def test_real_junction_with_metacharacters(self):
        from rtb_ui import install
        target = self.home / 'target (x86)&%'
        target.mkdir()
        path = self.home / 'link (x86)&%'
        with mock.patch('rtb_ui.install.os.symlink', side_effect=OSError):
            install.create_discovery_link(path, target)
        self.assertEqual(path.resolve(), target.resolve())
        self.assertTrue(install.is_junction(path))

    def test_dry_run(self):
        code, result = self.run_cli('install', '--dry-run')
        self.assertEqual(code, 0)
        self.assertFalse(list(self.home.iterdir()))
        self.assertTrue(all(x['status'] == 'planned' for x in result['actions']))

    def test_owned_shims_update_and_uninstall(self):
        bindir = self.home / 'bin'
        bindir.mkdir()
        target = SCRIPT.parent / 'rtb-ui-update.sh'
        if os.name == 'nt':
            target_text = '/' + target.drive[0].lower() + target.as_posix()[2:]
        else:
            target_text = str(target)
        shim = bindir / 'rtb-ui-update'
        shim.write_text(f'#!/bin/bash\nexec bash "{target_text}" "$@"\n')
        if os.name == 'nt':
            cmd = bindir / 'rtb-ui-update.cmd'
            cmd.write_bytes(f'call "{SCRIPT.parent / "rtb-ui-update.cmd"}" %*\r\n'.encode())
        code, result = self.run_cli('install')
        self.assertEqual(code, 0)
        self.assertEqual(next(a['status'] for a in result['actions'] if a['path'] == str(shim)), 'updated')
        if os.name == 'nt':
            self.assertEqual(next(a['status'] for a in result['actions'] if a['path'] == str(cmd)), 'updated')
        self.assertEqual(self.run_cli('uninstall')[0], 0)
        self.assertFalse(shim.exists())

    def test_foreign_shim_force_backup(self):
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        shim.write_bytes(b'foreign\n')
        code, result = self.run_cli('install')
        self.assertEqual(code, 1)
        self.assertEqual(shim.read_bytes(), b'foreign\n')
        self.assertTrue(any(a['status'] == 'conflict' and a['path'] == str(shim) for a in result['actions']))
        code, result = self.run_cli('install', '--force')
        self.assertEqual(code, 0)
        self.assertEqual(next(a['status'] for a in result['actions'] if a['path'] == str(shim)), 'updated')
        backups = list((self.home / 'state/backups/shims').glob('*/rtb-ui-update'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b'foreign\n')

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions only')
    def test_junction_to_canonical_is_unchanged(self):
        link = self.home / '.agents/skills/rtb-financial-ui-audit'
        link.parent.mkdir(parents=True)
        import subprocess
        result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(SCRIPT.parent.parent)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with mock.patch.object(os.path, 'isjunction', None, create=True):
            code, result = self.run_cli('install')
            self.assertEqual(code, 0)
            self.assertEqual(next(a['status'] for a in result['actions'] if a['path'] == str(link)), 'unchanged')
            self.assertEqual(self.run_cli('uninstall')[0], 0)
            self.assertFalse(link.exists())

    def test_foreign_content_mentioning_target_is_not_owned(self):
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'# user wrapper mentions {SCRIPT.parent / "rtb-ui-update.sh"}\n'.encode()
        shim.write_bytes(original)
        self.assertEqual(self.run_cli('uninstall')[0], 0)
        self.assertEqual(shim.read_bytes(), original)
        self.assertEqual(self.run_cli('install')[0], 1)
        self.assertEqual(shim.read_bytes(), original)
        self.assertEqual(self.run_cli('install', '--force')[0], 0)
        self.assertEqual(next((self.home / 'state/backups/shims').glob('*/rtb-ui-update')).read_bytes(), original)

    def test_generated_shim_runs_bash_and_survives_apostrophe(self):
        from rtb_ui import install
        target = self.home / "owner's checkout" / 'rtb-ui-update.sh'
        content = install.shell_shim(target).encode()
        self.assertTrue(install.shim_owned(content, target))
        self.assertEqual(self.run_cli('install')[0], 0)
        self.assertIn('exec bash ', (self.home / 'bin/rtb-ui-update').read_text())

    def test_update_does_not_modify_hardlinked_file(self):
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        other = self.home / 'other'
        os.link(shim, other)
        self.assertEqual(self.run_cli('install')[0], 0)
        self.assertEqual(other.read_bytes(), original)

    def prepare_cmd_shim(self):
        if os.name == 'nt':
            target = SCRIPT.parent / 'rtb-ui-update.cmd'
            (self.home / 'bin/rtb-ui-update.cmd').write_bytes(
                f'@echo off\r\nREM rtb-ui-update shim (generated)\r\ncall "{target}" %*\r\n'.encode())

    def test_permission_failure_leaves_launcher_unchanged(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        self.prepare_cmd_shim()
        before = {p.name for p in shim.parent.iterdir()}
        for method in ('NamedTemporaryFile', 'replace'):
            with self.subTest(method=method):
                shim.write_bytes(original)
                target = install.tempfile if method == 'NamedTemporaryFile' else install.os
                with mock.patch.object(target, method, side_effect=PermissionError('denied')):
                    code, result = self.run_cli('install')
                self.assertNotEqual(code, 0, result)
                self.assertEqual(shim.read_bytes(), original)
                self.assertEqual({p.name for p in shim.parent.iterdir()}, before)
                self.assertIn('could not', result['message'].lower())
                self.assertIn('directory permissions' if method == 'NamedTemporaryFile' else 'destination permissions', result['message'].lower())
                self.assertIn('left unchanged', result['message'].lower())
                self.assertIn('--bin-dir', result['message'])
                self.assertIn('permissions', result['message'].lower())

    def test_permission_failure_without_existing_launcher(self):
        from rtb_ui import install
        for method in ('NamedTemporaryFile', 'replace'):
            with self.subTest(method=method):
                target = install.tempfile if method == 'NamedTemporaryFile' else install.os
                with mock.patch.object(target, method, side_effect=PermissionError('denied')):
                    code, result = self.run_cli('install')
                self.assertEqual(code, 1)
                self.assertIn('No launcher existed', result['message'])
                self.assertIn('directory permissions' if method == 'NamedTemporaryFile' else 'destination permissions', result['message'])
                self.assertNotIn('left unchanged', result['message'])
                self.assertEqual(list((self.home / 'bin').iterdir()), [])

    def test_pending_journal_reports_and_refuses_install(self):
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        shim.write_bytes(b'partial')
        backup = self.home / 'state/backups/shims/old/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b'original')
        marker = self.home / 'state/shim-recovery.json'
        marker.write_text(json.dumps({'shim': str(shim), 'backup': str(backup)}))
        before = marker.read_bytes()
        for command in ('status', 'doctor', 'install'):
            code, result = self.run_cli(command, *(['--force'] if command == 'install' else ['--dry-run']))
            self.assertEqual(code, 0 if command == 'status' else 1)
            message = str(result).lower().replace('\\\\', '\\')
            for item in (str(shim).lower(), str(backup).lower(), str(marker).lower(), 'verify', 'copy', 'delete'):
                self.assertIn(item, message)
            self.assertEqual(shim.read_bytes(), b'partial')
            self.assertEqual(backup.read_bytes(), b'original')
            self.assertEqual(marker.read_bytes(), before)
        self.assertTrue((self.home / '.agents/skills/rtb-financial-ui-audit').exists())

    def test_unparseable_journal_is_reported(self):
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        marker.write_text('{')
        for command in ('status', 'doctor', 'install'):
            code, result = self.run_cli(command)
            self.assertEqual(code, 0 if command == 'status' else 1)
            self.assertIn(str(marker).lower(), str(result).lower().replace('\\\\', '\\'))
            self.assertIn('unparseable', str(result).lower())
        self.assertEqual(marker.read_text(), '{')
        self.assertFalse((self.home / 'bin/rtb-ui-update').exists())

    def test_pending_journal_blocks_direct_destination_even_with_force_and_dry_run(self):
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        shim.write_bytes(b'partial')
        backup = self.home / 'state/backups/shims/old/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b'original')
        marker = self.home / 'state/shim-recovery.json'
        marker.write_text(json.dumps({'shim': str(shim), 'backup': str(backup)}))
        before = marker.read_bytes()
        for args in ((), ('--force',), ('--dry-run',), ('--force', '--dry-run')):
            with self.subTest(args=args):
                code, result = self.run_cli('install', *args)
                self.assertEqual(code, 1)
                self.assertIn(str(marker).lower(), str(result).lower().replace('\\\\', '\\'))
                self.assertEqual(shim.read_bytes(), b'partial')
                self.assertEqual(backup.read_bytes(), b'original')
                self.assertEqual(marker.read_bytes(), before)

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions only')
    def test_pending_journal_blocks_real_junction_alias(self):
        import _winapi
        bindir = self.home / 'bin'
        bindir.mkdir()
        shim = bindir / 'rtb-ui-update'
        shim.write_bytes(b'partial')
        alias = self.home / 'alias'
        _winapi.CreateJunction(str(bindir), str(alias))
        self.addCleanup(os.rmdir, alias)
        backup = self.home / 'state/backups/shims/old/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b'original')
        marker = self.home / 'state/shim-recovery.json'
        marker.write_text(json.dumps({'shim': str(shim), 'backup': str(backup)}))
        before = marker.read_bytes()
        for args in ((), ('--force',), ('--dry-run',), ('--force', '--dry-run')):
            with self.subTest(args=args):
                code, result = self.run_cli('install', '--bin-dir', str(alias), *args)
                self.assertEqual(code, 1)
                self.assertTrue(any(a['path'] == str(alias / shim.name) and a['status'] == 'failed' for a in result['actions']))
                self.assertEqual(shim.read_bytes(), b'partial')
                self.assertEqual(backup.read_bytes(), b'original')
                self.assertEqual(marker.read_bytes(), before)

    def test_bad_journal_allows_missing_explicit_unrelated_launcher_only(self):
        from rtb_ui import install
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        marker.write_bytes(b'{')
        bindir = self.home / 'alternate'
        bindir.mkdir()
        existing = bindir / ('rtb-ui-update.cmd' if os.name == 'nt' else 'rtb-ui-update')
        existing.write_bytes(b'potentially affected')
        original_read = Path.read_text
        for unreadable in (False, True):
            def read_text(path, *args, **kwargs):
                if unreadable and path == marker:
                    raise PermissionError('denied')
                return original_read(path, *args, **kwargs)
            with self.subTest(unreadable=unreadable), mock.patch.object(Path, 'read_text', read_text):
                code, result = self.run_cli('install', '--bin-dir', str(bindir), '--force')
                self.assertEqual(code, 1)
                self.assertIn('unparseable or unreadable', str(result).lower())
                self.assertEqual(existing.read_bytes(), b'potentially affected')
                self.assertEqual(marker.read_bytes(), b'{')
                if os.name == 'nt':
                    self.assertTrue((bindir / 'rtb-ui-update').is_file())
        missing = self.home / 'other'
        code, result = self.run_cli('install', '--bin-dir', str(missing))
        self.assertEqual(code, 0)
        self.assertIn('unparseable or unreadable', str(result).lower())
        self.assertTrue((missing / 'rtb-ui-update').is_file())
        if os.name == 'nt':
            self.assertTrue((missing / 'rtb-ui-update.cmd').is_file())
        self.assertEqual(marker.read_bytes(), b'{')

    def test_journal_probe_permission_errors_fail_closed(self):
        marker = self.home / 'state/shim-recovery.json'; marker.parent.mkdir()
        protected, backup = self.home / 'protected/rtb-ui-update', self.home / 'backup'; backup.write_bytes(b'backup')
        destination = self.home / 'alternate/rtb-ui-update'; destination.parent.mkdir(); destination.write_bytes(b'existing')
        original = Path.lstat
        for bad, journal in ((destination, b'{'), (protected, json.dumps({'shim': str(protected), 'backup': str(backup)}).encode())):
            marker.write_bytes(journal)
            def probe(path, *args, **kwargs):
                if path == bad: raise PermissionError('denied')
                return original(path, *args, **kwargs)
            with self.subTest(path=bad), mock.patch.object(Path, 'lstat', probe):
                code, result = self.run_cli('install', '--bin-dir', str(destination.parent), '--force')
                self.assertEqual(code, 1)
                self.assertTrue(any(a['path'] == str(destination) and 'journal' in a.get('reason', '').lower() for a in result['actions']))
                self.assertEqual((destination.read_bytes(), backup.read_bytes(), marker.read_bytes()), (b'existing', b'backup', journal))

    def test_missing_alternate_does_not_probe_inaccessible_recorded_shim(self):
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        protected = self.home / 'protected/rtb-ui-update'
        backup = self.home / 'backup'
        backup.write_bytes(b'backup')
        marker.write_text(json.dumps({'shim': str(protected), 'backup': str(backup)}))
        before = marker.read_bytes()
        original = Path.lstat
        def probe(path, *args, **kwargs):
            if path == protected:
                raise PermissionError('recorded shim inaccessible')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'lstat', probe):
            code, result = self.run_cli('install', '--bin-dir', str(self.home / 'alternate'))
        self.assertEqual(code, 0, result)
        self.assertTrue((self.home / 'alternate/rtb-ui-update').is_file())
        self.assertEqual((marker.read_bytes(), backup.read_bytes()), (before, b'backup'))
        self.assertIn('recovery journal', result['message'].lower())

    def test_dangling_recorded_link_does_not_block_unrelated_existing_launcher(self):
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        protected = self.home / 'protected'
        try:
            protected.symlink_to(self.home / 'missing-target')
        except OSError:
            self.skipTest('file symlinks unavailable')
        backup = self.home / 'backup'
        backup.write_bytes(b'backup')
        marker.write_text(json.dumps({'shim': str(protected), 'backup': str(backup)}))
        before = marker.read_bytes()
        destination = self.home / 'alternate/rtb-ui-update'
        destination.parent.mkdir()
        destination.write_bytes(b'foreign')
        code, result = self.run_cli('install', '--bin-dir', str(destination.parent), '--force')
        self.assertEqual(code, 0, result)
        self.assertNotEqual(destination.read_bytes(), b'foreign')
        self.assertEqual(next((self.home / 'state/backups/shims').glob('*/rtb-ui-update')).read_bytes(), b'foreign')
        self.assertTrue(protected.is_symlink())
        self.assertEqual((marker.read_bytes(), backup.read_bytes()), (before, b'backup'))

    def test_pending_dangling_link_protects_missing_target(self):
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        destination = self.home / 'alternate/rtb-ui-update'
        destination.parent.mkdir()
        protected = self.home / 'protected'
        try:
            protected.symlink_to(destination)
        except OSError:
            self.skipTest('file symlinks unavailable')
        backup = self.home / 'backup'
        backup.write_bytes(b'backup')
        marker.write_text(json.dumps({'shim': str(protected), 'backup': str(backup)}))
        before = marker.read_bytes()
        for args in ((), ('--force',)):
            with self.subTest(args=args):
                code, result = self.run_cli('install', '--bin-dir', str(destination.parent), *args)
                self.assertEqual(code, 1, result)
                self.assertTrue(any(a['path'] == str(destination) and 'journal' in a.get('reason', '').lower() for a in result['actions']))
                self.assertFalse(destination.exists())
                self.assertTrue(protected.is_symlink())
                self.assertEqual((backup.read_bytes(), marker.read_bytes()), (b'backup', before))

    def test_pending_missing_shim_blocks_dangling_launcher_alias(self):
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        protected = self.home / 'missing-shim'
        destination = self.home / 'alternate/rtb-ui-update'
        destination.parent.mkdir()
        try:
            destination.symlink_to(protected)
        except OSError:
            self.skipTest('file symlinks unavailable')
        backup = self.home / 'backup'
        backup.write_bytes(b'backup')
        marker.write_text(json.dumps({'shim': str(protected), 'backup': str(backup)}))
        before = marker.read_bytes()
        for command, args in (('install', ()), ('install', ('--force',)), ('uninstall', ())):
            with self.subTest(command=command, args=args):
                code, result = self.run_cli(command, '--bin-dir', str(destination.parent), *args)
                self.assertEqual(code, 1, result)
                self.assertTrue(any(a['path'] == str(destination) and 'journal' in a.get('reason', '').lower() for a in result['actions']))
                self.assertTrue(destination.is_symlink())
                self.assertFalse(protected.exists())
                self.assertEqual((backup.read_bytes(), marker.read_bytes()), (b'backup', before))

    def test_pending_journal_blocks_hardlink_alias(self):
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        protected = self.home / 'protected'
        protected.write_bytes(b'protected')
        backup = self.home / 'backup'
        backup.write_bytes(b'backup')
        marker.write_text(json.dumps({'shim': str(protected), 'backup': str(backup)}))
        before = marker.read_bytes()
        destination = self.home / 'alternate/rtb-ui-update'
        destination.parent.mkdir()
        os.link(protected, destination)
        code, result = self.run_cli('install', '--bin-dir', str(destination.parent), '--force')
        self.assertEqual(code, 1, result)
        self.assertTrue(any(a['path'] == str(destination) and 'journal' in a.get('reason', '').lower() for a in result['actions']))
        self.assertEqual((destination.read_bytes(), protected.read_bytes(), backup.read_bytes(), marker.read_bytes()), (b'protected', b'protected', b'backup', before))

    def test_write_error_after_recovery_guard_reports_filesystem_error(self):
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir()
        protected = self.home / 'protected'
        protected.write_bytes(b'protected')
        backup = self.home / 'backup'
        backup.write_bytes(b'backup')
        marker.write_text(json.dumps({'shim': str(protected), 'backup': str(backup)}))
        before = marker.read_bytes()
        destination = self.home / 'alternate/rtb-ui-update'
        with mock.patch('rtb_ui.install.os.replace', side_effect=OSError('injected write failure')):
            code, result = self.run_cli('install', '--bin-dir', str(destination.parent))
        self.assertEqual(code, 1)
        self.assertTrue(any(a['path'] == str(destination) and a.get('reason') == 'injected write failure' for a in result['actions']))
        self.assertFalse(destination.exists())
        self.assertEqual((protected.read_bytes(), backup.read_bytes(), marker.read_bytes()), (b'protected', b'backup', before))

    def test_default_refresh_callable(self):
        from rtb_ui import install
        with mock.patch.object(install.shutil, 'which', return_value='gentle-ai'), mock.patch.object(install.subprocess, 'run') as run:
            run.return_value.returncode = 0
            code, result = install.install_skill()
        self.assertEqual(code, 0)
        self.assertEqual(result['registry_refresh'], 'ok')

    def test_refresh(self):
        with mock.patch.object(module.shutil, 'which', return_value='gentle-ai'), mock.patch.object(module, 'run_command', return_value=0) as runner:
            code, result = self.run_cli('install')
        self.assertEqual(code, 0)
        runner.assert_called_once_with(['gentle-ai', 'skill-registry', 'refresh'])
        self.assertEqual(result['registry_refresh'], 'ok')
