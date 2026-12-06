"""The stack watchdog of the e2e tests: a Python thread that writes the stack of every thread of the process, holding the GIL.

``tests/conftest.py`` arms it for each e2e test and cancels it in the teardown. Once the threshold of a test is passed, and then every period until the
test ends, it appends one dump to the file it was given: ``Timeout (h:mm:ss)!`` (the time since the arming) and then, for every thread, ``Thread 0x... (most
recent call first):`` and its frames as ``  File "...", line N in name``. Two identical dumps mean a stuck test, two different ones a slow test.

Why a Python thread and not ``faulthandler.dump_traceback_later``: that watchdog is a C thread, and it copies the frames of every thread WITHOUT the GIL
(``_Py_DumpTracebackThreads``, which CPython documents as "for debug purpose only ... after a segmentation fault, at fatal error") while the other threads
keep running and keep changing their frames. On Windows two full dumps of a pytest worker show it dead inside ``dump_frame`` of ``faulthandler_thread``,
reading a frame another thread was freeing. This thread takes ``sys._current_frames()`` with the GIL held, so a frame it reads cannot change under it.

One thread per process, started by the first ``arm`` and reused by every later test. It writes nothing to stdout or stderr. After ``cancel`` returns, nothing
more is written for that test: the dump is written under the lock that ``cancel`` takes.

Known limit: a thread that holds the GIL and never releases it (a C call that does not let go) keeps this thread from running, so it cannot write. That case
is pytest's ``faulthandler.enable()``, which writes only when the process dies. The 420 s limit of the run (``--timeout-method thread``) still names the test.
"""
from __future__ import annotations

import sys
import threading
import time


def _clock(seconds: float) -> str:
    whole = int(seconds)
    return "%d:%02d:%02d" % (whole // 3600, whole % 3600 // 60, whole % 60)


class StackWatchdog:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._armed = False
        self._file = None
        self._started = 0.0
        self._period = 0.0
        self._due = 0.0

    @property
    def thread(self) -> threading.Thread | None:
        """The one thread of the process (None until the first ``arm``)."""
        return self._thread

    def arm(self, nodeid: str, threshold_s: float, period_s: float | None = None, file=None) -> None:
        """From ``threshold_s`` seconds on, and then every ``period_s`` (the threshold by default), write the stacks of all threads to ``file`` until ``cancel``."""
        period = threshold_s if period_s is None else period_s
        with self._cond:
            self._file = file
            self._started = time.monotonic()
            self._period = max(period, 0.0005)
            self._due = self._started + threshold_s
            self._armed = True
            try:
                file.write("\n--- %s ---\n" % nodeid)
                file.flush()
            except Exception:
                pass
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="invpw-stack-watchdog", daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def cancel(self) -> None:
        """Nothing more is written for the armed test once this returns: a dump in progress finishes first, because it is written under the same lock."""
        with self._cond:
            self._armed = False
            self._file = None
            self._cond.notify_all()

    def _run(self) -> None:
        with self._cond:
            while True:
                if not self._armed:
                    self._cond.wait()
                    continue
                left = self._due - time.monotonic()
                if left > 0:
                    # Waiting lets go of the lock, so that a cancel or a new arm is never kept out by a watchdog with a short period.
                    self._cond.wait(left)
                    continue
                self._write_one_dump()
                self._due = time.monotonic() + self._period

    def _write_one_dump(self) -> None:
        mine = threading.get_ident()
        names = {t.ident: t.name for t in threading.enumerate()}
        out = ["Timeout (%s)!\n" % _clock(time.monotonic() - self._started)]
        for ident, frame in sys._current_frames().items():
            if ident == mine:
                continue
            name = names.get(ident)
            out.append("\nThread 0x%016x%s (most recent call first):\n" % (ident, " [%s]" % name if name else ""))
            while frame is not None:
                out.append('  File "%s", line %d in %s\n' % (frame.f_code.co_filename, frame.f_lineno, frame.f_code.co_name))
                frame = frame.f_back
        try:
            self._file.write("".join(out))
            self._file.flush()
        except Exception:
            # A watchdog that fails the suite over its OWN problem is worse than the defect it is watching for.
            pass


_the_watchdog = StackWatchdog()
arm = _the_watchdog.arm
cancel = _the_watchdog.cancel


def the_thread() -> threading.Thread | None:
    return _the_watchdog.thread
