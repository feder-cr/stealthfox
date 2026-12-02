"""The retail numbers of the popup move/resize test come from the captures by a script, and the committed file is what that script writes: nothing is typed.

Mozilla's ``LoadPersistentWindowState`` (AppWindow.cpp:2322-2350) gives a popup the stored spec of the main window when the XUL store has the entry, and leaves it its own spec when it has not. A real user's
profile has the entry; a NEW profile has none until something maximizes, resizes or activates the main window. The FIRST popup of a new profile is one device pixel narrower at 150% (inner 499, outer 514, against 500
and 515), and in some runs one device pixel shorter at 125% (inner 399). That is the state of a new profile, not of a user's, so every phase of
``tests/test_a_popup_moves_and_resizes_as_declared_e2e.py``, the first popup included, expects the numbers of the STORED state, read from ``ci/retail-popup-move-resize.json``, which
``scripts/extract_retail_popup_move_resize.py`` writes and ``scripts/retail_popup_formula.py`` (the formula with the stored spec) must reproduce for EVERY popup captured while the store held the entry. The wrapper's CI has
no capture, so, with no browser and no capture:

1. the extraction of the rounds is run on a small capture made here (several rounds, the two launches, the four display cases, known values): it gives those values and the sha256 of every file read;
2. known-bad captures are refused, never filled in: two rounds that disagree, two launches that disagree, a moment that is missing, positions that do not follow the order of the moves, one round only,
   a display case asked at another scale, another browser;
3. the extraction of the ``popup-move-to`` capture is run on a small capture made here (four launches, four display cases, a synthetic browser whose first popup is narrower at 1.5): every phase is given as the first and
   as a later popup, with the launches it came from; known-bad captures are refused (a hash that is not the meta.json's, a launch with no throwaway popup, a popup left open, two popups of one position that disagree...);
4. the formula is checked on known retail values (the fresh and the stored spec at the four scales) and applied to cells: a popup of the stored state that the stored-spec formula does not reproduce (a first popup of a
   new profile among them), a popup of a profile seen with no entry that the fresh-spec formula does not reproduce, make the extraction refuse; the second session of a profile and the popup-move-to capture are read into cells
   with the state of the store each popup had;
5. a reading of the old rounds that is not what the stored state reads is an anomaly the extraction fails on;
6. the committed file has every case and phase in the stored state, the formula's numbers and frame, the run ids and the sha256 of every raw.json, the new-profile state recorded as a note with the run ids and the
   cells the fresh spec does or does not reproduce, and the formula applied to the committed frame gives the committed expectations;
7. the e2e test holds no retail number of its own and expects the stored state in every phase, the first popup included.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import extract_retail_popup_move_resize as ex  # noqa: E402
import retail_popup_formula as rpf  # noqa: E402

pytestmark = pytest.mark.unit

E2E = ROOT / "tests" / "test_a_popup_moves_and_resizes_as_declared_e2e.py"
ROUNDS = ["2026-01-01-window-geometry-r1", "2026-01-02-window-geometry-r2"]


def _moment(inner_w: int, screen) -> Dict[str, Any]:
    return {"innerWidth": inner_w, "innerHeight": 400, "outerWidth": 515, "outerHeight": 478, "screenX": screen[0], "screenY": screen[1], "availLeft": 0, "availWidth": 1280}


def _raw(scale: float, *, resized_width: int = 501, build_id: str = "1", features: str = "width=500,height=400", skip: str = "", positions=None) -> Dict[str, Any]:
    at = positions or {"initial": (3, 3), "resized": (3, 3), "moved": (13, 13), "moved_to": (764, 0)}
    widths = {"initial": 500, "resized": resized_width, "moved": resized_width, "moved_to": resized_width}
    moments = {name: _moment(widths[name], at[name]) for name in ex.MOMENTS if name != skip}
    return {"dpr_asked": scale, "firefox_version": "159.0", "build_id": build_id, "installer_sha256": "cd" * 32, "steps": {"popup_move_resize": {"features": features, "moments": moments}}}


def _capture(tmp_path: Path, rounds=ROUNDS, changes: Dict[Any, Any] = None) -> Path:
    """``changes`` maps ``(round index, dpr folder, launch)`` to the keyword arguments of that raw.json; the key ``None`` applies to all."""
    changes = changes or {}
    captures = tmp_path / "captures"
    for index, round_name in enumerate(rounds):
        for dpr_dir, panel, scale in ex.DISPLAYS:
            for launch in ("a", "b"):
                kwargs = dict(changes.get(None, {}))
                kwargs.update(changes.get((index, dpr_dir, launch), {}))
                target = captures / ex.BROWSER_DIR / round_name / dpr_dir / panel / launch
                target.mkdir(parents=True)
                (target / "raw.json").write_text(json.dumps(_raw(kwargs.pop("scale", scale), **kwargs)), encoding="utf-8")
    return captures


def test_the_extraction_gives_the_agreed_readings_with_the_sha256_of_every_file_read(tmp_path):
    data = ex.build(_capture(tmp_path), ROUNDS, "abc123")
    assert sorted(data["cases"]) == ["1600x1200-dpr2.0", "1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"]
    case = data["cases"]["1920x1080-dpr1.5"]
    assert case["initial"]["inner"] == [500, 400] and case["resized"]["inner"] == [501, 400] and case["moved"]["screen"] == [13, 13] and case["moved_to"]["screen"] == [764, 0]
    assert len(data["files"]) == len(ROUNDS) * 4 * 2 and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])
    assert data["capture"]["rounds"] == ROUNDS and data["capture"]["browser"]["build_id"] == "1"


@pytest.mark.parametrize("what, changes, rounds, message", [
    ("two rounds that disagree", {(1, "dpr1.5", "a"): {"resized_width": 500}}, ROUNDS, "reads"),
    ("two launches that disagree", {(0, "dpr2", "b"): {"resized_width": 502}}, ROUNDS, "reads"),
    ("a moment that is missing", {(0, "dpr1", "a"): {"skip": "resized"}}, ROUNDS, "no retail value, none invented"),
    ("positions out of the order of the moves", {None: {"positions": {"initial": (3, 3), "resized": (9, 9), "moved": (13, 13), "moved_to": (764, 0)}}}, ROUNDS, "do not follow the order"),
    ("one round only", {}, ROUNDS[:1], "at least two rounds"),
    ("a display case asked at another scale", {(0, "dpr1.25", "a"): {"scale": 1.5}}, ROUNDS, "asks scale"),
    ("another browser", {(1, "dpr1", "b"): {"build_id": "2"}}, ROUNDS, "not the same browser"),
    ("a popup opened with other features", {(0, "dpr1", "a"): {"features": "popup"}}, ROUNDS, "was opened with"),
])
def test_a_capture_that_does_not_give_a_value_is_refused_not_filled_in(tmp_path, what, changes, rounds, message):
    with pytest.raises(ex.ExtractError, match=message):
        ex.build(_capture(tmp_path, rounds=rounds, changes=changes), rounds, "abc123")


def _committed() -> Dict[str, Any]:
    return json.loads(ex.DATA_PATH.read_text(encoding="utf-8"))


CASES = ["1600x1200-dpr2.0", "1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"]
POSITIONS = ["first", "later"]


def test_the_committed_file_has_every_phase_in_the_stored_state_with_its_provenance():
    data = _committed()
    assert sorted(data["cases"]) == CASES
    for case, phases in data["cases"].items():
        assert list(phases) == ex.MOVE_TO_PHASES, "%s: the phases are %r" % (case, list(phases))
        for phase, moments in phases.items():
            assert list(moments) == list(ex.MOVE_TO_MOMENTS[phase]), "%s %s: the moments are %r (no position: the stored state is the only expectation)" % (case, phase, list(moments))
            for name, reading in moments.items():
                assert sorted(reading) == ["avail", "inner", "outer", "screen"], "%s %s %s: %r" % (case, phase, name, reading)
    capture = data["capture"]
    assert capture["run_id"].isdigit() and capture["retail_captures_commit"] and capture["launches"] == ex.MOVE_TO_LAUNCHES
    assert capture["browser"]["firefox_version"] == "159.0" and capture["browser"]["build_id"] and re.fullmatch(r"[0-9a-f]{64}", capture["browser"]["installer_sha256"])
    assert sorted(capture["binaries_sha256"]) == ["firefox.exe", "xul.dll"] and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in capture["binaries_sha256"].values())
    assert len(data["files"]) == 4 * len(ex.MOVE_TO_LAUNCHES) * 2 + 4 and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])
    for case, phases in data["sources"].items():
        for phase, launches in phases.items():
            assert launches and not any(s.endswith("#1") for s in launches), "%s %s: the expectations come from popups after the first of a launch: %r" % (case, phase, launches)
    check = data["rounds_cross_check"]
    assert len(check["capture"]["rounds"]) >= 2 and check["capture"]["retail_captures_commit"] and len(check["files"]) == len(check["capture"]["rounds"]) * 4 * 2
    assert check["reproduced_by"] == {case: "stored" for case in CASES}, check["reproduced_by"]


def test_the_stored_state_at_scale_1_5_is_500_inside_and_515_outside_and_resizeBy_takes_it_to_501():
    """At a real 150% a popup opened with the main window's entry in the store reads 500 inside and 515 outside, resizeBy(0, 0) takes it to 501 and moveTo(99999, 0) stops it at 765: the
    numbers every phase of the test expects, the first popup included. The first popup of a new profile (499, 514, 766) is not among the expectations."""
    cases = _committed()["cases"]
    now = cases["1920x1080-dpr1.5"]
    resize = now["resize_by_zero"]
    assert resize["initial"]["inner"] == [500, 400] and resize["resized"]["inner"] == [501, 400] and resize["initial"]["outer"] == resize["resized"]["outer"] == [515, 478], resize
    assert now["move_to_far_right"]["moved_to"]["screen"] == [765, 0], now["move_to_far_right"]
    for case in ("1920x1080-dpr1.0", "1920x1080-dpr1.25", "1600x1200-dpr2.0"):
        reading = cases[case]["resize_by_zero"]
        assert reading["resized"]["inner"] == reading["initial"]["inner"] == [500, 400] and reading["resized"]["outer"] == reading["initial"]["outer"], (case, reading)
    for case, phases in cases.items():
        assert all(v["initial"]["inner"] == [500, 400] for p, v in phases.items() if p == "resize_by_zero") and 499 not in [m["inner"][0] for v in phases.values() for m in v.values()], (case, phases)


def test_the_first_popup_of_a_new_profile_is_a_recorded_note_with_the_runs_not_an_expectation():
    """The first popup of a profile whose store has no main-window entry reads a fresh window's numbers (inner 499 and outer 514 at 1.5; inner height 399 at 1.25 in some runs): they are recorded with the
    run ids and the state of the store, and the formula with the fresh spec reproduces them."""
    data = _committed()
    note = data["new_profile_state"]
    assert "New-profile state" in note["about"]
    assert {run["run_id"] for run in note["runs"]} == {"46833539990", "46832090474", "46980413884"}, note["runs"]
    recorded = [c for c in note["cells"] if c["entry_recorded"] is False]
    assert sorted(c["case"] for c in recorded) == ["1600x1200-dpr2.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"], recorded
    assert all(c["fresh_spec_reproduces"] for c in recorded), "a first popup seen with no entry in the store is a fresh window: the fresh-spec formula reproduces it"
    assert all(c["entry_recorded"] in (None, False) for c in note["cells"])
    assert all(c["fresh_spec_reproduces"] or c["stored_spec_reproduces"] for c in note["cells"])
    not_fresh = sorted(c["cell"] for c in note["cells"] if not c["fresh_spec_reproduces"])
    assert not_fresh and all(c.startswith("2026-12-02-b ") for c in not_fresh), "only the first popups of run 46833539990 read the stored numbers: %r" % not_fresh
    first = note["first_popup_readings_of_the_extracted_run"]["1920x1080-dpr1.5"]["resize_by_zero"]
    assert first["initial"]["inner"] == [499, 400] and first["initial"]["outer"] == [514, 478], first


def test_the_committed_expectations_are_what_the_formula_gives_with_the_stored_spec():
    """The formula applied to the committed frame and work area gives the committed readings: the file is the formula's, and nothing in it was chosen."""
    data = _committed()
    formula = data["stored_spec_formula"]
    assert formula["checked"]["cells_checked"] >= 100 and sorted(formula["cases"]) == CASES
    states = {}
    for source, by_state in formula["checked"]["cells_by_source_and_state"].items():
        for state, count in by_state.items():
            states[state] = states.get(state, 0) + count
    assert states.get("stored", 0) > 80 and states.get("new-profile") == 3, states
    for case, entry in formula["cases"].items():
        frame = rpf.Frame(**entry["frame"])
        sizes = rpf.popup_sizes(entry["scale"], tuple(entry["avail_css"]), frame, rpf.STORED)
        assert sizes == entry["sizes"], case
        for phase, moments in data["cases"][case].items():
            for name in ("initial", "resized"):
                if name in moments:
                    want = rpf.expected_for_moment(sizes, name)
                    assert moments[name]["inner"] == [want["w"]["inner"], want["h"]["inner"]] and moments[name]["outer"] == [want["w"]["outer"], want["h"]["outer"]], (case, phase, name)


