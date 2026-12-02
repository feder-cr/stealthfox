"""TEMPORARY EVIDENCE, no verdict about ours: the plant and the page's own read of ``test_a_pages_own_hasinstance_is_never_called_while_the_client_listens_to_console_e2e.py::
test_a_client_call_on_a_handle_reads_none_of_the_getters_the_page_planted``, on RETAIL Firefox 159 and on ours, side by side. Remove it when the control of that test is settled.

THE RED TO EXPLAIN. On candidate 46792115974 (linux.3 and windows.3) the cases quads, describe, scroll and click of that test fail at their CONTROL, before any client call: a property
the plant defines on the INSTANCE with ``Object.defineProperty`` counts 1 when the page reads it if it was not on the prototype chain (``getBoxQuads``, ``browsingContext``), and 0 when it
was (``isConnected``, ``nodeType``, ``ownerDocument``, ``innerWidth``, ``defaultView``, ``clientWidth``...). The case adopt passes. Before the control is touched, the same pages and the same plant
and read run on retail, and the record says what retail does.

WHAT IT RUNS. The five cases of the original test (``CASES``, its ``PLANT`` and its ``TARGETS_PAGE``, imported, not copied), each on a fresh page of a fresh context, on ours first (the launch of
the original: ``InvisiblePlaywright(seed=4274, headless=True)``) and on retail second (``_retail_reference.RetailSession``: the official build, Marionette alone, headed, one browser at a time).
For every planted property, in the frame the case plants it in, it records:

  * ``before``: where the property is defined before the plant (the number of prototype hops from the target, ``0`` being the instance; the object that holds it; accessor or data);
  * ``count``: what the ORIGINAL plant returns as its control (the page's own first read of the planted property);
  * ``after_own``: ``Object.getOwnPropertyDescriptor(target, name)`` after the plant (own or not, accessor or data, configurable, and whether the getter is the planted one);
  * ``second``: a second read by the page after the plant (the count that one read adds), and the type of the value it returns.

The page code is the same text on both browsers: on ours it is ``page.evaluate``; on retail it runs through ``window.wrappedJSObject.eval`` (Marionette's sandbox is not the page's world: a
property defined on its Xray would be one the page never sees). No client call is made and nothing about ours is asserted: the test fails only when a browser cannot be driven (a BROKEN
CONTROL, no finding about ours) after saving what it has.

WHERE THE RECORD IS. ``$RUNNER_TEMP/invpw-evidence/hasinstance-planted-getters/{ours,retail,side-by-side}.json`` and ``side-by-side.txt`` (the folder every e2e job uploads; off a runner, the
temporary folder), and the lines of ``side-by-side.txt`` are printed to the output of the test.
"""
from __future__ import annotations

import importlib
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List

import pytest

from _retail_reference import RetailDriver, RetailSession, retail_executable
from _servers import LocalServer
from _stock_twin import BrokenControl
from _waits import wait_until
from _watchdog_log import EVIDENCE_FOLDER

pytestmark = pytest.mark.e2e

#: The test whose control is explained, imported as a module (its test functions are not names of this one, so they are not collected twice).
ORIGINAL = importlib.import_module("test_a_pages_own_hasinstance_is_never_called_while_the_client_listens_to_console_e2e")

SUBFOLDER = "hasinstance-planted-getters"
DEADLINE = 30.0

#: The page-side helpers: the same resolution of a target as the original plant.
_RESOLVE = "const resolve = of => of === 'window' ? window : of === 'document' ? document : of === 'root' ? document.documentElement : document.querySelector(of);"

#: Before the plant: where each property is defined (hops from the target; 0 is the instance).
INSPECT_BEFORE = """(targets) => {
  %s
  const out = {};
  for (const [of, names] of targets) {
    const target = resolve(of);
    for (const name of names) {
      let owner = target, hops = 0, d = null;
      while (owner && !(d = Object.getOwnPropertyDescriptor(owner, name))) { owner = Object.getPrototypeOf(owner); hops++; }
      out[of + '.' + name] = d ? {hops, holder: Object.prototype.toString.call(owner), kind: ('get' in d) ? 'accessor' : 'data', configurable: d.configurable}
                               : {hops: null, holder: null, kind: 'absent', configurable: null};
    }
  }
  return JSON.stringify(out);
}""" % _RESOLVE

#: The ORIGINAL plant, as it is, returning its control as text (the same wrapper on both browsers).
RUN_PLANT = "(targets) => JSON.stringify((%s)(targets))" % ORIGINAL.PLANT

#: After the plant: the descriptor on the target, and a second read by the page.
INSPECT_AFTER = """(targets) => {
  %s
  const out = {};
  for (const [of, names] of targets) {
    const target = resolve(of);
    for (const name of names) {
      const key = of + '.' + name;
      const own = Object.getOwnPropertyDescriptor(target, name);
      let second = null, type = null, error = null;
      try {
        const before = window.__reads[key];
        const value = target[name];
        second = window.__reads[key] - before;
        type = value === null ? 'null' : typeof value;
        window.__reads[key] = before;
      } catch (e) { error = String(e && e.message || e); }
      out[key] = {
        after_own: own ? {own: true, kind: ('get' in own) ? 'accessor' : 'data', configurable: own.configurable,
                          planted_getter: typeof own.get === 'function' && Function.prototype.toString.call(own.get).includes('__reads')}
                       : {own: false, kind: null, configurable: null, planted_getter: false},
        second, second_value_type: type, second_error: error,
      };
    }
  }
  return JSON.stringify(out);
}""" % _RESOLVE


