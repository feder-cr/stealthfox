"""`page.close()` ends when the engine says the page's target is gone, and until then the page's events still reach it.

The engine answers `Page.close` first and closes the tab in a later task of its main thread: while the target is disposed it sends
`Network.requestFailed` (NS_BINDING_ABORTED) for every request a route still holds, then `Browser.detachedFromTarget`. The wire order is the
reply, the events of the page, the detach. The page was announced closed as soon as the reply arrived, and `_deliver` drops every event of a
page that is announced closed, so those events - the `requestfailed` of a request a route held - were lost. Stock Playwright waits for the
detach (`page.ts` `_close()` awaits `closedPromise`, resolved from `ffBrowser.ts` `_onDetachedFromTarget`), and so does this server now:
the page is announced closed by the detach, on the reader thread, in wire order, and `close()` returns after that.

NO BROWSER HERE: the real `BrowserDispatcher`, `BrowserContextDispatcher` and `PageDispatcher` over a scripted Juggler connection. The test
plays the engine's reader thread: it dispatches what the engine sends after the reply, once the closing call has done what it does after
the reply (it returned, in the old code; it listens for the end of the connection, in the new one).

Known-bad: with `op_close` announcing the page right after the reply, the first test fails (the event is dropped and the close comes first).
"""
from __future__ import annotations

import itertools
import threading

import pytest

from invisible_core.juggler.connection import EventListeners
from invisible_playwright._juggler import remote
from invisible_playwright._juggler.server import LocalUtilsDispatcher, _Adoption
from _browser_census import closes_with_the_test

pytestmark = pytest.mark.unit


class ScriptedJuggler(EventListeners):
    """Just enough of the engine: contexts, pages born with their events, and a `Page.close` that is ANSWERED and does nothing else: what
    the engine sends after the reply (its events, its detach) is what the test dispatches."""

    def __init__(self):
        super().__init__()
        closes_with_the_test(self)
        self._contexts = itertools.count(1)
        self._targets = itertools.count(1)
        self.sessions = {}
        #: what the connection was asked, in order, for the commands of a page's end
        self.wire = []
        #: when set, `Page.close` fails as it does for a target or a connection that is already gone
        self.fail_close = False
        #: called with each close listener added after the page was built (the closing call listens for the end of the connection)
        self.listened = lambda: None

    def add_close_listener(self, fn):
        super().add_close_listener(fn)
        self.listened()

    def startup_send(self, method, params=None):
        return {}

    def post(self, method, params=None, session=None):
        self.wire.append(method)

    def send(self, method, params=None, session=None, timeout=30):
        params = params or {}
        if method == "Browser.createBrowserContext":
            return {"browserContextId": "c%d" % next(self._contexts)}
        if method == "Browser.newPage":
            n = next(self._targets)
            target, session = "t%d" % n, "s%d" % n
            self.sessions[target] = session
            self.dispatch_event("Browser.attachedToTarget", {
                "sessionId": session,
                "targetInfo": {"targetId": target, "type": "page",
                               "browserContextId": params.get("browserContextId")}},
                None)
            self.dispatch_event("Page.frameAttached",
                                {"frameId": "f" + target, "parentFrameId": None}, session)
            for world in ("", "utility"):
                self.dispatch_event("Runtime.executionContextCreated", {
                    "executionContextId": "e%s%s" % (target, world),
                    "auxData": {"frameId": "f" + target, "name": world}}, session)
            self.dispatch_event("Page.ready", {}, session)
            return {"targetId": target}
        if method == "Page.close":
            self.wire.append(method)
            if self.fail_close:
                raise RuntimeError("the target is already closed")
        return {}


@pytest.fixture
def browser():
    server = remote._SharedServer()
    browser_type = remote.SharedBrowserType(server)
    LocalUtilsDispatcher(server)
    conn = ScriptedJuggler()
    browser = remote.SharedBrowserDispatcher(server, browser_type, conn, "firefox/1")
    yield browser
    server.shutdown()


