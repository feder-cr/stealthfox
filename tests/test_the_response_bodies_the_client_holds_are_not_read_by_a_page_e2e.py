"""What a page reads while the client holds the bodies of its responses is what it reads on retail Firefox 159: its storage, the hit of its cache, and the time its load takes.

WHY. The engine's Juggler keeps the body of every response for the client (``response.body()``) in files of the local profile (``<local profile>/juggler-bodies/<page>/``) and not as strings in
the memory of the main process. Nothing of that is for a page to see: a page reads what the browser exposes to it, and a Firefox that is used by a person keeps no body for anyone. So the
readings that a body kept on disk could move are measured, with the bodies held and without them, on ours and on retail Firefox 159 (the reference of ``tests/_retail_reference.py``: the official
build, driven by Marionette alone, no Playwright), one browser at a time, the reference first and ours second, on the pages of one local server (never a host of the world).

WHAT IS READ, in the same way on both (standard APIs of the page, nothing of the client):

(a) The state of the page, before and after it takes 100 responses of 1 MiB and the client holds their bodies. A first page has no subresource. In it ``navigator.storage.estimate()`` gives
    ``usage`` and ``quota``; a cacheable resource (``/cached.bin``, 64 KiB, ``Cache-Control: max-age=3600``) is fetched once to fill the cache and then ``CACHE_HITS`` (5) more times, each of
    them a hit, and the Resource Timing entry of each hit says ``transferSize``, ``encodedBodySize``, ``decodedBodySize``, which phases last zero (redirect, domain lookup, connect, request to
    response) and how long the hit took (``responseEnd - startTime``). Then, in the same tab, the page fetches 100 responses of 1 MiB (bytes from a fixed seed, so that no compression helps;
    ``Cache-Control: no-store``) and consumes each body, and stays open (the client holds the bodies); then ``estimate()`` and ``CACHE_HITS`` more fetches of ``/cached.bin`` are read again.
    Verdict:

    * in each browser ``estimate()`` after is ``estimate()`` before (``usage`` and ``quota``);
    * ``usage`` of ours is ``usage`` of retail, before and after (``quota`` comes from the free space of the disk and is not compared between two browsers);
    * every hit, before and after, reads ``transferSize``, ``encodedBodySize``, ``decodedBodySize`` and the phases of zero length as retail reads them (no clock in these);
    * the time of a hit, in the form of (b): the median of the 5 durations of ours is at most the median of the 5 of retail plus the range of retail's own 5 (its largest less its smallest),
      separately before and after the bodies;
    * in each browser the server saw ONE request for ``/cached.bin`` for all its fetches, and the page received 100 MiB.

(b) The time of a load with 100 bodies of 1 MiB. A LARGE page has 100 ``<script src>`` of 1 MiB each (the body is a JavaScript comment, ``no-store``) and a SMALL control page has 100 of 1 KiB with
    the same headers and the same number of requests. ``ROUNDS`` rounds on each browser, each round SMALL then LARGE, each load in a page of its own (a new tab). For each load the page reads
    ``loadEventStart`` of its navigation entry and, for each script, ``responseEnd - responseStart``. Per browser:

    * ``x`` is the median over the rounds of ``load_LARGE - load_SMALL``: what 100 MiB of bodies add to the load of a page of 100 requests;
    * ``y`` is the median over the rounds of the median over the 100 scripts of the LARGE page of ``responseEnd - responseStart``: how long the body of one script takes to arrive.

    Verdict, as for the time of a hit in (a): ``x`` of ours is at most ``x`` of retail plus the range of retail's own ``load_LARGE - load_SMALL`` over its rounds (its largest less its smallest), and ``y`` of ours is at most ``y`` of
    retail plus the range of retail's own ``y`` over its rounds. Both limits are measured in this run, on the machine and in the window of the run, from the reference's own spread: no
    number of this file is a duration (``tests/_e2e_clocks.py``: ``bound`` is an upper limit that is a constant, a name that says it is one, or a sum with a constant; ``x_retail + spread_x`` is none of
    them). Also each LARGE load has 100 entries of ``encodedBodySize`` 1 MiB and each SMALL one 100 entries, on both.

A retail that cannot be driven, or that does not give the reading the verdict needs of a reference (it stored ``/cached.bin`` twice, its ``estimate()`` moved by itself, a load with no 100
entries), is BROKEN CONTROL: red, and the message says it is no finding about ours. A red message prints both records whole. The records of the two browsers, with every raw time, are kept in
``$RUNNER_TEMP/invpw-evidence/<name of the test>.json`` (the folder every e2e job uploads), whatever the result: they are what decides the question of the time of the main process.

No fixed pause is in the file: the waits are conditions with a deadline (``tests/_waits.py``) on the promise of a fetch and on the ``load`` event of a page. The browser windows are not sized to one
another: nothing here depends on layout.
"""
from __future__ import annotations

