"""HUNT input-74 (a diagnostic of the branch ``hunt/input-74``, never merged): where a mouse event of the page lands, in a rare Windows e2e red.

Two reds were seen on Windows only, under four xdist workers:

  * A, ``test_input_reaches_the_top_and_a_frame_of_another_site_at_every_scale_e2e.py`` (1920x1080-dpr1.0, top document, hover at (130, 40)): the page heard
    ``mouseover@hover (130,40)``, ``mousemove@hover (130,40)`` and a third, stray ``mouseover`` at (130,6), 34 CSS px above the point sent, with no ``mousemove``;
    ``hover`` did not match ``:hover``;
  * B, ``test_a_popup_of_a_link_reaches_the_client_e2e.py::test_a_popup_reaches_an_in_process_client[#xopen-noopener-routed]``: ``Page.click: the action went
    out but did not reach the element: mouseup landed on html``.

This file repeats both, the same page, sites, launch, waits, order and checks, and keeps everything a reader needs to place the stray event:

  * every mouse, pointer, wheel, resize, scroll, focus, blur and visibility event of every document, with the time the page stamped it (epoch ms), where it landed
    (client and screen coordinates), the window geometry at that moment, and the times of the test process (``time.time()`` and ``time.perf_counter()``) at the
    launch, at the end of ``goto`` and before and after every mouse call of the client;
  * the engine's own log of the mouse boundary events (``MOZ_LOG``), through ``FailureEvidence`` (a red trial, or a green one with an anomaly, saves it);
  * one json line per trial, green or red, in ``$RUNNER_TEMP/input-hunt/<worker>.jsonl``.

Trial A does not stop at its first failed check: every check is run, each failure is recorded with its message, and the trial is red at the end. A "stray" is a mouse
or pointer event (not the wheel) whose ``clientX/Y`` is not a point the trial asked for in that document: CLICK, HOVER, DRAG, DRAG_TO, SCROLL, or a point of the
segment DRAG -> DRAG_TO (0.5 px of tolerance on the segment only). Resize and visibilitychange are anomalies too; so is a blur, except the one the top document hears when the
click goes into the frame. Strays and anomalies are looked for in EVERY trial, the green ones included.

``HUNT_REPS_A`` (default 3) and ``HUNT_REPS_B`` (default 1) are the repetitions of each case of A and of each opener (plain and routed) of B.
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
from _evidence_on_failure import FailureEvidence
from _fission_frames import Sites, wait_frame
from _servers import LocalServer
from _window_origin import CASES, DEADLINE_S, launch_case, wait_for

import test_a_popup_of_a_link_reaches_the_client_e2e as popup_test
import test_input_reaches_the_top_and_a_frame_of_another_site_at_every_scale_e2e as input_test

pytestmark = pytest.mark.e2e

REPS_A = int(os.environ.get("HUNT_REPS_A", "3"))
REPS_B = int(os.environ.get("HUNT_REPS_B", "1"))
MOZ_LOG = "timestamp,sync,MouseBoundaryEvents:3,PointerBoundaryEvents:3"
#: The tolerance of a point of the drag, on the segment only; every other point of a trial is compared exactly.
SEGMENT_TOLERANCE = 0.5
MOUSE_TYPES = ("click", "mouseover", "mouseout", "mousedown", "mousemove", "mouseup", "pointerover", "pointerout", "pointermove", "pointerdown", "pointerup")
CLICK, HOVER, DRAG, DRAG_TO, SCROLL, FRAME_AT = input_test.CLICK, input_test.HOVER, input_test.DRAG, input_test.DRAG_TO, input_test.SCROLL, input_test.FRAME_AT
#: The frame's place and size in the top document (CSS px): the top document hears the pointer that goes through it into the frame.
FRAME_RECT = (FRAME_AT[0], FRAME_AT[1], 500, 240)

#: The recording of a document: ``window.__ev`` is the list the checks of test A read and clear; ``window.__all`` keeps everything, in order.
RECORDER = """<script>
window.__ev = []; window.__all = [];
(function () {
  const idOf = e => { const t = e.target; if (!t || t.nodeType !== 1) return null; const n = t.closest ? t.closest('[id]') : null; return n ? n.id : t.tagName.toLowerCase(); };
  const base = e => ({t: e.type, id: idOf(e), cx: e.clientX, cy: e.clientY, sx: e.screenX, sy: e.screenY, trusted: e.isTrusted, buttons: e.buttons,
                      ts: performance.timeOrigin + e.timeStamp, iw: innerWidth, ih: innerHeight});
  const geo = r => { r.ow = outerWidth; r.oh = outerHeight; r.mx = window.mozInnerScreenX; r.my = window.mozInnerScreenY; r.scx = screenX; r.scy = screenY; r.dpr = devicePixelRatio; return r; };
  const keep = r => { window.__all.push(r); window.__ev.push(r); };
  for (const t of ['click', 'mouseover', 'mouseout', 'mousedown', 'mousemove', 'mouseup', 'wheel', 'pointerover', 'pointerout', 'pointermove', 'pointerdown', 'pointerup'])
    document.addEventListener(t, e => keep(base(e)), true);
  for (const t of ['resize', 'scroll', 'focus', 'blur'])
    window.addEventListener(t, e => { if (t === 'scroll' || e.target === window || e.target === document) keep(geo(base(e))); }, true);
  document.addEventListener('visibilitychange', e => keep(geo(base(e))), true);
})();
</script>"""

#: The pages of test A, with their own recording script (the one of the original file) taken out and the recorder put in its place.
TOP = re.sub(r"<script>.*?</script>", lambda _m: RECORDER, input_test.TOP, count=1, flags=re.S)
FRAME = re.sub(r"<script>.*?</script>", lambda _m: RECORDER, input_test.FRAME, count=1, flags=re.S)
assert "%" not in RECORDER and TOP != input_test.TOP and FRAME != input_test.FRAME


# ------------------------------------------------------------------------------------------------------------------ the record of a trial
class _Records:
    """What ``FailureEvidence.note_records`` reads: ``lock`` and ``records``."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.records: List[Dict[str, Any]] = []


