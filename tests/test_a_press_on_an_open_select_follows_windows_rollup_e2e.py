"""A press, a release or a wheel turn while a popup is open reaches the page as it does on retail Firefox 159 on Windows, in the top document and in a frame of another site.

THE SOURCE OF THE EXPECTATIONS is retail Firefox 159 on Windows, measured: round 9 of the retail captures (the ``rollup`` step: the real mouse of the system, a page that records every event it hears in the capture phase,
the chrome-scope state of the popups read after each step). The records of the three display scales below are the same in every launch of the round, and the lists here are the events of those records, in the order the page heard them, with the
id of each target and whether it was trusted. Nothing here is a number of ours.

WHAT THE RECORDS SHOW. On Windows a popup that is open is rolled up by the platform before the page hears anything, and a press on the anchor of an open dropdown is a press on a popup's own anchor: the platform closes the dropdown with it and the page does not
hear that press. The rules, for a ``<select>`` of six options at (20, 20), 200 x 30, with its dropdown open:

  * a left press on the anchor (its centre, or the last CSS pixel inside it) closes the dropdown and the page hears nothing of that press: its first events are the release's ``pointerup``, ``mouseup`` and ``click`` on the select. The dropdown stays
    closed, and the select keeps the focus;
  * a left press outside (a plain box) closes the dropdown too, and the page hears the whole click: ``pointerdown``, ``mousedown``, ``blur`` of the select, ``pointerup``, ``mouseup``, ``click`` on the box; the focus goes to the body;
  * a right press on the anchor closes the dropdown and the page hears the whole click on the select: ``pointerdown``, ``mousedown``, ``pointerup``, ``mouseup``, ``auxclick``, ``contextmenu``; the page context menu is open after it;
  * a double click on the anchor: the first press and release close the dropdown (the page hears the release), the second press is a press on a closed select and opens it again (the page hears ``pointerdown`` and ``mousedown``), and the second release,
    which the dropdown handles, reaches the page as the parent's ``mouseup`` and ``click`` on the select with no ``pointerup``; the dropdown is open at the end;
  * a press and a release at once on a closed select that has the focus (the second press of the double click above, with nothing between them): the press opens the dropdown and the page hears ``pointerdown`` and ``mousedown``; the release,
    which the dropdown handles, reaches the page as the parent's ``mouseup`` and ``click`` on the select with no ``pointerup``; the dropdown is open at the end. The release does not wait for the dropdown to be shown, so it is the one the
    engine has to hold until the dropdown has said it is open;
  * a left press on the second item of the open dropdown selects it: the page hears ``mousedown`` and ``mouseup`` on the ``option``, ``input`` and ``change`` on the select, ``click`` on the ``option``; the dropdown is closed and ``selectedIndex`` is 1;
  * a turn of the wheel over the page, over the anchor, or (with the page context menu open instead of the dropdown) over the page reaches the page as nothing at all: no event, the page does not scroll, and the popup is still open;
  * the datalist list of an ``<input>`` (open after a click and one typed letter): a press on the input reaches the page whole: ``pointerdown``, ``mousedown``, ``pointerup``, ``mouseup``, ``click`` on the input;
  * a notification panel (the password doorhanger, ``#notification-popup``, an arrow panel) open over the page takes no part in the page's input: a press on a page element under it reaches the page whole, as stock Playwright sends it through
    the panels of the browser's chrome. Only the popups whose rollup Mozilla consumes on that path (the select dropdown, the menus, the autocomplete list) change where a press goes;
  * with the select in a frame of another site (an out-of-process iframe at (200, 20), the select at (20, 20) of the frame): a press on the anchor is heard by the frame as ``pointerup``, ``mouseup``, ``click`` and by the top document as nothing.

HOW IT IS READ. The client's own mouse (``page.mouse``) opens the popup with a real click, and the same mouse does the step. The page records ``pointerdown``, ``mousedown``, ``pointerup``, ``mouseup``, ``click``, ``dblclick``, ``auxclick``,
``contextmenu``, ``focus``, ``blur``, ``change``, ``input``, ``wheel`` and ``scroll`` (type, target id, ``isTrusted``) in ``window.__events``. The chrome (Marionette, ``MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1``) reads the state of the dropdown, of
the datalist list and of the page context menu. Each case waits (a condition with a deadline) until the page has heard what the record says and the popups are in the state it says, and then watches the same reading for one second (``observe``, the
one bounded look of ``_window_origin``): it must not change, so an event or a reopening that comes after the verdict is seen. The events of the click that opened the popup are cleared first, after the page heard its release (that release is answered
by the parent and comes to the page later). Every case runs on a fresh page, at the scales 1, 1.25 and 1.5.

THE POSITIVE CONTROLS. The dropdown is open (read from chrome) before every step. The second item is found from the chrome's own rectangle of the open dropdown, and its press must select it. After the wheel with a popup open, the same
turn over the same page with the popup closed from chrome must scroll the page and be heard: the page scrolls and a ``wheel`` is recorded, so a page that does not scroll is not a page that cannot.

Red on an engine whose door hit-tests an arrow panel (the press over the doorhanger goes to the panel and the page hears nothing), and red on an engine whose input does not roll the popups up the way the platform does (the engine of the first measurements: a press on the anchor of an open dropdown reaches the page as a ``pointerdown`` and a ``mousedown`` and the dropdown opens again).
"""
from __future__ import annotations

