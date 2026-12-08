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
spec = importlib.util.spec_from_file_location('rtb_update', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {'RTB_UI_AUDIT_USER_HOME': str(self.home), 'RTB_UI_AUDIT_HOME': str(self.home / 'state'), 'RTB_UI_AUDIT_NO_PROBES': '1', 'PI_CODING_AGENT_DIR': str(self.home / 'pi')})
        self.env.start()
        self.addCleanup(self.env.stop)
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

    def test_check_compares_tree_hashes_once_per_source_and_reuses(self):
        tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'new'}]}
        with mock.patch.object(module, 'fetch_tree', return_value=tree, create=True) as fetch:
            data = self.run_check()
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


if __name__ == '__main__':
    unittest.main()
