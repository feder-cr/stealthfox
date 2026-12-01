"""The retired `INVPW_TRUE_HEADLESS` is refused at launch, on every entry point, before anything starts.

The product runs one path, the tested one: a real browser window on a hidden display. The variable used to opt into
another path (Firefox `-headless`, no window), and it worked on the async API only. It is retired, and a variable that is
set and does nothing is a setting the caller believes in, so it is refused with a clear error, never ignored in silence.

Red on the code that still honours it: there the launch goes on past the check (to the network, the display, the
browser), and each stand-in below fails the test the moment anything starts.
"""
from __future__ import annotations

import asyncio

import pytest

from invisible_playwright import _session, async_api, launcher
from invisible_playwright._juggler import remote

VALUES = ["1", "0", "true", "yes"]


class Started(AssertionError):
    pass


def _nothing_may_start(monkeypatch):
    """Every first step of a launch (the network, the display, the browser) fails the test if it is reached."""
    def boom(name):
        def _raise(*_a, **_k):
            raise Started("%s was reached: the launch went on past the retired variable" % name)
        return _raise

    for mod in (launcher, async_api):
        monkeypatch.setattr(mod, "prepare_session_geo", boom("prepare_session_geo"))
        monkeypatch.setattr(mod, "resolve_executable", boom("resolve_executable"))
    monkeypatch.setattr(remote, "_launch_params", boom("_launch_params"))
    monkeypatch.setattr(_session, "make_virtual_display", boom("make_virtual_display"))
    monkeypatch.setattr(launcher, "sync_playwright", boom("sync_playwright"))
    monkeypatch.setattr(async_api, "async_playwright", boom("async_playwright"))


def _says_what_to_do(excinfo):
    text = str(excinfo.value)
    assert "INVPW_TRUE_HEADLESS" in text
    assert "retired" in text
    assert "real browser window on a hidden display" in text
    assert "Unset INVPW_TRUE_HEADLESS" in text


@pytest.mark.parametrize("value", VALUES)
def test_the_sync_entry_point_refuses_it_before_anything_starts(monkeypatch, value):
    _nothing_may_start(monkeypatch)
    monkeypatch.setenv(_session.TRUE_HEADLESS_ENV, value)
    with pytest.raises(ValueError) as excinfo:
        with launcher.InvisiblePlaywright(seed=1, headless=True):
            pass
    _says_what_to_do(excinfo)


@pytest.mark.parametrize("value", VALUES)
def test_the_async_entry_point_refuses_it_before_anything_starts(monkeypatch, value):
    _nothing_may_start(monkeypatch)
    monkeypatch.setenv(_session.TRUE_HEADLESS_ENV, value)

    async def launch():
        async with async_api.InvisiblePlaywright(seed=1, headless=True):
            pass

    with pytest.raises(ValueError) as excinfo:
        asyncio.run(launch())
    _says_what_to_do(excinfo)


def test_the_server_launch_refuses_it_before_anything_starts(monkeypatch):
    _nothing_may_start(monkeypatch)
    monkeypatch.setenv(_session.TRUE_HEADLESS_ENV, "1")
    with pytest.raises(ValueError) as excinfo:
        remote.launch_server(headless=True)
    _says_what_to_do(excinfo)


def test_an_empty_variable_is_not_set(monkeypatch):
    """The shell idiom `INVPW_TRUE_HEADLESS=` unsets it for the child: an empty value is no setting, so no refusal."""
    monkeypatch.setenv(_session.TRUE_HEADLESS_ENV, "")
    _session.refuse_retired_true_headless()


def test_without_the_variable_nothing_is_refused(monkeypatch):
    monkeypatch.delenv(_session.TRUE_HEADLESS_ENV, raising=False)
    _session.refuse_retired_true_headless()


@pytest.mark.parametrize("headless", [False, True])
def test_the_hidden_display_is_the_only_path_left(monkeypatch, headless):
    """With the variable unset, `headless=True` always goes to the hidden display; there is no branch around it."""
    monkeypatch.delenv(_session.TRUE_HEADLESS_ENV, raising=False)

    class Display:
        started = 0

        def start(self):
            self.started += 1

    shown = Display()
    monkeypatch.setattr(_session, "make_virtual_display", lambda: shown)
    session = launcher.InvisiblePlaywright(seed=1, headless=headless)
    assert session._resolve_headless() is False
    assert shown.started == (1 if headless else 0)
    assert session._virtual_display is (shown if headless else None)
