"""The retail numbers of the popup move/resize test come from the captures by a script, and the committed file is what that script writes: nothing is typed.

Each phase of ``tests/test_a_popup_moves_and_resizes_as_declared_e2e.py`` asserts against a capture of its OWN position in the browser's life: at a real 150% retail Firefox 159 opens the FIRST popup of a
browser one device pixel narrower (inner width 499, outer 514, ``moveTo(99999, 0)`` stops at 766) than every popup after it (500, 515, 765), ``resizeBy(0, 0)`` leaves the first at 499 and takes a later one to
501. The expected values are read from ``ci/retail-popup-move-resize.json``, which ``scripts/extract_retail_popup_move_resize.py`` writes from the ``popup-move-to`` capture (four launches: the test's order; phase 3
alone; a throwaway popup first and then the three phases; phase 2 alone, so that every phase is read as the first popup of a browser and as a later one) and cross-checks against the older window-geometry rounds.
The wrapper's CI has no capture, so, with no browser and no capture:

1. the extraction of the rounds is run on a small capture made here (several rounds, the two launches, the four display cases, known values): it gives those values and the sha256 of every file read;
2. known-bad captures are refused, never filled in: two rounds that disagree, two launches that disagree, a moment that is missing, positions that do not follow the order of the moves, one round only,
   a display case asked at another scale, another browser;
3. the extraction of the ``popup-move-to`` capture is run on a small capture made here (four launches, four display cases, a synthetic browser whose first popup is narrower at 1.5): every phase is given as the first and
   as a later popup, with the launches it came from; known-bad captures are refused (a hash that is not the meta.json's, a launch with no throwaway popup, a popup left open, two popups of one position that disagree...);
4. a reading of the old rounds that no position of the capture reproduces is an anomaly the extraction fails on; the 501 of the old rounds is reproduced by a later popup and by no first one;
5. the committed file has every case, phase and position, the run, the build, the binaries and the sha256 of every raw.json, and the values retail read (first popup 499 at 1.5, a later one 500 then 501);
6. the e2e test holds no retail number of its own, and each of its phases reads the position it has in the test (phase 1 the first popup, phase 3 a later one).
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


def test_the_committed_file_has_every_phase_in_both_positions_with_its_provenance():
    data = _committed()
    assert sorted(data["cases"]) == CASES
    for case, phases in data["cases"].items():
        assert list(phases) == ex.MOVE_TO_PHASES, "%s: the phases are %r" % (case, list(phases))
        for phase, positions in phases.items():
            assert list(positions) == POSITIONS, "%s %s: the positions are %r" % (case, phase, list(positions))
            for position, moments in positions.items():
                assert list(moments) == list(ex.MOVE_TO_MOMENTS[phase]), "%s %s %s: the moments are %r" % (case, phase, position, list(moments))
                for name, reading in moments.items():
                    assert sorted(reading) == ["avail", "inner", "outer", "screen"], "%s %s %s %s: %r" % (case, phase, position, name, reading)
    capture = data["capture"]
    assert capture["run_id"].isdigit() and capture["retail_captures_commit"] and capture["launches"] == ex.MOVE_TO_LAUNCHES
    assert capture["browser"]["firefox_version"] == "159.0" and capture["browser"]["build_id"] and re.fullmatch(r"[0-9a-f]{64}", capture["browser"]["installer_sha256"])
    assert sorted(capture["binaries_sha256"]) == ["firefox.exe", "xul.dll"] and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in capture["binaries_sha256"].values())
    assert len(data["files"]) == 4 * len(ex.MOVE_TO_LAUNCHES) and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])
    for case, phases in data["sources"].items():
        for phase, positions in phases.items():
            assert positions["first"] and positions["later"] and all(s.endswith("#1") for s in positions["first"]) and not any(s.endswith("#1") for s in positions["later"]), (case, phase, positions)
    check = data["rounds_cross_check"]
    assert len(check["capture"]["rounds"]) >= 2 and check["capture"]["retail_captures_commit"] and len(check["files"]) == len(check["capture"]["rounds"]) * 4 * 2
    assert sorted(check["reproduced_by"]) == CASES and all(v for v in check["reproduced_by"].values()), check["reproduced_by"]


def test_the_first_popup_of_a_browser_at_scale_1_5_is_one_device_pixel_narrower_in_the_capture():
    """At a real 150% the first popup a browser opens reads an inner width of 499 and an outer width of 514, keeps 499 after resizeBy(0, 0), and moveTo(99999, 0) stops at 766; a later popup reads
    500 and 515, 501 after resizeBy(0, 0), and stops at 765. At the other three scales the position changes nothing."""
    cases = _committed()["cases"]
    now = cases["1920x1080-dpr1.5"]
    first, later = now["resize_by_zero"]["first"], now["resize_by_zero"]["later"]
    assert first["initial"]["inner"] == first["resized"]["inner"] == [499, 400] and first["initial"]["outer"] == first["resized"]["outer"] == [514, 478], first
    assert later["initial"]["inner"] == [500, 400] and later["resized"]["inner"] == [501, 400] and later["initial"]["outer"] == later["resized"]["outer"] == [515, 478], later
    assert now["move_to_far_right"]["first"]["moved_to"]["screen"] == [766, 0] and now["move_to_far_right"]["later"]["moved_to"]["screen"] == [765, 0], now["move_to_far_right"]
    for case in ("1920x1080-dpr1.0", "1920x1080-dpr1.25", "1600x1200-dpr2.0"):
        for phase, positions in cases[case].items():
            assert positions["first"] == positions["later"], (case, phase, positions)
        resize = cases[case]["resize_by_zero"]["first"]
        assert resize["resized"]["inner"] == resize["initial"]["inner"] and resize["resized"]["outer"] == resize["initial"]["outer"], (case, resize)


def test_the_move_resize_test_reads_the_file_and_types_no_retail_table():
    source = E2E.read_text(encoding="utf-8")
    assert "retail-popup-move-resize.json" in source, "the test does not read ci/retail-popup-move-resize.json"
    assert not re.search(r"^RETAIL\b", source, re.M), "a RETAIL table is typed in the move/resize test"
    assert not re.search(r"\(\(\d+, \d+\), \(\d+, \d+\), \d+\)", source), "a tuple of retail positions is typed in the move/resize test"


def test_each_phase_of_the_move_resize_test_reads_the_position_it_has_in_the_browser():
    """The test opens its popups in the order phase 1, 2, 3 in one browser, each closed before the next, and nothing before phase 1: phase 1 is the FIRST popup, phase 3 the third (a later one)."""
    source = E2E.read_text(encoding="utf-8")
    assert re.search(r'MOMENTS = \{case: phases\["resize_by_zero"\]\["first"\] for case, phases in _RETAIL\["cases"\]\.items\(\)\}', source), "phase 1 does not read the first-popup capture"
    assert re.search(r'MOVE_TO = \{case: phases\["move_to_far_right"\]\["later"\] for case, phases in _RETAIL\["cases"\]\.items\(\)\}', source), "phase 3 does not read the later-popup capture"
    body = source[source.index("def test_a_popup_moves_and_resizes_as_declared"):]
    order = [body.index(call) for call in ("_phase_resize_by_zero(", "_phase_move_by(", "_phase_move_to_the_far_right(")]
    assert order == sorted(order) and body.count("_phase_") == 3 and body.index("new_page()") < order[0] and body.count("_open(") == 0, "the order or the number of popups of the test changed: re-read the positions"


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


def test_the_501_of_the_old_rounds_is_reproduced_by_a_later_popup_and_by_no_first_popup(tmp_path):
    cases = ex.build_move_to(_mt_capture(tmp_path), MOVE_TO_RUN, "abc123")["cases"]
    assert ex.cross_check(_rounds_reading(501), cases) == {"1920x1080-dpr1.5": ["later"]}


def test_a_reading_of_the_old_rounds_that_no_position_of_the_capture_reproduces_is_an_anomaly_not_a_choice(tmp_path):
    cases = ex.build_move_to(_mt_capture(tmp_path), MOVE_TO_RUN, "abc123")["cases"]
    with pytest.raises(ex.ExtractError, match="no position of the popup-move-to capture reads that"):
        ex.cross_check(_rounds_reading(502), cases)
