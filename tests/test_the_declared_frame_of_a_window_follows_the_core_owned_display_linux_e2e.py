"""On Linux the declared frame is in the real GTK window when the core owns the display, whatever a window manager's properties say, and is not there when it does not.

What it holds: the GTK declared-frame gtests of the engine (``TestStealthDeclaredFrameGtk.cpp``, deleted from the engine: a gtest process is forced to ``MOZ_HEADLESS`` and
never opens a GDK display, so ``CreateTopLevelWindow`` gave no window and each of them stopped at its first assertion). The decision was ``StealthGtkHasDeclaredFrame``
(``widget/gtk/StealthFrameGtk.cpp``): the declared frame is the client area's subtraction of a GTK window if, and only if, the core declared the display its own
(``zoom.stealth.display.core_owned``, written by the core as true exactly for the display it started for ``headless=True``).

WHY THE REAL WINDOW IS READ FROM THE X SERVER. A page cannot tell: the outer size a page reads is the one declared at birth (``StealthDeclaredPopupOuterSize``), and a
resize is mapped from the declared window to the real one by the difference, so ``outerWidth - innerWidth`` is the declared frame whatever frame the real window has
(``test_popup_geometry_is_the_declared_frame_e2e.py`` holds that number). What differs is the REAL window: its client area is the real window less the margin the widget
declares (``GetBounds() - GetClientBounds()``, the gtest's own words), so the X server's width of the popup's toplevel less the page's ``innerWidth`` (the client area, at
scale 1.0 in device pixels) is ``2 * border`` when the widget takes the declared frame and 0 when it takes Mozilla's, which has no frame around a window no window manager
draws one for. The test reads that width through a connection of its own to the display (``_x_window_frame.XFrame``), the real thing and not a number the engine says.

Three launches of a popup (``window.open`` from a click, 500x400), the screen pinned to 1920x1080 at scale 1.0 (the declared frame is then the core's ``WINDOW_FRAME_BY_DPR[1.0]``):

  1. ``test_a_popup_on_the_display_the_core_owns_has_the_declared_frame_in_its_real_window``: the display the core started, no window manager. X width less ``innerWidth``
     is ``2 * border``. The control of the measure, and the gtest's first assertion (the declared frame answers for the window). Green on the old engine too.
  2. ``test_a_display_that_answers_as_a_window_manager_still_gives_the_declared_frame``: the same launch; once the page is up, the root window of the display is given the
     properties a window manager gives it (``_NET_SUPPORTING_WM_CHECK``, ``_NET_WM_STATE_FULLSCREEN`` in ``_NET_SUPPORTED``, read back from the server first) and a popup
     is opened after that. X width less ``innerWidth`` is still ``2 * border``. The gtest ``ADisplayWithAWindowManagerStillTakesTheDeclaredFrameWhenTheCoreOwnsIt`` did
     the same with the same properties and no window manager started.
  3. ``test_a_display_the_core_does_not_own_gives_a_popup_no_declared_frame``: the pref is false when the core did not start the display (``headless=False``: the
     session has no virtual display, core 08), the way a headed launch has it: the browser is launched headed on a private Xvfb of the test (``a_display_of_its_own``), every
     screen pref declared as always. X width less ``innerWidth`` is 0: Mozilla's client area is the window's own. The gtest ``APrefFalseTakesMozillasClientAreaNotTheDeclaredFrame``
     asked for "not the declared frame" and a client offset of (0, 0). The pref cannot be set after the launch: the core writes it as a fact of the session and an
     ``extra_prefs`` value is overwritten (core README, ``tests/test_display_core_owned.py`` of the core), so the case is reached by the launch that makes it false.

RED ON THE ENGINE OF ROUND 6 (series 6716db9bfedb, before the client offset and core-owned change), by construction. There the decision was
``StealthHasDeclaredFrame(window) && NoWindowManager()``, ``NoWindowManager()`` being ``!gdk_x11_screen_supports_net_wm_hint(_NET_WM_STATE_FULLSCREEN)``, and the pref was
not read. In 2 the root answers as a window manager, ``NoWindowManager()`` is false, the popup's client area is Mozilla's and X width less ``innerWidth`` is 0, not
``2 * border``. In 3 no window manager is on the private display, ``NoWindowManager()`` is true whatever the pref says, the popup takes the declared frame and X width less
``innerWidth`` is ``2 * border``, not 0. In 1 round 6 is green: it is the measure's control.

NOT HERE: the client offset of the gtest ``AGtkWindowsClientOffsetIsItsOwnNotTheDeclaredMargin`` (``GetScreenBounds().TopLeft() + GetClientOffset() == WidgetToScreenOffset()``
and a client offset of (0, 0)). ``BrowserParent`` places a page-opened popup from ``GetClientOffset()``, so it is held on a real launch by the select dropdown and the tooltip
twins (``test_a_select_dropdown_opens_at_its_element_e2e.py``, ``test_a_tooltip_opens_at_the_pointer_e2e.py``: popup against the element's real screen rectangle, equal to retail
within one and two device pixels), which the evidence of the round measured 8 device pixels away at scale 1.0 with the declared margin as the offset.

The engine that answers these values is not released yet: on the engine of the pin this test is red, on purpose, as the window tests of the same suite are. Linux only: the
decision is the GTK widget's; Windows has its own (``TestStealthDeclaredFrameWin.cpp``, ``test_popup_geometry_is_the_declared_frame_e2e.py``).
"""
from __future__ import annotations

