"""Two measurements on a branch of their own (never merged, not a gate).

    python scripts/hunt_d72_probes.py --out DIR

Probe A (gzip): what a page reads from CompressionStream ("gzip", "deflate", "deflate-raw") over three inputs, for seeds 1 and 2,
one launch each (scripts/hunt_d72_pages/gzip.html). Writes DIR/gzip.json.

Probe B (first pointer events with no input): which events a page receives from its birth when the script gives NO input at all, and
with which coordinates (scripts/hunt_d72_pages/pointer.html, a recorder that is the first thing in the document). Variants:
  immediate    launch, new page, goto the pointer page, sleep 5 s, read.
  blank-first  the same recorder as a context init script; new page, sleep 5 s on about:blank, read, then goto the pointer page,
               sleep 5 s, read.
Seeds 1, 7, 21, 63; 2 launches per seed per variant. On Linux, best effort and never fatal: the wrapper's own Xvfb is found (a scan of
/proc) and the root window's pointer position is sampled with python-xlib while the browser is open. Writes DIR/pointer.json (every
launch, raw) and DIR/summary.json.

Every launch is launched the product's way (InvisiblePlaywright(seed=..., headless=True)); during a measurement the script gives no
input: no mouse, keyboard, click, hover, focus, bring_to_front or viewport call. Exit 0 unless nothing at all ran.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import platform
import re
import socketserver
import sys
import threading
import time
import traceback
from importlib import metadata
from pathlib import Path

PAGES = Path(__file__).resolve().parent / "hunt_d72_pages"
GZIP_SEEDS = (1, 2)
POINTER_SEEDS = (1, 7, 21, 63)
LAUNCHES_PER_SEED = 2
SLEEP_SECONDS = 5
GOTO_TIMEOUT_MS = 30_000
POINTER_TYPES = ("mouseover", "mouseout", "mouseenter", "mouseleave", "mousemove", "pointerover", "pointerout", "pointerenter",
                 "pointerleave", "pointermove", "pointerdown", "pointerup", "mousedown", "mouseup", "click", "wheel", "contextmenu")


class _Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def _serve():
    handler = lambda *a, **k: _Handler(*a, directory=str(PAGES), **k)  # noqa: E731
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _error(exc: BaseException) -> dict:
    return {"error": repr(exc), "traceback": traceback.format_exc()}


def _meta() -> dict:
    meta = {"os": platform.platform(), "system": platform.system(), "python": sys.version,
            "env_DISPLAY": os.environ.get("DISPLAY"), "env_WAYLAND_DISPLAY": os.environ.get("WAYLAND_DISPLAY")}
    try:
        import invisible_playwright
        meta["wrapper_version"] = invisible_playwright.__version__
        meta["wrapper_install_record"] = invisible_playwright.__install_record_version__
    except Exception as exc:  # noqa: BLE001 - a measurement records, never stops
        meta["wrapper_version_error"] = repr(exc)
    for dist in ("invisible-core", "invisible-playwright", "playwright"):
        try:
            meta["dist_" + dist] = metadata.version(dist)
        except Exception as exc:  # noqa: BLE001
            meta["dist_" + dist] = "error: %r" % (exc,)
    try:
        import invisible_core
        meta["core_BINARY_VERSION"] = getattr(invisible_core, "BINARY_VERSION", None)
        meta["core_FIREFOX_UPSTREAM_VERSION"] = getattr(invisible_core, "FIREFOX_UPSTREAM_VERSION", None)
    except Exception as exc:  # noqa: BLE001
        meta["core_error"] = repr(exc)
    try:
        from invisible_playwright._engine import resolve_executable
        exe = Path(resolve_executable(None))
        meta["engine_binary"] = str(exe)
        meta["engine_binary_sha256"] = _sha256(exe)
    except Exception as exc:  # noqa: BLE001
        meta["engine_binary_error"] = repr(exc)
    try:
        from invisible_core.seal import active_seal
        seal = active_seal()
        meta["seal_tag"] = getattr(seal, "tag", None)
        meta["seal_upstream_version"] = getattr(seal, "upstream_version", None)
    except Exception as exc:  # noqa: BLE001
        meta["seal_error"] = repr(exc)
    return meta


def _recorder_source() -> str:
    """The pointer page's recorder, as a context init script: the same text between its RECORDER markers."""
    text = (PAGES / "pointer.html").read_text(encoding="utf-8")
    m = re.search(r"/\*RECORDER-START\*/(.*?)/\*RECORDER-END\*/", text, re.S)
    if not m:
        raise RuntimeError("recorder markers not found in pointer.html")
    return "(function () {" + m.group(1) + "\nd72Install(\"init\");\n})();"


