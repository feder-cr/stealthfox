"""`page.request_gc()` releases the browser's memory, and the pages the back-forward cache holds go with it.

The engine answers `Heap.collectGarbage` with a collection and then with Firefox's own "minimize memory usage" (the button of
about:memory): three rounds of memory pressure, at which the session history drops every page it kept. Until that engine the command only
collected, and a session that asked for its memory back kept every cached page, with its documents, workers and images.

What a page reads of it: a document that was left before the call is built again when the page goes back (`pageshow` with `persisted`
false, a new load), where without the call it is restored (`persisted` true). The test walks the same page twice in one browser:

1. it leaves by the page's own `location.href` (the same browsing context: the cache takes the page) and goes back: restored. Without this
   the second walk would prove nothing, because a page the cache never took is built again whatever the command does;
2. the same, with `page.request_gc()` before going back: built again.

The lab holds still what of the HOST decides whether a cached page is still there (how many pages the cache keeps, and the low-memory
watcher), as tests/test_a_worker_comes_back_with_its_page_from_the_cache_e2e.py does and says: a user's Firefox keeps both defaults.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler

import pytest

from _bfcache_evidence import decide_outcome, read_after_go_back, record_protocol_events, wait_cacheable, write_evidence
from _servers import LocalServer

LAB_PREFS = {
    "network.dns.localDomains": "a.test",
    "browser.sessionhistory.max_total_viewers": 8,
    "browser.low_commit_space_threshold_percent": 0,
    "browser.low_commit_space_threshold_mb": 0,
}

KEPT = ("<!doctype html><title>kept</title><script>window.__shown = [];"
        "addEventListener('pageshow', e => window.__shown.push(e.persisted));</script><p>kept")
OTHER = "<!doctype html><title>other</title><p>other"


@pytest.fixture
def sites():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = {"/kept": KEPT, "/other": OTHER}.get(self.path.split("?")[0])
            self.send_response(200 if body else 404)
            body = (body or "").encode()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = LocalServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://a.test:%d" % server.server_address[1]
    try:
        yield {"kept": base + "/kept", "other": base + "/other"}
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def events(monkeypatch):
    """Every protocol event the client receives, in order."""
    return record_protocol_events(monkeypatch)


def _leave_and_come_back(page, sites, events, collect):
    """The page loads the document that records its `pageshow`, leaves it by its own navigation, optionally asks for the memory back, and
    goes back. What the document and the engine said after the go_back, taken before any assertion."""
    page.goto(sites["kept"], wait_until="load")
    wait_cacheable(page)
    page.evaluate("url => { location.href = url; }", sites["other"])
    page.wait_for_url(sites["other"], wait_until="load")
    if collect:
        page.request_gc()
    start = len(events)
    page.go_back(wait_until="load")
    return read_after_go_back(page, events, start)


@pytest.mark.e2e
def test_a_page_left_before_request_gc_is_built_again_when_the_page_goes_back(firefox_binary, sites, events, engine_at_least):
    engine_at_least("firefox-73")
    from invisible_playwright import InvisiblePlaywright

    with InvisiblePlaywright(seed=42, binary_path=firefox_binary, humanize=False, headless=True, extra_prefs=LAB_PREFS) as browser:
        kept = _leave_and_come_back(browser.new_context().new_page(), sites, events, collect=False)
        assert decide_outcome(kept, may_reload=False) == "restored"

        released = _leave_and_come_back(browser.new_context().new_page(), sites, events, collect=True)
        text = write_evidence(released, "after request_gc")
        assert released.shown == [False] and not released.engine_announced_a_restore, (
            "after page.request_gc() the page that was left came back from the back-forward cache: the browser kept it. " + text)
