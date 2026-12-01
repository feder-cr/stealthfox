"""A popup that names no size is left to its own window under the viewport the core declares, and pinned to one the user chose.

The core declares a viewport for the main window (`context_geometry`), and the session gives it to every context as the default of
`new_context` / `new_page`. Pinned to it, a popup that named no size (`window.open(url, '', 'popup')`) read the cells of a TAB where a real
Firefox reads the popup's own window. The wrapper now says, in one bit, whether the viewport of a context is only that declaration:

  * the session marks the viewport of its defaults (`declared_viewport`); a viewport the user passes replaces it, mark included;
  * the server turns the mark into `isDeclaredDefault` of `Browser.setDefaultViewport`, and never tells it to the client;
  * a popup the engine did not pin tells the client the size its window has, not the default; a pinned one, and a tab, keep what the
    context says (Playwright's own contract).
"""
from __future__ import annotations

import types

import pytest

from invisible_core.juggler.connection import EventListeners
from invisible_playwright import InvisiblePlaywright
from invisible_playwright._juggler.server import (DECLARED_VIEWPORT_KEY, BrowserDispatcher, PageDispatcher, Server,
                                                  declared_viewport)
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


# ── the server: the size a popup is told ─────────────────────────────


class _Injected:
    def __init__(self, box):
        self.box = box
        self.asked = []

    def evaluate(self, frame_id, expression):
        self.asked.append((frame_id, expression))
        if isinstance(self.box, Exception):
            raise self.box
        return self.box


def _page(box, gone=False):
    page = PageDispatcher.__new__(PageDispatcher)
    page.injected = _Injected(box)
    page.gone_while_building = gone
    page.main_frame_id = "F1"
    return page


def _context(viewport):
    return types.SimpleNamespace(options={"viewport": viewport})


POPUP = object()           # any opener: the page is a popup
WINDOW = {"width": 1920, "height": 968}
DECLARED = declared_viewport({"width": 1920, "height": 947})


def test_a_popup_under_the_declared_default_tells_the_size_of_its_window():
    page = _page(WINDOW)
    assert page._unpinned_popup_viewport(_context(DECLARED), POPUP) == WINDOW
    assert page.injected.asked and page.injected.asked[0][0] == "F1"
    assert "innerWidth" in page.injected.asked[0][1]


def test_the_window_size_is_whole_pixels():
    assert _page({"width": 499.0, "height": 400.0})._unpinned_popup_viewport(_context(DECLARED), POPUP) == {"width": 499, "height": 400}


def test_a_tab_keeps_the_viewport_the_context_says():
    page = _page(WINDOW)
    assert page._unpinned_popup_viewport(_context(DECLARED), None) is None
    assert page.injected.asked == [], "a tab was measured"


def test_a_popup_under_a_viewport_the_user_chose_keeps_it():
    page = _page(WINDOW)
    assert page._unpinned_popup_viewport(_context(USER), POPUP) is None
    assert page.injected.asked == [], "a pinned popup was measured"


def test_a_popup_that_cannot_be_measured_keeps_the_default():
    assert _page(RuntimeError("gone"))._unpinned_popup_viewport(_context(DECLARED), POPUP) is None
    assert _page(None)._unpinned_popup_viewport(_context(DECLARED), POPUP) is None
    assert _page({"width": 0, "height": 0})._unpinned_popup_viewport(_context(DECLARED), POPUP) is None
    assert _page(WINDOW, gone=True)._unpinned_popup_viewport(_context(DECLARED), POPUP) is None


def test_the_client_is_never_told_the_mark():
    from invisible_playwright._juggler import server

    assert server._viewport_as_told(DECLARED) == {"width": 1920, "height": 947}
    assert server._viewport_as_told(None) is None
