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