import contextlib
import json
from typing import Any, Callable, Dict, Iterator, List, Tuple

import pytest
from _fission_frames import Sites, frame_of
from _stock_twin import MARIONETTE_ARGS, Chrome
from _window_origin import CASES, DEADLINE_S, launch_case, observe, wait_for
from test_a_select_dropdown_opens_at_its_element_e2e import CLOSE_JS

pytestmark = pytest.mark.e2e

#: The display scales of the cases: 1, 1.25 and 1.5 (the 2.0 case of ``CASES`` has its own panel and no capture of this step).
SCALES = sorted(case for case, (scale, _panel) in CASES.items() if scale <= 1.5)
#: How long the reading is watched once it is what the record says.
WATCH_S = 1.0

#: The places on the page, CSS pixels of the viewport: the select (20, 20, 200 x 30), the input (20, 80, 200 x 30), a plain box (300, 20, 200 x 100) and a point of the page clear of all of them.
ANCHOR_CENTRE = (120, 35)
#: The last CSS pixel inside the anchor (the anchor ends at x = 220).
ANCHOR_LAST_PIXEL = (219, 35)
INPUT_CENTRE = (120, 95)
BOX_CENTRE = (400, 70)
PAGE_POINT = (800, 300)
#: One notch of the wheel, downwards, as the client's ``deltaY`` (the capture's ``SendInput`` of -120 is a notch towards the user, which scrolls the page down).
WHEEL_NOTCH = 120
#: The select in a frame of another site: the frame is at (200, 20), the select at (20, 20) of it, 200 x 30, so its centre is at (320, 55) of the top viewport; a plain point of the top document is the box at (700, 20).
FRAME_ANCHOR_CENTRE = (320, 55)

#: What every page records, in the capture phase, and what it can say about itself.
RECORDER = """<script>
window.__events = [];
(function () {
  const name = n => n === window ? 'window' : n === document ? 'document' : n && n.nodeType === 1 ? (n.id || n.nodeName.toLowerCase()) : null;
  const types = ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click', 'dblclick', 'auxclick', 'contextmenu', 'focus', 'blur', 'change', 'input', 'wheel', 'scroll'];
  for (const type of types) window.addEventListener(type, e => window.__events.push([e.type, name(e.target), e.isTrusted]), true);
  window.__reset = () => { window.__events.length = 0; };
  window.__read = () => {
    const s = document.getElementById('s');
    return {events: window.__events.slice(), active: name(document.activeElement), scrollY: window.scrollY, selectedIndex: s ? s.selectedIndex : null};
  };
})();
</script>"""

OPTIONS = "<option>one</option><option>two</option><option>three</option><option>four</option><option>five</option><option>six</option>"
PAGE = ("<!doctype html><meta charset=utf-8><title>rollup</title>"
        "<style>html,body{margin:0;padding:0;height:3000px}"
        "#s{position:absolute;left:20px;top:20px;width:200px;height:30px}"
        "#i{position:absolute;left:20px;top:80px;width:200px;height:30px;box-sizing:border-box}"
        "#box{position:absolute;left:300px;top:20px;width:200px;height:100px;background:#bd9}</style>"
        "<body><select id=s>" + OPTIONS + "</select>"
        "<input id=i list=d><datalist id=d><option value=apple><option value=apricot><option value=avocado><option value=banana><option value=blueberry></datalist>"
        "<div id=box>box</div>" + RECORDER)