class Trial:
    def __init__(self, kind: str, trial_id: str, **fields: Any) -> None:
        self.line: Dict[str, Any] = {"trial": trial_id, "kind": kind, "outcome": "running", "failed_checks": [], "anomalies": [], "py": [], "worker": _worker()}
        self.line.update(fields)
        self.state = _Records()
        self.t0 = time.perf_counter()

    def stamp(self, label: str, **extra: Any) -> None:
        entry = {"label": label, "t": time.time(), "m": time.perf_counter()}
        entry.update(extra)
        self.line["py"].append(entry)

    def events(self, doc_name: str, records: List[Dict[str, Any]]) -> None:
        with self.state.lock:
            self.state.records.extend(dict(r, doc=doc_name) for r in records)
        self.line.setdefault("events", {})[doc_name] = records

    def finish(self, outcome: str, error: str = "") -> None:
        self.line["outcome"] = outcome
        if error:
            self.line["error"] = error[:3000]
        self.line["duration_s"] = round(time.perf_counter() - self.t0, 3)
        with self.state.lock:
            self.state.records.extend(dict(r, doc="py") for r in self.line["py"])

    def write(self) -> None:
        folder = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "input-hunt"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / ("%s.jsonl" % _worker()), "a", encoding="utf-8") as out:
                out.write(json.dumps(self.line, default=str) + "\n")
        except Exception as problem:         # a hunt that cannot write its line still runs the trial
            import sys
            sys.stderr.write("hunt: the line of %s was not written: %r\n" % (self.line.get("trial"), problem))


def _worker() -> str:
    return os.environ.get("PYTEST_XDIST_WORKER") or "main"


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-")


