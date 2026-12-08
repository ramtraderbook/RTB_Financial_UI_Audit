"""Local maintenance state, locking, and logs."""
import datetime
import json
import os

from .hashing import QUERY_SECRET_PATTERN


def read_json(path, default):
    try:
        with path.open(encoding='utf-8') as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def write_state(state_dir, state):
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / 'state.json').write_text(QUERY_SECRET_PATTERN.sub(r'\1[REDACTED]', json.dumps(state, indent=2, sort_keys=True)) + '\n', encoding='utf-8')


def record_baseline(state, name, digest):
    state.setdefault('baselines', {})[name] = digest
    state.setdefault('tracked_baselines', {})[name] = digest


def process_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return True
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
    locked = False
    try:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            return None
        try:
            try:
                if datetime.datetime.now().timestamp() - path.stat().st_mtime <= 7200:
                    return None
                owner = read_json(path, {})
                if not isinstance(owner, dict) or alive(owner.get('pid')):
                    return None
                path.unlink()
            except FileNotFoundError:
                pass
            return create()
        finally:
            if os.name != 'nt':
                guard.unlink(missing_ok=True)
    finally:
        os.close(fd)
        if locked and os.name == 'nt':
            try:
                guard.unlink(missing_ok=True)
            except PermissionError:
                pass


def append_log(state_dir, name, status, stamp):
    log = state_dir / 'logs' / 'maintenance.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'timestamp': stamp, 'name': name, 'status': status}) + '\n')
