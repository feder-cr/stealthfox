"""TEMPORARY EVIDENCE, no verdict about ours: what ``window.onerror`` is told when a listener made by a script world other than the page's throws, on RETAIL Firefox 159 and on ours, side by side.
Remove it when the two cases of ``test_a_page_function_called_by_the_client_sees_only_page_frames_e2e.py`` named below are settled.

THE RED TO EXPLAIN. On candidate 46792115974 (linux.3 and windows.3) ``test_an_error_thrown_by_a_listener_the_clients_evaluate_registered_names_no_location_of_the_clients_world`` and
``test_a_non_error_thrown_by_a_listener_the_clients_evaluate_registered_names_no_location_of_the_clients_world`` fail: the listener the client's evaluate registered throws (an Error, then ``throw 5``) when the
page fires it (the test clicks a trigger, the page's own listener of the trigger clicks the target), and the error never reaches ``window.onerror`` within 30 s; the control (the page's own
throwing listener) does reach it. By reading Mozilla's code a listener of a sandbox realm is reported to the console only (dom/script/ScriptSettings.cpp, ``AutoJSAPI::ReportException``: the error
global is the sandbox, ``WindowOrNull`` is null, no script-error event is dispatched). Before any test changes, the same steps run on retail and the record says what retail does.

WHAT IT RUNS. The page and the script of the original (``OE_PAGE``, ``OE_SCRIPT``, its handler, imported, not copied), two cases, each on a fresh load of the page:
  * ``error``: the listener throws ``new Error('w')``; control: the page's own ``#go-c``;
  * ``non_error``: the listener throws ``5``; control: the page's own ``#go-d``.
In each: the CONTROL first (a real click on ``#go-c`` / ``#go-d``, the page's own throwing listener; ``window.onerror``'s record is read, then reset), then the listener is registered from the other
world on ``#b`` and the trigger ``#go-b`` is clicked for real (the page's own function ``fire`` clicks ``#b``). Recorded: whether ``window.onerror`` was called within 30 s and what it was told
(message, filename, lineno, colno, stack), and, for the ``marked`` listener, how many times it ran.

THE LISTENER'S REALM. On RETAIL: the default sandbox of Marionette's ``WebDriver:ExecuteScript`` in the content process (a ``Cu.Sandbox`` over the page's window, Xray vision): the listener is a
function created by that script, so its realm is that sandbox. It is NOT ``window.wrappedJSObject.eval``, which would create the listener in the page's own realm; ``wrappedJSObject.eval`` is used only to READ
``window.__oe`` (and to reset it), never to register anything. On OURS: the original's own steps, ``page.evaluate`` of the client (the world the wrapper's evaluate runs in). Both browsers dump
probes of the world the script runs in (``realm``: ``typeof Components``, ``typeof window.wrappedJSObject``, ``String(globalThis)``) so the realm is on record, not assumed.

TWO LISTENERS. ``plain`` is the original's text (ours only: nothing in it says whether it ran); ``marked`` is the same listener with one ``setAttribute`` before the throw
(``data-ran`` on the document element, a DOM attribute both worlds share) so that "the listener ran and the error was not reported" is told from "the listener never ran". ``marked`` runs on both browsers.

No client call is made on the page beyond the above, and nothing about ours is asserted: the test fails only when retail cannot be driven (a BROKEN CONTROL, no finding about ours: an exception of
the driver, or the page's own throwing listener not heard on retail), after saving what it has.

WHERE THE RECORD IS. ``$RUNNER_TEMP/invpw-evidence/sandbox-listener-onerror/{ours,retail,side-by-side}.json`` and ``side-by-side.txt`` (the folder every e2e job uploads; off a runner, the temporary
folder), and the lines of ``side-by-side.txt`` are printed to the output of the test.
"""
from __future__ import annotations

import importlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import pytest

from _retail_reference import RetailDriver, RetailSession, retail_executable
from _servers import LocalServer
from _stock_twin import BrokenControl
from _waits import wait_until
from _watchdog_log import EVIDENCE_FOLDER

pytestmark = pytest.mark.e2e

#: The test whose two cases are explained, imported as a module (its test functions are not names of this one, so they are not collected twice).
ORIGINAL = importlib.import_module("test_a_page_function_called_by_the_client_sees_only_page_frames_e2e")

SUBFOLDER = "sandbox-listener-onerror"
DEADLINE = ORIGINAL.DEADLINE

#: (case id, what the listener throws as source text, the page's own throwing listener that is the control)
CASES = (("error", "new Error('w')", "go-c"), ("non_error", "5", "go-d"))

#: The listener registered on #b by the other world: ``plain`` is the original's text, ``marked`` adds the count of its runs in a DOM attribute before the throw.
PLAIN = "document.getElementById('b').addEventListener('click', () => { throw %s; });"
MARKED = ("document.getElementById('b').addEventListener('click', () => { const e = document.documentElement; "
          "e.setAttribute('data-ran', String(Number(e.getAttribute('data-ran') || 0) + 1)); throw %s; });")