# ---- Linux: the wrapper's own Xvfb and its root pointer (best effort) -------------------------------------------------------

def _xvfb_processes() -> dict:
    """pid -> argv of every Xvfb process visible in /proc."""
    found = {}
    if not Path("/proc").is_dir():
        return found
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        argv = [a.decode("utf-8", "replace") for a in argv if a]
        if argv and os.path.basename(argv[0]) == "Xvfb":
            found[int(entry.name)] = argv
    return found


class _XvfbSampler(threading.Thread):
    """While a browser is open: find the Xvfb that was not there before the launch, record its command line, and sample the root
    window's pointer. Never raises; everything it learns, and every error, is in `result`."""

    def __init__(self, before: dict, interval: float = 0.5):
        super().__init__(daemon=True)
        self.before = set(before)
        self.interval = interval
        self.stop_event = threading.Event()
        self.t0 = time.monotonic()
        self.result = {"xvfb": None, "pointer_samples": [], "errors": []}
        self._display = None

    def run(self):
        try:
            while not self.stop_event.is_set():
                self._step()
                self.stop_event.wait(self.interval)
        except Exception as exc:  # noqa: BLE001
            self.result["errors"].append(repr(exc))

    def _step(self):
        if self.result["xvfb"] is None:
            new = {pid: argv for pid, argv in _xvfb_processes().items() if pid not in self.before}
            if not new:
                return
            pid, argv = sorted(new.items())[0]
            self.result["xvfb"] = {"pid": pid, "argv": argv, "all_new": {str(p): a for p, a in new.items()}}
        if self._display is None:
            argv = self.result["xvfb"]["argv"]
            name = next((a for a in argv[1:] if re.fullmatch(r":\d+(\.\d+)?", a)), None)
            if name is None:
                self.result["errors"].append("no display name in the Xvfb command line")
                self.stop_event.set()
                return
            try:
                from Xlib import display as xdisplay
                self._display = xdisplay.Display(name)
            except Exception as exc:  # noqa: BLE001
                if len(self.result["errors"]) < 5:
                    self.result["errors"].append("xlib connect %s: %r" % (name, exc))
                return
        try:
            ptr = self._display.screen().root.query_pointer()
            self.result["pointer_samples"].append({"t": round(time.monotonic() - self.t0, 3), "root_x": ptr.root_x,
                                                   "root_y": ptr.root_y, "same_screen": bool(ptr.same_screen)})
        except Exception as exc:  # noqa: BLE001
            if len(self.result["errors"]) < 5:
                self.result["errors"].append("query_pointer: %r" % (exc,))

    def finish(self) -> dict:
        self.stop_event.set()
        self.join(timeout=5)
        try:
            if self._display is not None:
                self._display.close()
        except Exception:  # noqa: BLE001
            pass
        return self.result


def _windows_cursor():
    if platform.system() != "Windows":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        pt = wintypes.POINT()
        ok = ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return {"ok": bool(ok), "x": pt.x, "y": pt.y}
    except Exception as exc:  # noqa: BLE001
        return {"error": repr(exc)}


# ---- the launches -----------------------------------------------------------------------------------------------------------

