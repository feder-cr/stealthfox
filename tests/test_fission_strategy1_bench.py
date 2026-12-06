"""The bench for firefox-62 (Fission, strategy 1): a page whose frames live in different processes.

Strategy 1 is `fission.webContentIsolationStrategy = 1` (IsolateEverything: one remote type per site) with
`fission.autostart` on. The wrapper still launches with strategy 0 (`_BASELINE`): the prefs below are an
overlay for this file only, so the product stays green while this bench is red.

Hosts `a.test`, `b.test`, `c.test` resolve to one local server through `network.dns.localDomains`, on one
port: two hosts are two SITES, so a frame of `b.test` inside a page of `a.test` is out of process, and the
`a.test` frame inside that one (a -> b -> a) is a fragment root of its own, in the process of the top.
`localhost` and `127.0.0.1` would not do for this: `127.0.0.1:P1` and `127.0.0.1:P2` are one site.

Tests 1 and 2 hold the bench itself (the sites ARE separated; the same site is NOT): green today. Every other
test says what the product does not do yet and the step that makes it green:

    3  frame list with real urls              step 3 (navigations)
    4  evaluate in the out-of-process frame   steps 2a + 1a + 1b
    5  a -> b -> a parent chain               steps 2a + 1b
    6  content_frame() of the iframe element  step 4
    7  click by selector in the leaf          steps 5 + 6
    8  init script reaches the frame first    step 1a
    9  named world after the OOP frame        step 1a + 2b
    10 console of the OOP frame               step 1a

The oracle for "another process" is the name of the site (tests/_processes.py): with `fission.processSiteNames`
on, the engine's process that hosts `http://a.test` is named after it, and the two tests that look at processes
ask for the processes of one site and never compare two counts. Counting was wrong because the browser starts
processes of its own: in every run, a second isolated process (remote type `webIsolated=https://mozgcp.net`) is
born about a second after the process of the New Tab page, with any page, and under load it arrived between the
two reads (red in 14 of 30 runs of the whole e2e suite, `[P] -> [P, P2]`). A cross-site frame gives a process
for the frame's site; a same-site one leaves the page's site in its single process. Windows names no process, so there
the same two questions are answered by the engine's own log, which says the remote type of every process it creates
(`webIsolated=http://a.test^userContextId=N` for the process of a site): the browser is started with `LOG_ENV` and a file
base, and a process counts when it is alive in the tree and its logged type is that of the site (tests/_processes.py).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from _bfcache_evidence import (Evidence, frame_evidence_lines, read_after_go_back, record_protocol_events,
                               summarize_events, write_evidence)
from _processes import LOG_ENV, NAMED_BY_SITE, remote_types, site_processes_below
from _servers import LocalServer

SITE_A = "http://a.test"
SITE_B = "http://b.test"

FISSION_ON = {
    "fission.autostart": True,
    "fission.webContentIsolationStrategy": 1,   # IsolateEverything: site-origin
    "dom.ipc.processCount.webIsolated": 4,      # the desktop default
    "network.dns.localDomains": "a.test,b.test,c.test",
    **NAMED_BY_SITE,                            # test-only: a process is named by its site (tests/_processes.py)
}


@pytest.fixture
def cross_site_loop():
    """a.test/top -> b.test/mid -> a.test/leaf, plus a same-site frame page and the reports the pages send."""
    reports = []
    routes = {}
    # A knob for the tests that need a slow answer: `hold["pageshow_s"] = n` makes the server keep the response of the NEXT
    # `/report/pageshow` for n seconds after it recorded the report (the report is in `reports` at once, the fetch of the page is
    # still in flight). It is used once, by the first report that finds it, and the knob is gone.
    hold = {}

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            host = (self.headers.get("Host") or "").split(":")[0]
            if url.path.startswith("/report"):
                reports.append({"host": host, "path": url.path, "query": parse_qs(url.query)})
                if url.path == "/report/pageshow" and hold.get("pageshow_s"):
                    time.sleep(hold.pop("pageshow_s"))
                body, ctype = b"ok", "text/plain"
            elif url.path in routes:
                body, ctype = routes[url.path](host).encode(), "text/html; charset=utf-8"
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = LocalServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def at(host, path):
        return "http://%s:%d%s" % (host, port, path)

    # What a page reports: where it is, and the order of the scripts that ran in it (an init script pushes
    # 'init' to window.__o; the page pushes 'page').
    report = ("<script>(window.__o = window.__o || []).push('page');"
              "console.log('hello from ' + location.pathname + ' on ' + location.host);"
              "fetch('/report/loaded?path=' + location.pathname + '&order=' + encodeURIComponent(JSON.stringify(window.__o)))"
              "</script>")
    routes["/top"] = lambda host: ("<!doctype html><title>top</title>"
                                   '<iframe id="b" src="%s" width="600" height="400"></iframe>' % at("b.test", "/mid") + report)
    routes["/mid"] = lambda host: ("<!doctype html><title>mid</title>"
                                   '<iframe id="a" src="%s" width="500" height="300"></iframe>' % at("a.test", "/leaf") + report)
    routes["/leaf"] = lambda host: ("<!doctype html><title>leaf</title><button id=\"ok\" style=\"width:120px;height:40px\">ok</button>"
                                    "<script>ok.addEventListener('click', e => fetch('/report/clicked?isTrusted=' + e.isTrusted))</script>" + report)
    routes["/same-site"] = lambda host: ("<!doctype html><title>same-site</title>"
                                         '<iframe id="s" src="%s" width="300" height="100"></iframe>' % at("a.test", "/leaf"))
    # an iframe nested past the depth Firefox allows (nsFrameLoader::DepthTooGreat, 10), all of one origin
    for n in range(0, 14):
        routes["/deep%d" % n] = (lambda n: lambda host: "<!doctype html><title>deep%d</title><iframe id=\"f\" src=\"%s\"></iframe>" % (n, at(host, "/deep%d" % (n + 1))))(n)
    # a page that reports each time it is shown, and whether it came out of the back-forward cache
    # (`window.__sent` is the report's own request: it settles when the response has been read, so a test can wait for the
    # request to be over; a page left with a request in flight is not put in the back-forward cache)
    routes["/shown"] = lambda host: ("<!doctype html><title>shown</title><script>addEventListener('pageshow', e => "
                                     "{ window.__sent = fetch('/report/pageshow?persisted=' + e.persisted + '&top=' + (window === top))"
                                     ".then(r => r.text()) })</script>")
    routes["/top-shown"] = lambda host: ('<!doctype html><title>top-shown</title><iframe id="b" src="%s"></iframe>' % at("b.test", "/shown"))
    # a page and one iframe of another site, named, with nothing else in it
    routes["/one-iframe"] = lambda host: ('<!doctype html><title>one</title><iframe id="f" name="f" src="%s"></iframe>' % at("b.test", "/plain"))
    routes["/plain"] = lambda host: "<!doctype html><title>plain</title><p>plain"
    try:
        yield {"top": at("a.test", "/top"), "one_iframe": at("a.test", "/one-iframe"), "deep": at("a.test", "/deep0"), "top_shown": at("a.test", "/top-shown"), "mid": at("b.test", "/mid"), "leaf": at("a.test", "/leaf"),
               "same_site": at("a.test", "/same-site"), "plain": at("a.test", "/plain"),
               "reports": reports, "hold": hold, "origin_mid": "http://b.test:%d" % port, "origin_top": "http://a.test:%d" % port}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def engine_dir(firefox_binary):
    return str(Path(firefox_binary).resolve().parent)


@pytest.fixture
def engine_log(monkeypatch, tmp_path):
    """Windows only: the engine logs the remote type of each process it creates, to files that start with the returned
    base (Linux names the process by its site instead, and the environment stays as it is there)."""
    base = tmp_path / "process-types"
    if sys.platform == "win32":
        monkeypatch.setenv("MOZ_LOG", LOG_ENV["MOZ_LOG"])
        monkeypatch.setenv("MOZ_LOG_FILE", str(base))
    return base


@pytest.fixture
def processes_of(engine_dir, engine_log):
    """`processes_of(site)`: the pids of the engine's processes below this test that host `site` (tests/_processes.py:
    by the name of the process on Linux, by the type the engine logged on Windows)."""
    return lambda site: site_processes_below(os.getpid(), site, engine_dir, types=lambda: remote_types(engine_log))


@pytest.fixture
def browser(firefox_binary, engine_log):
    from invisible_playwright import InvisiblePlaywright

    with InvisiblePlaywright(seed=42, binary_path=firefox_binary, humanize=False, headless=True,
                             extra_prefs=FISSION_ON) as browser:
        yield browser


@pytest.fixture
def page(browser):
    page = browser.new_context().new_page()
    page.set_default_timeout(30000)
    page.set_default_navigation_timeout(30000)
    return page


def wait_for(page, predicate, seconds=30.0):
    """Until `predicate()`, with the client's events being read: the sync client takes the engine's events
    only inside its own calls, so a plain sleep would never see a frame arrive. Every use waits for something
    that must come, so the deadline is far beyond a healthy run: a loaded runner is slow, not wrong."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        page.wait_for_timeout(100)
    return predicate()