class Closing:
    """One page, its context, and the `close` call of the client made on a thread of its own, with the order of what happened."""

    def __init__(self, browser):
        self.browser = browser
        self.conn = browser.conn
        server = browser.server
        self.server = server
        self.context = server.object(server.handle(
            {"guid": browser.guid, "method": "newContext", "params": {}})["context"]["guid"])
        self.page = server.object(server.handle(
            {"guid": self.context.guid, "method": "newPage", "params": {"pageNumber": 1}})["page"]["guid"])
        self.target = self.page.target_id
        self.log = []
        self.emitted = []
        self.handled = []
        # what reached the page's handler, and what the page said to its client
        self.page._on_juggler_event = lambda method, params: (self.log.append(method), self.handled.append(method))
        emit = self.page.emit
        self.page.emit = lambda name, *a, **k: (self.emitted.append(name), self.log.append("emit " + name), emit(name, *a, **k))[-1]
        #: set when the closing call has done what it does after the reply: it returned (the old code), or it listens (the new one)
        self.settled = threading.Event()
        self.returned = threading.Event()
        self.conn.listened = self.settled.set
        self.closer = threading.Thread(target=self._close, name="closer")

    def _close(self):
        self.server.handle({"guid": self.page.guid, "method": "close", "params": {}})
        self.log.append("returned")
        self.returned.set()
        self.settled.set()

    def start(self):
        self.closer.start()

    def engine_says(self, method, params, session):
        """What the engine's reader thread does: log, then deliver."""
        if method == "Browser.detachedFromTarget":
            self.log.append("detach")
        self.conn.dispatch_event(method, params, session)

    def detach(self):
        self.engine_says("Browser.detachedFromTarget",
                         {"targetId": self.target, "sessionId": self.page.session}, None)

    def finish(self):
        self.closer.join()


def test_an_event_between_the_reply_and_the_detach_reaches_the_page_and_close_returns_after_the_detach(browser):
    closing = Closing(browser)
    closing.start()
    assert closing.settled.wait(), "the closing call did nothing after the reply"
    closing.engine_says("Network.requestFailed", {"requestId": "R1", "errorCode": "NS_BINDING_ABORTED"}, closing.page.session)
    closing.detach()
    closing.finish()
    assert closing.log == ["Network.requestFailed", "detach", "emit close", "returned"], (
        "page.close() must end at the engine's detach: the event the engine sent between the reply and the detach reaches the page's "
        "handler, then the detach announces the page closed, then close() returns. Got: %s" % closing.log)
    assert closing.emitted == ["close"], closing.emitted
    assert closing.page.disposed


def test_close_returns_when_the_connection_ends_with_no_detach(browser):
    closing = Closing(browser)
    closing.start()
    assert closing.settled.wait()
    browser.conn.announce_closed()
    closing.finish()
    assert closing.returned.is_set()
    assert closing.emitted == ["close"], closing.emitted
    assert closing.page.disposed
    assert "detach" not in closing.log


def test_close_returns_when_the_page_close_cannot_be_sent(browser):
    browser.conn.fail_close = True
    closing = Closing(browser)
    closing.start()
    closing.finish()
    assert closing.returned.is_set()
    assert closing.emitted == ["close"], closing.emitted
    assert closing.page.disposed


def test_close_returns_at_the_detach_that_arrives_while_the_adoption_record_still_exists(browser):
    """The window of `_enter_announced`: the client was told of the page, the record of the target is not removed yet. The detach only
    marks the record (`gone`) and the adoption thread announces the close later; the closing call does not wait for that thread."""
    closing = Closing(browser)
    adoption = _Adoption(closing.target, None, closing.context.context_id, closing.page.session)
    adoption.page = closing.page
    with browser._targets_lock:
        browser._adoptions[closing.target] = adoption
    closing.start()
    assert closing.settled.wait()
    closing.detach()
    closing.finish()
    assert adoption.gone
    assert closing.returned.is_set()
    assert closing.emitted == ["close"], closing.emitted
    with browser._targets_lock:
        browser._adoptions.pop(closing.target, None)


def test_close_returns_when_its_context_closes_meanwhile(browser):
    closing = Closing(browser)
    closing.start()
    assert closing.settled.wait()
    browser.server.handle({"guid": closing.context.guid, "method": "close", "params": {}})
    closing.finish()
    assert closing.returned.is_set()
    assert closing.emitted == ["close"], closing.emitted


def test_a_running_screencast_is_stopped_before_the_page_is_closed(browser):
    closing = Closing(browser)
    closing.page._screencast_id = "sc1"
    closing.start()
    assert closing.settled.wait()
    closing.detach()
    closing.finish()
    assert browser.conn.wire == ["Page.stopScreencast", "Page.close"], browser.conn.wire
