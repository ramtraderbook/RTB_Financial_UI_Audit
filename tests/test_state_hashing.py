import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rtb-financial-ui-audit' / 'scripts'))
from rtb_ui import hashing, state


class StateHashingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_state_redacts_before_serializing(self):
        state.write_state(self.root, {'url': 'https://x/?token=short"secret&ok=yes', 'other': {'value': 'preserved'}})
        text = (self.root / 'state.json').read_text(encoding='utf-8')
        result = json.loads(text)
        self.assertEqual(result['url'], 'https://x/?token=[REDACTED]&ok=yes')
        self.assertEqual(result['other'], {'value': 'preserved'})
        self.assertNotIn('secret', text)

    def test_state_redacts_url_keys_and_preserves_other_keys(self):
        url = 'https://user:pass@example.com/path?token=short"secret&ok=yes'
        state.write_state(self.root, {'nested': {url: 'value', 'ordinary': 'preserved'}})
        text = (self.root / 'state.json').read_text(encoding='utf-8')
        result = json.loads(text)
        self.assertEqual(result, {'nested': {
            'https://[REDACTED]@example.com/path?token=[REDACTED]&ok=yes': 'value',
            'ordinary': 'preserved',
        }})
        self.assertNotIn('short', text)
        self.assertNotIn('user:pass', text)

    def test_state_preserves_colliding_redacted_keys(self):
        urls = {'https://first:secret1@example.com/x': 1,
                'https://second:secret2@example.com/x': 2,
                'https://third:secret3@example.com/x': 3}
        state.write_state(self.root, {'urls': urls})
        text = (self.root / 'state.json').read_text(encoding='utf-8')
        self.assertEqual(json.loads(text)['urls'], {
            'https://[REDACTED]@example.com/x': 1,
            'https://[REDACTED]@example.com/x #2': 2,
            'https://[REDACTED]@example.com/x #3': 3,
        })
        for secret in ('first', 'second', 'third', 'secret1', 'secret2', 'secret3'):
            self.assertNotIn(secret, text)

    def test_redacted_suffix_does_not_displace_original_key(self):
        base = 'https://[REDACTED]@example.com/x'
        state.write_state(self.root, {'urls': {
            'https://first:secret1@example.com/x': 1,
            'https://second:secret2@example.com/x': 2,
            base + ' #2': 3,
        }})
        text = (self.root / 'state.json').read_text(encoding='utf-8')
        self.assertEqual(json.loads(text)['urls'], {base: 1, base + ' #3': 2, base + ' #2': 3})
        for secret in ('first', 'second', 'secret1', 'secret2'):
            self.assertNotIn(secret, text)

    def test_state_userinfo_respects_authority_boundaries(self):
        urls = ['https://example.com?contact=a@b.com',
                'https://example.com#contact=a@b.com', 'https://user:pw@example.com/x']
        state.write_state(self.root, {'urls': urls})
        self.assertEqual(json.loads((self.root / 'state.json').read_text(encoding='utf-8'))['urls'],
                         [urls[0], urls[1], 'https://[REDACTED]@example.com/x'])

    def test_credential_keys_mask_all_value_types(self):
        values = {'password': 'x', 'TOKEN': 1, 'secret': {'nested': 'x'}, 'auth': False,
                  'access_token': 'a', 'api_key': 'b', 'key': ['c'], 'commit': 'abc'}
        result = hashing.redact_lock_entry(values)
        for key in values.keys() - {'commit'}:
            self.assertEqual(result[key], '[REDACTED]', key)
        self.assertEqual(result['commit'], 'abc')

    def test_write_replaces_outside_symlink(self):
        outside = self.root.parent / (self.root.name + '-outside.json')
        outside.write_text('{"original": true}', encoding='utf-8')
        self.addCleanup(outside.unlink, missing_ok=True)
        link = self.root / 'state.json'
        try:
            os.symlink(outside, link)
        except OSError as exc:
            self.skipTest(f'symlink unavailable: {exc}')
        state.write_state(self.root, {'new': 'value'})
        self.assertFalse(link.is_symlink())
        self.assertEqual(json.loads(outside.read_text(encoding='utf-8')), {'original': True})
        self.assertEqual(json.loads(link.read_text(encoding='utf-8')), {'new': 'value'})

    def test_write_preserves_state_symlink_and_updates_target(self):
        target = self.root / 'shared.json'
        target.write_text('{}', encoding='utf-8')
        link = self.root / 'state.json'
        try:
            os.symlink(target, link)
        except OSError as exc:
            self.skipTest(f'symlink unavailable: {exc}')
        state.write_state(self.root, {'new': 'value'})
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'new': 'value'})
        self.assertEqual(json.loads(link.read_text(encoding='utf-8')), {'new': 'value'})

    def test_failed_replace_preserves_previous_state(self):
        state.write_state(self.root, {'old': 'value'})
        previous = (self.root / 'state.json').read_bytes()
        with mock.patch.object(state.os, 'replace', side_effect=OSError('write failed')):
            with self.assertRaisesRegex(OSError, 'write failed'):
                state.write_state(self.root, {'new': 'value'})
        self.assertEqual((self.root / 'state.json').read_bytes(), previous)

    def test_old_incomplete_locks_reclaimed_and_guard_stable(self):
        lock = self.root / 'lock'
        guard = self.root / 'lock.reclaim'
        for content in ('', 'not json', '{}'):
            with self.subTest(content=content):
                lock.write_text(content, encoding='utf-8')
                os.utime(lock, (1, 1))
                self.assertEqual(state.maintenance_lock(self.root), lock)
                self.assertEqual(json.loads(lock.read_text(encoding='utf-8'))['pid'], os.getpid())
                self.assertTrue(guard.exists())
                inode = guard.stat().st_ino
                lock.unlink()
                lock.write_text('', encoding='utf-8')
                os.utime(lock, (1, 1))
                self.assertEqual(state.maintenance_lock(self.root), lock)
                self.assertEqual(guard.stat().st_ino, inode)
                lock.unlink()

    def test_fresh_incomplete_lock_not_reclaimed(self):
        lock = self.root / 'lock'
        lock.write_text('', encoding='utf-8')
        self.assertIsNone(state.maintenance_lock(self.root))
        self.assertEqual(lock.read_text(encoding='utf-8'), '')

    def test_hash_missing_root_raises(self):
        with self.assertRaises(OSError):
            hashing.content_hash(self.root / 'missing')

    def test_hash_scan_error_propagates(self):
        def failing_walk(path, followlinks, onerror=None):
            if onerror:
                onerror(PermissionError('scan failed'))
            return iter(())
        with mock.patch.object(hashing.os, 'walk', side_effect=failing_walk):
            with self.assertRaisesRegex(PermissionError, 'scan failed'):
                hashing.content_hash(self.root)

    def test_hash_is_deterministic_for_existing_files(self):
        (self.root / 'file.txt').write_text('content', encoding='utf-8')
        self.assertEqual(hashing.content_hash(self.root), hashing.content_hash(self.root))
        empty = self.root / 'empty'
        empty.mkdir()
        self.assertNotEqual(hashing.content_hash(self.root), hashing.content_hash(empty))


if __name__ == '__main__':
    unittest.main()