def test_the_move_resize_test_reads_the_file_and_types_no_retail_table():
    source = E2E.read_text(encoding="utf-8")
    assert "retail-popup-move-resize.json" in source, "the test does not read ci/retail-popup-move-resize.json"
    assert not re.search(r"^RETAIL\b", source, re.M), "a RETAIL table is typed in the move/resize test"
    assert not re.search(r"\(\(\d+, \d+\), \(\d+, \d+\), \d+\)", source), "a tuple of retail positions is typed in the move/resize test"


def test_every_phase_of_the_move_resize_test_expects_the_stored_state_the_first_popup_included():
    """Phase 1 opens the FIRST popup of its browser, and a real user's profile holds the main window's entry (AppWindow.cpp:2322-2350), so no phase reads the first-popup numbers of a new profile."""
    source = E2E.read_text(encoding="utf-8")
    assert re.search(r'MOMENTS = \{case: phases\["resize_by_zero"\] for case, phases in _RETAIL\["cases"\]\.items\(\)\}', source), "phase 1 does not read the stored state"
    assert re.search(r'MOVE_TO = \{case: phases\["move_to_far_right"\] for case, phases in _RETAIL\["cases"\]\.items\(\)\}', source), "phase 3 does not read the stored state"
    assert '["first"]' not in source and '["later"]' not in source and "new_profile_state" not in source, "the test reads a position of the capture"
    body = source[source.index("def test_a_popup_moves_and_resizes_as_declared"):]
    order = [body.index(call) for call in ("_phase_resize_by_zero(", "_phase_move_by(", "_phase_move_to_the_far_right(")]
    assert order == sorted(order) and body.count("_phase_") == 3 and body.index("new_page()") < order[0] and body.count("_open(") == 0, "the order or the number of popups of the test changed"


