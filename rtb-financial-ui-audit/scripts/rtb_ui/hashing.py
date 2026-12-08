"""Content hashing and sensitive-value redaction."""
import hashlib
import os
from pathlib import Path
import re

QUERY_SECRET_PATTERN = re.compile(r'(?i)([?&](?:auth|token|access_token|key|sig|password)=)[^&#\s"\']*')
SECRET_PATTERN = re.compile(r'(?i)bearer\s+\S+|(?:key|token|password)\s*=\s*\S+|(?:ghp_|gho_|github_pat_|sk-)[A-Za-z0-9_\-]+|[A-Za-z0-9_+/=-]{20,}')


def excluded_entry(path):
    name = path.name.lower()
    return (path.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(path)
            or name == '.git' or name == 'auth.json' or name == '.env'
            or name.startswith('.env.') or name.endswith(('.pem', '.key', '.p12', '.pfx')))


def content_hash(path):
    """Hash framed paths and bytes; exclude .git, credential-like files and symlinked files."""
    digest = hashlib.sha256()

    def raise_scan_error(error):
        raise error

    for root, dirs, files in os.walk(path, followlinks=False, onerror=raise_scan_error):
        dirs[:] = sorted(d for d in dirs if not excluded_entry(Path(root) / d))
        for name in sorted(files):
            file = Path(root) / name
            if excluded_entry(file):
                continue
            rel = file.relative_to(path).as_posix().encode('utf-8')
            data = file.read_bytes()
            digest.update(len(rel).to_bytes(8, 'big')); digest.update(rel)
            digest.update(len(data).to_bytes(8, 'big')); digest.update(data)
    return digest.hexdigest()


def redact_lock_entry(value, key=''):
    if isinstance(key, str) and key.lower() in {'password', 'token', 'secret', 'auth', 'access_token', 'api_key', 'key'}:
        return '[REDACTED]'
    if isinstance(value, dict):
        return {k: redact_lock_entry(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_lock_entry(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r'(https?://)[^/@\s]+@', r'\1[REDACTED]@', value, flags=re.I)
        value = QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', value)
        if key not in ('commit', 'skillFolderHash'):
            value = SECRET_PATTERN.sub('[REDACTED]', value)
    return value
