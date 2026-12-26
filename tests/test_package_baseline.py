import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'rtb-financial-ui-audit/scripts/rtb_ui_update.py'
NAMES = ['gentle-ui-design', 'impeccable-design-polish', 'web-design-guidelines', 'minimalist-ui', 'design-review', 'design-taste-frontend', 'ui-ux-pro-max', 'visualization']
STORE = 'AppData/Local/pnpm/store/v11/links/@/gentle-pi'


class PackageBaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update(RTB_UI_AUDIT_USER_HOME=str(self.home), RTB_UI_AUDIT_HOME=str(self.home / 'state'),
                        RTB_UI_AUDIT_NO_PROBES='1', PI_CODING_AGENT_DIR=str(self.home / '.pi/agent'))
        self.state_path = self.home / 'state/state.json'
        for name in NAMES + ['rtb-financial-ui-audit']:
            if name == 'gentle-ui-design':
                continue
            for root in ('.agents/skills', '.claude/skills'):
                self.skill(name, root)
        for root in ('.pi/agent', '.gentle-shell/agent'):
            config = self.home / root / 'mcp.json'
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({'mcpServers': {'chrome-devtools': {}}}), encoding='utf-8')

    def skill(self, name, root, body='A useful skill'):
        path = self.home / root / name
        path.mkdir(parents=True, exist_ok=True)
        (path / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: "A useful skill"\n---\n{body}\n', encoding='utf-8')
        return path

    def package_skill(self, version, marker, stamp, body):
        path = self.home / STORE / version / marker / 'node_modules/gentle-pi/skills/gentle-ui-design'
        path.mkdir(parents=True, exist_ok=True)
        (path / 'SKILL.md').write_text(f'---\nname: gentle-ui-design\ndescription: "Package skill"\n---\n{body}\n', encoding='utf-8')
        version_dir = path.parents[4]
        os.utime(version_dir, (stamp, stamp))
        return path

    def run_cli(self, command='doctor', *args):
        return subprocess.run([sys.executable, str(SCRIPT), '--json', *args, command], env=self.env, cwd=self.home, text=True, capture_output=True)

    def run_text(self, command='doctor', *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args, command], env=self.env, cwd=self.home, text=True, capture_output=True)

    def data(self, command='status', *args, code=0):
        result = self.run_cli(command, *args)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, '')
        return json.loads(result.stdout)

    def state(self):
        return json.loads(self.state_path.read_text(encoding='utf-8'))

    def dep(self, data, name='gentle-ui-design'):
        return next(d for d in data['deps'] if d['name'] == name)

    def test_package_upgrade_reports_ok_note_and_rebaselines(self):
        old = self.package_skill('5.1.0', 'sha1', 100, 'first release')
        first = self.data('doctor')
        self.assertEqual(first['diagnostics'], [])
        dep = self.dep(first)
        self.assertEqual(dep['status'], 'ok')
        self.assertEqual(dep['resolved_path'], str(old.resolve()))
        old_hash = dep['hash']
        self.assertEqual(len(old_hash), 64)
        state = self.state()
        self.assertEqual(state['baselines']['gentle-ui-design'], old_hash)
        self.assertEqual(state['baseline_paths']['gentle-ui-design'], str(old.resolve()))

        new = self.package_skill('5.4.0', 'sha2', 200, 'upgraded release')
        printed = self.run_text('doctor', '--dry-run')
        self.assertEqual(printed.returncode, 0, printed.stderr)
        self.assertEqual(printed.stderr, '')
        self.assertIn('updated by package gentle-pi (5.4.0)', printed.stdout)

        result = self.data('doctor')
        dep = self.dep(result)
        self.assertEqual(dep['status'], 'ok')
        self.assertEqual(dep['resolved_path'], str(new.resolve()))
        self.assertFalse(dep['locally_modified'])
        self.assertNotIn('locally_modified', dep['issues'])
        self.assertEqual(result['diagnostics'], [])
        self.assertIn('updated by package gentle-pi (5.4.0)', dep['notes'])
        self.assertNotEqual(dep['hash'], old_hash)
        state = self.state()
        self.assertEqual(state['baselines']['gentle-ui-design'], dep['hash'])
        self.assertEqual(state['baseline_paths']['gentle-ui-design'], str(new.resolve()))

        repeated = self.data('doctor')
        self.assertEqual(repeated['diagnostics'], [])
        repeated_dep = self.dep(repeated)
        self.assertEqual(repeated_dep['notes'], [])
        self.assertEqual(self.state()['baselines']['gentle-ui-design'], dep['hash'])

    def test_same_package_path_changed_content_is_locally_modified(self):
        current = self.package_skill('5.1.0', 'sha1', 100, 'first release')
        first = self.data('doctor')
        baseline = self.state()['baselines']['gentle-ui-design']
        (current / 'SKILL.md').write_text('---\nname: gentle-ui-design\ndescription: "Package skill"\n---\ntampered\n', encoding='utf-8')
        result = self.data('doctor', code=1)
        dep = self.dep(result)
        self.assertTrue(dep['locally_modified'])
        self.assertIn('locally_modified', dep['issues'])
        self.assertEqual(dep['notes'], [])
        self.assertIn('gentle-ui-design: locally_modified; inspect the installed skill and resolve the issue', result['diagnostics'])
        state = self.state()
        self.assertEqual(state['baselines']['gentle-ui-design'], baseline)
        self.assertEqual(state['baseline_paths']['gentle-ui-design'], str(current.resolve()))
        self.assertNotEqual(self.dep(first)['hash'], dep['hash'])

    def test_legacy_state_without_baseline_paths_rebaselines_package_dep(self):
        self.package_skill('5.1.0', 'sha1', 100, 'first release')
        self.data('status')
        old_hash = self.state()['baselines']['gentle-ui-design']
        self.state_path.write_text(json.dumps({'baselines': {'gentle-ui-design': old_hash}}), encoding='utf-8')
        new = self.package_skill('5.4.0', 'sha2', 200, 'upgraded release')
        result = self.data('doctor')
        dep = self.dep(result)
        self.assertEqual(dep['status'], 'ok')
        self.assertFalse(dep['locally_modified'])
        self.assertNotIn('locally_modified', dep['issues'])
        self.assertEqual(result['diagnostics'], [])
        self.assertIn('baseline path not recorded; re-baselined from package gentle-pi (5.4.0)', dep['notes'])
        state = self.state()
        self.assertNotEqual(state['baselines']['gentle-ui-design'], old_hash)
        self.assertEqual(state['baselines']['gentle-ui-design'], dep['hash'])
        self.assertEqual(state['baseline_paths']['gentle-ui-design'], str(new.resolve()))

    def test_package_rebaseline_respects_dry_run(self):
        self.package_skill('5.1.0', 'sha1', 100, 'first release')
        self.data('doctor')
        before = self.state_path.read_bytes()
        self.package_skill('5.4.0', 'sha2', 200, 'upgraded release')
        result = self.data('doctor', '--dry-run')
        dep = self.dep(result)
        self.assertFalse(dep['locally_modified'])
        self.assertIn('updated by package gentle-pi (5.4.0)', dep['notes'])
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_lock_tracked_dependency_behaviour_is_preserved(self):
        self.package_skill('5.1.0', 'sha1', 100, 'first release')
        lock = self.home / '.agents/.skill-lock.json'
        lock.write_text(json.dumps({'skills': {'visualization': {'source': 'owner/repo'}}}), encoding='utf-8')
        first = self.data('doctor')
        self.assertEqual(first['diagnostics'], [])
        tracked_path = str((self.home / '.agents/skills/visualization').resolve())
        state = self.state()
        self.assertEqual(state['baseline_paths']['visualization'], tracked_path)
        baseline = state['baselines']['visualization']
        for root in ('.agents/skills', '.claude/skills'):
            (self.home / root / 'visualization/SKILL.md').write_text('---\nname: visualization\ndescription: "A useful skill"\n---\nchanged\n', encoding='utf-8')
        result = self.data('doctor', code=1)
        dep = self.dep(result, 'visualization')
        self.assertTrue(dep['locally_modified'])
        self.assertIn('locally_modified', dep['issues'])
        self.assertIn('visualization: locally_modified; inspect the installed skill and resolve the issue', result['diagnostics'])
        state = self.state()
        self.assertEqual(state['baselines']['visualization'], baseline)
        self.assertEqual(state['baseline_paths']['visualization'], tracked_path)


if __name__ == '__main__':
    unittest.main()
