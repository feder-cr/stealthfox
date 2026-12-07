"""A select's dropdown that a mouse press opened stays open when the button is released and while the pointer sits still, as on every Firefox: only a press elsewhere or the wheel closes a menu.

A menu popup is closed by the platform on a mouse DOWN outside it and on the wheel (``nsWindow::DealWithPopups``), never on a mouse UP or a mouse MOVE. The automation's input used to close the
open menus on the release and on a move too, so a page that pressed the button on a select and let go saw the dropdown vanish: the dropdown of a select that a real user opens with a click is open
after the click, and a page can read that from the select's own events (``blur``, a ``change`` that never comes) and from where the next click lands.

Per case, ``top`` (the select of the top document) and ``frame`` (the select of a frame of another site), on one display case (``CASE``, the 1920x1080 panel at scale 1.0), with the client's own mouse:
the pointer moves to the centre of the select, the button goes down, the test waits until the chrome-scope state of ``#ContentSelectDropdown > menupopup`` is ``open`` (the wait of the select twin,
a condition with a deadline), the button goes up, and the state is read over the next second (``observe``, the one bounded look of ``_window_origin``) and must have been ``open`` at every look and
never anything else. Then the popup is closed from chrome and the wait is for ``closed``.

The page also sees the release. A release that the parent handles in chrome (the dropdown is open) is answered without waiting for the content process, and on retail the page then gets a trusted ``mouseup`` and
``click`` on the ``<select>``, dispatched by ``SelectChild`` after the parent's ``Forms:MouseUp``, asynchronously. The pages record both on the select (``RECORD``), and the test WAITS for them as a page observes them
(``wait_for`` on the page's own log, the deadline of the file): they are never assumed to have arrived by the time ``page.mouse.up()`` returned.

The negative control, per place: the same flow with a chrome ``hidePopup`` between the press and the release must read ``closed`` after the release, so the reader is shown to see a closed popup (a
reader that answered ``open`` whatever the popup did would pass the first test for nothing).

One more test, the case the engine's old unguarded call was there for: a chrome context menu that captures the mouse (on Linux it opens at the press). A right click on the page opens
``#contentAreaContextMenu``; then several moves across the page, a left click elsewhere and a move again must each RETURN (no call hangs, none throws the client's ack timeout, the duration of
each is in the message of a failure), and the menu is ``closed`` after the press of that click (the platform closes a menu on a press outside it).

The pages, the reads of the chrome and the wait are those of ``test_a_select_dropdown_opens_at_its_element_e2e.py`` (imported, not copied). Needs ``MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1`` for the chrome reads.
Red on an engine whose Juggler closes menus on a release or a move: the dropdown reads ``closed`` after the button went up.
"""
from __future__ import annotations

import contextlib
import time
from typing import Any, Dict, Iterator, List, Tuple

import pytest
from _fission_frames import Sites
from _retail_reference import PlaywrightDriver
from _stock_twin import MARIONETTE_ARGS, Chrome
from _window_origin import DEADLINE_S, launch_case, observe, wait_for
from test_a_select_dropdown_opens_at_its_element_e2e import CLOSE_JS, FRAME, POPUP_STATE_JS, SELECTS, TOP, _wait_state

pytestmark = pytest.mark.e2e

#: The display case of every test here: the maximized 1920x1080 window at scale 1.0.
CASE = "1920x1080-dpr1.0"
#: How long the state is watched after the release.
WATCH_S = 1.0
#: What each page (the top document and the frame) records on its ``<select>``: the events of the release, as the page sees them, in the order they came, with whether they are trusted.
RECORD = """<script>window.__log = [];
for (const type of ['mouseup', 'click']) document.getElementById('s').addEventListener(type, e => window.__log.push([type, e.isTrusted]));</script>"""


def _centre(name: str) -> Tuple[float, float]:
    rect = SELECTS[name]
    return rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2


def _state(driver: PlaywrightDriver) -> str:
    return driver.chrome.script(POPUP_STATE_JS)["state"]


@contextlib.contextmanager
def _page(firefox_binary: str, monkeypatch) -> Iterator[Tuple[Any, Chrome, PlaywrightDriver, Sites]]:
    """Our browser on ``CASE`` with the pages of the select twin served: ``(page, chrome, driver, sites)``, on the A page."""
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads
    with Sites() as sites, launch_case(firefox_binary, CASE, extra_args=MARIONETTE_ARGS, extra_prefs={"marionette.port": 0}) as browser:
        sites.route("A", "/page", lambda handler: TOP % sites.url("B", "/select") + RECORD)
        sites.route("B", "/select", FRAME + RECORD)
        page = browser.new_page()       # first: the window the chrome session waits for
        chrome = Chrome(page)
        try:
            driver = PlaywrightDriver(page, chrome)
            driver.goto(sites.url("A", "/page"))
            yield page, chrome, driver, sites
        finally:
            chrome.close()


