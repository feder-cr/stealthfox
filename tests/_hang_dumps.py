"""What a process of a session that should have ended was doing, saved before the test fails on it (tests/_session_end.py, `ensure_ended`).

In the e2e round of playwright PR 626 (run 47733526136, Windows part 2) a session did not end within 30 s of its close: the reaper of its launch had not
finished and `firefox.exe` (pid 8748) was alive. The test failed with the pid and nothing else: the process was killed with the job, and no one could say
where it was stuck. Now, before the test fails, every process that is left is read where it is:

* Windows: a minidump of the process (`dbghelp!MiniDumpWriteDump`, the threads with their stacks and the modules), `<pid>-<name>.dmp`;
* Linux: gdb attached to the process (a descendant of the test, so the runner's ptrace scope lets it), the backtrace of every thread, `<pid>-<name>.gdb.txt`.

The files go to `$RUNNER_TEMP/invpw-evidence/hangs/<test>/`, the folder the e2e jobs upload. Best effort: nothing here raises, nothing here decides a test;
the test fails on the hang as before, and its message says what was saved.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

#: The folder under `$RUNNER_TEMP` the e2e workflows upload, and the part of it for hangs.
EVIDENCE_FOLDER = "invpw-evidence"
HANGS = "hangs"
#: How long gdb may take to attach and print every thread.
GDB_TIMEOUT_S = 120
GDB_COMMANDS = ("set pagination off", "set width 0", "info threads", "thread apply all bt", "detach")
#: MiniDumpWithHandleData | MiniDumpWithUnloadedModules | MiniDumpWithProcessThreadData | MiniDumpWithThreadInfo: the stacks, the modules and what each thread is.
MINIDUMP_TYPE = 0x00000004 | 0x00000020 | 0x00000100 | 0x00001000
#: PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | PROCESS_DUP_HANDLE, what MiniDumpWriteDump needs of the process.
PROCESS_ACCESS = 0x0400 | 0x0010 | 0x0040


def folder_name(text):
    """`text` as one folder name: 100 characters at most, so that a dump's path stays under Windows' 260 (MAX_PATH)."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")[:100] or "unnamed"


def evidence_folder():
    """`$RUNNER_TEMP/invpw-evidence/hangs/<the running test>` (pytest names it in PYTEST_CURRENT_TEST)."""
    base = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
    test = (os.environ.get("PYTEST_CURRENT_TEST") or "no-test").rsplit(" ", 1)[0]
    return Path(base) / EVIDENCE_FOLDER / HANGS / folder_name(test)


def _minidump(pid, target):
    """Windows: the minidump of `pid` in `target`. One line saying what was done."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dbghelp = ctypes.WinDLL("dbghelp", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    dbghelp.MiniDumpWriteDump.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_void_p)
    dbghelp.MiniDumpWriteDump.restype = wintypes.BOOL
    process = kernel32.OpenProcess(PROCESS_ACCESS, False, pid)
    if not process:
        return "pid %d: OpenProcess refused (error %d): no minidump" % (pid, ctypes.get_last_error())
    try:
        with open(str(target), "wb") as sink:
            ok = dbghelp.MiniDumpWriteDump(process, pid, msvcrt.get_osfhandle(sink.fileno()), MINIDUMP_TYPE, None, None, None)
            error = ctypes.get_last_error()
        if not ok:
            return "pid %d: MiniDumpWriteDump failed (error %d)" % (pid, error)
        return "pid %d: minidump %s (%d bytes)" % (pid, target.name, target.stat().st_size)
    finally:
        kernel32.CloseHandle(process)


def _gdb_text(pid, target):
    """Linux: gdb attached to `pid`, the backtrace of every thread in `target`. One line saying what was done."""
    found = shutil.which("gdb")
    if not found:
        return "pid %d: gdb is not installed: no backtrace" % pid
    argv = [found, "-batch", "-nx", "-p", str(pid)]
    for line in GDB_COMMANDS:
        argv += ["-ex", line]
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=GDB_TIMEOUT_S)
    target.write_bytes(done.stdout)
    return "pid %d: gdb exited %d, %d bytes of text in %s" % (pid, done.returncode, len(done.stdout), target.name)


def save(left):
    """For each (pid, name) of `left`, what it was doing, in `evidence_folder()`. -> one line for the test's message. Never raises."""
    try:
        if not left:
            return "nothing left to read"
        into = evidence_folder()
        into.mkdir(parents=True, exist_ok=True)
        said = []
        for pid, name in left:
            if not isinstance(pid, int):
                said.append("%r: no pid" % (name,))
                continue
            stem = "%d-%s" % (pid, folder_name(str(name)))
            try:
                if sys.platform == "win32":
                    said.append(_minidump(pid, into / (stem + ".dmp")))
                elif sys.platform.startswith("linux"):
                    said.append(_gdb_text(pid, into / (stem + ".gdb.txt")))
                else:
                    said.append("pid %d: no reader on %s" % (pid, sys.platform))
            except Exception as exc:  # best effort, per process
                said.append("pid %d: not read: %r" % (pid, exc))
        return "what they were doing, saved in %s: %s" % (into, "; ".join(said))
    except Exception as exc:  # the evidence is best effort: the test fails on the hang anyway
        return "the evidence of the hang was not saved: %r" % (exc,)
