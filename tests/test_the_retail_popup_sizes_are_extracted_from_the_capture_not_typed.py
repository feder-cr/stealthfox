"""The retail numbers of the popup test come from the capture by a script, and the committed file is what that script writes: nothing is typed.

``tests/test_a_popup_reads_the_retail_sizes_of_a_maximized_main_window_e2e.py`` once carried a table typed by hand, with a wrong value in it (outer width 514 at scale 1.5, which is the
value of 1.25; retail read 515). Its numbers are now read from ``ci/retail-popup-sizes.json``, which ``scripts/extract_retail_popup_sizes.py`` writes from the retail capture. The wrapper's CI
has no capture, so, with no browser and no capture:

1. the extraction is run on a small capture made here (the shape of a raw.json and of the CSV, with known values): it gives those values, from launch ``a``, with the sha256 of every file read;
2. known-bad captures are refused, never filled in: a feature string the capture has no variant for, two launches that disagree, a display case asked at another scale, a CSV row that
   disagrees with ``popup_sizes``, a capture with no CSV row;
3. the committed file has what the e2e test reads: the four display cases, each with the eight feature strings, every reading with its four values, the round, the run, the browser (version,
   build id, installer sha256) and the sha256 of the eight raw.json files and of the CSV; the value that was typed wrong (scale 1.5, ``width=500,height=400``, outer) is the capture's;
4. the e2e test holds no retail number of its own: it reads the file, and defines none of the tables the old test typed.

Known-bad: the old table (outer 514x478 at scale 1.5) against the committed file. Green: the state of the repository.
"""
from __future__ import annotations

import copy
import csv
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import extract_retail_popup_sizes as ex  # noqa: E402

pytestmark = pytest.mark.unit

E2E = ROOT / "tests" / "test_a_popup_reads_the_retail_sizes_of_a_maximized_main_window_e2e.py"
ROUND = "2026-12-01-window-geometry-r12"


def _variant(features: str, inner, outer, screen, vv) -> Dict[str, Any]:
    return {"features": features, "at_1s": {"innerWidth": inner[0], "innerHeight": inner[1], "outerWidth": outer[0], "outerHeight": outer[1], "screenX": screen[0], "screenY": screen[1]},
            "early": {"load": {"visualViewportHeight": vv}}}


def _raw(scale: float, launch: str, shift: int = 0) -> Dict[str, Any]:
    """A raw.json with the step popup_sizes, a variant per feature string; ``shift`` moves every outer width (a launch that disagrees)."""
    variants = {}
    for index, features in enumerate(ex.FEATURES):
        variants["v%d" % index] = _variant(features, (100 + index, 200 + index), (110 + index + shift, 280 + index), (index, 2 * index), 200.5 + index)
    variants["empty"] = _variant("", (1, 2), (3, 4), (5, 6), 7)
    return {"dpr_asked": scale, "launch": launch, "firefox_version": "159.0", "build_id": "20261022150525", "installer_sha256": "ab" * 32, "steps": {"popup_sizes": {"variants": variants}}}


def _capture(tmp_path: Path, *, drop: str = "", disagree: bool = False, scale_of: Dict[str, float] = None, csv_outer: int = None, csv_rows: bool = True) -> Path:
    captures = tmp_path / "captures"
    root = captures / ex.BROWSER_DIR / ROUND
    for dpr_dir, panel, scale in ex.DISPLAYS:
        for launch in ("a", "b"):
            raw = _raw((scale_of or {}).get(dpr_dir, scale), launch, shift=1 if (disagree and launch == "b" and dpr_dir == "dpr1.5") else 0)
            if drop and dpr_dir == "dpr1":
                raw["steps"]["popup_sizes"]["variants"] = {k: v for k, v in raw["steps"]["popup_sizes"]["variants"].items() if v["features"] != drop}
            target = root / dpr_dir / panel / launch
            target.mkdir(parents=True)
            (target / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
    with (captures / ex.CSV_NAME).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["path", "dpr_asked", "launch", "step", "features", "innerWidth", "innerHeight", "outerWidth", "outerHeight", "screenX", "screenY"])
        if csv_rows:
            for dpr_dir, panel, scale in ex.DISPLAYS:
                writer.writerow(["%s/%s/%s/a/raw.json" % (ROUND, dpr_dir, panel), scale, "a", "popup", "width=500,height=400", 100, 200, 110 if csv_outer is None else csv_outer, 280, 0, 0])
    return captures


