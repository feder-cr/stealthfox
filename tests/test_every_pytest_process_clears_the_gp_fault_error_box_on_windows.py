"""On Windows, a pytest process of a job that keeps WER dumps clears SEM_NOGPFAULTERRORBOX of its error mode and keeps its other bits (tests/_wer_error_mode.py).

The runner starts the pytest controllers with the error mode 0x0003 (SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX), every child inherits the mode of its parent,
and a process with the bit 0x0002 never invokes Windows Error Reporting: the LocalDumps key of python.exe of the job (e2e.yml) never saw a crashing xdist worker.

The behaviour, in a real child python (the mode is a property of the process, and a child inherits it from the parent's ``SetErrorMode`` at its start):

* born with 0x0003 and ``INVPW_WER_DUMPS`` naming an existing folder: the child's mode afterwards is 0x0001, and ``error-mode.log`` next to the dumps' folder holds the
  line of that process, with the mode it was born with and the mode it has now; other bits of the mode stay (0x8003 gives 0x8001, 0x0000 stays 0x0000);
* without the variable, or with a folder that does not exist: the mode is unchanged and no log is written.

A file of its own, and only the row of Windows names it: the kernel's error mode is a Windows mechanism and the test skips on every other system, where a skip is red
in the row (tests/test_reaper_on_windows.py is the same case). What runs on both systems (nothing happens off Windows) is in
tests/test_every_windows_job_keeps_a_dump_of_a_crashing_python.py.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.skipif(os.name != "nt", reason="the error mode of a process is a Windows mechanism")]

TESTS = Path(__file__).resolve().parent
#: What the child does: runs the entry point of tests/_wer_error_mode.py as conftest's pytest_configure does, and says its pid and its mode before and after.
CHILD = (
    "import ctypes, json, os, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "k = ctypes.WinDLL('kernel32')\n"
    "k.GetErrorMode.restype = ctypes.c_uint\n"
    "born = k.GetErrorMode()\n"
    "import _wer_error_mode\n"
    "_wer_error_mode.clear_for_wer_dumps()\n"
    "print(json.dumps({'pid': os.getpid(), 'born': born, 'now': k.GetErrorMode()}))\n"
)


def _run_child(born_mode: int, variable: str | None) -> tuple[dict, subprocess.CompletedProcess]:
    """A child python started with the error mode ``born_mode`` (set in this process just before the spawn, put back after), and ``INVPW_WER_DUMPS`` = ``variable``."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetErrorMode.restype = ctypes.c_uint
    kernel32.SetErrorMode.argtypes = [ctypes.c_uint]
    kernel32.SetErrorMode.restype = ctypes.c_uint
    env = {k: v for k, v in os.environ.items() if k != "INVPW_WER_DUMPS"}
    if variable is not None:
        env["INVPW_WER_DUMPS"] = variable
    mine = kernel32.GetErrorMode()
    kernel32.SetErrorMode(born_mode)
    try:
        done = subprocess.run([sys.executable, "-c", CHILD, str(TESTS)], env=env, capture_output=True, text=True, timeout=120)
    finally:
        kernel32.SetErrorMode(mine)
    assert done.returncode == 0, "the child failed: " + done.stderr[-1500:]
    return json.loads(done.stdout.strip().splitlines()[-1]), done


def _evidence(tmp_path: Path) -> tuple[Path, Path]:
    """The shape of the job's evidence: <evidence>/dumps/python is the folder of the dumps, the log goes to <evidence>/dumps."""
    dumps = tmp_path / "invpw-evidence" / "dumps" / "python"
    dumps.mkdir(parents=True)
    return dumps, dumps.parent / "error-mode.log"


@pytest.mark.parametrize("born, expected", [(0x0003, 0x0001), (0x0002, 0x0000), (0x8003, 0x8001), (0x0001, 0x0001), (0x0000, 0x0000)])
def test_the_child_loses_the_gp_fault_bit_and_keeps_the_other_bits(tmp_path, born, expected):
    dumps, log = _evidence(tmp_path)
    seen, done = _run_child(born, str(dumps))
    assert seen["born"] == born, "the child was not born with 0x%04x but 0x%04x (the mode is not inherited here): %r" % (born, seen["born"], seen)
    assert seen["now"] == expected, "born 0x%04x, expected 0x%04x after the entry point, got 0x%04x" % (born, expected, seen["now"])
    assert seen["now"] == born & ~0x0002
    assert done.stderr == "" and done.stdout.strip() == json.dumps(seen), "the entry point wrote to stdout or stderr: %r %r" % (done.stdout, done.stderr)
    line = "pid %d error mode born 0x%04x, now 0x%04x" % (seen["pid"], born, expected)
    assert line in log.read_text(encoding="utf-8").splitlines(), "no evidence line %r in %s: %r" % (line, log, log.read_text(encoding="utf-8") if log.exists() else None)


def test_the_runner_mode_0x0003_gives_0x0001_and_the_evidence_says_so(tmp_path):
    dumps, log = _evidence(tmp_path)
    seen, _ = _run_child(0x0003, str(dumps))
    assert (seen["born"], seen["now"]) == (0x0003, 0x0001)
    assert log.read_text(encoding="utf-8") == "pid %d error mode born 0x0003, now 0x0001\n" % seen["pid"]


def test_without_the_variable_the_mode_is_unchanged_and_nothing_is_written(tmp_path):
    dumps, log = _evidence(tmp_path)
    seen, _ = _run_child(0x0003, None)
    assert (seen["born"], seen["now"]) == (0x0003, 0x0003), seen
    assert not log.exists() and list(tmp_path.rglob("*.log")) == []


def test_a_variable_that_names_no_folder_leaves_the_mode_unchanged(tmp_path):
    dumps, log = _evidence(tmp_path)
    seen, _ = _run_child(0x0003, str(tmp_path / "no-such-folder"))
    assert (seen["born"], seen["now"]) == (0x0003, 0x0003), seen
    assert not log.exists()