def _gzip_launch(seed: int, base: str) -> dict:
    from invisible_playwright import InvisiblePlaywright
    rec = {"seed": seed}
    try:
        with InvisiblePlaywright(seed=seed, headless=True) as browser:
            page = browser.new_context().new_page()
            page.goto(base + "/gzip.html", timeout=GOTO_TIMEOUT_MS)
            rec["reading"] = page.evaluate("window.__gzip")
    except Exception as exc:  # noqa: BLE001
        rec.update(_error(exc))
    return rec


def _pointer_launch(variant: str, seed: int, launch: int, base: str, recorder: str) -> dict:
    from invisible_playwright import InvisiblePlaywright
    rec = {"variant": variant, "seed": seed, "launch": launch, "pages": {}}
    sampler = None
    try:
        before = _xvfb_processes() if platform.system() == "Linux" else {}
        with InvisiblePlaywright(seed=seed, headless=True) as browser:
            if platform.system() == "Linux":
                sampler = _XvfbSampler(before)
                sampler.start()
            context = browser.new_context()
            if variant == "blank-first":
                context.add_init_script(script=recorder)
            page = context.new_page()
            rec["windows_cursor_before"] = _windows_cursor()
            if variant == "immediate":
                page.goto(base + "/pointer.html", timeout=GOTO_TIMEOUT_MS)
                time.sleep(SLEEP_SECONDS)
                rec["pages"]["pointer"] = page.evaluate("window.__d72 && window.__d72.read()")
            else:
                time.sleep(SLEEP_SECONDS)
                rec["pages"]["blank"] = page.evaluate("window.__d72 ? window.__d72.read() : null")
                page.goto(base + "/pointer.html", timeout=GOTO_TIMEOUT_MS)
                time.sleep(SLEEP_SECONDS)
                rec["pages"]["pointer"] = page.evaluate("window.__d72 && window.__d72.read()")
            rec["windows_cursor_after"] = _windows_cursor()
    except Exception as exc:  # noqa: BLE001
        rec.update(_error(exc))
    finally:
        if sampler is not None:
            rec["xvfb_sampler"] = sampler.finish()
    return rec


# ---- the summary ------------------------------------------------------------------------------------------------------------

def _first(ev: dict | None) -> dict | None:
    if ev is None:
        return None
    return {k: ev.get(k) for k in ("type", "listener", "target", "clientX", "clientY", "screenX", "screenY", "buttons", "isTrusted",
                                   "timeStamp")}


def _page_summary(read: dict | None) -> dict:
    if not read:
        return {"read": False}
    events = read.get("events") or []
    counts, by_listener = {}, {}
    for ev in events:
        by_listener[ev["listener"]] = by_listener.get(ev["listener"], 0) + 1
        if ev["listener"] == "window-capture":
            counts[ev["type"]] = counts.get(ev["type"], 0) + 1
    pointer_events = [e for e in events if e["type"] in POINTER_TYPES]
    return {"read": True, "source": read.get("source"), "n_events": len(events), "count_by_type": counts,
            "count_by_listener": by_listener, "first_event": _first(events[0] if events else None),
            "first_pointer_event": _first(pointer_events[0] if pointer_events else None),
            "now": {k: (read.get("now") or {}).get(k) for k in ("screenX", "screenY", "mozInnerScreenX", "mozInnerScreenY",
                                                                  "hasFocus", "visibilityState", "rootMatchesHover")}}


def _screen_xy(first: dict | None):
    return None if first is None else [first.get("screenX"), first.get("screenY")]


