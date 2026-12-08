import contextlib
import hashlib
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

    def test_interrupted_shim_recovery_is_diagnosed_and_restored(self):
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        from rtb_ui import install
        new = install.shell_shim(SCRIPT.parent / 'rtb-ui-update.sh').encode()
        partial = new[:10] + original[10:]
        shim.write_bytes(partial)
        backup = self.home / 'state/backups/shims/fixture/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(original)
        marker = self.home / 'state/shim-recovery.json'
        info = shim.stat()
        marker.write_text(json.dumps({'shim': str(shim), 'backup': str(backup), 'st_dev': info.st_dev, 'st_ino': info.st_ino,
                                      'original_sha256': hashlib.sha256(original).hexdigest(), 'original_length': len(original),
                                      'new_sha256': hashlib.sha256(new).hexdigest(), 'new_length': len(new)}), encoding='utf-8')
        self.prepare_cmd_shim()
        code, result = self.run_cli('doctor', '--dry-run')
        self.assertEqual(code, 1)
        self.assertTrue(any('shim' in issue.lower() and 'recovery' in issue.lower() for issue in result['diagnostics']))
        self.assertEqual(shim.read_bytes(), partial)
        code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertFalse(marker.exists())
        self.assertTrue(any(a['path'] == str(shim) and a['status'] == 'restored' for a in result['actions']))

    def test_same_inode_custom_content_and_real_partial_recovery(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        new = install.shell_shim(SCRIPT.parent / 'rtb-ui-update.sh').encode()
        shim.write_bytes(original)
        backup = self.home / 'state/backups/shims/fixture/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(original)
        info = shim.stat()
        marker = self.home / 'state/shim-recovery.json'
        journal = {'shim': str(shim), 'backup': str(backup), 'st_dev': info.st_dev, 'st_ino': info.st_ino,
                   'original_sha256': hashlib.sha256(original).hexdigest(), 'original_length': len(original),
                   'new_sha256': hashlib.sha256(new).hexdigest(), 'new_length': len(new)}
        marker.write_text(json.dumps(journal))
        shim.write_bytes(b'custom bytes')
        self.assertEqual(shim.stat().st_ino, info.st_ino)
        code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertEqual(shim.read_bytes(), b'custom bytes')
        self.assertTrue(marker.exists())
        code, result = self.run_cli('install', '--force')
        self.assertEqual(code, 0, result)
        self.assertIn(b'custom bytes', [p.read_bytes() for p in (marker.parent / 'backups/shims').glob('*/rtb-ui-update')])
        shim.write_bytes(original)
        info = shim.stat()
        journal.update(st_dev=info.st_dev, st_ino=info.st_ino)
        marker.write_text(json.dumps(journal))
        shim.write_bytes(new[:10] + original[10:])
        code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertFalse(marker.exists())

    def test_recovery_checks_open_descriptor_bytes(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        new = install.shell_shim(SCRIPT.parent / 'rtb-ui-update.sh').encode()
        shim.write_bytes(b'custom bytes')
        info = shim.stat()
        backup = self.home / 'state/backups/shims/fixture/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(original)
        marker = self.home / 'state/shim-recovery.json'
        marker.write_text(json.dumps({'shim': str(shim), 'backup': str(backup), 'st_dev': info.st_dev, 'st_ino': info.st_ino,
                                      'original_sha256': hashlib.sha256(original).hexdigest(), 'original_length': len(original),
                                      'new_sha256': hashlib.sha256(new).hexdigest(), 'new_length': len(new)}))
        read_bytes = Path.read_bytes
        def stale_read(path):
            return new[:10] + original[10:] if path == shim else read_bytes(path)
        with mock.patch.object(Path, 'read_bytes', stale_read):
            code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertEqual(shim.read_bytes(), b'custom bytes')
        self.assertTrue(marker.exists())

    def test_concurrent_journal_prevents_refresh(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        self.prepare_cmd_shim()
        marker = self.home / 'state/shim-recovery.json'
        mkstemp = tempfile.mkstemp
        def competing_journal(*args, **kwargs):
            marker.write_bytes(b'other journal')
            return mkstemp(*args, **kwargs)
        with mock.patch.object(install.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('bin denied')), mock.patch.object(install.tempfile, 'mkstemp', side_effect=competing_journal):
            code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertEqual(marker.read_bytes(), b'other journal')

    def test_journal_publish_falls_back_when_links_unsupported(self):
        import errno
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        self.prepare_cmd_shim()
        with mock.patch.object(install.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('bin denied')), mock.patch.object(install.os, 'link', side_effect=OSError(errno.ENOTSUP, 'unsupported')):
            code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), install.shell_shim(SCRIPT.parent / 'rtb-ui-update.sh').encode())
        self.assertFalse((self.home / 'state/shim-recovery.json').exists())

    def test_uninstall_ignores_non_object_journal(self):
        for value in ('null', '[]'):
            with self.subTest(value=value):
                self.assertEqual(self.run_cli('install')[0], 0)
                marker = self.home / 'state/shim-recovery.json'
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(value)
                code, result = self.run_cli('uninstall')
                self.assertEqual(code, 0, result)
                self.assertEqual(marker.read_text(), value)
                self.assertFalse((self.home / 'bin/rtb-ui-update').exists())
                marker.unlink()

    def test_legacy_recovery_requires_force_and_backs_up(self):
        shim = self.home / 'bin/rtb-ui-update'
        self.assertEqual(self.run_cli('install')[0], 0)
        original = shim.read_bytes()
        marker = self.home / 'state/shim-recovery.json'
        backup = marker.parent / 'backups/shims/fixture/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(original)
        marker.write_text(json.dumps({'shim': str(shim), 'backup': str(backup)}))
        shim.write_bytes(b'partial')
        code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertIn('pending legacy recovery; rerun install --force', result['actions'][0]['reason'])
        self.assertEqual(shim.read_bytes(), b'partial')
        self.assertTrue(marker.exists())
        code, result = self.run_cli('install', '--force')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertIn(b'partial', [p.read_bytes() for p in (marker.parent / 'backups/shims').glob('*/rtb-ui-update')])
        self.assertFalse(marker.exists())

    def test_stale_lock_recovers_with_and_without_journal(self):
        from rtb_ui import install
        self.assertEqual(self.run_cli('install')[0], 0)
        shim = self.home / 'bin/rtb-ui-update'
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir(parents=True, exist_ok=True)
        lock = marker.with_suffix('.lock')
        lock.mkdir()
        (lock / 'owner.json').write_text(json.dumps({'pid': 123, 'created': 1}))
        os.utime(lock, (1, 1))
        code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertFalse(lock.exists())
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        new = install.shell_shim(SCRIPT.parent / 'rtb-ui-update.sh').encode()
        shim.write_bytes(original)
        backup = marker.parent / 'backups/shims/fixture/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(original)
        info = shim.stat()
        journal = {'shim': str(shim), 'backup': str(backup), 'st_dev': info.st_dev, 'st_ino': info.st_ino,
                   'original_sha256': hashlib.sha256(original).hexdigest(), 'original_length': len(original),
                   'new_sha256': hashlib.sha256(new).hexdigest(), 'new_length': len(new)}
        marker.write_text(json.dumps(journal))
        shim.write_bytes(new[:10] + original[10:])
        lock.mkdir()
        os.utime(lock, (1, 1))
        code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertFalse(marker.exists())
        self.assertFalse(lock.exists())

    def test_owned_shim_clears_legacy_journal_without_backup(self):
        self.assertEqual(self.run_cli('install')[0], 0)
        shim = self.home / 'bin/rtb-ui-update'
        original = shim.read_bytes()
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({'shim': str(shim), 'backup': str(marker.parent / 'backups/shims/missing/rtb-ui-update')}))
        code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertFalse(marker.exists())

    def test_live_lock_protects_unparseable_journal(self):
        self.assertEqual(self.run_cli('install')[0], 0)
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('')
        lock = marker.with_suffix('.lock')
        lock.mkdir()
        code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertTrue(marker.exists())
        self.assertTrue(lock.exists())
        marker.unlink()
        code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertTrue(lock.exists())

    def test_recovery_readonly_and_dry_run(self):
        from rtb_ui import install
        self.assertEqual(self.run_cli('install')[0], 0)
        shim = self.home / 'bin/rtb-ui-update'
        original = shim.read_bytes()
        marker = self.home / 'state/shim-recovery.json'
        backup = marker.parent / 'backups/shims/fixture/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(original)
        info = shim.stat()
        journal = {'shim': str(shim), 'backup': str(backup), 'st_dev': info.st_dev, 'st_ino': info.st_ino,
                   'original_sha256': hashlib.sha256(original).hexdigest(), 'original_length': len(original),
                   'new_sha256': hashlib.sha256(original).hexdigest(), 'new_length': len(original)}
        marker.write_text(json.dumps(journal))
        open_fn = os.open
        def no_write(path, flags, *args, **kwargs):
            if Path(path) == shim and flags & (os.O_WRONLY | os.O_RDWR):
                raise PermissionError('read only')
            return open_fn(path, flags, *args, **kwargs)
        with mock.patch.object(install.os, 'open', side_effect=no_write):
            code, result = self.run_cli('install', '--dry-run')
            self.assertEqual(code, 0, result)
            code, result = self.run_cli('install')
            self.assertEqual(code, 0, result)
        self.assertFalse(marker.exists())
        self.assertEqual(shim.read_bytes(), original)

    def test_uninstall_journal_io_failure_is_warning(self):
        self.assertEqual(self.run_cli('install')[0], 0)
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{}')
        read_text = Path.read_text
        def deny(path, *args, **kwargs):
            if path == marker:
                raise PermissionError('journal denied')
            return read_text(path, *args, **kwargs)
        with mock.patch.object(Path, 'read_text', deny):
            code, result = self.run_cli('uninstall')
        self.assertEqual(code, 0, result)
        self.assertIn('journal denied', str(result))
        self.assertTrue(marker.exists())
        self.assertFalse((self.home / 'bin/rtb-ui-update').exists())

    def test_journal_recovery_safety(self):
        shim = self.home / 'bin/rtb-ui-update'
        self.assertEqual(self.run_cli('install')[0], 0)
        original = shim.read_bytes()
        marker = self.home / 'state/shim-recovery.json'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('')
        shim.write_bytes(b'foreign')
        code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertIn(str(marker), result['actions'][0]['reason'])
        self.assertEqual(shim.read_bytes(), b'foreign')
        self.assertTrue(marker.exists())
        shim.write_bytes(original)
        lock = marker.with_suffix('.lock')
        lock.mkdir()
        os.utime(lock, (1, 1))
        self.assertEqual(self.run_cli('install')[0], 0)
        self.assertFalse(marker.exists())
        backup = marker.parent / 'backups/shims/fixture/rtb-ui-update'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(original)
        info = shim.stat()
        journal = {'shim': str(shim), 'backup': str(backup), 'st_dev': info.st_dev, 'st_ino': info.st_ino}
        replacement = shim.parent / 'replacement'
        replacement.write_bytes(b'foreign')
        os.replace(replacement, shim)
        marker.write_text(json.dumps(journal))
        code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertIn('replaced', str(result))
        self.assertEqual(shim.read_bytes(), b'foreign')
        self.assertTrue(marker.exists())
        code, result = self.run_cli('install', '--force')
        self.assertEqual(code, 0, result)
        self.assertIn(b'foreign', [p.read_bytes() for p in (marker.parent / 'backups/shims').glob('*/rtb-ui-update')])
        self.assertFalse(marker.exists())
        journal.pop('st_dev'); journal.pop('st_ino')
        shim.write_bytes(b'partial')
        marker.write_text(json.dumps(journal))
        code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertIn(str(marker), result['actions'][0]['reason'])
        self.assertEqual(shim.read_bytes(), b'partial')
        self.assertTrue(marker.exists())
        shim.unlink()
        self.assertEqual(self.run_cli('install')[0], 0)
        self.assertFalse(marker.exists())
        marker.write_text(json.dumps(journal))
        self.assertEqual(self.run_cli('uninstall')[0], 0)
        self.assertFalse(marker.exists())
        self.assertEqual(self.run_cli('install')[0], 0)

    def test_journal_publication_failure_preserves_shim(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        self.prepare_cmd_shim()
        def fail_journal(source, destination):
            self.assertTrue(Path(source).read_bytes())
            self.assertFalse(Path(destination).exists())
            raise OSError('journal publish denied')
        with mock.patch.object(install.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('bin denied')), mock.patch.object(install.os, 'link', side_effect=fail_journal):
            code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertFalse((self.home / 'state/shim-recovery.json').exists())

    def test_owned_shim_replace_permission_fallback(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        self.prepare_cmd_shim()
        replace = os.replace
        def deny_shim(source, destination):
            if Path(destination) == shim:
                raise PermissionError('replace denied')
            return replace(source, destination)
        with mock.patch.object(install.os, 'replace', side_effect=deny_shim):
            code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), install.shell_shim(SCRIPT.parent / 'rtb-ui-update.sh').encode())
        self.assertEqual(next((self.home / 'state/backups/shims').glob('*/rtb-ui-update')).read_bytes(), original)
        self.assertEqual({p.name for p in shim.parent.iterdir()}, {'rtb-ui-update', *(['rtb-ui-update.cmd'] if os.name == 'nt' else [])})

    def test_owned_shim_permission_fallback(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        self.prepare_cmd_shim()
        with mock.patch.object(install.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('bin denied')):
            code, result = self.run_cli('install')
        self.assertEqual(code, 0, result)
        self.assertEqual(shim.read_bytes(), install.shell_shim(SCRIPT.parent / 'rtb-ui-update.sh').encode())
        self.assertEqual(next((self.home / 'state/backups/shims').glob('*/rtb-ui-update')).read_bytes(), original)

    def test_owned_shim_fallback_refuses_identity_mismatch(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        actual = shim.stat()
        changed = mock.Mock(st_mode=actual.st_mode, st_nlink=1, st_dev=actual.st_dev, st_ino=actual.st_ino + 1)
        self.prepare_cmd_shim()
        with mock.patch.object(install.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('bin denied')), mock.patch.object(install.os, 'fstat', return_value=changed):
            code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertEqual(shim.read_bytes(), original)

    def test_owned_shim_fallback_restores_partial_write(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        write = os.write
        calls = 0
        def fail_once(fd, data):
            nonlocal calls
            calls += 1
            if calls == 1:
                return write(fd, data[:7])
            if calls == 2:
                raise OSError('injected write failure')
            return write(fd, data)
        self.prepare_cmd_shim()
        with mock.patch.object(install.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('bin denied')), mock.patch.object(install.os, 'write', side_effect=fail_once):
            code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertGreaterEqual(calls, 3)
        self.assertEqual(shim.read_bytes(), original)

    def test_owned_shim_fallback_refuses_hardlink(self):
        from rtb_ui import install
        shim = self.home / 'bin/rtb-ui-update'
        shim.parent.mkdir()
        original = f'#!/bin/bash\nexec bash "{SCRIPT.parent / "rtb-ui-update.sh"}" "$@"\n'.encode()
        shim.write_bytes(original)
        other = self.home / 'other'
        os.link(shim, other)
        self.prepare_cmd_shim()
        with mock.patch.object(install.tempfile, 'NamedTemporaryFile', side_effect=PermissionError('bin denied')):
            code, result = self.run_cli('install')
        self.assertEqual(code, 1, result)
        self.assertEqual(shim.read_bytes(), original)
        self.assertEqual(other.read_bytes(), original)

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