# ---- the capture ``popup-move-to`` (format ``retail-popup-move-to/1``): four launches, every phase as the first popup of a browser and as a later popup ----

import hashlib  # noqa: E402
from typing import Callable, Optional  # noqa: E402

MOVE_TO_RUN = "4600000000001"
BINARIES = {"firefox.exe": "ab" * 32, "xul.dll": "ef" * 32}


def _values(scale: float, position: str) -> Dict[str, Any]:
    """What the synthetic browser reads: at 1.5 the first popup is a device pixel narrower (inner 499, outer 514, the clamp stops at 766) and a later one grows to 501 after resizeBy(0, 0)."""
    narrow = scale == 1.5 and position == "first"
    return {"iw": 499 if narrow else 500, "ow": 514 if narrow else 515, "resized_iw": 499 if narrow else (501 if scale == 1.5 else 500), "moved_to_x": 766 if narrow else 765}


def _mt_moment(v: Dict[str, Any], name: str, screen) -> Dict[str, Any]:
    return {"availL": 0, "availW": 1280, "ih": 400, "iw": v["resized_iw"] if name == "resized" else v["iw"], "oh": 478, "ow": v["ow"], "settled": True, "sx": screen[0], "sy": screen[1]}


def _mt_step(phase: str, ordinal: int, scale: float, *, closed: bool = True, features: str = "width=500,height=400", skip: str = "", calls=None, moved=(13, 13), x_shift: int = 0) -> Dict[str, Any]:
    v = _values(scale, "first" if ordinal == 1 else "later")
    at = {"initial": (3, 3), "resized": (3, 3), "moved": moved, "moved_to": (v["moved_to_x"] + x_shift, 0)}
    moments = {name: _mt_moment(v, name, at[name]) for name in ex.MOVE_TO_MOMENTS[phase] if name != skip}
    return {"features": features, "calls": calls if calls is not None else dict(ex.MOVE_TO_CALLS[phase]), "closed": closed, "ordinal": ordinal, "moments": moments}


