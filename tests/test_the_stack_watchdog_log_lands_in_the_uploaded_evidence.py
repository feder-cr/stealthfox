"""On a runner the stack watchdog of the e2e tests writes its log in the evidence folder, which every job uploads, and not in the temporary folder, which nothing uploads.

A test that hangs is killed by the limit of the run, and the stacks the watchdog wrote at 150 s are the only thing that says where it was stuck. ``INVPW_TEST_WATCHDOG_FILE``
is set by the workflows of the wrapper (``e2e.yml``) and by nobody else, so a run of the gate (which uploads ``$RUNNER_TEMP/invpw-evidence`` with the result of the leg) wrote the log to
``/tmp/invpw-e2e-watchdog.log`` and it was gone with the runner. Now the default, when ``RUNNER_TEMP`` is set, is ``$RUNNER_TEMP/invpw-evidence/watchdog/e2e-watchdog.log``.

Known-bad input: ``RUNNER_TEMP`` set and no file named (the old default: the temporary folder). Green: the evidence folder, the same folder the other savers of the tests use; a named file
still wins; off a runner nothing changes; and ``conftest.py`` takes its file from this function (checked in a child python, as pytest loads it).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import _crash_cores
import _evidence_on_failure
import _watchdog_log

pytestmark = pytest.mark.unit

TESTS = Path(__file__).resolve().parent


def test_on_a_runner_the_log_is_in_the_evidence_folder_that_is_uploaded():
    path = _watchdog_log.default_log_path({"RUNNER_TEMP": "/runner/tmp"}, "/tmp")
    assert Path(path) == Path("/runner/tmp") / "invpw-evidence" / "watchdog" / "e2e-watchdog.log", (
        "the watchdog log of a runner is %r: it must be under $RUNNER_TEMP/invpw-evidence, the folder the jobs upload (\"Keep what the tests saved\")" % (path,))


def test_the_evidence_folder_is_the_one_the_other_savers_of_the_tests_use():
    assert _watchdog_log.EVIDENCE_FOLDER == _evidence_on_failure.EVIDENCE_FOLDER == _crash_cores.EVIDENCE_FOLDER


def test_a_named_file_wins_over_the_runner():
    assert _watchdog_log.default_log_path({"RUNNER_TEMP": "/runner/tmp", "INVPW_TEST_WATCHDOG_FILE": "/named.log"}, "/tmp") == "/named.log"


def test_off_a_runner_the_log_is_in_the_temporary_folder():
    assert Path(_watchdog_log.default_log_path({}, "/tmp")) == Path("/tmp") / "invpw-e2e-watchdog.log"


def test_conftest_takes_its_file_from_it(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "INVPW_TEST_WATCHDOG_FILE"}
    env["RUNNER_TEMP"] = str(tmp_path)
    code = "import sys; sys.path.insert(0, %r); import conftest; print(conftest._WATCHDOG_FILE)" % str(TESTS)
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert Path(out.stdout.strip().splitlines()[-1]) == tmp_path / "invpw-evidence" / "watchdog" / "e2e-watchdog.log", (
        "tests/conftest.py opens the watchdog log at %r on a runner; it must come from _watchdog_log.default_log_path" % out.stdout.strip())
