#!/usr/bin/env python3
"""Extracts, from the retail capture of the password-mask probe, the width retail Firefox on Windows gives a password field, into ci/retail-password-mask.json.

The e2e test ``tests/test_a_password_field_is_as_wide_as_on_retail_windows_e2e.py`` compares the width a page reads on a password field of our engine with the width RETAIL Firefox 159 on
Windows read in the same page. That number is typed nowhere: it is read here from the capture,

  ``captures/firefox-159.0/windows-server-2025/password-mask/<date>/result.json``: the page's whole reading (``fonts.arial16.password["40"].scrollWidth``, the ``scrollWidth`` of an
  ``<input type=password>`` of 40 x "a" in Arial 16px, the number a page reads) and ``meta.json`` (the sha256 of every file of the capture, of the page, of the binaries).

What is refused rather than filled in: a ``result.json`` whose sha256 is not the one ``meta.json`` lists; a page that is not the page of the capture (the sha256 of
``tests/data/password_mask_page.html`` must be ``meta.json``'s ``page.sha256``); a result with an ``error``, another ``n``, or no ``arial16`` reading; a reading that disagrees with itself (the width of
the password field in its own box and in the box of the 1, 10, 40 series; the verdict of the page, which must name U+25CF alone, the character Windows masks with).

The file records the capture's commit and run, the browser (version, build id, installer, ``firefox.exe`` and ``xul.dll`` sha256) and the sha256 of every file read. The wrapper's CI has no capture, so the
tests read the committed file and this module's functions are tested on a small sample (tests/test_the_retail_password_mask_width_is_extracted_from_the_capture_not_typed.py). One command regenerates it:

    python scripts/extract_retail_password_mask.py --capture <RetailCaptures>/captures/firefox-159.0/windows-server-2025/password-mask/2026-12-02 --commit <RetailCaptures commit> --write

and the same without ``--write`` compares the committed file with what the capture gives (the check).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "ci" / "retail-password-mask.json"
PAGE_PATH = ROOT / "tests" / "data" / "password_mask_page.html"

#: The characters of the field: ``N`` copies of "a", read in the font case ``arial16`` (``font-family:Arial;font-size:16px``).
N = 40
FONT_CASE = "arial16"
#: What Windows masks a password field with, and what the page's verdict must therefore name.
MASK = "U+25CF"
FORMAT = "password-mask/1"


class ExtractError(Exception):
    """What the capture does not give, or gives two ways: nothing is invented in its place."""


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reading(result: Dict[str, Any], where: str) -> Dict[str, Any]:
    """The width of the password field in ``arial16``, after the checks of the reading against itself."""
    if "error" in result:
        raise ExtractError("%s: the page recorded an error: %s" % (where, str(result["error"])[:200]))
    if result.get("format") != FORMAT or result.get("n") != N:
        raise ExtractError("%s: format %r and n %r, not %r and %r" % (where, result.get("format"), result.get("n"), FORMAT, N))
    try:
        font = result["fonts"][FONT_CASE]
        width = font["password"][str(N)]["scrollWidth"]
        main = font["password"][str(N)]["scrollWidth_main"]
        mask_width = font["refs"][MASK]["text_input"][str(N)]["scrollWidth"]
        verdict = font["verdict"]["by_text_input_scrollWidth"]
        platform, dpr = result["env"]["platform"], result["env"]["devicePixelRatio"]
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s: the reading lacks %s: no retail value, none invented" % (where, exc))
    if not isinstance(width, int) or width <= 0:
        raise ExtractError("%s: the width %r is not a positive integer" % (where, width))
    if main != width:
        raise ExtractError("%s: the password field reads %r in its own box and %r in the series box" % (where, main, width))
    if mask_width != width or verdict != [MASK]:
        raise ExtractError("%s: the password field is %r wide, %s in a text input is %r and the page's verdict is %r: not the mask character of Windows" % (where, width, MASK, mask_width, verdict))
    if platform != "Win32":
        raise ExtractError("%s: navigator.platform is %r, not Win32: not a Windows capture" % (where, platform))
    return {"password_scrollWidth": width, "mask": MASK, "devicePixelRatio": dpr, "platform": platform}


def build(capture: Path, commit: str, page: Path = PAGE_PATH) -> Dict[str, Any]:
    result_path, meta_path = capture / "result.json", capture / "meta.json"
    for path in (result_path, meta_path, page):
        if not path.is_file():
            raise ExtractError("missing %s" % path)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    listed = meta.get("files", {}).get("result.json", {}).get("sha256")
    if listed != sha256_of(result_path):
        raise ExtractError("%s is %s and meta.json lists %r: not the file the capture recorded" % (result_path, sha256_of(result_path), listed))
    page_sha = sha256_of(page)
    if page_sha != meta.get("page", {}).get("sha256"):
        raise ExtractError("%s is %s and the capture's page is %r: the test would not read the page retail read" % (page, page_sha, meta.get("page", {}).get("sha256")))
    got = reading(json.loads(result_path.read_text(encoding="utf-8")), str(result_path))
    binaries = meta.get("binaries", {})
    return {
        "about": "What retail Firefox on Windows reads on a password field in the page tests/data/password_mask_page.html (the width of 40 x 'a' in Arial 16px, which is 40 times the advance of the mask character), extracted by scripts/extract_retail_password_mask.py. Never edited by hand.",
        "capture": {
            "folder": "captures/firefox-159.0/windows-server-2025/password-mask/%s" % capture.name,
            "retail_captures_commit": commit,
            "run": "https://github.com/%s/actions/runs/%s" % (meta["source_run"]["repo"], meta["source_run"]["run_id"]),
            "browser": {"firefox_version": meta["firefox_version"], "build_id": meta["build_id"], "installer_sha256": binaries.get("installer_sha256"),
                        "firefox_exe_sha256": binaries.get("firefox_exe_sha256"), "xul_dll_sha256": binaries.get("xul_dll_sha256")},
            "host": {"runner_image": meta["host"]["runner_image"], "os_version": meta["host"]["os_version"], "os_ubr": meta["host"]["os_ubr"]},
        },
        "files": [{"path": "result.json", "sha256": sha256_of(result_path)}, {"path": "meta.json", "sha256": sha256_of(meta_path)}],
        "page": {"path": "tests/data/password_mask_page.html", "sha256": page_sha},
        "n": N,
        "cases": {FONT_CASE: got},
    }


def dumps(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=False) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--capture", required=True, type=Path, help="the folder of the capture in RetailCaptures (result.json and meta.json)")
    parser.add_argument("--commit", required=True, help="the RetailCaptures commit the capture is in")
    parser.add_argument("--write", action="store_true", help="write ci/retail-password-mask.json; without it the committed file is compared with the capture")
    args = parser.parse_args(argv)
    try:
        text = dumps(build(args.capture.resolve(), args.commit))
    except ExtractError as exc:
        print("EXTRACTION FAILED: %s" % exc, file=sys.stderr)
        return 2
    if args.write:
        DATA_PATH.write_text(text, encoding="utf-8", newline="\n")
        print("wrote %s" % DATA_PATH)
        return 0
    if DATA_PATH.read_text(encoding="utf-8") != text:
        print("%s is not what the capture gives" % DATA_PATH, file=sys.stderr)
        return 1
    print("%s is what the capture gives" % DATA_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