import contextlib
import json
import os
import random
import statistics
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlsplit

import pytest
from _retail_reference import Driver, PlaywrightDriver, RetailDriver, RetailSession, retail_executable
from _servers import LocalServer
from _stock_twin import MARIONETTE_ARGS, BrokenControl, Chrome, both
from _waits import wait_until
from _watchdog_log import EVIDENCE_FOLDER
from _window_origin import CASES, DEADLINE_S, launch_case

pytestmark = pytest.mark.e2e

#: The display case of the run. The scale of the screen decides nothing that is read here; one case keeps the leg short.
CASE = "1920x1080-dpr1.0"
HOST = "127.0.0.1"
MIB = 1 << 20
#: How many responses of 1 MiB the page takes, and how many ``<script src>`` the two pages of (b) have.
BODIES = 100
#: The rounds of (b) on each browser: SMALL then LARGE, each in a page of its own.
ROUNDS = 5
CACHED = "/cached.bin"
CACHED_BYTES = 64 * 1024
#: How many hits of ``/cached.bin`` are read before the bodies and after them (the first fetch fills the cache and is no hit).
CACHE_HITS = 5
SMALL_BYTES = 1024
#: The fixed seed of every byte the server sends (a body is ``SEED + its index``).
SEED = 74000

HTML = "text/html; charset=utf-8"
#: The fields of the Resource Timing entry of a cache hit that the verdict compares, and the phases whose zero length is part of it.
HIT_FIELDS = ("transferSize", "encodedBodySize", "decodedBodySize", "zero_phases")
STAGES = ("before", "after")

#: The first page: no subresource. ``window.probe`` is what the driver asks of it (standard APIs only).
PAGE_A = """<!doctype html><meta charset=utf-8><title>bodies</title>
<body>no subresource: the only request of this page is its own document</body>
<script>
const phases = e => ({redirect: e.redirectEnd - e.redirectStart, domainLookup: e.domainLookupEnd - e.domainLookupStart, connect: e.connectEnd - e.connectStart,
                      requestToResponse: e.responseStart - e.requestStart, response: e.responseEnd - e.responseStart});
// the phases whose length is zero for a hit by the nature of a hit; the time to read the body (response) is not one of them
const STRUCTURAL = ['redirect', 'domainLookup', 'connect', 'requestToResponse'];
window.probe = {
  estimate: async () => { const e = await navigator.storage.estimate(); return {usage: e.usage, quota: e.quota}; },
  fetchOne: async (path) => (await (await fetch(path)).arrayBuffer()).byteLength,
  fetchAll: async (paths) => (await Promise.all(paths.map(path => window.probe.fetchOne(path)))).reduce((a, b) => a + b, 0),
  entries: (path) => performance.getEntriesByName(new URL(path, location.href).href).map(e => {
    const p = phases(e);
    return {transferSize: e.transferSize, encodedBodySize: e.encodedBodySize, decodedBodySize: e.decodedBodySize, phases: p,
            zero_phases: STRUCTURAL.filter(name => p[name] === 0), duration: e.responseEnd - e.startTime};
  }),
};
</script>"""

#: (b): true once the load event has begun and the page has the entry of each of its ``count`` scripts (the entry of a script can come after the event of the page).
READY_JS = """(() => {
  const nav = performance.getEntriesByType('navigation')[0];
  return nav.loadEventStart > 0 && performance.getEntriesByType('resource').filter(e => e.name.includes(%(marker)s)).length >= %(count)d;
})()"""

#: (b): what a load is, as the page reads it. ``durations`` are ``responseEnd - responseStart`` of each script, ``sizes`` the distinct ``encodedBodySize`` (one value when the 100 are alike).
LOAD_JS = """(() => {
  const nav = performance.getEntriesByType('navigation')[0];
  const res = performance.getEntriesByType('resource').filter(e => e.name.includes(%(marker)s));
  return {load: nav.loadEventStart, count: res.length, sizes: [...new Set(res.map(e => e.encodedBodySize))].sort((a, b) => a - b),
          durations: res.map(e => e.responseEnd - e.responseStart)};
})()"""