class _Handler(BaseHTTPRequestHandler):
    """The targets page of the original test on every path (a query tells the cases apart)."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = ORIGINAL.TARGETS_PAGE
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


def _measure(case, evaluate: Callable[[str, str], Any]) -> Dict[str, Any]:
    """The record of one case: ``evaluate(frame_key, page_function_text, targets)`` runs the text with the targets in that frame and returns what it parsed."""
    record: Dict[str, Any] = {"block": case.block, "frames": {}}
    for frame_key, targets in case.plants:
        before = evaluate(frame_key, INSPECT_BEFORE, targets)
        control = evaluate(frame_key, RUN_PLANT, targets)
        after = evaluate(frame_key, INSPECT_AFTER, targets)
        rows = {}
        for key in before:
            rows[key] = {"before": before[key], "count": control.get(key), **after.get(key, {})}
        record["frames"][frame_key] = rows
    return record


def _on_ours(firefox_binary: str, url: str) -> Dict[str, Any]:
    from invisible_playwright import InvisiblePlaywright

    out: Dict[str, Any] = {}
    with InvisiblePlaywright(seed=4274, binary_path=firefox_binary, headless=True) as browser:
        for case in ORIGINAL.CASES:
            page = browser.new_context().new_page()
            page.goto(url + "?case=" + case.id, wait_until="load")
            child = page.query_selector("#f").content_frame()
            child.wait_for_selector("#inner")
            where = {"main": page, "child": child}

            def evaluate(frame_key, text, targets):
                return json.loads(where[frame_key].evaluate(text, targets))

            out[case.id] = _measure(case, evaluate)
            page.close()
    return out


def _on_retail(executable: str, url: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    with RetailSession(executable, 1.0) as session:
        driver = RetailDriver(session)
        for case in ORIGINAL.CASES:
            driver.goto(url + "?case=" + case.id)
            assert wait_until(lambda: driver.eval_in_frame("!!document.getElementById('inner')"), DEADLINE, lambda: driver.wait_for_timeout(50)), \
                "the frame of the page has no #inner after %.0f s on retail" % DEADLINE

            def evaluate(frame_key, text, targets):
                expression = "window.wrappedJSObject.eval(%s)" % json.dumps("(%s)(%s)" % (text, json.dumps(targets)))
                read = driver.eval if frame_key == "main" else driver.eval_in_frame
                return json.loads(read(expression))

            out[case.id] = _measure(case, evaluate)
    return out


def _side_by_side(ours: Dict[str, Any], retail: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for case_id in [c.id for c in ORIGINAL.CASES]:
        for frame_key, props in (ours.get(case_id) or retail.get(case_id) or {"frames": {}})["frames"].items():
            for key in props:
                rows.append({"case": case_id, "frame": frame_key, "property": key,
                             "retail": ((retail.get(case_id) or {}).get("frames", {}).get(frame_key, {}) or {}).get(key),
                             "ours": ((ours.get(case_id) or {}).get("frames", {}).get(frame_key, {}) or {}).get(key)})
    return rows


def _line(row: Dict[str, Any]) -> str:
    def cell(r):
        if not r:
            return "no record"
        b, a = r["before"], r["after_own"]
        return "count=%s second=%s before(hops=%s %s %s) after(own=%s %s planted_getter=%s)" % (
            r["count"], r["second"], b["hops"], b["holder"], b["kind"], a["own"], a["kind"], a["planted_getter"])
    return "%-8s %-5s %-34s\n    retail: %s\n    ours:   %s" % (row["case"], row["frame"], row["property"], cell(row["retail"]), cell(row["ours"]))


def _folder() -> Path:
    base = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
    folder = Path(base) / EVIDENCE_FOLDER / SUBFOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_temp_the_planted_getters_are_recorded_on_retail_and_on_ours(firefox_binary, site):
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
        (folder / ("%s.json" % name)).write_text(json.dumps({"errors": errors.get(name), "cases": records[name]}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (folder / "side-by-side.json").write_text(json.dumps({"errors": errors, "rows": rows}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    text = "\n".join(_line(row) for row in rows) + "\n"
    (folder / "side-by-side.txt").write_text(text, encoding="utf-8")
    print("\nplanted getters, retail and ours, saved in %s\n%s" % (folder, text))

    if "retail" in errors:
        raise BrokenControl("BROKEN CONTROL, no finding about ours: retail Firefox could not be driven through the plant (%s); what ours did is in %s" % (errors["retail"], folder))
    if "ours" in errors:
        raise AssertionError("ours could not be driven through the plant (%s); the record of retail is in %s" % (errors["ours"], folder))
