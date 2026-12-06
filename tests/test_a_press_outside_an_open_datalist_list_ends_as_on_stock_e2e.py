"""A press outside the open list of a ``<datalist>`` ends as it does on stock Firefox with stock Playwright: the page hears what stock's page hears, and the list is in the state stock leaves it in.

WHY THIS TWIN. The engine's door rolls the popups of the chrome up the way the platform does before a press reaches the page (the select dropdown, the menus), and the list of a datalist is NOT one of
the popups it rolls up (the page hears a press on the input whole, ``test_a_press_on_the_input_of_an_open_datalist_reaches_the_page`` of the rollup file). What a press OUTSIDE that list does is the
other half of that exclusion, and its verdict is not a list of ours: it is what stock Firefox does for the same press, measured in the same run.

THE VERDICT IS "THE SAME AS STOCK" (``_stock_twin``): Playwright's own Firefox, driven by the stock Playwright client, does the same steps first, on the same local page, at the same window size and scale, and
ours must read the same. What stock reads is the expected value; the test has no list of events of its own.

What it does, per display case (the four of the window tests), on each browser, with the client's own mouse and keyboard: a page of one site holds an ``<input list=dl>`` with a ``<datalist id=dl>`` of three options
(``apple``, ``apricot``, ``avocado``) at (20, 20), 200 x 30, and a plain box ``#far`` at (450, 250), 250 x 100, clear of the input and of the list that opens under it. The page records, in the capture phase,
``pointerdown``, ``mousedown``, ``pointerup``, ``mouseup``, ``click``, ``focus`` and ``blur`` (type, id of the target, ``isTrusted``) in ``window.__events``.

  1. a click on the input and one typed letter (``a``) open the list;
  2. THE PRECONDITION, asserted in chrome on each browser: ``#PopupAutoComplete`` is ``open``, and the point of the press is outside its real rectangle (``getOuterScreenRect()`` against the real screen point of
     the press, as the tooltip twin converts it) and outside the input. A browser that does not reach it is a BROKEN CONTROL (red, no finding about ours), never a pass;
  3. the events are cleared, and the press and release go to the centre of ``#far``;
  4. the page's events are read once it has heard the click (or at the deadline, when a browser swallows it: that is a record too), and the state of ``#PopupAutoComplete`` and the focused element are watched for one
     second (``observe``, the one bounded look of ``_window_origin``); the last look is the record;
  5. THE POSITIVE CONTROL: with the list closed, the same press and release at the same point must be heard whole on ``#far`` by each browser (a page that heard nothing in step 4 is then a page that could hear,
     and the recorder works).

The record of a browser is ``{"press": {"events": [[type, target, trusted], ...], "list": state, "active": id}}``; the scales of each browser (page and chrome ``devicePixelRatio``, the real scale of the screen) are
kept apart and printed when the records differ. Ours equals stock in every field of ``press``: no field is left out of the comparison.

The engine under test is not released yet: a door that rolls the list up with the platform's rule and does not give the page the press, or does not close the list, reads other than stock here and is RED on purpose.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from _fission_frames import Sites
from _stock_twin import BrokenControl, Chrome, both, differences, run_twin
from _window_origin import CASES, DEADLINE_S, observe, wait_for

pytestmark = pytest.mark.e2e

#: The input, 200 x 30 at (20, 20); the far box, 250 x 100 at (450, 250), and the point of the press, its centre. The smallest viewport of the cases is 800 x 479 CSS pixels, so every point is inside it.
INPUT_CENTRE = (120, 35)
FAR_CENTRE = (575, 300)
#: How long the list and the focus are watched after the press.
WATCH_S = 1.0
#: The types the page records.
TYPES = ["pointerdown", "mousedown", "pointerup", "mouseup", "click", "focus", "blur"]

PAGE = """<!doctype html><meta charset=utf-8><title>datalist</title>
<style>html,body{margin:0;padding:0;height:100%%}
#i{position:absolute;left:20px;top:20px;width:200px;height:30px;box-sizing:border-box}
#far{position:absolute;left:450px;top:250px;width:250px;height:100px;background:#bd9}</style>
<body><input id=i list=dl><datalist id=dl><option value=apple><option value=apricot><option value=avocado></datalist><div id=far>far</div><script>
window.__events = [];
(function () {
  const name = n => n === window ? 'window' : n === document ? 'document' : n && n.nodeType === 1 ? (n.id || n.nodeName.toLowerCase()) : null;
  for (const type of %s) window.addEventListener(type, e => window.__events.push([e.type, name(e.target), e.isTrusted]), true);
  window.__reset = () => { window.__events.length = 0; };
  window.__read = () => ({events: window.__events.slice(), active: name(document.activeElement)});
})();
</script>""" % repr(TYPES)

#: The state of the datalist's list in the chrome.
LIST_STATE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.getElementById("PopupAutoComplete");
return JSON.stringify({state: popup && typeof popup.state === "string" ? popup.state : "absent"});
"""
#: Where the list really is, and where a point of the page really is, both in CSS pixels of the screen of the chrome: whether the point is inside the list's rectangle.
LIST_RECT_JS = """
const [point] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.getElementById("PopupAutoComplete");
const b = win.gBrowser.selectedBrowser.getBoundingClientRect();
const p = win.windowUtils.toScreenRectInCSSUnits(b.left + point.x, b.top + point.y, 0, 0);
const r = popup.getOuterScreenRect();
return JSON.stringify({state: popup.state, pointer: {x: p.left, y: p.top}, list: {left: r.left, top: r.top, right: r.right, bottom: r.bottom},
                       inside: p.left >= r.left && p.left <= r.right && p.top >= r.top && p.top <= r.bottom});
"""