@pytest.fixture
def events(monkeypatch):
    """Every protocol event the client receives, in order (the client's own view of the page)."""
    from invisible_core.juggler.connection import EventListeners

    seen = []
    dispatch = EventListeners.dispatch_event

    def record(self, method, params, session):
        seen.append({"method": method, "params": params})
        return dispatch(self, method, params, session)

    monkeypatch.setattr(EventListeners, "dispatch_event", record)
    return seen


def frame_with_origin(page, origin):
    for frame in page.frames:
        if frame.url.startswith(origin):
            return frame
    return None


# ── 1, 2: the bench itself ─────────────────────────────────────────────────────

@pytest.mark.e2e
def test_cross_site_iframe_gets_its_own_process(page, cross_site_loop, processes_of):
    """Green today: it says the bench separates sites. A frame of b.test in a page of a.test has a process of its own.

    The processes are asked for by the name of their site, never counted between two reads (tests/_processes.py): the
    page of a.test has exactly one, nobody has b.test; once the top has loaded, b.test has one, and a.test still has
    one (the a.test leaf inside the b.test frame is in the top's process). The pid of a.test is not compared across
    the navigation: a top-level navigation may land in another process of the same site (`mReplaceBrowsingContext`,
    dom/ipc/ProcessIsolation.cpp, see the control below)."""
    page.goto(cross_site_loop["plain"])
    here = processes_of(SITE_A)
    assert len(here) == 1, "the page of a.test must have one process of its site: %s" % sorted(here)
    assert not processes_of(SITE_B), "a process for b.test before any page of it"
    page.goto(cross_site_loop["top"], wait_until="load")
    assert wait_for(page, lambda: any(r["path"] == "/report/loaded" and r["host"] == "a.test" and
                                r["query"]["path"] == ["/leaf"] for r in cross_site_loop["reports"]))
    framed = processes_of(SITE_B)
    assert len(framed) >= 1, "no process for the site of the frame (b.test)"
    tops = processes_of(SITE_A)
    assert len(tops) == 1, "the processes of a.test must still be one: %s" % sorted(tops)


