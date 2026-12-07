"""The wait of the install job for the index, and the upgrade test's two versions (no network, no browser).

Ledger #476 of 0.50.1: the Linux job of `user-install` failed in ``test_upgrade_e2e.py`` with "the upgrade did not
move the wrapper" ('0.49.1' != '0.49.1') three minutes after the upload: the step that waited for the index had asked the
JSON endpoint of the version, which answered, while the ``pip install --upgrade`` that followed was served an older page.
The wait now asks pip itself and ends in an error that says what is missing; the upgrade installs the version the same
listing named. The installers are two - the upgrade test installs with pip, the release test with uv (the README's way in) - so
each round asks both, and the job goes on after three rounds in a row in which both said yes (one yes proves that one request saw the
version, not that the next is served by the same node). The script of the step is run here as it stands in the workflow, with a
``pip`` and a ``uv`` that answer as a lagging index does.
"""
from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys
import textwrap

import pytest

# `timeout` is only the bound on a hang (44 starts of a shim at 4 s each, what a machine under a hundred busy processes took, are 3 minutes of real time): the verdict on a wait that ignores its deadline is the fake clock's, in fake seconds (see _FAKE_CLOCK).
pytestmark = [pytest.mark.unit, pytest.mark.timeout(600, method="thread")]

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "user-install.yml"


def _wait_script() -> str:
    text = WORKFLOW.read_text(encoding="utf-8")
    start = text.index("- name: wait for the index to serve this version")
    block = text[start:]
    m = re.search(r"python - <<'PY'\n(.*?)\n\s*PY\n", block, re.S)
    assert m, "the wait step has no python script"
    return textwrap.dedent(m.group(1)) + "\n"


# How a fake installer COUNTED its calls before the shims were not Python any more (the shims below append one line to their count file, which
# never truncates; this snippet stays as the case the kill test at the end of the first block of tests holds). ATOMIC: the wait kills a call that does not answer and reads the count while calls run, and
# `write_text` truncates the file before it writes, so a call killed or read in between left an empty counter (`int('')`, a ValueError
# in the release gate of 14/11). The new count goes to a file of its own and replaces the old one in one step.
_COUNT_CALL = """
import os, pathlib
p = pathlib.Path(%r)
n = int(p.read_text()) if p.exists() else 0
tmp = p.with_name(p.name + ".%%d.tmp" %% os.getpid())
tmp.write_text(str(n + 1))
os.replace(tmp, p)
"""


# The clock of the wait. The script reads `time.monotonic` and sleeps with `time.sleep` (it has no other seam), so it runs behind this preamble:
# the clock moves only by what the script sleeps and by what a call is said to cost, never by the real time a call took. How many rounds the
# wait makes is then decided by the answers of the installers and by its own arithmetic, whatever the load of the machine running the test.
# A call is free in fake time; one that hangs (exit code HUNG) costs the whole limit it was given, as a real one would. `subprocess` is imported
# before the clock is replaced, so its own timeouts stay on the real one - but not its `time.sleep`: on POSIX `Popen.wait(timeout)` (which `run` ends
# with) polls `waitpid` in a loop that sleeps through the MODULE attribute `time.sleep`, up to 0.05 s a turn. A child that has closed its pipes and is not
# yet reaped (an interpreter shutting down on a busy machine) made that loop spin with the fake sleep, each turn adding up to 0.05 s of fake time at no
# real cost: 60 turns passed the 3 s of INDEX_WAIT_SECONDS after one all-yes round ("1 of 3 rounds in a row ()" on the Linux job of #612). So the real
# `run` executes with the real clock back in place, and the fake one is put back when it returns. The fake clock is also the judge of a wait that
# ignores its deadline: once fake time passes `_LIMIT` (set by the test to 10 times INDEX_WAIT_SECONDS) the fake sleep raises AssertionError, in fake seconds.
_HUNG = 99
_FAKE_CLOCK = """
import subprocess, time
_now = [1000.0]
_run = subprocess.run
_real_monotonic = time.monotonic
_real_sleep = time.sleep


_LIMIT = [None]


def _fake_sleep(seconds):
    _now[0] += seconds
    if _LIMIT[0] is not None and _now[0] > _LIMIT[0]:
        raise AssertionError("it does not read its deadline")


def _run_in_fake_time(*args, **kwargs):
    time.monotonic, time.sleep = _real_monotonic, _real_sleep
    try:
        done = _run(*args, **dict(kwargs, timeout=None))
    finally:
        time.monotonic, time.sleep = lambda: _now[0], _fake_sleep
    if done.returncode == %d:
        _now[0] += kwargs["timeout"]
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
    return done


subprocess.run = _run_in_fake_time
time.monotonic = lambda: _now[0]
time.sleep = _fake_sleep
""" % _HUNG


