"""The server API never starts the browser with `-headless`.

`headless=True` is the normal user parameter on every entry point and means a real window on a hidden display. The server API
(`launch_server`) used to pass it to the engine as `-headless` (no window at all, and no hidden display), a second path nobody tests.
It now gives the engine `headless: false` for both values, and `headless=True` goes through the shared decision
(`_resolve_headless`), which starts the hidden display.

Red on the code that forwards the flag: the params carry `headless: True` and no display is started.
"""
from __future__ import annotations

import types

import pytest

from _lab_egress import an_exit
from invisible_core import SessionLocale

from invisible_playwright import _session, launcher
from invisible_playwright._juggler import remote


class RecordingDisplay:
    def __init__(self) -> None:
        self.started = 0

    def start(self) -> None:
        self.started += 1

    def stop(self) -> None:
        pass

    def launch_env(self):
        return {}


@pytest.fixture
def display(monkeypatch):
    vd = RecordingDisplay()
    geo = types.SimpleNamespace(timezone="Europe/Rome", locale=SessionLocale.of("it-IT"), exit=an_exit(),
                                geolocation_override=lambda: None)
    monkeypatch.delenv(_session.TRUE_HEADLESS_ENV, raising=False)
    monkeypatch.setattr("invisible_core.prepare_session_geo", lambda *_a, **_k: geo)
    monkeypatch.setattr("invisible_playwright._engine.resolve_executable", lambda _p: "firefox")
    monkeypatch.setattr(_session, "make_virtual_display", lambda: vd)
    monkeypatch.setattr("invisible_core.make_virtual_display", lambda: vd)
    monkeypatch.setattr(launcher.InvisiblePlaywright, "_build_prefs", lambda _s: {})
    monkeypatch.setattr(launcher.InvisiblePlaywright, "_build_env", lambda _s, _p: {})
    return vd


@pytest.mark.parametrize("headless", [True, False])
@pytest.mark.parametrize("virtual_display", [True, False])
def test_the_engine_is_never_told_to_run_headless(display, headless, virtual_display):
    session = launcher.InvisiblePlaywright(seed=1, headless=headless)
    params = remote._launch_params(session, virtual_display=virtual_display, headless=headless, timeout_ms=None, notes=[])
    assert params["headless"] is False


@pytest.mark.parametrize("virtual_display", [True, False])
def test_headless_true_goes_through_the_hidden_display(display, virtual_display):
    """`headless=True` is not tied to `virtual_display`: the hidden display is the meaning of headless."""
    session = launcher.InvisiblePlaywright(seed=1, headless=True)
    remote._launch_params(session, virtual_display=virtual_display, headless=True, timeout_ms=None, notes=[])
    assert display.started == 1
    assert session._virtual_display is display


def test_headless_false_without_a_private_display_starts_none(display):
    session = launcher.InvisiblePlaywright(seed=1, headless=False)
    remote._launch_params(session, virtual_display=False, headless=False, timeout_ms=None, notes=[])
    assert display.started == 0
    assert session._virtual_display is None


def test_the_docstring_does_not_promise_a_true_headless():
    assert "true headless" not in remote.launch_server.__doc__
