"""The tooltip of an element with a ``title`` opens at the pointer as it does on retail Firefox 159, in the top document and in a frame of another site.

THIS IS A PRODUCT MEASUREMENT, NOT A PAGE-VISIBLE ONE: a page cannot read where a tooltip opens. But the point the browser opens it at is the event's screen point
(``ChromeTooltipListener::MouseMove`` keeps ``ScreenPointLayoutDevicePix`` of the mouse event, ``nsDocShellTreeOwner.cpp``, and ``XULBrowserWindow.showTooltip`` in the parent
calls ``#remoteBrowserTooltip.openPopupAtScreen(x / devicePixelRatio, y / devicePixelRatio)``). The engine declares the window origin and the chrome offset to the content
process, so that event point is a DECLARED screen point; opened as it is, the tooltip would sit away from the pointer by (declared - real) origin, and, in a frame of another
process, by the declared chrome offset of its matrix as well. The engine maps the point back to the real one in the parent, before the popup opens (the tooltip map).

THE VERDICT IS "THE SAME OFFSET AS RETAIL". Retail Firefox 159 (the official build, driven by Marionette alone, no Playwright, headed on a display of its own: ``_retail_reference``) does the
same steps, one browser at a time, on the same local pages, at the same display scale and in a window of the same outer size as ours (the retail window is set to it, and both inner sizes are compared first: a difference is BROKEN CONTROL); the tooltip's offset from the pointer on ours equals retail's within two device pixels. The rule Firefox computes
(``tooltip_offset()``: ``LookAndFeel::kDefaultTooltipOffset`` = 21 CSS pixels, widget/LookAndFeel.h:349, ``nsMenuPopupFrame::GetMargin`` layout/xul/nsMenuPopupFrame.cpp:2249; on Windows
``GetTooltipOffsetVertical``, widget/windows/nsLookAndFeel.cpp:43-51, makes it ceil(21 * cursor size / 32) when the system cursor size is not 32) is in each record as a cross-check
(``rule_dy``) and is not the verdict: a record whose retail offset is not the rule is a finding about the rule, printed with both.

What it does, per display case (the four of the window tests), on each browser (launched with Marionette so that the test can read its chrome): a page of the top site has a 120x40 box with a
``title`` at (40, 40), and a frame of another site, 420x200 at (30, 120), with the same box at (40, 40) of its document. For each of the two boxes:

  * the pointer goes away from the box and then onto its centre (the client's own mouse on ours, mouse events through the window's widget from chrome scope on retail); the test waits for
    ``#remoteBrowserTooltip`` of the browser window to be ``open`` (after ``ui.tooltip.delay_ms``); the chrome window is focused first, because ``showTooltip`` shows nothing in a window that
    has no focus;
  * from chrome, the popup's real screen rectangle (``getOuterScreenRect()``) and the REAL screen position of the pointer are read, in CSS pixels of the chrome: the content-area rectangle of the
    ``<browser>`` plus the point in the page, converted with the chrome window's ``windowUtils.toScreenRectInCSSUnits`` (the widget as it really is);
  * ``dx`` and ``dy`` are the popup's left less the pointer's x and its top less the pointer's y, in DEVICE pixels of the chrome.

RED WITHOUT THE TOOLTIP MAP. With the declared point opened as it is, the popup is at the pointer plus (declared window origin - real window origin) (and, in the frame, plus the
declared chrome offset less the real one): on Linux the window manager's frame and the host's chrome are not retail's, on Windows the real chrome has other heights, so at least one
of the two offsets is more than two device pixels away from retail's at every case, and the assertion prints both records.

The engine that answers these values is not released yet: this test is red on an engine that declares the window origin without the map, on purpose.
"""
from __future__ import annotations

import math
import sys
from typing import Any, Dict

import pytest
from _fission_frames import Sites
from _retail_reference import Driver, run_retail_twin
from _stock_twin import both, differences
from _window_origin import CASES, DEADLINE_S, wait_for

pytestmark = pytest.mark.e2e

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


def _wait_state(driver: Driver, state: str) -> Dict[str, Any]:
    seen: Dict[str, Any] = {}

    def look() -> bool:
        seen.update(driver.chrome.script(STATE_JS))
        return seen["state"] == state

    wait_for(driver, look, DEADLINE_S)
    return seen


def _measured(driver: Driver, point: Dict[str, float]) -> Dict[str, Any]:
    """The popup and the pointer once two looks 100 ms apart agree."""
    read = driver.chrome.script(MEASURE_JS, (point,))
    for _ in range(int(DEADLINE_S * 10)):
        driver.wait_for_timeout(100)
        again = driver.chrome.script(MEASURE_JS, (point,))
        if again == read:
            return again
        read = again
    return read


def _relation(read: Dict[str, Any], rule: int) -> Dict[str, Any]:
    """The popup and the pointer, the offset between them in device pixels of the chrome, and the rule's offset as a cross-check."""
    dpr = read["dpr"]
    dx = (read["popup"]["left"] - read["pointer"]["x"]) * dpr
    dy = (read["popup"]["top"] - read["pointer"]["y"]) * dpr
    return {"popup": read["popup"], "pointer": read["pointer"], "dx": round(dx, 3), "dy": round(dy, 3), "rule_dy": round(rule * dpr, 3)}


def _steps(sites, driver: Driver) -> Dict[str, Any]:
    """What one browser does: the pointer onto each box, the tooltip against the pointer, the pointer away. {"scales": ..., "measured": {top, frame}}."""
    driver.goto(sites.url("A", "/page"))
    scales = driver.scales()
    wait_for(driver, lambda: driver.chrome.script(FOCUS_JS)["focus"], DEADLINE_S)
    focus = driver.chrome.script(FOCUS_JS)
    rule = tooltip_offset()
    measured: Dict[str, Any] = {}
    for name, origin in (("top", (0, 0)), ("frame", FRAME_AT)):
        point = {"x": origin[0] + BOX[0] + BOX[2] // 2, "y": origin[1] + BOX[1] + BOX[3] // 2}
        driver.move(*AWAY)
        driver.move(point["x"] - 20, point["y"] - 10)
        driver.move(point["x"], point["y"], steps=4)
        opened = _wait_state(driver, "open")
        assert opened["state"] == "open", "no tooltip opened over the box with a title of the %s document (popup state %r; the chrome window had focus: %r)" % (name, opened, focus)
        measured[name] = _relation(_measured(driver, point), rule)
        driver.move(*AWAY)
        closed = _wait_state(driver, "closed")
        assert closed["state"] == "closed", "the tooltip of the %s document did not close when the pointer left (popup state %r)" % (name, closed)
    return {"scales": scales, "measured": measured}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_tooltip_opens_at_the_pointer_as_on_retail(firefox_binary, monkeypatch, case):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads
    with Sites() as sites:
        sites.route("A", "/page", lambda handler: TOP % sites.url("B", "/tip"))
        sites.route("B", "/tip", FRAME)
        retail, ours = run_retail_twin(case, firefox_binary, lambda driver: _steps(sites, driver))
    # two device pixels: the point is a device pixel and the popup's position is rounded once more
    relation = lambda record: {name: {key: value[key] for key in ("dx", "dy")} for name, value in record["measured"].items()}  # noqa: E731
    differing = differences(relation(retail), relation(ours), {"dx": 2.0, "dy": 2.0}, "measured")
    assert not differing, (
        "%s: the tooltip of ours is not where retail's is against the pointer (dx, dy in device pixels of each chrome; rule_dy is the offset Firefox's own rule gives on this host):\n  %s%s"
        % (case, "\n  ".join(differing), both(case, retail, ours, "retail")))