import sys

import pytest
from _fission_frames import Sites
from _os_focus import a_display_of_its_own
from _popup_geometry import PIN, frame_of_the_declaration
from _waits import wait_until
from _x_window_frame import XFrame

pytestmark = [pytest.mark.e2e,
              pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the decision is the GTK widget's: Windows has its own frame (test_popup_geometry_is_the_declared_frame_e2e.py)")]

#: The deadline of a wait for the popup's window to be as the engine makes it, in seconds.
DEADLINE_S = 30
#: The title of the popup's page: its toplevel is found on the display by ``_NET_WM_NAME``.
POPUP_TITLE = "declared-frame-probe"
MAIN = ("<!doctype html><title>main</title><button id='open' onclick=\"window.open('%s', 'p', 'width=500,height=400')\">open</button>")
POPUP = "<!doctype html><title>%s</title>" % POPUP_TITLE


def _real_width_less_inner_width(binary, headless, display_of, answer_as_a_window_manager, expected):
    """A popup is opened from a click and ``(X width of its toplevel, innerWidth)`` is read until the X width less the inner width is ``expected`` (or the deadline: the last
    reading is returned either way, so the caller's assertion names what was read). ``display_of(session)`` names the display the session's browser is on, with the
    environment a connection to it needs set; ``answer_as_a_window_manager`` gives the root a window manager's properties once the first page is up."""
    from invisible_playwright import InvisiblePlaywright

    with Sites() as sites:
        sites.route("A", "/popup", POPUP)
        sites.route("A", "/main", MAIN % sites.url("A", "/popup"))
        session = InvisiblePlaywright(seed=42, pin=PIN, binary_path=binary, headless=headless, humanize=False)
        with session as browser:
            assert (session._virtual_display is not None) == headless, (
                "the session has %s virtual display for headless=%r: the core declares the display its own exactly for the one it started" % (
                    "a" if session._virtual_display is not None else "no", headless))
            x = XFrame(display_of(session))
            try:
                page = browser.new_page()
                page.goto(sites.url("A", "/main"), wait_until="load", timeout=30000)
                if answer_as_a_window_manager:
                    x.answer_as_a_window_manager()
                    assert x.window_manager_check() is not None, "the properties of a window manager were not put on the root window of the display"
                    # The properties reach the engine as events of its display connection; its main loop has turned over by the time it has answered the page twice.
                    page.evaluate("() => 1")
                    page.evaluate("() => 1")
                with page.expect_popup(timeout=30000) as info:
                    page.click("#open", timeout=30000)
                popup = info.value
                popup.wait_for_load_state("load", timeout=30000)
                seen = {}

                def settled():
                    inner = popup.evaluate("() => innerWidth")
                    window = x.window_titled(POPUP_TITLE)
                    seen["now"] = {"inner_width": inner, "x_width": x.width_of(window) if window else None}
                    return window is not None and inner > 0 and seen["now"]["x_width"] - inner == expected

                wait_until(settled, DEADLINE_S, lambda: popup.wait_for_timeout(100))
                return seen["now"]
            finally:
                x.stop_answering()
                x.close()


def _the_core_displays(monkeypatch):
    """``display_of`` for a session on the display the core started: its name, and the cookie its server asks for in ``XAUTHORITY`` for this test's connection."""
    def display_of(session):
        env = session._virtual_display.launch_env()
        monkeypatch.setenv("XAUTHORITY", env["XAUTHORITY"])
        return env["DISPLAY"]

    return display_of


def _verdict(reading, expected, what):
    width, inner = reading["x_width"], reading["inner_width"]
    return ("%s: the X server's width of the popup's window is %r and the page's innerWidth %r, so the window is %r wider than its client area; it must be %d"
            % (what, width, inner, None if width is None or inner is None else width - inner, expected))


def test_a_popup_on_the_display_the_core_owns_has_the_declared_frame_in_its_real_window(firefox_binary, monkeypatch):
    declared = 2 * frame_of_the_declaration().border
    reading = _real_width_less_inner_width(firefox_binary, True, _the_core_displays(monkeypatch), False, declared)
    assert reading["x_width"] is not None and reading["x_width"] - reading["inner_width"] == declared, _verdict(
        reading, declared, "on the display the core started, with no window manager, the declared frame is not in the real window")


def test_a_display_that_answers_as_a_window_manager_still_gives_the_declared_frame(firefox_binary, monkeypatch):
    declared = 2 * frame_of_the_declaration().border
    reading = _real_width_less_inner_width(firefox_binary, True, _the_core_displays(monkeypatch), True, declared)
    assert reading["x_width"] is not None and reading["x_width"] - reading["inner_width"] == declared, _verdict(
        reading, declared, "on the display the core started, with the root answering as a window manager, the declared frame is not in the real window")


def test_a_display_the_core_does_not_own_gives_a_popup_no_declared_frame(firefox_binary, monkeypatch):
    with a_display_of_its_own(monkeypatch) as display:
        reading = _real_width_less_inner_width(firefox_binary, False, lambda session: display, False, 0)
    assert reading["x_width"] is not None and reading["x_width"] - reading["inner_width"] == 0, _verdict(
        reading, 0, "on a display the core did not start (headless=False, zoom.stealth.display.core_owned false) the popup's real window has the declared frame in it")