@pytest.mark.e2e
def test_same_site_other_port_stays_in_process(page, cross_site_loop, processes_of):
    """Green today, the control: a frame of the page's own site gets no process, and none for another site.

    The processes of a.test are asked for by name before and after the frame is added: one pid, the same pid. Nothing
    else is looked at: the browser starts processes of its own (the pool refill, a process for a Mozilla site started
    by the New Tab page, `webIsolated=https://mozgcp.net`, there in every run and under load born after the first
    read), and counting every process between two reads took them for the frame's (red in 14 of 30 runs). The frame
    has run in its process when it reports, and that process got its name before any document loaded in it, so no
    waiting for quiet is needed. The frame is in the page's own origin (`a.test/leaf` in `a.test/plain`).

    The frame is put in the page that is already shown, not reached by a navigation of the top. A top-level
    navigation whose old document may enter the back-forward cache replaces the browsing context
    (`mReplaceBrowsingContext`, dom/ipc/ProcessIsolation.cpp), and the new one may land in another process of
    the same site (`dom.ipc.processCount.webIsolated` is 4). That is the top's process, not the frame's; a frame of
    the page's site stays in the page's process."""
    page.goto(cross_site_loop["plain"])
    before = processes_of(SITE_A)
    assert len(before) == 1, "the page of a.test must have one process of its site: %s" % sorted(before)
    page.evaluate("(u) => { const f = document.createElement('iframe'); f.id = 's'; f.src = u;"
                  " document.body.appendChild(f); }", cross_site_loop["leaf"])
    assert wait_for(page, lambda: any(r["path"] == "/report/loaded" and r["query"]["path"] == ["/leaf"]
                                      for r in cross_site_loop["reports"]))
    after = processes_of(SITE_A)
    assert after == before, "a same-site frame changed the processes of a.test: %s -> %s" % (sorted(before), sorted(after))
    assert not processes_of(SITE_B), "a process for b.test, which no page here belongs to"


