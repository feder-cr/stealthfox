"""The first launch from a path Firefox has never run from works on Windows.

⛔ MEASURED 2026-09-04, AND THREE GATES HAD BEEN SAYING IT FOR FOUR DAYS. On
Windows the very first launch after a fresh install exited with 3221226505
(0xC0000409), before the protocol could be used and without printing a line;
the second launch on the same machine worked, and every one after that. The
daily user-install run on windows-latest was red from 2026-08-31, the release
pipeline's Windows gate was red on the last two engines, and the full e2e
against a fresh cache reproduced it, and nobody read them as one thing.

What died was Firefox's LAUNCHER process, not the browser. On a path it has
never run from, firefox.exe runs as the launcher first, forwards the Juggler
pipe to the real browser process, and records that in the registry per
executable path. The forwarding code read the pipe from CRT descriptors 3 and
4, which is what a Node.js parent provides. This client passes the pipe as
PW_PIPE_READ / PW_PIPE_WRITE handles and opens no descriptor 3, so
_get_osfhandle(3) tripped the CRT's invalid-parameter handler and the launcher
died before creating anything. On the next run Firefox found a launcher
timestamp with no browser timestamp, disabled the launcher for that path, and
started the browser directly. That is why it failed exactly once per machine,
and why every experiment on the CONTENT of the cache directory came back clean:
the state was keyed by the path and lived in the registry.

This test puts the engine in the state a stranger's machine is in, by running
it from a path it has never run from, and launches once. It is the
reproduction, made permanent.

⛔ A PATH OF ITS OWN, NOT THE BINARY UNDER TEST WITH ITS VALUES DELETED. The
launcher state is per executable path, and the e2e runs four workers that all
launch that same path. Measured 2026-10-11 on firefox-41 under `-n 4`: this test
failed once with no Launcher timestamp, and 5 times in 8 with two other
processes launching the same path. A second launch that finds a Launcher
timestamp without a Browser one reads it as a crashed launcher and turns the
launcher off for the path (`Browser` = 0), so the state this test deleted was
being rewritten by its neighbours. All 36 of those neighbouring launches
succeeded: Firefox runs without the launcher. The copy below is hard links
where the volume allows it, so it costs no disk. Against an engine before firefox-27 it
fails; from firefox-27 on, the launcher forwards the handles named in the
environment and the launch succeeds with the launcher process still enabled.

Windows only: no other platform has a launcher process. e2e: it launches the
engine. It touches HKCU for one executable path, which the launcher rewrites
on the next launch anyway.
"""
from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import sys

import pytest

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(sys.platform != "win32", reason="the launcher process exists only on Windows"),
    # In the serial lane: copying the engine tree between two volumes and launching from it starves the browsers of the
    # parallel pass. In run 45033639069 the whole runner went 3 to 9 times slower while it ran (51.5 s against a median of
    # 6.3 s), and a neighbour's Runtime.evaluate got no response in 30 s. Its own verdict reads no duration.
    pytest.mark.wall_clock,
]

LAUNCHER_KEY = r"Software\Mozilla\Firefox\Launcher"
#: The values the launcher keeps per executable path, from LauncherRegistryInfo.cpp.
LAUNCHER_VALUES = ("Image", "Launcher", "Browser", "Telemetry", "Blocklist")


def _forget_this_path(exe: str) -> None:
    """Delete the launcher's registry values for `exe`: the state of a machine
    that has never run this binary from this path."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LAUNCHER_KEY, 0, winreg.KEY_SET_VALUE) as key:
        for suffix in LAUNCHER_VALUES:
            try:
                winreg.DeleteValue(key, exe + "|" + suffix)
            except FileNotFoundError:
                pass


def _timestamps(exe: str) -> dict:
    """The launcher and browser timestamps the two processes wrote, or None each."""
    import winreg

    out = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LAUNCHER_KEY) as key:
        for suffix in ("Launcher", "Browser"):
            try:
                out[suffix] = winreg.QueryValueEx(key, exe + "|" + suffix)[0]
            except FileNotFoundError:
                out[suffix] = None
    return out


#: The Application Event Log source the launcher writes its failures to (kEventSourceName in
#: browser/app/winlauncher/ErrorHandler.cpp). Its payload names the failing call's file and line.
LAUNCHER_EVENT_SOURCE = "Firefox Launcher"
#: Shown as "absent" when the key has no such value, so the message always says which ones were looked for.
EVIDENCE_SUFFIXES = ("Image", "Launcher", "Browser", "LauncherCrashTime", "Blocklist", "Telemetry")


def _utc_now_iso() -> str:
    """The moment as the event log's @SystemTime writes it (UTC, millisecond, Z)."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _launcher_values_text(exe: str) -> str:
    """Every value under the launcher key whose name starts with `exe` (case-insensitive, as Windows
    compares paths), raw, with the expected suffixes listed as "absent" when missing."""
    import winreg

    found = {}
    prefix = (exe + "|").lower()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LAUNCHER_KEY) as key:
        i = 0
        while True:
            try:
                name, value, kind = winreg.EnumValue(key, i)
            except OSError:
                break
            i += 1
            if name.lower().startswith(prefix):
                found[name[len(prefix):]] = f"{value!r} (reg type {kind})"
    lines = [f"  {exe}|{suffix} = {found.pop(suffix, 'absent')}" for suffix in EVIDENCE_SUFFIXES]
    lines += [f"  {exe}|{suffix} = {raw}" for suffix, raw in sorted(found.items())]
    return "\n".join(lines)


