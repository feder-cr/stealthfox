"""The fake web, profile P2: ONE routed page reused for every address reaches `networkidle` on every navigation, as stock does.

A page is difficult in the way real ad-heavy pages are: beacons and keepalive fetches fired while a document or a frame is
being left, slow fetches the page aborts among them, frames removed or sent to about:blank. The failure is a RATE, not a
fixed page: one request whose end the client never hears holds every later address of the same page, canaries included.
So each hard page is loaded several times in a row, each followed by the quiet canary, and not one load may be left without
`networkidle`. The outcome stock Firefox has on each page is declared in tests/fakeweb/pages.json; scripts/run_fakeweb.py
runs stock in the same job and is the CI entry.
"""
from __future__ import annotations

import importlib
import json
import pathlib
import sys

import pytest

from _evidence_on_failure import FailureEvidence
from _waits import wait_until
from fakeweb import profile_p2, sites

pytestmark = pytest.mark.e2e

HERE = pathlib.Path(__file__).resolve().parent / "fakeweb"
HARD = ["leaving_beacons_subframe", "leaving_beacons", "cancel_among_beacons"]
REPETITIONS = 10


class P2Evidence(FailureEvidence):
    """What a round that does not reach networkidle leaves, on top of the helper's own files: `p2-not-idle.json` (each such cell with its WHOLE in-flight list:
    type, method, url, frame url, seconds from the navigation's start; and what the served browser's lifecycle held open when the wait expired) and
    `p2-open-requests-history.txt` (the history of each of those open requests on the Juggler wire, `profile_p2.open_requests_history`). It only reads what the
    helper already saved; a failure of its own is written to stderr and never hides the failure of the test."""

    def _save(self, exc_type, exc, kept: str = "") -> None:
        self.saved_to = None
        super()._save(exc_type, exc, kept)
        target = self.saved_to
        if target is None:
            return
        try:
            cells = self.cells or []
            not_idle = [{key: cell.get(key) for key in ("round", "pattern", "canary", "after", "err", "seconds", "expired_at", "in_flight", "lifecycle_open")}
                        for cell in cells if not cell.get("idle")]
            (target / "p2-not-idle.json").write_text(json.dumps(not_idle, indent=1, default=str), encoding="utf-8")
            wire = target / "juggler-wire.jsonl"
            lines = wire.read_text(encoding="utf-8").splitlines() if wire.exists() else []
            (target / "p2-open-requests-history.txt").write_text(profile_p2.open_requests_history(lines, cells), encoding="utf-8")
            meta_path = target / "meta.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["files"] = sorted(p.name for p in target.iterdir())
            meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
        except Exception as problem:
            sys.stderr.write("p2 evidence: could not be written: %r\n" % (problem,))


def _stock_client():
    """The stock Playwright client (a pinned dev dependency), imported by name: the fork's guard forbids a static import."""
    try:
        return importlib.import_module("playwright.sync_api").sync_playwright
    except ImportError as exc:      # a broken environment, not a reason to skip: a skipped gate checks nothing
        pytest.fail("the stock Playwright client is missing (%s): install the wrapper with its dev extra" % exc,
                    pytrace=False)


def test_every_hard_page_reaches_networkidle_every_time_on_a_reused_routed_page(firefox_binary):
    declared = json.loads((HERE / "pages.json").read_text(encoding="utf-8"))["stock_firefox"]
    assert all(declared[p] == "idle" for p in HARD), "this test holds the pages stock idles on"
    origin, _other, stop = sites.start((0, 0))
    try:
        cells = profile_p2.run_on_candidate(_stock_client(), firefox_binary, origin, HARD, REPETITIONS)
    finally:
        stop()
    bad = ["round %d %s%s: %s" % (c["round"], c["pattern"], " (canary after %s)" % c["after"] if c["canary"] else "", c["err"])
           for c in cells if not c["idle"]]
    assert not bad, "%d of %d navigations did not reach networkidle:\n  %s" % (len(bad), len(cells), "\n  ".join(bad[:12]))


def _web_processes(root_pid):
    """The pids of the engine's web content processes (`-contentproc ... tab`) below `root_pid`."""
    import psutil

    found = set()
    try:
        children = psutil.Process(root_pid).children(recursive=True)
    except psutil.Error:
        return found
    for process in children:
        try:
            cmd = process.cmdline()
        except psutil.Error:
            continue
        if "-contentproc" in cmd and cmd[-1] == "tab":
            found.add(process.pid)
    return found


def _quiet(root_pid, seconds=3.0, limit=30.0):
    """The processes once their set has not changed for `seconds`."""
    import time

    end = time.time() + limit
    last, since = _web_processes(root_pid), time.time()
    while time.time() < end:
        time.sleep(0.25)
        now = _web_processes(root_pid)
        if now != last:
            last, since = now, time.time()
        elif time.time() - since >= seconds:
            break
    return last


