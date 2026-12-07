"""A page function that the client's call reaches sees only the page's own frames: no eval code, no debugger code, no function of the client.

A page can read `new Error().stack` and `fn.caller` inside any function of its own. When the client runs `page.evaluate("() => probe()")` the page function is called by
a function the automation compiled, and a page that looks sees it: an `eval code` / `debugger eval code` line below its own frame and a `probe.caller` that is the
client's function. Retail Firefox, where the page is called by an extension content script or by the browser itself, shows page frames only and `caller` is null
(a function called from native code or from privileged code has no content caller).

Ten cases, each says what it saw in its message:
1. `page.evaluate("() => probe()")`: every line of the stack names the page's script (`name@URL:line:col`), the first one is `probe`, and `probe.caller` is null;
2. `page.evaluate("() => a()")` with `a` calling `b` calling `probe`: exactly three lines, `probe`, `b`, `a`, in this order, and nothing else (`probe.caller` is the page's own `b`);
3. `page.evaluate("() => { setTimeout(probe2, 0) }")`: the stack of the timer callback is read later from `window.__timer`: one page frame, `probe2`, and a null caller;
4. a click listener of the page records its stack and `arguments.callee.caller`, the client does `page.click('#btn')`: the listener is the only frame and the caller is null;
5. `page.evaluate("() => { throw new Error('x') }")` still raises in the client, with the message;
6. the atoms (`Page.elementAtom`, `isElementDisplayed` and `getVisibleText`, sent raw: no client call reaches them) run in the engine's own sandbox over Xrays: the page wrapped
   `getClientRects`, `getBoundingClientRect`, `checkVisibility`, `getComputedStyle`, the `innerText` and `textContent` getters, and each wrapper was either never called (the
   expectation, through Xrays) or, if called, saw only page frames and a null caller;
7. a `securitypolicyviolation` the client's evaluate causes (an image under `img-src 'none'`) reports a `sourceFile` that is not a location of the client's world;
8. an uncaught error thrown by a listener the client's evaluate registered, triggered by the page itself (its own listener, run when the test clicks a trigger button): the listener ran exactly once (a marker it
   sets on the page's DOM) and `window.onerror` was never called for it, as Mozilla does not report an exception of a sandbox-world listener to the page's window (see below);
9. the same as 8 with `throw 5` (not an Error);
10. `import()` called by the client's evaluate asks the server for the module like the page's own `import()` of an inline script does: the same path base and the same Referer, none of them a
   location of the client's world (the server records the path and the Referer of every request of the module).
Cases 7 to 10 each have a control that the page makes itself (a violation, a throwing listener), which must name the page's own script: it proves the page's record works.
What stock gives for 7 and 10 is not known from a measurement (no browser runs here): the expectation asserted is the one that holds on any engine that hides its world, "not a
location of the world", and the message says what was seen, so a first run shows the stock value.

WHAT MOZILLA DOES FOR 8 AND 9, from its code (unchanged from the Firefox 159 tag): the error of a listener whose function lives in a sandbox (the world of the client's evaluate) is never dispatched to
the page's `window.onerror`. `CallSetup::~CallSetup` (dom/bindings/CallbackObject.cpp:439-443) reports the pending exception on the context; `AutoJSAPI::ReportException`
(dom/script/ScriptSettings.cpp:521-541) takes `inner = xpc::WindowOrNull(errorGlobal)`, which is null for a sandbox global, and its own comment says a window found only through `SandboxWindowOrNull` serves
the `innerWindowID` alone ("we don't want to dispatch exceptions caused by the content script to the webpage"); `DispatchScriptErrorEvent` runs only `if (inner ...)`. The global of the call is the sandbox's,
not the window (`CallSetup::GetActiveGlobalObjectForCall`, dom/bindings/CallbackObject.cpp:195-214). So the cases assert what Mozilla does: the listener ran once and onerror was not called, with the page's
own throwing listener as the control that onerror is alive (and, once more after the marker, as the barrier: the report of the evaluate's listener is made in the same task as its marker, so it would be in
the list before the barrier's). Our dump of candidate 46941424205 (evidence sandbox-listener-onerror): the marked listener ran count=1, heard=False after 30 s; the page's control heard.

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

#: Case 7: a page under `img-src 'none'` that records every `securitypolicyviolation` (file, line, column, what was blocked); the page causes one itself at load (the control).
CSP_PAGE = b"""<!doctype html><title>csp</title><body><script src="/csp.js"></script>"""
CSP_SCRIPT = b"""window.__violations = [];
document.addEventListener('securitypolicyviolation', function (e) {
  window.__violations.push({file: e.sourceFile, line: e.lineNumber, column: e.columnNumber, blocked: e.blockedURI});
});
var img = document.createElement('img'); img.src = '/by-the-page.png'; document.body.appendChild(img);
"""

#: Cases 8 and 9: a page whose `window.onerror` records every call it gets (`__oes`); a listener of the page on #c (and #d) that counts itself in `__ctl` and throws (the control, then the barrier), a button #b for the client's listener, and
#: `fire`, which the page itself runs when the test clicks a trigger button (#go-b, #go-c, #go-d): the page's own listener of the trigger clicks the target.
OE_PAGE = b"""<!doctype html><title>oe</title><button id="b">b</button><button id="c">c</button><button id="d">d</button><button id="go-b">go-b</button><button id="go-c">go-c</button><button id="go-d">go-d</button><script src="/oe.js"></script>"""
OE_SCRIPT = b"""window.__oes = [];
window.__ctl = 0;
window.onerror = function (msg, file, line, col, err) { window.__oes.push({msg: String(msg), file: file, line: line, col: col, stack: err && err.stack}); };
document.getElementById('c').addEventListener('click', function () { window.__ctl++; throw new Error('page-made'); });
document.getElementById('d').addEventListener('click', function () { window.__ctl++; throw 5; });
function fire(id) { document.getElementById(id).click(); }
['b', 'c', 'd'].forEach(function (id) { document.getElementById('go-' + id).addEventListener('click', function () { fire(id); }); });
"""

#: What identifies the client's world in anything a page reads: the code of an evaluate, the debugger's code, the engine's own URLs.
WORLD_MARKERS = ("debugger eval", "eval code", "eval", "chrome://", "resource://", "moz-extension://", "juggler", "about:", "createElement('img')", "=>")


def _world_marks(text):
    return [m for m in WORLD_MARKERS if m in (text or "")]

#: Case 10: a page whose own inline script imports a module at load (the control); the server records the path and the Referer of every request of `/mod.js`.
#: The control is an INLINE classic script of the document: a dynamic import() takes its referrer and base from the script that runs it, so the inline one has the document's URL
#: as the evaluate's import has. `/imp.js` makes a second import (`from=file`), informational only: its referrer is the script file, and nothing is compared with it.
IMP_PAGE = b"""<!doctype html><title>imp</title><script>window.__imported = import('/mod.js?from=page').then(function (m) { return m.default; });</script><script src="/imp.js"></script>"""
IMP_SCRIPT = b"""window.__file = import('/mod.js?from=file').then(function (m) { return m.default; });"""
MOD_SCRIPT = b"export default 1;"


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/mod.js":
            self.server.requests.append((self.path, self.headers.get("Referer")))
        body, kind = {
            "/imp": (IMP_PAGE, "text/html; charset=utf-8"),
            "/imp.js": (IMP_SCRIPT, "application/javascript"),
            "/mod.js": (MOD_SCRIPT, "application/javascript"),
            "/csp": (CSP_PAGE, "text/html; charset=utf-8"),
            "/csp.js": (CSP_SCRIPT, "application/javascript"),
            "/oe": (OE_PAGE, "text/html; charset=utf-8"),
            "/oe.js": (OE_SCRIPT, "application/javascript"),
            "/page.js": (SCRIPT, "application/javascript"),
            "/atoms": (ATOMS_PAGE, "text/html; charset=utf-8"),
            "/atoms.js": (ATOMS_SCRIPT, "application/javascript"),
        }.get(path, (PAGE, "text/html; charset=utf-8"))
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if path == "/csp":
            self.send_header("Content-Security-Policy", "img-src 'none'")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def site():
    srv = LocalServer(("127.0.0.1", 0), _Handler)
    srv.requests = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield SimpleNamespace(url="http://127.0.0.1:%d/" % srv.server_address[1], requests=srv.requests)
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


def test_a_violation_the_clients_evaluate_causes_does_not_name_a_location_of_the_clients_world(invisible, site):
    context = invisible.new_context()
    try:
        page = context.new_page()
        page.goto(site.url + "csp", wait_until="load")

        def violations():
            return page.evaluate("() => window.__violations.slice()")

        def blocked(name):
            return [v for v in violations() if name in v["blocked"]]

        # Each violation is found by what it blocked, never by its place in the list: the browser's own load of /favicon.ico is reported to the
        # page too, from a privileged module (sourceFile "resource"), a few milliseconds from the page's own, in either order (retail Firefox 159.0
        # on Windows, ten launches: RetailCaptures notes/csp-favicon.md, run 47702941223; ours heard the favicon's first in run 47695697638).
        assert wait_until(lambda: blocked("by-the-page"), DEADLINE, lambda: page.wait_for_timeout(50)), (
            "the violation the page itself causes was never recorded (after %.0f s): %r" % (DEADLINE, violations()))
        control = blocked("by-the-page")[0]
        assert control["file"].endswith("/csp.js"), "the control (a violation caused by the page's own script) reported the file %r, not the page's script (every violation: %r)" % (
            control["file"], violations())
        page.evaluate("() => { const i = document.createElement('img'); i.src = '/by-evaluate.png'; document.body.appendChild(i); }")
        assert wait_until(lambda: blocked("by-evaluate"), DEADLINE, lambda: page.wait_for_timeout(50)), (
            "the violation the client's evaluate causes was never recorded (after %.0f s): %r" % (DEADLINE, violations()))
        every = violations()
    finally:
        context.close()
    ours = [v for v in every if "by-evaluate" in v["blocked"]]
    assert len(ours) == 1, "the client's evaluate caused %d violations, not one: %r" % (len(ours), every)
    seen = ours[0]
    others = [v for v in every if "by-evaluate" not in v["blocked"] and "by-the-page" not in v["blocked"]]
    assert all(v["blocked"].endswith("/favicon.ico") and v["file"] == "resource" for v in others), (
        "a violation that is neither the page's nor the evaluate's is not the browser's favicon load as retail reports it (blocked /favicon.ico, sourceFile resource): %r" % others)
    marks = _world_marks(seen["file"])
    assert not marks, "the violation caused by the client's evaluate reported sourceFile %r (line %r, column %r), which names the client's world (%r)" % (
        seen["file"], seen["line"], seen["column"], marks)


def _a_listener_of_the_clients_evaluate_runs_once_and_is_never_reported_to_onerror(invisible, site, control, listener):
    """Cases 8 and 9. `control` is the id of the page's own throwing button (c or d), `listener` the source of the client's listener (it throws).

    The order of events, none of them a duration: the control (the page's own listener throws, onerror hears it: the record is alive); the client's listener is registered and the page clicks it; the test
    waits for the MARKER the listener sets on the DOM (it ran); the report of its exception, if any, is made in the same task as the marker, so onerror's list is complete when the marker is read; the barrier
    (the page's own throwing listener once more, awaited by its counter) proves the record still works and that nothing came before it.
    """
    context = invisible.new_context()
    try:
        page = context.new_page()
        page.goto(site.url + "oe", wait_until="load")

        def state():
            return page.evaluate("() => ({ran: Number(document.getElementById('b').getAttribute('data-ran') || 0), ctl: window.__ctl, heard: window.__oes})")

        page.click("#go-" + control)
        assert wait_until(lambda: state()["ctl"] >= 1, DEADLINE, lambda: page.wait_for_timeout(50)), "the page's own throwing listener never ran (after %.0f s)" % DEADLINE
        heard = state()["heard"]
        assert len(heard) == 1 and str(heard[0]["file"]).endswith("/oe.js"), "the control (a listener made by the page) was not heard once with the page's script as file: %r" % (heard,)
        page.evaluate("() => { window.__oes = []; }")

        # the listener is made IN the evaluate and marks the page's DOM before it throws; the test clicks the trigger, and the PAGE (its own function `fire`, run by its own listener of the trigger) clicks the button
        page.evaluate("() => { const b = document.getElementById('b'); b.addEventListener('click', () => { b.setAttribute('data-ran', String(Number(b.getAttribute('data-ran') || 0) + 1)); %s }); }" % listener)
        page.click("#go-b")
        assert wait_until(lambda: state()["ran"] >= 1, DEADLINE, lambda: page.wait_for_timeout(50)), (
            "the listener the client's evaluate registered never ran: its marker is not on the page (after %.0f s)" % DEADLINE)
        at_marker = state()

        page.click("#go-" + control)
        assert wait_until(lambda: state()["ctl"] >= 2, DEADLINE, lambda: page.wait_for_timeout(50)), "the barrier (the page's own throwing listener, again) never ran (after %.0f s)" % DEADLINE
        final = state()
    finally:
        context.close()
    assert at_marker["heard"] == [], (
        "window.onerror was called for the listener of the client's evaluate, which Mozilla never reports to the page (dom/script/ScriptSettings.cpp:521-541: the exception of a sandbox-world listener is not dispatched to the window): %r" % (at_marker["heard"],))
    assert final["ran"] == 1, "the listener of the client's evaluate ran %r times, not once" % (final["ran"],)
    assert len(final["heard"]) == 1 and str(final["heard"][0]["file"]).endswith("/oe.js"), (
        "after the barrier window.onerror had %d calls; only the barrier's (the page's own throw, with its script as file) was expected: %r" % (len(final["heard"]), final["heard"]))


def test_an_error_thrown_by_a_listener_the_clients_evaluate_registered_runs_once_and_never_reaches_window_onerror(invisible, site):
    _a_listener_of_the_clients_evaluate_runs_once_and_is_never_reported_to_onerror(invisible, site, "c", "throw new Error('w');")


def test_a_non_error_thrown_by_a_listener_the_clients_evaluate_registered_runs_once_and_never_reaches_window_onerror(invisible, site):
    _a_listener_of_the_clients_evaluate_runs_once_and_is_never_reported_to_onerror(invisible, site, "d", "throw 5;")


def test_an_import_called_by_the_clients_evaluate_asks_for_the_module_as_the_pages_own_import_does(invisible, site):
    context = invisible.new_context()
    try:
        page = context.new_page()
        page.goto(site.url + "imp", wait_until="load")
        assert page.evaluate("() => window.__imported") == 1, "the page's own import() did not give the module"
        assert page.evaluate("() => window.__file") == 1, "the import() of the page's script file did not give the module"
        # `.then` only so that the answer is a number the client can carry (a module namespace is not serializable); the request is the import's
        assert page.evaluate("() => import('/mod.js?from=world').then(m => m.default)") == 1, "the import() of the client's evaluate did not give the module"
    finally:
        context.close()
    asked = dict(site.requests)
    assert "/mod.js?from=page" in asked and "/mod.js?from=world" in asked, "the server heard these requests of the module (path, Referer): %r" % site.requests
    page_referer, world_referer = asked["/mod.js?from=page"], asked["/mod.js?from=world"]
    assert world_referer == page_referer, "the import() of the client's evaluate came with the Referer %r, the page's own import() with %r (the import() of the script file had %r; requests: %r)" % (
        world_referer, page_referer, asked.get("/mod.js?from=file"), site.requests)
    for who, referer in (("page", page_referer), ("world", world_referer)):
        assert not _world_marks(referer), "the Referer of the %s's import() is %r, which names the client's world (%r)" % (who, referer, _world_marks(referer))