def _flow(firefox_binary: str, monkeypatch, name: str, hide_between: bool) -> Dict[str, Any]:
    """Press on the select, wait for ``open``, optionally hide the popup from chrome, release, and read the state for ``WATCH_S``. What was seen, step by step."""
    x, y = _centre(name)
    with _page(firefox_binary, monkeypatch) as (page, chrome, driver, sites):
        page.mouse.move(x, y)
        page.mouse.down()
        opened = _wait_state(driver, "open")
        seen: Dict[str, Any] = {"at": [x, y], "after_press": opened["state"], "deadline_s": DEADLINE_S}
        if hide_between:
            chrome.script(CLOSE_JS)
            seen["after_hide"] = _wait_state(driver, "closed")["state"]
        page.mouse.up()
        looks: List[Any] = observe(page, lambda: _state(driver), WATCH_S)
        seen["after_release"] = looks
        if not hide_between:
            # The release was answered by the parent alone; the page's mouseup and click come later, from the content process, so they are waited for in the page's own log
            # (never assumed to be there when the call returned).
            document = page.main_frame if name == "top" else next(f for f in page.frames if f.url == sites.url("B", "/select"))
            seen["page_events_arrived"] = wait_for(page, lambda: len(document.evaluate("window.__log")) >= 2, DEADLINE_S)
            seen["page_events"] = [tuple(row) for row in document.evaluate("window.__log")]
        if looks[-1] == "open":
            chrome.script(CLOSE_JS)
            seen["after_close"] = _wait_state(driver, "closed")["state"]
        return seen


@pytest.mark.parametrize("name", sorted(SELECTS))
def test_a_dropdown_opened_by_a_press_stays_open_after_the_release(firefox_binary, monkeypatch, name):
    seen = _flow(firefox_binary, monkeypatch, name, hide_between=False)
    assert seen["after_press"] == "open", "the press on the select of the %s document did not open the dropdown: %r" % (name, seen)
    assert seen["after_release"] == ["open"], (
        "the dropdown of the %s document did not stay open after the button went up (every look over %s s must read open, in the order seen): %r" % (name, WATCH_S, seen))
    assert seen["after_close"] == "closed", "the popup did not close when chrome hid it: %r" % seen
    assert seen["page_events_arrived"] and seen["page_events"] == [("mouseup", True), ("click", True)], (
        "the page of the %s document did not see a trusted mouseup and click on the select after the release (waited %s s for both): %r" % (name, DEADLINE_S, seen))


@pytest.mark.parametrize("name", sorted(SELECTS))
def test_a_popup_hidden_between_the_press_and_the_release_reads_closed_after_it(firefox_binary, monkeypatch, name):
    """The negative control: the reader sees a closed popup, so the first test's ``open`` is not what the reader says whatever happens."""
    seen = _flow(firefox_binary, monkeypatch, name, hide_between=True)
    assert seen["after_press"] == "open" and seen["after_hide"] == "closed", "the control did not reach its starting state (open, then hidden): %r" % seen
    assert seen["after_release"] == ["closed"], "a popup that chrome hid reads %r after the release, not closed: %r" % (seen["after_release"], seen)


#: The chrome context menu of a page (the browser chrome's own element).
CONTEXT_MENU_STATE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const menu = win.document.getElementById("contentAreaContextMenu");
return JSON.stringify({state: menu ? menu.state : "no menu"});
"""

#: Where the right click opens the menu, the moves across the page, the left click elsewhere and the last move: top-viewport CSS pixels, all on blank page.
MENU_AT = (700, 300)
MOVES = ((200, 500), (900, 500), (500, 600))
CLICK_AT = (900, 200)
LAST_MOVE = (500, 450)


def test_a_context_menu_closes_on_the_next_press_and_no_input_call_hangs(firefox_binary, monkeypatch):
    calls: List[Tuple[str, float]] = []

    def timed(label: str, call, *args, **kwargs):
        """One input call: it must return (a hang or the client's ack timeout raises or stalls here); how long it took goes in the message of a failure, never in a bound."""
        began = time.monotonic()
        try:
            return call(*args, **kwargs)
        finally:
            calls.append((label, round(time.monotonic() - began, 3)))

    with _page(firefox_binary, monkeypatch) as (page, chrome, _driver, _):
        menu = lambda: chrome.script(CONTEXT_MENU_STATE_JS)["state"]  # noqa: E731
        timed("right click", page.mouse.click, *MENU_AT, button="right")
        opened = wait_for(page, lambda: menu() == "open", DEADLINE_S)
        assert opened, "the right click on the page did not open the chrome context menu (state %r); calls (s): %r" % (menu(), calls)
        for i, point in enumerate(MOVES):
            timed("move %d" % i, page.mouse.move, *point)
        timed("left click", page.mouse.click, *CLICK_AT)
        closed = wait_for(page, lambda: menu() == "closed", DEADLINE_S)
        timed("move after", page.mouse.move, *LAST_MOVE)
        assert closed, "the context menu was still %r after the press of a click elsewhere on the page; calls (s): %r" % (menu(), calls)
        assert [label for label, _ in calls] == ["right click", "move 0", "move 1", "move 2", "left click", "move after"], "an input call did not return: %r" % calls