def test_the_extraction_gives_the_values_of_launch_a_with_the_sha256_of_every_file_read(tmp_path):
    data = ex.build(_capture(tmp_path), ROUND, "https://example.invalid/run", "abc123")
    assert sorted(data["cases"]) == ["1600x1200-dpr2.0", "1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"]
    assert data["cases"]["1920x1080-dpr1.5"]["width=500,height=400"] == {"inner": [100, 200], "outer": [110, 280], "screen": [0, 0], "vv_height": 200.5}
    assert data["cases"]["1920x1080-dpr1.5"]["popup"] == {"inner": [101, 201], "outer": [111, 281], "screen": [1, 2], "vv_height": 201.5}
    assert "" not in data["cases"]["1920x1080-dpr1.5"], "the tab (no features) is not a popup"
    assert [f["path"] for f in data["files"]] == ["%s/%s/%s/raw.json" % (d, p, launch) for d, p, _ in ex.DISPLAYS for launch in "ab"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"]) and re.fullmatch(r"[0-9a-f]{64}", data["csv_checked"]["sha256"])
    assert data["capture"]["browser"] == {"firefox_version": "159.0", "build_id": "20261022150525", "installer_sha256": "ab" * 32}


@pytest.mark.parametrize("what, kwargs, message", [
    ("a feature string the capture has no variant for", {"drop": "left=5000,top=5000"}, "no retail value, none invented"),
    ("two launches that disagree", {"disagree": True}, "launch a reads"),
    ("a display case asked at another scale", {"scale_of": {"dpr1.25": 1.5}}, "asks scale"),
    ("a CSV row that disagrees with popup_sizes", {"csv_outer": 999}, "in the CSV and"),
    ("a CSV with no popup row", {"csv_rows": False}, "has no popup row"),
])
def test_a_capture_that_does_not_give_a_value_is_refused_not_filled_in(tmp_path, what, kwargs, message):
    with pytest.raises(ex.ExtractError, match=message):
        ex.build(_capture(tmp_path, **kwargs), ROUND, "https://example.invalid/run", "abc123")


def _committed() -> Dict[str, Any]:
    return json.loads(ex.DATA_PATH.read_text(encoding="utf-8"))


def test_the_committed_file_has_every_case_and_feature_string_with_its_provenance():
    data = _committed()
    assert sorted(data["cases"]) == ["1600x1200-dpr2.0", "1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5"]
    for case, features in data["cases"].items():
        assert sorted(features) == sorted(ex.FEATURES), "%s: the feature strings are %r" % (case, sorted(features))
        for name, reading in features.items():
            assert sorted(reading) == ["inner", "outer", "screen", "vv_height"], "%s %r: %r" % (case, name, reading)
    capture = data["capture"]
    assert re.fullmatch(r"20\d\d-\d\d-\d\d-window-geometry-r\d+", capture["round"]) and capture["run"].startswith("https://github.com/") and capture["retail_captures_commit"]
    assert capture["browser"]["firefox_version"] == "159.0" and capture["browser"]["build_id"] and re.fullmatch(r"[0-9a-f]{64}", capture["browser"]["installer_sha256"])
    assert [f["path"] for f in data["files"]] == ["%s/%s/%s/raw.json" % (d, p, launch) for d, p, _ in ex.DISPLAYS for launch in "ab"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"]) and re.fullmatch(r"[0-9a-f]{64}", data["csv_checked"]["sha256"])


def test_the_value_that_was_typed_wrong_is_the_captures_in_the_committed_file():
    """Outer width at scale 1.5 for ``width=500,height=400``: the old table said 514 (the value of 1.25); retail read 515 in every round of the CSV (rows 26, 74, 122 and the later ones)."""
    cases = _committed()["cases"]
    assert cases["1920x1080-dpr1.5"]["width=500,height=400"]["outer"] == [515, 478], cases["1920x1080-dpr1.5"]["width=500,height=400"]
    assert cases["1920x1080-dpr1.25"]["width=500,height=400"]["outer"] == [514, 478], cases["1920x1080-dpr1.25"]["width=500,height=400"]
    old_table = copy.deepcopy(cases)
    old_table["1920x1080-dpr1.5"]["width=500,height=400"]["outer"] = [514, 478]
    assert old_table != cases, "the known-bad table (514x478 at 1.5) must differ from the capture's"


def test_the_popup_test_reads_the_file_and_types_no_retail_table():
    source = E2E.read_text(encoding="utf-8")
    assert "retail-popup-sizes.json" in source, "the popup test does not read ci/retail-popup-sizes.json"
    typed = re.findall(r"^(?:SIZED|POPUP_ONLY|WIDTH_ONLY|HEIGHT_ONLY|SMALL|MEDIUM|NEAR|FAR)\s*=\s*(?:_table|_placed)\((?!\")", source, re.M)
    assert not typed, "a retail table is typed in the popup test: %r" % typed
    assert not re.search(r"\(\(\d+, \d+\), \(\d+, \d+\)", source), "a tuple of retail sizes is typed in the popup test"
