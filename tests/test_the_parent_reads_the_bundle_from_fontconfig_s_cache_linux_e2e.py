"""The engine writes and reads no fontconfig cache (e2e, Linux, from firefox-72; the file keeps the name and the test ids of the warm-cache test it was).

Retired after the release of the 72: ``tests/test_the_host_fontconfig_rules_do_not_reach_the_text_pixels_linux_e2e.py`` (the rules of a user do not reach the pixels
of the text) and ``tests/test_no_fontconfig_file_of_the_host_is_opened_and_the_screenshot_draws_the_bundle_linux_e2e.py`` (no fontconfig file of the host is opened, the screenshot draws the bundle with the caches poisoned) replace it, and
its entry in ``ci/retired-tests.json`` goes to main then. Until then it asserts the same principle on the simplest case, two launches with the same cache folder.

Why Linux only: fontconfig exists only there. On Windows the parent rebuilds a font from the path a text run carries with DirectWrite, which opens the file by
its path and keeps no index of a folder; there is nothing to scan and nothing to cache, and this test has no Windows form (the row of
``ci/required-suites.json`` says so: ``linux_only``).

What the engine does. It runs fontconfig on its own empty configuration: no ``fonts.conf``, no rule, no cache folder. It does not show ``<GRE>/fonts`` to
fontconfig (the core declares ``gfx.bundled-fonts.activate=0`` on Linux), so nothing scans the folder and nothing writes a cache of it, and a screenshot takes the
file and the face of each text run from the bundle's manifest. The engine neither writes nor reads a fontconfig cache, on a cold folder or a warm one.

The measurement. Two launches of the same binary with the same ``XDG_CACHE_HOME`` and the same ``HOME``, both new folders of the test (the test sets them in
its own environment, and the core composes the engine's environment from it; that they arrived is read from ``/proc/<pid>/environ`` of the parent). Each runs
under ``strace -f`` (the stand-in of ``tests/_strace_stand_in.py``) and draws a page with every family of the screenshot test and takes a screenshot. The test asserts,
for each launch:

  * no fontconfig cache file (``<md5>-<arch>.cache-<n>``, and the ``.NEW`` and ``.TMP-*`` it is written through) is under ``XDG_CACHE_HOME`` or ``HOME`` when the
    launch has ended: nothing was written, so the second launch finds nothing the first left;
  * no process of the browser OPENED such a file, in any folder, whatever the result of the open (an open of ``<md5>-le64.cache-9`` that is refused is a look for a
    cache all the same).

The launch is valid only when the strace log has lines and the parent's environment carries the two folders: otherwise a clean result would say nothing. An open is
counted whatever its result (strace splits a call that another thread interrupts in "PID openat(... <unfinished ...>" and "PID <... openat resumed>) = -1 ENOENT";
an unfinished line with no resumed line is counted too, since the look happened).

Evidence, whatever the verdict: when ``RUNNER_TEMP`` is set the test writes ``result.json`` under ``$RUNNER_TEMP/invpw-evidence/fontconfig-cache/``: for each launch, the
environment of the parent, what is under the two folders, and every open of a cache file with the role of its process.

Run: pytest tests/test_the_parent_reads_the_bundle_from_fontconfig_s_cache_linux_e2e.py -m e2e -v
"""
from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _waits import wait_until
from test_a_screenshot_draws_the_text_of_the_bundled_fonts_as_the_content_does_e2e import EVIDENCE_FOLDER, FAMILIES
from test_no_fontconfig_file_of_the_host_is_opened_and_the_screenshot_draws_the_bundle_linux_e2e import _CACHE_FILE, OPEN_CALLS, paths_of_calls
from _strace_stand_in import (
    _detached, _group_members, _group_of, _kill_group, _LINE, _require_strace_can_trace, _RESUMED, _roles, _stand_in, _wait_for_exit)

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="fontconfig is the Linux font system"),
]

#: What is traced: the opens (what the test judges), the writes (``_fc_debug_text`` reads the descriptors 1 and 2), and the execve and clones (the role of a process).
TRACE = "execve,clone,clone3,fork,vfork,open,openat,openat2,write"

SEED = 21

#: ``strace -f -ttt``: "PID EPOCH call(...". ``_LINE`` and ``_roles`` read "PID call(...", so the epoch is taken off first and kept apart.
_STAMPED = re.compile(r"^(\d+)\s+(\d+\.\d+)\s+(.*)$")
_QUOTED = re.compile(r'"([^"]*)"')
_RETURN = re.compile(r"\)\s+=\s+(-?\d+)")

