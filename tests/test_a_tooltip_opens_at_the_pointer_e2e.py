"""The tooltip of an element with a ``title`` opens on the real screen at the pointer, in the top document and in a frame of another site.

THIS IS A PRODUCT MEASUREMENT, NOT A PAGE-VISIBLE ONE: a page cannot read where a tooltip opens. But the point the browser opens it at is the event's screen point
(``ChromeTooltipListener::MouseMove`` keeps ``ScreenPointLayoutDevicePix`` of the mouse event, ``nsDocShellTreeOwner.cpp``, and ``XULBrowserWindow.showTooltip`` in the parent
calls ``#remoteBrowserTooltip.openPopupAtScreen(x / devicePixelRatio, y / devicePixelRatio)``). The engine declares the window origin and the chrome offset to the content
process, so that event point is a DECLARED screen point; opened as it is, the tooltip would sit away from the pointer by (declared - real) origin, and, in a frame of another
process, by the declared chrome offset of its matrix as well. The engine maps the point back to the real one in the parent, before the popup opens (the tooltip map).

What it does, per display case (the four of the window tests): the browser is launched with Marionette (``-marionette -remote-allow-system-access``, the route of
``test_a_select_dropdown_opens_at_its_element_e2e.py``). A page of the top site has a 120x40 box with a ``title`` at (40, 40), and a frame of another site, 420x200 at (30, 120),
with the same box at (40, 40) of its document. For each of the two boxes:

  * the client's own mouse (``page.mouse.move``) goes away from the box and then onto its centre; the test waits for ``#remoteBrowserTooltip`` of the browser window to be ``open``
    (after ``ui.tooltip.delay_ms``); the chrome window is focused first, because ``showTooltip`` shows nothing in a window that has no focus;
  * from chrome, the popup's real screen rectangle (``getOuterScreenRect()``) and the REAL screen position of the pointer are read, in CSS pixels of the chrome: the content-area
    rectangle of the ``<browser>`` plus the point in the page, converted with the chrome window's ``windowUtils.toScreenRectInCSSUnits`` (the widget as it really is);
  * Firefox opens an unanchored tooltip with its left at the pointer and its top ``LookAndFeel::TooltipOffsetVertical`` below it (``nsMenuPopupFrame::GetMargin``,
    layout/xul/nsMenuPopupFrame.cpp:2249). The offset is ``LookAndFeel::kDefaultTooltipOffset`` = 21 CSS pixels (widget/LookAndFeel.h:349); on Windows
    ``GetTooltipOffsetVertical`` (widget/windows/nsLookAndFeel.cpp:43-51) makes it ceil(21 * cursor size / 32) when the system cursor size (SPI_GETCURSORSIZE, 0x2028) is
    not 32. The expected offset is computed from that rule (``tooltip_offset()``), so it holds for any cursor size: the popup's left less the pointer's x is 0 and its top
    less the pointer's y is that offset, each
    within two device pixels (the point is a device pixel and the popup's position is rounded once more), in the top document and in the frame alike.

RED WITHOUT THE TOOLTIP MAP. With the declared point opened as it is, the popup is at the pointer plus (declared window origin - real window origin) (and, in the frame, plus the
declared chrome offset less the real one): on Linux the window manager's frame and the host's chrome are not retail's, on Windows the real chrome has other heights, so at least one
of the two offsets is more than two device pixels away from (0, 21) at every case, and the assertion prints both, with the popup and the pointer.

The engine that answers these values is not released yet: this test is red on an engine that declares the window origin without the map, on purpose.
"""
from __future__ import annotations

import json
import math
import sys
from typing import Any, Dict, Tuple

import pytest
from _fission_frames import Sites, wait_frame
from _window_origin import CASES, DEADLINE_S, launch_case, wait_for

pytestmark = pytest.mark.e2e

MARIONETTE_ARGS = ["-marionette", "-remote-allow-system-access"]
#: ``LookAndFeel::kDefaultTooltipOffset`` (widget/LookAndFeel.h:349): how far below the pointer an unanchored tooltip opens, CSS pixels, at the default cursor size.
DEFAULT_TOOLTIP_OFFSET = 21
#: ``kDefaultCursorSize`` of ``GetTooltipOffsetVertical`` (widget/windows/nsLookAndFeel.cpp:44).
DEFAULT_CURSOR_SIZE = 32
#: ``MOZ_SPI_CURSORSIZE`` (widget/windows/nsLookAndFeel.h:44).
SPI_GETCURSORSIZE = 0x2028


def tooltip_offset() -> int:
    """The vertical tooltip offset Firefox computes on this host, by its own rule (widget/windows/nsLookAndFeel.cpp:43-51 on Windows; the default elsewhere)."""
    if sys.platform != "win32":
        return DEFAULT_TOOLTIP_OFFSET
    import ctypes
    from ctypes import wintypes
    size = wintypes.DWORD(DEFAULT_CURSOR_SIZE)
    if not ctypes.windll.user32.SystemParametersInfoW(SPI_GETCURSORSIZE, 0, ctypes.byref(size), 0):
        size = wintypes.DWORD(DEFAULT_CURSOR_SIZE)
    if size.value == DEFAULT_CURSOR_SIZE:
        return DEFAULT_TOOLTIP_OFFSET
    return math.ceil(DEFAULT_TOOLTIP_OFFSET * size.value / DEFAULT_CURSOR_SIZE)
#: The box that has the title: 120x40 at (40, 40) of its document.
BOX = (40, 40, 120, 40)
#: Where the mouse waits before it comes onto the box, in the top document.
AWAY = (700, 500)
FRAME_AT = (30, 120)