#: A page that is one element over the whole viewport, so that any point of the viewport (also the one under a panel of the chrome) is a point of ``#target``.
PANEL_PAGE = ("<!doctype html><meta charset=utf-8><title>panel</title>"
              "<style>html,body{margin:0;padding:0;height:100%}#target{position:fixed;left:0;top:0;right:0;bottom:0;background:#bd9}</style>"
              "<body><div id=target>target</div>" + RECORDER)
CROSS = ("<!doctype html><meta charset=utf-8><title>rollup cross</title>"
         "<style>html,body{margin:0;padding:0;height:100%}"
         "#f{position:absolute;left:200px;top:20px;width:400px;height:300px;border:0}"
         "#top_box{position:absolute;left:700px;top:20px;width:200px;height:100px;background:#bd9}</style>"
         '<body><iframe id=f src="@FRAME@"></iframe><div id=top_box>top</div>' + RECORDER)
FRAME = ("<!doctype html><meta charset=utf-8><title>rollup frame</title>"
         "<style>html,body{margin:0;padding:0;height:100%}#s{position:absolute;left:20px;top:20px;width:200px;height:30px}</style>"
         "<body><select id=s>" + OPTIONS + "</select>" + RECORDER)

#: The state of the three popups a press can roll up, read in the chrome: the dropdown of a select, the datalist's list and the page context menu (``absent`` where the element is not there).
STATES_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const doc = win.document;
const state = e => e && typeof e.state === "string" ? e.state : "absent";
return JSON.stringify({select: state(doc.querySelector("#ContentSelectDropdown > menupopup")), autocomplete: state(doc.getElementById("PopupAutoComplete")),
                       context: state(doc.getElementById("contentAreaContextMenu"))});
"""
#: Opens the notification panel as a sign-in's password doorhanger is opened: a popup notification of the selected tab, shown at once (not dismissed to its icon), and kept across a press on the page.
SHOW_PANEL_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
win.PopupNotifications.show(win.gBrowser.selectedBrowser, "stealth-test-doorhanger", "Save the password?", null,
  {label: "Save", accessKey: "S", callback() {}}, [{label: "Not now", accessKey: "N", callback() {}}], {persistent: true});
return JSON.stringify({});
"""
#: The state of the notification panel, and its rectangle in the chrome's CSS pixels from the top left of the content area (the unit of ``ITEM_JS``), with the content area's size.
PANEL_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const panel = win.document.getElementById("notification-popup");
const outer = panel.getOuterScreenRect();
const b = win.gBrowser.selectedBrowser.getBoundingClientRect();
const origin = win.windowUtils.toScreenRectInCSSUnits(b.left, b.top, 1, 1);
return JSON.stringify({state: panel.state, type: panel.getAttribute("type"), dpr: win.devicePixelRatio,
  left: outer.left - origin.left, top: outer.top - origin.top, width: outer.width, height: outer.height, content: {width: b.width, height: b.height}});
"""
#: Closes whatever of the three is open, so the next page starts clean.
HIDE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const doc = win.document;
for (const popup of [doc.querySelector("#ContentSelectDropdown > menupopup"), doc.getElementById("PopupAutoComplete"), doc.getElementById("contentAreaContextMenu"), doc.getElementById("notification-popup")]) {
  if (popup && typeof popup.hidePopup === "function" && popup.state !== "closed") popup.hidePopup();
}
return JSON.stringify({});
"""
#: The middle of item ``arguments[0]`` of the open dropdown, in the chrome's CSS pixels from the top left of the content area: the popup's screen rectangle (``getOuterScreenRect``, the unit of
#: ``toScreenRectInCSSUnits``, as ``test_a_select_dropdown_opens_at_its_element_e2e.py`` reads them) plus the item's place in the popup, less the content area's screen origin.
ITEM_JS = """
const [index] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.querySelector("#ContentSelectDropdown > menupopup");
const items = popup.querySelectorAll("menuitem");
if (!items[index]) return JSON.stringify({error: "the dropdown has " + items.length + " items", state: popup.state});
const outer = popup.getOuterScreenRect(), client = popup.getBoundingClientRect(), item = items[index].getBoundingClientRect();
const b = win.gBrowser.selectedBrowser.getBoundingClientRect();
const origin = win.windowUtils.toScreenRectInCSSUnits(b.left, b.top, 1, 1);
return JSON.stringify({state: popup.state, items: items.length, dpr: win.devicePixelRatio,
  x: outer.left + (item.x - client.x) + item.width / 2 - origin.left, y: outer.top + (item.y - client.y) + item.height / 2 - origin.top,
  outer: {left: outer.left, top: outer.top, width: outer.width, height: outer.height}, origin: {left: origin.left, top: origin.top}});
"""


