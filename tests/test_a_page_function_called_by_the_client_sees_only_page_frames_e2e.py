"""A page function that the client's call reaches sees only the page's own frames: no eval code, no debugger code, no function of the client.

A page can read `new Error().stack` and `fn.caller` inside any function of its own. When the client runs `page.evaluate("() => probe()")` the page function is called by
a function the automation compiled, and a page that looks sees it: an `eval code` / `debugger eval code` line below its own frame and a `probe.caller` that is the
client's function. Retail Firefox, where the page is called by an extension content script or by the browser itself, shows page frames only and `caller` is null
(a function called from native code or from privileged code has no content caller).

Six cases, each says what it saw in its message:
1. `page.evaluate("() => probe()")`: every line of the stack names the page's script (`name@URL:line:col`), the first one is `probe`, and `probe.caller` is null;
2. `page.evaluate("() => a()")` with `a` calling `b` calling `probe`: exactly three lines, `probe`, `b`, `a`, in this order, and nothing else (`probe.caller` is the page's own `b`);
3. `page.evaluate("() => { setTimeout(probe2, 0) }")`: the stack of the timer callback is read later from `window.__timer`: one page frame, `probe2`, and a null caller;
4. a click listener of the page records its stack and `arguments.callee.caller`, the client does `page.click('#btn')`: the listener is the only frame and the caller is null;
5. `page.evaluate("() => { throw new Error('x') }")` still raises in the client, with the message;
6. the atoms (`Page.elementAtom`, `isElementDisplayed` and `getVisibleText`, sent raw: no client call reaches them) run in the engine's own sandbox over Xrays: the page wrapped
   `getClientRects`, `getBoundingClientRect`, `checkVisibility`, `getComputedStyle`, the `innerText` and `textContent` getters, and each wrapper was either never called (the
   expectation, through Xrays) or, if called, saw only page frames and a null caller.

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

#: The page of the atoms: a visible element and a hidden one, and a script that wraps what the atoms (Marionette's `isElementDisplayed` and `getVisibleText`) could read
#: of the page's elements: the methods `getClientRects`, `getBoundingClientRect`, `checkVisibility` of Element, `getComputedStyle` of the window, and the getters
#: `innerText` of HTMLElement and `textContent` of Node. Each wrapper counts the call and records `new Error().stack` and the type of its own `caller`; the page calls
#: each one once itself at load (the control: a count of 1 proves the wrapper runs when something calls it).
ATOMS_PAGE = b"""<!doctype html><title>atoms</title><p id="shown">hello visible world</p><p id="none" style="display:none">secret</p><script src="/atoms.js"></script>"""

ATOMS_SCRIPT = b"""window.__calls = {}; window.__seen = {}; window.__wrapped = [];
function record(key, stack, caller) {
  window.__calls[key] = (window.__calls[key] || 0) + 1;
  (window.__seen[key] = window.__seen[key] || []).push({stack: stack, caller: caller});
}
function wrapMethod(owner, name) {
  if (typeof owner[name] !== 'function') return;
  var orig = owner[name];
  var w = function w() { record(name, new Error().stack, w.caller === null ? null : typeof w.caller); return orig.apply(this, arguments); };
  Object.defineProperty(owner, name, {value: w, writable: true, configurable: true});
  window.__wrapped.push(name);
}
function wrapGetter(owner, name) {
  var d = Object.getOwnPropertyDescriptor(owner, name);
  if (!d || !d.get) return;
  var g = function g() { record(name, new Error().stack, g.caller === null ? null : typeof g.caller); return d.get.call(this); };
  Object.defineProperty(owner, name, {get: g, set: d.set, configurable: true});
  window.__wrapped.push(name);
}
wrapMethod(Element.prototype, 'getClientRects');
wrapMethod(Element.prototype, 'getBoundingClientRect');
wrapMethod(Element.prototype, 'checkVisibility');
wrapMethod(window, 'getComputedStyle');
wrapGetter(HTMLElement.prototype, 'innerText');
wrapGetter(Node.prototype, 'textContent');
window.__reset = function () { window.__calls = {}; window.__seen = {}; };
var el = document.getElementById('shown');
el.getClientRects(); el.getBoundingClientRect(); if (el.checkVisibility) el.checkVisibility();
getComputedStyle(el); void el.innerText; void el.textContent;
"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body, kind = {
            "/page.js": (SCRIPT, "application/javascript"),
            "/atoms": (ATOMS_PAGE, "text/html; charset=utf-8"),
            "/atoms.js": (ATOMS_SCRIPT, "application/javascript"),
        }.get(self.path, (PAGE, "text/html; charset=utf-8"))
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


def _raw_atom(page, handle, atom):
    """What `Page.elementAtom` answers for the element of `handle`, sent on the in-process connection of the page's session as tests/test_page_element_atoms_run_in_a_sandbox_e2e.py does."""
    impl = handle._impl_obj
    server = impl._connection._transport._server
    element = server.object(impl._guid)
    injected = server.object(page._impl_obj._guid).injected
    return injected.c.send(
        "Page.elementAtom",
        {"frameId": element.frame.frame_id, "objectId": element.object_id, "atom": atom},
        session=injected.session, timeout=None)["result"]


def test_the_atoms_call_nothing_of_the_page_or_are_seen_with_page_frames_only(invisible, site):
    context = invisible.new_context()
    try:
        page = context.new_page()
        page.goto(site.url + "atoms", wait_until="load")
        handles = [page.query_selector("#shown"), page.query_selector("#none")]
        control = page.evaluate("() => ({calls: {...window.__calls}, wrapped: window.__wrapped})")
        wrong = {key: control["calls"].get(key) for key in control["wrapped"] if control["calls"].get(key) != 1}
        assert control["wrapped"] and not wrong, "the page's own call of each wrapper did not count 1 (the wrappers do not work as the test needs): %r of %r" % (wrong, control["wrapped"])
        page.evaluate("() => window.__reset()")

        for handle in handles:
            for atom in ("isElementDisplayed", "getVisibleText"):
                _raw_atom(page, handle, atom)
        after = page.evaluate("() => ({calls: window.__calls, seen: window.__seen})")
    finally:
        context.close()

    pattern = re.compile(r"[^@\s]*@" + re.escape(site.url + "atoms.js") + r":\d+:\d+")
    bad = []
    for key, entries in after["seen"].items():
        for entry in entries:
            lines = _frames(entry["stack"])
            if not lines or not all(pattern.fullmatch(line) for line in lines) or entry["caller"] is not None:
                bad.append("%s: stack %r, caller %r" % (key, entry["stack"], entry["caller"]))
    assert not bad, "the atoms called %r of the page's wrappers (call counts), and these calls saw more than page frames or a caller: %s" % (after["calls"], "; ".join(bad))