#: One line of text for each family, in the writing it draws (MS PGothic and NSimSun are a face of a collection that is not the first).
_SAMPLES = {
    "MS PGothic": "日本語のテキスト ABC abc ｱｲｳｴｵ",
    "NSimSun": "中文汉字测试 ABC abc 0123",
}
_DEFAULT_SAMPLE = "Hamburgefonstiv 0123456789 éèàü €"


def _page_with_every_family() -> str:
    rows = "".join(
        '<div style="font-family:\'%s\';font-size:20px;line-height:30px;white-space:nowrap">%s</div>'
        % (family, _SAMPLES.get(family, _DEFAULT_SAMPLE))
        for family in FAMILIES)
    return '<!doctype html><meta charset="utf-8"><body style="margin:8px;background:#fff;color:#000">' + rows


def _evidence_dir():
    base = os.environ.get("RUNNER_TEMP")
    return Path(base) / EVIDENCE_FOLDER / "fontconfig-cache" if base else None


def _read(log: Path, real: str, boundary: int = None):
    """``(lines, times, role, argv_of, start)`` of a strace log: the lines without their epoch, the epoch of each, the role of a pid,
    the execve of each, and the index of the first line that is NOT in the window of the start (``boundary`` is the size of the log
    when the launch returned; None: the whole log is the window)."""
    data = log.read_bytes()
    lines, times = [], []
    for raw in data.decode("utf-8", errors="replace").splitlines():
        m = _STAMPED.match(raw)
        if m:
            lines.append("%s %s" % (m.group(1), m.group(3)))
            times.append(float(m.group(2)))
        else:
            lines.append(raw)
            times.append(None)
    start = len(lines)
    if boundary is not None:
        head = data[:boundary]
        start = len(head.decode("utf-8", errors="replace").splitlines())
        if head and not head.endswith(b"\n"):
            start -= 1  # a line the log had not finished writing is not in the window
    role, argv_of = _roles(lines, real)
    return lines, times, role, argv_of, start


def _parent_pid(argv_of: dict, real: str) -> int:
    parents = sorted(pid for pid, argv in argv_of.items() if real in argv and "-contentproc" not in argv)
    assert parents, "strace saw no execve of the browser's parent: the test cannot tell the parent from the rest"
    return parents[0]


def _results_of_unfinished(lines) -> dict:
    """``{index of an unfinished openat/openat2 line: its result}``: strace -f writes a call that another thread interrupts as
    "PID openat(...<unfinished ...>" and gives the result on the next line of that pid, "PID <... openat resumed>) = -1 ENOENT". An
    unfinished line with no resumed line has no entry."""
    pending, results = {}, {}
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if m and m.group(2) in ("openat", "openat2") and "<unfinished ...>" in m.group(3):
            pending[int(m.group(1))] = i
            continue
        r = _RESUMED.match(line)
        if r and r.group(2) in ("openat", "openat2") and int(r.group(1)) in pending:
            result = _RETURN.search(r.group(3))
            if result:
                results[pending.pop(int(r.group(1)))] = int(result.group(1))
    return results


def _open_result(lines, i, results):
    """The result of the open on ``lines[i]``: on the line itself, or on the resumed one; None when the log has none."""
    m = _LINE.match(lines[i])
    result = _RETURN.search(m.group(3)) if m else None
    return int(result.group(1)) if result else results.get(i)


def _opens_of_the_parent(lines, times, role, begin, end, under, results=None):
    """The opens (openat, openat2) by the parent, in ``lines[begin:end]``, of a path under one of ``under`` (folders):
    ``[{"t", "path", "ok"}]``, ``ok`` = the open succeeded. An open with no result on the log (an unfinished line with no resumed
    line) is left out: it is neither made nor refused as far as the log knows."""
    results = _results_of_unfinished(lines) if results is None else results
    found = []
    for i in range(begin, end):
        m = _LINE.match(lines[i])
        if not m or m.group(2) not in ("openat", "openat2"):
            continue
        quoted = _QUOTED.findall(m.group(3))
        if not quoted or not any(quoted[0].startswith(u.rstrip("/") + "/") for u in under):
            continue
        if role(int(m.group(1))) != "parent":
            continue
        result = _open_result(lines, i, results)
        if result is None:
            continue
        found.append({"t": times[i], "path": quoted[0], "ok": result >= 0})
    return found


def _bundle_cache_prefixes(folders, fc_debug_text: str = "") -> set:
    """The first part of the name of a cache OF THE BUNDLE: fontconfig names the cache of a folder by the md5 of its path; and the name
    fontconfig itself prints for the folder in the same launch (``cache: <name> (dir: <folder>)``), when it printed one."""
    prefixes = {hashlib.md5(f.rstrip("/").encode()).hexdigest() for f in folders}
    for f in folders:
        for name in re.findall(r"cache: (\S+) \(dir: %s\)" % re.escape(f.rstrip("/")), fc_debug_text):
            prefixes.add(name.split("-")[0])
    return prefixes


