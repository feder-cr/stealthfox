#!/usr/bin/env python3
"""Extracts, from the retail capture ``popup-move-to``, what a popup of the maximized window reads after ``resizeBy(0, 0)``, ``moveBy(10, 10)`` and ``moveTo(99999, 0)``, per display case and per phase of the
wrapper test, in the state of a profile whose XUL store holds the main window's entry, into ci/retail-popup-move-resize.json.

The e2e test ``tests/test_a_popup_moves_and_resizes_as_declared_e2e.py`` compares a popup of ours with what RETAIL Firefox 159 on Windows read. Mozilla's ``LoadPersistentWindowState`` (AppWindow.cpp:2322-2350) gives a popup
the stored spec of the main window when the store has the entry and leaves it its own spec when it has not. A real user's profile has the entry (any maximize, resize or activation after the chrome loads writes it,
AppWindow.cpp :2549, :2561, :2625, :2771), a NEW profile that nothing has changed does not: there the FIRST popup is born with its own spec and reads one device pixel less at 150% (inner width 499, outer 514, against 500
and 515) and, in some runs, at 125% (inner height 399). So EVERY popup of the test, the first included, expects the numbers of the STORED state. They are read, never typed:

  * ``popup-move-to/<date>/<dpr>/<panel>/<launch>/raw.json`` (format ``retail-popup-move-to/1``), four launches per display case, each popup opened by a real click with ``width=500,height=400`` and closed before the next:
    ``a`` the test's order, ``b`` phase 3 alone, ``c`` a throwaway popup (no call) and then the three phases, ``d`` phase 2 alone. The popups after the first of a launch (``later``: c; a and c; a and c) were opened after the
    first one closed and the main window was activated again, with the entry in the store: they are the expectations (``cases``). The plan of every launch, the calls, the features, the close of every popup and the order
    of the moments are checked, and popups of the same phase and position must read the same, or the extraction fails.
  * The sha256 of every raw.json is checked against the ``meta.json`` of its scale before it is read, and the run id, the browser (version, build id, installer sha256) and the sha256 of ``firefox.exe`` and
    ``xul.dll`` (``run-info.json``) are recorded.
  * ``scripts/retail_popup_formula.py`` is the formula of the size of a popup (the code of Mozilla it follows is in its docstring), with the fresh spec and with the stored spec. The extraction applies it with the STORED
    spec to EVERY popup captured while the store held the entry and REFUSES TO WRITE if one cell disagrees: the later popups of every ``--move-to-capture`` and ``--move-to-also`` folder, the popups of
    ``--second-session-capture`` whose ``store_before`` had the main-window entry (the profile is closed after session 1 and opened again), and the ``popup_move_resize`` of the window-geometry rounds named on the command line
    (``--rounds``). The frame (border, client origin, chrome) is read from the same rounds. The expectations must also be what the formula gives (``stored_spec_formula``).
  * The first popups (ordinal 1) are not expectations. They are recorded as a note, ``new_profile_state``, with the run ids: those of the second session with no entry in the store (``entry_recorded`` false) must be
    reproduced by the formula with the FRESH spec, those of the popup-move-to runs (store not recorded) by the fresh or the stored spec; the note says which cells the fresh spec reproduces and which it does not.

The wrapper's CI has no capture, so the tests read the committed file and this module's functions are tested on a small sample (tests/test_the_retail_popup_moves_and_resizes_are_extracted_from_the_capture_not_typed.py).
One command regenerates the file:

    python scripts/extract_retail_popup_move_resize.py --captures <RetailCaptures>/captures --rounds 2026-11-29-window-geometry-r8 2026-11-30-window-geometry-r9 2026-11-30-window-geometry-r11 2026-12-01-window-geometry-r12 --commit <RetailCaptures commit>         --move-to-capture <RetailCaptures>/captures/firefox-159.0/windows-server-2025/popup-move-to/2026-12-02-b --move-to-run-id <id of the run> --move-to-commit <RetailCaptures commit>         --move-to-also <RetailCaptures>/captures/firefox-159.0/windows-server-2025/popup-move-to/2026-12-02 <id of its run>         --second-session-capture <RetailCaptures>/captures/firefox-159.0/windows-server-2025/popup-move-to-second-session/2026-12-02 --second-session-run-id <id of the run> --write

and the same without ``--write`` compares the committed file with what the captures give (the check).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import retail_popup_formula as formula  # noqa: E402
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


def cross_check(rounds: Dict[str, Any], cases: Dict[str, Any]) -> Dict[str, str]:
    """What the window-geometry rounds read for a popup after ``resizeBy(0, 0)`` (``initial``, ``resized``) must be what the popup of the stored state reads in the popup-move-to capture (the rounds ran it as a
    later popup, after other popups): a value that is not the same is an anomaly, reported, not chosen. Returns, per case, the state that reproduces it."""
    reproduced_by: Dict[str, str] = {}
    for case, moments in rounds["cases"].items():
        got = cases[case]["resize_by_zero"]
        if not all(got[m] == moments[m] for m in ("initial", "resized")):
            raise ExtractError("%s: the rounds read %r after resizeBy(0, 0), the stored state of the popup-move-to capture reads %r" % (
                case, {m: moments[m] for m in ("initial", "resized")}, {m: got[m] for m in ("initial", "resized")}))
        reproduced_by[case] = STATE_STORED
    return reproduced_by


# ---- the formula with the STORED spec must reproduce every popup captured while the store held the main window's entry ----

STATE_STORED = "stored"
STATE_NEW_PROFILE = "new-profile"
STATE_UNRECORDED_FIRST = "first-popup-store-not-recorded"
SECOND_SESSION_FORMAT = "retail-popup-second-session/1"
SECOND_SESSION_LAUNCH = "second-session"
#: ``(inner, outer, window)`` of one moment of a popup, as ``retail_popup_formula.observed_sizes`` takes them.
Moments = Dict[str, Dict[str, Dict[str, int]]]


def _window_size(native: Dict[str, Any], where: str) -> Tuple[int, int]:
    try:
        rect = native["window_rect"]
        return rect[2] - rect[0], rect[3] - rect[1]
    except (KeyError, TypeError, IndexError) as exc:
        raise ExtractError("%s: the moment has no native window_rect (%s)" % (where, exc))


def _observed(inner, outer, native: Dict[str, Any], where: str) -> Dict[str, Dict[str, int]]:
    return formula.observed_sizes(tuple(inner), tuple(outer), _window_size(native, where))


def avail_css(steps: Dict[str, Any], where: str) -> Tuple[int, int]:
    """The work area in CSS pixels the page of the maximized main window read."""
    try:
        content = steps["maximized"]["content"]
    except (KeyError, TypeError):
        raise ExtractError("%s has no step maximized with content" % where)
    for source in (content, (content.get("probe") or {}).get("screen") or {}):
        if "availWidth" in source and "availHeight" in source:
            return source["availWidth"], source["availHeight"]
    raise ExtractError("%s: the maximized main window has no availWidth and availHeight" % where)


def frame_of_popup(raw: Dict[str, Any], scale: float, where: str) -> formula.Frame:
    """The frame of the popup ``width=500,height=400`` in device pixels, read from the capture: the border (the maximized window starts at minus the border), the client origin below the top of the popup's
    window, and the chrome above its content (``mozInnerScreenY`` minus ``screenY``, in device pixels)."""
    try:
        steps = raw["steps"]
        border = -steps["maximized"]["native"]["window_rect"][0]
        popup = steps["popup"]
        if popup.get("features") != FEATURES:
            raise ExtractError("%s: the step popup was opened with %r, not %r" % (where, popup.get("features"), FEATURES))
        loaded = popup["content"]["early"]["load"]
        client_top = popup["native"]["client_origin"][1] - popup["native"]["window_rect"][1]
        ui = formula.round_half_up((loaded["mozInnerScreenY"] - loaded["screenY"]) * scale)
    except (KeyError, TypeError, IndexError) as exc:
        raise ExtractError("%s: the frame of the popup cannot be read (%s)" % (where, exc))
    return formula.Frame(border, client_top, ui)


def frames_from_rounds(captures: Path, rounds: List[str]) -> Dict[float, formula.Frame]:
    """The frame of every scale, from the window-geometry rounds (launches a and b, every round); two readings of one scale that differ are a failure."""
    frames: Dict[float, formula.Frame] = {}
    for dpr_dir, panel, scale in DISPLAYS:
        for round_name in rounds:
            for launch in ("a", "b"):
                path = captures / BROWSER_DIR / round_name / dpr_dir / panel / launch / "raw.json"
                if not path.is_file():
                    raise ExtractError("missing %s" % path)
                raw = json.loads(path.read_text(encoding="utf-8"))
                if "popup" not in (raw.get("steps") or {}):
                    continue
                frame = frame_of_popup(raw, scale, str(path))
                if frames.setdefault(scale, frame) != frame:
                    raise ExtractError("%s: the frame of the popup is %r, another capture of the scale %s read %r" % (path, frame, scale, frames[scale]))
        if scale not in frames:
            raise ExtractError("no capture of the rounds has the step popup at the scale %s: no frame, none invented" % scale)
    return frames


def _cell(case: str, source: str, run: str, scale: float, avail: Tuple[int, int], where: str, state: str, entry: Optional[bool], moments: Moments) -> Dict[str, Any]:
    return {"case": case, "source": source, "run": run, "scale": scale, "avail": avail, "cell": where, "state": state, "entry_recorded": entry, "moments": moments}


def move_to_cells(capture: Path, run_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Every popup of a ``popup-move-to`` capture folder: the first of a launch (ordinal 1) is a popup whose store state the run did not record, the ones after it were opened after the main window had been
    activated again by the first one closing. Every raw.json is checked against the sha256 of its meta.json."""
    cells: List[Dict[str, Any]] = []
    files: List[Dict[str, str]] = []
    for dpr_dir, panel, scale in DISPLAYS:
        meta_path = capture / dpr_dir / "meta.json"
        if not meta_path.is_file():
            raise ExtractError("missing %s" % meta_path)
        meta_file = json.loads(meta_path.read_text(encoding="utf-8"))
        for launch in MOVE_TO_LAUNCHES:
            path = capture / dpr_dir / panel / launch / "raw.json"
            if not path.is_file():
                raise ExtractError("missing %s" % path)
            have = sha256_of(path)
            want = (meta_file.get("raw_sha256") or {}).get("%s/%s/raw.json" % (panel, launch))
            if want != have:
                raise ExtractError("%s has the sha256 %s, its meta.json says %s: the file is not the one the capture wrote" % (path, have, want))
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("dpr_asked") != scale:
                raise ExtractError("%s asks scale %r, not %r" % (path, raw.get("dpr_asked"), scale))
            avail = avail_css(raw.get("steps") or {}, str(path))
            for ordinal, phase in enumerate(MOVE_TO_LAUNCHES[launch], 1):
                where = "%s %s#%d %s" % (capture.name, launch, ordinal, phase)
                try:
                    moments = raw["steps"]["phase_" + phase]["moments"]
                except (KeyError, TypeError):
                    raise ExtractError("%s step phase_%s is missing" % (path, phase))
                seen: Moments = {}
                for name in ("initial", "resized"):
                    if name in moments:
                        m = moments[name]
                        seen[name] = _observed((m["iw"], m["ih"]), (m["ow"], m["oh"]), m.get("native") or {}, "%s %s" % (where, name))
                cells.append(_cell(case_id(panel, scale), capture.name, run_id, scale, avail, where, STATE_UNRECORDED_FIRST if ordinal == 1 else STATE_STORED, None, seen))
            files.append({"path": "%s/%s/%s/%s/%s/raw.json" % (capture.parent.name, capture.name, dpr_dir, panel, launch), "sha256": have})
    return cells, files