# ── 3 .. 10: what the product does not do yet ──────────────────────────────────

@pytest.mark.e2e
def test_frame_list_has_real_urls(page, cross_site_loop, engine_at_least):
    """Red until step 3: the frame of another process is listed with an empty url (a placeholder)."""
    engine_at_least("firefox-62")
    page.goto(cross_site_loop["top"], wait_until="load")
    wait_for(page, lambda: len(page.frames) >= 3)
    urls = sorted(frame.url for frame in page.frames)
    assert urls == sorted([cross_site_loop["top"], cross_site_loop["mid"], cross_site_loop["leaf"]])


@pytest.mark.e2e
def test_frame_evaluate_in_oop_iframe(page, cross_site_loop, engine_at_least):
    """Red until steps 2a + 1a + 1b: no execution context exists for a frame of another process."""
    engine_at_least("firefox-62")
    page.goto(cross_site_loop["top"], wait_until="load")
    wait_for(page, lambda: len(page.frames) >= 2)
    assert len(page.frames) >= 2
    mid = page.frames[1]
    assert mid.evaluate("location.origin") == cross_site_loop["origin_mid"]


@pytest.mark.e2e
def test_nested_a_b_a_parent_chain(page, cross_site_loop, engine_at_least):
    """Red until steps 2a + 1b: a placeholder has no parent chain."""
    engine_at_least("firefox-62")
    page.goto(cross_site_loop["top"], wait_until="load")
    wait_for(page, lambda: len(page.frames) >= 3)
    top = page.main_frame
    mid = next((f for f in page.frames if f.url == cross_site_loop["mid"]), None)
    leaf = next((f for f in page.frames if f.url == cross_site_loop["leaf"]), None)
    assert mid is not None and leaf is not None, [f.url for f in page.frames]
    assert leaf.parent_frame == mid
    assert mid.parent_frame == top


@pytest.mark.e2e
def test_content_frame_resolves(page, cross_site_loop, engine_at_least):
    """Red until step 4: the element of an iframe whose document is in another process has no frame."""
    engine_at_least("firefox-62")
    page.goto(cross_site_loop["top"], wait_until="load")
    owner = page.query_selector("#b")
    try:
        frame = owner.content_frame()
    finally:
        owner.dispose()
    assert frame is not None
    assert frame.url == cross_site_loop["mid"]


@pytest.mark.e2e
def test_click_in_oop_iframe_by_selector(page, cross_site_loop, engine_at_least):
    """Red until steps 5 + 6: a trusted click reaches the leaf, two frames down, in the process of the top."""
    engine_at_least("firefox-62")
    page.goto(cross_site_loop["top"], wait_until="load")
    page.frame_locator("#b").frame_locator("#a").locator("#ok").click()
    assert wait_for(page, lambda: any(r["path"] == "/report/clicked" and r["query"]["isTrusted"] == ["true"]
                                for r in cross_site_loop["reports"]))


@pytest.mark.e2e
def test_init_script_reaches_oop_frame_first(page, cross_site_loop, engine_at_least):
    """Red until step 1a: an init script runs in the frame of another process before the page's own scripts."""
    engine_at_least("firefox-62")
    page.add_init_script("(window.__o = window.__o || []).push('init')")
    page.goto(cross_site_loop["top"], wait_until="load")
    assert wait_for(page, lambda: len([r for r in cross_site_loop["reports"] if r["path"] == "/report/loaded"]) >= 3)
    orders = {r["query"]["path"][0]: json.loads(r["query"]["order"][0])
              for r in cross_site_loop["reports"] if r["path"] == "/report/loaded"}
    assert orders == {"/top": ["init", "page"], "/mid": ["init", "page"], "/leaf": ["init", "page"]}


