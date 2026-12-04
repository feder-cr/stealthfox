"""The maximized window of a persona larger than any runner is ONE formula of the retail frame, and that formula gives the retail captures at 1920x1080 exactly.

No retail capture exists at 2560x1440 (the runners' display driver offers no such mode), so the e2e cases at 2560x1440 (scale 1.0 and 1.25) compute what a page reads with
``tests/_retail_window_formula.py``: the persona's work area (read by the page), the retail border and chrome of the same scale and the popup frame (read from the 1920x1080 captures by
``scripts/extract_retail_window_formula.py`` into ``ci/retail-window-formula.json``). With no browser and no capture:

1. the committed file carries, per scale, the capture's own 1920x1080 window and popup, and the formula applied to that capture's work area gives them EXACTLY: this is the proof of the formula;
2. the extraction is run on a small capture made here and gives the values of launch ``a`` with the sha256 of every file read; a capture the formula does not reproduce, two launches that
   disagree and a window that is not the work area plus a border are refused;
3. the same function, on the 2560x1440 work area, gives the numbers a window of that screen has (the border and the chrome are the same bar at both screens);
4. the two e2e tests compute the expected values with the formula and type no retail number of the 2560x1440 cases.

Known-bad: a formula without the border (the host's rectangle is the work area, not the work area plus a border) fails the proof of 1. Green: the state of the repository.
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

import _retail_window_formula as formula  # noqa: E402
import extract_retail_window_formula as ex  # noqa: E402

pytestmark = pytest.mark.unit

ROUND = "2026-12-01-window-geometry-r12"
MAXIMIZED_E2E = ROOT / "tests" / "test_the_maximized_window_frames_and_popups_read_retail_e2e.py"
POPUP_E2E = ROOT / "tests" / "test_a_popup_reads_the_retail_sizes_of_a_maximized_main_window_e2e.py"


def _raw(scale: float, launch: str, *, border: int, ui: int, avail, rect_extra: int = 0, outer_shift: int = 0) -> Dict[str, Any]:
    """A raw.json of the shape the extraction reads, with the numbers the formula gives for ``avail`` (so that a good capture is reproduced)."""
    window = formula.expected_window(avail, scale, border, ui)
    w, h = formula.device(avail, scale)
    popup_frame = (14, 78)
    sized = {"innerWidth": 500, "innerHeight": 400, "outerWidth": 500 + popup_frame[0], "outerHeight": 400 + popup_frame[1], "screenX": 3, "screenY": 3}
    unsized = {"innerWidth": window["ow"] - popup_frame[0], "innerHeight": window["oh"] - popup_frame[1], "outerWidth": window["ow"], "outerHeight": window["oh"],
               "screenX": window["sx"], "screenY": window["sy"]}
    variants = {"v0": {"features": formula.SIZED, "at_1s": sized, "early": {"load": {"visualViewportHeight": 400}}},
                "v1": {"features": "popup", "at_1s": unsized, "early": {"load": {"visualViewportHeight": 1}}}}
    content = {"outerWidth": window["ow"] + outer_shift, "outerHeight": window["oh"], "innerWidth": window["iw"], "innerHeight": window["ih"], "screenX": window["sx"], "screenY": window["sy"],
               "mozInnerScreenX": 0, "mozInnerScreenY": window["my"], "probe": {"screen": {"availWidth": avail[0], "availHeight": avail[1]}}}
    native = {"window_rect": [-border, -border, w + border + rect_extra, h + border], "work_rect": [0, 0, w, h]}
    return {"dpr_asked": scale, "launch": launch, "firefox_version": "159.0", "build_id": "20261022150525", "installer_sha256": "ab" * 32,
            "steps": {"maximized": {"content": content, "native": native}, "popup_sizes": {"variants": variants}}}


AVAIL = {1.0: (1920, 1032), 1.25: (1536, 816)}
FRAME = {1.0: (8, 85), 1.25: (9, 106)}


def _capture(tmp_path: Path, *, disagree: bool = False, rect_extra: int = 0, wrong_ui: bool = False) -> Path:
    captures = tmp_path / "captures"
    root = captures / ex.popup.BROWSER_DIR / ROUND
    for dpr_dir, panel, scale in ex.DISPLAYS:
        for launch in ("a", "b"):
            border, ui = FRAME[scale]
            raw = _raw(scale, launch, border=border, ui=ui, avail=AVAIL[scale], rect_extra=rect_extra, outer_shift=1 if (disagree and launch == "b") else 0)
            if wrong_ui:
                raw["steps"]["maximized"]["content"]["innerHeight"] += 7  # a window the formula does not give
            target = root / dpr_dir / panel / launch
            target.mkdir(parents=True)
            (target / "raw.json").write_text(json.dumps(raw), encoding="utf-8")
    return captures


def _committed() -> Dict[str, Any]:
    return json.loads(formula.DATA_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("scale", ["1.0", "1.25"])
def test_the_formula_applied_to_the_work_area_of_the_capture_gives_the_capture_exactly(scale):
    """The proof of the formula, from the committed file: the 1920x1080 window and popup of retail, reproduced from the work area, the border and the chrome."""
    entry = _committed()["scales"][scale]
    case = entry["capture_case"]
    got = formula.expected_window(case["avail_css"], float(scale), entry["border"], entry["ui"])
    for key, want in case["observed"].items():
        assert got[key] == pytest.approx(want, abs=0.001), "scale %s: the formula gives %s %r, the capture reads %r" % (scale, key, got[key], want)
    popup = formula.expected_popup("popup", got, tuple(entry["popup_frame"]), float(scale), case["avail_css"])
    for key in ("inner", "outer", "screen"):
        assert list(popup[key]) == case["popup_observed"][key], "scale %s: the formula gives the popup %s %r, the capture reads %r" % (scale, key, popup[key], case["popup_observed"][key])
    sized = formula.expected_popup(formula.SIZED, got, tuple(entry["popup_frame"]), float(scale), case["avail_css"])
    assert sized["inner"] == (500, 400)
    assert sized["outer"] == (500 + entry["popup_frame"][0], 400 + entry["popup_frame"][1])


@pytest.mark.parametrize("scale, inner, outer", [(1.0, (500, 400), (516, 480)), (1.25, (500, 399), (514, 478))])
def test_a_sized_popup_of_the_2560_persona_is_mozillas_delta_sizing_not_the_size_asked(scale, inner, outer):
    """``width=500,height=400`` at 2560x1440: Mozilla sizes the popup from the content of the window it is born with, read as whole CSS pixels (AppWindow.cpp:2086-2088,
    SizeShellToWithLimit). At 1.25 the stored window is 1250 device pixels tall, its content 1152 (921.6 CSS, read as 922, back as 1153), so the window ends at 597 and the page reads
    500x399, outer 514x478: what the engine gave in run 47209890618 (Windows and Linux). The old formula said 500x400, the size asked, whatever the window."""
    avail = (round(2560 / scale), round((1440 - 48 * scale) / scale))  # the taskbar is 48 CSS pixels: (2048, 1104) at 1.25, the work area run 47209890618 read
    sized = formula.expected_popup(formula.SIZED, {}, (0, 0), scale, avail)
    assert (sized["inner"], sized["outer"]) == (inner, outer)


def test_a_formula_without_the_border_is_not_the_capture():
    """Known-bad: the host's rectangle (the work area, no border) is what the engine once gave; it is not what the capture reads."""
    entry = _committed()["scales"]["1.0"]
    case = entry["capture_case"]
    bad = formula.expected_window(case["avail_css"], 1.0, 0, entry["ui"])
    assert bad["ow"] != case["observed"]["ow"] and bad["sx"] != case["observed"]["sx"]