def ev(*rows: Tuple[str, str]) -> List[List[Any]]:
    """The events a page is expected to hear: ``(type, target id)`` each, all trusted, as ``window.__events`` holds them."""
    return [[kind, at, True] for kind, at in rows]


@contextlib.contextmanager
def _session(firefox_binary: str, monkeypatch, case: str) -> Iterator[Tuple[Any, Chrome, Sites]]:
    """Our browser on ``case`` with the pages served, and the chrome of it: ``(browser, chrome, sites)``. The first page is kept open (the window the chrome session waits for)."""
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads
    with Sites() as sites, launch_case(firefox_binary, case, extra_args=MARIONETTE_ARGS, extra_prefs={"marionette.port": 0}) as browser:
        sites.route("A", "/page", PAGE)
        sites.route("A", "/cross", lambda handler: CROSS.replace("@FRAME@", sites.url("B", "/frame")))
        sites.route("B", "/frame", FRAME)
        holder = browser.new_page()
        chrome = Chrome(holder)
        try:
            yield browser, chrome, sites
        finally:
            chrome.close()


@contextlib.contextmanager
def _fresh_page(browser: Any, chrome: Chrome, url: str) -> Iterator[Any]:
    """A new page on ``url``, closed (with every popup of the browser) when the case is done."""
    page = browser.new_page()
    try:
        page.goto(url)
        yield page
    finally:
        chrome.script(HIDE_JS)
        page.close()


def _states(chrome: Chrome) -> Dict[str, str]:
    return chrome.script(STATES_JS)


def _reading(page: Any, chrome: Chrome, keys: Tuple[str, ...]) -> Dict[str, Any]:
    """What the page and the chrome say now, reduced to ``keys`` (the page's events, active element, scrollY and selectedIndex, and the three popup states)."""
    reading = dict(page.evaluate("() => window.__read()"), **_states(chrome))
    return {key: reading[key] for key in keys}


def _heard(page: Any, want_events: List[List[Any]]) -> bool:
    return page.evaluate("() => window.__read()")["events"] == want_events


def _open_select(page: Any, chrome: Chrome, at: Tuple[float, float] = ANCHOR_CENTRE) -> None:
    """Open the dropdown with a real click, wait for ``open`` in chrome and for the click's release to reach the page, then clear the page's events."""
    page.mouse.click(*at)
    assert wait_for(page, lambda: _states(chrome)["select"] == "open", DEADLINE_S), "the real click at %r did not open the dropdown (states %r)" % (at, _states(chrome))
    assert wait_for(page, lambda: any(row[0] == "click" for row in page.evaluate("() => window.__read()")["events"]), DEADLINE_S), (
        "the release of the click that opened the dropdown never reached the page (events %r)" % page.evaluate("() => window.__read()")["events"])
    page.evaluate("() => window.__reset()")


def _open_context_menu(page: Any, chrome: Chrome) -> None:
    """Open the page context menu with a real right click on the plain box, wait for ``open`` and for the page's ``contextmenu``, then clear the page's events."""
    page.mouse.click(*BOX_CENTRE, button="right")
    assert wait_for(page, lambda: _states(chrome)["context"] == "open", DEADLINE_S), "the real right click did not open the context menu (states %r)" % _states(chrome)
    assert wait_for(page, lambda: any(row[0] == "contextmenu" for row in page.evaluate("() => window.__read()")["events"]), DEADLINE_S), "the page never heard the contextmenu of the right click"
    page.evaluate("() => window.__reset()")


def _settled(label: str, read: Callable[[], Dict[str, Any]], page: Any, want: Dict[str, Any]) -> str:
    """Empty when the reading becomes ``want`` and then stays it for ``WATCH_S``; else what was seen (every distinct reading, in order). ``want`` names the keys that are read."""
    arrived = wait_for(page, lambda: read() == want, DEADLINE_S)
    looks = observe(page, read, WATCH_S)
    if arrived and looks == [want]:
        return ""
    return "%s: wanted %s, the reading %s; the distinct readings over the next %s s, in order: %s" % (
        label, json.dumps(want), "never came within %s s" % DEADLINE_S if not arrived else "came but did not stay", WATCH_S, json.dumps(looks))