def _mt_raw(scale: float, launch: str, build_id: str = "1", fmt: str = "retail-popup-move-to/1", error=None, phases=None, steps: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    plan = ex.MOVE_TO_LAUNCHES[launch]
    made = {"phase_" + phase: _mt_step(phase, ordinal, scale) for ordinal, phase in enumerate(plan, 1)}
    made.update(steps or {})
    return {"build_id": build_id, "dpr_asked": scale, "error": error, "firefox_version": "159.0", "format": fmt, "installer_sha256": "cd" * 32, "launch": launch,
            "phases_planned": phases if phases is not None else list(plan), "steps": made}


def _mt_capture(tmp_path: Path, change: Optional[Callable[[str, str, Dict[str, Any]], None]] = None, meta_wrong: str = "", run_build: str = "1", binaries=None, scales=None, skip_file=None) -> Path:
    """``change(dpr folder, launch, raw)`` may edit a raw.json before it is written (its sha256 goes in the meta.json after the change)."""
    folder = tmp_path / "popup-move-to" / "2026-01-03"
    folder.mkdir(parents=True)
    for dpr_dir, panel, scale in ex.DISPLAYS:
        hashes = {}
        for launch in ex.MOVE_TO_LAUNCHES:
            raw = _mt_raw((scales or {}).get(dpr_dir, scale), launch)
            if change:
                change(dpr_dir, launch, raw)
            if skip_file == (dpr_dir, launch):
                continue
            target = folder / dpr_dir / panel / launch
            target.mkdir(parents=True)
            body = json.dumps(raw).encode("utf-8")
            (target / "raw.json").write_bytes(body)
            hashes["%s/%s/raw.json" % (panel, launch)] = hashlib.sha256(body).hexdigest()
        if meta_wrong == dpr_dir:
            hashes["%s/a/raw.json" % panel] = "00" * 32
        meta = {"format": "retail-popup-move-to-meta/1", "build_id": "1", "firefox_version": "159.0", "installer_sha256": "cd" * 32, "raw_sha256": hashes}
        (folder / dpr_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    run_info = {"binaries": {name: {"bytes": 1, "sha256": sha} for name, sha in (binaries or BINARIES).items()}, "build": {"build_id": run_build}}
    (folder / "run-info.json").write_text(json.dumps(run_info), encoding="utf-8")
    return folder


def test_the_move_to_extraction_reads_every_phase_as_the_first_and_as_a_later_popup_and_records_the_run_the_build_and_the_binaries(tmp_path):
    data = ex.build_move_to(_mt_capture(tmp_path), MOVE_TO_RUN, "abc123")
    assert sorted(data["cases"]) == CASES
    case = data["cases"]["1920x1080-dpr1.5"]
    assert list(case) == ex.MOVE_TO_PHASES and all(list(p) == POSITIONS for p in case.values())
    first, later = case["resize_by_zero"]["first"], case["resize_by_zero"]["later"]
    assert first["initial"]["inner"] == first["resized"]["inner"] == [499, 400] and first["initial"]["outer"] == [514, 478], first
    assert later["initial"]["inner"] == [500, 400] and later["resized"]["inner"] == [501, 400] and later["initial"]["outer"] == [515, 478], later
    assert case["move_to_far_right"]["first"]["moved_to"]["screen"] == [766, 0] and case["move_to_far_right"]["later"]["moved_to"]["screen"] == [765, 0]
    assert case["move_to_far_right"]["later"]["moved"]["screen"] == [13, 13] and case["move_by"]["first"]["moved"]["screen"] == [13, 13]
    assert data["cases"]["1920x1080-dpr1.25"]["resize_by_zero"]["first"] == data["cases"]["1920x1080-dpr1.25"]["resize_by_zero"]["later"]
    assert data["sources"]["1920x1080-dpr1.5"] == {
        "resize_by_zero": {"first": ["a#1"], "later": ["c#2"]},
        "move_by": {"first": ["d#1"], "later": ["a#2", "c#3"]},
        "move_to_far_right": {"first": ["b#1"], "later": ["a#3", "c#4"]},
    }
    assert len(data["files"]) == 4 * 4 and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])
    capture = data["capture"]
    assert capture["run_id"] == MOVE_TO_RUN and capture["retail_captures_commit"] == "abc123" and capture["browser"]["build_id"] == "1" and capture["launches"] == ex.MOVE_TO_LAUNCHES
    assert capture["binaries_sha256"] == BINARIES


