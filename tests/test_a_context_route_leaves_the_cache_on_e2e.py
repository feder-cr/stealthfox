"""A page under a context route asks the network what a page without one asks.

The known-bad input, measured on 2026-12-08 with the published 0.62.0: a
`context.route()` set on a context whose page was already loaded sent
`Browser.setCacheDisabled`, and from then on every request of that page reached
the server with `Pragma: no-cache` and `Cache-Control: no-cache` - the document
and each of its resources, at every load - and nothing came from the cache. A
Firefox sends those two headers only for a forced reload, so a server could
tell the routed session from a user's by reading two headers.

Two contexts of one browser load the same page, then the second gets a route
that continues everything. Both then reload and go to a second page. The server
writes down each request with its two headers; the routed context's list has to
be the unrouted one's.
"""
from __future__ import annotations

import http.server
import threading

import pytest

SCRIPT = b"window.__loaded = (window.__loaded || 0) + 1;"
PICTURE = (b"<svg xmlns='http://www.w3.org/2000/svg' width='1' height='1'>"
           b"<rect width='1' height='1'/></svg>")
DATA = b'{"ok": true}'
CACHED = {"/static/app.js": (SCRIPT, "text/javascript"),
          "/static/pic.svg": (PICTURE, "image/svg+xml"),
          "/static/data.json": (DATA, "application/json")}


def _page(name):
    return ("<!doctype html><title>%s</title>"
            "<script src='/static/app.js'></script>"
            "<img src='/static/pic.svg'>"
            "<script>fetch('/static/data.json').then(r => r.text())"
            ".then(() => { window.__fetched = 1; });</script>"
            % name).encode()


def _serve():
    """A server whose static answers are cacheable, and what it was asked:
    (who, path, Pragma, Cache-Control) per request, `who` being the first
    segment of the path of the document that asked (`/plain/...`, `/routed/...`)
    or of the Referer of a resource."""
    seen = []
    lock = threading.Lock()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/favicon.ico":
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            static = CACHED.get(self.path)
            asker = self.path if static is None else (
                self.headers.get("Referer") or "").split("/", 3)[-1]
            with lock:
                seen.append((asker.strip("/").split("/")[0], self.path if static else "(document)",
                             self.headers.get("Pragma"),
                             self.headers.get("Cache-Control")))
            body, kind = static or (_page(self.path), "text/html")
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control",
                             "max-age=3600" if static else "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def taken():
        with lock:
            got, seen[:] = list(seen), []
        return got

    return srv, "http://127.0.0.1:%d" % srv.server_port, taken


def _load(page, url):
    page.goto(url, wait_until="load")
    page.wait_for_function("window.__fetched === 1")


@pytest.mark.e2e
def test_a_page_under_a_context_route_asks_the_network_what_an_unrouted_page_asks(
        firefox_binary):
    from invisible_playwright import InvisiblePlaywright

    srv, base, taken = _serve()
    routed = []

    def passes(route):
        routed.append(route.request.url)
        route.continue_()

    try:
        with InvisiblePlaywright(seed=4243, binary_path=firefox_binary,
                                 headless=True) as browser:
            pages = {}
            for who in ("plain", "routed"):
                pages[who] = browser.new_context().new_page()
                _load(pages[who], "%s/%s/first" % (base, who))
            first = taken()
            pages["routed"].context.route("**/*", passes)
            for who in ("plain", "routed"):
                pages[who].reload(wait_until="load")
                pages[who].wait_for_function("window.__fetched === 1")
                _load(pages[who], "%s/%s/second" % (base, who))
            after = taken()
    finally:
        srv.shutdown()

    def of(who, requests):
        return sorted((path, pragma, cache) for asker, path, pragma, cache
                      in requests if asker == who)

    assert of("plain", first) == of("routed", first) and len(of("plain", first)) == 4, (
        "before any route the two contexts did not ask the same four things, so the comparison below says nothing: plain %r, routed %r"
        % (of("plain", first), of("routed", first)))
    assert any("/routed/" in url for url in routed), (
        "the route never ran, so this test proves nothing: it saw %r" % routed)
    bypass = [r for r in after if "no-cache" in (r[2] or "") + (r[3] or "")]
    assert not bypass, (
        "requests carried the headers of a forced reload (who, path, Pragma, Cache-Control): %r" % bypass)
    assert of("routed", after) == of("plain", after), (
        "after a reload and a navigation the routed context asked the server %r, the unrouted one %r"
        % (of("routed", after), of("plain", after)))