def _press_case(page: Any, chrome: Chrome, label: str, do: Callable[[], None], want: Dict[str, Any]) -> str:
    keys = tuple(want)
    do()
    return _settled(label, lambda: _reading(page, chrome, keys), page, want)


@pytest.mark.parametrize("case", SCALES)
def test_a_press_on_the_anchor_of_an_open_select_is_not_heard_but_its_release_is(firefox_binary, monkeypatch, case):
    problems: List[str] = []
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        for name, point in (("the centre of the anchor", ANCHOR_CENTRE), ("the last CSS pixel inside the anchor", ANCHOR_LAST_PIXEL)):
            with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
                _open_select(page, chrome)
                want = {"events": ev(("pointerup", "s"), ("mouseup", "s"), ("click", "s")), "select": "closed", "active": "s", "selectedIndex": 0}
                problems.append(_press_case(page, chrome, "%s, %s" % (case, name), lambda: page.mouse.click(*point), want))
    assert not [p for p in problems if p], "a press on the anchor of the open dropdown did not roll it up as the platform does:\n  " + "\n  ".join(p for p in problems if p)


@pytest.mark.parametrize("case", SCALES)
def test_a_press_outside_an_open_select_closes_it_and_is_heard_whole(firefox_binary, monkeypatch, case):
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
            _open_select(page, chrome)
            want = {"events": ev(("pointerdown", "box"), ("mousedown", "box"), ("blur", "s"), ("pointerup", "box"), ("mouseup", "box"), ("click", "box")),
                    "select": "closed", "active": "body"}
            problem = _press_case(page, chrome, "%s, a press on a plain box" % case, lambda: page.mouse.click(*BOX_CENTRE), want)
    assert not problem, problem


@pytest.mark.parametrize("case", SCALES)
def test_a_press_on_a_page_element_under_an_open_notification_panel_reaches_the_page(firefox_binary, monkeypatch, case):
    """The doorhanger (``#notification-popup``, an arrow panel) is open over the page, and a click lands on the page element under it: the page hears the whole click, as with stock Playwright (its press goes to the page through the panels
    of the chrome). Red on an engine whose door hit-tests every popup of the rollup chain: the press goes to the panel and the page hears nothing of it."""
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        sites.route("A", "/panel", PANEL_PAGE)
        with _fresh_page(browser, chrome, sites.url("A", "/panel")) as page:
            chrome.script(SHOW_PANEL_JS)
            assert wait_for(page, lambda: chrome.script(PANEL_JS)["state"] == "open", DEADLINE_S), "the notification panel did not open (reading %r)" % chrome.script(PANEL_JS)
            panel = chrome.script(PANEL_JS)
            assert panel["type"] == "arrow", "the panel that opened is not an arrow panel: %r" % panel
            page_scale = page.evaluate("() => window.devicePixelRatio")
            ratio = panel["dpr"] / page_scale
            # A point of the panel's body (its bottom, clear of the arrow) that is also a point of the content area: the page element under it is ``#target``.
            point = ((panel["left"] + panel["width"] / 2) * ratio, (panel["top"] + panel["height"] - 25) * ratio)
            assert 0 <= point[0] < panel["content"]["width"] and 0 <= point[1] < panel["content"]["height"], "the panel does not cover the content area at %r: %r" % (point, panel)
            page.evaluate("() => window.__reset()")
            want = {"events": ev(("pointerdown", "target"), ("mousedown", "target"), ("pointerup", "target"), ("mouseup", "target"), ("click", "target"))}
            problem = _press_case(page, chrome, "%s, a press at %r under the notification panel %r" % (case, point, panel), lambda: page.mouse.click(*point), want)
    assert not problem, problem