def _summarize(launches: list) -> dict:
    out = {"os": platform.system(), "variants": {}}
    for variant in ("immediate", "blank-first"):
        mine = [r for r in launches if r["variant"] == variant]
        entry = {"launches": [], "errors": []}
        by_seed = {}  # page -> seed -> list of first-event screen coordinates
        by_seed_pointer = {}
        for r in mine:
            item = {"seed": r["seed"], "launch": r["launch"], "pages": {}}
            if "error" in r:
                entry["errors"].append({"seed": r["seed"], "launch": r["launch"], "error": r["error"]})
                item["error"] = r["error"]
            for name, read in r["pages"].items():
                s = _page_summary(read)
                item["pages"][name] = s
                if s.get("read"):
                    by_seed.setdefault(name, {}).setdefault(r["seed"], []).append(_screen_xy(s["first_event"]))
                    by_seed_pointer.setdefault(name, {}).setdefault(r["seed"], []).append(
                        _screen_xy(s["first_pointer_event"]))
            sampler = r.get("xvfb_sampler")
            if sampler:
                item["xvfb_argv"] = (sampler.get("xvfb") or {}).get("argv")
                item["root_pointer_samples"] = sampler.get("pointer_samples")
                item["xvfb_sampler_errors"] = sampler.get("errors")
            entry["launches"].append(item)

        def same(table):
            res = {}
            for name, seeds in table.items():
                flat = {json.dumps(v) for runs in seeds.values() for v in runs}
                res[name] = {"first_screenXY_by_seed": {str(s): v for s, v in sorted(seeds.items())},
                             "same_across_seeds": len(flat) == 1}
            return res
        entry["first_event_screenXY"] = same(by_seed)
        entry["first_pointer_event_screenXY"] = same(by_seed_pointer)
        out["variants"][variant] = entry
    return out


def _write(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    meta = _meta()
    print("meta:", json.dumps(meta, indent=1, sort_keys=True), flush=True)
    server = _serve()
    base = "http://127.0.0.1:%d" % server.server_address[1]
    ran = 0
    summary_errors = []

    # Probe A
    gzip_launches = []
    for seed in GZIP_SEEDS:
        print("gzip seed %d" % seed, flush=True)
        r = _gzip_launch(seed, base)
        gzip_launches.append(r)
        if "error" in r:
            summary_errors.append({"probe": "gzip", "seed": seed, "error": r["error"]})
        else:
            ran += 1
        _write(args.out / "gzip.json", {"meta": meta, "launches": gzip_launches})

    # Probe B
    pointer_launches = []
    recorder = None
    variants = ["immediate"]
    try:
        recorder = _recorder_source()
        from invisible_playwright._pw.sync_api import BrowserContext
        if hasattr(BrowserContext, "add_init_script"):
            variants.append("blank-first")
            meta["add_init_script_exists"] = True
        else:
            meta["add_init_script_exists"] = False
            meta["blank_first_skipped"] = "BrowserContext has no add_init_script in this version"
    except Exception as exc:  # noqa: BLE001
        meta["blank_first_skipped"] = "could not check BrowserContext.add_init_script: %r" % (exc,)
    for variant in variants:
        for seed in POINTER_SEEDS:
            for launch in range(1, LAUNCHES_PER_SEED + 1):
                print("pointer %s seed %d launch %d" % (variant, seed, launch), flush=True)
                r = _pointer_launch(variant, seed, launch, base, recorder)
                pointer_launches.append(r)
                if "error" in r:
                    summary_errors.append({"probe": "pointer", "variant": variant, "seed": seed, "launch": launch,
                                           "error": r["error"]})
                else:
                    ran += 1
                _write(args.out / "pointer.json", {"meta": meta, "launches": pointer_launches})
    server.shutdown()

    summary = _summarize(pointer_launches)
    summary["meta"] = meta
    summary["variants_run"] = variants
    summary["gzip"] = {str(r["seed"]): ({"error": r["error"]} if "error" in r else {
        "gzip_os_byte_by_input": {k: v.get("gzip", {}).get("osByte") for k, v in r["reading"]["outputs"].items()},
        "platform": r["reading"]["navigator"]["platform"]}) for r in gzip_launches}
    summary["successful_launches"] = ran
    summary["errors"] = summary_errors
    _write(args.out / "summary.json", summary)
    _write(args.out / "pointer.json", {"meta": meta, "launches": pointer_launches})
    print("done: %d successful launches, %d errors" % (ran, len(summary_errors)), flush=True)
    return 0 if ran else 1


if __name__ == "__main__":
    raise SystemExit(main())