#: Closes the list from chrome, for the control press.
HIDE_LIST_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.getElementById("PopupAutoComplete");
if (popup && popup.state !== "closed") popup.hidePopup();
return JSON.stringify({});
"""

PRESS_EVENTS = [["pointerdown", "far", True], ["mousedown", "far", True], ["pointerup", "far", True], ["mouseup", "far", True], ["click", "far", True]]


def _state(chrome: Chrome) -> str:
    return chrome.script(LIST_STATE_JS)["state"]


def _read(page) -> Dict[str, Any]:
    return page.evaluate("() => window.__read()")


def _clicked(page) -> bool:
    return any(row[0] == "click" for row in _read(page)["events"])


def _steps(sites, page, chrome: Chrome) -> Dict[str, Any]:
    """What one browser does and what the page and the chrome read of it. {"scales": ..., "press": {...}}."""
    page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
    scales = chrome.scales()

    page.mouse.click(*INPUT_CENTRE)
    page.keyboard.type("a")
    opened = wait_for(page, lambda: _state(chrome) == "open", DEADLINE_S)
    if not opened:
        raise BrokenControl("BROKEN CONTROL, no finding about ours: a click on the input and a typed letter did not open the list of the datalist (#PopupAutoComplete is %r; page %r)" % (_state(chrome), _read(page)))
    where = chrome.script(LIST_RECT_JS, ({"x": FAR_CENTRE[0], "y": FAR_CENTRE[1]},))
    if where["state"] != "open" or where["inside"]:
        raise BrokenControl("BROKEN CONTROL, no finding about ours: the point of the press must be outside the open list (state %r, point inside the list: %r; list %r, point %r)"
                            % (where["state"], where["inside"], where["list"], where["pointer"]))
    active = _read(page)["active"]
    if active != "i":
        raise BrokenControl("BROKEN CONTROL, no finding about ours: the input must hold the focus while the list is open (focused: %r)" % active)

    page.evaluate("() => window.__reset()")
    page.mouse.click(*FAR_CENTRE)
    wait_for(page, lambda: _clicked(page), DEADLINE_S)      # at the deadline the browser has swallowed the press: the record says so
    looks: List[Any] = observe(page, lambda: [_state(chrome), _read(page)["active"]], WATCH_S)
    read = _read(page)
    press = {"events": read["events"], "list": looks[-1][0], "active": looks[-1][1]}

    # the positive control: with the list closed, the same press is heard whole at the same point
    chrome.script(HIDE_LIST_JS)
    if not wait_for(page, lambda: _state(chrome) == "closed", DEADLINE_S):
        raise BrokenControl("BROKEN CONTROL, no finding about ours: the list did not close from chrome before the control press (state %r)" % _state(chrome))
    page.evaluate("() => window.__reset()")
    page.mouse.click(*FAR_CENTRE)
    wait_for(page, lambda: _clicked(page), DEADLINE_S)
    control = _read(page)["events"]
    if control != PRESS_EVENTS:
        raise BrokenControl("BROKEN CONTROL, no finding about ours: with no popup open, a press at the same point was not heard whole on #far (heard %r, expected %r)" % (control, PRESS_EVENTS))
    return {"scales": scales, "press": press}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_press_outside_an_open_datalist_list_ends_as_on_stock(firefox_binary, monkeypatch, case):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads
    with Sites() as sites:
        sites.route("A", "/page", PAGE)
        stock, ours = run_twin(case, firefox_binary, lambda page, chrome: _steps(sites, page, chrome))
    differing = differences(stock["press"], ours["press"], None, "press")
    assert not differing, (
        "%s: a press outside the open list of a datalist ends otherwise on ours than on stock (the page's events as [type, target, trusted], the state of #PopupAutoComplete after, the focused element):\n  %s%s"
        % (case, "\n  ".join(differing), both(case, stock, ours)))