@pytest.mark.parametrize("case", SCALES)
def test_a_right_press_on_the_anchor_of_an_open_select_closes_it_and_opens_the_context_menu(firefox_binary, monkeypatch, case):
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
            _open_select(page, chrome)
            want = {"events": ev(("pointerdown", "s"), ("mousedown", "s"), ("pointerup", "s"), ("mouseup", "s"), ("auxclick", "s"), ("contextmenu", "s")),
                    "select": "closed", "context": "open", "active": "s"}
            problem = _press_case(page, chrome, "%s, a right click on the anchor" % case, lambda: page.mouse.click(*ANCHOR_CENTRE, button="right"), want)
    assert not problem, problem


@pytest.mark.parametrize("case", SCALES)
def test_a_double_click_on_the_anchor_of_an_open_select_closes_it_and_opens_it_again(firefox_binary, monkeypatch, case):
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
            _open_select(page, chrome)
            want = {"events": ev(("pointerup", "s"), ("mouseup", "s"), ("click", "s"), ("pointerdown", "s"), ("mousedown", "s"), ("mouseup", "s"), ("click", "s")),
                    "select": "open", "active": "s"}
            problem = _press_case(page, chrome, "%s, a double click on the anchor" % case, lambda: page.mouse.dblclick(*ANCHOR_CENTRE), want)
    assert not problem, problem


@pytest.mark.parametrize("case", SCALES)
def test_a_press_and_a_release_at_once_on_a_select_reach_the_page_as_the_parents_mouseup_and_click(firefox_binary, monkeypatch, case):
    """The press opens the dropdown and the release follows with no delay, as a script's ``click`` does: the release is the dropdown's own and the page hears the parent's ``mouseup`` and ``click`` with no ``pointerup``, as retail does for the
    release of the second press of a double click. Red on an engine that sends the release while the dropdown is still opening: the dropdown drops it, and the page hears ``pointerdown`` and ``mousedown`` and nothing after them."""
    problems: List[str] = []
    want = {"events": ev(("pointerdown", "s"), ("mousedown", "s"), ("mouseup", "s"), ("click", "s")), "select": "open", "active": "s"}

    def zero_delay_click(page: Any) -> None:
        page.mouse.click(*ANCHOR_CENTRE, delay=0)

    def press_then_release(page: Any) -> None:
        page.mouse.move(*ANCHOR_CENTRE)
        page.mouse.down()
        page.mouse.up()

    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        for name, step in (("click with delay 0", zero_delay_click), ("down then up", press_then_release)):
            with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
                # The select has the focus and is closed, as at the second press of the double click: nothing but the click is left to hear.
                page.evaluate("() => { document.getElementById('s').focus(); window.__reset(); }")
                assert _states(chrome)["select"] != "open", "the dropdown is open before the click: %r" % _states(chrome)
                problems.append(_press_case(page, chrome, "%s, %s on the anchor of a closed select" % (case, name), lambda step=step, page=page: step(page), want))
    assert not [p for p in problems if p], "a press and a release at once on a select did not reach the page as retail does:\n  " + "\n  ".join(p for p in problems if p)


@pytest.mark.parametrize("case", SCALES)
def test_a_press_on_the_second_item_of_an_open_select_selects_it(firefox_binary, monkeypatch, case):
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
            _open_select(page, chrome)
            item = chrome.script(ITEM_JS, (1,))
            assert "error" not in item and item["items"] == 6, "the open dropdown did not give its second item: %r" % item
            page_scale = page.evaluate("() => window.devicePixelRatio")
            point = (item["x"] * item["dpr"] / page_scale, item["y"] * item["dpr"] / page_scale)
            want = {"events": ev(("mousedown", "option"), ("mouseup", "option"), ("input", "s"), ("change", "s"), ("click", "option")),
                    "select": "closed", "selectedIndex": 1, "active": "s"}
            problem = _press_case(page, chrome, "%s, a press at %r on the second item (chrome read %r, page scale %r)" % (case, point, item, page_scale),
                                  lambda: page.mouse.click(*point), want)
    assert not problem, problem


