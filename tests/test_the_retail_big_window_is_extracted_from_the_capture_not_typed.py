"""The retail numbers of the 2560x1440 cases come from a capture by a script; with no capture the cases are red, BROKEN CONTROL: nothing is typed.

Two e2e cases use a persona larger than the screen of every runner (2560x1440, scale 1.0 and 1.25): ``test_a_persona_larger_than_any_runner_reads_the_retail_maximized_window`` and
``test_a_popup_of_a_persona_larger_than_any_runner_reads_the_retail_sizes``. Their retail values are read from ``ci/retail-window-geometry-2560x1440.json``, which
``scripts/extract_retail_big_window.py`` writes from a retail capture. With no browser and no capture:

1. the extraction is run on a small capture made here: it gives the values of launch ``a``, with the sha256 of every file read;
2. known-bad captures are refused: a display that stayed at another mode (what the round 12 run recorded: ``resolution not set (code -2, now [1600, 1200])``), two launches that disagree;
3. with no committed file the helper the e2e tests read fails with BROKEN CONTROL, and with a file that lacks the case it does too;
4. the two e2e tests read the helper and type no retail number of these cases.

Known-bad: a capture whose display never reached 2560x1440. Green: the state of the repository.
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
sys.path.insert(0, str(ROOT / "tests"))

import _retail_big_window as helper  # noqa: E402
import extract_retail_big_window as ex  # noqa: E402

pytestmark = pytest.mark.unit

ROUND = "2026-12-03-window-geometry-r13"
MAXIMIZED_E2E = ROOT / "tests" / "test_the_maximized_window_frames_and_popups_read_retail_e2e.py"
POPUP_E2E = ROOT / "tests" / "test_a_popup_reads_the_retail_sizes_of_a_maximized_main_window_e2e.py"


def _raw(scale: float, launch: str, current=(2560, 1440), shift: int = 0) -> Dict[str, Any]:
    variants = {}
    for index, features in enumerate(ex.popup.FEATURES):
        at = {"innerWidth": 100 + index, "innerHeight": 200 + index, "outerWidth": 110 + index, "outerHeight": 280 + index, "screenX": index, "screenY": 2 * index}
        variants["v%d" % index] = {"features": features, "at_1s": at, "early": {"load": {"visualViewportHeight": 200.5 + index}}}
    content = {"devicePixelRatio": scale, "outerWidth": 2576 + shift, "outerHeight": 1416, "innerWidth": 2560, "innerHeight": 1331, "screenX": -8, "screenY": -8,
               "mozInnerScreenX": 0, "mozInnerScreenY": 85,
               "probe": {"found": {"width": 2560, "height": 1331, "aspect-ratio_x10000": 19233, "resolution_x100": int(scale * 100)}, "client": {"width": 2560, "height": 1331},
                         "visualViewport": {"width": 2560, "height": 1331, "scale": 1, "offsetLeft": 0, "offsetTop": 0, "pageLeft": 0, "pageTop": 0}}}
    return {"dpr_asked": scale, "launch": launch, "firefox_version": "159.0", "build_id": "20261022150525", "installer_sha256": "ab" * 32,
            "display": {"resolution": {"current": list(current), "ok": list(current) == [2560, 1440]}},
            "steps": {"popup_sizes": {"variants": variants}, "maximized": {"content": content}}}


def _capture(tmp_path: Path, *, current=(2560, 1440), disagree: bool = False) -> Path:
    captures = tmp_path / "captures"
    root = captures / ex.popup.BROWSER_DIR / ROUND
    for dpr_dir, panel, scale in ex.DISPLAYS:
        for launch in ("a", "b"):
            raw = _raw(scale, launch, current=current, shift=1 if (disagree and launch == "b") else 0)
            target = root / dpr_dir / panel / launch
            target.mkdir(parents=True)
            (target / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
    return captures


def test_the_extraction_gives_the_values_of_launch_a_with_the_sha256_of_every_file_read(tmp_path):
    data = ex.build(_capture(tmp_path), ROUND, "https://example.invalid/run", "abc123")
    assert sorted(data["cases"]) == ["2560x1440-dpr1.0", "2560x1440-dpr1.25"] == sorted(helper.BIG_CASES)
    case = data["cases"]["2560x1440-dpr1.25"]
    assert (case["maximized"]["ow"], case["maximized"]["oh"], case["maximized"]["sx"], case["maximized"]["my"]) == (2576, 1416, -8, 85)
    assert sorted(case["maximized"]["probe"]) == ["client_h", "client_w", "mq_aspect_x10000", "mq_height", "mq_resolution_x100", "mq_width",
                                                   "vv_h", "vv_left", "vv_page_left", "vv_page_top", "vv_scale", "vv_top", "vv_w"]
    assert case["popups"]["popup"] == {"inner": [101, 201], "outer": [111, 281], "screen": [1, 2], "vv_height": 201.5}
    assert [f["path"] for f in data["files"]] == ["%s/%s/%s/raw.json" % (d, p, launch) for d, p, _ in ex.DISPLAYS for launch in "ab"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])


@pytest.mark.parametrize("what, kwargs, message", [
    ("a display that stayed at another mode", {"current": (1600, 1200)}, "the display was not at"),
    ("two launches that disagree", {"disagree": True}, "launch a reads"),
])
def test_a_capture_that_does_not_give_a_value_is_refused_not_filled_in(tmp_path, what, kwargs, message):
    with pytest.raises(ex.ExtractError, match=message):
        ex.build(_capture(tmp_path, **kwargs), ROUND, "https://example.invalid/run", "abc123")


def test_the_helper_is_a_broken_control_without_the_committed_file_or_without_the_case(tmp_path, monkeypatch):
    monkeypatch.setattr(helper, "DATA_PATH", tmp_path / "ci" / "absent.json")
    with pytest.raises(AssertionError, match="BROKEN CONTROL"):
        helper.retail("2560x1440-dpr1.0")
    present = tmp_path / "ci" / "retail-window-geometry-2560x1440.json"
    present.parent.mkdir()
    present.write_text(json.dumps({"cases": {"2560x1440-dpr1.0": {"maximized": {}, "popups": {}}}}), encoding="utf-8")
    monkeypatch.setattr(helper, "DATA_PATH", present)
    assert helper.retail("2560x1440-dpr1.0") == {"maximized": {}, "popups": {}}
    with pytest.raises(AssertionError, match="BROKEN CONTROL.*no case 2560x1440-dpr1.25"):
        helper.retail("2560x1440-dpr1.25")


def test_the_two_e2e_tests_read_the_helper_and_type_no_retail_number_of_the_big_cases():
    for path in (MAXIMIZED_E2E, POPUP_E2E):
        source = path.read_text(encoding="utf-8")
        assert "from _retail_big_window import" in source and "big_retail(case)" in source, "%s does not read the 2560x1440 numbers through tests/_retail_big_window.py" % path.name
        assert not re.search(r"2576|1416|\"2560x1440-dpr[0-9.]+\"\s*:", source), "%s types a number or a case of the 2560x1440 capture" % path.name