@pytest.mark.e2e
def test_named_world_declared_after_oop_iframe(page, cross_site_loop, events, engine_at_least):
    """Red until steps 1a + 2b: the utility world the client declares exists in every frame, the other
    process's included (today the declaration to a frame without a docShell is lost without a word)."""
    engine_at_least("firefox-62")
    from invisible_core.juggler.injected import UTILITY_WORLD

    page.goto(cross_site_loop["top"], wait_until="load")
    def contexts():
        created = [e["params"] for e in events if e["method"] == "Runtime.executionContextCreated"]
        default = {c["auxData"]["frameId"] for c in created if not c["auxData"].get("name")}
        utility = {c["auxData"]["frameId"] for c in created if c["auxData"].get("name") == UTILITY_WORLD}
        return default, utility

    # until every frame has both contexts (a condition, not 1 s: the contexts of a loaded machine come later); if they
    # never do, the assertions below say which are missing
    wait_for(page, lambda: len(page.frames) >= 3 and len(contexts()[0]) >= 3 and contexts()[0] <= contexts()[1])
    default, utility = contexts()
    assert len(default) >= 3, "frames with a default context: %d" % len(default)
    assert default <= utility, "frames without a utility context: %d" % len(default - utility)
    # The contexts above can be those of the frame's first about:blank, which no one ever destroys: what
    # counts is a read of the frame's CURRENT document through them.
    mid = next((f for f in page.frames if f.url == cross_site_loop["mid"]), None)
    assert mid is not None, [f.url for f in page.frames]
    assert mid.locator("#a").count() == 1


@pytest.mark.e2e
def test_console_from_oop_frame_reaches_client(page, cross_site_loop, engine_at_least):
    """Red until step 1a: a console message of a frame of another process arrives."""
    engine_at_least("firefox-62")
    messages = []
    page.on("console", lambda message: messages.append(message.text))
    page.goto(cross_site_loop["top"], wait_until="load")
    assert wait_for(page, lambda: any("/mid on b.test" in text for text in messages)), messages


# ── what step 1 adds to the bench ──────────────────────────────────────────────

@pytest.mark.e2e
def test_a_context_of_the_top_survives_an_oop_frame_coming_and_going(page, cross_site_loop):
    """A guard, green on every engine: the `cleared` of one process must not take the contexts of another with it.
    A handle held on the top is read after a frame of another process has come and gone."""
    page.goto(cross_site_loop["plain"], wait_until="load")
    body = page.evaluate_handle("document.body")
    page.evaluate("""url => new Promise(resolve => {
        const f = document.createElement('iframe'); f.id = 'x'; f.src = url; f.onload = resolve; document.body.appendChild(f);
    })""", cross_site_loop["mid"])
    wait_for(page, lambda: len(page.frames) >= 2)
    assert body.evaluate("b => b.tagName") == "BODY"
    page.evaluate("document.getElementById('x').remove()")
    assert body.evaluate("b => b.tagName") == "BODY"


@pytest.mark.e2e
def test_oop_frames_are_listed_again_after_the_top_comes_back_from_the_cache(page, cross_site_loop):
    """Red until FrameLifecycle announces again the frames below a document restored from the back-forward cache:
    the content process no longer announces a frame of another process (step 1b), and the client forgets the
    frames below a frame when a document commits in it."""
    page.goto(cross_site_loop["top"], wait_until="load")
    assert wait_for(page, lambda: len(page.frames) >= 3)
    page.goto(cross_site_loop["plain"], wait_until="load")
    page.go_back(wait_until="load")
    assert wait_for(page, lambda: len(page.frames) >= 3), [f.url for f in page.frames]