def _is_a_cache_of(path: str, prefixes) -> bool:
    """A cache file that is read: ``<md5>-<arch>.cache-<n>`` of one of ``prefixes`` (not the ``.NEW`` and ``.TMP-*`` it is written through)."""
    return re.match(r"^[0-9a-f]{32}-[^.]+\.cache-\d+$", os.path.basename(path)) is not None and os.path.basename(path).split("-")[0] in prefixes


def _fc_debug_text(lines, role) -> str:
    """What the browser printed to the descriptors 1 and 2 (``FC_DEBUG``), from the writes strace saved, with the pid and role of each."""
    out = []
    for line in lines:
        m = re.match(r'^(\d+)\s+write\([12], "(.*)"(?:\.\.\.)?, \d+', line)
        if m:
            text = codecs.escape_decode(m.group(2).encode("latin-1", errors="replace"))[0].decode("utf-8", errors="replace")
            out.extend("%s %s\t%s" % (m.group(1), role(int(m.group(1))), t) for t in text.splitlines() if t.strip())
    return "\n".join(out)


def _environ_of(pid: int, name: str):
    """The value of ``name`` in the environment the process ``pid`` was started with (``/proc/<pid>/environ``); None when it has none or
    the file cannot be read."""
    try:
        for item in Path("/proc/%d/environ" % pid).read_bytes().split(b"\0"):
            key, _eq, value = item.partition(b"=")
            if key == name.encode():
                return value.decode("utf-8", errors="replace")
    except OSError:
        return None
    return None


def _cache_files_under(*folders: Path) -> list:
    """The fontconfig cache files (``*.cache-<n>``, ``.NEW``, ``.TMP-*``) anywhere under the folders, as the disk lists them."""
    found = []
    for folder in folders:
        for root, _dirs, files in os.walk(folder):
            found.extend(os.path.join(root, name) for name in files if _CACHE_FILE.search(name))
    return sorted(found)


def _launch(firefox_binary, work: Path, xdg: Path, home: Path):
    """One launch of the binary under strace, with ``XDG_CACHE_HOME`` = ``xdg`` and ``HOME`` = ``home`` in the environment of the test. Returns what the log, /proc and the
    disk say; the browser is gone when it returns."""
    from invisible_playwright import InvisiblePlaywright

    work.mkdir(parents=True)
    log, pidfile = work / "strace.log", work / "stand-in.pid"
    stand_in = _stand_in(firefox_binary, work / "engine", log, pidfile, syscalls=TRACE)
    real = os.path.realpath(firefox_binary)
    pid, environ = None, {}
    try:
        with InvisiblePlaywright(seed=SEED, binary_path=stand_in, headless=True) as browser:
            _lines, _times, _role, argv_of, _start = _read(log, real)
            pid = _parent_pid(argv_of, real)
            environ = {name: _environ_of(pid, name) for name in ("XDG_CACHE_HOME", "HOME")}
            page = browser.new_page()
            page.set_content(_page_with_every_family())
            assert page.evaluate("() => document.body.getBoundingClientRect().width") > 0
            page.screenshot()
    finally:
        _kill_group(pidfile)

    lines, _times, role, _argv_of, _start = _read(log, real)
    opened = [dict(call, role=role(call["pid"])) for call in paths_of_calls(lines, OPEN_CALLS) if _CACHE_FILE.search(os.path.basename(call["path"]))]
    return {
        "parent_pid": pid,
        "parent_environ": environ,
        "log_lines": len(lines),
        "cache_files_under_the_two_folders": _cache_files_under(xdg, home),
        "cache_file_opens": opened,
    }


