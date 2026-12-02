#!/usr/bin/env python3
"""Extracts, from the retail capture ``popup-move-to``, what a popup of the maximized window reads after ``resizeBy(0, 0)``, ``moveBy(10, 10)`` and ``moveTo(99999, 0)``, per display case, per phase of the wrapper test and
per POSITION in the browser's life, into ci/retail-popup-move-resize.json.

The e2e test ``tests/test_a_popup_moves_and_resizes_as_declared_e2e.py`` compares a popup of ours with what RETAIL Firefox 159 on Windows read. An expected value comes from a capture of the SAME sequence,
position in the browser's life included: at a real 150% retail opens the FIRST popup of a browser one device pixel narrower (inner width 499, outer 514) than every popup after it (500, 515), ``resizeBy(0, 0)``
leaves the first at 499 and takes a later one to 501, and ``moveTo(99999, 0)`` stops at 766 for the first and 765 for a later one. The numbers are read from the capture, never typed:

  * ``popup-move-to/<date>/<dpr>/<panel>/<launch>/raw.json`` (format ``retail-popup-move-to/1``), four launches per display case, each popup opened by a real click with ``width=500,height=400`` and closed before the next:
    ``a`` the test's order (phase 1 ``resizeBy(0, 0)``, phase 2 ``moveBy(10, 10)``, phase 3 ``moveBy(10, 10)`` then ``moveTo(99999, 0)``: phase 1 is the first popup of the browser), ``b`` phase 3 alone, ``c`` a throwaway
    popup (no call) and then the three phases, ``d`` phase 2 alone. Every phase is thus read as the first popup of a browser (``first``: a, d, b) and as a later popup (``later``: c; a and c; a and c). Each step carries
    its ordinal; the plan of every launch, the calls, the features, the close of every popup and the order of the moments are checked, and popups of the same phase and position must read the same, or the extraction fails.
  * The sha256 of every raw.json is checked against the ``meta.json`` of its scale before it is read, and the run id, the browser (version, build id, installer sha256) and the sha256 of ``firefox.exe`` and
    ``xul.dll`` (``run-info.json``) are recorded.
  * The window-geometry rounds named on the command line (``--rounds``; step ``popup_move_resize``: ``initial`` and ``resized`` as a later popup after many steps) are cross-checked: what they read after
    ``resizeBy(0, 0)`` must be what some position of the capture reads (at 1.5: 500 then 501, the ``later`` popup), or the extraction fails, an anomaly reported and not chosen. They must agree with each other
    (all rounds, launches ``a`` and ``b``). The test does not read them.

Each phase of the test asserts against the position it has in the test: phase 1 is the first popup of its browser (``first``), phases 2 and 3 are later ones.

The wrapper's CI has no capture, so the tests read the committed file and this module's functions are tested on a small sample (tests/test_the_retail_popup_moves_and_resizes_are_extracted_from_the_capture_not_typed.py).
One command regenerates the file:

    python scripts/extract_retail_popup_move_resize.py --captures <RetailCaptures>/captures --rounds 2026-11-29-window-geometry-r8 2026-11-30-window-geometry-r9 2026-11-30-window-geometry-r11 2026-12-01-window-geometry-r12 --commit <RetailCaptures commit>         --move-to-capture <RetailCaptures>/captures/firefox-159.0/windows-server-2025/popup-move-to/2026-12-02 --move-to-run-id <id of the run> --move-to-commit <RetailCaptures commit> --write

and the same without ``--write`` compares the committed file with what the captures give (the check).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract_retail_popup_sizes import BROWSER_DIR, DISPLAYS, ExtractError, case_id, sha256_of  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "ci" / "retail-popup-move-resize.json"
MOMENTS = ("initial", "resized", "moved", "moved_to")
FEATURES = "width=500,height=400"
#: ``popup-move-to`` capture: the format of its raw.json and meta.json, the phase, and the order of phases of launch ``a`` (the test's order: phase 3 is the third popup).
MOVE_TO_FORMAT = "retail-popup-move-to/1"
MOVE_TO_META_FORMAT = "retail-popup-move-to-meta/1"
POSITION_FIRST = "first"
POSITION_LATER = "later"
MOVE_TO_PHASES = ["resize_by_zero", "move_by", "move_to_far_right"]
#: The launches of the capture and the popups each opens in order (``scripts/popup_move_to/run.py``, LAUNCHES): a is the test's order (phase 1 is the first popup of the browser); b phase 3 alone; c a throwaway
#: popup opened and closed first (no call), then the three phases; d phase 2 alone. Every phase is thus read as the first popup of a browser and as a later one.
MOVE_TO_LAUNCHES = {
    "a": ["resize_by_zero", "move_by", "move_to_far_right"],
    "b": ["move_to_far_right"],
    "c": ["throwaway", "resize_by_zero", "move_by", "move_to_far_right"],
    "d": ["move_by"],
}
MOVE_TO_MOMENTS = {
    "throwaway": ("initial",),
    "resize_by_zero": ("initial", "resized"),
    "move_by": ("initial", "moved"),
    "move_to_far_right": ("initial", "moved", "moved_to"),
}
MOVE_TO_CALLS = {
    "throwaway": {},
    "resize_by_zero": {"resized": "window.resizeBy(0, 0)"},
    "move_by": {"moved": "window.moveBy(10, 10)"},
    "move_to_far_right": {"moved": "window.moveBy(10, 10)", "moved_to": "window.moveTo(99999, 0)"},
}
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


def position_of(ordinal: int) -> str:
    """``first``: the first popup the browser opens; ``later``: any popup after it (a throwaway popup counts)."""
    return POSITION_FIRST if ordinal == 1 else POSITION_LATER


def read_launch(raw: Dict[str, Any], launch: str, where: str) -> List[Tuple[str, int, Dict[str, Dict[str, Any]]]]:
    """``[(phase, ordinal, readings)]`` of one launch of the ``popup-move-to`` capture, each phase checked against the plan of the launch, its calls and the order of its moments."""
    if raw.get("format") != MOVE_TO_FORMAT:
        raise ExtractError("%s has the format %r, not %r" % (where, raw.get("format"), MOVE_TO_FORMAT))
    if raw.get("error") is not None:
        raise ExtractError("%s ends with the error %r" % (where, raw.get("error")))
    if raw.get("launch") != launch:
        raise ExtractError("%s is launch %r, not %r" % (where, raw.get("launch"), launch))
    if raw.get("phases_planned") != MOVE_TO_LAUNCHES[launch]:
        raise ExtractError("%s ran the popups %r, not %r: the position of a phase in the browser's life is not the one this launch is for" % (
            where, raw.get("phases_planned"), MOVE_TO_LAUNCHES[launch]))
    found = []
    for ordinal, phase in enumerate(MOVE_TO_LAUNCHES[launch], 1):
        label = "%s step phase_%s" % (where, phase)
        try:
            step = raw["steps"]["phase_" + phase]
            moments = step["moments"]
        except (KeyError, TypeError):
            raise ExtractError("%s is missing: no retail value, none invented" % label)
        if step.get("ordinal") != ordinal:
            raise ExtractError("%s is popup number %r of the browser, the plan says %r" % (label, step.get("ordinal"), ordinal))
        if step.get("features") != FEATURES:
            raise ExtractError("%s: the popup was opened with %r, not %r" % (label, step.get("features"), FEATURES))
        if step.get("closed") is not True:
            raise ExtractError("%s: the popup was not closed (%r), the next popup would not be the next one of a test that closes each" % (label, step.get("closed")))
        if step.get("calls") != MOVE_TO_CALLS[phase]:
            raise ExtractError("%s: the calls are %r, not %r" % (label, step.get("calls"), MOVE_TO_CALLS[phase]))
        wanted = MOVE_TO_MOMENTS[phase]
        missing = [m for m in wanted if m not in moments]
        if missing:
            raise ExtractError("%s lacks the moments %r: no retail value, none invented" % (label, missing))
        readings = {m: move_to_reading(moments[m], "%s %s" % (label, m)) for m in wanted}
        at = {m: readings[m]["screen"] for m in wanted}
        if phase == "resize_by_zero":
            in_order = at["resized"] == at["initial"]
        elif phase == "move_by":
            in_order = at["moved"] != at["initial"]
        elif phase == "move_to_far_right":
            in_order = at["moved"] != at["initial"] and at["moved_to"] != at["moved"]
        else:
            in_order = True
        if not in_order:
            raise ExtractError("%s: the positions %r do not follow the order %r" % (label, at, list(wanted)))
        if phase != "throwaway":
            found.append((phase, ordinal, readings))
    return found


def build_move_to(capture: Path, run_id: str, commit: str) -> Dict[str, Any]:
    """The readings of every phase as the first popup of a browser and as a later popup: the four launches of the four display cases of one ``popup-move-to`` capture folder (the date folder), each
    raw.json checked against the sha256 of its ``meta.json``. Popups of the same phase and the same position (``first``, ``later``) must read the same, or the extraction fails."""
    run_info_path = capture / "run-info.json"
    if not run_info_path.is_file():
        raise ExtractError("missing %s" % run_info_path)
    run_info = json.loads(run_info_path.read_text(encoding="utf-8"))
    try:
        binaries = {name: run_info["binaries"][name]["sha256"] for name in MOVE_TO_BINARIES}
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s lacks the sha256 of %s" % (run_info_path, exc))
    cases: Dict[str, Dict[str, Dict[str, Dict[str, Any]]]] = {}
    sources: Dict[str, Dict[str, Dict[str, List[str]]]] = {}
    files: List[Dict[str, str]] = []
    browser: Optional[Dict[str, Any]] = None
    for dpr_dir, panel, scale in DISPLAYS:
        meta_path = capture / dpr_dir / "meta.json"
        if not meta_path.is_file():
            raise ExtractError("missing %s" % meta_path)
        meta_file = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta_file.get("format") != MOVE_TO_META_FORMAT:
            raise ExtractError("%s has the format %r, not %r" % (meta_path, meta_file.get("format"), MOVE_TO_META_FORMAT))
        groups: Dict[Tuple[str, str], List[Tuple[str, int, Dict[str, Dict[str, Any]]]]] = {}
        for launch in MOVE_TO_LAUNCHES:
            path = capture / dpr_dir / panel / launch / "raw.json"
            if not path.is_file():
                raise ExtractError("missing %s" % path)
            want = (meta_file.get("raw_sha256") or {}).get("%s/%s/raw.json" % (panel, launch))
            have = sha256_of(path)
            if want != have:
                raise ExtractError("%s has the sha256 %s, its meta.json says %s: the file is not the one the capture wrote" % (path, have, want))
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("dpr_asked") != scale:
                raise ExtractError("%s asks scale %r, not %r" % (path, raw.get("dpr_asked"), scale))
            found = {"firefox_version": raw["firefox_version"], "build_id": raw["build_id"], "installer_sha256": raw["installer_sha256"]}
            if found != {k: meta_file.get(k) for k in found}:
                raise ExtractError("%s is not the browser its meta.json names: %r" % (path, found))
            if browser not in (None, found):
                raise ExtractError("%s is not the same browser as the others: %r and %r" % (path, found, browser))
            browser = found
            for phase, ordinal, readings in read_launch(raw, launch, str(path)):
                groups.setdefault((phase, position_of(ordinal)), []).append((launch, ordinal, readings))
            files.append({"path": "%s/%s/%s/raw.json" % (dpr_dir, panel, launch), "sha256": have})
        case: Dict[str, Dict[str, Dict[str, Any]]] = {}
        origin: Dict[str, Dict[str, List[str]]] = {}
        for phase in MOVE_TO_PHASES:
            for position in (POSITION_FIRST, POSITION_LATER):
                group = groups.get((phase, position))
                if not group:
                    raise ExtractError("%s %s: no capture of %s as the %s popup of a browser: no retail value, none invented" % (dpr_dir, panel, phase, position))
                first_launch, first_ordinal, first_readings = group[0]
                for launch, ordinal, readings in group[1:]:
                    if readings != first_readings:
                        raise ExtractError("%s %s %s: the %s popup number %d of launch %s reads %r, popup number %d of launch %s read %r: popups of one position must agree" % (
                            dpr_dir, panel, phase, position, ordinal, launch, readings, first_ordinal, first_launch, first_readings))
                case.setdefault(phase, {})[position] = first_readings
                origin.setdefault(phase, {})[position] = ["%s#%d" % (launch, ordinal) for launch, ordinal, _ in group]
        cases[case_id(panel, scale)] = case
        sources[case_id(panel, scale)] = origin
    named = (run_info.get("build") or {}).get("build_id")
    if named != (browser or {}).get("build_id"):
        raise ExtractError("%s names the build %r, the raw files %r" % (run_info_path, named, (browser or {}).get("build_id")))
    return {
        "about": "What retail Firefox reads in a popup of the maximized window, per display case, per phase of the wrapper test (resize_by_zero, move_by, move_to_far_right) and per position in the browser's life "
                 "(first: the first popup the browser opens; later: any popup after it), from the popup-move-to capture; a test phase asserts against the position it has in the test. Extracted by "
                 "scripts/extract_retail_popup_move_resize.py. Never edited by hand.",
        "capture": {
            "run_id": run_id,
            "retail_captures_commit": commit,
            "folder": capture.name,
            "format": MOVE_TO_FORMAT,
            "popup_features": FEATURES,
            "launches": MOVE_TO_LAUNCHES,
            "browser": browser,
            "binaries_sha256": binaries,
        },
        "files": files,
        "sources": sources,
        "cases": cases,
    }


def cross_check(rounds: Dict[str, Any], cases: Dict[str, Any]) -> Dict[str, List[str]]:
    """What the window-geometry rounds read for a popup after ``resizeBy(0, 0)`` (``initial``, ``resized``) must be what SOME position of the popup-move-to capture reads (the rounds ran it as a later popup,
    after other popups): a value no position reproduces is an anomaly, reported, not chosen. Returns, per case, the positions that reproduce it."""
    reproduced_by: Dict[str, List[str]] = {}
    for case, moments in rounds["cases"].items():
        reproduced_by[case] = [pos for pos, got in cases[case]["resize_by_zero"].items() if all(got[m] == moments[m] for m in ("initial", "resized"))]
        if not reproduced_by[case]:
            raise ExtractError("%s: the rounds read %r after resizeBy(0, 0), no position of the popup-move-to capture reads that (%r)" % (
                case, {m: moments[m] for m in ("initial", "resized")}, cases[case]["resize_by_zero"]))
    return reproduced_by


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
        rounds = build(args.captures, args.rounds, args.commit)
        data = build_move_to(args.move_to_capture, args.move_to_run_id, args.move_to_commit)
        data["rounds_cross_check"] = {
            "about": "The window-geometry rounds (a popup after resizeBy(0, 0) as a later popup of a long browser life) read what the positions listed in reproduced_by read in the popup-move-to capture; they are not read by the test.",
            "capture": rounds["capture"],
            "files": rounds["files"],
            "reproduced_by": cross_check(rounds, data["cases"]),
        }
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
