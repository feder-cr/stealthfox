"""No fontconfig file of the host is opened, and the screenshot draws the bundle even when the host's caches are poisoned (e2e, Linux).

Why Linux only: fontconfig exists only there. On Windows the parent rebuilds a font from the path a text run carries with DirectWrite, which opens the
file by its path and has no configuration and no cache of fonts to read; this test has no Windows form (the row of ``ci/required-suites.json`` says so:
``linux_only``).

It replaces the test of the warm cache (``test_the_parent_reads_the_bundle_from_fontconfig_s_cache_linux_e2e.py``), which asked that a second launch read
fontconfig's cache of the bundle. The engine no longer has that behaviour, on purpose: it runs fontconfig on its own empty configuration. It reads no
``fonts.conf``, no rule, no cache folder and no GTK or Xft font option, it does not show ``<GRE>/fonts`` to fontconfig (the core declares
``gfx.bundled-fonts.activate=0`` on Linux), and the screenshot takes the file and the face of each text run from the bundle's manifest. So the host's
fontconfig can neither decide a face nor be asked.

What the test does, in one launch under strace (the stand-in of ``tests/_strace_stand_in.py``: the engine's folder as links, whose executable runs the real
one under ``strace -f`` in its place):

  (a) POISONS the caches first. Fontconfig names the cache of a folder by the md5 of its path and trusts it while the folder's mtime is the one the cache
      recorded. The test makes a copy of the engine's fonts folder (links to the files) WITHOUT one ``.ttc`` (``msgothic5_32.ttc``: MS Gothic, MS PGothic,
      MS UI Gothic), gives the copy the mtime of the real folder, and has ``fc-cache`` write the cache of the copy AS IF it were the real folder
      (``<remap-dir as-path=...>``: the cache is named for the real path and lists the real path), once into ``$HOME/.fontconfig`` and once into
      ``$XDG_CACHE_HOME/fontconfig`` of the test, the two folders an old engine reads. A cache valid for the real folder that does not list that face. The
      test then asks fontconfig itself (``fc-list``, with the real folder and one cache folder) and fails if the face is listed or the real folder is
      not what it lists: a poison that is not in force would let every assertion below pass for the wrong reason;
  (b) asserts that NO process of the browser (the parent, the content processes, any other) OPENS a path under ``/etc/fonts``, a file called
      ``fonts.conf``, or a fontconfig cache file (``*.cache-*``, also the ``.NEW`` and ``.TMP-*`` it is written through), whatever the result of the open:
      an open that is refused (no such file) is a look at the host's configuration all the same. The other calls that look at a path
      (stat, access, readlink) are written to the evidence and not judged;
  (c) takes a screenshot of Japanese text in a bundled face (MS PGothic, which is face 2 of the ``.ttc`` the poison lacks) and asserts it equals the content's
      own drawing, as ``tests/test_a_screenshot_draws_the_text_of_the_bundled_fonts_as_the_content_does_e2e.py`` does: the same text as HTML (the parent
      rebuilds it for the screenshot) and as a canvas the content drew, in the same screenshot, equal byte by byte.

Red on the old engine: it opens ``/etc/fonts/fonts.conf`` (and the caches) at ``FcInit``, and with the poisoned cache the parent asks fontconfig which file is the
face of the text run, which does not list it: it draws another file's outlines (a font of the host), so the two boxes differ. Green on the engine that runs
fontconfig on its own empty configuration.

The environment reaches the browser as it does for a user: the test sets ``HOME`` and ``XDG_CACHE_HOME`` in its own environment (and ``XDG_CONFIG_HOME`` to a
folder with nothing in it; the core gives the engine empty configuration folders of its own, whatever the test sets), and the core composes the rest of the
engine's environment from it. ``FONTCONFIG_FILE`` and ``FONTCONFIG_PATH`` of the runner are taken off.

Evidence, whatever the verdict: when ``RUNNER_TEMP`` is set the test writes ``result.json`` (the poison, what fontconfig says of it, every open of a
forbidden path with the role of its process, every other forbidden look, the boxes of the screenshot) and the screenshot under
``$RUNNER_TEMP/invpw-evidence/fontconfig-host-files/``.

Run: pytest tests/test_no_fontconfig_file_of_the_host_is_opened_and_the_screenshot_draws_the_bundle_linux_e2e.py -m e2e -v
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import _page_bytes as pb
from _waits import wait_until
from _strace_stand_in import (
    _detached, _group_members, _group_of, _kill_group, _LINE, _require_strace_can_trace, _RESUMED, _roles, _stand_in, _SYSCALLS, _wait_for_exit)
from test_a_screenshot_draws_the_text_of_the_bundled_fonts_as_the_content_does_e2e import (
    BLOCK_H, BLOCK_W, EVIDENCE_FOLDER, PIN, VIEWPORT, _dark, _integer_box, _page)

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="fontconfig is the Linux font system"),
]

SEED = 21

#: The face of the screenshot: MS PGothic is face 2 of msgothic5_32.ttc (face 0 is MS Gothic), the file the poison lacks.
FAMILY = "MS PGothic"
MISSING_FACE_FILE = "msgothic5_32.ttc"

#: What is traced: the opens (what the test judges), the other calls that look at a path (evidence), and the clones and the execve (the role of a process).
TRACE = _SYSCALLS + ",openat2"
OPEN_CALLS = ("open", "openat", "openat2")
_LOOK_CALLS = ("stat", "lstat", "newfstatat", "statx", "access", "faccessat", "faccessat2", "readlink")
#: Calls whose first argument is a directory descriptor (``-y`` prints its path: ``3</etc/fonts/conf.d>``, ``AT_FDCWD</cwd>``).
_AT_CALLS = ("openat", "openat2", "newfstatat", "statx", "faccessat", "faccessat2")

_QUOTED_FIRST = re.compile(r'^"((?:[^"\\]|\\.)*)"')
_AT_ARGS = re.compile(r'^([^,"]*),\s*"((?:[^"\\]|\\.)*)"')
_RETURN = re.compile(r"\)\s+=\s+(-?\d+)")
#: A fontconfig cache file: ``<md5 or uuid>-<arch>.cache-<n>``, and what it is written through (``.NEW``, ``.TMP-xxxxxx``).
_CACHE_FILE = re.compile(r"\.cache-\d+(\.|$)")

#: The folders an old engine reads a cache from, besides ``/var/cache/fontconfig``: the legacy ``~/.fontconfig`` and ``$XDG_CACHE_HOME/fontconfig``.
POISONED_FOLDERS = ("home", "xdg")


# --------------------------------------------------------------------------------------------------------------------------------------
#  What the log says (pure: unit-tested without a browser, tests/unit/test_fontconfig_cache_criterion.py)
# --------------------------------------------------------------------------------------------------------------------------------------
def is_a_fontconfig_file_of_the_host(path: str) -> bool:
    """A path the engine must never open: under ``/etc/fonts``, a file called ``fonts.conf`` (anywhere: a user's, the system's, a bundle's), or a
    fontconfig cache file (``*.cache-<n>`` and what it is written through)."""
    folder = posixpath.normpath(path)
    base = posixpath.basename(folder)
    return folder == "/etc/fonts" or folder.startswith("/etc/fonts/") or base == "fonts.conf" or _CACHE_FILE.search(base) is not None


def _full_path(dirfd: str, path: str) -> str:
    """The path a call names: absolute as it is; a relative one with the folder ``-y`` printed for its descriptor (``3</etc/fonts/conf.d>``)."""
    if path.startswith("/"):
        return posixpath.normpath(path)
    folder = re.search(r"<(.*)>", dirfd)
    return posixpath.normpath(posixpath.join(folder.group(1), path)) if folder else path


def _results_of_unfinished(lines) -> dict:
    """``{index of an unfinished call: its result}``: strace -f writes a call that another thread interrupts as "PID openat(...<unfinished ...>" and gives
    the result on the next line of that pid, "PID <... openat resumed>) = -1 ENOENT". An unfinished line with no resumed line has no entry."""
    pending, results = {}, {}
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if m and "<unfinished ...>" in m.group(3):
            pending[(int(m.group(1)), m.group(2))] = i
            continue
        r = _RESUMED.match(line)
        if r and (int(r.group(1)), r.group(2)) in pending:
            result = _RETURN.search(r.group(3))
            if result:
                results[pending.pop((int(r.group(1)), r.group(2)))] = int(result.group(1))
    return results


def paths_of_calls(lines, calls) -> list:
    """``[{"line", "pid", "call", "path", "result"}]``: every call of ``calls`` on the log, with the path it names, whatever its result (``None`` when the log
    has none: an unfinished call with no resumed line). A call that names a path through a descriptor with no printed folder keeps the relative path."""
    results = _results_of_unfinished(lines)
    found = []
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if not m or m.group(2) not in calls:
            continue
        call, rest = m.group(2), m.group(3)
        if call in _AT_CALLS:
            args = _AT_ARGS.match(rest)
            path = _full_path(args.group(1), args.group(2)) if args else None
        else:
            args = _QUOTED_FIRST.match(rest)
            path = posixpath.normpath(args.group(1)) if args else None
        if path is None:
            continue
        result = _RETURN.search(rest)
        found.append({"line": i, "pid": int(m.group(1)), "call": call, "path": path,
                      "result": int(result.group(1)) if result else results.get(i)})
    return found


def host_fontconfig_looks(lines, real: str) -> dict:
    """``{"opens": [...], "other": [...]}``: the opens of a fontconfig file of the host by any process of the browser, and (evidence, not judged) the stat,
    access and readlink calls on one. Each has the role of its process (``parent``, ``content`` or ``other``)."""
    role, _argv = _roles(lines, real)
    out = {"opens": [], "other": []}
    for key, calls in (("opens", OPEN_CALLS), ("other", _LOOK_CALLS)):
        for call in paths_of_calls(lines, calls):
            if is_a_fontconfig_file_of_the_host(call["path"]):
                out[key].append(dict(call, role=role(call["pid"])))
    return out


def poison_config(as_path: str, copy: str, cache_dir: str) -> str:
    """The configuration ``fc-cache`` reads to write the poison: scan ``copy`` AS IF it were ``as_path`` (the cache is named for ``as_path`` and lists
    its path), into ``cache_dir`` only, and nothing else (no system folder, no rule)."""
    return ('<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n<fontconfig>\n'
            '  <remap-dir as-path="%s">%s</remap-dir>\n  <cachedir>%s</cachedir>\n</fontconfig>\n' % (as_path, copy, cache_dir))


def reader_config(folder: str, cache_dir: str) -> str:
    """The configuration that asks fontconfig what the cache holds for ``folder``: the folder and one cache folder, nothing else."""
    return ('<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n<fontconfig>\n'
            '  <dir>%s</dir>\n  <cachedir>%s</cachedir>\n</fontconfig>\n' % (folder, cache_dir))


# --------------------------------------------------------------------------------------------------------------------------------------
#  The test's own steps
# --------------------------------------------------------------------------------------------------------------------------------------
def _evidence_dir():
    base = os.environ.get("RUNNER_TEMP")
    return Path(base) / EVIDENCE_FOLDER / "fontconfig-host-files" if base else None


def _tool_env(conf: Path, home: Path) -> dict:
    """The environment of ``fc-cache`` and ``fc-list``: the test's own, with this one configuration and nothing of the variables the core strips."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FONTCONFIG_", "FC_"))}
    env["FONTCONFIG_FILE"] = str(conf)
    env["HOME"] = str(home)
    return env


def _run(argv, env) -> str:
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, "%s failed (%d): %s" % (" ".join(argv), done.returncode, (done.stderr or done.stdout)[-800:])
    return done.stdout


def _poison(work: Path, gre_fonts: str, home: Path, xdg_cache: Path) -> dict:
    """Write the poisoned cache of the real fonts folder into ``home/.fontconfig`` and ``xdg_cache/fontconfig``; -> what was written and what fontconfig says
    of each (the files it lists for the real folder, read back by ``fc-list`` from that cache folder alone)."""
    copy = work / "fonts-without-one-ttc"
    copy.mkdir()
    entries = sorted((e for e in os.scandir(gre_fonts) if e.is_file()), key=lambda e: e.name)
    assert any(e.name == MISSING_FACE_FILE for e in entries), "<GRE>/fonts has no %s: the poison has nothing to lack" % MISSING_FACE_FILE
    for entry in entries:
        if entry.name != MISSING_FACE_FILE:
            (copy / entry.name).symlink_to(entry.path)
    stat = os.stat(gre_fonts)
    # The cache is valid while the folder's mtime is the one it recorded (the package gives the folder 1767225600): the copy gets the real folder's own, in
    # nanoseconds, after the links, which moved it.
    os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    md5 = hashlib.md5(gre_fonts.rstrip("/").encode()).hexdigest()
    caches = {"home": home / ".fontconfig", "xdg": xdg_cache / "fontconfig"}
    said = {}
    for name, folder in caches.items():
        folder.mkdir(parents=True, exist_ok=True)
        conf = work / ("poison-%s.conf" % name)
        conf.write_text(poison_config(gre_fonts, str(copy), str(folder)), encoding="utf-8")
        _run(["fc-cache", "-f", "-v"], _tool_env(conf, home))
        reader = work / ("reader-%s.conf" % name)
        reader.write_text(reader_config(gre_fonts, str(folder)), encoding="utf-8")
        listed = sorted(line for line in _run(["fc-list", "-f", "%{file}\\n"], _tool_env(reader, home)).splitlines() if line.strip())
        said[name] = {
            "cache_folder": str(folder),
            "cache_files": sorted(f.name for f in folder.iterdir() if f.is_file()),
            "listed_files": sorted(set(listed)),
        }
    return {"copy": str(copy), "real_folder": gre_fonts, "md5_of_the_real_folder": md5, "mtime_ns": stat.st_mtime_ns,
            "font_files_in_the_real_folder": [e.name for e in entries], "caches": said}


def _poison_problems(poison: dict) -> list:
    """Why the poison is not in force (empty when it is): a cache that fontconfig does not read for the real folder, or that still lists the face, is no poison."""
    problems = []
    real = poison["real_folder"]
    for name, said in poison["caches"].items():
        mine = [f for f in said["cache_files"] if f.startswith(poison["md5_of_the_real_folder"]) and _CACHE_FILE.search(f)]
        if not mine:
            problems.append("%s: no cache named for the real folder (%s-*.cache-*) in %s (it holds %s)"
                            % (name, poison["md5_of_the_real_folder"], said["cache_folder"], said["cache_files"]))
        listed = said["listed_files"]
        if not listed:
            problems.append("%s: fontconfig lists no font for the real folder %s with this cache" % (name, real))
        elif any(posixpath.dirname(f) != real for f in listed):
            problems.append("%s: fontconfig lists files outside the real folder: %s" % (name, [f for f in listed if posixpath.dirname(f) != real][:3]))
        if any(posixpath.basename(f) == MISSING_FACE_FILE for f in listed):
            problems.append("%s: fontconfig lists %s for the real folder: the cache is not the poisoned one (the folder was scanned again)" % (name, MISSING_FACE_FILE))
    return problems


@pytest.fixture(scope="module")
def launch(firefox_binary, tmp_path_factory):
    """The one launch under strace, with the caches poisoned: -> {poison, looks, measured, whole, dom, cv, ...}; the record is written before any assertion."""
    for tool in ("strace", "fc-cache", "fc-list"):
        if shutil.which(tool) is None:
            pytest.fail("needs %s (apt install strace fontconfig): without it nothing is measured" % tool, pytrace=False)
    work = tmp_path_factory.mktemp("fcfiles")
    _require_strace_can_trace(work)
    from invisible_playwright import InvisiblePlaywright

    real = os.path.realpath(firefox_binary)
    gre_fonts = os.path.join(os.path.dirname(real), "fonts")
    home, xdg_cache, xdg_config = work / "home", work / "xdg-cache", work / "xdg-config"
    for folder in (home, xdg_cache, xdg_config):
        folder.mkdir()
    out = {"poison": _poison(work, gre_fonts, home, xdg_cache)}

    run = work / "run"
    run.mkdir()
    log, pidfile = run / "strace.log", run / "stand-in.pid"
    stand_in = _stand_in(firefox_binary, run / "engine", log, pidfile, syscalls=TRACE, fd_paths=True)
    shot, measured = None, None
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("HOME", str(home))
            patch.setenv("XDG_CACHE_HOME", str(xdg_cache))
            patch.setenv("XDG_CONFIG_HOME", str(xdg_config))
            for variable in ("FONTCONFIG_FILE", "FONTCONFIG_PATH"):
                patch.delenv(variable, raising=False)
            with InvisiblePlaywright(seed=SEED, binary_path=stand_in, headless=True, pin=PIN) as browser:
                page = browser.new_context(viewport=VIEWPORT).new_page()
                page.set_content(_page())
                page.evaluate("fam => { window.DONE = false; window.ERR = null;"
                              " draw(fam).then(r => { window.R = r; window.DONE = true; },"
                              " e => { window.ERR = String(e); window.DONE = true; }); }", FAMILY)
                page.wait_for_function("window.DONE === true", timeout=60_000)
                out["page_error"] = page.evaluate("window.ERR")
                measured = page.evaluate("window.R")
                shot = page.screenshot(type="png")
    finally:
        _kill_group(pidfile)
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    out["log_lines"] = len(lines)
    out["looks"] = host_fontconfig_looks(lines, real)
    out["measured"], out["shot"] = measured, shot
    if shot is not None and measured is not None:
        whole = pb.unfiltered(shot)
        out["whole"] = {"w": whole["w"], "h": whole["h"]}
        out["dom"] = _integer_box("DOM", measured["dom"])
        out["cv"] = _integer_box("canvas", measured["cv"])
        out["dom_img"] = pb.crop(whole, out["dom"]["x"], out["dom"]["y"], out["dom"]["width"], out["dom"]["height"])
        out["cv_img"] = pb.crop(whole, out["cv"]["x"], out["cv"]["y"], out["cv"]["width"], out["cv"]["height"])
        out["diff"] = pb.pixels_differ(out["dom_img"], out["cv_img"])
    where = _evidence_dir()
    if where is not None:
        try:
            where.mkdir(parents=True, exist_ok=True)
            record = {k: v for k, v in out.items() if k not in ("shot", "dom_img", "cv_img")}
            (where / "result.json").write_text(json.dumps(record, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
            if shot is not None:
                (where / "page.png").write_bytes(shot)
        except Exception as exc:  # a record never changes the outcome
            print("the record could not be written:", repr(exc))
    return out


# --------------------------------------------------------------------------------------------------------------------------------------
#  The tests
# --------------------------------------------------------------------------------------------------------------------------------------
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
def test_the_caches_of_the_host_hold_a_valid_cache_of_the_bundle_that_lacks_a_face(launch):
    """The precondition of the two below, in fontconfig's own words: without it a clean log and an equal screenshot would prove nothing."""
    problems = _poison_problems(launch["poison"])
    assert not problems, "the poison is not in force, so the test measures nothing: %s" % "; ".join(problems)


@pytest.mark.timeout(900, method="thread")
def test_no_process_of_the_browser_opens_a_fontconfig_file_of_the_host(launch):
    problems = _poison_problems(launch["poison"])
    assert not problems, "the poison is not in force, so the test measures nothing: %s" % "; ".join(problems)
    assert launch["log_lines"] > 0, "strace wrote nothing: the browser was not traced"
    opens = launch["looks"]["opens"]
    assert not opens, (
        "%d open(s) of a fontconfig file of the host by the browser (under /etc/fonts, a fonts.conf, or a *.cache-* cache), by role: %s. The first ones: %s. "
        "Looks that are not opens (stat, access, readlink), not judged: %d"
        % (len(opens), sorted({o["role"] for o in opens}),
           [(o["role"], o["call"], o["path"], o["result"]) for o in opens[:8]], len(launch["looks"]["other"])))


@pytest.mark.timeout(900, method="thread")
def test_the_screenshot_of_japanese_text_in_a_bundled_face_is_the_content_s_drawing_with_the_caches_poisoned(launch):
    problems = _poison_problems(launch["poison"])
    assert not problems, "the poison is not in force, so the test measures nothing: %s" % "; ".join(problems)
    assert launch["page_error"] is None, "the page could not draw the two blocks: %s" % launch["page_error"]
    measured, whole, dom, cv = launch["measured"], launch["whole"], launch["dom"], launch["cv"]
    assert measured["dpr"] == 1, "the device pixel ratio is %r, not 1: the boxes would be resampled" % measured["dpr"]
    assert (dom["width"], dom["height"]) == (cv["width"], cv["height"]) == (BLOCK_W, BLOCK_H), (dom, cv)
    assert measured["lines"] == 6, "the block has %r lines, not 6" % measured["lines"]
    assert (whole["w"], whole["h"]) == (VIEWPORT["width"], VIEWPORT["height"]), (
        "the screenshot is %dx%d for a viewport of %dx%d: the boxes are not where the page measured them"
        % (whole["w"], whole["h"], VIEWPORT["width"], VIEWPORT["height"]))
    dom_img, cv_img, diff = launch["dom_img"], launch["cv_img"], launch["diff"]
    # a box with no text in it would be equal to another box with no text in it
    assert _dark(dom_img) > 0, "the DOM box of %s is blank: the screenshot has no text there" % FAMILY
    assert _dark(cv_img) > 0, "the canvas box of %s is blank: the SVG image drew no text" % FAMILY
    assert dom_img["data"] == cv_img["data"], (
        "%s: the text the screenshot rebuilt in the parent (the DOM box) is not the text the content drew (the canvas box): %d of %d pixels differ, the first at %r, "
        "inside the box %r. With the caches of the host poisoned (a valid cache of the bundle without %s), the parent drew the face from another file."
        % (FAMILY, diff["pixels"], BLOCK_W * BLOCK_H, diff["first"], diff["box"], MISSING_FACE_FILE))