_LETTERS = bytes(97 + value % 26 for value in range(256))


def _noise(index: int) -> bytes:
    """1 MiB of bytes that nothing compresses, from a fixed seed."""
    return random.Random(SEED + index).randbytes(MIB)


def _comment(index: int, size: int) -> bytes:
    """A JavaScript comment of exactly ``size`` bytes (letters from a fixed seed): a script that the browser reads, runs and has nothing to run in."""
    return b"/*" + random.Random(SEED + index).randbytes(size - 4).translate(_LETTERS) + b"*/"


def _scripts_page(kind: str) -> str:
    tags = "".join('<script src="/script-%s/%d.js"></script>' % (kind, i) for i in range(BODIES))
    return "<!doctype html><meta charset=utf-8><title>%s</title><body>%s</body>" % (kind, tags)


class _Site:
    """The one local server of the twin: both browsers load from the same origin (``127.0.0.1`` and a port the system gives), so the storage the page reads is the storage of one origin.

    ``seen(kind)`` is how many requests arrived for the first segment of a path (``cached.bin``, ``body``, ``script-big``, ``script-small``, ``page-a``...)."""

    def __init__(self) -> None:
        self._seen: Counter = Counter()
        self._lock = threading.Lock()
        self._server: Optional[LocalServer] = None
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                path = urlsplit(self.path).path
                status, ctype, cache, body = site._answer(path)
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", cache)
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:         # the browser closed the connection (a tab that was closed)
                    pass

        self._handler = Handler

    def _answer(self, path: str) -> Tuple[int, str, str, bytes]:
        """``(status, content type, Cache-Control, body)`` of a path; the request is counted by its first segment."""
        kind, _, rest = path.lstrip("/").partition("/")
        with self._lock:
            self._seen[kind] += 1
        number = rest.split(".", 1)[0]
        index = int(number) if number.isdigit() else -1
        if path == "/page-a":
            return 200, HTML, "no-store", PAGE_A.encode("utf-8")
        if path == "/page-big":
            return 200, HTML, "no-store", _scripts_page("big").encode("utf-8")
        if path == "/page-small":
            return 200, HTML, "no-store", _scripts_page("small").encode("utf-8")
        if path == CACHED:
            return 200, "application/octet-stream", "max-age=3600", random.Random(SEED).randbytes(CACHED_BYTES)
        if kind == "body" and index in range(BODIES):
            return 200, "application/octet-stream", "no-store", _noise(index)
        if kind == "script-big" and index in range(BODIES):
            return 200, "text/javascript", "no-store", _comment(index, MIB)
        if kind == "script-small" and index in range(BODIES):
            return 200, "text/javascript", "no-store", _comment(index, SMALL_BYTES)
        return 404, "text/plain", "no-store", b""

    def seen(self, kind: str) -> int:
        with self._lock:
            return self._seen[kind]

    def url(self, path: str) -> str:
        assert self._server is not None
        return "http://%s:%d%s" % (HOST, self._server.server_address[1], path)

    def __enter__(self) -> "_Site":
        self._server = LocalServer((HOST, 0), self._handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
#  What a browser is asked, the same on both
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
def _until(driver: Driver, condition: Callable[[], Any], what: str) -> None:
    """Until ``condition()``, looking again after a short pump of the driver, for ``DEADLINE_S``; red when it never holds (the deadline is the only clock the verdict reads)."""
    if not wait_until(condition, DEADLINE_S, lambda: driver.wait_for_timeout(100)):
        raise AssertionError("%s did not happen within %d s" % (what, DEADLINE_S))


def _settle(driver: Driver, expression: str, what: str) -> Any:
    """The value an async JavaScript expression of the top document settles to. The page keeps the outcome of the promise in ``window.__settled`` and the driver looks until it is there: the
    wait is on the promise, and the same on a client that awaits a promise and on Marionette's synchronous script."""
    driver.eval("(window.__settled = null, Promise.resolve().then(() => %s).then(ok => { window.__settled = {ok}; }, e => { window.__settled = {error: String(e)}; }), true)" % expression)
    _until(driver, lambda: driver.eval("window.__settled") is not None, what)
    settled = driver.eval("window.__settled")
    if "error" in settled:
        raise AssertionError("%s failed in the page: %s" % (what, settled["error"]))
    return settled["ok"]


def _handles(answer: Any) -> List[str]:
    return answer if isinstance(answer, list) else answer["value"]


@contextlib.contextmanager
def _fresh_page(driver: Driver) -> Iterator[Driver]:
    """A page of its own for the steps of the block, closed at its end: a new page of the client on ours, a new tab (selected) of the same Marionette session on retail."""
    if driver.kind == "ours":
        page = driver.page.context.new_page()       # type: ignore[attr-defined]
        try:
            yield PlaywrightDriver(page, driver.chrome)
        finally:
            page.close()
        return
    session = driver.session                        # type: ignore[attr-defined]
    opened = session.call("content", "WebDriver:NewWindow", {"type": "tab", "focus": True})["handle"]
    session.call("content", "WebDriver:SwitchToWindow", {"handle": opened, "name": opened, "focus": True})
    try:
        yield driver
    finally:
        left = _handles(session.call("content", "WebDriver:CloseWindow", {}))
        session.call("content", "WebDriver:SwitchToWindow", {"handle": left[0], "name": left[0], "focus": True})


def _hit(driver: Driver, n: int) -> Dict[str, Any]:
    """The Resource Timing entry of the ``n``-th fetch of ``/cached.bin`` (the first fetch fills the cache), once the page has it."""
    read = "window.probe.entries(%s)" % json.dumps(CACHED)
    _until(driver, lambda: len(driver.eval(read)) >= n, "the Resource Timing entry of fetch %d of %s" % (n, CACHED))
    return driver.eval(read)[n - 1]


def _hits(driver: Driver, first: int) -> List[Dict[str, Any]]:
    """``CACHE_HITS`` fetches of ``/cached.bin``, one after the other, and the entry of each: the fetches number ``first``, ``first + 1``..."""
    out: List[Dict[str, Any]] = []
    for n in range(first, first + CACHE_HITS):
        _settle(driver, "window.probe.fetchOne(%s)" % json.dumps(CACHED), "fetch %d of %s" % (n, CACHED))
        out.append(_hit(driver, n))
    return out


def _held(site: _Site, driver: Driver) -> Dict[str, Any]:
    """(a): in one page, ``estimate()`` and ``CACHE_HITS`` hits of ``/cached.bin`` before and after 100 responses of 1 MiB, and what the server and the page counted."""
    asked = site.seen("cached.bin")
    driver.goto(site.url("/page-a"))
    before = _settle(driver, "window.probe.estimate()", "storage.estimate() before the bodies")
    _settle(driver, "window.probe.fetchOne(%s)" % json.dumps(CACHED), "the first fetch of %s" % CACHED)      # fills the cache: no hit
    hits_before = _hits(driver, 2)
    requests_before = site.seen("cached.bin") - asked
    served = site.seen("body")
    received = _settle(driver, "window.probe.fetchAll(%s)" % json.dumps(["/body/%d.bin" % i for i in range(BODIES)]), "the fetch of %d bodies of 1 MiB" % BODIES)
    served = site.seen("body") - served
    after = _settle(driver, "window.probe.estimate()", "storage.estimate() after the bodies")
    hits_after = _hits(driver, 2 + CACHE_HITS)
    return {"estimate": {"before": before, "after": after},
            "cache_hit": {"before": hits_before, "after": hits_after},
            "cached_requests": {"before": requests_before, "after": site.seen("cached.bin") - asked},
            "bodies": {"asked": BODIES, "served": served, "received": received}}


def _load(site: _Site, driver: Driver, kind: str) -> Dict[str, Any]:
    """(b): one load of the page with 100 scripts of ``kind`` (``small`` or ``big``) in a page of its own: the load event and the entry of each script, as the page reads them."""
    marker = json.dumps("/script-%s/" % kind)
    driver.goto(site.url("/page-%s" % kind))
    _until(driver, lambda: driver.eval(READY_JS % {"marker": marker, "count": BODIES}), "the load event and the %d entries of the %s scripts" % (BODIES, kind))
    return driver.eval(LOAD_JS % {"marker": marker})


def _statistics(rounds: List[Dict[str, Any]], cache_hit: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """``x`` and ``y`` of the module docstring, and the median of the durations of the hits of each stage, with what they come from. A load with no script (it is a problem of the record, named by
    ``_own_problems``) has no median: nan."""
    load_diffs = [row["big"]["load"] - row["small"]["load"] for row in rounds]
    y_by_round = [statistics.median(row["big"]["durations"]) if row["big"]["durations"] else float("nan") for row in rounds]
    hit_durations = {stage: [hit["duration"] for hit in cache_hit[stage]] for stage in STAGES}
    return {"load_diffs": load_diffs, "x": statistics.median(load_diffs), "y_by_round": y_by_round, "y": statistics.median(y_by_round),
            "hit_durations": hit_durations, "hit": {stage: statistics.median(values) for stage, values in hit_durations.items()}}


def _measure(site: _Site, driver: Driver) -> Dict[str, Any]:
    """Everything one browser is asked: the scales (as every twin records them), (a) in a page of its own, and the rounds of (b), each load in a page of its own."""
    record: Dict[str, Any] = {"scales": driver.scales()}
    with _fresh_page(driver) as page:
        record.update(_held(site, page))
    rounds: List[Dict[str, Any]] = []
    for _ in range(ROUNDS):
        row: Dict[str, Any] = {}
        for kind in ("small", "big"):               # the control first
            with _fresh_page(driver) as page:
                row[kind] = _load(site, page, kind)
        rounds.append(row)
    record["rounds"] = rounds
    record["statistics"] = _statistics(rounds, record["cache_hit"])
    return record


def _twin(firefox_binary: str, measure: Callable[[Driver], Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """``(retail's record, ours)``: retail Firefox 159 first, closed with its whole tree, then ours. A retail that cannot be driven is BROKEN CONTROL, not a finding about ours."""
    executable = retail_executable()
    try:
        with RetailSession(executable, CASES[CASE][0]) as session:
            retail = measure(RetailDriver(session))
    except BrokenControl:
        raise
    except Exception as exc:        # noqa: BLE001  whatever stops the reference stops no finding about ours
        raise BrokenControl("BROKEN CONTROL, no finding about ours: retail Firefox 159 could not be driven through the steps of %s: %s: %s" % (CASE, type(exc).__name__, exc)) from exc
    with launch_case(firefox_binary, CASE, extra_args=MARIONETTE_ARGS, extra_prefs={"marionette.port": 0}) as browser:
        context = browser.new_context()     # the pages of the steps come from a context of browser.new_context(): the context of browser.new_page() refuses more pages, as on stock
        page = context.new_page()       # first: the window the chrome session below waits for
        chrome = Chrome(page)
        try:
            ours = measure(PlaywrightDriver(page, chrome))
        finally:
            chrome.close()
    return retail, ours


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
#  The verdict
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
def _own_problems(record: Dict[str, Any]) -> List[str]:
    """What is wrong with the record of ONE browser, whatever the other reads: the readings the comparison rests on."""
    out: List[str] = []
    estimate = record["estimate"]
    if estimate["before"] != estimate["after"]:
        out.append("storage.estimate() moved while the bodies were held: before %r, after %r" % (estimate["before"], estimate["after"]))
    bodies = record["bodies"]
    if bodies["served"] != BODIES or bodies["received"] != BODIES * MIB:
        out.append("the page asked for %d bodies of 1 MiB: the server saw %d requests and the page received %d bytes (%d expected)" % (BODIES, bodies["served"], bodies["received"], BODIES * MIB))
    for stage, requests in record["cached_requests"].items():
        if requests != 1:
            out.append("the server saw %d requests for %s %s the bodies, for fetches that the cache must answer after the first (it must see ONE for all of them)" % (requests, CACHED, stage))
    for stage in STAGES:
        if len(record["cache_hit"][stage]) != CACHE_HITS:
            out.append("the page read %d cache hits of %s %s the bodies (%d expected)" % (len(record["cache_hit"][stage]), CACHED, stage, CACHE_HITS))
    for number, row in enumerate(record["rounds"]):
        if row["big"]["count"] != BODIES or row["big"]["sizes"] != [MIB]:
            out.append("round %d, LARGE page: %d script entries of encodedBodySize %r (%d of %d expected)" % (number, row["big"]["count"], row["big"]["sizes"], BODIES, MIB))
        if row["small"]["count"] != BODIES:
            out.append("round %d, SMALL page: %d script entries (%d expected)" % (number, row["small"]["count"], BODIES))
    return out


def _spread(values: List[float]) -> float:
    return max(values) - min(values)


def _compare(retail: Dict[str, Any], ours: Dict[str, Any]) -> List[str]:
    """Ours against retail: the readings that must be the same, then the two limits of the time of a load, which are measured in this run from retail's own rounds."""
    out: List[str] = []
    for stage in STAGES:
        usage_retail, usage_ours = retail["estimate"][stage]["usage"], ours["estimate"][stage]["usage"]
        if usage_ours != usage_retail:
            out.append("storage.estimate().usage %s the bodies: ours %r, retail %r" % (stage, usage_ours, usage_retail))
        for number, (entry_retail, entry_ours) in enumerate(zip(retail["cache_hit"][stage], ours["cache_hit"][stage]), 1):
            for field in HIT_FIELDS:
                if entry_ours[field] != entry_retail[field]:
                    out.append("hit %d of %s %s the bodies reads %s %r on ours and %r on retail" % (number, CACHED, stage, field, entry_ours[field], entry_retail[field]))
        hit_retail, hit_ours = retail["statistics"]["hit"][stage], ours["statistics"]["hit"][stage]
        spread_hit = _spread(retail["statistics"]["hit_durations"][stage])
        if hit_ours > hit_retail + spread_hit:
            out.append("the duration (responseEnd - startTime) of a cache hit of %s %s the bodies, the median of %d hits: ours %.3f ms, retail %.3f ms; retail's own hits range over %.3f ms, "
                       "so ours may be at most %.3f ms" % (CACHED, stage, CACHE_HITS, hit_ours, hit_retail, spread_hit, hit_retail + spread_hit))
    x_retail, x_ours = retail["statistics"]["x"], ours["statistics"]["x"]
    spread_x = _spread(retail["statistics"]["load_diffs"])
    if x_ours > x_retail + spread_x:
        out.append("x, the median of load_LARGE - load_SMALL over %d rounds: ours %.1f ms, retail %.1f ms; retail's own rounds range over %.1f ms, so ours may be at most %.1f ms"
                   % (ROUNDS, x_ours, x_retail, spread_x, x_retail + spread_x))
    y_retail, y_ours = retail["statistics"]["y"], ours["statistics"]["y"]
    spread_y = _spread(retail["statistics"]["y_by_round"])
    if y_ours > y_retail + spread_y:
        out.append("y, the median over the rounds of the median of responseEnd - responseStart of the 100 scripts of 1 MiB: ours %.1f ms, retail %.1f ms; retail's own rounds range over %.1f ms, "
                   "so ours may be at most %.1f ms" % (y_ours, y_retail, spread_y, y_retail + spread_y))
    return out


def _verdict(case: str, retail: Dict[str, Any], ours: Dict[str, Any]) -> str:
    """The message of a twin that is red, or empty. BrokenControl when the reference itself does not give the readings the comparison needs."""
    control = _own_problems(retail)
    if control:
        raise BrokenControl("BROKEN CONTROL, no finding about ours: retail Firefox 159 does not give what a reference of this twin must give:\n  %s%s"
                            % ("\n  ".join(control), both(case, retail, ours, "retail")))
    problems = ["ours: " + problem for problem in _own_problems(ours)] + _compare(retail, ours)
    if not problems:
        return ""
    return ("%s: what a page reads while the client holds the bodies of its responses is not what retail Firefox 159 reads:\n  %s%s"
            % (case, "\n  ".join(problems), both(case, retail, ours, "retail")))


def _keep(name: str, record: Dict[str, Any]) -> Optional[Path]:
    """The two records with every raw time, in the folder the e2e jobs upload (``$RUNNER_TEMP/invpw-evidence/<name>.json``); None off a runner. A failed write never replaces the verdict."""
    runner = os.environ.get("RUNNER_TEMP")
    if not runner:
        return None
    path = Path(runner) / EVIDENCE_FOLDER / (name + ".json")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        return None
    return path


@pytest.mark.wall_clock       # the verdict reads durations of loads: the e2e run gives such a test the machine alone
def test_the_bodies_the_client_holds_leave_what_a_page_reads_as_on_retail(firefox_binary, monkeypatch, request):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads of the twins (the scales)
    with _Site() as site:
        retail, ours = _twin(firefox_binary, lambda driver: _measure(site, driver))
    _keep(request.node.name, {"case": CASE, "retail": retail, "ours": ours})
    message = _verdict(CASE, retail, ours)
    assert not message, message
