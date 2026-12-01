#!/usr/bin/env python3
"""Extracts, from a retail capture of the window geometry, the sizes retail Firefox gives a popup opened from a maximized main window, into ci/retail-popup-sizes.json.

The e2e test ``tests/test_a_popup_reads_the_retail_sizes_of_a_maximized_main_window_e2e.py`` compares what a popup reads with what RETAIL Firefox 159 on Windows read. Those numbers were a table typed
by hand, and one was wrong (outer width 514 at scale 1.5, the value of 1.25; retail read 515). They are therefore read from the capture, never typed:

  * ``<round>/<dpr>/<panel>/<launch>/raw.json``, step ``popup_sizes``, variant by variant (one variant per feature string; the variant says which string it is in ``features``): the popup at
    one second after its load (``at_1s``: inner, outer, ``screenX``/``screenY``) and the visual viewport at ``load`` (``early.load``). Launch ``a`` is the one extracted; launch ``b`` (a second
    launch of the same display case) must give the same values, or the extraction fails: a value the two launches disagree on is not a value.
  * ``captures/WINDOW_GEOMETRY_POPUP_FRAME.csv`` (when given): its rows of step ``popup`` (``width=500,height=400``, launch ``a``, every round) must give the inner, outer and screen position that
    ``popup_sizes`` gives for the same string, or the extraction fails.

The file records the round, the browser (version, build id, installer sha256), the sha256 of every raw.json and of the CSV that were read. The wrapper's CI has no capture, so the tests read the
committed file and this module's functions are tested on a small sample (tests/test_the_retail_popup_sizes_are_extracted_from_the_capture_not_typed.py). One command regenerates the file:

    python scripts/extract_retail_popup_sizes.py --captures <RetailCaptures>/captures --round 2026-12-01-window-geometry-r12 --run-url <url of the run> --commit <RetailCaptures commit> --write

and the same without ``--write`` compares the committed file with what the capture gives (the check).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "ci" / "retail-popup-sizes.json"

BROWSER_DIR = "firefox-159.0/github-runner"
CSV_NAME = "WINDOW_GEOMETRY_POPUP_FRAME.csv"
#: The four display cases, in the order of their scale: (folder of the dpr, panel, scale).
DISPLAYS = (("dpr1", "1920x1080", 1.0), ("dpr1.25", "1920x1080", 1.25), ("dpr1.5", "1920x1080", 1.5), ("dpr2", "1600x1200", 2.0))
#: The feature strings the e2e test opens popups with (the tab, ``''``, is not a popup).
FEATURES = ("width=500,height=400", "popup", "width=500", "height=400", "width=300,height=200", "width=800,height=600", "left=100,top=100", "left=5000,top=5000")


class ExtractError(Exception):
    """What the capture does not give, or gives two ways: nothing is invented in its place."""


def case_id(panel: str, scale: float) -> str:
    return "%s-dpr%s" % (panel, scale)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def variants_of(raw: Dict[str, Any], where: str) -> Dict[str, Dict[str, Any]]:
    """``{features: variant}`` of the step ``popup_sizes`` of one raw.json."""
    try:
        found = raw["steps"]["popup_sizes"]["variants"]
    except (KeyError, TypeError):
        raise ExtractError("%s has no step popup_sizes with variants" % where)
    return {v["features"]: v for v in found.values() if isinstance(v, dict) and "features" in v}


def reading(variant: Dict[str, Any], where: str) -> Dict[str, Any]:
    """What retail read for one variant: inner, outer, screen (one second after the load) and the visual viewport height (at ``load``)."""
    try:
        at, load = variant["at_1s"], variant["early"]["load"]
        return {
            "inner": [at["innerWidth"], at["innerHeight"]],
            "outer": [at["outerWidth"], at["outerHeight"]],
            "screen": [at["screenX"], at["screenY"]],
            "vv_height": load["visualViewportHeight"],
        }
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s: the variant lacks %s" % (where, exc))


def extract_display(capture: Path, dpr_dir: str, panel: str, scale: float) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, str]], Dict[str, Any]]:
    """The readings of one display case, from launch ``a``, checked against launch ``b``; the files read; the browser they come from."""
    files, per_launch, meta = [], {}, {}
    for launch in ("a", "b"):
        path = capture / dpr_dir / panel / launch / "raw.json"
        if not path.is_file():
            raise ExtractError("missing %s" % path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("dpr_asked") != scale:
            raise ExtractError("%s asks scale %r, not %r" % (path, raw.get("dpr_asked"), scale))
        found = variants_of(raw, str(path))
        per_launch[launch] = {}
        for features in FEATURES:
            if features not in found:
                raise ExtractError("%s has no popup_sizes variant for %r: no retail value, none invented" % (path, features))
            per_launch[launch][features] = reading(found[features], "%s %r" % (path, features))
        files.append({"path": "%s/%s/%s/raw.json" % (dpr_dir, panel, launch), "sha256": sha256_of(path)})
        meta[launch] = {"firefox_version": raw["firefox_version"], "build_id": raw["build_id"], "installer_sha256": raw["installer_sha256"]}
    for features in FEATURES:
        if per_launch["a"][features] != per_launch["b"][features]:
            raise ExtractError("%s %s %r: launch a reads %r and launch b reads %r" % (dpr_dir, panel, features, per_launch["a"][features], per_launch["b"][features]))
    if meta["a"] != meta["b"]:
        raise ExtractError("%s %s: the two launches are not the same browser: %r" % (dpr_dir, panel, meta))
    return per_launch["a"], files, meta["a"]


def check_csv(csv_path: Path, cases: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
    """Every ``popup`` row of launch ``a`` of the CSV (``width=500,height=400``, every round) agrees with the extracted reading of the same display case."""
    seen = 0
    with csv_path.open(encoding="utf-8", newline="") as handle:
        for number, row in enumerate(csv.DictReader(handle), start=2):
            if row["step"] != "popup" or row["launch"] != "a":
                continue
            panel = row["path"].split("/")[-3]
            case = case_id(panel, float(row["dpr_asked"]))
            got = cases.get(case, {}).get(row["features"])
            if got is None:
                raise ExtractError("%s row %d: no extracted reading for %s, %r" % (csv_path.name, number, case, row["features"]))
            seen += 1
            have = {"inner": [int(row["innerWidth"]), int(row["innerHeight"])], "outer": [int(row["outerWidth"]), int(row["outerHeight"])], "screen": [int(row["screenX"]), int(row["screenY"])]}
            for key, value in have.items():
                if got[key] != value:
                    raise ExtractError("%s row %d (%s, %r): %s is %r in the CSV and %r in popup_sizes" % (csv_path.name, number, case, row["features"], key, value, got[key]))
    if not seen:
        raise ExtractError("%s has no popup row of launch a" % csv_path.name)


def build(captures: Path, round_name: str, run_url: str, commit: str) -> Dict[str, Any]:
    capture = captures / BROWSER_DIR / round_name
    cases: Dict[str, Dict[str, Dict[str, Any]]] = {}
    files: List[Dict[str, str]] = []
    browser: Optional[Dict[str, Any]] = None
    for dpr_dir, panel, scale in DISPLAYS:
        readings, read, meta = extract_display(capture, dpr_dir, panel, scale)
        if browser not in (None, meta):
            raise ExtractError("the display cases come from two browsers: %r and %r" % (browser, meta))
        browser = meta
        cases[case_id(panel, scale)] = readings
        files.extend(read)
    csv_path = captures / CSV_NAME
    check_csv(csv_path, cases)
    return {
        "about": "What retail Firefox reads in a popup opened from a maximized main window, per display case and feature string, extracted by scripts/extract_retail_popup_sizes.py. Never edited by hand.",
        "capture": {"round": round_name, "run": run_url, "retail_captures_commit": commit, "browser": browser},
        "files": files,
        "csv_checked": {"path": CSV_NAME, "sha256": sha256_of(csv_path)},
        "cases": cases,
    }


def dumps(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=False) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--captures", required=True, type=Path, help="the captures folder of RetailCaptures")
    parser.add_argument("--round", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--commit", required=True, help="the RetailCaptures commit the round is in")
    parser.add_argument("--write", action="store_true", help="write ci/retail-popup-sizes.json; without it the committed file is compared with the capture")
    args = parser.parse_args(argv)
    try:
        text = dumps(build(args.captures, args.round, args.run_url, args.commit))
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
