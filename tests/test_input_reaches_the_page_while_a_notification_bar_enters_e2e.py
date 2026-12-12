"""Every mouse event of the client reaches the page at the point and on the element it asked for, while a notification bar enters above the page.

The bar. A notification of the tab (the ones a tab shows above its page: the popup blocker's, a login save, a permission) is put in the tab's
``notificationbox``, which is prepended to the tab's ``browserContainer``, and it ENTERS ANIMATED: the content below it moves from 0 to 40 CSS px down in
about 270 ms. Retail Firefox with Playwright does the same, and a user's mouse keeps aiming at the page as it is drawn. The chrome appends one here (Marionette):
the popup blocker's own bar cannot be the trigger, because the engine's profile has ``dom.disable_open_during_load`` false and ``window.open`` is never blocked
(measured: a ``window.open`` of the page's own script, at load or from a timer, returns a window; the bar is the same element, in the same place, with the same animation).

The defect. During that animation the engine's input path turned the client's point into a point of the window from the FRESH layout of the chrome, while the
parent reported it to the page with the matrix of the LAST PAINT: the two disagree by the part of the animation not yet painted, and the page received the
point moved down (asked (50, 40), arrived (50, 78)). Both halves of the round trip must use the same matrix.

What it does, per display case (the four of the window tests, ``_window_origin``): the page, served from localhost, has one small target and records, for each
``pointermove``, ``mousemove``, ``mousedown``, ``mouseup`` and ``click``: ``clientX/Y``, ``screenX/Y``, the id of ``event.target`` and ``mozInnerScreenX/Y`` at
that moment. The chrome appends the bar, and right after the call, with no wait, the client sends a burst of ``page.mouse.move`` and ``page.mouse.click`` at
DIFFERENT points inside the target, until the page has seen the content move and settle (``mozInnerScreenY`` changed, then the same for ten events), so the burst
is inside the animation. The bar must be in the notification box afterwards (read from the chrome): a missing bar is RED, never a skip, because without it the
burst proves nothing.

The target sits at y >= 140 CSS px of the page, far under the 40 px of the bar and far from the bottom: a point of the page in the first 40 px, while the bar
enters, can legitimately land on the bar of the chrome (as it does for a user whose mouse aims at the drawn page), so no requested point is there. Every
requested point is a multiple of 4 CSS px, so it is a whole number of device pixels at each of the four scales (1, 1.25, 1.5, 2).

Asserted, for each event type separately and in the order of the requests: every event carries ``clientX/Y`` EXACTLY the requested point, its target is the
target element, and ``screenX - clientX`` and ``screenY - clientY`` are ``mozInnerScreenX/Y`` the page read in the same handler (``screenX/Y`` are whole numbers: the
rounded value). The message says the requested point, the arrived point, the element and the number of events moved.

Needs ``MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1`` for the chrome (the test sets it).
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pytest
from _fission_frames import Sites
from _stock_twin import MARIONETTE_ARGS, Chrome
from _window_origin import CASES, DEADLINE_S, launch_case, wait_for

pytestmark = pytest.mark.e2e

#: The target (CSS px of the page): 160 x 100 at (60, 140). Far under the bar's 40 px, and the viewport is much taller.
TARGET = (60, 140, 160, 100)
#: The ten events in a row that read the same ``mozInnerScreenY`` end the burst: the bar has entered.
SETTLED_EVENTS = 10
#: The burst is at least this many requests, so it is tens of events.
MIN_REQUESTS = 40

PAGE = """<!doctype html><meta charset=utf-8><title>input while a bar enters</title>
<style>html,body{margin:0;padding:0;height:100%%}
#target{position:absolute;left:%dpx;top:%dpx;width:%dpx;height:%dpx;background:#9bd}</style>
<div id=target></div>
<script>
window.__ev = [];
for (const type of ['pointermove', 'mousemove', 'mousedown', 'mouseup', 'click'])
  window.addEventListener(type, e => {
    window.__ev.push({t: type, cx: e.clientX, cy: e.clientY, sx: e.screenX, sy: e.screenY, id: e.target.id || e.target.nodeName.toLowerCase(),
                      ix: window.mozInnerScreenX, iy: window.mozInnerScreenY});
  }, true);