def _launcher_events_text(since_iso: str) -> str:
    """The Application Event Log entries from the launcher's source written since `since_iso`."""
    query = (f"*[System[Provider[@Name='{LAUNCHER_EVENT_SOURCE}'] and "
             f"TimeCreated[@SystemTime>='{since_iso}']]]")
    done = subprocess.run(["wevtutil", "qe", "Application", f"/q:{query}", "/f:text", "/c:20", "/rd:true"],
                          capture_output=True, timeout=30)
    out = done.stdout.decode("utf-8", errors="replace").strip()
    err = done.stderr.decode("utf-8", errors="replace").strip()
    if done.returncode != 0:
        return f"wevtutil exited {done.returncode}: {err or out}"
    return out or "no entry from this source since the test started"


def _evidence(exe: str, since_iso: str) -> str:
    """What the machine says about the launcher for `exe`, to append to a failure message. Never raises:
    a red test must stay the red it was, with whatever could be read next to it."""
    parts = ["\n--- launcher evidence (diagnostic only) ---"]
    try:
        parts.append(f"registry values under HKCU, key {LAUNCHER_KEY}, for this path:\n{_launcher_values_text(exe)}")
    except BaseException as exc:  # noqa: BLE001 - a diagnostic must not replace the failure
        parts.append(f"registry values could not be read: {type(exc).__name__}: {exc}")
    try:
        parts.append(f"Application event log, source '{LAUNCHER_EVENT_SOURCE}', since {since_iso}:\n"
                     f"{_launcher_events_text(since_iso)}")
    except BaseException as exc:  # noqa: BLE001
        parts.append(f"event log could not be read: {type(exc).__name__}: {exc}")
    return "\n".join(parts)


def _link_or_copy(src: str, dst: str) -> str:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return dst


@pytest.fixture
def new_path(firefox_binary, tmp_path):
    """The engine under test at a path no Firefox has run from, and the launcher
    values for that path removed afterwards so runs do not pile them up."""
    tree = tmp_path / "engine"
    shutil.copytree(os.path.dirname(os.path.normpath(firefox_binary)), tree,
                    copy_function=_link_or_copy)
    exe = os.path.normpath(str(tree / os.path.basename(firefox_binary)))
    yield exe
    _forget_this_path(exe)


def test_the_first_launch_from_a_new_path_works(new_path):
    """⛔ Both halves matter. The launch must succeed, AND the launcher process
    must have run and created the browser: a launcher timestamp followed by a
    later browser timestamp. A success with the launcher disabled would be the
    second-launch path, which always worked, and would prove nothing.
    """
    from invisible_playwright import InvisiblePlaywright

    exe = new_path
    started = _utc_now_iso()
    assert not any(_timestamps(exe).values()), "this path has run before" + _evidence(exe, started)

    with InvisiblePlaywright(binary_path=exe, headless=True, seed=1) as browser:
        page = browser.new_context().new_page()
        page.goto("about:blank")
        assert page.evaluate("1 + 1") == 2

    stamps = _timestamps(exe)
    assert stamps["Launcher"], "the launcher process never recorded a start, so this was not a first launch" + _evidence(exe, started)
    assert stamps["Browser"], (
        "the launcher recorded a start and the browser never did: the launcher "
        "died before creating it, which is the first-launch failure this test exists for" + _evidence(exe, started))
    assert stamps["Browser"] != 0, "the launcher was disabled after a failure instead of running" + _evidence(exe, started)
    assert stamps["Launcher"] < stamps["Browser"], (
        "the browser timestamp predates the launcher's, so the browser that ran "
        "was not the one this launcher created" + _evidence(exe, started))