@pytest.mark.e2e
def test_oop_frame_has_its_url_and_answers_after_the_top_comes_back_from_the_cache(page, cross_site_loop, engine_at_least):
    """Red until steps 2b + 3: the restored frames come back with their url (the parent's registry of navigations)
    and with their execution contexts (announced again by the mux)."""
    engine_at_least("firefox-62")
    page.goto(cross_site_loop["top"], wait_until="load")
    assert wait_for(page, lambda: len(page.frames) >= 3)
    page.goto(cross_site_loop["plain"], wait_until="load")
    page.go_back(wait_until="load")
    assert wait_for(page, lambda: any(f.url == cross_site_loop["mid"] for f in page.frames))
    mid = next(f for f in page.frames if f.url == cross_site_loop["mid"])
    assert mid.evaluate("1") == 1


@pytest.mark.e2e
def test_removed_oop_frame_leaves_the_frame_list_and_the_page_answers(page, cross_site_loop, engine_at_least):
    """Red until PageHandler listens to the FrameLifecycle through helper.on: its own emitter calls a listener with
    the event name first, so `{frameId}` was read from a string and the frame was never detached. The frame of
    another process that is removed from the DOM must leave `page.frames`, and the commands that go to every
    process (init scripts) must not wait for the one that is gone."""
    engine_at_least("firefox-62")
    page.goto(cross_site_loop["top"], wait_until="load")
    assert wait_for(page, lambda: len(page.frames) >= 3)
    page.evaluate("document.getElementById('b').remove()")
    assert wait_for(page, lambda: len(page.frames) == 1), [f.url for f in page.frames]
    page.add_init_script("window.__after = 1")
    page.goto(cross_site_loop["plain"], wait_until="load")
    assert page.evaluate("window.__after") == 1


@pytest.mark.e2e
def test_content_frame_of_an_iframe_nested_too_deep_is_none(page, cross_site_loop):
    """Red until step 8: past the depth Firefox allows (10) an <iframe> has a browsing context that loads
    nothing and `element.browsingContext` does not apply the depth check, so the element named a frame with no
    document. `contentWindow` is null there, and the client expects no content frame."""
    page.goto(cross_site_loop["deep"], wait_until="load")
    assert wait_for(page, lambda: len(page.frames) >= 10)

    def last_owner_names_no_frame():
        try:
            owner = page.frames[-1].frame_element()
        except Exception:      # the frame is not there yet (or no longer): look again; the assertion below is not wrapped
            return False
        try:
            return owner.content_frame() is None
        finally:
            owner.dispose()

    # until the deepest frame the client lists is the one past the depth (a condition, not 1.5 s): while the chain is
    # still being announced the last frame is a shallower one, whose element does name a frame
    wait_for(page, last_owner_names_no_frame)
    owner = page.frames[-1].frame_element()
    try:
        assert owner.content_frame() is None
    finally:
        owner.dispose()


@pytest.fixture
def protocol_events(monkeypatch):
    """Every protocol event the client receives, as `(method, params)` (the evidence of a go_back reads it)."""
    return record_protocol_events(monkeypatch)


def _leave_the_top_and_come_back(page, loop, leave_on, protocol_events=None):
    """Show the page with the frame of another site, leave it, go back, and wait for the frame's persisted pageshow.

    With `protocol_events` (the fixture), a red writes down first (stdout, and the assertion message) what the top says after
    go_back, the protocol events since go_back (a restore is announced with a `nav-bfcache-` navigation id), every `pageshow`
    the server heard and the frames the client lists, so that "the engine announced a restore and the frame did not see it"
    and "Firefox built the top again" can be told apart.

    `leave_on` is the condition the sequence waits for before it leaves the page:
      "finished"  the request that the frame's pageshow sent is over (`window.__sent` of the frame settled). The frame's load
                  group is empty, so Firefox may put the page in the back-forward cache. This is the sequence of the test.
      "recorded"  the server has recorded the report. The response is still on its way, the fetch is still in the frame's load
                  group, and Firefox refuses the cache for a page left like that (BFCacheStatus::REQUEST,
                  CanonicalBrowsingContext::AllowedInBFCache): both reports then come with persisted=false. Stock Firefox does
                  the same; the product never promised the cache for a page left with a request in flight. This was the old
                  sequence of the test, and with a server that is slow to answer it never passes."""
    assert leave_on in ("finished", "recorded")
    page.goto(loop["top_shown"], wait_until="load")
    assert wait_for(page, lambda: any(r["path"] == "/report/pageshow" for r in loop["reports"]))
    if leave_on == "finished":
        # the frame of b.test has sent its report (the server recorded it, so `__sent` is set); wait until that request is over
        assert wait_for(page, lambda: any("/shown" in f.url for f in page.frames))
        shown = next(f for f in page.frames if "/shown" in f.url)
        assert shown.evaluate("window.__sent.then(() => 1)") == 1
    page.goto(loop["plain"], wait_until="load")
    back = len(protocol_events) if protocol_events is not None else 0
    page.go_back(wait_until="load")
    shown_again = wait_for(page, lambda: any(r["path"] == "/report/pageshow" and r["query"]["persisted"] == ["true"] and
                                             r["query"]["top"] == ["false"] for r in loop["reports"]))
    evidence = _evidence_after_go_back(page, protocol_events, back, loop["reports"], shown_again) if protocol_events is not None else ""
    assert shown_again, "%s\n%s" % (loop["reports"], evidence)


