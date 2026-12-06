"""A page's own `RegExp[Symbol.hasInstance]` and `Date[Symbol.hasInstance]` are never called by the automation while the client listens to console events.

Retail Firefox never calls them: nothing of the browser asks the page's `RegExp` or `Date` whether a value is an instance of it. The engine's Juggler classifies
the arguments of a console message (`rawObj instanceof this._domWindow[className]`, `juggler/content/Runtime.js`, `_createRemoteObject`), and an `instanceof` runs
`Symbol.hasInstance` of the constructor on its right: a page that defines it on `RegExp` or `Date` (a plain `Object.defineProperty`, a thing any script can do)
counts the calls and learns that something looked at its objects, which no retail Firefox does.

The page defines the hook on `RegExp` and on `Date` BEFORE any log, and a third one on a class of its own (`Probe`) that the page itself tests once with
`instanceof`: that control is 1 when the hook works, so a count of 0 on `RegExp` and `Date` means nothing was called, not that the hook never ran. The client
registers `page.on("console")`, the page logs `{}`, `/x/`, `new Date(0)` and `[1]` (an object, a RegExp, a Date, an array: the classification of the engine
goes through each of them), the test waits until the client has heard the four, and then reads the counters.

What the client sees of the two values, and what is checked of it: the wrapper hands the client a console message whose `args` is empty and whose `text` is built
from what Juggler sends for each argument (`_console_text`, `_juggler/_marshal.py`; Juggler sends a type and a subtype for an object and no preview). So the client
cannot read a "regexp" or a "date" in the message; what it must still see is that the four messages arrive, in the order of the page, each a `log` with a text
that is not empty (a classification that threw, or an `instanceof` that was stopped, would lose the message or leave it empty). That is what the last
assertions check, for the RegExp and the Date as for the others.
"""
from __future__ import annotations

import html
import json
import threading
from collections import namedtuple
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace

import pytest

from _servers import LocalServer
from _waits import wait_until

pytestmark = pytest.mark.e2e

#: Far beyond what a healthy run needs (a few hundred ms); it is the only clock the verdict depends on.
DEADLINE = 30.0

PAGE = b"""<!doctype html><title>hasinstance</title><script>
window.__hits = {re: 0, date: 0, probe: 0};
function hook(ctor, key) {
  Object.defineProperty(ctor, Symbol.hasInstance, {
    value(o) { window.__hits[key]++; return Function.prototype[Symbol.hasInstance].call(this, o); },
    configurable: true,
  });
}
hook(RegExp, 're');
hook(Date, 'date');
class Probe {}
hook(Probe, 'probe');
// The control: the page itself asks once, so the hook is proved to run when something runs `instanceof`.
void ({} instanceof Probe);
</script>"""

#: A page whose `Error.prototype.message` and `Error.prototype.stack` are counting getters (fixed strings, configurable, a no-op setter for `stack`). An error made by
#: `new Error('...')` carries its own data property `message`, set by the constructor, so the getter on the prototype is read only by code that reads a
#: message the error does not have, and `stack` (an accessor of the prototype in Firefox) only by code that reads the stack of the error.
ERRORS_PAGE = b"""<!doctype html><title>errors</title><script>
window.__errHits = {message: 0, stack: 0};
Object.defineProperty(Error.prototype, 'message', {get() { window.__errHits.message++; return 'page-message'; }, configurable: true});
Object.defineProperty(Error.prototype, 'stack', {get() { window.__errHits.stack++; return 'page-stack'; }, set(v) {}, configurable: true});
</script>"""

BLANK_PAGE = b"<!doctype html><title>blank</title>"

#: The page of the handle reads, without its plant script (`TARGETS_PAGE`, built after `PLANT`, fills `{plant}` and `{frame}`): an iframe of the same origin (its own
#: document, whose `srcdoc` is `{frame}`), a visible block, a block far below the fold (a scroll is needed to see it) and a button there.
_TARGETS_BODY = """<!doctype html><title>targets</title>
<style>body {{margin: 0}} #low {{position: absolute; top: 3000px; left: 10px; width: 100px; height: 30px}}
#btn {{position: absolute; top: 3400px; left: 10px; width: 100px; height: 30px}}</style>
{plant}
<iframe id="f" srcdoc="{frame}" style="width: 200px; height: 100px"></iframe>
<div id="outer">outer</div><div id="low">low</div><button id="btn">go</button>"""

