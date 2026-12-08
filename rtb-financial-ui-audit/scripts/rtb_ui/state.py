"""Local maintenance state, locking, and logs."""
import datetime
import json
import os
import re
import tempfile

STATE_QUERY_SECRET_PATTERN = re.compile(r'(?i)([?&](?:auth|token|access_token|key|sig|password)=)[^&#\s]*')


def read_json(path, default):
    try:
        with path.open(encoding='utf-8') as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def write_state(state_dir, state):
    state_dir.mkdir(parents=True, exist_ok=True)
    def redact(value):
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                base = redact(key) if isinstance(key, str) else key
                unique = base
                suffix = 2
                while unique in result or (unique in value and unique != key):
                    unique = f'{base} #{suffix}'
                    suffix += 1
                result[unique] = redact(item)
            return result
        if isinstance(value, (list, tuple)):
            return [redact(item) for item in value]
        if isinstance(value, str):
            value = re.sub(r'(https?://)[^/?#@\s]+@', r'\1[REDACTED]@', value, flags=re.I)
            return STATE_QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', value)
        return value

    payload = json.dumps(redact(state), indent=2, sort_keys=True) + '\n'
    destination = state_dir / 'state.json'
    target = destination.resolve()
    if target.is_relative_to(state_dir.resolve()) and os.access(target.parent, os.W_OK):
        destination = target
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=destination.parent, delete=False) as stream:
            temp_path = stream.name
            stream.write(payload)
        os.replace(temp_path, destination)
    finally:
        if temp_path is not None and os.path.exists(temp_path):
            os.unlink(temp_path)


def record_baseline(state, name, digest):
    state.setdefault('baselines', {})[name] = digest
    state.setdefault('tracked_baselines', {})[name] = digest


def process_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def maintenance_lock(state_dir, alive=None):
    if alive is None:
        alive = process_alive
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / 'lock'

    def create():
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return None
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'pid': os.getpid(), 'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()}, stream)
        return path

    acquired = create()
    if acquired:
        return acquired
    try:
        if datetime.datetime.now().timestamp() - path.stat().st_mtime <= 7200:
            return None
    except FileNotFoundError:
        return create()
    guard = state_dir / 'lock.reclaim'
    fd = os.open(guard, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None
        try:
            if datetime.datetime.now().timestamp() - path.stat().st_mtime <= 7200:
                return None
            owner = read_json(path, {})
            pid = owner.get('pid') if isinstance(owner, dict) else None
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and alive(pid):
                return None
            path.unlink()
        except FileNotFoundError:
            pass
        return create()
    finally:
        os.close(fd)


def append_log(state_dir, name, status, stamp):
    log = state_dir / 'logs' / 'maintenance.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'timestamp': stamp, 'name': name, 'status': status}) + '\n')
