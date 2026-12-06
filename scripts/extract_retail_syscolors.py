#!/usr/bin/env python3
"""Writes ``surface.systemColors`` of the host-gate retail reference from the retail captures of the system colors, never typed.

The host gate (``scripts/ci_host_gate.py``) holds each leg's reading of every CSS system color keyword to the reading of RETAIL Firefox 159 on Windows. The reference it reads is
``scripts/host_gate/reference/firefox-159/dpr<x>.json.gz``; its item ``surface.systemColors`` (the computed ``color`` of an element given each keyword, light scheme: the way
``host_gate_page.html`` reads it) is written by this script from the retail captures of RetailCaptures, in the folder ``captures/firefox-159.0/<image>/syscolors/<date>``: ``result.json`` (the page's
whole reading, ``element.light.<keyword>.color``) and ``meta.json`` (the sha256 of every file of the capture, the browser).

Two captures at least are read, on different Windows builds (build 26100 and client build 26200), and they must agree on every keyword: a keyword the captures read two ways is refused, not chosen.
What is refused rather than filled in: a ``result.json`` whose sha256 is not the one ``meta.json`` lists; a capture that is not Windows (``navigator.platform`` Win32); a capture of another Firefox than the
reference's; a keyword of the reference that a capture does not read (a keyword Firefox refuses reads the element's own color, as on the page, and the captures must agree on that too). The CSS colors do not depend on the DPR, so the same values go into every ``dpr<x>.json.gz``; only
``surface.systemColors`` of each is written, and the key order of the reference is kept. The sources (folder, sha256 of ``result.json``, the browser's build and ``xul.dll`` sha256, the RetailCaptures commit) are recorded in
``scripts/host_gate/reference/firefox-159/syscolors-source.json``. One command regenerates both:

    python scripts/extract_retail_syscolors.py --capture <RetailCaptures>/captures/firefox-159.0/windows-server-2025/syscolors/2026-12-01 \\
        --capture <RetailCaptures>/captures/firefox-159.0/windows-11-arm/syscolors/2026-12-02 --commit <RetailCaptures commit> --write

and the same without ``--write`` compares the committed files with what the captures give (the check).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "scripts" / "host_gate" / "reference" / "firefox-159"
SOURCE_PATH = REFERENCE / "syscolors-source.json"
ITEM = "surface.systemColors"
FORMAT = "retail-syscolors/1"
FIREFOX = "159.0"
SCHEME = "light"


class ExtractError(Exception):
    """What the captures do not give, or give two ways: nothing is invented in its place."""


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_capture(folder: Path, keywords: List[str]) -> Dict[str, Any]:
    """One capture: its colors for ``keywords`` and its sources, after the checks of the capture against itself."""
    result_path, meta_path = folder / "result.json", folder / "meta.json"
    for path in (result_path, meta_path):
        if not path.is_file():
            raise ExtractError("missing %s" % path)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    listed = meta.get("files", {}).get("result.json", {}).get("sha256")
    if listed != sha256_of(result_path):
        raise ExtractError("%s is %s and meta.json lists %r: not the file the capture recorded" % (result_path, sha256_of(result_path), listed))
    if meta.get("format") != FORMAT or meta.get("firefox_version") != FIREFOX:
        raise ExtractError("%s: format %r, Firefox %r, not %r and %r: not the capture of the reference" % (meta_path, meta.get("format"), meta.get("firefox_version"), FORMAT, FIREFOX))
    result = json.loads(result_path.read_text(encoding="utf-8"))
    try:
        platform = result["env"]["platform"]
        scheme = result["element"][SCHEME]
    except (KeyError, TypeError) as exc:
        raise ExtractError("%s lacks %s: no retail value, none invented" % (result_path, exc))
    if platform != "Win32":
        raise ExtractError("%s: navigator.platform is %r, not Win32: not a Windows capture" % (result_path, platform))
    colors = {}
    for keyword in keywords:
        read = scheme.get(keyword)
        if not isinstance(read, dict) or not isinstance(read.get("color"), str) or not isinstance(read.get("accepted"), bool):
            raise ExtractError("%s: the keyword %r is %r in the capture: no retail value, none invented" % (result_path, keyword, read))
        # a keyword Firefox refuses (accepted false) leaves the element's own color: that is what the page reads, and what the reference holds
        colors[keyword] = (read["color"], read["accepted"])
    binaries = meta.get("binaries", {})
    return {"colors": colors, "source": {"folder": "captures/firefox-159.0/%s/syscolors/%s" % (folder.parent.parent.name, folder.name), "result_sha256": listed,
                                          "build_id": meta.get("build_id"), "xul_dll_sha256": binaries.get("xul_dll_sha256"),
                                          "firefox_exe_sha256": binaries.get("firefox_exe_sha256")}}


def build(captures: List[Path], reference_keywords: List[str], commit: str) -> Dict[str, Any]:
    """The values of ``surface.systemColors`` and their sources, from two captures that agree."""
    if len(captures) < 2:
        raise ExtractError("%d capture: the reference is read from two captures on two Windows builds that agree, not from one" % len(captures))
    read = [read_capture(folder, reference_keywords) for folder in captures]
    values = {}
    for keyword in reference_keywords:
        seen = [(r["source"]["folder"], r["colors"][keyword]) for r in read]
        if len({reading for _, reading in seen}) != 1:
            raise ExtractError("the captures read %s two ways: %s: none is chosen" % (keyword, "; ".join("%s %s" % (folder, reading) for folder, reading in seen)))
        values[keyword] = seen[0][1][0]
    return {"about": "Where surface.systemColors of dpr1.0.json.gz and dpr1.5.json.gz comes from: retail Firefox 159 on Windows, written by scripts/extract_retail_syscolors.py from these captures. Never edited by hand.",
            "retail_captures_commit": commit, "captures": [r["source"] for r in read], "values": values}


def _load(path: Path) -> Dict[str, Any]:
    return json.loads(gzip.decompress(path.read_bytes()))


def _dump(data: Dict[str, Any]) -> bytes:
    # the format of the existing reference: compact, UTF-8 as is; mtime 0 so the same content is the same bytes
    return gzip.compress(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), mtime=0)


def reference_files(reference: Path = REFERENCE) -> List[Path]:
    return sorted(reference.glob("dpr*.json.gz"))


def apply(reference: Path, source: Dict[str, Any]) -> Dict[Path, Dict[str, Any]]:
    """Each reference file as it is with ``surface.systemColors`` set from ``source['values']``, key order kept."""
    out = {}
    for path in reference_files(reference):
        data = _load(path)
        old = data["items"].get(ITEM)
        if old is None or list(old) != list(source["values"]):
            raise ExtractError("%s has no %s with the keywords of the captures" % (path, ITEM))
        data["items"][ITEM] = dict(source["values"])
        out[path] = data
    return out


def dumps(source: Dict[str, Any]) -> str:
    return json.dumps(source, indent=2) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--capture", required=True, action="append", type=Path, help="a folder of a syscolors capture in RetailCaptures (result.json and meta.json); two at least")
    parser.add_argument("--commit", required=True, help="the RetailCaptures commit the captures are in")
    parser.add_argument("--write", action="store_true", help="write the reference and its source file; without it they are compared with the captures")
    args = parser.parse_args(argv)
    try:
        first = _load(reference_files()[0])["items"][ITEM]
        source = build([c.resolve() for c in args.capture], list(first), args.commit)
        files = apply(REFERENCE, source)
    except ExtractError as exc:
        print("EXTRACTION FAILED: %s" % exc, file=sys.stderr)
        return 2
    if args.write:
        for path, data in files.items():
            path.write_bytes(_dump(data))
        SOURCE_PATH.write_text(dumps(source), encoding="utf-8", newline="\n")
        print("wrote %s and %s" % (", ".join(p.name for p in files), SOURCE_PATH.name))
        return 0
    stale = [p.name for p in files if _load(p) != files[p]]
    if not SOURCE_PATH.is_file() or SOURCE_PATH.read_text(encoding="utf-8") != dumps(source):
        stale.append(SOURCE_PATH.name)
    if stale:
        print("%s: not what the captures give" % ", ".join(stale), file=sys.stderr)
        return 1
    print("the reference is what the captures give")
    return 0


if __name__ == "__main__":
    sys.exit(main())