#: The four logs of the page, in this order: the classification of Juggler goes through an object, a RegExp, a Date and an array.
LOGS = "() => { console.log({}); console.log(/x/); console.log(new Date(0)); console.log([1]); }"
KINDS = ["object", "RegExp", "Date", "array"]


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = {"/errors": ERRORS_PAGE, "/targets": TARGETS_PAGE, "/blank": BLANK_PAGE}.get(self.path, PAGE)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def site():
    srv = LocalServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield SimpleNamespace(url="http://127.0.0.1:%d/" % srv.server_address[1])
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_page_own_regexp_and_date_hasinstance_are_not_called_by_a_console_listener(firefox_binary, site):
    from invisible_playwright import InvisiblePlaywright

    seen = []
    with InvisiblePlaywright(seed=4271, binary_path=firefox_binary, headless=True) as browser:
        page = browser.new_page()
        page.on("console", lambda m: seen.append((m.type, m.text)))
        page.goto(site.url, wait_until="load")
        page.evaluate(LOGS)
        # The client is a sync one: events are delivered while it calls the browser, so the wait is a call.
        # What is awaited: the client has heard the four console events.
        wait_until(lambda: len(seen) >= len(KINDS), DEADLINE, lambda: page.wait_for_timeout(50))
        hits = page.evaluate("() => window.__hits")

    assert len(seen) == len(KINDS), "the client heard %d console events of the 4 the page logged (after %.0f s): %r" % (
        len(seen), DEADLINE, seen)
    assert hits["re"] == 0, "the page's RegExp[Symbol.hasInstance] was called %d times while the client listened to console events" % hits["re"]
    assert hits["date"] == 0, "the page's Date[Symbol.hasInstance] was called %d times while the client listened to console events" % hits["date"]
    assert hits["probe"] == 1, "the control (the hook of a class of the page, tested once by the page) counted %d, not 1: the hook did not run as the test needs, counters %r" % (
        hits["probe"], hits)
    # What the client sees: the four messages, in the order of the page, each a `log` with a text (see the docstring: the wrapper carries no args and no preview).
    for kind, (type_, text) in zip(KINDS, seen):
        assert type_ == "log", "the console message of the %s reached the client as type %r, not 'log': %r" % (kind, type_, seen)
        assert isinstance(text, str) and text.strip(), "the console message of the %s reached the client with the text %r: %r" % (kind, text, seen)


def _raised(page, expression):
    """The text of the exception the client raises for `expression`, or None when it raised nothing."""
    try:
        page.evaluate(expression)
    except Exception as exc:  # noqa: BLE001 - what the client raises is what is judged
        return str(exc)
    return None


def test_the_page_own_error_message_and_stack_getters_are_not_read_when_an_evaluate_fails(firefox_binary, site):
    """The page's `Error.prototype.message` and `.stack` are counting getters; an evaluate that throws and one that rejects must not read them, and the client
    must still get the error's own message: `new Error('boom')` has `message` as its own data property, which the constructor sets and no getter shadows, so
    the text 'boom' (and 'later') reaches the client in the exception text. The counters are read by a THIRD evaluate that returns a plain object and throws
    nothing, so the read cannot touch an error itself."""
    from invisible_playwright import InvisiblePlaywright

    with InvisiblePlaywright(seed=4272, binary_path=firefox_binary, headless=True) as browser:
        page = browser.new_page()
        page.goto(site.url + "errors", wait_until="load")
        thrown = _raised(page, "() => { throw new Error('boom') }")
        rejected = _raised(page, "() => Promise.reject(new Error('later'))")
        hits = page.evaluate("() => window.__errHits")

    assert thrown is not None, "the evaluate that throws raised nothing in the client"
    assert rejected is not None, "the evaluate that returns a rejected promise raised nothing in the client"
    assert hits == {"message": 0, "stack": 0}, "the page's Error.prototype getters were read while the client evaluated: counters %r (message, stack)" % hits
    assert "boom" in thrown, "the client's exception for the thrown Error('boom') does not carry its message: %r" % thrown
    assert "later" in rejected, "the client's exception for the rejected Error('later') does not carry its message: %r" % rejected


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
#  The arguments of an exposed function cross as the page's own clone would read them
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
#: Defines, in the page, a factory of an object whose properties are counting getters (two on the object, one on a nested object), and measures what the PAGE's own
#: `structuredClone` reads: the counters of one clone of a fresh object, then reset.
CLONE_PROBE = """() => {
  window.__bp = {a: 0, b: 0, c: 0};
  window.__make = () => ({
    get a() { window.__bp.a++; return 1; },
    get b() { window.__bp.b++; return 2; },
    nested: {get c() { window.__bp.c++; return 3; }},
  });
  structuredClone(window.__make());
  const clone = {...window.__bp};
  window.__bp = {a: 0, b: 0, c: 0};
  return clone;
}"""


