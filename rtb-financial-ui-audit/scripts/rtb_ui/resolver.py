"""Dependency discovery and validation."""
import glob
import json
import os
from pathlib import Path
import shutil
import re

from .hashing import content_hash, QUERY_SECRET_PATTERN
from .paths import AGENT_CLI, expand_path
from .state import read_json


def read_lock(home):
    path = home / '.agents' / '.skill-lock.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f'Invalid skill lock: {exc}') from exc
    if not isinstance(data, dict) or not isinstance(data.get('skills', {}), dict):
        raise ValueError('Invalid skill lock: expected an object with a skills object')
    skills = data.get('skills', {})
    if any(not isinstance(entry, dict) for entry in skills.values()):
        raise ValueError('Invalid skill lock: skill entries must be objects')
    return skills


def frontmatter(path, name, aliases):
    try:
        text = (path / 'SKILL.md').read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return ['missing SKILL.md']
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return ['invalid frontmatter']
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == '---')
    except StopIteration:
        return ['invalid frontmatter']
    fields = {}
    for line in lines[1:end]:
        if line and not line[0].isspace() and ':' in line:
            key, value = line.split(':', 1)
            fields[key] = value.strip().strip('"\'')
    issues = []
    if fields.get('name') not in [name] + aliases:
        issues.append('invalid name')
    desc = fields.get('description', '')
    if desc in ('|', '>', '|-', '>-'):
        index = next(i for i, line in enumerate(lines[1:end], 1) if line.startswith('description:'))
        desc = ' '.join(line.strip() for line in lines[index + 1:end] if line.startswith((' ', '\t')))
    if not desc:
        issues.append('missing description')
    if 'catalog-only' in desc.lower():
        issues.append('stub')
    return issues


def agent_visibility(name, aliases, manifest, home):
    result = {}
    for agent, roots in manifest['agent_discovery'].items():
        locations = []
        broken_links = []
        for root in roots:
            expanded = expand_path(root, home)
            if expanded:
                for candidate in [name] + aliases:
                    p = Path(expanded) / candidate
                    if (p / 'SKILL.md').is_file():
                        locations.append(str(p))
                    elif (p.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(p)) and not p.exists():
                        broken_links.append(str(p))
        result[agent] = {'visible': bool(locations), 'locations': locations, 'broken_links': broken_links, 'cli_available': bool(shutil.which(AGENT_CLI[agent]))}
    return result


def package_version_dir(path):
    """Return the package version directory name for a node_modules location."""
    parts = Path(path).parts
    for index, part in enumerate(parts):
        if part == 'node_modules' and index >= 2:
            return parts[index - 2]
    return str(path)


def resolve_dependency(dep, manifest, home, lock, baselines, baseline_paths=None):
    name = dep['name']; aliases = dep.get('aliases', [])
    paths = []
    for template in manifest['candidate_locations'] + dep.get('candidate_locations', []):
        for alias in [name] + aliases:
            expanded = expand_path(template.replace('{name}', alias), home)
            if expanded:
                for value in sorted(glob.glob(expanded)):
                    p = Path(value)
                    if p.is_dir() and p not in paths:
                        paths.append(p)
    # Standard directories precede package versions; package candidates are newest first.
    package = [p for p in paths if 'node_modules' in p.parts]
    standard = [p for p in paths if p not in package]
    package.sort(key=lambda p: (p.parents[4].stat().st_mtime, str(p)), reverse=True)
    paths = standard + package
    locations = []; issues = []; hashes = {}; targets = set()
    for p in paths:
        target = p.resolve()
        link = str(target) if p.is_symlink() or str(target) != str(p.absolute()) else None
        try:
            digest = content_hash(target)
            validation = frontmatter(target, name, aliases)
        except OSError:
            digest = None; validation = ['unreadable']
        locations.append({'path': str(p), 'resolved_path': str(target), 'link_target': link, 'hash': digest, 'issues': validation})
        targets.add(str(target))
        if digest:
            hashes[str(target)] = digest
        for issue in validation:
            if issue not in issues:
                issues.append(issue)
    if not locations:
        issues.append('missing')
    comparable = [loc for loc in locations if 'node_modules' not in Path(loc['path']).parts]
    if len({loc['hash'] for loc in comparable if loc['hash']}) > 1:
        issues.append('divergent')
    selected = locations[0] if locations else None
    digest = selected['hash'] if selected else None
    modified = bool(digest and name in baselines and baselines[name] != digest)
    notes = []
    rebaseline = False
    resolved_path = selected['resolved_path'] if selected else None
    package_name = dep.get('package')
    if digest and package_name and name not in lock and name in baselines:
        baseline_path = (baseline_paths or {}).get(name)
        if baseline_path is None:
            # Legacy state: the path the hash came from is unknown, so re-baseline instead of guessing.
            modified = False; rebaseline = True
            if baselines[name] != digest:
                notes.append(f'baseline path not recorded; re-baselined from package {package_name} ({package_version_dir(resolved_path)})')
        elif baseline_path != resolved_path:
            # A package upgrade moves the resolved path to a new package version directory.
            modified = False; rebaseline = True
            notes.append(f'updated by package {package_name} ({package_version_dir(resolved_path)})')
    if modified:
        issues.append('locally_modified')
    entry = lock.get(name, {})
    selected_issues = selected['issues'] if selected else ['missing']
    def safe_source(value):
        if not isinstance(value, str):
            return value
        value = re.sub(r'(https?://)[^/@\s]+@', r'\1[REDACTED]@', value, flags=re.I)
        return QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', value)
    result = {'name': name, 'required': dep['required'], 'status': selected_issues[0] if selected_issues else 'ok',
              'versions_found': len(package) if dep['install_method'] == 'gentle-pi-package' else None,
              'resolved_path': selected['resolved_path'] if selected else None,
              'link_target': selected['link_target'] if selected else None,
              'source': safe_source(entry.get('source', 'untracked')), 'sourceUrl': safe_source(entry.get('sourceUrl')),
              'commit': entry.get('commit'), 'skillFolderHash': entry.get('skillFolderHash'),
              'installedAt': entry.get('installedAt'), 'updatedAt': entry.get('updatedAt'),
              'hash': digest, 'hash_scope': 'Excludes .git, credential-like files and symlinked files',
              'locally_modified': modified, 'locations': locations,
              'notes': notes, 'rebaseline': rebaseline,
              'agents': agent_visibility(name, aliases, manifest, home), 'issues': issues}
    result['agent_copies'] = [
        {'path': loc['path'], 'agent': agent, 'identical': bool(digest and loc['hash'] == digest)}
        for loc in comparable if selected and loc['resolved_path'] != selected['resolved_path']
        for agent, visibility in result['agents'].items() if loc['path'] in visibility['locations']
    ]
    result['native_discovery'] = {agent: visibility['visible'] for agent, visibility in result['agents'].items()}
    return result
