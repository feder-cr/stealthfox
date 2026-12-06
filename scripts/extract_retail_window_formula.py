#!/usr/bin/env python3
"""Extracts the retail frame and chrome of the maximized window at scale 1.0 and 1.25 from the 1920x1080 captures, into ci/retail-window-formula.json.

The e2e cases of a persona larger than any runner (2560x1440) have no retail capture of their own; their expected numbers are ``tests/_retail_window_formula.py`` applied to the persona's work area, with
the border and the chrome of retail read here, from the same 1920x1080 raw.json files ``ci/retail-popup-sizes.json`` comes from:

  * ``steps.maximized.native.window_rect`` -> the border in device pixels (the window starts at -border); ``steps.maximized.content.mozInnerScreenY`` times the scale -> the chrome (``ui``);
  * ``steps.popup_sizes`` variant ``width=500,height=400`` -> the frame of a popup;
  * launch ``b`` must give the same values as launch ``a``.

The formula is then APPLIED to the 1920x1080 work area the capture's page read (``screen.availWidth/availHeight``) and must give the capture's own ``outerWidth``, ``outerHeight``, ``innerWidth``,
``innerHeight``, ``screenX``, ``screenY``, ``mozInnerScreenX/Y`` and the popup that names no size, exactly, or the extraction fails: a formula that does not reproduce the capture is not a formula.
The file carries those capture values (``capture_case``) so that the unit test repeats the proof without the capture. One command writes it; without ``--write`` it compares:

    python scripts/extract_retail_window_formula.py --captures <RetailCaptures>/captures --round 2026-12-01-window-geometry-r12 --run-url <url> --commit <RetailCaptures commit> --write
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import _retail_window_formula as formula  # noqa: E402
import extract_retail_popup_sizes as popup  # noqa: E402

DATA_PATH = formula.DATA_PATH
#: The two scales of the cases larger than any runner: (folder of the dpr, panel of the capture, scale).
DISPLAYS = (("dpr1", "1920x1080", 1.0), ("dpr1.25", "1920x1080", 1.25))
ExtractError = popup.ExtractError


def read_launch(capture: Path, dpr_dir: str, panel: str, scale: float, launch: str) -> Dict[str, Any]:
    path = capture / dpr_dir / panel / launch / "raw.json"
    if not path.is_file():
        raise ExtractError("missing %s" % path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("dpr_asked") != scale:
        raise ExtractError("%s asks scale %r, not %r" % (path, raw.get("dpr_asked"), scale))
    try:
        maximized = raw["steps"]["maximized"]
        content, native = maximized["content"], maximized["native"]
        screen = content["probe"]["screen"]
        window_rect = native["window_rect"]
        border = -window_rect[0]
        if window_rect[0] != window_rect[1] or window_rect[2] - native["work_rect"][2] != border or window_rect[3] - native["work_rect"][3] != border:
            raise ExtractError("%s: the maximized window rect %r is not the work area %r inflated by one border" % (path, window_rect, native["work_rect"]))
        ui = formula.js_round(content["mozInnerScreenY"] * scale)
        names = (("ow", "outerWidth"), ("oh", "outerHeight"), ("iw", "innerWidth"), ("ih", "innerHeight"), ("sx", "screenX"), ("sy", "screenY"),
                 ("mx", "mozInnerScreenX"), ("my", "mozInnerScreenY"))
        observed = {key: content[name] for key, name in names}
        avail = [screen["availWidth"], screen["availHeight"]]
    except (KeyError, TypeError, IndexError) as exc:
        raise ExtractError("%s: the step maximized lacks %s" % (path, exc))
    variants = popup.variants_of(raw, str(path))
    if formula.SIZED not in variants or "popup" not in variants:
        raise ExtractError("%s has no popup_sizes variant for %r and 'popup'" % (path, formula.SIZED))
    sized, unsized = popup.reading(variants[formula.SIZED], "%s sized" % path), popup.reading(variants["popup"], "%s popup" % path)
    return {"border": border, "ui": ui, "avail_css": avail, "observed": observed, "popup_frame": list(formula.popup_frame(sized)),
            "popup_observed": {"inner": unsized["inner"], "outer": unsized["outer"], "screen": unsized["screen"]},
            "sha256": popup.sha256_of(path), "path": "%s/%s/%s/raw.json" % (dpr_dir, panel, launch),
            "browser": {"firefox_version": raw["firefox_version"], "build_id": raw["build_id"], "installer_sha256": raw["installer_sha256"]}}


def prove(case: Dict[str, Any], scale: float, where: str) -> None:
    """The formula applied to the capture's work area gives the capture's window and popup, exactly."""
    got = formula.expected_window(case["avail_css"], scale, case["border"], case["ui"])
    for key, want in case["observed"].items():
        if abs(got[key] - want) > 0.001:
            raise ExtractError("%s: the formula gives %s %r, the capture reads %r: not a formula of the frame" % (where, key, got[key], want))
    pop = formula.expected_popup("popup", got, tuple(case["popup_frame"]), scale, case["avail_css"])
    obs = case["popup_observed"]
    for key in ("inner", "outer", "screen"):
        if list(pop[key]) != list(obs[key]):
            raise ExtractError("%s: the formula gives the popup %s %r, the capture reads %r" % (where, key, list(pop[key]), obs[key]))


def build(captures: Path, round_name: str, run_url: str, commit: str) -> Dict[str, Any]:
    capture = captures / popup.BROWSER_DIR / round_name
    cases: Dict[str, Any] = {}
    files: List[Dict[str, str]] = []
    browser: Optional[Dict[str, Any]] = None
    for dpr_dir, panel, scale in DISPLAYS:
        a, b = (read_launch(capture, dpr_dir, panel, scale, launch) for launch in ("a", "b"))
        for one in (a, b):
            files.append({"path": one["path"], "sha256": one["sha256"]})
        key = {k: v for k, v in a.items() if k not in ("sha256", "path")}
        if key != {k: v for k, v in b.items() if k not in ("sha256", "path")}:
            raise ExtractError("%s %s: launch a reads %r and launch b reads %r" % (dpr_dir, panel, key, b))
        if browser not in (None, a["browser"]):
            raise ExtractError("the scales come from two browsers: %r and %r" % (browser, a["browser"]))
        browser = a["browser"]
        prove(key, scale, "%s/%s" % (dpr_dir, panel))
        cases[str(scale)] = {"border": key["border"], "ui": key["ui"], "popup_frame": key["popup_frame"],
                             "capture_case": {"panel": panel, "avail_css": key["avail_css"], "observed": key["observed"], "popup_observed": key["popup_observed"]}}
    return {
        "about": "The retail border, chrome and popup frame of the maximized window at scale 1.0 and 1.25, read from the 1920x1080 captures by scripts/extract_retail_window_formula.py; "
                 "tests/_retail_window_formula.py applies them to any work area. Never edited by hand.",
        "capture": {"round": round_name, "run": run_url, "retail_captures_commit": commit, "browser": browser},
        "files": files,
        "scales": cases,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--captures", required=True, type=Path)
    parser.add_argument("--round", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    try:
        text = popup.dumps(build(args.captures, args.round, args.run_url, args.commit))
    except ExtractError as exc:
        print("EXTRACTION FAILED: %s" % exc, file=sys.stderr)
        return 2
    if args.write:
        DATA_PATH.write_text(text, encoding="utf-8", newline="\n")
        print("wrote %s" % DATA_PATH)
        return 0
    if not DATA_PATH.is_file() or DATA_PATH.read_text(encoding="utf-8") != text:
        print("%s is not what the capture gives" % DATA_PATH, file=sys.stderr)
        return 1
    print("%s is what the capture gives" % DATA_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
