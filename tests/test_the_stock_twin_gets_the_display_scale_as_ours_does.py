"""The stock browser of the twins is launched with ``layout.css.devPixelsPerPx`` as the STRING ours is launched with, for every case.

The pref is a string pref of Firefox. Stock Playwright puts the user prefs through ``Browser.enable`` and its Juggler sets a number with ``setIntPref``, which fails on a string
pref: ``BrowserType.launch: Protocol error (Browser.enable): NS_ERROR_UNEXPECTED [nsIPrefBranch.setIntPref]`` on all four cases of every stock twin (engine candidate, windows row
``wrapper.e2e.stock_twin.dnd``), each one a BROKEN CONTROL with no finding about ours. No browser is needed to see it: the launch is recorded, and what ours is declared with is read from the
core's own composition for the same case.

Known-bad input: the number the old code passed (``1.25``); the green case is the string, equal to ours, for each of the four cases.
"""
from __future__ import annotations

import pytest

import _stock_twin
from _window_origin import CASES

pytestmark = pytest.mark.unit

PREF = "layout.css.devPixelsPerPx"


class _Page:
    pass


class _Context:
    def new_page(self):
        return _Page()


class _Browser:
    def new_context(self, **kwargs):
        return _Context()

    def close(self):
        pass


class _Firefox:
    def __init__(self, launches):
        self._launches = launches

    def launch(self, **kwargs):
        self._launches.append(kwargs)
        return _Browser()


class _Playwright:
    def __init__(self, launches):
        self.firefox = _Firefox(launches)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def stock_launches(monkeypatch):
    """The launches of ``p.firefox.launch`` that ``_stock_twin._on_stock`` makes, recorded, with no browser behind them."""
    launches = []
    monkeypatch.setattr(_stock_twin, "stock_client", lambda: (lambda: _Playwright(launches)))
    monkeypatch.setattr(_stock_twin, "Chrome", type("FakeChrome", (), {"close": lambda self: None}))
    return launches


def _ours(case, lab_exit):
    from invisible_playwright import InvisiblePlaywright

    dpr, panel = CASES[case]
    pin = {"screen.width": panel[0], "screen.height": panel[1], "screen.dpr": dpr}
    return InvisiblePlaywright(seed=42, pin=pin, binary_path="not-launched", headless=True, humanize=False, timezone="America/New_York")._build_prefs()[PREF]


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_stock_launch_gets_the_scale_as_the_string_ours_gets(case, stock_launches, lab_exit):
    _stock_twin._on_stock(case, lambda page, chrome: {})
    assert len(stock_launches) == 1
    prefs = stock_launches[0]["firefox_user_prefs"]
    value = prefs[PREF]
    assert isinstance(value, str), ("%s of the stock launch for %s is %r (%s): a number goes through setIntPref and the launch fails; ours is declared as a string, "
                                    "give stock the same (_window_origin.scale_pref)" % (PREF, case, value, type(value).__name__))
    assert value == _ours(case, lab_exit)
    assert prefs["marionette.port"] == 0 and isinstance(prefs["marionette.port"], int)