BOX_CSS = ("#b{position:absolute;box-sizing:border-box;left:40px;top:40px;width:120px;height:40px;background:#9bd}"
           "html,body{margin:0;padding:0}")
TOP = """<!doctype html><meta charset=utf-8><title>tooltip</title>
<style>%s #f{position:absolute;left:30px;top:120px;width:420px;height:200px;border:0}</style>
<body><div id=b title="the tooltip of the top document">box</div><iframe id=f src="%%s"></iframe>""" % BOX_CSS
FRAME = """<!doctype html><meta charset=utf-8><title>tooltip in a frame</title>
<style>%s</style><body><div id=b title="the tooltip of the frame">box</div>""" % BOX_CSS

FOCUS_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
win.focus();
return JSON.stringify({focus: win.document.hasFocus()});
"""
STATE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
return JSON.stringify({state: win.document.getElementById("remoteBrowserTooltip").state});
"""
MEASURE_JS = """
const [point] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const tip = win.document.getElementById("remoteBrowserTooltip");
const b = win.gBrowser.selectedBrowser.getBoundingClientRect();
const p = win.windowUtils.toScreenRectInCSSUnits(b.left + point.x, b.top + point.y, 0, 0);
const r = tip.getOuterScreenRect();
return JSON.stringify({state: tip.state, pointer: {x: p.left, y: p.top}, popup: {left: r.left, top: r.top, right: r.right, bottom: r.bottom}, dpr: win.devicePixelRatio});
"""


def _marionette():
    import webfont_probe

    m = webfont_probe._Marionette(webfont_probe.marionette_active_port())
    m.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {}}})
    m.call("Marionette:SetContext", {"value": "chrome"})
    return m


def _script(marionette, script: str, args=()) -> Dict[str, Any]:
    return json.loads(marionette.call("WebDriver:ExecuteScript", {"script": script, "args": list(args)})["value"])


def _wait_state(page, marionette, state: str) -> Dict[str, Any]:
    seen: Dict[str, Any] = {}

    def look() -> bool:
        seen.update(_script(marionette, STATE_JS))
        return seen["state"] == state

    wait_for(page, look, DEADLINE_S)
    return seen


def _measured(page, marionette, point: Dict[str, float]) -> Dict[str, Any]:
    """The popup and the pointer once two looks 100 ms apart agree."""
    read = _script(marionette, MEASURE_JS, [point])
    for _ in range(int(DEADLINE_S * 10)):
        page.wait_for_timeout(100)
        again = _script(marionette, MEASURE_JS, [point])
        if again == read:
            return again
        read = again
    return read


def _offset(read: Dict[str, Any]) -> Tuple[float, float]:
    """(popup left - pointer x, popup top - pointer y), CSS pixels of the chrome."""
    return (read["popup"]["left"] - read["pointer"]["x"], read["popup"]["top"] - read["pointer"]["y"])


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_tooltip_opens_at_the_pointer(firefox_binary, monkeypatch, case):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads below
    marionette = None
    reads: Dict[str, Dict[str, Any]] = {}
    with Sites() as sites:
        sites.route("A", "/page", lambda handler: TOP % sites.url("B", "/tip"))
        sites.route("B", "/tip", FRAME)
        try:
            with launch_case(firefox_binary, case, extra_args=MARIONETTE_ARGS, extra_prefs={"marionette.port": 0}) as browser:
                page = browser.new_page()
                page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
                frame = wait_frame(page, sites.origin["B"], "/tip", seconds=DEADLINE_S)
                wait_for(page, lambda: frame.evaluate("() => document.readyState") == "complete")
                marionette = _marionette()
                wait_for(page, lambda: _script(marionette, FOCUS_JS)["focus"], DEADLINE_S)
                focus = _script(marionette, FOCUS_JS)
                for name, origin in (("top", (0, 0)), ("frame", FRAME_AT)):
                    point = {"x": origin[0] + BOX[0] + BOX[2] // 2, "y": origin[1] + BOX[1] + BOX[3] // 2}
                    page.mouse.move(*AWAY)
                    page.mouse.move(point["x"] - 20, point["y"] - 10)
                    page.mouse.move(point["x"], point["y"], steps=4)
                    opened = _wait_state(page, marionette, "open")
                    assert opened["state"] == "open", (
                        "%s, %s document: no tooltip opened over the box with a title (popup state %r; the chrome window had focus: %r)" % (case, name, opened, focus))
                    reads[name] = _measured(page, marionette, point)
                    page.mouse.move(*AWAY)
                    closed = _wait_state(page, marionette, "closed")
                    assert closed["state"] == "closed", "%s, %s document: the tooltip did not close when the pointer left (popup state %r)" % (case, name, closed)
        finally:
            if marionette is not None:
                marionette.close()

    offset = tooltip_offset()
    for name, read in reads.items():
        tolerance = 2.0 / read["dpr"] + 0.01
        dx, dy = _offset(read)
        assert abs(dx) <= tolerance and abs(dy - offset) <= tolerance, (
            "%s, %s document: the tooltip opened at (left %r, top %r) on the real screen and the real pointer is at (%r, %r): it is (%r, %r) from the pointer, Firefox opens it at (0, %d), "
            "each within %r CSS pixels of the chrome (popup %r)"
            % (case, name, read["popup"]["left"], read["popup"]["top"], read["pointer"]["x"], read["pointer"]["y"], dx, dy, offset, tolerance, read["popup"]))
