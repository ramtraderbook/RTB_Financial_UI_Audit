import contextlib
import importlib.util
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import time
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / 'rtb-financial-ui-audit/scripts/rtb_ui_update.py'
spec = importlib.util.spec_from_file_location('rtb_update', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
REAL_MANAGER_CHECK = module.manager_check


class CheckFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {'RTB_UI_AUDIT_USER_HOME': str(self.home), 'RTB_UI_AUDIT_HOME': str(self.home / 'state'), 'RTB_UI_AUDIT_NO_PROBES': '1', 'PI_CODING_AGENT_DIR': str(self.home / 'pi')})
        self.env.start()
        self.addCleanup(self.env.stop)
        manager = mock.patch.object(module, 'manager_check', return_value=None, create=True)
        manager.start()
        self.addCleanup(manager.stop)
        fetch = mock.patch.object(module, 'fetch_tree', side_effect=OSError('fake offline'))
        fetch.start()
        self.addCleanup(fetch.stop)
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


class UpdateFixture(CheckFixture):
    def setUp(self):
        CheckFixture.setUp(self)
        lock = self.home / '.agents/.skill-lock.json'
        data = json.loads(lock.read_text(encoding='utf-8'))
        data['skills']['design-review']['source'] = 'nexu-io/open-design'
        lock.write_text(json.dumps(data), encoding='utf-8')
        self.skill = self.home / '.agents/skills/design-review'
        self.skill.mkdir(parents=True)
        self.original = '---\nname: design-review\ndescription: Good skill\n---\nOriginal\n'
        (self.skill / 'SKILL.md').write_text(self.original, encoding='utf-8')
        for dep in module.read_json(module.MANIFEST, {})['dependencies']:
            if dep['name'] == 'design-review':
                continue
            folder = self.home / '.agents/skills' / dep['name']
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'SKILL.md').write_text(f"---\nname: {dep['name']}\ndescription: Fixture\n---\n", encoding='utf-8')
        module.collect(no_probes=True)
        self.tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'same'}, {'path': 'skills/d', 'type': 'tree', 'sha': 'new'}]}

    def run_update(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main(['update', '--json', *args])
        self.assertEqual(err.getvalue(), '')
        return code, json.loads(out.getvalue())