def second_session_cells(capture: Path, run_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Every popup of the second session of a profile (``popup-move-to-second-session``): each carries the main-window entry of the XUL store recorded just before it (``store_before``): a popup opened with the entry
    present is of the stored state, one opened with no entry is of the new-profile state."""
    cells: List[Dict[str, Any]] = []
    files: List[Dict[str, str]] = []
    for dpr_dir, panel, scale in DISPLAYS:
        meta_path = capture / dpr_dir / "meta.json"
        if not meta_path.is_file():
            raise ExtractError("missing %s" % meta_path)
        meta_file = json.loads(meta_path.read_text(encoding="utf-8"))
        path = capture / dpr_dir / panel / SECOND_SESSION_LAUNCH / "raw.json"
        if not path.is_file():
            raise ExtractError("missing %s" % path)
        have = sha256_of(path)
        want = (meta_file.get("raw_sha256") or {}).get("%s/%s/raw.json" % (panel, SECOND_SESSION_LAUNCH))
        if want != have:
            raise ExtractError("%s has the sha256 %s, its meta.json says %s: the file is not the one the capture wrote" % (path, have, want))
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("format") != SECOND_SESSION_FORMAT:
            raise ExtractError("%s has the format %r, not %r" % (path, raw.get("format"), SECOND_SESSION_FORMAT))
        if raw.get("error") is not None or raw.get("dpr_asked") != scale or raw.get("phases_planned") != MOVE_TO_LAUNCHES["a"]:
            raise ExtractError("%s: error %r, scale %r, phases %r" % (path, raw.get("error"), raw.get("dpr_asked"), raw.get("phases_planned")))
        steps = (raw.get("session2") or {}).get("steps") or {}
        avail = avail_css(steps, str(path))
        for ordinal, phase in enumerate(MOVE_TO_LAUNCHES["a"], 1):
            where = "second-session/%s %s#%d %s" % (capture.name, SECOND_SESSION_LAUNCH, ordinal, phase)
            try:
                step = steps["phase_" + phase]
                before = step["store_before"]
                entry = before["memory"].get("width") is not None or before["disk"].get("entry") is not None
                moments = step["moments"]
            except (KeyError, TypeError, AttributeError):
                raise ExtractError("%s of %s has no store_before or no moments: the state of the store is not recorded" % (where, path))
            if step.get("ordinal") != ordinal:
                raise ExtractError("%s is popup number %r of the browser, the plan says %r" % (where, step.get("ordinal"), ordinal))
            seen: Moments = {}
            for name in ("initial", "resized"):
                if name in moments:
                    m = moments[name]
                    seen[name] = _observed((m["iw"], m["ih"]), (m["ow"], m["oh"]), m.get("native") or {}, "%s %s" % (where, name))
            cells.append(_cell(case_id(panel, scale), "second-session/" + capture.name, run_id, scale, avail, where, STATE_STORED if entry else STATE_NEW_PROFILE, entry, seen))
        files.append({"path": "%s/%s/%s/%s/%s/raw.json" % (capture.parent.name, capture.name, dpr_dir, panel, SECOND_SESSION_LAUNCH), "sha256": have})
    return cells, files


def rounds_cells(captures: Path, rounds: List[str]) -> List[Dict[str, Any]]:
    """The popup of ``popup_move_resize`` in the window-geometry rounds: a later popup after many steps of one browser (the store holds the main window)."""
    cells: List[Dict[str, Any]] = []
    for dpr_dir, panel, scale in DISPLAYS:
        for round_name in rounds:
            for launch in ("a", "b"):
                path = captures / BROWSER_DIR / round_name / dpr_dir / panel / launch / "raw.json"
                if not path.is_file():
                    raise ExtractError("missing %s" % path)
                raw = json.loads(path.read_text(encoding="utf-8"))
                avail = avail_css(raw.get("steps") or {}, str(path))
                try:
                    moments = raw["steps"]["popup_move_resize"]["moments"]
                except (KeyError, TypeError):
                    raise ExtractError("%s has no step popup_move_resize with moments" % path)
                where = "%s %s %s" % (round_name, dpr_dir, launch)
                seen: Moments = {}
                for name in ("initial", "resized"):
                    if name not in moments:
                        raise ExtractError("%s lacks the moment %r: no retail value, none invented" % (where, name))
                    m = moments[name]
                    seen[name] = _observed((m["innerWidth"], m["innerHeight"]), (m["outerWidth"], m["outerHeight"]), m.get("native") or {}, "%s %s" % (where, name))
                cells.append(_cell(case_id(panel, scale), round_name, "", scale, avail, where, STATE_STORED, None, seen))
    return cells


def check_cells(cells: List[Dict[str, Any]], frames: Dict[float, formula.Frame]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Applies the formula to every cell, and returns ``(summary, notes)``. A cell of the STORED state that the stored-spec formula does not reproduce, a cell of the NEW-PROFILE state (the store was seen with no
    entry) that the fresh-spec formula does not reproduce, or a first popup whose store was not recorded that neither reproduces, fails the extraction. ``notes`` has the cells of the two states that are
    not expectations (every first popup), each with whether the fresh and the stored spec reproduce it."""
    mismatches: List[str] = []
    notes: List[Dict[str, Any]] = []
    counts: Dict[str, Dict[str, int]] = {}
    for cell in cells:
        scale, avail = cell["scale"], tuple(cell["avail"])
        sizes = {spec: formula.popup_sizes(scale, avail, frames[scale], spec) for spec in formula.SPECS}
        reproduces = {spec: all(cell["moments"][m] == formula.expected_for_moment(sizes[spec], m) for m in cell["moments"]) for spec in formula.SPECS}
        state = cell["state"]
        ok = {STATE_STORED: reproduces[formula.STORED], STATE_NEW_PROFILE: reproduces[formula.FRESH], STATE_UNRECORDED_FIRST: reproduces[formula.FRESH] or reproduces[formula.STORED]}[state]
        counts.setdefault(cell["source"], {}).setdefault(state, 0)
        counts[cell["source"]][state] += 1
        if not ok:
            spec = formula.FRESH if state == STATE_NEW_PROFILE else formula.STORED
            mismatches.append("%s (%s, %s): read %r, the %s-spec formula gives %r" % (
                cell["cell"], cell["case"], state, cell["moments"], spec, {m: formula.expected_for_moment(sizes[spec], m) for m in cell["moments"]}))
        if state != STATE_STORED:
            notes.append({"source": cell["source"], "run": cell["run"], "case": cell["case"], "cell": cell["cell"], "entry_recorded": cell["entry_recorded"],
                          "fresh_spec_reproduces": reproduces[formula.FRESH], "stored_spec_reproduces": reproduces[formula.STORED]})
    if mismatches:
        raise ExtractError("the formula does not reproduce %d captured popups, nothing is written:\n  %s" % (len(mismatches), "\n  ".join(mismatches[:12])))
    summary = {"cells_checked": len(cells), "cells_by_source_and_state": counts}
    return summary, notes


def stored_expectations(cases: Dict[str, Any], cells: List[Dict[str, Any]], frames: Dict[float, formula.Frame]) -> Dict[str, Any]:
    """The numbers the formula gives with the stored spec, per case; the readings the test expects (``cases``, read from the later popups) must be those numbers, inner and outer, at every moment they have."""
    expected: Dict[str, Any] = {}
    for dpr_dir, panel, scale in DISPLAYS:
        case = case_id(panel, scale)
        avails = {tuple(c["avail"]) for c in cells if c["case"] == case}
        if len(avails) != 1:
            raise ExtractError("%s: the captures read the work area %r, not one" % (case, sorted(avails)))
        avail = avails.pop()
        sizes = formula.popup_sizes(scale, avail, frames[scale], formula.STORED)
        for phase, moments in cases[case].items():
            for name, reading in moments.items():
                if name not in ("initial", "resized"):
                    continue
                want = formula.expected_for_moment(sizes, name)
                got = {axis: {"inner": reading["inner"][i], "outer": reading["outer"][i]} for i, axis in enumerate(formula.AXES)}
                if any(got[axis]["inner"] != want[axis]["inner"] or got[axis]["outer"] != want[axis]["outer"] for axis in formula.AXES):
                    raise ExtractError("%s %s %s: the capture's later popup reads %r, the stored-spec formula gives %r" % (case, phase, name, got, want))
        expected[case] = {"scale": scale, "avail_css": list(avail), "frame": frames[scale]._asdict(), "sizes": sizes}
    return expected


def stored_state_of(data: Dict[str, Any]) -> Dict[str, Any]:
    """``build_move_to``'s readings by position, reduced to what the test expects: the popup of the stored state (the ``later`` readings). The ``first`` readings are the new-profile state, not expectations."""
    return {case: {phase: positions[POSITION_LATER] for phase, positions in phases.items()} for case, phases in data["cases"].items()}


def dumps(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2) + "\n"


def build_all(args: argparse.Namespace) -> Dict[str, Any]:
    rounds = build(args.captures, args.rounds, args.commit)
    data = build_move_to(args.move_to_capture, args.move_to_run_id, args.move_to_commit)
    frames = frames_from_rounds(args.captures, args.rounds)
    cells, check_files = move_to_cells(args.move_to_capture, args.move_to_run_id)
    runs = [{"folder": args.move_to_capture.name, "run_id": args.move_to_run_id}]
    for folder, run_id in args.move_to_also or []:
        more, more_files = move_to_cells(Path(folder), run_id)
        cells += more
        check_files += more_files
        runs.append({"folder": Path(folder).name, "run_id": run_id})
    session_cells, session_files = second_session_cells(args.second_session_capture, args.second_session_run_id)
    cells += session_cells
    check_files += session_files
    runs.append({"folder": "popup-move-to-second-session/%s" % args.second_session_capture.name, "run_id": args.second_session_run_id})
    cells += rounds_cells(args.captures, args.rounds)
    summary, notes = check_cells(cells, frames)
    cases = stored_state_of(data)
    expected = stored_expectations(cases, cells, frames)
    first_readings = {case: {phase: positions[POSITION_FIRST] for phase, positions in phases.items()} for case, phases in data["cases"].items()}
    data["cases"] = cases
    data["sources"] = {case: {phase: positions[POSITION_LATER] for phase, positions in phases.items()} for case, phases in data["sources"].items()}
    data["about"] = ("What retail Firefox reads in a popup of the maximized window, per display case and per phase of the wrapper test (resize_by_zero, move_by, move_to_far_right), in the state of a profile whose XUL store "
                     "holds the main window's entry (a real user's profile: any maximize, resize or activation after the chrome loads writes it), from the popup-move-to capture; every popup captured in that state "
                     "is reproduced by the formula of scripts/retail_popup_formula.py with the stored spec, or the extraction refuses to write. Extracted by scripts/extract_retail_popup_move_resize.py. Never edited by hand.")
    data["stored_spec_formula"] = {
        "about": "The formula (scripts/retail_popup_formula.py) with the STORED spec reproduces every popup captured while the store held the main window's entry: the later popups of the popup-move-to runs, "
                 "the popups of the second session whose store_before had the entry, and the popup_move_resize of the window-geometry rounds. The frame is read from the capture (the border of the maximized "
                 "window, the client origin and the chrome of the popup of the rounds).",
        "checked": summary,
        "runs": runs,
        "cases": expected,
    }
    data["new_profile_state"] = {
        "about": "New-profile state: the first popup a browser opens, captured with a fresh profile whose store had no main-window entry (the second session at 1.25, 1.5 and 2, recorded: entry_recorded false) or whose "
                 "store was not recorded (the popup-move-to runs, entry_recorded null). Not an expectation of any test. The formula with the FRESH spec reproduces them; the cells where the fresh spec does not "
                 "(fresh_spec_reproduces false) read the stored-spec numbers.",
        "runs": runs,
        "first_popup_readings_of_the_extracted_run": first_readings,
        "cells": notes,
    }
    own = "%s/%s/" % (args.move_to_capture.parent.name, args.move_to_capture.name)
    data["files"] = data["files"] + [f for f in check_files if not f["path"].startswith(own)]
    data["rounds_cross_check"] = {
        "about": "The window-geometry rounds (a popup after resizeBy(0, 0) as a later popup of a long browser life) read what the stored state reads in the popup-move-to capture; they are not read by the test.",
        "capture": rounds["capture"],
        "files": rounds["files"],
        "reproduced_by": cross_check(rounds, cases),
    }
    return data


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--captures", required=True, type=Path, help="the captures folder of RetailCaptures")
    parser.add_argument("--rounds", required=True, nargs="+")
    parser.add_argument("--commit", required=True, help="the RetailCaptures commit the rounds are in")
    parser.add_argument("--move-to-capture", required=True, type=Path, help="the date folder of the popup-move-to capture the expectations are read from (with run-info.json and the dpr folders)")
    parser.add_argument("--move-to-run-id", required=True, help="the id of the run that made the popup-move-to capture")
    parser.add_argument("--move-to-commit", required=True, help="the RetailCaptures commit the popup-move-to capture is in")
    parser.add_argument("--move-to-also", action="append", nargs=2, metavar=("FOLDER", "RUN_ID"), help="another popup-move-to date folder and its run id: every popup in it is checked against the formula (repeatable)")
    parser.add_argument("--second-session-capture", required=True, type=Path, help="the date folder of the popup-move-to-second-session capture")
    parser.add_argument("--second-session-run-id", required=True, help="the id of the run that made the second-session capture")
    parser.add_argument("--write", action="store_true", help="write ci/retail-popup-move-resize.json; without it the committed file is compared with the captures")
    args = parser.parse_args(argv)
    try:
        text = dumps(build_all(args))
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