def _evidence_after_go_back(page, protocol_events, back, reports, shown_again):
    """Write the evidence down (always, before the assertion) and return its text. The top of this page records no `__shown` (it is the
    frame that reports), so the reading is `None` there: the events, the type of the navigation entry, the reports and the frames say the rest."""
    try:
        evidence = read_after_go_back(page, protocol_events, back)
    except Exception as problem:     # the page may be gone or changing: that is what is being recorded
        evidence = Evidence(shown="unreadable: %s: %s" % (type(problem).__name__, problem), navigation_type=None, ready_state=None,
                            events=summarize_events(protocol_events, back))
    try:
        urls = [f.url for f in page.frames]
    except Exception as problem:
        urls = ["unreadable: %s: %s" % (type(problem).__name__, problem)]
    return write_evidence(evidence, "frame pageshow persisted seen" if shown_again else "frame pageshow persisted NOT seen",
                          frame_evidence_lines(reports, urls))


@pytest.mark.e2e
def test_oop_frame_comes_out_of_the_back_forward_cache_with_the_top(page, cross_site_loop, protocol_events):
    """What the engine does, not the product: the document of a frame in another process is shown again, persisted,
    when the top comes back from the cache (step 8.3 relies on it). The top is left when the request of the frame's
    pageshow report is over, not when the server has recorded it (`_leave_the_top_and_come_back`). A red writes down what happened
    after go_back before it asserts (`_evidence_after_go_back`)."""
    _leave_the_top_and_come_back(page, cross_site_loop, "finished", protocol_events)


@pytest.mark.e2e
def test_oop_frame_comes_out_of_the_back_forward_cache_when_the_report_is_slow(page, cross_site_loop):
    """The same sequence with a server that keeps the first pageshow report's response for 2 s after it recorded it.

    The case of the old sequence: it left the top as soon as the server had recorded the report (`leave_on="recorded"`),
    while the fetch was still in the frame's load group, and the page was not cached (both reports persisted=false).
    That sequence with this knob is the RED case of this test: it cannot be run on this PC, it runs on GitHub, and
    the candidate runs this test with `leave_on="finished"`, which waits for the request to be over and is green."""
    cross_site_loop["hold"]["pageshow_s"] = 2.0
    _leave_the_top_and_come_back(page, cross_site_loop, "finished")


@pytest.mark.e2e
def test_the_frames_have_their_urls_when_goto_returns(browser, cross_site_loop, engine_at_least):
    """Red until the load of a frame waits for the commit of the frames below it: the embedder's process says `load` of the
    top while the commit of the iframe of another site waits for the name of its <iframe> (asked of that same process), and
    the frames read right after `goto` had an empty url 3 times in 20 (at 50 runs the chance of seeing it is 1 - 0.85^50). Nothing here waits: the frames are read at once."""
    engine_at_least("firefox-62")
    empty = []
    for i in range(50):
        page = browser.new_context().new_page()
        page.goto(cross_site_loop["one_iframe"] + "?i=%d" % i, wait_until="load")
        urls = [frame.url for frame in page.frames]
        if "" in urls or len(urls) < 2:
            empty.append((i, urls))
        page.context.close()
    assert not empty, "frames with no url right after goto, in %d of 50 runs: %s" % (len(empty), empty[:3])
