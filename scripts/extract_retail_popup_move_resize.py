#!/usr/bin/env python3
"""Extracts, from retail captures of the window geometry, what a popup of the maximized window reads after ``resizeBy(0, 0)``, ``moveBy(10, 10)`` and ``moveTo(99999, 0)``, into ci/retail-popup-move-resize.json.

The e2e test ``tests/test_a_popup_moves_and_resizes_as_declared_e2e.py`` compares a popup of ours with what RETAIL Firefox 159 on Windows read. Its table was typed by hand, and the claim in its docstring that
``resizeBy(0, 0)`` changes nothing was wrong at a real 150% (retail reads an inner width of 501 after it, 500 before; the outer size is the same). The numbers are read from the captures, never typed:

  * ``<round>/<dpr>/<panel>/<launch>/raw.json``, step ``popup_move_resize``: a popup opened with ``width=500,height=400`` from the maximized main window, read at four moments, ``initial`` (as opened),
    ``resized`` (after ``resizeBy(0, 0)``), ``moved`` (after ``moveBy(10, 10)``) and ``moved_to`` (after ``moveTo(99999, 0)``). The moments are keys of a sorted object, so the ORDER is not in the file; it is
    read from the values and checked: the position is the opened one at ``initial`` and ``resized`` and moves at ``moved`` and ``moved_to``, which no other order gives.
  * The rounds named on the command line (``--rounds``) must all have the step for the four display cases, in launches ``a`` and ``b``, and must all give the same readings, or the extraction fails: a value two
    rounds or two launches disagree on is not a value.

The file records, for every raw.json read, its path and sha256, and the browser (version, build id, installer sha256). The wrapper's CI has no capture, so the tests read the committed file and this
module's functions are tested on a small sample (tests/test_the_retail_popup_moves_and_resizes_are_extracted_from_the_capture_not_typed.py). One command regenerates the file:

    python scripts/extract_retail_popup_move_resize.py --captures <RetailCaptures>/captures --rounds 2026-11-29-window-geometry-r8 2026-11-30-window-geometry-r9 2026-11-30-window-geometry-r11 2026-12-01-window-geometry-r12 --commit <RetailCaptures commit> --write

and the same without ``--write`` compares the committed file with what the captures give (the check).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract_retail_popup_sizes import BROWSER_DIR, DISPLAYS, ExtractError, case_id, sha256_of  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "ci" / "retail-popup-move-resize.json"
MOMENTS = ("initial", "resized", "moved", "moved_to")
FEATURES = "width=500,height=400"


def moment_reading(moment: Dict[str, Any], where: str) -> Dict[str, Any]:
    try:
        return {
            "inner": [moment["innerWidth"], moment["innerHeight"]],
            "outer": [moment["outerWidth"], moment["outerHeight"]],
            "screen": [moment["screenX"], moment["screenY"]],
            "avail": [moment["availLeft"], moment["availWidth"]],
        }
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s: the moment lacks %s" % (where, exc))


def read_step(raw: Dict[str, Any], where: str) -> Dict[str, Dict[str, Any]]:
    try:
        step = raw["steps"]["popup_move_resize"]
        moments = step["moments"]
    except (KeyError, TypeError):
        raise ExtractError("%s has no step popup_move_resize with moments" % where)
    if step.get("features") != FEATURES:
        raise ExtractError("%s: the popup was opened with %r, not %r" % (where, step.get("features"), FEATURES))
    missing = [m for m in MOMENTS if m not in moments]
    if missing:
        raise ExtractError("%s lacks the moments %r: no retail value, none invented" % (where, missing))
    readings = {m: moment_reading(moments[m], "%s %s" % (where, m)) for m in MOMENTS}
    opened, resized, moved, moved_to = (readings[m]["screen"] for m in MOMENTS)
    if not (opened == resized and moved != opened and moved_to != moved):
        raise ExtractError("%s: the positions %r do not follow the order initial, resized, moved, moved_to" % (where, {m: readings[m]["screen"] for m in MOMENTS}))
    return readings


def build(captures: Path, rounds: List[str], commit: str) -> Dict[str, Any]:
    if len(rounds) < 2:
        raise ExtractError("at least two rounds are needed to say that rounds agree")
    cases: Dict[str, Dict[str, Any]] = {}
    files: List[Dict[str, str]] = []
    browser: Optional[Dict[str, Any]] = None
    for dpr_dir, panel, scale in DISPLAYS:
        first: Optional[Dict[str, Any]] = None
        for round_name in rounds:
            for launch in ("a", "b"):
                path = captures / BROWSER_DIR / round_name / dpr_dir / panel / launch / "raw.json"
                if not path.is_file():
                    raise ExtractError("missing %s" % path)
                raw = json.loads(path.read_text(encoding="utf-8"))
                if raw.get("dpr_asked") != scale:
                    raise ExtractError("%s asks scale %r, not %r" % (path, raw.get("dpr_asked"), scale))
                meta = {"firefox_version": raw["firefox_version"], "build_id": raw["build_id"], "installer_sha256": raw["installer_sha256"]}
                if browser not in (None, meta):
                    raise ExtractError("%s is not the same browser as the others: %r and %r" % (path, meta, browser))
                browser = meta
                readings = read_step(raw, str(path))
                if first is None:
                    first = readings
                elif readings != first:
                    raise ExtractError("%s %s: round %s launch %s reads %r, the first one read %r" % (dpr_dir, panel, round_name, launch, readings, first))
                files.append({"path": "%s/%s/%s/%s/raw.json" % (round_name, dpr_dir, panel, launch), "sha256": sha256_of(path)})
        cases[case_id(panel, scale)] = first or {}
    return {
        "about": "What retail Firefox reads in a popup of the maximized window after resizeBy(0, 0), moveBy(10, 10) and moveTo(99999, 0), per display case, extracted by scripts/extract_retail_popup_move_resize.py. Never edited by hand.",
        "capture": {"rounds": rounds, "retail_captures_commit": commit, "popup_features": FEATURES, "moments_in_order": list(MOMENTS), "browser": browser},
        "files": files,
        "cases": cases,
    }


def dumps(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--captures", required=True, type=Path, help="the captures folder of RetailCaptures")
    parser.add_argument("--rounds", required=True, nargs="+")
    parser.add_argument("--commit", required=True, help="the RetailCaptures commit the rounds are in")
    parser.add_argument("--write", action="store_true", help="write ci/retail-popup-move-resize.json; without it the committed file is compared with the captures")
    args = parser.parse_args(argv)
    try:
        text = dumps(build(args.captures, args.rounds, args.commit))
    except ExtractError as exc:
        print("EXTRACTION FAILED: %s" % exc, file=sys.stderr)
        return 2
    if args.write:
        DATA_PATH.write_text(text, encoding="utf-8", newline="\n")
        print("wrote %s" % DATA_PATH)
        return 0
    if DATA_PATH.read_text(encoding="utf-8") != text:
        print("%s is not what the captures give" % DATA_PATH, file=sys.stderr)
        return 1
    print("%s is what the captures give" % DATA_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