</script>""" % TARGET

#: The name of the bar this test appends (the chrome's own, never read by a page).
BAR_VALUE = "input-while-a-bar-enters"
#: Appends a notification to the notification box of the selected tab, as the popup blocker's bar is appended.
ADD_BAR_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const box = win.gBrowser.getNotificationBox(win.gBrowser.selectedBrowser);
box.appendNotification(%r, {label: "a bar enters", priority: box.PRIORITY_INFO_MEDIUM}, []);
return JSON.stringify({});
""" % BAR_VALUE
#: Is the bar of the selected tab there, and how tall is it (chrome scope)?
BAR_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const box = win.gBrowser.getNotificationBox(win.gBrowser.selectedBrowser);
const bar = box.getNotificationWithValue(%r);
return JSON.stringify({present: !!bar, height: bar ? bar.getBoundingClientRect().height : null});
""" % BAR_VALUE


def _points() -> List[Tuple[int, int]]:
    """The requested points, one after the other: all different, multiples of 4, inside the target (x from 64 to 212, y from 144 to 232)."""
    left, top, width, height = TARGET
    xs = list(range(left + 4, left + width - 4, 4))
    ys = list(range(top + 4, top + height - 4, 4))
    return [(xs[(i * 7) % len(xs)], ys[(i * 5) % len(ys)]) for i in range(2000)]


def _whole(value: float) -> int:
    """``screenX/Y`` are whole numbers: ``mozInnerScreenX/Y`` (84.8 at the scale 1.25) rounded, half up."""
    return int(value + 0.5)


def _events(page) -> List[Dict[str, Any]]:
    return page.evaluate("() => window.__ev")


def _settled(events: List[Dict[str, Any]]) -> bool:
    """The page has seen the content move (``mozInnerScreenY`` took two values) and the last ``SETTLED_EVENTS`` events read the last one."""
    ys = [e["iy"] for e in events]
    return len(set(ys)) > 1 and len(ys) >= SETTLED_EVENTS and len(set(ys[-SETTLED_EVENTS:])) == 1


def _burst(page) -> List[Tuple[str, Tuple[int, int]]]:
    """Move and click at different points until the page has seen the bar enter and settle (and at least ``MIN_REQUESTS`` requests); the requests, in order."""
    requests: List[Tuple[str, Tuple[int, int]]] = []
    points = _points()
    for i, point in enumerate(points[:600]):
        if i % 3 == 2:
            page.mouse.click(*point)
            requests.append(("click", point))
        else:
            page.mouse.move(*point)
            requests.append(("move", point))
        if len(requests) >= MIN_REQUESTS and i % 3 == 2 and _settled(_events(page)):
            break
    return requests


def _expected(requests: List[Tuple[str, Tuple[int, int]]]) -> Dict[str, List[Tuple[int, int]]]:
    """The points each event type must carry, in order: a move or a click is first a move to the point (the points all differ from the previous one)."""
    out: Dict[str, List[Tuple[int, int]]] = {"pointermove": [], "mousemove": [], "mousedown": [], "mouseup": [], "click": []}
    for kind, point in requests:
        out["pointermove"].append(point)
        out["mousemove"].append(point)
        if kind == "click":
            for name in ("mousedown", "mouseup", "click"):
                out[name].append(point)
    return out


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_mouse_event_reaches_the_page_at_its_point_while_a_notification_bar_enters(firefox_binary, monkeypatch, case):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope read of the bar
    with Sites() as sites, launch_case(firefox_binary, case, extra_args=MARIONETTE_ARGS, extra_prefs={"marionette.port": 0}) as browser:
        sites.route("A", "/page", PAGE)
        page = browser.new_page()
        chrome = Chrome(page)       # the page the browser opened: the session waits for a window
        try:
            page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
            assert not chrome.script(BAR_JS)["present"], "%s: the bar is already there before the chrome appended it" % case
            chrome.script(ADD_BAR_JS)
            requests = _burst(page)
            wait_for(page, lambda: chrome.script(BAR_JS)["present"], DEADLINE_S)
            bar = chrome.script(BAR_JS)
            events = _events(page)
        finally:
            chrome.close()

    assert bar["present"], ("%s: the bar is not in the tab's notification box after the chrome appended it: the burst of %d requests ran with "
                            "no bar entering and proves nothing" % (case, len(requests)))
    inner_y = sorted({e["iy"] for e in events})
    assert len(inner_y) > 1, ("%s: mozInnerScreenY stayed %r over the %d events of the burst: the bar (%r) did not move the page, so the burst "
                              "was not inside the animation and proves nothing" % (case, inner_y, len(events), bar))

    wanted = _expected(requests)
    problems: List[str] = []
    moved = 0
    for kind, points in wanted.items():
        heard = [e for e in events if e["t"] == kind]
        if len(heard) != len(points):
            problems.append("%s: %d requested, %d heard" % (kind, len(points), len(heard)))
            continue
        for n, (point, e) in enumerate(zip(points, heard)):
            where = "%s #%d" % (kind, n)
            if (e["cx"], e["cy"]) != point:
                moved += 1
                problems.append("%s: requested point %r, arrived (%r, %r) [dy %+r], element %r, mozInnerScreen (%r, %r)"
                                % (where, point, e["cx"], e["cy"], e["cy"] - point[1], e["id"], e["ix"], e["iy"]))
            if e["id"] != "target":
                problems.append("%s: requested point %r (arrived (%r, %r)) hit the element %r, not the target" % (where, point, e["cx"], e["cy"], e["id"]))
            if (e["sx"] - e["cx"], e["sy"] - e["cy"]) != (_whole(e["ix"]), _whole(e["iy"])):
                problems.append("%s: screenX - clientX, screenY - clientY = (%r, %r) but mozInnerScreen read (%r, %r) in the same handler"
                                % (where, e["sx"] - e["cx"], e["sy"] - e["cy"], e["ix"], e["iy"]))
    assert not problems, ("%s: %d of %d events of the burst arrived at another point than the one the client asked for, while the bar (%r) entered "
                          "(mozInnerScreenY values seen: %r):\n  %s"
                          % (case, moved, len(events), bar, inner_y, "\n  ".join(problems[:25])))
