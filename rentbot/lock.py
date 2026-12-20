"""'Is a search running?' — a lock file holding the search's process id.

A lock left behind by a search that was killed (e.g. its console window was closed) is ignored,
because its process is no longer alive.
"""
from __future__ import annotations

import os
import sys

from .config import DATA

LOCK = DATA / "run.lock"


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)  # POSIX only: signal 0 just checks the process exists
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def running() -> bool:
    try:
        pid = int(LOCK.read_text().split()[0])
    except (FileNotFoundError, ValueError, IndexError):
        return False
    return pid_alive(pid)


def acquire() -> bool:
    """Take the lock for this process. False if another live search holds it."""
    DATA.mkdir(exist_ok=True)
    if running():
        return False
    LOCK.write_text(str(os.getpid()))
    return True


def release() -> None:
    try:
        if LOCK.read_text().split()[0] == str(os.getpid()):
            LOCK.unlink()
    except (FileNotFoundError, IndexError):
        pass
