"""The dropdown of a ``<select>`` opens at its element as it does on retail Firefox 159, in the top document and in a frame of another site.

THIS IS A PRODUCT MEASUREMENT, NOT A PAGE-VISIBLE ONE. A page cannot read where a dropdown opens. But the engine declares to the content process the window origin and the
chrome offset the page reads (not the host's), and the chrome actors of the browser that anchor a popup on screen (the select dropdown, the autocomplete list, the pickers,
the form validation bubble) compute their anchor in the content process with ``windowUtils.getElementBoundingScreenRect``: the declared window origin plus the box of the
element. The parent then opens the popup at those numbers, on the REAL screen. Unless the parent maps the declared point back to the real one, the dropdown opens away
from its element by the difference between the declared window and the real one (and, in a frame of another process, by the declared chrome offset too: the matrix of that process).

THE VERDICT IS "THE SAME AS RETAIL". The relation that is measured is not a number of ours: retail Firefox 159 (the official build, driven by Marionette alone, no Playwright, headed on
a display of its own: ``_retail_reference``) does the same steps, one browser at a time, on the same local pages, at the same display scale and in a window of the same outer size as ours (the retail window is set to it, and both inner sizes are compared first: a difference is BROKEN CONTROL), and ours must give the same relation. What retail does with the popup
(a margin, a flip, a rounding) is then in both, and what differs is ours. Playwright's own Firefox is not the reference here: it is not what a user runs, and it is not known to take Marionette.

What it does, per display case (the four of the window tests), on each browser, which is launched with Marionette so that the test can read the chrome of the browser. A page of the top site has a
``<select>`` (160x28 at (30, 20), page margin 0) and a frame of another site, 420x200 at (30, 120), with the same ``<select>`` at (40, 20) of its document. The rectangles are the ones the CSS of
the pages gives (everything is absolute, the margins are 0, nothing scrolls). For each of the two selects:

  * a real click at its centre (the client's mouse on ours, a mouse event through the window's widget from chrome scope on retail) opens the dropdown, and the test waits for the menulist popup of
    ``ContentSelectDropdown`` to be ``open``;
  * from chrome, two rectangles are read, in the CSS pixels of the chrome: the popup's real screen rectangle (``popup.getOuterScreenRect()``, the bounds of the popup's own widget) and the select's REAL
    screen rectangle, computed in the parent from the real geometry of the browser: the content-area rectangle of the ``<browser>`` plus the select's rectangle in the page, converted with the chrome
    window's ``windowUtils.toScreenRectInCSSUnits``;
  * ``dx`` and ``dy`` are the popup's left less the element's left and the popup's top less the element's bottom, in DEVICE pixels (the chrome's CSS pixels times the chrome's ``devicePixelRatio``,
    so the two browsers are compared in one unit); ours equals retail's within ONE device pixel, in the top document and in the frame.

THE RECORD: for each browser, the rectangles, and the scales: the page's ``devicePixelRatio`` (declared), the chrome's ``devicePixelRatio``, and the real scale of the screen read from chrome
(``nsIScreen.contentsScaleFactor``, ``defaultCSSScaleFactor``, ``displayDPI``). The element's rectangle is computed in the chrome's CSS pixels from the page's CSS pixels, so a page whose scale is
not the chrome's puts the element at the wrong place by their ratio: the record also keeps ``dx_scaled`` and ``dy_scaled``, against the element scaled by page ratio over chrome ratio, so a red twin
shows whether a scale mismatch between the page's CSS pixels and the chrome's is what moves the popup.

THE DIAGNOSIS (``_popup_evidence``): for each select, every failure of the steps and the verdict of the twin carry the click (CSS point, and the point the driver sent with its unit and its device point),
the scales, the select's box in its own document and, for the frame, the frame element's box in the top document, ``mozInnerScreenX/Y`` of the top and of the frame, whether the window was the active one and
had the focus when the click was sent and after it (chrome ``Services.focus.activeWindow``, ``document.hasFocus()``, the browsing context's ``isActive``, the content document's ``hasFocus()`` and ``visibilityState``, the
driver's ack of the click), and the popup's state after the click, at
the deadline and at a second look (a short wait on the same condition). The same record is written for every case, green or red, to ``$RUNNER_TEMP/invpw-evidence/popup-diagnostics/<case>-<browser>.json`` (the folder every job uploads), so
a green run leaves the numbers to compare with a red one. Without browsers: ``test_the_select_twin_says_what_it_clicked_and_where.py``.

The engine that answers these values is not released yet: this test is red on an engine that declares the window origin without the map of the popups, on purpose.
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from _fission_frames import Sites
from _popup_evidence import Diagnostics, click_record, look_at_activation, look_at_geometry
from _retail_reference import Driver, run_retail_twin
from _stock_twin import both, differences
from _window_origin import CASES, DEADLINE_S, wait_for

pytestmark = pytest.mark.e2e

TOP = """<!doctype html><meta charset=utf-8><title>select</title>
<style>html,body{margin:0;padding:0}
select{position:absolute;box-sizing:border-box;width:160px;height:28px;margin:0}
#s{left:30px;top:20px}#f{position:absolute;left:30px;top:120px;width:420px;height:200px;border:0}</style>
<body><select id=s><option>one</option><option>two</option><option>three</option></select><iframe id=f src="%s"></iframe>"""

FRAME = """<!doctype html><meta charset=utf-8><title>select in a frame</title>
<style>html,body{margin:0;padding:0}select{position:absolute;box-sizing:border-box;width:160px;height:28px;margin:0;left:40px;top:20px}</style>
<body><select id=s><option>one</option><option>two</option><option>three</option></select>"""

#: How long the second look at a popup that missed its deadline lasts (a diagnosis, after the verdict).
SECOND_LOOK_S = 2

#: The selects' rectangles in the top document's viewport, CSS pixels, as the CSS above gives them: x, y, width, height.
SELECTS = {"top": {"x": 30, "y": 20, "w": 160, "h": 28}, "frame": {"x": 30 + 40, "y": 120 + 20, "w": 160, "h": 28}}

# The reads of the browser chrome, in the script of Marionette (chrome scope).
POPUP_STATE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.querySelector("#ContentSelectDropdown > menupopup");
return JSON.stringify({state: popup ? popup.state : "no popup"});
"""

