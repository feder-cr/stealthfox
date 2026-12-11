#!/usr/bin/env python3
"""Run a command under a memory guard: the evidence of a machine that ran out of memory, instead of a job that stops answering.

Usage:
    python scripts/e2e_memory_guard.py --log PATH [--every 10] [--floor-mb 1536] -- CMD ARGS...

CMD runs as a child, with the stdin, stdout and stderr of the guard. A thread samples the memory at the start and then every --every seconds, and writes to
the log (with a flush, so that a kill of the whole job leaves the lines written so far): the UTC time, the available and the total memory, and the ten
processes with the most resident memory. The guard keeps the lowest available memory it saw and the largest process it saw.

When the available memory falls under --floor-mb the machine is not able to run the child any more, and the guard turns that into a red with its proof:
it writes `LOW MEMORY` and the whole list of the processes, ends the whole tree of the child, writes the pids it ended, says on stderr what it saw and
exits with 3. When the child ends by itself the guard writes the summary (the lowest available memory with its time, hence the most memory used, and the
largest process) and exits with the code of the child (a child ended by a signal gives 128 plus the signal).

Why it exists: e2e run 48707505879, job 149722355039 (`e2e (windows, part 2)`) went past the 40 minutes of the job and the machine stopped answering, for
a reason no evidence can tell (a machine with no memory left is one way it happens). The step `Run this part of the e2e` was still in_progress when the job
ended, its log never existed and the steps with `if: always()` (the watchdog, the junit, the evidence upload) never started: no evidence at all. With this
guard in front of the run, and a step timeout under the one of the job, a machine without memory is a red with a log, and a stuck part still leaves the evidence.

Linux ends the tree by walking `PPid` in /proc: the engine is the leader of its own process group, so `killpg` does not reach it. Windows uses
`taskkill /T /F`. Only the standard library, Python 3.11 or newer.
"""
from __future__ import annotations

import csv
import datetime
import io
import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

EXIT_LOW_MEMORY = 3
TOP = 10
MB = 1024 * 1024
#: How long the guard waits for the processes it ended to be gone (a poll of an event, not a verdict: the log says which ones were still there).
GONE_DEADLINE_S = 10.0

HOW = ("how to fix: free the memory that the largest process named here holds, lower the number of browsers at once (`-n`), "
       "or run the part on a machine with more memory")
RULE = ("rule: an e2e run that cannot get memory ends red with its evidence and not by the timeout of the job (e2e run 48707505879, job 149722355039, "
        "no log and no evidence)")


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int | None
    name: str
    mb: float


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- parsing (the same on every system, so that the tests read the real formats)

def parse_meminfo(text: str) -> tuple[float, float]:
    """(available MB, total MB) from the text of /proc/meminfo (MemAvailable and MemTotal, in kB)."""
    values = {}
    for line in text.splitlines():
        match = re.match(r"(MemAvailable|MemTotal):\s+(\d+)\s*kB", line)
        if match:
            values[match.group(1)] = int(match.group(2)) / 1024
    if "MemAvailable" not in values or "MemTotal" not in values:
        raise ValueError("MemAvailable or MemTotal missing in the text of /proc/meminfo")
    return values["MemAvailable"], values["MemTotal"]


def parse_status(text: str, pid: int) -> Proc:
    """The Proc of the text of /proc/<pid>/status (Name, PPid, VmRSS in kB; a kernel thread has no VmRSS and counts 0)."""
    fields = {}
    for line in text.splitlines():
        key, _, value = line.partition(":")
        fields[key] = value.strip()
    rss = re.match(r"(\d+)", fields.get("VmRSS", ""))
    return Proc(pid=pid, ppid=int(fields["PPid"]), name=fields.get("Name", "?"), mb=int(rss.group(1)) / 1024 if rss else 0.0)


def parse_tasklist(text: str) -> list[Proc]:
    """The Procs of the output of `tasklist /fo csv /nh`: "Image Name","PID","Session Name","Session#","Mem Usage" (the memory is like "123,456 K", with the
    separator and the unit of the language of the system, so only its digits are read)."""
    found = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 5 or not row[1].strip().isdigit():
            continue
        digits = re.sub(r"\D", "", row[4])
        found.append(Proc(pid=int(row[1]), ppid=None, name=row[0], mb=int(digits) / 1024 if digits else 0.0))
    return found


def parse_stat_state(text: str) -> str:
    """The state letter of the text of /proc/<pid>/stat: the name is in brackets and may hold spaces and brackets, so the state follows the last bracket."""
    return text.rsplit(")", 1)[1].split()[0]