def _edit(launch: str, edit: Callable[[Dict[str, Any]], None], dpr: str = "dpr1.5"):
    return lambda d, l, raw: edit(raw) if (d, l) == (dpr, launch) else None


@pytest.mark.parametrize("what, kwargs, message", [
    ("a raw.json that is not what its meta.json hashed", {"meta_wrong": "dpr1.25"}, "its meta.json says"),
    ("a build the run-info does not name", {"run_build": "2"}, "names the build"),
    ("no sha256 of xul.dll", {"binaries": {"firefox.exe": "ab" * 32}}, "lacks the sha256"),
    ("a scale asked as another", {"scales": {"dpr1.25": 1.5}}, "asks scale"),
    ("a launch that is missing", {"skip_file": ("dpr2", "d")}, "missing"),
    ("another format", {"change": _edit("a", lambda r: r.update(format="retail-popup-move-resize/9"), "dpr1")}, "has the format"),
    ("a launch that is another launch", {"change": _edit("c", lambda r: r.update(launch="a"), "dpr1")}, "is launch"),
    ("a launch with no throwaway popup first", {"change": _edit("c", lambda r: r.update(phases_planned=["resize_by_zero", "move_by", "move_to_far_right"]), "dpr2")}, "not the one this launch is for"),
    ("a step that is another popup of the browser", {"change": _edit("c", lambda r: r["steps"]["phase_resize_by_zero"].update(ordinal=1))}, "is popup number"),
    ("a step that is missing", {"change": _edit("b", lambda r: r["steps"].pop("phase_move_to_far_right"))}, "is missing: no retail value"),
    ("a moment that is missing", {"change": _edit("a", lambda r: r["steps"]["phase_move_by"]["moments"].pop("moved"))}, "no retail value, none invented"),
    ("positions out of the order of the moves", {"change": _edit("d", lambda r: r["steps"]["phase_move_by"]["moments"]["moved"].update(sx=3, sy=3))}, "do not follow the order"),
    ("a resize that moved the window", {"change": _edit("a", lambda r: r["steps"]["phase_resize_by_zero"]["moments"]["resized"].update(sx=9))}, "do not follow the order"),
    ("other features", {"change": _edit("a", lambda r: r["steps"]["phase_move_by"].update(features="popup"), "dpr1")}, "was opened with"),
    ("other calls", {"change": _edit("a", lambda r: r["steps"]["phase_move_by"].update(calls={"moved": "window.moveBy(1, 1)"}), "dpr1")}, "the calls are"),
    ("a popup left open", {"change": _edit("c", lambda r: r["steps"]["phase_throwaway"].update(closed=False))}, "was not closed"),
    ("a run that ended with an error", {"change": _edit("a", lambda r: r.update(error="boom"), "dpr1")}, "ends with the error"),
    ("two later popups of one phase that disagree", {"change": _edit("c", lambda r: r["steps"]["phase_move_to_far_right"]["moments"]["moved_to"].update(sx=764))}, "popups of one position must agree"),
    ("two later popups of one phase that disagree in size", {"change": _edit("c", lambda r: r["steps"]["phase_move_by"]["moments"]["moved"].update(iw=499), "dpr2")}, "popups of one position must agree"),
])
def test_a_move_to_capture_that_does_not_give_a_value_is_refused_not_filled_in(tmp_path, what, kwargs, message):
    folder = _mt_capture(tmp_path, **kwargs)
    with pytest.raises(ex.ExtractError, match=message):
        ex.build_move_to(folder, MOVE_TO_RUN, "abc123")


def _rounds_reading(resized_width: int) -> Dict[str, Any]:
    return {"cases": {case: {"initial": {"inner": [500, 400], "outer": [515, 478], "screen": [3, 3], "avail": [0, 1280]},
                             "resized": {"inner": [resized_width, 400], "outer": [515, 478], "screen": [3, 3], "avail": [0, 1280]}} for case in ("1920x1080-dpr1.5",)}}


def test_the_501_of_the_old_rounds_is_what_the_stored_state_reads(tmp_path):
    cases = ex.stored_state_of(ex.build_move_to(_mt_capture(tmp_path), MOVE_TO_RUN, "abc123"))
    assert ex.cross_check(_rounds_reading(501), cases) == {"1920x1080-dpr1.5": "stored"}