@pytest.mark.parametrize("case", SCALES)
def test_a_turn_of_the_wheel_with_a_popup_open_reaches_nothing_and_closes_nothing(firefox_binary, monkeypatch, case):
    problems: List[str] = []
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        for name, popup, opening, point in (("the dropdown open, over the page", "select", _open_select, PAGE_POINT),
                                            ("the dropdown open, over the anchor", "select", _open_select, ANCHOR_CENTRE),
                                            ("the context menu open, over the page", "context", _open_context_menu, PAGE_POINT)):
            with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
                opening(page, chrome)
                before = page.evaluate("() => window.scrollY")
                want = {"events": [], "scrollY": before, popup: "open"}

                def turn(point=point, page=page) -> None:
                    page.mouse.move(*point)
                    page.mouse.wheel(0, WHEEL_NOTCH)

                problems.append(_press_case(page, chrome, "%s, %s" % (case, name), turn, want))
                if popup == "select":
                    # The positive control: the same turn over the same page with the popup closed scrolls it and is heard, so "nothing happened" above is not a page that cannot scroll.
                    chrome.script(CLOSE_JS)
                    assert wait_for(page, lambda: _states(chrome)["select"] == "closed", DEADLINE_S), "the dropdown did not close from chrome: %r" % _states(chrome)
                    page.evaluate("() => window.__reset()")
                    page.mouse.move(*PAGE_POINT)
                    page.mouse.wheel(0, WHEEL_NOTCH)
                    scrolled = wait_for(page, lambda: page.evaluate("() => window.scrollY") > before and any(row[0] == "wheel" for row in page.evaluate("() => window.__read()")["events"]), DEADLINE_S)
                    assert scrolled, "the control wheel turn with no popup open did not scroll the page and reach it: %r" % page.evaluate("() => window.__read()")
    assert not [p for p in problems if p], "a turn of the wheel with a popup open was not swallowed whole by the platform:\n  " + "\n  ".join(p for p in problems if p)


@pytest.mark.parametrize("case", SCALES)
def test_a_press_on_the_input_of_an_open_datalist_reaches_the_page(firefox_binary, monkeypatch, case):
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        with _fresh_page(browser, chrome, sites.url("A", "/page")) as page:
            page.mouse.click(*INPUT_CENTRE)
            page.keyboard.type("a")
            assert wait_for(page, lambda: _states(chrome)["autocomplete"] == "open", DEADLINE_S), "a click on the input and a typed letter did not open the datalist list (states %r)" % _states(chrome)
            page.evaluate("() => window.__reset()")
            want = {"events": ev(("pointerdown", "i"), ("mousedown", "i"), ("pointerup", "i"), ("mouseup", "i"), ("click", "i")), "active": "i"}
            problem = _press_case(page, chrome, "%s, a press on the input with the datalist open" % case, lambda: page.mouse.click(*INPUT_CENTRE), want)
    assert not problem, problem


@pytest.mark.parametrize("case", SCALES)
def test_a_press_on_the_anchor_of_a_select_in_a_frame_of_another_site_is_heard_only_by_the_frame(firefox_binary, monkeypatch, case):
    with _session(firefox_binary, monkeypatch, case) as (browser, chrome, sites):
        with _fresh_page(browser, chrome, sites.url("A", "/cross")) as page:
            frame = None

            def frame_up() -> bool:
                nonlocal frame
                frame = frame_of(page, sites.origin["B"], "/frame")
                try:
                    return frame is not None and bool(frame.evaluate("() => !!window.__read"))
                except Exception:       # noqa: BLE001  the frame is still loading: the wait goes on, and the deadline names it
                    return False

            assert wait_for(page, frame_up, DEADLINE_S), "the frame of the other site did not load; frames %r" % [f.url for f in page.frames]
            page.mouse.click(*FRAME_ANCHOR_CENTRE)
            assert wait_for(page, lambda: _states(chrome)["select"] == "open", DEADLINE_S), "the real click on the select of the frame did not open the dropdown (states %r)" % _states(chrome)
            assert wait_for(page, lambda: any(row[0] == "click" for row in frame.evaluate("() => window.__read()")["events"]), DEADLINE_S), "the release of the opening click never reached the frame"
            page.evaluate("() => window.__reset()")
            frame.evaluate("() => window.__reset()")

            def read() -> Dict[str, Any]:
                top, inner = page.evaluate("() => window.__read()"), frame.evaluate("() => window.__read()")
                return {"frame_events": inner["events"], "top_events": top["events"], "select": _states(chrome)["select"], "top_active": top["active"], "frame_active": inner["active"]}

            want = {"frame_events": ev(("pointerup", "s"), ("mouseup", "s"), ("click", "s")), "top_events": [], "select": "closed", "top_active": "f", "frame_active": "s"}
            page.mouse.click(*FRAME_ANCHOR_CENTRE)
            problem = _settled("%s, a press on the anchor of the select in the frame" % case, read, page, want)
    assert not problem, problem
