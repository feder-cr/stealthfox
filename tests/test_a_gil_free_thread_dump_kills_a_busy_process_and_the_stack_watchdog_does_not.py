"""faulthandler's thread dump crashes a process whose threads churn frames, and the e2e stack watchdog does not: the hazard behind the Windows part 3 deaths.

Both halves run the same load in a child python: 32 threads that call a recursive function and start and join a short thread, over and over, so that frames
are created and freed all the time, while a watchdog dumps the stacks of every thread every millisecond.

* The old mechanism, ``faulthandler.dump_traceback_later(0.001, repeat=True)``, copies the frames of every thread without the GIL. The child must die with a
  crash status (a signal on Linux, an NT status such as 0xC0000005 on Windows), never end well and never end with an exception (status 1). It dies in under 100 ms
  on CPython 3.11 and 3.12, and the child gets 60 s before the test says that this Python did not show the hazard. This is the proof that the hazard is real.
* The new watchdog (``tests/_stack_watchdog.py``) at a period of 1 ms, on the same load, must let the child run for SURVIVAL_S = 6 s (sixty times what the old
  one lasts) and end with status 0, with the file holding a dump of the threads for at least 20 dumps.

The child sets itself up not to leave a trace of its crash: on Windows the error mode without the crash box (no Windows Error Reporting dialog and no dump
in the LocalDumps folder of a job that keeps them), on Linux a core limit of 0.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

TESTS = Path(__file__).resolve().parent
SURVIVAL_S = 6.0
THREADS = 32
HAZARD_DEADLINE_S = 60.0

CHILD = '''
import json, os, sys, threading, time

mode, seconds, threads, tests_dir, log_path = sys.argv[1], float(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]
if sys.platform == "win32":
    import ctypes
    ctypes.windll.kernel32.SetErrorMode(0x8003)
else:
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
sys.path.insert(0, tests_dir)

stop = threading.Event()


def deep(n):
    if n == 0:
        return sum(i for i in range(5))
    return deep(n - 1) + 1


def churn():
    while not stop.is_set():
        deep(30)
        t = threading.Thread(target=deep, args=(10,))
        t.start()
        t.join()


class Sink:
    """Counts the dumps and keeps the first megabyte of them in the file: a dump every millisecond would fill a disk."""

    def __init__(self, path):
        self.file = open(path, "w", encoding="utf-8")
        self.kept = 0
        self.dumps = 0

    def write(self, text):
        self.dumps += text.count("Timeout (")
        if self.kept < 1000000:
            self.kept += self.file.write(text)

    def flush(self):
        self.file.flush()


if mode == "old":
    import faulthandler
    faulthandler.dump_traceback_later(0.001, repeat=True, file=open(os.devnull, "w"))
else:
    import _stack_watchdog as dog
    sink = Sink(log_path)
    dog.arm("stress", 0.001, 0.001, file=sink)

workers = [threading.Thread(target=churn, daemon=True) for _ in range(threads)]
for w in workers:
    w.start()
time.sleep(seconds)
stop.set()
if mode == "old":
    faulthandler.cancel_dump_traceback_later()
else:
    dog.cancel()
for w in workers:
    w.join()
print(json.dumps({"survived": True, "dumps": 0 if mode == "old" else sink.dumps}))
'''


def _run(tmp_path: Path, mode: str, seconds: float, timeout: float):
    script = tmp_path / ("child_%s.py" % mode)
    script.write_text(CHILD, encoding="utf-8")
    log = tmp_path / "dumps.log"
    done = subprocess.run([sys.executable, str(script), mode, str(seconds), str(THREADS), str(TESTS), str(log)], capture_output=True, text=True, timeout=timeout)
    return done, log


def _crashed(returncode: int) -> bool:
    """A signal on POSIX (negative), an NT status (0xC0000005 and the like, from 0x80000000) on Windows. An exception of Python is 1, a good end is 0."""
    return returncode < 0 or returncode >= 0x80000000


def test_the_dump_of_faulthandler_kills_a_process_that_churns_frames(tmp_path):
    done, _ = _run(tmp_path, "old", HAZARD_DEADLINE_S, HAZARD_DEADLINE_S + 60)
    assert _crashed(done.returncode), (
        "faulthandler.dump_traceback_later(0.001, repeat=True) did not crash the child on this Python (%s, status %s): the GIL-free copy of the frames "
        "did not show on %d threads in %d s. stdout %r, stderr %r" % (sys.version.split()[0], done.returncode, THREADS, HAZARD_DEADLINE_S, done.stdout[-200:], done.stderr[-500:]))


def test_the_stack_watchdog_survives_the_same_load_for_sixty_times_as_long(tmp_path):
    done, log = _run(tmp_path, "new", SURVIVAL_S, SURVIVAL_S + 120)
    assert done.returncode == 0, "the child ended with status %s after at most %s s, stderr %r" % (done.returncode, SURVIVAL_S, done.stderr[-800:])
    result = json.loads(done.stdout)
    assert result["survived"] and result["dumps"] >= 20, result
    text = log.read_text(encoding="utf-8", errors="replace")
    assert "Timeout (" in text and "Thread 0x" in text and "in churn" in text