def test_a_reading_of_the_old_rounds_that_is_not_the_stored_state_is_an_anomaly_not_a_choice(tmp_path):
    cases = ex.stored_state_of(ex.build_move_to(_mt_capture(tmp_path), MOVE_TO_RUN, "abc123"))
    with pytest.raises(ex.ExtractError, match="the stored state of the popup-move-to capture reads"):
        ex.cross_check(_rounds_reading(502), cases)
    with pytest.raises(ex.ExtractError, match="the stored state of the popup-move-to capture reads"):
        ex.cross_check(_rounds_reading(499), cases)


def test_the_expectations_of_the_stored_state_are_the_later_popups_never_the_first(tmp_path):
    data = ex.build_move_to(_mt_capture(tmp_path), MOVE_TO_RUN, "abc123")
    stored = ex.stored_state_of(data)
    assert stored["1920x1080-dpr1.5"]["resize_by_zero"]["initial"]["inner"] == [500, 400] and stored["1920x1080-dpr1.5"]["move_to_far_right"]["moved_to"]["screen"] == [765, 0]
    assert stored["1920x1080-dpr1.5"]["resize_by_zero"] == data["cases"]["1920x1080-dpr1.5"]["resize_by_zero"]["later"]
    assert stored["1920x1080-dpr1.5"]["resize_by_zero"] != data["cases"]["1920x1080-dpr1.5"]["resize_by_zero"]["first"]


# ---- the formula with the stored spec, applied to every popup captured while the store held the main window's entry ----

AVAIL = {1.0: (1920, 1032), 1.25: (1536, 816), 1.5: (1280, 672), 2.0: (800, 552)}


def _frames_from_rounds_sample() -> Dict[float, "rpf.Frame"]:
    """The frames the rounds of the capture gave (border, client origin, chrome), read by ``frame_of_popup`` from the numbers of a retail round."""
    return {1.0: rpf.Frame(8, 31, 72), 1.25: rpf.Frame(9, 38, 89), 1.5: rpf.Frame(11, 45, 106), 2.0: rpf.Frame(13, 58, 140)}


def _sizes(scale: float, spec: str) -> Dict[str, Dict[str, int]]:
    return rpf.popup_sizes(scale, AVAIL[scale], _frames_from_rounds_sample()[scale], spec)


@pytest.mark.parametrize("scale, spec, window, inner, outer", [
    (1.5, "fresh", (771, 717), (499, 400), (514, 478)),
    (1.5, "stored", (772, 717), (500, 400), (515, 478)),
    (1.25, "fresh", (643, 597), (500, 399), (514, 478)),
    (1.25, "stored", (643, 598), (500, 400), (514, 478)),
    (1.0, "fresh", (516, 480), (500, 400), (516, 480)),
    (1.0, "stored", (516, 480), (500, 400), (516, 480)),
    (2.0, "fresh", (1026, 952), (500, 400), (513, 476)),
    (2.0, "stored", (1026, 952), (500, 400), (513, 476)),
])
def test_the_formula_gives_what_retail_read_with_the_fresh_and_with_the_stored_spec(scale, spec, window, inner, outer):
    """Known values of the capture (runs 46832090474, 46833539990 and 46980413884: window rect, inner and outer of a popup opened with ``width=500,height=400``): a typed oracle for the formula, not for the test."""
    got = _sizes(scale, spec)
    assert (got["w"]["window"], got["h"]["window"]) == window and (got["w"]["inner"], got["h"]["inner"]) == inner and (got["w"]["outer"], got["h"]["outer"]) == outer, got


def test_resizeBy_zero_takes_the_stored_popup_at_1_5_to_501_and_leaves_the_fresh_one_at_499():
    stored, fresh = _sizes(1.5, "stored"), _sizes(1.5, "fresh")
    assert (stored["w"]["resized_inner"], stored["w"]["resized_outer"], stored["w"]["resized_window"]) == (501, 515, 773)
    assert (fresh["w"]["resized_inner"], fresh["w"]["resized_outer"], fresh["w"]["resized_window"]) == (499, 514, 771)


def _cell(scale: float, spec: str, state: str, entry=None, name: str = "a#1 resize_by_zero", case: str = "1920x1080-dpr1.5", source: str = "2026-01-01") -> Dict[str, Any]:
    """A cell of the formula's own numbers (what a capture would read): the plumbing is tested here, the values above."""
    sizes = _sizes(scale, spec)
    moments = {m: rpf.expected_for_moment(sizes, m) for m in ("initial", "resized")}
    return {"case": case, "source": source, "run": "1", "scale": scale, "avail": AVAIL[scale], "cell": "%s %s" % (source, name), "state": state, "entry_recorded": entry, "moments": moments}