def _notification_appended(evidence: FailureEvidence) -> bool:
    """True when the engine's trace of this trial (any ``*.jsonl`` under ``evidence.trace_dir``) holds a ``diag-notification`` record: the chrome appended a notification."""
    try:
        for path in evidence.trace_dir.rglob("*.jsonl"):
            if "diag-notification" in path.read_text(encoding="utf-8", errors="replace"):
                return True
    except OSError:
        pass
    return False


class TimedMouse:
    """``page.mouse`` of the client, with the time of the test process before and after every call."""

    def __init__(self, mouse, trial: Trial) -> None:
        self._mouse, self._trial = mouse, trial

    def __getattr__(self, name: str):
        target = getattr(self._mouse, name)
        if not callable(target):
            return target

        def call(*args, **kwargs):
            self._trial.stamp("mouse.%s:before" % name, args=list(args), kwargs=kwargs)
            try:
                return target(*args, **kwargs)
            finally:
                self._trial.stamp("mouse.%s:after" % name)
        return call


class TimedPage:
    """The page of the client, with ``mouse`` timed and the calls that move the test timed; every other attribute is the page's own."""

    LOGGED = ("goto", "click", "expect_popup")

    def __init__(self, page, trial: Trial) -> None:
        self._page, self._trial = page, trial
        self.mouse = TimedMouse(page.mouse, trial)

    def __getattr__(self, name: str):
        target = getattr(self._page, name)
        if name not in self.LOGGED:
            return target

        def call(*args, **kwargs):
            self._trial.stamp("page.%s:before" % name, args=[str(a)[:200] for a in args])
            try:
                return target(*args, **kwargs)
            finally:
                self._trial.stamp("page.%s:after" % name)
        return call


# ------------------------------------------------------------------------------------------------------------------ reading a document
def _all_events(doc) -> List[Dict[str, Any]]:
    try:
        return doc.evaluate("() => window.__all")
    except Exception as problem:
        return [{"t": "unreadable", "error": repr(problem)[:300]}]


def _mark(doc, name: str) -> None:
    try:
        doc.evaluate("(n) => { window.__all.push({t: 'marker', name: n, ts: performance.timeOrigin + performance.now()}); }", name)
    except Exception:
        pass


SNAPSHOT = """(points) => {
  const label = n => n ? (n.id || n.tagName.toLowerCase()) : null;
  const hover = document.getElementById('hover');
  return {iw: innerWidth, ih: innerHeight, ow: outerWidth, oh: outerHeight, mx: window.mozInnerScreenX, my: window.mozInnerScreenY, scx: screenX, scy: screenY,
          dpr: devicePixelRatio, visibility: document.visibilityState, focused: document.hasFocus(),
          at: points.map(p => [p[0], p[1], label(document.elementFromPoint(p[0], p[1]))]),
          hover_list: Array.from(document.querySelectorAll(':hover')).map(label), hover_matches_now: hover ? hover.matches(':hover') : null};
}"""


def _snapshot(doc, points) -> Dict[str, Any]:
    try:
        return doc.evaluate(SNAPSHOT, [list(p) for p in points])
    except Exception as problem:
        return {"error": repr(problem)[:300]}