#: The world the script runs in, as probes.
REALM_PROBE = ("(() => { const out = {}; "
               "try { out.typeof_Components = typeof Components; } catch (e) { out.typeof_Components = 'throws ' + e; } "
               "try { out.typeof_wrappedJSObject = typeof window.wrappedJSObject; } catch (e) { out.typeof_wrappedJSObject = 'throws ' + e; } "
               "try { out.globalThis = String(globalThis); } catch (e) { out.globalThis = 'throws ' + e; } "
               "try { out.expando_visible_to_the_page_script = typeof window.__oe; } catch (e) { out.expando_visible_to_the_page_script = 'throws ' + e; } "
               "return out; })()")

READ_MARK = "document.documentElement.getAttribute('data-ran')"

REALM_NAMES = {"ours": "the client's evaluate of the wrapper (page.evaluate), as the original test",
               "retail": "the default sandbox of Marionette's WebDriver:ExecuteScript, content process, over the page's window (Xray); not wrappedJSObject.eval"}


@pytest.fixture
def site():
    srv = LocalServer(("127.0.0.1", 0), ORIGINAL._Handler)
    srv.requests = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield SimpleNamespace(url="http://127.0.0.1:%d/" % srv.server_address[1])
    finally:
        srv.shutdown()
        srv.server_close()


class _Ops:
    """What one browser can do, so that one script of steps (``_steps``) runs on both."""

    def load(self) -> None: raise NotImplementedError
    def click(self, selector: str) -> None: raise NotImplementedError
    def register(self, source: str) -> None: raise NotImplementedError
    def read_oe(self) -> Optional[Dict[str, Any]]: raise NotImplementedError
    def reset_oe(self) -> None: raise NotImplementedError
    def read_mark(self) -> Optional[str]: raise NotImplementedError
    def realm(self) -> Dict[str, Any]: raise NotImplementedError
    def pump(self) -> None: raise NotImplementedError


def _listen(ops: _Ops, ready: Callable[[], Any]) -> Dict[str, Any]:
    """Waits up to DEADLINE for ``ready()``; says whether it came and after how long."""
    began = time.monotonic()
    ok = wait_until(ready, DEADLINE, ops.pump)
    return {"heard": bool(ok), "after_s": round(time.monotonic() - began, 2)}


def _control_and_listener(ops: _Ops, throws: str, control_button: str, variant: str) -> Dict[str, Any]:
    ops.load()
    out: Dict[str, Any] = {"realm": ops.realm()}
    ops.click("#" + control_button)
    out["control"] = _listen(ops, ops.read_oe)
    out["control"]["onerror"] = ops.read_oe()
    ops.reset_oe()
    ops.register((MARKED if variant == "marked" else PLAIN) % throws)
    ops.click("#go-b")
    if variant == "marked":
        out["listener_ran"] = _listen(ops, ops.read_mark)
        out["listener_ran"]["count"] = ops.read_mark()
    out["listener"] = _listen(ops, ops.read_oe)
    out["listener"]["onerror"] = ops.read_oe()
    return out


def _steps(make_ops: Callable[[], _Ops], variants: List[str]) -> Dict[str, Any]:
    record: Dict[str, Any] = {}
    for case_id, throws, control_button in CASES:
        record[case_id] = {}
        for variant in variants:
            record[case_id][variant] = _control_and_listener(make_ops(), throws, control_button, variant)
    return record


class _OursOps(_Ops):
    def __init__(self, browser, url: str) -> None:
        self.browser, self.url, self.page, self.context = browser, url, None, None

    def load(self) -> None:
        self.close()
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.page.goto(self.url + "oe", wait_until="load")

    def click(self, selector: str) -> None:
        self.page.click(selector)

    def register(self, source: str) -> None:
        self.page.evaluate("() => { %s }" % source)

    def read_oe(self) -> Optional[Dict[str, Any]]:
        return self.page.evaluate("() => window.__oe")

    def reset_oe(self) -> None:
        self.page.evaluate("() => { window.__oe = null; }")

    def read_mark(self) -> Optional[str]:
        return self.page.evaluate("() => %s" % READ_MARK)

    def realm(self) -> Dict[str, Any]:
        return self.page.evaluate("() => %s" % REALM_PROBE)

    def pump(self) -> None:
        self.page.wait_for_timeout(50)

    def close(self) -> None:
        if self.context is not None:
            self.context.close()
            self.context = None


