#!/usr/bin/env python3
"""Extracts, from retail captures of the window geometry, what a popup of the maximized window reads after ``resizeBy(0, 0)``, ``moveBy(10, 10)`` and ``moveTo(99999, 0)``, into ci/retail-popup-move-resize.json.

The e2e test ``tests/test_a_popup_moves_and_resizes_as_declared_e2e.py`` compares a popup of ours with what RETAIL Firefox 159 on Windows read. Its table was typed by hand, and the claim in its docstring that
``resizeBy(0, 0)`` changes nothing was wrong at a real 150% (retail reads an inner width of 501 after it, 500 before; the outer size is the same). The numbers are read from the captures, never typed:

  * ``<round>/<dpr>/<panel>/<launch>/raw.json``, step ``popup_move_resize``: a popup opened with ``width=500,height=400`` from the maximized main window, read at four moments, ``initial`` (as opened),
    ``resized`` (after ``resizeBy(0, 0)``), ``moved`` (after ``moveBy(10, 10)``) and ``moved_to`` (after ``moveTo(99999, 0)``). The moments are keys of a sorted object, so the ORDER is not in the file; it is
    read from the values and checked: the position is the opened one at ``initial`` and ``resized`` and moves at ``moved`` and ``moved_to``, which no other order gives.
  * The rounds named on the command line (``--rounds``) must all have the step for the four display cases, in launches ``a`` and ``b``, and must all give the same readings, or the extraction fails: a value two
    rounds or two launches disagree on is not a value.

  * Phase 3 of the test (``move_to_far_right``) has its own capture, ``popup-move-to/<date>/<dpr>/<panel>/a/raw.json`` (format ``retail-popup-move-to/1``), made in exactly the test's order: the
    third popup of one browser launch (``phases_planned`` is ``resize_by_zero``, ``move_by``, ``move_to_far_right``), a fresh popup opened with ``width=500,height=400``, ``moveBy(10, 10)``, ``moveTo(99999, 0)``.
    Launch ``a`` is that order and the only one read; launch ``b`` runs the phase as its first popup, which at scale 1.5 is another window (inner width 499, ``moveTo`` stops at 766), so it is not
    a second reading of the same thing and is not compared. The sha256 of every raw.json is checked against the ``meta.json`` of its scale before it is read, and the run id, the browser (version, build id,
    installer sha256) and the sha256 of ``firefox.exe`` and ``xul.dll`` (``run-info.json``) are recorded in the section ``move_to_far_right`` of the file. The test reads ``moved`` and ``moved_to`` of phase 3
    from that section; phase 1 (``initial``, ``resized``) still reads ``cases``, from the four rounds above.

The file records, for every raw.json read, its path and sha256, and the browser (version, build id, installer sha256). The wrapper's CI has no capture, so the tests read the committed file and this
module's functions are tested on a small sample (tests/test_the_retail_popup_moves_and_resizes_are_extracted_from_the_capture_not_typed.py). One command regenerates the file:

    python scripts/extract_retail_popup_move_resize.py --captures <RetailCaptures>/captures --rounds 2026-11-29-window-geometry-r8 2026-11-30-window-geometry-r9 2026-11-30-window-geometry-r11 2026-12-01-window-geometry-r12 --commit <RetailCaptures commit> \
        --move-to-capture <RetailCaptures>/captures/firefox-159.0/windows-server-2025/popup-move-to/2026-12-02 --move-to-run-id <id of the run> --move-to-commit <RetailCaptures commit> --write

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
#: ``popup-move-to`` capture: the format of its raw.json and meta.json, the phase, and the order of phases of launch ``a`` (the test's order: phase 3 is the third popup).
MOVE_TO_FORMAT = "retail-popup-move-to/1"
MOVE_TO_META_FORMAT = "retail-popup-move-to-meta/1"
MOVE_TO_STEP = "phase_move_to_far_right"
MOVE_TO_MOMENTS = ("initial", "moved", "moved_to")
MOVE_TO_PHASES = ["resize_by_zero", "move_by", "move_to_far_right"]
MOVE_TO_BINARIES = ("firefox.exe", "xul.dll")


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


def move_to_reading(moment: Dict[str, Any], where: str) -> Dict[str, Any]:
    """One moment of the ``popup-move-to`` format (short keys: ``iw``, ``ih``, ``ow``, ``oh``, ``sx``, ``sy``, ``availL``, ``availW``), in the shape of ``moment_reading``."""
    try:
        return {
            "inner": [moment["iw"], moment["ih"]],
            "outer": [moment["ow"], moment["oh"]],
            "screen": [moment["sx"], moment["sy"]],
            "avail": [moment["availL"], moment["availW"]],
        }
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s: the moment lacks %s" % (where, exc))


def read_move_to(raw: Dict[str, Any], where: str) -> Dict[str, Dict[str, Any]]:
    if raw.get("format") != MOVE_TO_FORMAT:
        raise ExtractError("%s has the format %r, not %r" % (where, raw.get("format"), MOVE_TO_FORMAT))
    if raw.get("error") is not None:
        raise ExtractError("%s ends with the error %r" % (where, raw.get("error")))
    if raw.get("phases_planned") != MOVE_TO_PHASES:
        raise ExtractError("%s ran the phases %r, not %r: phase 3 is not the third popup of the browser, the order of the test" % (where, raw.get("phases_planned"), MOVE_TO_PHASES))
    try:
        step = raw["steps"][MOVE_TO_STEP]
        moments = step["moments"]
    except (KeyError, TypeError):
        raise ExtractError("%s has no step %s with moments" % (where, MOVE_TO_STEP))
    if step.get("features") != FEATURES:
        raise ExtractError("%s: the popup was opened with %r, not %r" % (where, step.get("features"), FEATURES))
    if step.get("calls") != {"moved": "window.moveBy(10, 10)", "moved_to": "window.moveTo(99999, 0)"}:
        raise ExtractError("%s: the calls are %r, not moveBy(10, 10) then moveTo(99999, 0)" % (where, step.get("calls")))
    missing = [m for m in MOVE_TO_MOMENTS if m not in moments]
    if missing:
        raise ExtractError("%s lacks the moments %r: no retail value, none invented" % (where, missing))
    readings = {m: move_to_reading(moments[m], "%s %s" % (where, m)) for m in MOVE_TO_MOMENTS}
    opened, moved, moved_to = (readings[m]["screen"] for m in MOVE_TO_MOMENTS)
    if not (moved != opened and moved_to != moved):
        raise ExtractError("%s: the positions %r do not follow the order initial, moved, moved_to" % (where, {m: readings[m]["screen"] for m in MOVE_TO_MOMENTS}))
    return readings


def build_move_to(capture: Path, run_id: str, commit: str) -> Dict[str, Any]:
    """The section ``move_to_far_right``: launch ``a`` of the four display cases of one ``popup-move-to`` capture folder (the date folder), each raw.json checked against the sha256 of its ``meta.json``."""
    run_info_path = capture / "run-info.json"
    if not run_info_path.is_file():
        raise ExtractError("missing %s" % run_info_path)
    run_info = json.loads(run_info_path.read_text(encoding="utf-8"))
    try:
        binaries = {name: run_info["binaries"][name]["sha256"] for name in MOVE_TO_BINARIES}
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s lacks the sha256 of %s" % (run_info_path, exc))
    cases: Dict[str, Dict[str, Any]] = {}
    files: List[Dict[str, str]] = []
    browser: Optional[Dict[str, Any]] = None
    for dpr_dir, panel, scale in DISPLAYS:
        meta_path = capture / dpr_dir / "meta.json"
        path = capture / dpr_dir / panel / "a" / "raw.json"
        for needed in (meta_path, path):
            if not needed.is_file():
                raise ExtractError("missing %s" % needed)
        meta_file = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta_file.get("format") != MOVE_TO_META_FORMAT:
            raise ExtractError("%s has the format %r, not %r" % (meta_path, meta_file.get("format"), MOVE_TO_META_FORMAT))
        want = (meta_file.get("raw_sha256") or {}).get("%s/a/raw.json" % panel)
        have = sha256_of(path)
        if want != have:
            raise ExtractError("%s has the sha256 %s, its meta.json says %s: the file is not the one the capture wrote" % (path, have, want))
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("dpr_asked") != scale or raw.get("launch") != "a":
            raise ExtractError("%s asks scale %r launch %r, not %r launch 'a'" % (path, raw.get("dpr_asked"), raw.get("launch"), scale))
        found = {"firefox_version": raw["firefox_version"], "build_id": raw["build_id"], "installer_sha256": raw["installer_sha256"]}
        if found != {k: meta_file.get(k) for k in found}:
            raise ExtractError("%s is not the browser its meta.json names: %r" % (path, found))
        if browser not in (None, found):
            raise ExtractError("%s is not the same browser as the others: %r and %r" % (path, found, browser))
        browser = found
        cases[case_id(panel, scale)] = read_move_to(raw, str(path))
        files.append({"path": "%s/%s/a/raw.json" % (dpr_dir, panel), "sha256": have})
    named = (run_info.get("build") or {}).get("build_id")
    if named != (browser or {}).get("build_id"):
        raise ExtractError("%s names the build %r, the raw files %r" % (run_info_path, named, (browser or {}).get("build_id")))
    return {
        "about": "What retail Firefox reads in the third popup of one launch (phase 3 of the test, in the test's order) after moveBy(10, 10) and moveTo(99999, 0), per display case, launch a of the popup-move-to capture. Never edited by hand.",
        "capture": {
            "run_id": run_id,
            "retail_captures_commit": commit,
            "folder": capture.name,
            "format": MOVE_TO_FORMAT,
            "launch": "a",
            "popup_features": FEATURES,
            "popup_ordinal": 3,
            "moments_in_order": list(MOVE_TO_MOMENTS),
            "browser": browser,
            "binaries_sha256": binaries,
        },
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
    parser.add_argument("--move-to-capture", required=True, type=Path, help="the date folder of the popup-move-to capture (with run-info.json and the dpr folders)")
    parser.add_argument("--move-to-run-id", required=True, help="the id of the run that made the popup-move-to capture")
    parser.add_argument("--move-to-commit", required=True, help="the RetailCaptures commit the popup-move-to capture is in")
    parser.add_argument("--write", action="store_true", help="write ci/retail-popup-move-resize.json; without it the committed file is compared with the captures")
    args = parser.parse_args(argv)
    try:
        data = build(args.captures, args.rounds, args.commit)
        data["move_to_far_right"] = build_move_to(args.move_to_capture, args.move_to_run_id, args.move_to_commit)
        text = dumps(data)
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