def descendants(root: int, procs: list[Proc]) -> list[int]:
    """The pids below `root` (children, grandchildren, ...), found by PPid, not including `root`."""
    children: dict[int, list[int]] = {}
    for proc in procs:
        children.setdefault(proc.ppid, []).append(proc.pid)
    found, queue = [], [root]
    while queue:
        for child in children.get(queue.pop(), []):
            found.append(child)
            queue.append(child)
    return found


def taskkill_pids(output: str) -> list[int]:
    """The pids that `taskkill /T /F` ended: the first PID of each line (`The process with PID 6004 (child process of PID 5252) has been terminated.` names the
    parent after the process, and the parent is not ended by that line)."""
    seen = []
    for line in output.splitlines():
        match = re.search(r"\bPID\s+(\d+)", line)
        if match and int(match.group(1)) not in seen:
            seen.append(int(match.group(1)))
    return seen


# --------------------------------------------------------------------------- the machine

def read_memory() -> tuple[float, float]:
    """(available MB, total MB) of the machine."""
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise OSError("GlobalMemoryStatusEx failed, error %d" % ctypes.GetLastError())
        return status.ullAvailPhys / MB, status.ullTotalPhys / MB
    with open("/proc/meminfo", encoding="utf-8") as handle:
        return parse_meminfo(handle.read())


def list_processes() -> list[Proc]:
    """Every process with its resident memory (Linux: /proc/<pid>/status; Windows: tasklist, which has no parent)."""
    if sys.platform == "win32":
        done = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=60, errors="replace")
        if done.returncode != 0:
            raise OSError("tasklist exited %d: %s" % (done.returncode, done.stderr.strip()))
        return parse_tasklist(done.stdout)
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/status" % entry, encoding="utf-8", errors="replace") as handle:
                found.append(parse_status(handle.read(), int(entry)))
        except (OSError, ValueError, KeyError):
            continue  # the process ended while it was read
    return found


def pid_is_gone(pid: int) -> bool:
    """True when the process does not exist or is a zombie that only waits to be reaped."""
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, 0, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.GetLastError() == 87  # ERROR_INVALID_PARAMETER: there is no such pid (access denied means it is there)
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0  # WAIT_OBJECT_0: it has exited
        finally:
            kernel32.CloseHandle(handle)
    try:
        with open("/proc/%d/stat" % pid, encoding="utf-8", errors="replace") as handle:
            return parse_stat_state(handle.read()) in ("Z", "X")
    except FileNotFoundError:
        return True
    except OSError:
        return False


def kill_tree(root: int) -> list[int]:
    """End the process `root` and everything below it; return the pids that were ended."""
    if sys.platform == "win32":
        done = subprocess.run(["taskkill", "/T", "/F", "/PID", str(root)], capture_output=True, text=True, timeout=60, errors="replace")
        return sorted(set(taskkill_pids(done.stdout + done.stderr)) | {root})
    # Freeze what is there first, and look again: a process that forks between the look and the kill must be in the set, and the tree must stay linked by
    # PPid (a child of a killed parent would go to init and be lost to the walk). Then kill all at once.
    seen: set[int] = set()
    for _ in range(50):
        found = {root} | set(descendants(root, list_processes()))
        new = found - seen
        if not new:
            break
        for pid in new:
            try:
                os.kill(pid, signal.SIGSTOP)
            except OSError:
                pass
        seen |= new
    for pid in seen:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return sorted(seen)


def wait_gone(pids: list[int]) -> list[int]:
    """The pids that are still there after GONE_DEADLINE_S (a zombie is gone)."""
    deadline = time.monotonic() + GONE_DEADLINE_S
    left = [pid for pid in pids if not pid_is_gone(pid)]
    while left and time.monotonic() < deadline:
        time.sleep(0.05)
        left = [pid for pid in left if not pid_is_gone(pid)]
    return left


# --------------------------------------------------------------------------- the guard

