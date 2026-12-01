"""A popup that names no size is left to its own window under the viewport the core declares, and pinned to one the user chose.

The core declares a viewport for the main window (`context_geometry`), and the session gives it to every context as the default of
`new_context` / `new_page`. Pinned to it, a popup that named no size (`window.open(url, '', 'popup')`) read the cells of a TAB where a real
Firefox reads the popup's own window. The wrapper now says, in one bit, whether the viewport of a context is only that declaration:

  * the session marks the viewport of its defaults (`declared_viewport`); a viewport the user passes replaces it, mark included;
  * the server turns the mark into `isDeclaredDefault` of `Browser.setDefaultViewport`, and never tells it to the client;
  * a popup the engine did not pin is told no viewport (`page.viewport_size` is None, as for a page whose viewport is not emulated) and the
    wrapper reads the size of its window each time it plans inside it; a pinned one, and a tab, keep what the context says (Playwright's own
    contract).
"""
from __future__ import annotations

import types

import pytest

from invisible_core.juggler.connection import EventListeners
from invisible_playwright import InvisiblePlaywright
from invisible_playwright._juggler.server import (DECLARED_VIEWPORT_KEY, BrowserDispatcher, PageDispatcher, Server,
                                                  _viewport_as_told, declared_viewport)
from _browser_census import closes_with_the_test

pytestmark = pytest.mark.unit

USER = {"width": 800, "height": 600}


class _Connection(EventListeners):
    def __init__(self):
        super().__init__()
        closes_with_the_test(self)
        self.sent = []

    def startup_send(self, method, params=None):
        return self.send(method, params, timeout=None)

    def send(self, method, params=None, session=None, timeout=30):
        self.sent.append((method, params))
        return {"browserContextId": "CTX"}


def _default_viewport_command(options):
    conn = _Connection()
    dispatcher = BrowserDispatcher(Server(), None, conn, "151.0")
    conn.sent.clear()
    dispatcher._apply_context_options("CTX", options)
    found = [p for m, p in conn.sent if m == "Browser.setDefaultViewport"]
    assert len(found) == 1, conn.sent
    return found[0]["viewport"]


class _Browser:
    """What `_patch_new_context_defaults` wraps: it records the keywords the context is finally made with."""

    def __init__(self):
        self.context_kwargs = []

    def new_context(self, **kw):
        self.context_kwargs.append(kw)
        return types.SimpleNamespace(new_page=lambda **k: None, add_cookies=lambda c: None)

    def new_page(self, **kw):
        self.context_kwargs.append(kw)
        return types.SimpleNamespace(context=types.SimpleNamespace(add_cookies=lambda c: None))


def _made_with(**user):
    ip = InvisiblePlaywright(seed=42)
    browser = _Browser()
    ip._patch_new_context_defaults(browser)
    browser.new_context(**user)
    return browser.context_kwargs[0]


# ── the session: the mark ────────────────────────────────────────────


def test_the_default_viewport_of_the_session_is_marked_as_the_cores():
    kw = InvisiblePlaywright(seed=42)._default_context_kwargs()
    assert kw["viewport"].get(DECLARED_VIEWPORT_KEY) is True
    assert {"width", "height"} <= set(kw["viewport"])


def test_a_context_that_names_no_viewport_gets_the_marked_default():
    assert _made_with()["viewport"].get(DECLARED_VIEWPORT_KEY) is True


def test_a_viewport_the_user_names_is_not_marked():
    assert _made_with(viewport=USER)["viewport"] == USER


# ── the server: Browser.setDefaultViewport ───────────────────────────


def test_a_declared_default_reaches_the_engine_as_the_bit():
    viewport = _default_viewport_command({"viewport": declared_viewport({"width": 1920, "height": 947})})
    assert viewport["isDeclaredDefault"] is True
    assert viewport["viewportSize"] == {"width": 1920, "height": 947}


def test_a_viewport_the_user_chose_reaches_the_engine_with_no_bit():
    viewport = _default_viewport_command({"viewport": USER})
    assert "isDeclaredDefault" not in viewport
    assert viewport["viewportSize"] == USER


# ── the server: the size a popup is told, and the size the wrapper plans inside ──


class _Injected:
    """A page whose window can change size between two reads: `boxes` is the answer of each read in turn, the last one stays."""

    def __init__(self, *boxes):
        self.boxes = list(boxes)
        self.asked = []

    def evaluate(self, frame_id, expression):
        self.asked.append((frame_id, expression))
        box = self.boxes.pop(0) if len(self.boxes) > 1 else self.boxes[0]
        if isinstance(box, Exception):
            raise box
        return box


POPUP = object()           # any opener: the page is a popup
WINDOW = {"width": 1920, "height": 968}
DECLARED = declared_viewport({"width": 1920, "height": 947})


def _page(context_viewport, opener, *boxes, **options):
    """A PageDispatcher with what `_build` sets before the hand and the initializer read it (`options`: more options of the context, e.g. `noDefaultViewport`)."""
    page = PageDispatcher.__new__(PageDispatcher)
    context = types.SimpleNamespace(options={"viewport": context_viewport, **options})
    page.injected = _Injected(*(boxes or (WINDOW,)))
    page.main_frame_id = "F1"
    page.viewport_size = _viewport_as_told(context_viewport)
    page.viewport_unpinned = page._is_unpinned(context, opener)
    page._last_window_size = None
    return page


def test_a_popup_under_the_declared_default_is_told_no_viewport():
    page = _page(DECLARED, POPUP)
    assert page.viewport_unpinned is True
    assert page.told_viewport() is None


