"""The retail numbers of the popup move/resize test come from the captures by a script, and the committed file is what that script writes: nothing is typed.

``tests/test_a_popup_moves_and_resizes_as_declared_e2e.py`` asserted that ``resizeBy(0, 0)`` changes nothing. At a real 150% retail Firefox 159 reads an inner width of 501 after it (500 before; the outer
size is 515x478 throughout), and keeps 501 through the moves that follow. Its expected values are now read from ``ci/retail-popup-move-resize.json``, which
``scripts/extract_retail_popup_move_resize.py`` writes from the ``popup_move_resize`` step of the retail captures. The wrapper's CI has no capture, so, with no browser and no capture:

1. the extraction is run on a small capture made here (several rounds, the two launches, the four display cases, known values): it gives those values and the sha256 of every file read;
2. known-bad captures are refused, never filled in: two rounds that disagree, two launches that disagree, a moment that is missing, positions that do not follow the order of the moves, one round only,
   a display case asked at another scale, another browser;
3. the committed file has what the e2e test reads: the four display cases with the four moments, the rounds, the RetailCaptures commit, the browser, the sha256 of every raw.json; and the value the
   old test denied (scale 1.5, inner width 501 after ``resizeBy(0, 0)``) is the capture's;
4. the e2e test holds no retail number of its own: it reads the file and defines no table of positions.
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


def test_the_committed_file_has_every_case_and_moment_with_its_provenance():
    data = _committed()
    assert sorted(data["cases"]) == ["1600x1200-dpr2.0", "1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"]
    for case, moments in data["cases"].items():
        assert list(moments) == list(ex.MOMENTS), "%s: the moments are %r" % (case, list(moments))
        for name, reading in moments.items():
            assert sorted(reading) == ["avail", "inner", "outer", "screen"], "%s %s: %r" % (case, name, reading)
    capture = data["capture"]
    assert len(capture["rounds"]) >= 2 and capture["retail_captures_commit"] and capture["browser"]["firefox_version"] == "159.0" and capture["browser"]["build_id"]
    assert re.fullmatch(r"[0-9a-f]{64}", capture["browser"]["installer_sha256"])
    assert len(data["files"]) == len(capture["rounds"]) * 4 * 2 and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])


def test_retail_reads_an_inner_width_of_501_after_resizeby_zero_at_a_real_150_percent():
    """The assertion of the old test (resizeBy(0, 0) changes nothing) is false at scale 1.5 in the capture, and true at the other three."""
    cases = _committed()["cases"]
    now = cases["1920x1080-dpr1.5"]
    assert now["initial"]["inner"] == [500, 400] and now["resized"]["inner"] == [501, 400], now
    assert now["resized"]["outer"] == now["initial"]["outer"] == [515, 478], now
    assert now["moved"]["inner"] == now["moved_to"]["inner"] == [501, 400], now
    for case in ("1920x1080-dpr1.0", "1920x1080-dpr1.25", "1600x1200-dpr2.0"):
        assert cases[case]["resized"]["inner"] == cases[case]["initial"]["inner"] and cases[case]["resized"]["outer"] == cases[case]["initial"]["outer"], cases[case]


def test_the_move_resize_test_reads_the_file_and_types_no_retail_table():
    source = E2E.read_text(encoding="utf-8")
    assert "retail-popup-move-resize.json" in source, "the test does not read ci/retail-popup-move-resize.json"
    assert not re.search(r"^RETAIL\b", source, re.M), "a RETAIL table is typed in the move/resize test"
    assert not re.search(r"\(\(\d+, \d+\), \(\d+, \d+\), \d+\)", source), "a tuple of retail positions is typed in the move/resize test"


# ---- phase 3 (``move_to_far_right``): its own capture, format ``retail-popup-move-to/1``, launch ``a`` in the test's order ----

import hashlib  # noqa: E402

MOVE_TO_RUN = "4600000000001"
BINARIES = {"firefox.exe": "ab" * 32, "xul.dll": "ef" * 32}


def _mt_moment(inner_w: int, screen) -> Dict[str, Any]:
    return {"availL": 0, "availW": 1280, "ih": 400, "iw": inner_w, "oh": 478, "ow": 515, "settled": True, "sx": screen[0], "sy": screen[1]}


def _mt_raw(scale: float, launch: str = "a", *, inner_w: int = 500, moved_to_x: int = 765, build_id: str = "1", features: str = "width=500,height=400", fmt: str = "retail-popup-move-to/1",
            phases=None, skip: str = "", calls=None, error=None, moved=(13, 13)) -> Dict[str, Any]:
    at = {"initial": (3, 3), "moved": moved, "moved_to": (moved_to_x, 0)}
    moments = {name: _mt_moment(inner_w, at[name]) for name in ex.MOVE_TO_MOMENTS if name != skip}
    return {
        "build_id": build_id, "dpr_asked": scale, "error": error, "features": features, "firefox_version": "159.0", "format": fmt, "installer_sha256": "cd" * 32, "launch": launch,
        "phases_planned": phases if phases is not None else ["resize_by_zero", "move_by", "move_to_far_right"],
        "steps": {"phase_move_to_far_right": {"features": features, "calls": calls or {"moved": "window.moveBy(10, 10)", "moved_to": "window.moveTo(99999, 0)"}, "moments": moments}},
    }


def _mt_capture(tmp_path: Path, changes: Dict[str, Any] = None, meta_wrong: str = "", run_build: str = "1", binaries=None) -> Path:
    """``changes`` maps a dpr folder to the keyword arguments of its launch ``a``; launch ``b`` is the phase as a first popup, another window at 1.5 (inner 499, stops at 766), and must not matter."""
    changes = changes or {}
    folder = tmp_path / "popup-move-to" / "2026-01-03"
    folder.mkdir(parents=True)
    for dpr_dir, panel, scale in ex.DISPLAYS:
        hashes = {}
        for launch in ("a", "b"):
            kwargs = dict(changes.get(dpr_dir, {})) if launch == "a" else {"inner_w": 499, "moved_to_x": 766}
            raw = _mt_raw(kwargs.pop("scale", scale), launch, **kwargs)
            if launch == "b":
                raw["phases_planned"] = ["move_to_far_right"]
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


def test_the_move_to_extraction_reads_launch_a_and_records_the_run_the_build_and_the_binaries(tmp_path):
    folder = _mt_capture(tmp_path)
    data = ex.build_move_to(folder, MOVE_TO_RUN, "abc123")
    assert sorted(data["cases"]) == ["1600x1200-dpr2.0", "1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"]
    case = data["cases"]["1920x1080-dpr1.5"]
    assert list(case) == list(ex.MOVE_TO_MOMENTS)
    assert case["initial"]["inner"] == [500, 400] and case["moved"]["screen"] == [13, 13] and case["moved_to"]["screen"] == [765, 0] and case["moved_to"]["outer"] == [515, 478], "launch b (766) was read"
    assert len(data["files"]) == 4 and all(f["path"].endswith("/a/raw.json") and re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])
    capture = data["capture"]
    assert capture["run_id"] == MOVE_TO_RUN and capture["retail_captures_commit"] == "abc123" and capture["browser"]["build_id"] == "1" and capture["launch"] == "a" and capture["popup_ordinal"] == 3
    assert capture["binaries_sha256"] == BINARIES


@pytest.mark.parametrize("what, kwargs, message", [
    ("a raw.json that is not what its meta.json hashed", {"meta_wrong": "dpr1.25"}, "its meta.json says"),
    ("a build the run-info does not name", {"run_build": "2"}, "names the build"),
    ("no sha256 of xul.dll", {"binaries": {"firefox.exe": "ab" * 32}}, "lacks the sha256"),
    ("a scale asked as another", {"changes": {"dpr1.25": {"scale": 1.5}}}, "asks scale"),
    ("another format", {"changes": {"dpr1": {"fmt": "retail-popup-move-resize/9"}}}, "has the format"),
    ("phases not in the order of the test", {"changes": {"dpr2": {"phases": ["move_to_far_right"]}}}, "not the third popup"),
    ("a moment that is missing", {"changes": {"dpr1.5": {"skip": "moved"}}}, "no retail value, none invented"),
    ("positions out of the order of the moves", {"changes": {"dpr1.5": {"moved": (3, 3)}}}, "do not follow the order"),
    ("other features", {"changes": {"dpr1": {"features": "popup"}}}, "was opened with"),
    ("other calls", {"changes": {"dpr1": {"calls": {"moved": "window.moveBy(1, 1)", "moved_to": "window.moveTo(99999, 0)"}}}}, "the calls are"),
    ("a run that ended with an error", {"changes": {"dpr1": {"error": "boom"}}}, "ends with the error"),
])
def test_a_move_to_capture_that_does_not_give_a_value_is_refused_not_filled_in(tmp_path, what, kwargs, message):
    folder = _mt_capture(tmp_path, **kwargs)
    with pytest.raises(ex.ExtractError, match=message):
        ex.build_move_to(folder, MOVE_TO_RUN, "abc123")


def test_the_committed_file_has_the_move_to_section_with_its_provenance():
    section = _committed()["move_to_far_right"]
    assert sorted(section["cases"]) == ["1600x1200-dpr2.0", "1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"]
    for case, moments in section["cases"].items():
        assert list(moments) == list(ex.MOVE_TO_MOMENTS), "%s: the moments are %r" % (case, list(moments))
        for name, reading in moments.items():
            assert sorted(reading) == ["avail", "inner", "outer", "screen"], "%s %s: %r" % (case, name, reading)
    capture = section["capture"]
    assert capture["run_id"].isdigit() and capture["retail_captures_commit"] and capture["launch"] == "a" and capture["popup_ordinal"] == 3
    assert capture["browser"]["firefox_version"] == "159.0" and capture["browser"]["build_id"] and re.fullmatch(r"[0-9a-f]{64}", capture["browser"]["installer_sha256"])
    assert sorted(capture["binaries_sha256"]) == ["firefox.exe", "xul.dll"] and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in capture["binaries_sha256"].values())
    assert len(section["files"]) == 4 and all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in section["files"])


def test_phase_3_of_the_move_resize_test_reads_the_move_to_section_not_the_four_rounds():
    source = E2E.read_text(encoding="utf-8")
    assert '["move_to_far_right"]' in source, "the test does not read the section move_to_far_right of the file"
    assert re.search(r"def _retail\(case: str\).*?MOVE_TO\[case\]", source, re.S), "_retail (phase 3) does not read the move-to section"