class Guard:
    def __init__(self, log_path: str, every: float, floor_mb: float, child: subprocess.Popen):
        self.every = every
        self.floor_mb = floor_mb
        self.child = child
        self.stop = threading.Event()
        self.tripped = threading.Event()
        self.lock = threading.Lock()
        self.min_available: tuple[float, str] | None = None
        self.total = 0.0
        self.largest: tuple[Proc, str] | None = None
        self.log = open(log_path, "a", encoding="utf-8")
        self.thread = threading.Thread(target=self.run, name="e2e-memory-guard", daemon=True)

    def write(self, line: str) -> None:
        with self.lock:
            self.log.write(line + "\n")
            self.log.flush()

    def run(self) -> None:
        while True:
            try:
                self.sample()
            except Exception as error:  # a reading that fails is in the log and the guard goes on
                self.write("%s ERROR reading the machine: %s: %s" % (utc_now(), type(error).__name__, error))
            if self.tripped.is_set() or self.stop.wait(self.every):
                return

    def sample(self) -> None:
        now = utc_now()
        available, total = read_memory()
        self.total = total
        if self.min_available is None or available < self.min_available[0]:
            self.min_available = (available, now)
        self.write("%s available %.0f MB of %.0f MB" % (now, available, total))
        try:
            procs = sorted(list_processes(), key=lambda proc: proc.mb, reverse=True)
        except Exception as error:
            self.write("%s ERROR reading the processes: %s: %s" % (now, type(error).__name__, error))
            procs = []
        for proc in procs[:TOP]:
            self.write("  pid %d  %-32s %8.0f MB" % (proc.pid, proc.name, proc.mb))
        if procs and (self.largest is None or procs[0].mb > self.largest[0].mb):
            self.largest = (procs[0], now)
        if available < self.floor_mb:
            self.trip(now, available, procs)

    def trip(self, now: str, available: float, procs: list[Proc]) -> None:
        self.write("%s LOW MEMORY: available %.0f MB is under the floor of %.0f MB" % (now, available, self.floor_mb))
        self.write("all the processes, by resident memory:")
        for proc in procs:
            self.write("  pid %d  %-32s %8.0f MB" % (proc.pid, proc.name, proc.mb))
        ended = kill_tree(self.child.pid)
        self.write("%s ended the tree of pid %d: pids %s" % (utc_now(), self.child.pid, " ".join(str(pid) for pid in ended)))
        left = wait_gone(ended)
        self.write("%s still alive after the end: %s" % (utc_now(), " ".join(str(pid) for pid in left)) if left
                   else "%s every pid of the tree is gone" % utc_now())
        largest = procs[0] if procs else None
        sys.stderr.write("e2e memory guard: available %.0f MB under the floor of %.0f MB at %s, largest process %s, the tree of pid %d ended, "
                         "the whole list in %s; %s; %s\n"
                         % (available, self.floor_mb, now, "%s (pid %d) %.0f MB" % (largest.name, largest.pid, largest.mb) if largest else "unknown",
                            self.child.pid, self.log.name, HOW, RULE))
        sys.stderr.flush()
        self.tripped.set()

    def summary(self) -> None:
        if self.min_available:
            low, at = self.min_available
            self.write("SUMMARY lowest available memory %.0f MB at %s; most memory used %.0f MB of %.0f MB" % (low, at, self.total - low, self.total))
        else:
            self.write("SUMMARY no sample was read")
        if self.largest:
            proc, at = self.largest
            self.write("SUMMARY largest process %s (pid %d) %.0f MB at %s" % (proc.name, proc.pid, proc.mb, at))


def exit_code_of(returncode: int) -> int:
    return 128 - returncode if returncode < 0 else returncode


def main(argv: list[str]) -> int:
    if "--" not in argv:
        sys.stderr.write("e2e memory guard: no command after `--`; usage: python scripts/e2e_memory_guard.py --log PATH [--every 10] [--floor-mb 1536] -- CMD ARGS...; "
                         "how to fix: put the command of the run after `--`; %s\n" % RULE)
        return 2
    split = argv.index("--")
    options, command = argv[:split], argv[split + 1:]
    log_path, every, floor_mb = None, 10.0, 1536.0
    try:
        i = 0
        while i < len(options):
            name = options[i]
            if name == "--log":
                log_path = options[i + 1]
            elif name == "--every":
                every = float(options[i + 1])
            elif name == "--floor-mb":
                floor_mb = float(options[i + 1])
            else:
                raise ValueError("unknown option %s" % name)
            i += 2
    except (IndexError, ValueError) as error:
        sys.stderr.write("e2e memory guard: bad options (%s); usage: python scripts/e2e_memory_guard.py --log PATH [--every 10] [--floor-mb 1536] -- CMD ARGS...; "
                         "how to fix: give --log PATH, and a number to --every and --floor-mb; %s\n" % (error, RULE))
        return 2
    if log_path is None or not command or every <= 0:
        sys.stderr.write("e2e memory guard: --log PATH, a command after `--` and an --every over 0 are needed; how to fix: "
                         "python scripts/e2e_memory_guard.py --log PATH -- CMD ARGS...; %s\n" % RULE)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    child = subprocess.Popen(command)
    guard = Guard(log_path, every, floor_mb, child)
    guard.write("%s started pid %d: %s (every %g s, floor %g MB)" % (utc_now(), child.pid, " ".join(command), every, floor_mb))
    guard.thread.start()
    returncode = child.wait()
    guard.stop.set()
    guard.thread.join()
    if guard.tripped.is_set():
        guard.summary()
        guard.log.close()
        return EXIT_LOW_MEMORY
    guard.write("%s the command ended with code %d" % (utc_now(), returncode))
    guard.summary()
    guard.log.close()
    return exit_code_of(returncode)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