_WINDOWS = os.name == "nt"


def _tool(tmp_path, name, plan, load=0.0, linger=0.0):
    """A `pip` or `uv` that is NOT a Python process (a start of one costs seconds on a busy machine, and the wait starts two for each of its 22 rounds):
    a .cmd on Windows, an sh script on Linux, named as the tool, in `<tmp_path>/shim`. It answers call number i as plan[i] says (the last letter repeats):
    y = resolves it, n = no such version, h = does not answer (exits with HUNG, which the fake clock below turns into a call that outlived its limit).
    Each call appends one line to `<name>-calls`, which the test counts. `load` is real time every call spends before it answers: what a machine busy
    with other work takes. `linger` is real time it spends AFTER it answered, before it exits (on POSIX with its pipes closed first: a child that is not
    yet reaped, the window a busy machine opens). On Windows a delay is `ping`, whole seconds (cmd has no shorter sleep that needs no new process).
    On Windows the uv shim leaves its stdin unread (reading it would be one more process a round); the 29 bytes of `input` fit in the pipe, and a pipe closed early is ignored by `communicate`."""
    shim = tmp_path / "shim"
    shim.mkdir(exist_ok=True)
    count = str(tmp_path / (name + "-calls"))
    stderr_line = "ERROR: No matching distribution found for invisible-playwright==9.9.9"
    last = plan[-1]
    if _WINDOWS:
        lines = ["@echo off", "setlocal"]
        if len(plan) > 1:
            lines += ['set "n=0"', 'if exist "%s" for /f "usebackq delims=" %%%%a in ("%s") do set /a n+=1' % (count, count)]
        lines.append('>>"%s" echo x' % count)
        lines.append('set "what=%s"' % last)
        lines += ['if "%%n%%"=="%d" set "what=%s"' % (i, c) for i, c in enumerate(plan[:-1])]
        if load:
            lines.append("ping -n %d 127.0.0.1 >nul" % (int(-(-load // 1)) + 1))
        lines.append('if "%what%"=="n" >&2 echo ' + stderr_line)
        if linger:
            lines.append("ping -n %d 127.0.0.1 >nul" % (int(-(-linger // 1)) + 1))
        lines += ['if "%%what%%"=="h" exit /b %d' % _HUNG, 'if "%what%"=="n" exit /b 1', "exit /b 0"]
        path = shim / (name + ".cmd")
        path.write_text("\r\n".join(lines) + "\r\n", encoding="ascii", newline="")
    else:
        q = shlex.quote(count)
        lines = ["#!/bin/sh", "n=0", 'if [ -f %s ]; then while read -r _l; do n=$((n + 1)); done < %s; fi' % (q, q), "echo x >> " + q]
        if name == "uv":
            lines.append("while read -r _l; do :; done")
        lines.append("case $n in")
        lines += ["  %d) what=%s;;" % (i, c) for i, c in enumerate(plan[:-1])]
        lines += ["  *) what=%s;;" % last, "esac"]
        if load:
            lines.append("sleep %r" % load)
        lines.append('if [ "$what" = n ]; then echo %s >&2; fi' % shlex.quote(stderr_line))
        if linger:
            lines += ['exec 1>&- 2>&-', "sleep %r" % linger]
        lines += ['case $what in h) exit %d;; n) exit 1;; esac' % _HUNG, "exit 0"]
        path = shim / name
        path.write_text("\n".join(lines) + "\n", encoding="ascii", newline="")
        path.chmod(0o755)


# The wait asks `sys.executable -m pip ...` and `sys.executable -m uv ...` (the script of the step, unchanged); in this test the two commands start the shims of
# the folder instead, whatever else is on the machine. A command of any other form is an error here: the test must not run the real pip.
_THROUGH_THE_SHIMS = """
_clocked_run = subprocess.run


def _through_the_shims(command, *args, **kwargs):
    if len(command) < 3 or command[0] != sys.executable or command[1] != "-m" or command[2] not in ("pip", "uv"):
        raise AssertionError("the wait runs a command this test has no shim for: %%r" %% (command,))
    return _clocked_run([os.path.join(%r, command[2] + %r)] + list(command[3:]), *args, **kwargs)


subprocess.run = _through_the_shims
"""


def _run_the_wait(tmp_path, pip="y", uv="y", *, seconds=3.0, poll=0.05, call_seconds=None, load=0.0, linger=0.0):
    """Run the script of the step in a project named ``invisible-playwright`` 9.9.9, with a ``pip`` and a ``uv`` that answer as their plans say.
    Its fake clock is the judge of the deadline: past 10 times INDEX_WAIT_SECONDS of fake time the next sleep raises "it does not read its deadline"
    (the child exits nonzero and its message is the failure here); no real time limit decides, `pytest.mark.timeout` only bounds a hang.
    Returns (completed process, pip calls, uv calls)."""
    # The tree declares 0.99.0 and the ledger pull request records 9.9.9 (what the step before the wait computes): the wait is about the latter.
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "invisible-playwright"\nversion = "0.99.0"\n', encoding="utf-8")
    _tool(tmp_path, "pip", pip, load, linger)
    _tool(tmp_path, "uv", uv, load, linger)
    env = dict(os.environ, INDEX_WAIT_SECONDS=str(seconds), INDEX_WAIT_POLL=str(poll), INVPW_E2E_VERSION="9.9.9")
    if call_seconds is not None:
        env["INDEX_WAIT_CALL_SECONDS"] = str(call_seconds)
    prefix = _FAKE_CLOCK + "_LIMIT[0] = _now[0] + 10 * %r\n" % seconds + _THROUGH_THE_SHIMS % (str(tmp_path / "shim"), ".cmd" if _WINDOWS else "")
    r = subprocess.run([sys.executable, "-c", prefix + _wait_script()], cwd=tmp_path, env=env, capture_output=True, text=True)
    if "it does not read its deadline" in r.stderr:
        pytest.fail("the wait did not end within 10 times INDEX_WAIT_SECONDS=%s of fake time: %s" % (seconds, r.stderr.strip().splitlines()[-1]))

    def calls(name):
        f = tmp_path / (name + "-calls")
        return len(f.read_text().splitlines()) if f.exists() else 0
    return r, calls("pip"), calls("uv")


def test_the_wait_asks_both_installers_three_rounds_in_a_row(tmp_path):
    r, pip_calls, uv_calls = _run_the_wait(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (pip_calls, uv_calls) == (3, 3), "one yes is not enough: pip %d, uv %d" % (pip_calls, uv_calls)
    assert "pip and uv resolve invisible-playwright 9.9.9 from the index, 3 rounds in a row" in r.stdout


def test_uv_alone_saying_no_keeps_the_wait_going(tmp_path):
    """The release test installs with uv: pip seeing the version is not enough."""
    r, pip_calls, uv_calls = _run_the_wait(tmp_path, pip="y", uv="nyyy")
    assert r.returncode == 0, r.stdout + r.stderr
    assert uv_calls == 4 and pip_calls == 4, "the round with uv's no counted: pip %d, uv %d" % (pip_calls, uv_calls)


def test_a_no_between_the_yes_starts_the_count_again(tmp_path):
    r, pip_calls, _ = _run_the_wait(tmp_path, pip="yynyyy")
    assert r.returncode == 0 and pip_calls == 6, r.stdout + r.stderr


def test_calls_that_take_long_on_a_busy_machine_do_not_cut_the_rounds_short(tmp_path):
    """The rounds are decided by what the installers answer, not by how long the machine took to run them: each call spends 0.3 s of real
    time here (a busy PC), 2.4 s over the 8 calls of four rounds against a budget of 1 s, and the wait still goes on to its third yes."""
    r, pip_calls, uv_calls = _run_the_wait(tmp_path, pip="y", uv="nyyy", seconds=1.0, load=0.3)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (pip_calls, uv_calls) == (4, 4), "pip %d, uv %d" % (pip_calls, uv_calls)


def test_a_call_that_is_slow_to_exit_after_it_answered_does_not_move_the_fake_clock(tmp_path):
    """The red of #612 (1 of 3 rounds, empty reason, 3 s of fake time gone after one all-yes round): the fake clock moved while the REAL `subprocess.run`
    ran, because on POSIX `Popen.wait(timeout)` sleeps through `time.sleep` (0.05 s a turn, a busy loop) while a child that closed its pipes is not yet
    reaped. Here `communicate` does what that loop does (a thousand turns of 0.05 s) on every OS; a sleep of the script itself, outside the call, still counts."""
    script = textwrap.dedent("""
        import subprocess, sys, time
        _communicate = subprocess.Popen.communicate


        def _then_the_turns_of_the_wait_loop(self, *args, **kwargs):
            out = _communicate(self, *args, **kwargs)
            for _ in range(1000):
                time.sleep(0.05)
            return out


        subprocess.Popen.communicate = _then_the_turns_of_the_wait_loop
        before = _now[0]
        subprocess.run([sys.executable, "-c", "pass"], capture_output=True, text=True)
        inside = _now[0] - before
        time.sleep(1.0)
        print("inside=%r after_own_sleep=%r" % (inside, _now[0] - before))
    """)
    r = subprocess.run([sys.executable, "-c", _FAKE_CLOCK + script], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "inside=0.0 after_own_sleep=1.0", r.stdout + r.stderr


def test_children_not_yet_reaped_when_their_pipes_close_do_not_cut_the_rounds_short(tmp_path):
    """The same cause through the real `Popen._wait` (POSIX): each call closes its pipes and exits 0.3 s later, 6 calls against 3 s of fake time."""
    r, pip_calls, uv_calls = _run_the_wait(tmp_path, linger=0.3)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (pip_calls, uv_calls) == (3, 3), "pip %d, uv %d" % (pip_calls, uv_calls)


def test_the_wait_ends_in_an_error_that_names_the_missing_version_when_the_index_never_has_it(tmp_path):
    r, pip_calls, uv_calls = _run_the_wait(tmp_path, pip="n", uv="n", seconds=1.0)
    assert r.returncode == 1, "a forgotten publish must fail the job here: " + r.stdout + r.stderr
    assert "::error::the index does not have invisible-playwright 9.9.9 yet" in r.stdout
    assert "minutes" in r.stdout and "pip said: ERROR: No matching distribution" in r.stdout and "0 of 3 rounds" in r.stdout
    assert pip_calls >= 2
    assert (pip_calls, uv_calls) == (22, 0), "the fake clock fixes the rounds (1.0 s at 0.05 s a poll) and pip alone is asked: pip %d, uv %d" % (pip_calls, uv_calls)


def test_pip_yes_and_uv_never_is_an_error_naming_uv(tmp_path):
    r, pip_calls, uv_calls = _run_the_wait(tmp_path, pip="y", uv="n", seconds=1.0)
    assert r.returncode == 1 and "uv said:" in r.stdout, r.stdout + r.stderr
    assert uv_calls >= 2
    assert (pip_calls, uv_calls) == (22, 22), "the fake clock fixes the rounds (1.0 s at 0.05 s a poll): pip %d, uv %d" % (pip_calls, uv_calls)


def test_a_call_that_does_not_answer_is_a_no_and_does_not_stop_the_wait(tmp_path):
    r, pip_calls, _ = _run_the_wait(tmp_path, pip="hyyy", seconds=20.0, call_seconds=0.5)
    assert r.returncode == 0 and pip_calls == 4, r.stdout + r.stderr


def test_a_call_that_never_answers_ends_in_the_error_with_what_happened(tmp_path):
    r, _, _ = _run_the_wait(tmp_path, pip="h", seconds=1.5, call_seconds=0.3)
    assert r.returncode == 1 and "pip did not answer within" in r.stdout, r.stdout + r.stderr


def test_a_call_killed_while_it_counts_leaves_the_count_it_found(tmp_path):
    """The kill lands at the worst moment: a file opened for writing (so a truncating open has already emptied it) and nothing written
    yet. The counter must still read as the number it was, never as an empty file."""
    counter = tmp_path / "pip-calls"
    counter.write_text("2")
    kill_at_the_first_write = textwrap.dedent("""
        import io, os
        _open = io.open

        class _KilledAtTheWrite:
            def __init__(self, f):
                self.f = f
            def write(self, data):
                os._exit(9)
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.f.close()

        def _opening(file, mode="r", *args, **kwargs):
            f = _open(file, mode, *args, **kwargs)
            if any(c in mode for c in "wax+") and str(file).startswith(%r):
                return _KilledAtTheWrite(f)
            return f
        io.open = _opening
    """) % str(tmp_path)
    r = subprocess.run([sys.executable, "-c", kill_at_the_first_write + _COUNT_CALL % str(counter)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 9, "the kill did not land: " + r.stdout + r.stderr
    assert counter.read_text() == "2", "a call killed while counting left %r" % counter.read_text()


def test_the_harness_has_uv_for_the_wait_to_ask():
    """The harness is the wrapper's hashed lock (tests/test_the_install_job_has_every_module_its_tests_import.py holds the step to it), so `uv` is there when the lock holds it.
    Read as text: PyYAML is not a dependency of this package (nor of [dev]), as tests/test_ci_runs_once_per_commit.py says."""
    found = re.search(r"^[ \t]*-[ \t]*name:[ \t]*Test harness only[ \t]*\n[ \t]*run:[ \t]*(?P<run>.+)$", WORKFLOW.read_text(encoding="utf-8"), re.M)
    assert found, "the harness step is gone"
    assert found.group("run").split()[-2:] == ["-r", "ci/py-lock/gate.txt"], found.group("run")
    held = re.findall(r"^uv==", (ROOT / "ci" / "py-lock" / "gate.txt").read_text(encoding="utf-8"), re.M)
    assert held, "the lock the harness installs does not hold uv, which the wait asks (python -m uv)"


def test_the_wait_step_still_passes_the_gate_of_the_core():
    from invisible_core import install_job
    assert install_job.problems(WORKFLOW.read_text(encoding="utf-8")) == []


def test_the_upgrade_goes_from_the_second_newest_to_the_newest_of_one_listing():
    import test_upgrade_e2e as upgrade
    assert upgrade._previous_and_latest(["0.48.0", "0.49.1", "0.50.1"]) == ("0.49.1", "0.50.1")


# ---- the version of a ledger pull request is the one it adds to PUBLISHED.json, not the tree's ------------------------------------------------
# Ledger #534 recorded 0.56.0 while main already declared 0.57.0 (not published until that ledger is merged): the wait asked the index for the
# version of pyproject.toml, which does not exist, and the pull request could never turn green.

def _ledger(*versions):
    import json
    return json.dumps({"comment": "x", "schema": 1, "released": [{"version": v} for v in versions]})


def _added_versions_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ci_ledger_added_versions_under_test", ROOT / "scripts" / "ci_ledger_added_versions.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_version_of_the_pull_request_is_the_one_it_adds_not_the_one_of_the_tree(tmp_path):
    """The case of #534: base [..0.55.0], head [..0.55.0, 0.56.0], tree 0.57.0 -> 0.56.0 (through the command the step runs)."""
    (tmp_path / "base.json").write_text(_ledger("0.54.0", "0.55.0"), encoding="utf-8")
    (tmp_path / "head.json").write_text(_ledger("0.54.0", "0.55.0", "0.56.0"), encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "invisible-playwright"\nversion = "0.57.0"\n', encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "ci_ledger_added_versions.py"), "--base", "base.json", "--head", "head.json",
                        "--tree-pyproject", "pyproject.toml"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "0.56.0", r.stdout + r.stderr
    assert "the tree declares 0.57.0 (not used)" in r.stderr


def test_a_ledger_pull_request_that_adds_nothing_is_an_error_that_says_so():
    module = _added_versions_script()
    with pytest.raises(module.Refused, match="adds no version to PUBLISHED.json"):
        module.the_version_of_the_pr(_ledger("0.54.0", "0.55.0"), _ledger("0.54.0", "0.55.0"))


def test_a_ledger_pull_request_that_adds_two_versions_is_an_error_naming_both():
    module = _added_versions_script()
    with pytest.raises(module.Refused, match=r"adds 2 versions .*0\.56\.0, 0\.57\.0"):
        module.the_version_of_the_pr(_ledger("0.55.0"), _ledger("0.55.0", "0.56.0", "0.57.0"))


def test_a_version_the_head_dropped_is_not_an_addition():
    module = _added_versions_script()
    assert module.added_versions(_ledger("0.54.0", "0.55.0"), _ledger("0.55.0", "0.56.0")) == ["0.56.0"]


def test_the_install_job_takes_the_version_of_a_pull_request_from_the_ledger_and_not_from_the_tree():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert '["project"]["version"]' not in text, "a step reads the version of the tree: a ledger pull request is not about it"
    step = text.index("- name: the version this ledger pull request records")
    wait = text.index("- name: wait for the index to serve this version")
    assert step < wait, "the version is computed after the wait that needs it"
    block = text[step:wait]
    assert "if: github.event_name == 'pull_request'" in block
    assert "github.event.pull_request.base.sha" in block and "scripts/ci_ledger_added_versions.py" in block
    assert 'INVPW_E2E_VERSION=$version" >> "$GITHUB_ENV"' in block
    assert 'os.environ["INVPW_E2E_VERSION"]' in text[wait:]


def test_the_upgrade_goes_to_the_version_the_pull_request_records_from_the_one_before_it():
    import test_upgrade_e2e as upgrade
    listing = ["0.54.0", "0.55.0", "0.56.0", "0.57.0"]
    assert upgrade._previous_and_latest(listing, "0.56.0") == ("0.55.0", "0.56.0")
    assert upgrade._previous_and_latest(listing) == ("0.56.0", "0.57.0")
    with pytest.raises(AssertionError, match="lists no 0.58.0"):
        upgrade._previous_and_latest(listing, "0.58.0")
