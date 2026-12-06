"""On Linux the stock browser and the retail reference of the twins are launched on a display the wrapper's own mechanism makes, never on the job's.

The rows of the stock twins run pytest WITHOUT ``xvfb-run`` (only the ``wrapper.e2e.suite.*`` rows get it), and ours is given a display of its own by the wrapper (``make_virtual_display``,
started for every session), so ours drew and the browsers it is compared with died: ``Failed to launch the browser process ... no DISPLAY environment variable specified`` on all four
cases of ``wrapper.e2e.stock_twin.intersection`` (engine candidate, Linux). No browser and no X server are needed to see it: the display is a fake with the core's interface
(``start``, ``launch_env``, ``stop``), the launch is recorded, and the process has no ``DISPLAY`` of its own.

Known-bad input: a launch that carries no ``DISPLAY``, or the one of the job; a display that is not stopped when the launch fails. The green case is the display of the wrapper's mechanism in the
environment of both browsers on Linux, started before the launch and stopped after it, and nothing made on Windows (a stock client cannot be spawned on another desktop).
"""
from __future__ import annotations

import pytest

import _fake_stock_playwright
import _retail_reference
import _stock_twin

pytestmark = pytest.mark.unit

WRAPPERS_DISPLAY = ":4242"


class FakeDisplay:
    """The interface of ``invisible_core.make_virtual_display()`` on Linux: what ``launch_env`` returns is what the real one returns (``None`` names a variable to remove)."""

    def __init__(self, events):
        self.events = events

    def start(self):
        self.events.append("display started")

    def stop(self):
        self.events.append("display stopped")

    def launch_env(self):
        return {"DISPLAY": WRAPPERS_DISPLAY, "XAUTHORITY": "/run/wrapper/Xauthority", "WAYLAND_DISPLAY": None}


@pytest.fixture
def job_without_a_display(monkeypatch):
    """The environment of a job that runs pytest without xvfb-run: no X, and a Wayland socket that must not reach the browser."""
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("XAUTHORITY", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-job")


@pytest.fixture
def on_linux(monkeypatch):
    """The wrapper's mechanism on Linux: ``make_virtual_display`` gives the fake, and the events of the display and of the launch go in one list."""
    events = []
    monkeypatch.setattr(_stock_twin, "on_linux", lambda: True, raising=False)
    monkeypatch.setattr(_stock_twin, "make_virtual_display", lambda: FakeDisplay(events), raising=False)
    return events


def test_the_stock_browser_is_launched_on_the_display_of_the_wrapper(monkeypatch, job_without_a_display, on_linux):
    launches = _fake_stock_playwright.install(monkeypatch, on_linux)
    _stock_twin._on_stock("1920x1080-dpr1.0", lambda page, chrome: {})
    env = launches[0].get("env") or {}
    assert env.get("DISPLAY") == WRAPPERS_DISPLAY, ("the stock launch of the twins carries DISPLAY=%r, not the display of the wrapper's mechanism (%r): the rows run pytest without xvfb-run, "
                                                      "so the browser has no screen; start make_virtual_display() for it as the wrapper does for ours (_stock_twin.OwnDisplay)" % (env.get("DISPLAY"), WRAPPERS_DISPLAY))
    assert env.get("XAUTHORITY") == "/run/wrapper/Xauthority"
    assert "WAYLAND_DISPLAY" not in env
    assert on_linux == ["display started", "launch", "browser closed", "display stopped"]


def test_the_display_of_a_stock_launch_that_fails_is_stopped(monkeypatch, job_without_a_display, on_linux):
    _fake_stock_playwright.install(monkeypatch, on_linux, fail=True)
    with pytest.raises(AssertionError, match="BROKEN CONTROL"):
        _stock_twin._on_stock("1920x1080-dpr1.0", lambda page, chrome: {})
    assert on_linux == ["display started", "launch", "display stopped"]


def test_the_stock_launch_on_windows_makes_no_display_and_leaves_the_environment_as_it_is(monkeypatch, job_without_a_display):
    events = []
    monkeypatch.setattr(_stock_twin, "on_linux", lambda: False, raising=False)
    monkeypatch.setattr(_stock_twin, "make_virtual_display", lambda: FakeDisplay(events), raising=False)
    launches = _fake_stock_playwright.install(monkeypatch, events)
    _stock_twin._on_stock("1920x1080-dpr1.0", lambda page, chrome: {})
    env = launches[0].get("env") or {}
    assert events == ["launch", "browser closed"]
    assert "DISPLAY" not in env and env.get("WAYLAND_DISPLAY") == "wayland-job"


class _Launched(Exception):
    pass


def test_the_retail_reference_is_launched_on_the_display_of_the_wrapper_and_it_is_stopped_with_it(monkeypatch, tmp_path, job_without_a_display, on_linux):
    seen = {}

    def popen(argv, env=None, **kwargs):
        on_linux.append("launch")
        seen["env"] = env
        raise _Launched()

    monkeypatch.setattr(_retail_reference.subprocess, "Popen", popen)
    with pytest.raises(_Launched):
        _retail_reference.RetailSession(str(tmp_path / "firefox"), 1.0).__enter__()
    env = seen["env"] or {}
    assert env.get("DISPLAY") == WRAPPERS_DISPLAY, ("the retail launch carries DISPLAY=%r, not the display of the wrapper's mechanism (%r): the rows run pytest without xvfb-run, "
                                                      "so the browser has no screen" % (env.get("DISPLAY"), WRAPPERS_DISPLAY))
    assert env.get("XAUTHORITY") == "/run/wrapper/Xauthority" and "WAYLAND_DISPLAY" not in env
    assert env.get("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS") == "1"
    assert on_linux == ["display started", "launch", "display stopped"]