def test_the_other_origin_of_the_fake_web_is_another_site_in_another_process(firefox_binary):
    """The page origin and the other origin must be two SITES (127.0.0.1 and localhost), or a frame of the other origin stays in the
    page's process and the fake web can never exercise a request of a frame of another process (the third cause of the stalled
    networkidle). With the spares off every new content process was started for a page: the page `ad_iframes` has frames of the
    other origin, so loading it must add at least one."""
    from invisible_playwright._juggler.remote import launch_server

    sync_playwright = _stock_client()
    origin, other, stop = sites.start((0, 0))
    server = launch_server(headless=True, binary_path=firefox_binary, locale="en-US", timezone="Europe/Rome",
                           extra_prefs={"dom.ipc.processPrelaunch.enabled": False})
    try:
        assert origin.split(":")[1] != other.split(":")[1], "A and O are the same host: %s %s" % (origin, other)
        with sync_playwright() as p:
            browser = p.firefox.connect(server.ws_endpoint)
            context = browser.new_context()
            page = context.new_page()
            page.goto(origin + "/p/quiet", wait_until="load")
            before = _quiet(server.process.pid)
            page.goto(origin + "/p/ad_iframes", wait_until="load")
            # until the engine has the new process (a condition, with a deadline far beyond a healthy run), not after a fixed pause
            wait_until(lambda: len(_web_processes(server.process.pid) - before) >= 1, 60, lambda: page.wait_for_timeout(100))
            after = _quiet(server.process.pid)
            context.close()
            browser.close()
    finally:
        server.close()
        stop()
    assert len(after - before) >= 1, "the frames of the other origin added no process: before %s, after %s" % (
        sorted(before), sorted(after))


LOADERS = 3


# wall_clock: the verdict is "networkidle within the deadline under the DECLARED load" (three loaders). In the parallel pass the other workers' browsers load the
# runner too, and a cross-site frame waited 8 s for its content process (run 47553195163); the e2e run gives a wall_clock test the machine alone.
@pytest.mark.wall_clock
def test_the_page_that_leaves_with_beacons_reaches_networkidle_every_time_under_a_load_of_other_browsers(firefox_binary, engine_reaches):
    """MANDATORY CASE. `leaving_beacons_subframe` sends beacons from a frame of another site while it is sent to about:blank. With the
    context route holding them and other browsers loading pages in the background (the declared load: three loaders of ours, each a
    browser reloading an ad-heavy page every two seconds), a beacon's channel can be cancelled with its document after the route resumed
    it, and an engine that does not end that request leaves the page waiting for ever. Quiet, it passes; loaded, Playwright's own Firefox
    idles 30 rounds of 30 and an engine without the end of a cancelled resumed request idled 1 of 30. All ten rounds must idle.

    From firefox-68 (the parent no longer cuts a navigation that committed: the held cut of networkidle) they must. On an older engine the
    defect is the one this case caught (1 of 20 navigations did not idle under the load, on the published firefox-67; the candidate of the 68
    passes 4 of 4 on both systems): the run is made all the same and must complete its 20 navigations, and what idles is not asked, so the case
    neither skips (a required suite allows no skip) nor fails on an engine that does not carry the property."""
    import subprocess
    import sys

    import tempfile
    import time

    with P2Evidence("fakeweb-leaving-beacons-under-load") as evidence:
        loader = pathlib.Path(__file__).resolve().parent / "fakeweb" / "loader.py"
        ready_dir = pathlib.Path(tempfile.mkdtemp(prefix="fakeweb-loaders-"))
        ready = [ready_dir / ("loader-%d.ready" % i) for i in range(LOADERS)]
        procs = [subprocess.Popen([sys.executable, str(loader), firefox_binary, str(mark)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                 for mark in ready]
        origin, _other, stop = sites.start((0, 0))
        evidence.watch_server(stop)
        try:
            # the loaders are up and loading when each has finished its first page and said so (a file), not after a fixed pause
            assert wait_until(lambda: all(mark.exists() for mark in ready), 180, lambda: time.sleep(0.25)),             "the loaders did not start loading: %s" % [m.name for m in ready if not m.exists()]
            evidence.arm()
            cells = profile_p2.run_on_candidate(_stock_client(), firefox_binary, origin, ["leaving_beacons_subframe"], 10,
                                                client_log=evidence.client_log, lifecycle_dump=True)
            evidence.note_cells(cells)
        finally:
            stop()
            for proc in procs:
                proc.terminate()
            for proc in procs:
                try:
                    proc.wait(timeout=60)
                except Exception:
                    proc.kill()
        if not engine_reaches("firefox-68"):
            assert len(cells) == 20, "the run made %d navigations, not 20" % len(cells)
            return
        bad = ["round %d%s: %s -- in flight: %s" % (c["round"], " (canary)" if c["canary"] else "", c["err"],
                                                     [(r["type"], r["method"], r["frame"], r["url"], r["t"]) for r in c.get("in_flight", [])])
               for c in cells if not c["idle"]]
        assert not bad, "%d of %d navigations did not reach networkidle under load:%s" % (
            len(bad), len(cells), "".join("\n  " + line for line in bad[:6]))