def test_the_formula_with_the_stored_spec_reproduces_every_stored_cell_and_the_new_profile_cells_are_only_noted():
    cells = [_cell(1.5, "stored", ex.STATE_STORED), _cell(1.25, "stored", ex.STATE_STORED, True),
             _cell(1.5, "fresh", ex.STATE_NEW_PROFILE, False), _cell(1.5, "fresh", ex.STATE_UNRECORDED_FIRST), _cell(1.25, "stored", ex.STATE_UNRECORDED_FIRST)]
    summary, notes = ex.check_cells(cells, _frames_from_rounds_sample())
    assert summary["cells_checked"] == 5
    assert [n["cell"] for n in notes] == [c["cell"] for c in cells[2:]], "only the first popups are noted, and the stored ones are not"
    assert [(n["fresh_spec_reproduces"], n["stored_spec_reproduces"]) for n in notes] == [(True, False), (True, False), (False, True)]


def test_a_first_popup_of_a_new_profile_among_the_stored_cells_makes_the_extraction_refuse():
    """The old file took the first popup as the expectation (inner 499 at 1.5): the stored-spec formula does not reproduce it, so it cannot be among the cells of the stored state."""
    with pytest.raises(ex.ExtractError, match="does not reproduce 1 captured popups"):
        ex.check_cells([_cell(1.5, "stored", ex.STATE_STORED), _cell(1.5, "fresh", ex.STATE_STORED)], _frames_from_rounds_sample())


def test_one_device_pixel_of_a_stored_cell_makes_the_extraction_refuse_and_names_the_cell():
    cell = _cell(1.5, "stored", ex.STATE_STORED, name="c#2 resize_by_zero")
    cell["moments"]["resized"]["w"]["window"] += 1
    with pytest.raises(ex.ExtractError, match="c#2 resize_by_zero"):
        ex.check_cells([cell], _frames_from_rounds_sample())


def test_a_popup_seen_with_no_entry_in_the_store_that_the_fresh_spec_does_not_reproduce_makes_the_extraction_refuse():
    with pytest.raises(ex.ExtractError, match="does not reproduce 1 captured popups"):
        ex.check_cells([_cell(1.5, "stored", ex.STATE_NEW_PROFILE, False)], _frames_from_rounds_sample())


def test_a_first_popup_that_neither_spec_reproduces_makes_the_extraction_refuse():
    cell = _cell(1.5, "fresh", ex.STATE_UNRECORDED_FIRST)
    cell["moments"]["initial"]["w"]["inner"] = 498
    with pytest.raises(ex.ExtractError, match="does not reproduce 1 captured popups"):
        ex.check_cells([cell], _frames_from_rounds_sample())


def test_the_frame_of_a_popup_is_read_from_the_capture_not_typed():
    raw = {"steps": {"maximized": {"native": {"window_rect": [-11, -11, 1931, 1019]}},
                     "popup": {"features": "width=500,height=400", "content": {"early": {"load": {"mozInnerScreenY": 73.33333587646484, "screenY": 3}}},
                               "native": {"client_origin": [15, 49], "window_rect": [4, 4, 776, 721]}}}}
    assert ex.frame_of_popup(raw, 1.5, "sample") == rpf.Frame(11, 45, 106)
    raw["steps"]["popup"]["features"] = "popup"
    with pytest.raises(ex.ExtractError, match="was opened with"):
        ex.frame_of_popup(raw, 1.5, "sample")


# ---- the popups of a second session of a profile and of a popup-move-to capture, read into cells with the state of the store ----


def _native(window) -> Dict[str, Any]:
    return {"window_rect": [4, 4, 4 + window[0], 4 + window[1]]}


def _ss_moment(scale: float, spec: str, name: str) -> Dict[str, Any]:
    m = rpf.expected_for_moment(_sizes(scale, spec), name)
    return {"iw": m["w"]["inner"], "ih": m["h"]["inner"], "ow": m["w"]["outer"], "oh": m["h"]["outer"], "native": _native((m["w"]["window"], m["h"]["window"]))}


def _ss_capture(tmp_path: Path, entry_first: bool = False, wrong_hash: bool = False, wrong_format: bool = False) -> Path:
    """A second session at 1.5 (a synthetic one: the first popup has no entry in the store and reads the fresh numbers, the second and third have it), and at scale 1 with the entry from the first popup on."""
    folder = tmp_path / "popup-move-to-second-session" / "2026-01-04"
    folder.mkdir(parents=True)
    for dpr_dir, panel, scale in ex.DISPLAYS:
        steps = {"maximized": {"content": {"availWidth": AVAIL[scale][0], "availHeight": AVAIL[scale][1]}}}
        for ordinal, phase in enumerate(ex.MOVE_TO_LAUNCHES["a"], 1):
            entry = ordinal > 1 or entry_first or scale in (1.0, 2.0)
            spec = "stored" if entry else "fresh"
            moments = {name: _ss_moment(scale, spec, name) for name in ("initial", "resized") if name == "initial" or phase == "resize_by_zero"}
            steps["phase_" + phase] = {"ordinal": ordinal, "moments": moments,
                                       "store_before": {"memory": {"width": "1168" if entry else None}, "disk": {"entry": None}}}
        raw = {"format": "retail-popup-second-session/1" if not wrong_format else "x/1", "error": None, "dpr_asked": scale, "phases_planned": list(ex.MOVE_TO_LAUNCHES["a"]), "session2": {"steps": steps}}
        target = folder / dpr_dir / panel / "second-session"
        target.mkdir(parents=True)
        body = json.dumps(raw).encode("utf-8")
        (target / "raw.json").write_bytes(body)
        digest = "00" * 32 if wrong_hash and dpr_dir == "dpr1.5" else hashlib.sha256(body).hexdigest()
        (folder / dpr_dir / "meta.json").write_text(json.dumps({"raw_sha256": {"%s/second-session/raw.json" % panel: digest}}), encoding="utf-8")
    return folder


