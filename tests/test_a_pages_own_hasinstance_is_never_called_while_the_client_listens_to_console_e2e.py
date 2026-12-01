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

import threading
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

#: The four logs of the page, in this order: the classification of Juggler goes through an object, a RegExp, a Date and an array.
LOGS = "() => { console.log({}); console.log(/x/); console.log(new Date(0)); console.log([1]); }"
KINDS = ["object", "RegExp", "Date", "array"]


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(PAGE)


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