def test_the_getters_of_an_object_passed_to_an_exposed_function_are_read_as_the_page_s_own_clone_reads_them(firefox_binary, site):
    """What a page can count when it calls an exposed function with an object made of getters. `structuredClone` of the same shape reads every own enumerable property
    ONCE (the two of the object and the one of the nested object), so the page's own clone is 1, 1, 1: that is the count expected here, measured in the page first
    and not only written as a number. A stock client serializes the arguments of a binding by reading the properties once, to send them, so it is held to the same
    count. A getter read twice, or a nested one read at another time, is a second reader of the page's objects. What the client receives is what one read of each
    getter gives: {a: 1, b: 2, nested: {c: 3}}."""
    from invisible_playwright import InvisiblePlaywright

    received = []
    with InvisiblePlaywright(seed=4273, binary_path=firefox_binary, headless=True) as browser:
        page = browser.new_page()
        page.expose_function("probe", lambda value: received.append(value))
        page.goto(site.url + "blank", wait_until="load")
        cloned = page.evaluate(CLONE_PROBE)
        page.evaluate("() => window.probe(window.__make())")
        wait_until(lambda: received, DEADLINE, lambda: page.wait_for_timeout(50))
        hits = page.evaluate("() => ({...window.__bp})")

    assert cloned == {"a": 1, "b": 1, "c": 1}, "the page's own structuredClone read the getters %r times (expected once each): the measure is not the one this test compares with" % cloned
    assert received == [{"a": 1, "b": 2, "nested": {"c": 3}}], "the exposed function received %r, not the one read of each getter" % received
    assert hits == cloned, "the getters of the object passed to the exposed function were read %r times, the page's own structuredClone of the same shape reads them %r" % (hits, cloned)


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
#  A client call on a handle reads nothing the page can count: one case per block of the engine's PageAgent that reads the element it is given
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
#: Plants a counting getter on each named property of each target, in the frame it runs in, and returns the reads the PAGE made of each one by reading it once
#: (the control: 1 when the getter works, the proof that a count of 0 later is not a plant that never took). The getter hands back what the property gave (the
#: native accessor or value found on the prototype chain, nothing for a name the page cannot see) so the page keeps working; the reads are reset to 0 after the control.
#: A property shadowed on the INSTANCE is what a chrome script holding the element WITHOUT an Xray would read; an Xray reads the native one and the page counts nothing.
#: It must run in the PAGE's own realm (`window.__plant`, see `PLANT_SCRIPT`): `page.evaluate` runs in the caller's world, a sandbox (juggler/content/FrameTree.js),
#: where the hybrid Xray resolves a name that a standard level knows to the native accessor (StealthHybridXray.cpp:138-185), so a getter planted there is never the
#: one the page reads (a control of 0 for `innerWidth`, `ownerDocument`...; 1 only for the names no standard level knows, such as `getBoxQuads`, `browsingContext`, `nodePrincipal`).
PLANT = """(targets) => {
  window.__reads = {};
  const control = {};
  const resolve = of => of === 'window' ? window : of === 'document' ? document : of === 'root' ? document.documentElement : document.querySelector(of);
  for (const [of, names] of targets) {
    const target = resolve(of);
    for (const name of names) {
      const key = of + '.' + name;
      let owner = target, found = null;
      while (owner && !(found = Object.getOwnPropertyDescriptor(owner, name))) owner = Object.getPrototypeOf(owner);
      window.__reads[key] = 0;
      try {
        Object.defineProperty(target, name, {
          get() { window.__reads[key]++; return found ? (found.get ? found.get.call(this) : found.value) : undefined; },
          set(v) {}, configurable: true});
      } catch (e) { control[key] = 'cannot plant: ' + e.message; continue; }
      void target[name];
      control[key] = window.__reads[key];
      window.__reads[key] = 0;
    }
  }
  return control;
}"""

#: The plant as the page's own script: `window.__plant(text)` takes the targets as JSON text (a string crosses the worlds as it is; the page parses it) and returns
#: the control as JSON text. The client calls it with `page.evaluate("t => window.__plant(t)", text)` and reads the control back with `json.loads`.
PLANT_SCRIPT = "<script>window.__plant = (text) => JSON.stringify((%s)(JSON.parse(text)));</script>" % PLANT

#: The page of the handle reads, with the plant in its own script and in the script of its iframe (each document has its own `window.__plant` and `window.__reads`).
TARGETS_PAGE = _TARGETS_BODY.format(plant=PLANT_SCRIPT, frame=html.escape("<!doctype html>%s<p id=inner>in</p>" % PLANT_SCRIPT, quote=True)).encode("utf-8")


def plant_in_page(frame, targets):
    """Runs the plant IN THE PAGE of `frame` (its own `window.__plant`), so the page's own read of a planted property is the one counted; returns the control."""
    return json.loads(frame.evaluate("t => window.__plant(t)", json.dumps(targets)))


