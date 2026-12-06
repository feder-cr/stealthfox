"""The retail width of a password field comes from the capture by a script, and the committed file is what that script writes: nothing is typed.

``tests/test_a_password_field_is_as_wide_as_on_retail_windows_e2e.py`` compares the width a page reads on a password field of our engine with what RETAIL Firefox 159 on Windows read in the same page.
Its number is read from ``ci/retail-password-mask.json``, which ``scripts/extract_retail_password_mask.py`` writes from the capture. The wrapper's CI has no capture, so, with no browser and no capture:

1. the extraction is run on a small capture made here (the shape of a ``result.json`` and of ``meta.json``, with a known width): it gives that width, the mask, the sha256 of the files read and the browser;
2. known-bad captures are refused, never filled in: a ``result.json`` that is not the file ``meta.json`` lists, a page that is not the page of the capture, a result with an error, a result with no ``arial16``
   reading, a password field whose own box and series box disagree, a verdict that does not name U+25CF alone, a capture that is not a Windows one;
3. the committed file has what the e2e test reads: the browser (version, build id, installer, ``firefox.exe`` and ``xul.dll`` sha256), the run, the page's sha256 (equal to the sha256 of the page of
   the test), and the reading of ``arial16`` with its mask U+25CF; its width is a positive whole number of pixels;
4. the e2e test holds no retail number of its own: it reads the file, and types no width.

Known-bad: a typed width in the e2e test, a page that is not the capture's. Green: the state of the repository.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import extract_retail_password_mask as ex  # noqa: E402

pytestmark = pytest.mark.unit

E2E = ROOT / "tests" / "test_a_password_field_is_as_wide_as_on_retail_windows_e2e.py"
PAGE = ROOT / "tests" / "data" / "password_mask_page.html"


def _result(width: int = 400) -> Dict[str, Any]:
    """A result.json of the page with a known width for 40 characters of the mask U+25CF."""
    font = {"password": {"40": {"scrollWidth": width, "scrollWidth_main": width, "clientWidth": 20}, "per_char": width / 40},
            "refs": {"U+25CF": {"text_input": {"40": {"scrollWidth": width}}}, "*": {"text_input": {"40": {"scrollWidth": width - 100}}}},
            "verdict": {"by_text_input_scrollWidth": ["U+25CF"]}}
    return {"format": "password-mask/1", "n": 40, "env": {"platform": "Win32", "devicePixelRatio": 1}, "fonts": {"arial16": font, "default16": copy.deepcopy(font)}}


def _capture(tmp_path: Path, result: Dict[str, Any] = None, *, listed_sha: str = None, page_sha: str = None) -> Path:
    folder = tmp_path / "captures" / "firefox-159.0" / "windows-server-2025" / "password-mask" / "2026-12-02"
    folder.mkdir(parents=True)
    path = folder / "result.json"
    path.write_text(json.dumps(result or _result()), encoding="utf-8")
    meta = {"files": {"result.json": {"sha256": listed_sha or hashlib.sha256(path.read_bytes()).hexdigest()}}, "page": {"sha256": page_sha or ex.sha256_of(PAGE)},
            "firefox_version": "159.0", "build_id": "20261022150525", "source_run": {"repo": "example/core", "run_id": 1},
            "host": {"runner_image": "windows-2025", "os_version": "10.0.26100", "os_ubr": "1"},
            "binaries": {"installer_sha256": "ab" * 32, "firefox_exe_sha256": "cd" * 32, "xul_dll_sha256": "ef" * 32}}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def _refused(tmp_path: Path, fragment: str, **kw) -> None:
    with pytest.raises(ex.ExtractError) as info:
        ex.build(_capture(tmp_path, **kw), "abc123")
    assert fragment in str(info.value), str(info.value)


def test_the_extraction_gives_the_width_of_the_capture_with_the_sha256_of_the_files_read(tmp_path):
    data = ex.build(_capture(tmp_path, _result(400)), "abc123")
    assert data["cases"]["arial16"] == {"password_scrollWidth": 400, "mask": "U+25CF", "devicePixelRatio": 1, "platform": "Win32"}
    assert data["capture"]["retail_captures_commit"] == "abc123" and data["capture"]["browser"]["build_id"] == "20261022150525"
    assert data["page"]["sha256"] == ex.sha256_of(PAGE) and [f["path"] for f in data["files"]] == ["result.json", "meta.json"]


def test_a_result_that_is_not_the_file_the_capture_listed_is_refused(tmp_path):
    _refused(tmp_path, "not the file the capture recorded", listed_sha="0" * 64)


def test_a_page_that_is_not_the_page_of_the_capture_is_refused(tmp_path):
    _refused(tmp_path, "the test would not read the page retail read", page_sha="0" * 64)


def test_a_result_with_an_error_or_without_the_reading_is_refused(tmp_path):
    _refused(tmp_path, "recorded an error", result={"format": "password-mask/1", "error": "boom"})
    no_font = _result()
    del no_font["fonts"]["arial16"]
    _refused(tmp_path / "b", "no retail value, none invented", result=no_font)


def test_a_password_field_whose_boxes_disagree_or_whose_verdict_is_not_the_windows_mask_is_refused(tmp_path):
    disagree = _result()
    disagree["fonts"]["arial16"]["password"]["40"]["scrollWidth_main"] = 1
    _refused(tmp_path, "in its own box", result=disagree)
    star = _result()
    star["fonts"]["arial16"]["verdict"]["by_text_input_scrollWidth"] = ["*"]
    _refused(tmp_path / "b", "not the mask character of Windows", result=star)
    narrow = _result()
    narrow["fonts"]["arial16"]["refs"]["U+25CF"]["text_input"]["40"]["scrollWidth"] = 300
    _refused(tmp_path / "c", "not the mask character of Windows", result=narrow)


def test_a_capture_that_is_not_a_windows_one_is_refused(tmp_path):
    linux = _result()
    linux["env"]["platform"] = "Linux x86_64"
    _refused(tmp_path, "not a Windows capture", result=linux)


def test_the_committed_file_has_what_the_e2e_test_reads():
    data = json.loads((ROOT / "ci" / "retail-password-mask.json").read_text(encoding="utf-8"))
    assert data["page"]["sha256"] == ex.sha256_of(PAGE), "the page of the test is not the page of the capture"
    browser = data["capture"]["browser"]
    assert browser["firefox_version"] == "159.0" and all(re.fullmatch(r"[0-9a-f]{64}", browser[k]) for k in ("installer_sha256", "firefox_exe_sha256", "xul_dll_sha256")), browser
    assert re.fullmatch(r"[0-9a-f]{40}", data["capture"]["retail_captures_commit"]) and "/actions/runs/" in data["capture"]["run"]
    case = data["cases"]["arial16"]
    assert data["n"] == 40 and case["mask"] == "U+25CF" and case["platform"] == "Win32" and case["devicePixelRatio"] == 1, case
    assert isinstance(case["password_scrollWidth"], int) and case["password_scrollWidth"] > 0, case


def test_the_e2e_test_holds_no_retail_number_of_its_own():
    source = E2E.read_text(encoding="utf-8")
    assert "retail-password-mask.json" in source, "the e2e test does not read ci/retail-password-mask.json"
    typed = re.findall(r"==\s*\d{3}\b|=\s*\d{3}\s*$", source, re.M)
    assert not typed, "a width is typed in the e2e test: %r" % typed