def test_the_second_session_gives_every_popup_with_the_state_of_the_store_it_was_opened_in(tmp_path):
    cells, files = ex.second_session_cells(_ss_capture(tmp_path), "46980413884")
    assert len(cells) == 4 * 3 and len(files) == 4 and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in files)
    states = {(c["case"], c["cell"].split(" ")[-2]): (c["state"], c["entry_recorded"]) for c in cells}
    assert states[("1920x1080-dpr1.5", "second-session#1")] == ("new-profile", False)
    assert states[("1920x1080-dpr1.5", "second-session#2")] == ("stored", True) and states[("1920x1080-dpr1.5", "second-session#3")] == ("stored", True)
    assert states[("1920x1080-dpr1.0", "second-session#1")] == ("stored", True), "at scale 1 the entry was there from session 1"
    assert all(c["source"] == "second-session/2026-01-04" and c["run"] == "46980413884" for c in cells)
    summary, notes = ex.check_cells(cells, _frames_from_rounds_sample())
    assert summary["cells_checked"] == 12 and [(n["case"], n["entry_recorded"]) for n in notes] == [("1920x1080-dpr1.25", False), ("1920x1080-dpr1.5", False)]


def test_a_second_session_whose_first_popup_had_the_entry_but_read_the_fresh_numbers_is_refused(tmp_path):
    """A popup opened with the entry present is of the stored state: if it reads the fresh numbers the formula (and so the premise of the file) is wrong, and nothing is written."""
    folder = _ss_capture(tmp_path)
    path = folder / "dpr1.5" / "1920x1080" / "second-session" / "raw.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["session2"]["steps"]["phase_resize_by_zero"]["store_before"]["memory"]["width"] = "1168"
    body = json.dumps(raw).encode("utf-8")
    path.write_bytes(body)
    (folder / "dpr1.5" / "meta.json").write_text(json.dumps({"raw_sha256": {"1920x1080/second-session/raw.json": hashlib.sha256(body).hexdigest()}}), encoding="utf-8")
    cells, _ = ex.second_session_cells(folder, "1")
    with pytest.raises(ex.ExtractError, match="does not reproduce 1 captured popups"):
        ex.check_cells(cells, _frames_from_rounds_sample())


@pytest.mark.parametrize("what, kwargs, message", [
    ("a raw.json that is not what its meta.json hashed", {"wrong_hash": True}, "its meta.json says"),
    ("another format", {"wrong_format": True}, "has the format"),
])
def test_a_second_session_that_is_not_what_it_says_is_refused(tmp_path, what, kwargs, message):
    with pytest.raises(ex.ExtractError, match=message):
        ex.second_session_cells(_ss_capture(tmp_path, **kwargs), "1")


def test_the_move_to_cells_give_the_first_popup_of_a_launch_as_a_store_not_recorded_state_and_the_others_as_stored(tmp_path):
    folder = _mt_capture(tmp_path)
    for dpr_dir, panel, scale in ex.DISPLAYS:
        for launch in ex.MOVE_TO_LAUNCHES:
            path = folder / dpr_dir / panel / launch / "raw.json"
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["steps"]["maximized"] = {"content": {"availWidth": AVAIL[scale][0], "availHeight": AVAIL[scale][1]}}
            for step in raw["steps"].values():
                for moment in step.get("moments", {}).values():
                    moment["native"] = _native((771, 717))
            path.write_text(json.dumps(raw), encoding="utf-8")
        meta = json.loads((folder / dpr_dir / "meta.json").read_text(encoding="utf-8"))
        meta["raw_sha256"] = {"%s/%s/raw.json" % (panel, launch): hashlib.sha256((folder / dpr_dir / panel / launch / "raw.json").read_bytes()).hexdigest() for launch in ex.MOVE_TO_LAUNCHES}
        (folder / dpr_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    cells, files = ex.move_to_cells(folder, MOVE_TO_RUN)
    by_cell = {c["cell"]: c["state"] for c in cells if c["case"] == "1920x1080-dpr1.5"}
    assert by_cell == {
        "2026-01-03 a#1 resize_by_zero": "first-popup-store-not-recorded", "2026-01-03 a#2 move_by": "stored", "2026-01-03 a#3 move_to_far_right": "stored",
        "2026-01-03 b#1 move_to_far_right": "first-popup-store-not-recorded",
        "2026-01-03 c#1 throwaway": "first-popup-store-not-recorded", "2026-01-03 c#2 resize_by_zero": "stored", "2026-01-03 c#3 move_by": "stored", "2026-01-03 c#4 move_to_far_right": "stored",
        "2026-01-03 d#1 move_by": "first-popup-store-not-recorded"}
    assert len(files) == 16 and all(f["path"].startswith("popup-move-to/2026-01-03/") for f in files)
    assert all(c["entry_recorded"] is None for c in cells)
