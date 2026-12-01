"""A page function that the client's call reaches sees only the page's own frames: no eval code, no debugger code, no function of the client.

A page can read `new Error().stack` and `fn.caller` inside any function of its own. When the client runs `page.evaluate("() => probe()")` the page function is called by
a function the automation compiled, and a page that looks sees it: an `eval code` / `debugger eval code` line below its own frame and a `probe.caller` that is the
client's function. Retail Firefox, where the page is called by an extension content script or by the browser itself, shows page frames only and `caller` is null
(a function called from native code or from privileged code has no content caller).

Five cases, each says what it saw in its message:
1. `page.evaluate("() => probe()")`: every line of the stack names the page's script (`name@URL:line:col`), the first one is `probe`, and `probe.caller` is null;
2. `page.evaluate("() => a()")` with `a` calling `b` calling `probe`: exactly three lines, `probe`, `b`, `a`, in this order, and nothing else (`probe.caller` is the page's own `b`);
3. `page.evaluate("() => { setTimeout(probe2, 0) }")`: the stack of the timer callback is read later from `window.__timer`: one page frame, `probe2`, and a null caller;
4. a click listener of the page records its stack and `arguments.callee.caller`, the client does `page.click('#btn')`: the listener is the only frame and the caller is null;
5. `page.evaluate("() => { throw new Error('x') }")` still raises in the client, with the message.

WHAT STOCK GIVES, and how it is derived (nothing was measured here: no browser runs on this machine). In Firefox the stack of an `Error` is the chain of JS frames of the
current JS stack that the reader may see, and `Function.prototype.caller` is the JS function below on that same stack, null when the one below is native or privileged.
A timer callback (case 3) and an event listener of a trusted event (case 4) are called by the event loop and by the event dispatch, which are native: the listener or the
callback is the BOTTOM of the JS stack, so one line and a null caller. Playwright's own click on stock Firefox is a protocol `Input.dispatchMouseEvent`, which reaches the
page as a native event and runs no function of the page's world, so the listener is alone. A page function called by the client's `evaluate` (cases 1 and 2) is the bottom of
the page's chain when the call comes from privileged code: stock's evaluate runs the function in the page's world through the browser's own call, so `probe` is the bottom of
the stack in case 1 and `a` in case 2. The two readings that differ from these are exactly what the cases catch: an extra line that is not the script of the page, or a caller.
"""
from __future__ import annotations

import re
import threading
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace

import pytest

from _servers import LocalServer
from _waits import wait_until

pytestmark = pytest.mark.e2e

#: Far beyond what a healthy run needs; it is the only clock the verdict depends on.
DEADLINE = 30.0

PAGE = b"""<!doctype html><title>frames</title><button id="btn">go</button><script src="/page.js"></script>"""

SCRIPT = b"""function probe() {
  return {stack: new Error().stack,
          caller: probe.caller === null ? null : typeof probe.caller,
          callerSrc: probe.caller ? String(probe.caller).slice(0, 80) : null};
}
function a() { return b(); }
function b() { return probe(); }
function probe2() {
  window.__timer = {stack: new Error().stack, caller: probe2.caller === null ? null : typeof probe2.caller};
}
document.getElementById('btn').addEventListener('click', function listener() {
  var caller = arguments.callee.caller;
  window.__click = {stack: new Error().stack, caller: caller === null ? null : typeof caller};
});
"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body, kind = (SCRIPT, "application/javascript") if self.path == "/page.js" else (PAGE, "text/html; charset=utf-8")
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def site():
    srv = LocalServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield SimpleNamespace(url="http://127.0.0.1:%d/" % srv.server_address[1])
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture(scope="module")
def invisible(firefox_binary):
    from invisible_playwright import InvisiblePlaywright

    with InvisiblePlaywright(seed=4275, binary_path=firefox_binary, headless=True) as b:
        yield b


@pytest.fixture
def page(invisible, site):
    context = invisible.new_context()
    page = context.new_page()
    page.goto(site.url, wait_until="load")
    try:
        yield page
    finally:
        context.close()


def _frames(stack):
    return [line for line in stack.splitlines() if line.strip()]


def _names(stack, site):
    """The function names of a stack whose every line is `name@<script of the page>:line:col`; a line that is anything else comes back as itself, so the assertion shows it."""
    pattern = re.compile(r"([^@\s]*)@" + re.escape(site.url + "page.js") + r":\d+:\d+")
    names = []
    for line in _frames(stack):
        found = pattern.fullmatch(line)
        names.append(found.group(1) if found else "NOT A FRAME OF THE PAGE'S SCRIPT: %r" % line)
    return names


def test_a_function_called_by_evaluate_sees_only_its_own_frame_and_no_caller(page, site):
    seen = page.evaluate("() => probe()")
    assert _names(seen["stack"], site) == ["probe"], "the page's function called by evaluate saw this stack: %r" % seen["stack"]
    assert seen["caller"] is None, "the page's function called by evaluate saw a caller of type %r: %r" % (seen["caller"], seen["callerSrc"])


def test_a_chain_of_page_functions_called_by_evaluate_shows_exactly_the_three_page_frames(page, site):
    seen = page.evaluate("() => a()")
    assert _names(seen["stack"], site) == ["probe", "b", "a"], "the chain a, b, probe called by evaluate saw this stack: %r" % seen["stack"]
    assert seen["caller"] == "function" and (seen["callerSrc"] or "").startswith("function b"), (
        "probe.caller in the chain was %r, %r (expected the page's own b)" % (seen["caller"], seen["callerSrc"]))


def test_a_timer_callback_the_client_started_has_only_its_own_frame_and_no_caller(page, site):
    page.evaluate("() => { setTimeout(probe2, 0); }")
    # The client is a sync one: events are delivered while it calls the browser, so the wait is a call.
    seen = {}

    def read():
        seen["timer"] = page.evaluate("() => window.__timer || null")
        return seen["timer"]

    assert wait_until(read, DEADLINE, lambda: page.wait_for_timeout(50)), "the timer callback of the page never ran (after %.0f s)" % DEADLINE
    timer = seen["timer"]
    assert _names(timer["stack"], site) == ["probe2"], "the timer callback saw this stack: %r" % timer["stack"]
    assert timer["caller"] is None, "the timer callback saw a caller of type %r" % timer["caller"]


def test_a_click_listener_of_the_page_has_only_its_own_frame_and_no_caller_when_the_client_clicks(page, site):
    page.click("#btn")
    seen = {}

    def read():
        seen["click"] = page.evaluate("() => window.__click || null")
        return seen["click"]

    assert wait_until(read, DEADLINE, lambda: page.wait_for_timeout(50)), "the click listener of the page never ran (after %.0f s)" % DEADLINE
    click = seen["click"]
    assert _names(click["stack"], site) == ["listener"], "the click listener saw this stack: %r" % click["stack"]
    assert click["caller"] is None, "the click listener saw a caller of type %r" % click["caller"]


def test_an_error_thrown_by_an_evaluate_still_reaches_the_client_with_its_message(page):
    from invisible_playwright.sync_api import Error

    with pytest.raises(Error) as raised:
        page.evaluate("() => { throw new Error('x') }")
    assert "x" in str(raised.value), "the client raised %r for a thrown Error('x'): the message is lost" % str(raised.value)