def _distance_to_segment(point: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    u = 0.0 if length2 == 0 else max(0.0, min(1.0, ((point[0] - ax) * dx + (point[1] - ay) * dy) / length2))
    return math.hypot(point[0] - (ax + u * dx), point[1] - (ay + u * dy))


def _requested(cx, cy) -> bool:
    if cx is None or cy is None:
        return False
    if any((cx, cy) == p for p in (CLICK, HOVER, DRAG, DRAG_TO, SCROLL)):
        return True
    return _distance_to_segment((cx, cy), DRAG, DRAG_TO) <= SEGMENT_TOLERANCE


def _in_frame_rect(cx, cy) -> bool:
    return FRAME_RECT[0] <= cx <= FRAME_RECT[0] + FRAME_RECT[2] and FRAME_RECT[1] <= cy <= FRAME_RECT[1] + FRAME_RECT[3]


def anomalies_of(doc_name: str, records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """The anomalies of one document's record, in order, and the counts of what was set aside as expected (listed, not judged):

    * ``frame_rect``: a mouse event of the top document at a point inside the frame, heard after the frame's phase began (the pointer goes through the frame element);
    * ``before_ready``: a resize, a blur or a visibilitychange heard before the trial's own checks began (the load of the page).
    """
    found: List[Dict[str, Any]] = []
    aside = {"frame_rect": 0, "before_ready": 0, "blur_into_the_frame": 0}
    ready, frame_phase = False, False
    for index, event in enumerate(records):
        kind = event.get("t")
        if kind == "marker":
            ready = ready or event.get("name") == "ready"
            frame_phase = frame_phase or event.get("name") == "phase:frame"
            continue
        if kind in MOUSE_TYPES:
            if _requested(event.get("cx"), event.get("cy")):
                continue
            if doc_name == "top" and frame_phase and _in_frame_rect(event["cx"], event["cy"]):
                aside["frame_rect"] += 1
                continue
            found.append({"anomaly": "stray", "index": index, "event": event})
        elif kind in ("resize", "blur", "visibilitychange"):
            if not ready:
                aside["before_ready"] += 1
            elif kind == "blur" and doc_name == "top" and frame_phase:
                aside["blur_into_the_frame"] += 1
            else:
                found.append({"anomaly": kind, "index": index, "event": event})
        elif kind == "unreadable":
            found.append({"anomaly": "unreadable", "index": index, "event": event})
    return found, aside


# ------------------------------------------------------------------------------------------------------------------ trial A
CHECKS = (("click", input_test._check_click), ("hover", input_test._check_hover), ("drag", input_test._check_drag), ("wheel", input_test._check_wheel))


def _a_body(firefox_binary: str, case: str, trial: Trial) -> None:
    failures: List[Dict[str, str]] = trial.line["failed_checks"]
    with Sites() as sites:
        sites.route("A", "/page", lambda handler: TOP % sites.url("B", "/input"))
        sites.route("B", "/input", FRAME)
        trial.stamp("launch:before")
        with launch_case(firefox_binary, case) as browser:
            trial.stamp("launch:after")
            page = browser.new_page()
            timed = TimedPage(page, trial)
            frame = None
            try:
                timed.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
                trial.stamp("goto:done")
                frame = wait_frame(page, sites.origin["B"], "/input", seconds=DEADLINE_S)
                wait_for(page, lambda: frame.evaluate("() => document.readyState") == "complete")
                box = page.evaluate("() => { const r = document.getElementById('f').getBoundingClientRect(); return [r.left, r.top]; }")
                assert tuple(box) == FRAME_AT, "%s: the frame is at %r in the top document, the test placed it at %r" % (case, box, FRAME_AT)
                trial.stamp("frame:ready")
                for doc in (page, frame):
                    _mark(doc, "ready")
                for name, doc, origin in (("top", page, (0, 0)), ("frame", frame, FRAME_AT)):
                    if name == "frame":
                        _mark(page, "phase:frame")
                    _mark(doc, "phase:" + name)
                    for kind, check in CHECKS:
                        trial.stamp("%s.%s:start" % (name, kind))
                        try:
                            check(timed, doc, origin, case, name)
                        except Exception as problem:         # a check that fails does not stop the trial
                            failures.append({"doc": name, "check": kind, "message": ("%s: %s" % (type(problem).__name__, problem))[:3000]})
                        trial.stamp("%s.%s:end" % (name, kind))
            except Exception as problem:         # the trial could not even begin its checks
                failures.append({"doc": "setup", "check": "setup", "message": ("%s: %s" % (type(problem).__name__, problem))[:3000]})
            finally:
                documents = [("top", page)] + ([("frame", frame)] if frame is not None else [])
                found: List[Dict[str, Any]] = []
                for name, doc in documents:
                    records = _all_events(doc)
                    trial.events(name, records)
                    judged, aside = anomalies_of(name, records)
                    trial.line.setdefault("aside", {})[name] = aside
                    found += [dict(a, doc=name) for a in judged]
                trial.line["anomalies"] = found
                if failures or found:
                    trial.line["snapshot"] = {name: _snapshot(doc, (CLICK, HOVER, DRAG, DRAG_TO, SCROLL)) for name, doc in documents}


@pytest.mark.parametrize("rep", range(REPS_A), ids=lambda i: "rep%d" % i)
@pytest.mark.parametrize("case", sorted(CASES))
def test_hover_trial(firefox_binary, case, rep):
    trial_id = "A:%s:rep%d" % (case, rep)
    trial = Trial("A", trial_id, case=case, rep=rep)
    with FailureEvidence("hunt-input74-A-%s-rep%d" % (_safe(case), rep)) as evidence:
        evidence.note_records("page-events", trial.state)
        evidence.arm(moz_log=MOZ_LOG)
        try:
            _a_body(firefox_binary, case, trial)
            failed = trial.line["failed_checks"]
            anomalies = trial.line["anomalies"]
            if failed:
                trial.finish("red", "failed checks: %s" % ", ".join("%s.%s" % (f["doc"], f["check"]) for f in failed))
                trial.write()
                raise AssertionError("trial %s: %d failed check(s): %s; anomalies: %d; first message: %s" % (
                    trial_id, len(failed), ", ".join("%s.%s" % (f["doc"], f["check"]) for f in failed), len(anomalies), failed[0]["message"][:600]))
            trial.finish("green-with-anomaly" if anomalies else "green")
            reasons = []
            if anomalies:
                reasons.append("anomaly: %s" % "; ".join("%s %s at %s" % (a["doc"], a["anomaly"], (a["event"].get("cx"), a["event"].get("cy"))) for a in anomalies[:5]))
            notification = _notification_appended(evidence)
            if notification:
                reasons.append("chrome notification appended")
            trial.line["notification"] = notification
            if reasons:
                evidence.keep("; ".join(reasons))
            trial.write()
        except BaseException as problem:
            if trial.line["outcome"] == "running":
                trial.finish("error", "%s: %s" % (type(problem).__name__, problem))
                trial.write()
            raise


# ------------------------------------------------------------------------------------------------------------------ trial B
class _HuntHandler(popup_test._Handler):
    """The server of test B, the same page, with the recorder at the top of the opener's body."""

    def do_GET(self):
        if self.path.split("?")[0] == "/popup":
            return super().do_GET()
        real, self.wfile = self.wfile, io.BytesIO()
        try:
            super().do_GET()
            raw = self.wfile.getvalue()
        finally:
            self.wfile = real
        head, _, body = raw.partition(b"\r\n\r\n")
        body = body.replace(b"<body>", b"<body>" + RECORDER.encode("utf-8"), 1)
        head = re.sub(rb"Content-Length: \d+", b"Content-Length: %d" % len(body), head)
        real.write(head + b"\r\n\r\n" + body)


@pytest.fixture
def hunt_site():
    import threading as _threading

    srv = LocalServer(("127.0.0.1", 0), _HuntHandler)
    _threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d/" % srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()


def _b_body(firefox_binary: str, site: str, opener: str, routed: bool, trial: Trial) -> None:
    from invisible_playwright import InvisiblePlaywright

    failures: List[Dict[str, str]] = trial.line["failed_checks"]
    trial.stamp("launch:before")
    with InvisiblePlaywright(seed=42, binary_path=firefox_binary, headless=True, humanize=False) as b:
        trial.stamp("launch:after")
        ctx = b.new_context()
        if routed:
            ctx.route("**/*", popup_test._router(0.05))
        page = ctx.new_page()
        timed = TimedPage(page, trial)
        try:
            try:
                popup_test._check(timed, None, site, opener)
            except Exception as problem:
                failures.append({"doc": "opener", "check": "check", "message": ("%s: %s" % (type(problem).__name__, problem))[:3000]})
            trial.stamp("check:end")
            records = _all_events(page)
            trial.events("opener", records)
            box = None
            try:
                box = page.evaluate("(id) => { const r = document.getElementById(id).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, r.width, r.height]; }", opener[1:])
            except Exception as problem:
                box = {"error": repr(problem)[:300]}
            trial.line["opener_box_centre"] = box
            found: List[Dict[str, Any]] = []
            for kind in ("mousedown", "mouseup", "click"):
                heard = [e for e in records if e.get("t") == kind]
                if not heard:
                    found.append({"anomaly": "missing-" + kind, "doc": "opener", "event": None})
                    continue
                if heard[-1].get("id") != opener[1:]:
                    found.append({"anomaly": "%s-not-at-the-opener" % kind, "doc": "opener", "event": heard[-1]})
            # resize anywhere is an anomaly; blur and visibilitychange are the popup taking the focus after the click, so they are anomalies only before the first mousedown.
            aside = {"blur_or_visibilitychange_after_mousedown": 0}
            seen_mousedown = False
            for index, event in enumerate(records):
                kind = event.get("t")
                if kind == "mousedown":
                    seen_mousedown = True
                elif kind == "resize":
                    found.append({"anomaly": kind, "doc": "opener", "index": index, "event": event})
                elif kind in ("blur", "visibilitychange"):
                    if seen_mousedown:
                        aside["blur_or_visibilitychange_after_mousedown"] += 1
                    else:
                        found.append({"anomaly": kind, "doc": "opener", "index": index, "event": event})
            trial.line["aside"] = {"opener": aside}
            if failures:
                found.append({"anomaly": "exception", "doc": "opener", "event": None, "message": failures[0]["message"][:600]})
            trial.line["anomalies"] = found
            if failures or found:
                trial.line["snapshot"] = {"opener": _snapshot(page, ())}
        finally:
            try:
                ctx.close()
            except Exception:
                pass


@pytest.mark.parametrize("rep", range(REPS_B), ids=lambda i: "rep%d" % i)
@pytest.mark.parametrize("routed", [False, True], ids=["plain", "routed"])
@pytest.mark.parametrize("opener", popup_test.OPENERS)
def test_click_trial(firefox_binary, hunt_site, opener, routed, rep):
    trial_id = "B:%s:%s:rep%d" % (opener, "routed" if routed else "plain", rep)
    trial = Trial("B", trial_id, opener=opener, routed=routed, rep=rep)
    with FailureEvidence("hunt-input74-B-%s-%s-rep%d" % (_safe(opener), "routed" if routed else "plain", rep)) as evidence:
        evidence.note_records("page-events", trial.state)
        evidence.arm(moz_log=MOZ_LOG)
        try:
            _b_body(firefox_binary, hunt_site, opener, routed, trial)
            anomalies = trial.line["anomalies"]
            if anomalies:
                names = ", ".join(a["anomaly"] for a in anomalies)
                trial.finish("red", "anomalies: %s" % names)
                trial.write()
                raise AssertionError("trial %s: anomalies: %s; %s" % (trial_id, names, json.dumps(anomalies[0], default=str)[:800]))
            trial.finish("green")
            notification = _notification_appended(evidence)
            if notification:
                evidence.keep("chrome notification appended")
            trial.line["notification"] = notification
            trial.write()
        except BaseException as problem:
            if trial.line["outcome"] == "running":
                trial.finish("error", "%s: %s" % (type(problem).__name__, problem))
                trial.write()
            raise