def test_a_popup_under_a_viewport_the_user_chose_is_told_that_viewport():
    page = _page(USER, POPUP)
    assert page.viewport_unpinned is False
    assert page.told_viewport() == USER
    assert page.planning_viewport() == USER
    assert page.injected.asked == [], "a pinned popup was measured"


def test_a_tab_under_the_declared_default_is_told_the_declared_viewport_and_not_measured():
    page = _page(DECLARED, None)
    assert page.viewport_unpinned is False
    assert page.told_viewport() == {"width": 1920, "height": 947}
    assert page.planning_viewport() == {"width": 1920, "height": 947}
    assert page.injected.asked == []


def test_the_hand_of_an_unpinned_popup_plans_inside_the_live_size_of_its_window():
    first, second = {"width": 1920, "height": 968}, {"width": 1000, "height": 600}
    page = _page(DECLARED, POPUP, first, second)
    assert page.planning_viewport() == first
    assert page.planning_viewport() == second, "the second read answered the size of the first: the window was measured once"
    assert "innerWidth" in page.injected.asked[0][1] and page.injected.asked[0][0] == "F1"
    assert page.told_viewport() is None


def test_the_pointer_of_an_unpinned_popup_reads_the_live_size_through_its_own_viewport_reader():
    from invisible_playwright._juggler.pointer import Pointer

    first, second = {"width": 1920, "height": 968}, {"width": 800, "height": 500}
    page = _page(DECLARED, POPUP, first, second)
    pointer = Pointer.__new__(Pointer)
    pointer._viewport_of = page.planning_viewport
    assert pointer._viewport() == (1920, 968)
    assert pointer._viewport() == (800, 500)


def test_a_window_that_cannot_be_read_now_keeps_the_last_size_read():
    page = _page(DECLARED, POPUP, WINDOW, RuntimeError("gone"))
    assert page.planning_viewport() == WINDOW
    assert page.planning_viewport() == WINDOW
    never = _page(DECLARED, POPUP, None)
    assert never.planning_viewport() == {"width": 1920, "height": 947}, "with no reading ever, the hand falls back to the declared default"


def test_a_viewport_set_on_a_popup_pins_it():
    page = _page(DECLARED, POPUP)
    page.send = lambda *a, **k: None
    page.op_set_viewport_size({"viewportSize": USER})
    assert page.viewport_unpinned is False
    assert page.told_viewport() == USER
    assert page.planning_viewport() == USER


def test_the_client_is_never_told_the_mark():
    from invisible_playwright._juggler import server

    assert server._viewport_as_told(DECLARED) == {"width": 1920, "height": 947}
    assert server._viewport_as_told(None) is None


# ── no_viewport=True: Playwright's meaning is no pin, for a tab as for a popup ────────────────────────────────


def _made_page_with(**user):
    ip = InvisiblePlaywright(seed=42)
    browser = _Browser()
    ip._patch_new_context_defaults(browser)
    browser.new_page(**user)
    return browser.context_kwargs[0]


def test_a_context_that_asks_for_no_viewport_is_made_without_the_declared_viewport_and_screen():
    made = _made_with(no_viewport=True)
    assert made["no_viewport"] is True
    assert "viewport" not in made and "screen" not in made, "the declared geometry pins the page the client asked not to pin: %r" % sorted(made)


def test_a_page_that_asks_for_no_viewport_is_made_without_the_declared_viewport_and_screen():
    made = _made_page_with(no_viewport=True)
    assert made["no_viewport"] is True
    assert "viewport" not in made and "screen" not in made, "the declared geometry pins the page the client asked not to pin: %r" % sorted(made)


def test_a_page_and_a_context_that_do_not_ask_keep_the_declared_viewport_and_screen():
    for made in (_made_with(), _made_page_with(), _made_with(no_viewport=False), _made_page_with(no_viewport=False)):
        assert made["viewport"].get(DECLARED_VIEWPORT_KEY) is True and "screen" in made


def test_the_declared_defaults_of_a_served_context_follow_the_same_rule():
    from invisible_playwright._juggler.server import context_defaults_for

    defaults = InvisiblePlaywright(seed=42)._default_context_kwargs()
    free = context_defaults_for(defaults, True)
    assert "viewport" not in free and "screen" not in free
    assert set(defaults) - set(free) == {"viewport", "screen"}, "only the pinned geometry is dropped"
    assert context_defaults_for(defaults, None) == defaults


def test_a_context_with_no_viewport_sends_no_default_viewport_to_the_engine():
    conn = _Connection()
    dispatcher = BrowserDispatcher(Server(), None, conn, "151.0")
    conn.sent.clear()
    dispatcher._apply_context_options("CTX", {"noDefaultViewport": True, "viewport": declared_viewport({"width": 1920, "height": 947})})
    assert [m for m, _ in conn.sent if m == "Browser.setDefaultViewport"] == []


def test_a_tab_of_a_context_with_no_viewport_is_told_none_and_the_hand_plans_inside_the_live_window():
    first, second = {"width": 1920, "height": 947}, {"width": 1500, "height": 700}
    page = _page(None, None, first, second, noDefaultViewport=True)
    assert page.viewport_unpinned is True
    assert page.told_viewport() is None
    assert page.planning_viewport() == first
    assert page.planning_viewport() == second, "the hand planned inside a stale size"


def test_a_popup_of_a_context_with_no_viewport_is_unpinned_too_and_a_set_viewport_pins_the_tab():
    assert _page(None, POPUP, noDefaultViewport=True).viewport_unpinned is True
    tab = _page(None, None, noDefaultViewport=True)
    tab.send = lambda *a, **k: None
    tab.op_set_viewport_size({"viewportSize": USER})
    assert tab.viewport_unpinned is False and tab.told_viewport() == USER