MEASURE_JS = """
const [rect] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.querySelector("#ContentSelectDropdown > menupopup");
const browser = win.gBrowser.selectedBrowser;
const b = browser.getBoundingClientRect();
const el = win.windowUtils.toScreenRectInCSSUnits(b.left + rect.x, b.top + rect.y, rect.w, rect.h);
const p = popup.getOuterScreenRect();
const plain = r => ({left: r.left, top: r.top, right: r.right, bottom: r.bottom});
return JSON.stringify({state: popup.state, element: plain(el), popup: plain(p), dpr: win.devicePixelRatio});
"""

CLOSE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.querySelector("#ContentSelectDropdown > menupopup");
popup.hidePopup();
return JSON.stringify({state: popup.state});
"""


def _wait_state(driver: Driver, state: str) -> Dict[str, Any]:
    """The popup's state once it is ``state`` (open or closed), polled. ``state`` is the last reading (at the deadline when it never came), ``after_click`` the first one."""
    reads: list = []

    def look() -> bool:
        reads.append(driver.chrome.script(POPUP_STATE_JS))
        return reads[-1]["state"] == state

    wait_for(driver, look, DEADLINE_S)
    return {"state": reads[-1]["state"], "after_click": reads[0], "at_deadline": reads[-1], "looks": len(reads)}


def _second_look(driver: Driver, state: str) -> Dict[str, Any]:
    """After a deadline that was missed: the same condition once more for ``SECOND_LOOK_S``, to say whether the popup came late (``reached``) and what it was when it did not. A diagnosis: the verdict is already red."""
    reads: list = []

    def look() -> bool:
        try:
            reads.append(driver.chrome.script(POPUP_STATE_JS))
        except Exception as exc:        # noqa: BLE001  the diagnosis never replaces the finding
            reads.append({"state": "unreadable: %s: %s" % (type(exc).__name__, str(exc)[:200])})
        return reads[-1]["state"] == state

    reached = wait_for(driver, look, SECOND_LOOK_S)
    return {"state": reads[-1]["state"], "reached": reached, "looks": len(reads)}


def _measure(driver: Driver, rect: Dict[str, float]) -> Dict[str, Any]:
    """Opens nothing: reads the open popup and the select's real screen rectangle, both in CSS pixels of the chrome, once two looks agree."""
    read = driver.chrome.script(MEASURE_JS, (rect,))
    for _ in range(int(DEADLINE_S * 10)):
        driver.wait_for_timeout(100)
        again = driver.chrome.script(MEASURE_JS, (rect,))
        if again == read:
            return again
        read = again
    return read