Case = namedtuple("Case", "id block call plants")

#: `block`: the function of juggler/content/PageAgent.js with its lines and the Juggler command the client's call makes; `plants`: (frame, [(target, [properties])]),
#: the properties that block reads off the element it is given (and off the documents and windows it reaches).
CASES = [
    Case("adopt", "_adoptNode :571 and :575 (Page.adoptNode): nodePrincipal of the element and of the document it is adopted into",
         lambda h, child: child.evaluate("e => e.id", h["#outer"]),
         [("main", [("#outer", ["nodePrincipal"])]), ("child", [("document", ["nodePrincipal"])])]),
    Case("quads", "_getFrameQuads :813-:828 (Page.getContentQuads): getBoxQuads of the element, innerWidth and innerHeight of the main window",
         lambda h, child: h["#outer"].bounding_box(),
         [("main", [("#outer", ["getBoxQuads"]), ("window", ["innerWidth", "innerHeight"])])]),
    Case("describe", "_describeNode :833-:848 (Page.describeNode): browsingContext, localName, contentWindow and ownerDocument of the iframe",
         lambda h, child: h["#f"].content_frame(),
         [("main", [("#f", ["browsingContext", "localName", "contentWindow", "ownerDocument"])])]),
    Case("scroll", "_scrollIntoViewIfNeeded :907-:934 (Page.scrollIntoViewIfNeeded): isConnected, nodeType, ownerDocument, getClientRects, getBoundingClientRect, "
                   "scrollIntoView of the element, defaultView of its document, clientWidth and clientHeight of the root, innerWidth, innerHeight and frameElement of the window",
         lambda h, child: h["#low"].scroll_into_view_if_needed(),
         [("main", [("#low", ["isConnected", "nodeType", "ownerDocument", "getClientRects", "getBoundingClientRect", "scrollIntoView"]),
                    ("document", ["defaultView"]), ("root", ["clientWidth", "clientHeight"]),
                    ("window", ["innerWidth", "innerHeight", "frameElement"])])]),
    Case("click", "_armLanding :1084 (the landing is armed before the event), what it feeds (_pruneArmedLandings :1107-:1112: ownerDocument, defaultView; _landingOn :1160-:1180: "
                  "ownerDocument, contains) and the quads and scroll blocks that a click runs first",
         lambda h, child: h["#btn"].click(),
         [("main", [("#btn", ["ownerDocument", "contains", "isConnected", "nodeType", "getClientRects", "getBoundingClientRect", "scrollIntoView", "getBoxQuads"]),
                    ("document", ["defaultView"])])]),
]


@pytest.fixture(scope="module")
def invisible(firefox_binary):
    from invisible_playwright import InvisiblePlaywright

    with InvisiblePlaywright(seed=4274, binary_path=firefox_binary, headless=True) as b:
        yield b


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_a_client_call_on_a_handle_reads_none_of_the_getters_the_page_planted(invisible, site, case):
    """Retail Firefox reads nothing of a page's element for an automation call. The page plants counting getters on the properties the block of PageAgent reads
    (instance properties, which a chrome script without an Xray would read and which the page can count), the client makes the call on a handle it held BEFORE the
    plant, and every counter must still be 0. A control first: the page reads each planted property once, and each must have counted 1. The page plants (its own
    `window.__plant`, in the page and in the iframe), so the read that is counted is the page's own, not one made through the client's world."""
    page = invisible.new_context().new_page()
    page.goto(site.url + "targets", wait_until="load")
    handles = {sel: page.query_selector(sel) for sel in ("#f", "#outer", "#low", "#btn")}
    child = handles["#f"].content_frame()
    child.wait_for_selector("#inner")
    where = {"main": page, "child": child}

    controls = {}
    for frame_key, targets in case.plants:
        for key, count in plant_in_page(where[frame_key], targets).items():
            controls["%s:%s" % (frame_key, key)] = count
    assert all(count == 1 for count in controls.values()), "the planted getters did not count one read by the page itself: %r (case %s)" % (controls, case.id)

    failure = None
    try:
        case.call(handles, child)
    except Exception as exc:  # noqa: BLE001 - what the call raised is part of what is reported
        failure = str(exc)
    called = {}
    for frame_key in {frame_key for frame_key, _ in case.plants}:
        for key, count in where[frame_key].evaluate("() => window.__reads").items():
            if count:
                called["%s:%s" % (frame_key, key)] = count
    assert not called, "the client's call read getters of the page: %r (block: %s)%s" % (
        called, case.block, "; the call itself failed with %s" % failure if failure else "")
    assert failure is None, "the client's call failed with %s (block: %s)" % (failure, case.block)
