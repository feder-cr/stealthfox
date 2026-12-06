"""A page that closes with a popup open leaves no popup open and no browser element that cannot be pointed at, as on every Firefox.

The popups that a page opens in the chrome (the dropdown of a ``<select>``, the datalist's list, the page context menu) belong to the tab that opened them. A tab that goes away with one open takes it with it: no menu is left
showing over the window, and nothing that the automation did to let a press through (it can switch the ``pointer-events`` of the browser elements while a popup is open) is left on a browser element that stays. A popup that outlives its page
is a window nobody can close, and a browser element that keeps ``pointer-events: none`` is a page that no longer takes a click, in the tab the user goes back to.

What it does, per popup (the dropdown, the context menu, the datalist list), on one display case (the 1920x1080 panel at scale 1.0): two pages are open (the first is kept open, as a user's other tab), the second is clicked with the client's own mouse
until the popup is open (read from chrome: the state ``open``), and then closed with ``page.close()``. The chrome (Marionette, ``MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1``) walks every ``navigator:browser`` window and lists every ``menupopup`` and ``panel`` whose state is not
``closed``, and reads, for every ``browser`` element that is left, the inline ``pointer-events`` and the computed one. The wait is a condition with a deadline (``wait_for``), and the verdict is on the last reading: no popup is open, and no browser element
has an inline ``none`` or a pair that no browser element had before the popup was opened (the baseline is read on the same two pages, with nothing open).

The positive control is in the same test: with the popup open, before the page closes, the same walk must list it as not closed, so a walk that answered ``closed`` whatever was open would not pass for nothing.

Green on the published engine and on the one under test: the close of a tab with a popup open is what the engine must not break.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List

import pytest
from _fission_frames import Sites
from _stock_twin import MARIONETTE_ARGS, Chrome
from _window_origin import DEADLINE_S, launch_case, wait_for
from test_a_press_on_an_open_select_follows_windows_rollup_e2e import ANCHOR_CENTRE, BOX_CENTRE, INPUT_CENTRE, PAGE, STATES_JS

pytestmark = pytest.mark.e2e

CASE = "1920x1080-dpr1.0"

#: Every window of the browser: the popups that are not closed (``menupopup`` and ``panel``), and for each ``browser`` element the inline ``pointer-events`` and the computed one.
WALK_JS = """
const out = {popups: [], browsers: [], windows: 0};
const windows = Services.wm.getEnumerator("navigator:browser");
while (windows.hasMoreElements()) {
  const win = windows.getNext();
  out.windows += 1;
  for (const popup of win.document.querySelectorAll("menupopup, panel")) {
    if (typeof popup.state === "string" && popup.state !== "closed") out.popups.push({window: out.windows, id: popup.id, tag: popup.localName, state: popup.state});
  }
  for (const browser of win.document.querySelectorAll("browser")) {
    out.browsers.push({window: out.windows, id: browser.id, inline: browser.style.pointerEvents, computed: win.getComputedStyle(browser).pointerEvents});
  }
}
return JSON.stringify(out);
"""


def _open_dropdown(page: Any, chrome: Chrome) -> None:
    page.mouse.click(*ANCHOR_CENTRE)
    assert wait_for(page, lambda: chrome.script(STATES_JS)["select"] == "open", DEADLINE_S), "the real click did not open the dropdown: %r" % chrome.script(STATES_JS)


def _open_context_menu(page: Any, chrome: Chrome) -> None:
    page.mouse.click(*BOX_CENTRE, button="right")
    assert wait_for(page, lambda: chrome.script(STATES_JS)["context"] == "open", DEADLINE_S), "the real right click did not open the context menu: %r" % chrome.script(STATES_JS)


def _open_datalist(page: Any, chrome: Chrome) -> None:
    page.mouse.click(*INPUT_CENTRE)
    page.keyboard.type("a")
    assert wait_for(page, lambda: chrome.script(STATES_JS)["autocomplete"] == "open", DEADLINE_S), "a click on the input and a typed letter did not open the list: %r" % chrome.script(STATES_JS)


#: Each popup, by what it is called here, and how a real click opens it.
POPUPS: Dict[str, Callable[[Any, Chrome], None]] = {"the dropdown of a select": _open_dropdown, "the page context menu": _open_context_menu, "the datalist list": _open_datalist}


def _problems(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """What is wrong with the walk ``after``: the popups still not closed, and the browser elements whose pointer-events are not what some browser element had with nothing open (an inline ``none`` never is)."""
    known = {(b["inline"], b["computed"]) for b in before["browsers"]}
    out = ["a popup is not closed: %r" % popup for popup in after["popups"]]
    out += ["a browser element has pointer-events %r (computed %r), which no browser element had with nothing open (%r)" % (b["inline"], b["computed"], sorted(known))
            for b in after["browsers"] if b["inline"] == "none" or (b["inline"], b["computed"]) not in known]
    return out


@pytest.mark.parametrize("popup", sorted(POPUPS))
def test_no_popup_is_left_when_a_page_closes(firefox_binary, monkeypatch, popup):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads
    with Sites() as sites, launch_case(firefox_binary, CASE, extra_args=MARIONETTE_ARGS, extra_prefs={"marionette.port": 0}) as browser:
        sites.route("A", "/page", PAGE)
        other = browser.new_page()      # first: the window the chrome session waits for, and the second tab of the user that stays
        chrome = Chrome(other)
        try:
            page = browser.new_page()
            page.goto(sites.url("A", "/page"))
            before = chrome.script(WALK_JS)
            assert not before["popups"] and before["browsers"], "the baseline walk is not of a quiet browser with browser elements: %r" % before
            POPUPS[popup](page, chrome)
            open_now = chrome.script(WALK_JS)
            assert open_now["popups"], "the walk did not list the popup that is open (the control of the walk): %r" % open_now
            page.close()
            seen: Dict[str, Any] = {}

            def clean() -> bool:
                seen["after"] = chrome.script(WALK_JS)
                return not _problems(before, seen["after"])

            wait_for(other, clean, DEADLINE_S)
            problems = _problems(before, seen["after"])
            assert not problems, "after page.close() with %s open (waited %s s): %s; baseline %r, walk %r" % (popup, DEADLINE_S, "; ".join(problems), before, seen["after"])
        finally:
            chrome.close()