def test_the_committed_file_has_the_provenance_and_the_two_scales():
    data = _committed()
    assert sorted(data["scales"]) == ["1.0", "1.25"]
    capture = data["capture"]
    assert re.fullmatch(r"20\d\d-\d\d-\d\d-window-geometry-r\d+", capture["round"]) and capture["run"].startswith("https://github.com/") and capture["retail_captures_commit"]
    assert capture["browser"]["firefox_version"] == "159.0" and re.fullmatch(r"[0-9a-f]{64}", capture["browser"]["installer_sha256"])
    assert [f["path"] for f in data["files"]] == ["%s/%s/%s/raw.json" % (d, p, launch) for d, p, _ in ex.DISPLAYS for launch in "ab"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"])


def test_the_formula_on_the_2560x1440_work_area_gives_a_window_of_that_screen():
    """Both screens go through the same function: at 2560 wide the outer width is the work area plus two borders, whatever the host."""
    out = formula.expected_window((2560, 1392), 1.0, 8, 85)
    assert (out["ow"], out["oh"], out["iw"], out["ih"], out["sx"], out["sy"], out["my"]) == (2576, 1408, 2560, 1307, -8, -8, 85)
    out = formula.expected_window((2048, 1126), 1.25, 9, 106)
    assert (out["ow"], out["iw"], out["sx"]) == (2062, 2048, -7)


def test_the_extraction_gives_the_values_of_launch_a_with_the_sha256_of_every_file_read(tmp_path):
    data = ex.build(_capture(tmp_path), ROUND, "https://example.invalid/run", "abc123")
    assert sorted(data["scales"]) == ["1.0", "1.25"]
    assert (data["scales"]["1.25"]["border"], data["scales"]["1.25"]["ui"], data["scales"]["1.25"]["popup_frame"]) == (9, 106, [14, 78])
    assert (data["scales"]["1.0"]["border"], data["scales"]["1.0"]["ui"]) == (8, 85)
    assert all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in data["files"]) and len(data["files"]) == 4


@pytest.mark.parametrize("what, kwargs, message", [
    ("a window the formula does not give", {"wrong_ui": True}, "not a formula of the frame"),
    ("two launches that disagree", {"disagree": True}, "launch a reads"),
    ("a window that is not the work area plus a border", {"rect_extra": 3}, "inflated by one border"),
])
def test_a_capture_the_formula_does_not_reproduce_is_refused_not_filled_in(tmp_path, what, kwargs, message):
    with pytest.raises(ex.ExtractError, match=message):
        ex.build(_capture(tmp_path, **kwargs), ROUND, "https://example.invalid/run", "abc123")


def test_the_two_e2e_tests_compute_the_expected_values_with_the_formula_and_type_none():
    for path in (MAXIMIZED_E2E, POPUP_E2E):
        source = path.read_text(encoding="utf-8")
        assert "import _retail_window_formula as formula" in source and "formula.expected_window(" in source, "%s does not compute the 2560x1440 numbers with the formula" % path.name
        assert "BROKEN CONTROL" not in source and "retail-window-geometry-2560x1440" not in source, "%s reads a capture that does not exist" % path.name
        assert not re.search(r"\b(2576|1408|2062)\b", source), "%s types a number of the 2560x1440 window" % path.name
