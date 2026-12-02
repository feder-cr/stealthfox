"""A click on the password field of a login form, with the login autocomplete list open over it, reaches the page: the page hears the click and no tab opens, as with stock Firefox and Playwright.

Firefox opens the autocomplete list (``#PopupAutoComplete``, a panel of the browser's own UI) by itself when a login field takes the focus. On a form whose first row is the insecure-login warning
(the form's action is an ``http`` address that is not local, so the form is not secure whatever the page is) the list opens under ``#user`` and covers the field below it. Stock Playwright sends a press
to the page through such a panel, as through the password doorhanger, so the page hears the whole click on ``#pass`` and the focus goes to it. An engine whose door sent the press to the popup
widget put it on the warning row, which opens a tab of the support site: the page heard nothing, and a page appeared.

Per scale (1, 1.25 and 1.5), the client's own mouse: a click on ``#user`` (the list must be open, read from the chrome: without it the case would pass for nothing), then a click on ``#pass``. The page records
``pointerdown``, ``mousedown``, ``pointerup``, ``mouseup`` and ``click`` in the capture phase. The test waits (a condition with a deadline) until the page has heard the click on ``#pass`` and the focus is
there, and then watches the number of pages of the context for one second (``observe``): it must stay what it was.

Needs ``MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1`` for the chrome reads. Red on an engine whose door lets the autocomplete list take part in the input path: the page hears nothing of the click on ``#pass`` and a page
opens.
"""
from __future__ import annotations

import contextlib
from typing import Any, Iterator, List, Tuple

import pytest
from _fission_frames import Sites
from _stock_twin import MARIONETTE_ARGS, BrokenControl, Chrome
from _window_origin import CASES, DEADLINE_S, launch_case, observe, wait_for

pytestmark = pytest.mark.e2e

#: The display scales of the cases: 1, 1.25 and 1.5.
SCALES = sorted(case for case, (scale, _panel) in CASES.items() if scale <= 1.5)
#: How long the number of pages is watched once the page has heard the click.
WATCH_S = 1.0

#: The two fields, one under the other (CSS pixels of the viewport): ``#user`` at (20, 20, 200 x 30), ``#pass`` at (20, 60, 200 x 30). The list opens under ``#user`` and covers ``#pass``.
USER_CENTRE = (120, 35)
PASS_CENTRE = (120, 75)
#: What the page hears on ``#pass``, in the order of a click.
PASS_CLICK = [["pointerdown", "pass"], ["mousedown", "pass"], ["pointerup", "pass"], ["mouseup", "pass"], ["click", "pass"]]

#: The login form. Its action is an ``http`` address that is not local and is never visited (nothing submits it): it makes the form insecure, so the list that opens on ``#user`` holds the warning row.
PAGE = """<!doctype html><meta charset=utf-8><title>login</title>
<style>html,body{margin:0;padding:0;height:100%}input{position:absolute;left:20px;width:200px;height:30px;box-sizing:border-box}#user{top:20px}#pass{top:60px}</style>
<body><form method=post action="http://login-target.example/signin">
<input id=user name=user type=text><input id=pass name=password type=password></form>
<script>
window.__events = [];
for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
  window.addEventListener(type, e => window.__events.push([e.type, e.target.id || e.target.nodeName.toLowerCase()]), true);
window.__read = () => ({events: window.__events.slice(), active: document.activeElement && document.activeElement.id});
window.__reset = () => { window.__events.length = 0; };
</script>"""

#: The prefs of the launch. ``-marionette`` applies Marionette's recommended preferences, which set ``signon.rememberSignons`` to false on the default branch, and a real user's Firefox has it true (the default):
#: the user branch, which wins over the default one, gets it back, so the login manager marks the field and the list opens.
EXTRA_PREFS = {"marionette.port": 0, "signon.rememberSignons": True}

#: The state of the autocomplete list, read in the chrome (``absent`` where the element is not there).
STATE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.getElementById("PopupAutoComplete");
return JSON.stringify({autocomplete: popup && typeof popup.state === "string" ? popup.state : "absent"});
"""
#: The pref that lets the login manager mark a field as autocompletable (``LoginHelper.enabled``).
PREF_JS = """
return JSON.stringify({rememberSignons: Services.prefs.getBoolPref("signon.rememberSignons", null)});
"""
#: Closes the list, so the page closes clean.
HIDE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
const popup = win.document.getElementById("PopupAutoComplete");
if (popup && typeof popup.hidePopup === "function" && popup.state !== "closed") popup.hidePopup();
return JSON.stringify({});
"""


@contextlib.contextmanager
def _session(firefox_binary: str, monkeypatch, case: str) -> Iterator[Tuple[Any, Any, Chrome, Sites]]:
    """Our browser on ``case`` with the login page served: ``(page, context, chrome, sites)``. The first page is kept open (the window the chrome session waits for)."""
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads
    with Sites() as sites, launch_case(firefox_binary, case, extra_args=MARIONETTE_ARGS, extra_prefs=EXTRA_PREFS) as browser:
        sites.route("A", "/login", PAGE)
        holder = browser.new_page()
        chrome = Chrome(holder)
        page = browser.new_page()
        try:
            page.goto(sites.url("A", "/login"))
            yield page, page.context, chrome, sites
        finally:
            chrome.script(HIDE_JS)
            chrome.close()


def _list_state(chrome: Chrome) -> str:
    return chrome.script(STATE_JS)["autocomplete"]


@pytest.mark.parametrize("case", SCALES)
def test_a_click_on_the_password_field_under_the_login_list_reaches_the_page(firefox_binary, monkeypatch, case):
    with _session(firefox_binary, monkeypatch, case) as (page, context, chrome, _sites):
        page.mouse.click(*USER_CENTRE)
        opened = wait_for(page, lambda: _list_state(chrome) == "open", DEADLINE_S)
        if not opened:
            raise BrokenControl("BROKEN CONTROL, no finding about ours: a click on #user did not open the login autocomplete list (state %r, signon.rememberSignons %r): the case would pass for nothing"
                                % (_list_state(chrome), chrome.script(PREF_JS)["rememberSignons"]))
        # The release of the first click is heard by the page after the click returned: wait for it, then start from an empty record.
        assert wait_for(page, lambda: ["click", "user"] in page.evaluate("() => window.__read()")["events"], DEADLINE_S), "the page never heard the click on #user"
        page.evaluate("() => window.__reset()")
        pages_before = len(context.pages)
        if _list_state(chrome) != "open":
            raise BrokenControl("BROKEN CONTROL, no finding about ours: the login autocomplete list is not open right before the press on #pass (state %r, signon.rememberSignons %r)"
                                % (_list_state(chrome), chrome.script(PREF_JS)["rememberSignons"]))

        page.mouse.click(*PASS_CENTRE)

        def heard() -> bool:
            reading = page.evaluate("() => window.__read()")
            return reading["events"] == PASS_CLICK and reading["active"] == "pass"

        arrived = wait_for(page, heard, DEADLINE_S)
        reading = page.evaluate("() => window.__read()")
        assert arrived, ("the page did not hear the whole click on #pass with the focus on it (waited %s s; the list was %r): it heard %r, the active element is %r"
                         % (DEADLINE_S, _list_state(chrome), reading["events"], reading["active"]))
        counts: List[int] = observe(page, lambda: len(context.pages), WATCH_S)
        assert counts == [pages_before], "a click on #pass opened a page (the pages of the context over %s s: %r, before it %d)" % (WATCH_S, counts, pages_before)
