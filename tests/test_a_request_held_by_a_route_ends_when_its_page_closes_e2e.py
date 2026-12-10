"""A request a route holds ends, failed, when its page closes: `requestfailed` arrives once, before `page.close()` returns.

Every request a page has not finished ends with the page. A request that a route holds (the handler took the route and never answers) is
cancelled by the browser with NS_BINDING_ABORTED, and the client hears `Network.requestFailed` for it while the page is still attached,
so the page's `requestfailed` listener has run when `page.close()` returns. The test holds a `fetch` with a route, closes the page, and
reads the events right after the return, with no wait:

1. before the close, the route handler has the request (an event of the API, awaited with a deadline) and the server has not been asked
   for it: a request that never reached the handler would prove nothing, because nothing would be there to end;
2. after the close, exactly one `requestfailed` for the held URL, on the page and on the context, whose `failure` is "NS_BINDING_ABORTED"
   (the engine names the error by the key of the status, `Network.requestFailed` `errorCode`, and the client hands it on as
   `request.failure`: `_juggler/server.py:4134` and `:4150`); no `requestfinished` for it; and the server still has not been asked.

Why the engine before this change is red: closing the page did not close the network of the page. The held request stayed in the network
layer and never finished, and the session was detached before anything could say so, so no `requestfailed` came for it, ever. The test
fails by its assertion (an empty list of failed requests), not by a timeout: nothing waits after `close()`.

Why the engine with the change is in time: the engine answers `Page.close` first and closes the tab in a later task of its main thread;
while the target is disposed it closes the network of the page and sends `Network.requestFailed` for every request a route still holds,
then `Browser.detachedFromTarget`. The wire order is the reply, the failure, the detach. The client reads events and replies in order on
one connection and runs a page's event handler on that same reader (`_juggler/server.py:3878` `_route_juggler_event`, `:3892`
`_deliver`), and `page.close()` returns when the engine's detach of the target has been handled (`PageDispatcher.op_close` waits for it;
the detach announces the page closed on the reader, `BrowserDispatcher._handle_detach`), as the Playwright server's `_close()` awaits
`closedPromise`. So the failure has reached the listeners before `page.close()` returns, and nothing after the detach reaches the page.

The client does not make this event itself, nor abort a held route, so the test is not green by the client's own doing:
- `requestfailed` is emitted at one place only, `_juggler/server.py:4131-4152`, in answer to the engine's `Network.requestFailed`; the
  context's and the page's `_on_request_failed` (`_pw/_impl/_browser_context.py:692-703`) only hand on what that event carried;
- a route is aborted at one place only, `RouteDispatcher.op_abort` (`_juggler/server.py:3042-3053`), which runs when the caller calls
  `route.abort()`; the only command to the engine that answers a held request is `Network.abortInterceptedRequest`/`resumeInterceptedRequest`/
  `fulfillInterceptedRequest` in `RouteDispatcher._send` (`:3009`), reached from the route's own methods (the one other release, `_let_through`, `:4331-4346`, runs when a request arrives that nobody holds, never at a close);
- closing a page (`PageDispatcher.op_close`, `:4999-5051`, and `announce_closed`, `:5048-5086`) sends `Page.close`, waits for the engine's
  detach, leaves the subscriptions (`_detach_listeners`, `:3915-3929`), and emits `close` and `__dispose__`: no request is touched; after
  `announce_closed` an event of the page reaches nothing (`_deliver`, `:3910`);
- the client's `Page.close` (`_pw/_impl/_page.py:856`) only sends `close`; `_on_close` (`:352`) marks the page closed, and `_on_route`
  (`:294-300`) stalls requests that arrive after a close: nothing there answers or fails a route already held.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler

import pytest

from _servers import LocalServer
from _waits import wait_until

HELD_PATH = "/held"
PAGE = b"<!doctype html><title>owner</title><p>the page that starts a request and is closed before it ends"

# What the client says of a request the browser cancelled: the key of the status NS_BINDING_ABORTED (`_juggler/server.py:4123`).
ABORTED = "NS_BINDING_ABORTED"


@pytest.fixture
def served():
    """A local server that counts the requests it receives by path."""
    asked = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            with lock:
                asked.append(self.path.split("?")[0])
            body = PAGE if self.path.split("?")[0] == "/" else b"held"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = LocalServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d" % server.server_address[1], lambda: list(asked)
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.e2e
def test_a_held_request_fails_once_when_its_page_closes(firefox_binary, served, engine_at_least):
    engine_at_least("firefox-73")
    from invisible_playwright import InvisiblePlaywright

    base, asked = served
    held_url = base + HELD_PATH
    held_routes = []
    page_failed, page_finished, context_failed = [], [], []

    def holds(route):
        # takes the route and never answers it: the request stays in the browser's network layer
        held_routes.append(route)

    with InvisiblePlaywright(seed=42, binary_path=firefox_binary, humanize=False, headless=True) as browser:
        context = browser.new_context()
        page = context.new_page()
        page.on("requestfailed", lambda r: page_failed.append((r.url, r.failure)))
        page.on("requestfinished", lambda r: page_finished.append(r.url))
        context.on("requestfailed", lambda r: context_failed.append((r.url, r.failure)))
        page.route("**/held", holds)

        page.goto(base + "/", wait_until="load")
        page.evaluate("url => { fetch(url).catch(() => {}); }", held_url)

        # Positive control, on the event and not on a time: the handler has the request, and the server has not been asked for it.
        # (`wait_for_timeout` is what lets the client's dispatcher run the handler.)
        wait_until(lambda: held_routes, 30, lambda: page.wait_for_timeout(50))
        assert held_routes, "the route handler never received the request of the page's fetch: nothing was held. server saw %r" % asked()
        assert held_routes[0].request.url == held_url, "the handler received %r, not the fetch's URL" % held_routes[0].request.url
        assert HELD_PATH not in asked(), "the server was asked for the held request before the page closed: %r" % asked()
        assert [f for f in page_failed if f[0] == held_url] == [], "the held request failed before the page closed: %r" % page_failed

        page.close()

        # Right after the return, no wait: the event is in the client's lists already.
        failed_here = [f for f in page_failed if f[0] == held_url]
        assert failed_here == [(held_url, ABORTED)], (
            "after page.close() the page's requestfailed events for the held request were %r (every requestfailed heard: %r; "
            "requestfinished heard: %r); one requestfailed with failure %r was expected" % (
                failed_here, page_failed, page_finished, ABORTED))
        context_here = [f for f in context_failed if f[0] == held_url]
        assert context_here == [(held_url, ABORTED)], (
            "after page.close() the context's requestfailed events for the held request were %r (every one heard: %r)" % (
                context_here, context_failed))
        assert held_url not in page_finished, "the held request was reported finished: requestfinished heard %r" % page_finished
        assert HELD_PATH not in asked(), "the server was asked for the held request: %r" % asked()
