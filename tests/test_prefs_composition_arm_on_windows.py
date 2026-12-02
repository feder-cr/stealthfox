"""The arm of the prefs composition that exists on Windows only: the hidden desktop.

``test_a_hidden_desktop_writes_no_sandbox_pref_and_nothing_hides_by_pref`` is skipped on every other system (the hidden desktop is a Windows path),
and a skip is red in the whole unit suite of the candidate, so it is a file of its own and only the row of Windows lists it (``tests/test_prefs_composition_arm.py``
keeps what runs on both).
"""
from __future__ import annotations

import sys

import pytest

from invisible_core import generate_profile
from invisible_playwright._cursor import ENGINE_PYTHON
from invisible_playwright._session import build_prefs

from test_prefs_composition_arm import LOCALE, SEED, TZ

pytestmark = pytest.mark.unit


@pytest.mark.skipif(sys.platform != "win32",
                    reason="the hidden desktop is a Windows path")
def test_a_hidden_desktop_writes_no_sandbox_pref_and_nothing_hides_by_pref():
    """The window is hidden by WHERE the browser is created, not by a pref.

    ⛔ `zoom.stealth.cloak_windows` must never come back: from 2026-06-11 to
    2026-09-20 it switched on a DWMWA_CLOAK inside the binary, and the owner
    chose a stock engine on that surface. The two sandbox workarounds of
    2026-05 (§P16, #18 Bug A) are gone: the core writes NO ``security.sandbox.*``
    pref, with or without the desktop, and the hidden desktop is made to fit the
    browser's own sandbox. The levels are therefore Firefox 159's own defaults
    (content level 9, browser/app/profile/firefox.js:1701; GPU level 2 on Windows,
    modules/libpref/init/StaticPrefList.yaml:18839-18847, both unchanged from the
    FIREFOX_159_0_RELEASE tag), and this test asserts no value of them: only that
    the core wrote none. What the caller's own ``extra_prefs`` name is the caller's.
    """
    without = build_prefs(profile=generate_profile(SEED), locale=LOCALE,
                          timezone=TZ, extra_prefs=None,
                          virtual_display=False,
                          cursor_engine=ENGINE_PYTHON, humanize=True)
    hidden = build_prefs(profile=generate_profile(SEED), locale=LOCALE,
                         timezone=TZ, extra_prefs=None,
                         virtual_display=True,
                         cursor_engine=ENGINE_PYTHON, humanize=True)
    overridden = build_prefs(profile=generate_profile(SEED), locale=LOCALE,
                             timezone=TZ,
                             extra_prefs={"security.sandbox.gpu.level": 1},
                             virtual_display=True,
                             cursor_engine=ENGINE_PYTHON, humanize=True)

    for prefs in (without, hidden, overridden):
        assert "zoom.stealth.cloak_windows" not in prefs, (
            "the in-binary cloak pref is back")
    for name, prefs in (("without a desktop", without), ("with a hidden desktop", hidden)):
        assert [k for k in prefs if k.startswith("security.sandbox.")] == [], (
            "the core wrote a sandbox pref %s: Firefox 159's own level is the one retail has" % name)
    assert [k for k in overridden if k.startswith("security.sandbox.")] == ["security.sandbox.gpu.level"], (
        "the caller named one sandbox pref and the core added another beside it")
    assert overridden["security.sandbox.gpu.level"] == 1, (
        "the caller's own value did not pass through")
