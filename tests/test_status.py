import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / 'rtb-financial-ui-audit/scripts/rtb_ui_update.py'
NAMES = ['gentle-ui-design', 'impeccable-design-polish', 'web-design-guidelines', 'minimalist-ui', 'design-review', 'design-taste-frontend', 'ui-ux-pro-max', 'visualization']

class StatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env.update(RTB_UI_AUDIT_USER_HOME=str(self.home), RTB_UI_AUDIT_HOME=str(self.home / 'state'), RTB_UI_AUDIT_NO_PROBES='1', PI_CODING_AGENT_DIR=str(self.home / '.pi/agent'))

    def skill(self, name, root='.agents/skills', desc='A useful skill'):
        path = self.home / root / name
        path.mkdir(parents=True, exist_ok=True)
        (path / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: "{desc}"\n---\n', encoding='utf-8')
        return path

    def link_dir(self, link, target):
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                self.skipTest('directory symlinks unavailable')
            junction = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)], capture_output=True, text=True)
            if junction.returncode:
                self.skipTest('directory symlinks and junctions unavailable')

    def run_cli(self, command='status', *args):
        return subprocess.run([sys.executable, str(SCRIPT), '--json', *args, command], env=self.env, cwd=self.home, text=True, capture_output=True)

    def data(self, command='status', *args, code=0):
        result = self.run_cli(command, *args)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, '')
        return json.loads(result.stdout)

    def test_hash_failures_are_reported_without_traceback(self):
        spec = importlib.util.spec_from_file_location('hash_failure_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.skill('visualization')
        self.skill('custom-skill')
        lock = self.home / '.agents/.skill-lock.json'
        lock.write_text(json.dumps({'skills': {'custom-skill': {'source': 'owner/repo'}}}), encoding='utf-8')
        for error in (FileNotFoundError('missing'), PermissionError('unreadable')):
            with self.subTest(error=type(error).__name__), mock.patch.dict(os.environ, self.env, clear=True), mock.patch('rtb_ui.resolver.content_hash', side_effect=error), mock.patch('rtb_ui.report.content_hash', side_effect=error):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = module.main(['doctor', '--json'])
                self.assertEqual(code, 1)
                self.assertEqual(err.getvalue(), '')
                data = json.loads(out.getvalue())
                dep = next(d for d in data['deps'] if d['name'] == 'visualization')
                self.assertIn('unreadable', dep['issues'])
                self.assertTrue(any('custom-skill' in x and 'unreadable' in x for x in data['diagnostics']))

    def test_mcp_probe_distinguishes_lookup_failure(self):
        spec = importlib.util.spec_from_file_location('mcp_probe_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cases = ((0, '', 'configured'), (1, 'MCP server not found: demo', 'not_configured'),
                 (1, 'MCP server not found: demo.  ', 'not_configured'),
                 (1, 'MCP server not found: demo.extra', 'unknown'),
                 (1, 'error: unrecognized subcommand', 'unknown'), (1, 'failed to read config', 'unknown'))
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch('rtb_ui.probes.shutil.which', return_value='fake-cli'):
            for code, message, expected in cases:
                with self.subTest(message=message):
                    def runner(*args, **kwargs):
                        return subprocess.CompletedProcess(args[0], code, '', message)
                    self.assertEqual(module.probe_mcp('codex', 'demo', runner=runner), expected)

    def test_claude_config_and_active_pi_directory(self):
        spec = importlib.util.spec_from_file_location('mcp_config_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from rtb_ui.probes import tool_status
        config = self.home / '.claude.json'
        custom = self.home / 'custom-pi'
        custom.mkdir()
        (custom / 'mcp.json').write_text(json.dumps({'mcpServers': {'demo': {}}}), encoding='utf-8')
        config.write_text(json.dumps({'mcpServers': {'demo': {'token': 'NEVER_PRINT'}}}), encoding='utf-8')
        manifest = {'tools': [{'name': 'demo', 'required': True, 'server_name': 'demo'}]}
        with mock.patch.dict(os.environ, {'PI_CODING_AGENT_DIR': str(custom)}, clear=True), mock.patch('rtb_ui.probes.probe_mcp', return_value='unknown') as probe:
            agents = tool_status(manifest, self.home, False)[0]['agents']
            self.assertEqual(agents['claude-code'], 'configured')
            self.assertEqual(agents['pi'], 'configured')
            self.assertNotIn('NEVER_PRINT', str(agents))
            self.assertEqual(probe.call_count, 1)
            config.write_text('{}', encoding='utf-8')
            self.assertEqual(tool_status(manifest, self.home, False)[0]['agents']['claude-code'], 'not_configured')
            config.write_text('{invalid', encoding='utf-8')
            self.assertEqual(tool_status(manifest, self.home, False)[0]['agents']['claude-code'], 'unknown')

    def test_invalid_pi_override_is_unknown(self):
        from rtb_ui.probes import tool_status
        manifest = {'tools': [{'name': 'demo', 'required': True, 'server_name': 'demo'}]}
        with mock.patch.dict(os.environ, {'PI_CODING_AGENT_DIR': '~missing-account'}, clear=True), \
             mock.patch('pathlib.Path.expanduser', side_effect=RuntimeError('unknown user')), \
             mock.patch('rtb_ui.probes.probe_mcp', return_value='unknown'):
            self.assertEqual(tool_status(manifest, self.home, False)[0]['agents']['pi'], 'unknown')

    def test_claude_cli_missing_variants_and_retry(self):
        spec = importlib.util.spec_from_file_location('mcp_retry_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch('rtb_ui.probes.shutil.which', return_value='fake-cli'):
            for message in ('MCP server not found: demo', 'MCP server not found: demo.  ',
                            'Error: No MCP server found with name: DEMO',
                            'No MCP server found with name: demo. \t', 'Server demo not found.'):
                with self.subTest(message=message):
                    runner = mock.Mock(return_value=subprocess.CompletedProcess([], 1, '', message))
                    self.assertEqual(module.probe_mcp('claude', 'demo', runner=runner), 'not_configured')
                    self.assertEqual(runner.call_count, 1)
            for message in ('MCP server not found: demo.extra', 'MCP server not found: demo..',
                            'No MCP server found with name: demo/other',
                            'No MCP server found with name: demo.extra', 'Server demo.extra not found'):
                runner = mock.Mock(return_value=subprocess.CompletedProcess([], 1, '', message))
                self.assertEqual(module.probe_mcp('claude', 'demo', runner=runner), 'unknown')
                self.assertEqual(runner.call_count, 2)
            runner = mock.Mock(side_effect=[subprocess.TimeoutExpired('fake', 15), subprocess.CompletedProcess([], 0, '', '')])
            self.assertEqual(module.probe_mcp('claude', 'demo', runner=runner), 'configured')
            self.assertEqual(runner.call_count, 2)
            self.assertEqual(runner.call_args.kwargs['timeout'], 15)
            runner = mock.Mock(return_value=subprocess.CompletedProcess([], 1, '', 'temporary failure'))
            self.assertEqual(module.probe_mcp('claude', 'demo', runner=runner), 'unknown')
            self.assertEqual(runner.call_count, 2)

    def test_text_report_escapes_control_characters(self):
        spec = importlib.util.spec_from_file_location('terminal_report_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with mock.patch.dict(os.environ, self.env, clear=True):
            data = module.collect(dry_run=True, no_probes=True)
        dep = data['deps'][0]
        dep['resolved_path'] = 'safe\x1b[31m\nspoof'
        dep['agents']['codex']['broken_links'] = ['bad\x1b[0m\rpath']
        for command in ('status', 'doctor'):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                module.render_report(data, command)
            self.assertNotIn('\x1b', out.getvalue())
            self.assertNotIn('\r', out.getvalue())
            self.assertIn('safe\\x1b[31m\\nspoof', out.getvalue())
            if command == 'doctor':
                self.assertIn('bad\\x1b[0m\\rpath', out.getvalue())

    def test_invalid_lock_shapes_produce_diagnostic(self):
        lock = self.home / '.agents/.skill-lock.json'
        lock.parent.mkdir(parents=True)
        for shape in ([], {'skills': None}):
            lock.write_text(json.dumps(shape), encoding='utf-8')
            for command in ('status', 'doctor'):
                with self.subTest(shape=shape, command=command):
                    result = self.run_cli(command, '--dry-run')
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, '')
                    self.assertIn('invalid skill lock', result.stderr.lower())
                    self.assertNotIn('Traceback', result.stderr)
                    self.assertFalse((self.home / 'state').exists())

    def test_lock_source_credentials_are_redacted_in_status_and_doctor(self):
        lock = self.home / '.agents/.skill-lock.json'
        lock.parent.mkdir(parents=True)
        lock.write_text(json.dumps({'skills': {'visualization': {
            'source': 'https://alice:pass123@example.com/repo?token=secret123&view=public',
            'sourceUrl': 'https://bob:pass456@example.com/repo?password=secret456&view=public',
        }}}), encoding='utf-8')
        for command in ('status', 'doctor'):
            result = self.run_cli(command, '--dry-run')
            self.assertEqual(result.returncode, 0 if command == 'status' else 1)
            self.assertEqual(result.stderr, '')
            for secret in ('alice', 'pass123', 'secret123', 'bob', 'pass456', 'secret456'):
                self.assertNotIn(secret, result.stdout)
            dep = next(d for d in json.loads(result.stdout)['deps'] if d['name'] == 'visualization')
            self.assertIn('[REDACTED]', dep['source'])
            self.assertIn('[REDACTED]', dep['sourceUrl'])
            self.assertIn('view=public', dep['source'])
            self.assertIn('view=public', dep['sourceUrl'])

    def test_upstream_directory_aliases_are_discovered(self):
        for alias in ('minimalist-skill', 'taste-skill'):
            self.skill(alias)
        deps = {d['name']: d for d in self.data('status', '--dry-run')['deps']}
        for name, alias in (('minimalist-ui', 'minimalist-skill'), ('design-taste-frontend', 'taste-skill')):
            self.assertEqual(deps[name]['status'], 'ok')
            self.assertEqual(deps[name]['resolved_path'], str((self.home / '.agents/skills' / alias).resolve()))
            self.assertTrue(deps[name]['native_discovery']['codex'])

    def test_explicit_and_implicit_project_share_package_scope(self):
        (self.home / '.git').mkdir()
        package = self.home / 'frontend/package.json'
        package.parent.mkdir()
        package.write_text(json.dumps({'devDependencies': {'@playwright/test': '1'}}), encoding='utf-8')
        implicit = self.data('status', '--dry-run')
        explicit = self.data('status', '--dry-run', '--project', str(self.home))
        self.assertEqual(explicit['package_json_paths'], ['frontend/package.json'])
        self.assertEqual(explicit['package_json_paths'], implicit['package_json_paths'])
        self.assertEqual(explicit['tools'], implicit['tools'])

    def test_tracked_non_manifest_baseline_created_once_by_status_and_doctor(self):
        skill = self.skill('custom-skill')
        lock = self.home / '.agents/.skill-lock.json'
        lock.write_text(json.dumps({'skills': {'custom-skill': {'source': 'owner/repo'}}}), encoding='utf-8')
        self.data('status', '--dry-run')
        self.assertFalse((self.home / 'state').exists())
        self.data('status')
        state_path = self.home / 'state/state.json'
        baseline = json.loads(state_path.read_text(encoding='utf-8'))['tracked_baselines']['custom-skill']
        self.assertEqual(len(baseline), 64)
        (skill / 'SKILL.md').write_text('changed', encoding='utf-8')
        self.data('doctor', code=1)
        self.assertEqual(json.loads(state_path.read_text(encoding='utf-8'))['tracked_baselines']['custom-skill'], baseline)

    def test_discovery_schema_lock_and_idempotency(self):
        for name in NAMES:
            self.skill(name)
        lock = self.home / '.agents/.skill-lock.json'
        lock.write_text(json.dumps({'skills': {'visualization': {'source': 'owner/repo', 'sourceUrl': 'https://example.test/repo', 'commit': 'abc', 'skillFolderHash': 'xyz', 'installedAt': 'then', 'updatedAt': 'now'}}}), encoding='utf-8')
        first = self.data()
        second = self.data()
        first.pop('generated_at'); second.pop('generated_at')
        self.assertEqual(first, second)
        self.assertEqual({d['name'] for d in first['deps']}, set(NAMES))
        for dep in first['deps']:
            self.assertTrue({'name','required','status','resolved_path','link_target','source','commit','hash','locally_modified','agents','issues'} <= dep.keys())
            self.assertEqual(dep['status'], 'ok')
        tracked = next(d for d in first['deps'] if d['name'] == 'visualization')
        self.assertEqual(tracked['source'], 'owner/repo')
        self.assertEqual(tracked['commit'], 'abc')
        self.assertEqual(next(d for d in first['deps'] if d['name'] == 'minimalist-ui')['source'], 'untracked')
        self.assertEqual({p.name for p in (self.home / 'state').iterdir()}, {'state.json'})
        self.assertTrue({'tools','self'} <= first.keys())

    def test_symlink_stub_divergence_and_modification(self):
        base = self.skill('visualization')
        link = self.home / '.claude/skills/visualization'
        self.link_dir(link, base)
        dep = next(d for d in self.data()['deps'] if d['name'] == 'visualization')
        self.assertEqual(len(dep['locations']), 2)
        self.assertTrue(any(x['link_target'] for x in dep['locations']))
        self.assertNotIn('divergent', dep['issues'])
        (base / 'extra.txt').write_text('changed', encoding='utf-8')
        self.skill('ui-ux-pro-max', desc='Catalog-only listing')
        self.skill('ui-ux-pro-max', root='.claude/skills', desc='Full skill')
        deps = {d['name']: d for d in self.data()['deps']}
        self.assertTrue(deps['visualization']['locally_modified'])
        self.assertIn('stub', deps['ui-ux-pro-max']['issues'])
        self.assertIn('divergent', deps['ui-ux-pro-max']['issues'])

    def test_link_selected_as_canonical(self):
        target = self.skill('visualization', root='external')
        link = self.home / '.agents/skills/visualization'
        self.link_dir(link, target)
        dep = next(d for d in self.data('status', '--dry-run')['deps'] if d['name'] == 'visualization')
        self.assertEqual(dep['resolved_path'], str(target.resolve()))
        self.assertEqual(dep['link_target'], str(target.resolve()))
        self.assertNotIn('divergent', dep['issues'])

    def test_doctor_missing_and_dry_run(self):
        result = self.data('doctor', '--dry-run', code=1)
        self.assertTrue(result['diagnostics'])
        self.assertFalse((self.home / 'state').exists())
        self.assertTrue(any('missing' in d.lower() for d in result['diagnostics']))
        self.skill('visualization')
        self.data('status', '--dry-run')
        self.assertFalse((self.home / 'state').exists())

    def test_invalid_frontmatter_and_package_version_order(self):
        first = self.skill('gentle-ui-design', root='AppData/Local/pnpm/store/v11/links/@/gentle-pi/old/hash/node_modules/gentle-pi/skills')
        second = self.skill('gentle-ui-design', root='AppData/Local/pnpm/store/v11/links/@/gentle-pi/new/hash/node_modules/gentle-pi/skills')
        os.utime(first.parents[4], (100, 100))
        os.utime(second.parents[4], (200, 200))
        self.skill('minimalist-ui').joinpath('SKILL.md').write_text('---\nname: wrong\n---\n', encoding='utf-8')
        deps = {d['name']: d for d in self.data('status', '--dry-run')['deps']}
        self.assertEqual(deps['gentle-ui-design']['resolved_path'], str(second.resolve()))
        self.assertIn('invalid name', deps['minimalist-ui']['issues'])
        self.assertIn('missing description', deps['minimalist-ui']['issues'])

    def test_text_status_includes_tools_and_self(self):
        result = subprocess.run([sys.executable, str(SCRIPT), 'status', '--dry-run'], env=self.env, cwd=self.home, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('chrome-devtools-mcp', result.stdout)
        self.assertIn('rtb-financial-ui-audit', result.stdout)

    def test_healthy_doctor_with_disabled_probes(self):
        for name in NAMES + ['rtb-financial-ui-audit']:
            target = self.skill(name)
            self.link_dir(self.home / '.claude/skills' / name, target)
        for root in ('.pi/agent', '.gentle-shell/agent'):
            config = self.home / root / 'mcp.json'
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({'mcpServers': {'chrome-devtools': {}}}), encoding='utf-8')
        data = self.data('doctor', '--dry-run')
        self.assertEqual(data['diagnostics'], [])
        self.assertEqual(data['inventory_issues'], [])
        self.assertEqual(self.data('status', '--dry-run')['inventory_issues'], [])

    def test_identical_agent_copy_is_informational(self):
        for name in NAMES + ['rtb-financial-ui-audit']:
            self.skill(name)
        copy = self.skill('visualization', root='.claude/skills')
        self.skill('rtb-financial-ui-audit', root='.claude/skills')
        for root in ('.pi/agent', '.gentle-shell/agent'):
            config = self.home / root / 'mcp.json'
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({'mcpServers': {'chrome-devtools': {}}}), encoding='utf-8')
        data = self.data('doctor', '--dry-run')
        dep = next(d for d in data['deps'] if d['name'] == 'visualization')
        self.assertEqual(dep['issues'], [])
        self.assertEqual(dep['agent_copies'], [{'path': str(copy), 'agent': 'claude-code', 'identical': True}])
        self.assertFalse(any('visualization:' in d for d in data['diagnostics']))
        result = subprocess.run([sys.executable, str(SCRIPT), 'status', '--dry-run'], env=self.env, cwd=self.home, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, '')
        self.assertIn('1 identical agent copy', result.stdout)

    def test_divergent_agent_copy_is_diagnosed(self):
        self.skill('visualization')
        copy = self.skill('visualization', root='.claude/skills', desc='Different')
        data = self.data('doctor', '--dry-run', code=1)
        dep = next(d for d in data['deps'] if d['name'] == 'visualization')
        self.assertIn('divergent', dep['issues'])
        self.assertEqual(dep['agent_copies'], [{'path': str(copy), 'agent': 'claude-code', 'identical': False}])
        self.assertTrue(any(str(copy) in d and 'claude-code' in d and 'divergent' in d for d in data['diagnostics']))

    def test_update_identical_agent_copy_and_postvalidation(self):
        spec = importlib.util.spec_from_file_location('copy_update_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        canonical = self.skill('visualization')
        for name in NAMES:
            if name != 'visualization':
                self.skill(name)
        copy = self.skill('visualization', root='.claude/skills')
        lock = self.home / '.agents/.skill-lock.json'
        lock.write_text(json.dumps({'skills': {'visualization': {'source': 'atlassian-labs/data-visualization-skill', 'skillFolderHash': 'old', 'skillPath': 'skills/v/SKILL.md'}}}), encoding='utf-8')
        with mock.patch.dict(os.environ, self.env, clear=True):
            module.collect(no_probes=True)
            tree = {'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'new'}]}
            def run(command):
                self.assertEqual(command, ['npx', 'skills@latest', 'update', 'visualization', '-g', '-y'])
                (canonical / 'SKILL.md').write_text((canonical / 'SKILL.md').read_text(encoding='utf-8') + 'updated\n', encoding='utf-8')
                return 0
            output, error = io.StringIO(), io.StringIO()
            with mock.patch.object(module, 'manager_check', return_value=None), mock.patch.object(module, 'fetch_tree', return_value=tree), mock.patch.object(module, 'run_command', side_effect=run), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = module.main(['update', '--json'])
            self.assertEqual(code, 1)
            self.assertEqual(error.getvalue(), '')
            item = next(d for d in json.loads(output.getvalue())['deps'] if d['name'] == 'visualization')
            self.assertEqual(item['status'], 'failed')
            self.assertIn('divergent', item['reason'])
            self.assertIn(str(copy), item['reason'])
            self.assertIn('claude-code', item['reason'])
            self.assertTrue(copy.is_dir())

    def test_update_restores_missing_discovery_link(self):
        spec = importlib.util.spec_from_file_location('link_update_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        canonical = self.skill('visualization')
        for name in NAMES:
            if name != 'visualization':
                self.skill(name)
        link = self.home / '.claude/skills/visualization'
        self.link_dir(link, canonical)
        lock = self.home / '.agents/.skill-lock.json'
        lock.write_text(json.dumps({'skills': {'visualization': {'source': 'atlassian-labs/data-visualization-skill', 'skillFolderHash': 'old', 'skillPath': 'skills/v/SKILL.md'}}}), encoding='utf-8')
        before = lock.read_bytes()
        with mock.patch.dict(os.environ, self.env, clear=True):
            module.collect(no_probes=True)
            def run(command):
                self.assertEqual(command, ['npx', 'skills@latest', 'update', 'visualization', '-g', '-y'])
                if getattr(os.path, 'isjunction', lambda _: False)(link):
                    os.rmdir(link)
                else:
                    link.unlink()
                return 0
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(module, 'manager_check', return_value=None), mock.patch.object(module, 'fetch_tree', return_value={'tree': [{'path': 'skills/v', 'type': 'tree', 'sha': 'new'}]}), mock.patch.object(module, 'run_command', side_effect=run), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = module.main(['update', '--json'])
        self.assertEqual(code, 1)
        self.assertEqual(err.getvalue(), '')
        item = next(d for d in json.loads(out.getvalue())['deps'] if d['name'] == 'visualization')
        self.assertEqual(item['status'], 'failed')
        self.assertEqual(link.resolve(), canonical.resolve())
        self.assertEqual(lock.read_bytes(), before)
        metadata = json.loads((Path(item['backup']) / 'metadata.json').read_text(encoding='utf-8'))
        self.assertTrue(any(x['path'] == str(link) for x in metadata['links']))

    def test_hash_scope_is_reported(self):
        self.skill('visualization')
        dep = next(d for d in self.data('status', '--dry-run')['deps'] if d['name'] == 'visualization')
        self.assertIn('credential', dep['hash_scope'].lower())
        self.assertIn('symlink', dep['hash_scope'].lower())
        self.assertIn('.git', dep['hash_scope'])

    def test_canonical_copy_is_not_stub_when_claude_copy_is_stub(self):
        canonical = self.skill('ui-ux-pro-max')
        stub = self.skill('ui-ux-pro-max', root='.claude/skills', desc='Catalog-only listing')
        data = self.data('doctor', '--dry-run', code=1)
        dep = next(d for d in data['deps'] if d['name'] == 'ui-ux-pro-max')
        self.assertEqual(dep['resolved_path'], str(canonical.resolve()))
        self.assertEqual(dep['status'], 'ok')
        self.assertTrue(any(str(stub) in issue and 'claude-code' in issue and 'stub' in issue for issue in data['diagnostics']))

    def test_package_versions_are_not_duplicates(self):
        root = 'AppData/Local/pnpm/store/v11/links/@/gentle-pi'
        self.skill('gentle-ui-design', root=root + '/old/hash/node_modules/gentle-pi/skills')
        self.skill('gentle-ui-design', root=root + '/new/hash/node_modules/gentle-pi/skills')
        dep = next(d for d in self.data('status', '--dry-run')['deps'] if d['name'] == 'gentle-ui-design')
        self.assertEqual(dep['versions_found'], 2)
        self.assertNotIn('duplicate', dep['issues'])

    def test_external_missing_discovery_is_informational(self):
        self.skill('visualization')
        data = self.data('doctor', '--dry-run', code=1)
        dep = next(d for d in data['deps'] if d['name'] == 'visualization')
        self.assertFalse(dep['native_discovery']['claude-code'])
        self.assertFalse(any('visualization: missing claude-code discovery' in d for d in data['diagnostics']))

    def test_doctor_reports_broken_discovery_link(self):
        link = self.home / '.claude/skills/visualization'
        self.link_dir(link, self.home / 'missing-target')
        data = self.data('doctor', '--dry-run', code=1)
        self.assertTrue(any(str(link) in issue and 'broken' in issue and 'claude-code' in issue for issue in data['diagnostics']))

    def test_doctor_warns_when_playwright_is_fallback(self):
        config = self.home / '.pi/agent/mcp.json'
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'mcpServers': {'playwright': {}}}), encoding='utf-8')
        data = self.data('doctor', '--dry-run', code=1)
        self.assertTrue(any('pi' in warning and 'fallback' in warning for warning in data['warnings']))
        self.assertFalse(any('chrome-devtools-mcp: pi' in issue for issue in data['diagnostics']))

    def test_project_tool_in_dependencies_is_still_discovered(self):
        (self.home / '.git').mkdir()
        (self.home / 'package.json').write_text(json.dumps({'dependencies': {'@playwright/test': '1'}}), encoding='utf-8')
        result = self.data('status', '--dry-run')
        tool = next(t for t in result['tools'] if t['name'] == '@playwright/test')
        self.assertTrue(tool['status'].startswith('configured'), tool)

    def test_project_tools_and_playwright_mcp(self):
        default = self.data('status', '--dry-run')
        tools = {t['name']: t for t in default['tools']}
        self.assertEqual(tools['@playwright/test']['status'], 'project-level (no project detected)')
        self.assertIn('playwright', tools)
        project = self.home / 'project'
        project.mkdir()
        (project / 'package.json').write_text(json.dumps({'devDependencies': {'@playwright/test': '1'}}), encoding='utf-8')
        selected = self.data('status', '--dry-run', '--project', str(project))
        self.assertEqual(next(t for t in selected['tools'] if t['name'] == '@playwright/test')['status'], 'configured (package.json)')

    def test_project_autodetection_for_status_and_doctor(self):
        repo = self.home / 'repo'
        frontend = repo / 'frontend'
        frontend.mkdir(parents=True)
        (repo / '.git').mkdir()
        package = frontend / 'package.json'
        package.write_text(json.dumps({'devDependencies': {'@playwright/test': '1', '@axe-core/playwright': '1'}}), encoding='utf-8')
        for command in ('status', 'doctor'):
            for cwd, root, paths, expected in (
                (frontend, repo, ['frontend/package.json'], 'configured (frontend/package.json)'),
                (self.home, None, [], 'project-level (no project detected)'),
            ):
                result = subprocess.run([sys.executable, str(SCRIPT), command, '--json', '--dry-run'], env=self.env, cwd=cwd, text=True, capture_output=True)
                self.assertEqual(result.returncode, 1 if command == 'doctor' else 0)
                self.assertEqual(result.stderr, '')
                data = json.loads(result.stdout)
                self.assertEqual(data['project_root'], str(root.resolve()) if root else None)
                self.assertEqual(data['package_json_paths'], paths)
                for name in ('@playwright/test', '@axe-core/playwright'):
                    self.assertEqual(next(t for t in data['tools'] if t['name'] == name)['status'], expected)
        package.unlink()
        result = subprocess.run([sys.executable, str(SCRIPT), 'status', '--json', '--dry-run'], env=self.env, cwd=repo, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, '')
        data = json.loads(result.stdout)
        self.assertEqual(data['project_root'], str(repo.resolve()))
        self.assertEqual(data['package_json_paths'], [])
        for name in ('@playwright/test', '@axe-core/playwright'):
            self.assertEqual(next(t for t in data['tools'] if t['name'] == name)['status'], 'not found in project')
        self.assertEqual(set(repo.iterdir()), {repo / '.git', frontend})

    def test_fake_home_disables_cli_probes_for_status_and_doctor(self):
        self.env.pop('RTB_UI_AUDIT_NO_PROBES', None)
        for command in ('status', 'doctor'):
            result = self.run_cli(command, '--dry-run')
            self.assertEqual(result.returncode, 1 if command == 'doctor' else 0)
            self.assertEqual(result.stderr, '')
            data = json.loads(result.stdout)
            self.assertTrue(data['probes_disabled'])
            for tool in data['tools']:
                if 'agents' in tool:
                    self.assertEqual(tool['agents']['codex'], 'unknown (probes disabled)')
                    self.assertEqual(tool['agents']['claude-code'], 'unknown (probes disabled)')
            self.assertEqual(list(self.home.iterdir()), [])

    def test_mcp_keys_only_and_disabled_probes(self):
        p = self.home / '.pi/agent/mcp.json'
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({'mcpServers': {'chrome-devtools': {'secret': 'NEVER_PRINT'}}}), encoding='utf-8')
        result = self.run_cli('status', '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('NEVER_PRINT', result.stdout)
        tool = next(t for t in json.loads(result.stdout)['tools'] if t['name'] == 'chrome-devtools-mcp')
        self.assertEqual(tool['agents']['pi'], 'configured')
        self.assertEqual(tool['agents']['codex'], 'unknown (probes disabled)')

if __name__ == '__main__':
    unittest.main()
