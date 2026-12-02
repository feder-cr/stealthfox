#!/usr/bin/env python3
"""Extracts, from a retail capture of the window geometry at 2560x1440, what retail Firefox reads in a maximized main window and in the popups it opens, into ci/retail-window-geometry-2560x1440.json.

The e2e tests ``tests/test_the_maximized_window_frames_and_popups_read_retail_e2e.py`` and ``tests/test_a_popup_reads_the_retail_sizes_of_a_maximized_main_window_e2e.py`` have a case whose
persona is larger than any GitHub runner's screen (2560x1440 at scale 1.0 and 1.25). A window that is maximized to a declared size that covers the host's work area on both axes is the case the engine
once answered with the host's own rectangle; the case is the control of that. Its retail numbers are read from the capture, never typed:

  * ``<round>/<dpr>/2560x1440/<launch>/raw.json``: ``display.resolution.current`` must be [2560, 1440] and ``display.resolution.ok`` true (a display that stayed at another mode is not a capture of this
    case: the r12 run recorded ``resolution not set (code -2, now [1600, 1200])``), step ``maximized``: the window a page reads (outer, inner, ``screenX``/``screenY``, ``mozInnerScreenX``/``Y``,
    ``devicePixelRatio``) and the page's probe, and step ``popup_sizes`` (the popups of ``extract_retail_popup_sizes``). Launch ``a`` is the one extracted; launch ``b`` must give the same values or the
    extraction fails.

The file records the round, the browser (version, build id, installer sha256) and the sha256 of every raw.json read. One command writes it, and the same without ``--write`` compares the committed file
with the capture:

    python scripts/extract_retail_big_window.py --captures <RetailCaptures>/captures --round <round> --run-url <url of the run> --commit <RetailCaptures commit> --write

Until a capture of this display exists the file does not either, and the two e2e tests are red with BROKEN CONTROL (``tests/_retail_big_window.py``).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import extract_retail_popup_sizes as popup

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "ci" / "retail-window-geometry-2560x1440.json"

#: The two display cases larger than any runner: (folder of the dpr, panel, scale).
DISPLAYS = (("dpr1", "2560x1440", 1.0), ("dpr1.25", "2560x1440", 1.25))
PANEL = [2560, 1440]

ExtractError = popup.ExtractError


def maximized_reading(raw: Dict[str, Any], where: str) -> Dict[str, Any]:
    """The window a page reads in the step ``maximized`` and the page's probe, in the keys the e2e test compares."""
    try:
        content = raw["steps"]["maximized"]["content"]
        probe = content["probe"]
        found, client, vv = probe["found"], probe["client"], probe["visualViewport"]
        return {
            "dpr": content["devicePixelRatio"],
            "ow": content["outerWidth"], "oh": content["outerHeight"],
            "iw": content["innerWidth"], "ih": content["innerHeight"],
            "sx": content["screenX"], "sy": content["screenY"],
            "mx": content["mozInnerScreenX"], "my": content["mozInnerScreenY"],
            "probe": {
                "mq_width": found["width"], "mq_height": found["height"], "mq_aspect_x10000": found["aspect-ratio_x10000"], "mq_resolution_x100": found["resolution_x100"],
                "client_w": client["width"], "client_h": client["height"],
                "vv_w": vv["width"], "vv_h": vv["height"], "vv_scale": vv["scale"], "vv_left": vv["offsetLeft"], "vv_top": vv["offsetTop"],
                "vv_page_left": vv["pageLeft"], "vv_page_top": vv["pageTop"],
            },
        }
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s: the step maximized lacks %s" % (where, exc))


def check_display(raw: Dict[str, Any], where: str) -> None:
    """The display really was 2560x1440: a run whose display stayed at another mode is not a capture of this case."""
    resolution = (raw.get("display") or {}).get("resolution") or {}
    if resolution.get("current") != PANEL or resolution.get("ok") is not True:
        raise ExtractError("%s: the display was not at %r (display.resolution %r): no retail value for this case, none invented" % (where, PANEL, resolution))


def extract_display(capture: Path, dpr_dir: str, panel: str, scale: float) -> Tuple[Dict[str, Any], List[Dict[str, str]], Dict[str, Any]]:
    """The maximized reading and the popups of one display case, from launch ``a``, checked against launch ``b``; the files read; the browser."""
    popups, files, meta = popup.extract_display(capture, dpr_dir, panel, scale)
    per_launch = {}
    for launch in ("a", "b"):
        path = capture / dpr_dir / panel / launch / "raw.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        check_display(raw, str(path))
        per_launch[launch] = maximized_reading(raw, str(path))
    if per_launch["a"] != per_launch["b"]:
        raise ExtractError("%s %s maximized: launch a reads %r and launch b reads %r" % (dpr_dir, panel, per_launch["a"], per_launch["b"]))
    return {"maximized": per_launch["a"], "popups": popups}, files, meta


def build(captures: Path, round_name: str, run_url: str, commit: str) -> Dict[str, Any]:
    capture = captures / popup.BROWSER_DIR / round_name
    cases: Dict[str, Any] = {}
    files: List[Dict[str, str]] = []
    browser: Optional[Dict[str, Any]] = None
    for dpr_dir, panel, scale in DISPLAYS:
        reading, read, meta = extract_display(capture, dpr_dir, panel, scale)
        if browser not in (None, meta):
            raise ExtractError("the display cases come from two browsers: %r and %r" % (browser, meta))
        browser = meta
        cases[popup.case_id(panel, scale)] = reading
        files.extend(read)
    return {
        "about": "What retail Firefox reads in a maximized main window and in the popups it opens, on a 2560x1440 display, per scale, extracted by scripts/extract_retail_big_window.py. Never edited by hand.",
        "capture": {"round": round_name, "run": run_url, "retail_captures_commit": commit, "browser": browser},
        "files": files,
        "cases": cases,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--captures", required=True, type=Path, help="the captures folder of RetailCaptures")
    parser.add_argument("--round", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--commit", required=True, help="the RetailCaptures commit the round is in")
    parser.add_argument("--write", action="store_true", help="write ci/retail-window-geometry-2560x1440.json; without it the committed file is compared with the capture")
    args = parser.parse_args(argv)
    try:
        text = popup.dumps(build(args.captures, args.round, args.run_url, args.commit))
    except ExtractError as exc:
        print("EXTRACTION FAILED: %s" % exc, file=sys.stderr)
        return 2
    if args.write:
        DATA_PATH.write_text(text, encoding="utf-8", newline="\n")
        print("wrote %s" % DATA_PATH)
        return 0
    if not DATA_PATH.is_file() or DATA_PATH.read_text(encoding="utf-8") != text:
        print("%s is not what the capture gives" % DATA_PATH, file=sys.stderr)
        return 1
    print("%s is what the capture gives" % DATA_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
