"""Portable paths and discovery roots."""
import os
from pathlib import Path

from .state import read_json

MANIFEST = Path(__file__).resolve().parents[2] / 'manifest' / 'dependencies.json'
AGENT_CLI = {'codex': 'codex', 'claude-code': 'claude', 'pi': 'pi', 'gentle-shell': 'gentle-shell'}


def user_home():
    return Path(os.environ.get('RTB_UI_AUDIT_USER_HOME') or Path.home())


def expand_path(template, home):
    if template.startswith('~/'):
        return str(home / template[2:])
    if template.startswith('$PI_CODING_AGENT_DIR/'):
        root = os.environ.get('PI_CODING_AGENT_DIR')
        return str(Path(root) / template.split('/', 1)[1]) if root else ''
    return template


def read_lock(home):
    return read_json(home / '.agents' / '.skill-lock.json', {}).get('skills', {})


def same_real_path(first, second):
    return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))