@pytest.mark.timeout(120, method="thread")
def test_the_stand_in_stays_in_the_engine_s_place_and_its_group_is_killed_whole(tmp_path):
    """The tool, without a browser. A fake engine (a script that starts a child and waits for it) is launched through the stand-in
    as the core launches the engine: the leader of a process group of its own (``_detached``). Once the fake engine says its child
    runs (a signal file, no pause), the process the launcher holds must be alive and be the fake engine's parent, strace: with the
    stand-in that exec'd ``setsid``, setsid forked (its caller led a group), its parent exited 0 at once, and the core saw the engine
    exit during startup (candidate 44161687675, job 134356188701). The group the cleanup kills is the launcher's, it holds strace and
    the fake engine's child, and nothing of it is left afterwards."""
    if shutil.which("strace") is None:
        pytest.fail("needs strace (apt install strace): without it the stand-in cannot be tried", pytrace=False)
    _require_strace_can_trace(tmp_path)
    real = tmp_path / "real" / "firefox"
    real.parent.mkdir()
    # The signal, written whole (a rename) once the child runs: the child's pid and the fake engine's parent, the process strace is.
    signal_file = tmp_path / "started"
    real.write_text('#!/bin/sh\nsleep 300 &\necho "$! $PPID" > %s.tmp && mv %s.tmp %s\nwait\n' % (signal_file, signal_file, signal_file))
    real.chmod(0o755)
    log, pidfile = tmp_path / "strace.log", tmp_path / "stand-in.pid"
    stand_in = _stand_in(str(real), tmp_path / "engine", log, pidfile)
    proc = _detached([stand_in], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        started = wait_until(signal_file.exists, 30, lambda: time.sleep(0.05))
        child, engine_parent = (int(word) for word in signal_file.read_text().split()) if started else (None, None)
        exited_with = proc.poll()
        pgid = _group_of(pidfile)
        members = _group_members(pgid) if pgid is not None else []
        comms = sorted(Path("/proc/%d/comm" % p).read_text().strip() for p in members if Path("/proc/%d/comm" % p).exists())
        killed = _kill_group(pidfile)
        proc.wait(timeout=30)
        left = _wait_for_exit(pgid) if pgid is not None else []
    finally:
        _kill_group(pidfile)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=30)
    assert started, "the fake engine did not start its child under the stand-in"
    assert exited_with is None and engine_parent == proc.pid, (
        "the process the launcher holds (pid %d, exited with %s) is not the one that runs the engine (its parent is %s): the launcher would "
        "see the engine gone" % (proc.pid, exited_with, engine_parent))
    assert pgid == proc.pid and pgid != os.getpgrp(), "the group is not the one the launcher gave (group %s, pid %d)" % (pgid, proc.pid)
    assert "strace" in comms and child in members, "the group holds %s (%s), not strace and the child %s" % (members, comms, child)
    assert killed == pgid and not left, "after the kill of group %s: killed %s, left %s" % (pgid, killed, left)


@pytest.mark.timeout(900, method="thread")
def test_the_warm_parent_reads_the_bundle_from_fontconfig_cache_and_does_not_scan_it(firefox_binary, tmp_path, monkeypatch):
    """The id is the one of the warm-cache test this file was; what it asserts is the 72's behaviour (see the docstring of the module)."""
    if shutil.which("strace") is None:
        pytest.fail("needs strace (apt install strace): without it nothing is measured", pytrace=False)
    _require_strace_can_trace(tmp_path)

    xdg, home = tmp_path / "xdg-cache", tmp_path / "home"
    xdg.mkdir()
    home.mkdir()
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg))
    monkeypatch.setenv("HOME", str(home))
    for variable in ("FONTCONFIG_FILE", "FONTCONFIG_PATH"):
        monkeypatch.delenv(variable, raising=False)

    first = _launch(firefox_binary, tmp_path / "first", xdg, home)
    second = _launch(firefox_binary, tmp_path / "second", xdg, home)
    launches = {"first": first, "second": second}

    where = _evidence_dir()
    if where is not None:
        try:
            where.mkdir(parents=True, exist_ok=True)
            (where / "result.json").write_text(json.dumps(
                {"test": "the-engine-writes-and-reads-no-fontconfig-cache", "platform": sys.platform, "seed": SEED,
                 "xdg_cache_home": str(xdg), "home": str(home), "launches": launches}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        except Exception as exc:  # a record never changes the outcome
            print("the record could not be written:", repr(exc))

    # The measurement is valid or the test says it cannot judge: the browser was traced, and the two folders reached its parent.
    for name, launch in launches.items():
        assert launch["log_lines"] > 0, "%s launch: strace wrote nothing, the browser was not traced" % name
        assert launch["parent_environ"] == {"XDG_CACHE_HOME": str(xdg), "HOME": str(home)}, (
            "%s launch: the parent's environment carries %r, not the folders of the test (XDG_CACHE_HOME=%s, HOME=%s): a clean result would say nothing"
            % (name, launch["parent_environ"], xdg, home))
    # The assertions: nothing written, nothing opened, on either launch.
    for name, launch in launches.items():
        assert not launch["cache_files_under_the_two_folders"], (
            "%s launch: fontconfig cache files were written under XDG_CACHE_HOME or HOME: %s"
            % (name, launch["cache_files_under_the_two_folders"][:6]))
        assert not launch["cache_file_opens"], (
            "%s launch: %d open(s) of a fontconfig cache file by the browser, by role %s: %s"
            % (name, len(launch["cache_file_opens"]), sorted({o["role"] for o in launch["cache_file_opens"]}),
               [(o["role"], o["call"], o["path"], o["result"]) for o in launch["cache_file_opens"][:6]]))