class _RetailOps(_Ops):
    def __init__(self, driver: RetailDriver, url: str) -> None:
        self.driver, self.url = driver, url

    def load(self) -> None:
        self.driver.goto(self.url + "oe")

    def click(self, selector: str) -> None:
        x, y = self.driver.eval("(() => { const r = document.querySelector(%s).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()" % json.dumps(selector))
        self.driver.click(x, y)

    def register(self, source: str) -> None:
        # a function created by THIS script: its realm is Marionette's sandbox
        self.driver.eval("(() => { %s return 'registered'; })()" % source)

    def _page_json(self, code: str) -> Any:
        # wrappedJSObject.eval only READS the page's own record and resets it; it registers nothing
        text = self.driver.eval("window.wrappedJSObject.eval(%s)" % json.dumps(code))
        return json.loads(text) if text is not None else None

    def read_oe(self) -> Optional[Dict[str, Any]]:
        return self._page_json("JSON.stringify(window.__oe)")

    def reset_oe(self) -> None:
        self._page_json("(window.__oe = null, 'null')")

    def read_mark(self) -> Optional[str]:
        return self.driver.eval(READ_MARK)

    def realm(self) -> Dict[str, Any]:
        return self.driver.eval(REALM_PROBE)

    def pump(self) -> None:
        self.driver.wait_for_timeout(50)


def _on_ours(firefox_binary: str, url: str) -> Dict[str, Any]:
    from invisible_playwright import InvisiblePlaywright

    made: List[_OursOps] = []

    def make() -> _Ops:
        made.append(_OursOps(browser, url))
        return made[-1]

    with InvisiblePlaywright(seed=4275, binary_path=firefox_binary, headless=True) as browser:
        try:
            return _steps(make, ["plain", "marked"])
        finally:
            for ops in made:
                ops.close()


def _on_retail(executable: str, url: str) -> Dict[str, Any]:
    with RetailSession(executable, 1.0) as session:
        driver = RetailDriver(session)
        return _steps(lambda: _RetailOps(driver, url), ["marked"])


def _cell(entry: Dict[str, Any], key: str) -> str:
    got = entry[key]
    told = got["onerror"]
    return "heard=%s after=%ss told=%s" % (got["heard"], got["after_s"], json.dumps(told, sort_keys=True) if told else None)


def _side_by_side(ours: Dict[str, Any], retail: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for case_id, _, _ in CASES:
        for variant in ("plain", "marked"):
            o = (ours.get(case_id) or {}).get(variant)
            r = (retail.get(case_id) or {}).get(variant)
            if o or r:
                rows.append({"case": case_id, "variant": variant, "retail": r, "ours": o})
    return rows


def _lines(rows: List[Dict[str, Any]]) -> str:
    out = []
    for row in rows:
        out.append("%s / %s listener" % (row["case"], row["variant"]))
        for who in ("retail", "ours"):
            entry = row[who]
            if not entry:
                out.append("    %-6s no record" % who)
                continue
            out.append("    %-6s control (page's own): %s" % (who, _cell(entry, "control")))
            if "listener_ran" in entry:
                out.append("    %-6s listener ran: count=%s after=%ss" % (who, entry["listener_ran"]["count"], entry["listener_ran"]["after_s"]))
            out.append("    %-6s listener of the other world: %s" % (who, _cell(entry, "listener")))
            out.append("    %-6s realm probes: %s" % (who, json.dumps(entry["realm"], sort_keys=True)))
    return "\n".join(out) + "\n"


def _folder() -> Path:
    base = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
    folder = Path(base) / EVIDENCE_FOLDER / SUBFOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_temp_a_listener_of_a_sandbox_world_is_recorded_on_retail_and_on_ours(firefox_binary, site):
    records: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    for name, run in (("ours", lambda: _on_ours(firefox_binary, site.url)), ("retail", lambda: _on_retail(retail_executable(), site.url))):
        try:
            records[name] = run()
        except BaseException as exc:  # noqa: BLE001 - the other browser still runs, and what failed is recorded
            records[name] = {}
            errors[name] = "%s: %s" % (type(exc).__name__, exc)

    rows = _side_by_side(records["ours"], records["retail"])
    folder = _folder()
    for name in ("ours", "retail"):
        (folder / ("%s.json" % name)).write_text(
            json.dumps({"listener_realm": REALM_NAMES[name], "errors": errors.get(name), "cases": records[name]}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (folder / "side-by-side.json").write_text(json.dumps({"listener_realm": REALM_NAMES, "errors": errors, "rows": rows}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    text = _lines(rows)
    (folder / "side-by-side.txt").write_text(text, encoding="utf-8")
    print("\nlisteners of another world and window.onerror, retail and ours, saved in %s\n%s" % (folder, text))

    if "retail" in errors:
        raise BrokenControl("BROKEN CONTROL, no finding about ours: retail Firefox could not be driven through the steps (%s); what ours did is in %s" % (errors["retail"], folder))
    unheard = [case for case, by_variant in records["retail"].items() for r in by_variant.values() if not r["control"]["heard"]]
    if unheard:
        raise BrokenControl("BROKEN CONTROL, no finding about ours: on retail the page's own throwing listener never reached window.onerror in the cases %s, so the click did not reach the page; the record is in %s" % (unheard, folder))
    if "ours" in errors:
        raise AssertionError("ours could not be driven through the steps (%s); the record of retail is in %s" % (errors["ours"], folder))