def _relation(read: Dict[str, Any], page_dpr: float) -> Dict[str, Any]:
    """The rectangles and the relation between them: dx and dy in device pixels of the chrome, and the same against the element scaled by page ratio over chrome ratio."""
    chrome_dpr = read["dpr"]
    element, popup = read["element"], read["popup"]
    ratio = page_dpr / chrome_dpr
    scaled_left = element["left"] * ratio
    scaled_bottom = element["bottom"] * ratio
    return {"element": element, "popup": popup,
            "dx": round((popup["left"] - element["left"]) * chrome_dpr, 3), "dy": round((popup["top"] - element["bottom"]) * chrome_dpr, 3),
            "dx_scaled": round((popup["left"] - scaled_left) * chrome_dpr, 3), "dy_scaled": round((popup["top"] - scaled_bottom) * chrome_dpr, 3)}


def _steps(sites, driver: Driver, case: str = "unknown") -> Dict[str, Any]:
    """What one browser does: click each select, read the popup against its element, close it. {"scales": ..., "measured": {top, frame}, "diagnostics": the record of each select}.

    Every failure here carries the record of the select it is about (``Diagnostics.message``), and the record is saved whatever the result."""
    diagnostics = Diagnostics(case, driver.kind)
    try:
        driver.goto(sites.url("A", "/page"))
        scales = driver.scales()
        diagnostics.scales = scales
        measured: Dict[str, Any] = {}
        for name, rect in SELECTS.items():
            entry = diagnostics.entry(name)
            entry.update(look_at_geometry(driver, in_frame=name == "frame"))
            point = (rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2)
            entry["activation_at_click"] = look_at_activation(driver)
            driver.click(*point)
            entry["click"] = click_record(driver, point)
            entry["activation_after_click"] = look_at_activation(driver)
            opened = _wait_state(driver, "open")
            entry["popup"] = {"after_click": opened["after_click"], "at_deadline": opened["at_deadline"], "looks": opened["looks"]}
            if opened["state"] != "open":
                entry["popup"]["second_look"] = _second_look(driver, "open")
                raise AssertionError(diagnostics.message("the dropdown did not open after a click on the select of the %s document (popup state %r)" % (name, opened["state"]), name))
            measured[name] = _relation(_measure(driver, rect), scales["page"]["devicePixelRatio"])
            entry["relation"] = measured[name]
            driver.chrome.script(CLOSE_JS)
            closed = _wait_state(driver, "closed")
            entry["popup"]["closed"] = closed["at_deadline"]
            if closed["state"] != "closed":
                entry["popup"]["second_look"] = _second_look(driver, "closed")
                raise AssertionError(diagnostics.message("the dropdown of the %s document did not close (popup state %r)" % (name, closed["state"]), name))
    finally:
        diagnostics.save()
    return {"scales": scales, "measured": measured, "diagnostics": diagnostics.entries}


def _verdict(case: str, retail: Dict[str, Any], ours: Dict[str, Any]) -> str:
    """The message of a twin that differs: where the two relations differ, then both records whole (the scales and the diagnostics of each select are in them). Empty when equal."""
    # one device pixel of the chrome: the popup's position is rounded once, the element's once
    relation = lambda record: {name: {key: value[key] for key in ("dx", "dy", "dx_scaled", "dy_scaled")} for name, value in record["measured"].items()}  # noqa: E731
    differing = differences(relation(retail), relation(ours), {"dx": 1.0, "dy": 1.0, "dx_scaled": 1.0, "dy_scaled": 1.0}, "measured")
    if not differing:
        return ""
    return ("%s: the dropdown of ours is not where retail's is against its element (dx, dy in device pixels of each chrome, both measured against the element's real rectangle):\n  %s%s"
            % (case, "\n  ".join(differing), both(case, retail, ours, "retail")))


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_select_dropdown_opens_at_its_element_as_on_retail(firefox_binary, monkeypatch, case):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads
    with Sites() as sites:
        sites.route("A", "/page", lambda handler: TOP % sites.url("B", "/select"))
        sites.route("B", "/select", FRAME)
        retail, ours = run_retail_twin(case, firefox_binary, lambda driver: _steps(sites, driver, case))
    message = _verdict(case, retail, ours)
    assert not message, message
