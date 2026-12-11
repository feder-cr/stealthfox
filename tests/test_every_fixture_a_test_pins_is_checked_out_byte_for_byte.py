"""A fixture whose exact bytes a test pins is checked out byte for byte on every OS, so `.gitattributes` marks it `-text` (or `binary`, or `eol=lf`).

A Windows checkout with core.autocrlf=true hands a text fixture over with CRLF: its sha256, or a byte comparison with what a script writes, is then red on Windows and green on Linux.
The set of pinned fixtures is read, not remembered:
* every `sources.json` the repository tracks is a hash table, one entry per file of its own folder;
* `ci/security-state.pin.json` names the file it hashes;
* the rows of `tests/vendor/README.md` name each bundle with its sha256;
* the files below in PINNED_BY_BYTES are compared byte for byte (or hashed through a header) by the test named beside them.
A test that hashes a file it reads (`sha256(... .read_bytes())`) has to be in HASHING_TESTS, so a new pin cannot be added without a decision about where its fixture comes from.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
ME = Path(__file__).name
ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|.*\|\s*`[0-9a-f]{64}`\s*\|", re.MULTILINE)
HASHES_A_FILE = re.compile(r"sha256\(.*read_bytes\(\)")

# Fixtures compared byte for byte, or hashed through a header, by a test: path -> the test that holds it.
PINNED_BY_BYTES = {
    "ci/persona-seeds.json": "tests/test_persona_cover.py",
    "tests/gates/wire_method_debt.json": "tests/test_every_wire_method_is_served_or_refused.py",
    "ci/py-lock/gate.in": "tests/test_the_gate_lock_follows_the_sources.py",
    "ci/py-lock/gate.txt": "tests/test_the_gate_lock_follows_the_sources.py",
    "tests/data/password_mask_page.html": "tests/test_the_retail_password_mask_width_is_extracted_from_the_capture_not_typed.py",
    "tests/data/ab_host_linux/diff-47107160488.json": "tests/test_ab_host.py",
    "scripts/ci_differences_have_a_stock_test.py": "tests/test_differences_have_a_stock_test.py",
}

# Every test file that hashes a file it reads, and where its fixtures come from.
HASHING_TESTS = {
    "test_ci_lab_security_state.py": "ci/security-state.pin.json names the file",
    "test_known_mozilla_defects_in_crash_evidence.py": "sources.json beside the evidence",
    "test_the_vendored_bundles_are_listed_with_their_hash.py": "the rows of tests/vendor/README.md",
    "test_differences_have_a_stock_test.py": "scripts/ci_differences_have_a_stock_test.py, the copy of the core's reference script, whose sha256 the test pins (PINNED_BY_BYTES, `-text` in .gitattributes)",
    "test_ci_published_set.py": "a wheel the test builds in tmp_path: no fixture of the repository",
    "test_the_retail_password_mask_width_is_extracted_from_the_capture_not_typed.py": "tests/data/password_mask_page.html, the page of the retail capture (PINNED_BY_BYTES, `-text` in .gitattributes); the capture itself is built in tmp_path",
    "test_the_retail_popup_moves_and_resizes_are_extracted_from_the_capture_not_typed.py": "files the test builds in tmp_path (a small capture and its meta.json): no fixture of the repository",
    "test_the_host_gate_system_colors_are_extracted_from_the_retail_captures_not_typed.py": "files the test builds in tmp_path (two small captures with their result.json and meta.json): no fixture of the repository",
}


def tracked(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", *patterns], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def pinned_fixtures() -> dict[str, str]:
    """path -> what pins it, for every fixture of the repository whose bytes a test pins."""
    found = dict(PINNED_BY_BYTES)
    for table in tracked("sources.json", "**/sources.json"):
        folder = Path(table).parent.as_posix()
        for name in json.loads((ROOT / table).read_text(encoding="utf-8")):
            found[(folder + "/" + name) if folder != "." else name] = table
    pin = json.loads((ROOT / "ci" / "security-state.pin.json").read_text(encoding="utf-8"))
    found[pin["file"]] = "ci/security-state.pin.json"
    for name in ROW.findall((ROOT / "tests" / "vendor" / "README.md").read_text(encoding="utf-8")):
        found["tests/vendor/" + name] = "tests/vendor/README.md"
    return found


def not_byte_exact(paths: list[str], cwd: Path = ROOT) -> list[str]:
    """One line per path that a checkout may rewrite: git's `text` attribute is not unset (`-text`, `binary`) and `eol` is not `lf`."""
    out = subprocess.run(["git", "check-attr", "text", "eol", "--", *paths], cwd=cwd, capture_output=True, text=True, check=True).stdout
    attrs: dict[str, dict[str, str]] = {}
    for line in out.splitlines():
        path, name, value = line.rsplit(": ", 2)
        attrs.setdefault(path, {})[name] = value
    return ["%s: text is %r, eol is %r: add `%s -text` to .gitattributes" % (p, a["text"], a["eol"], p)
            for p, a in sorted(attrs.items()) if not (a["text"] == "unset" or a["eol"] == "lf")]


def test_every_fixture_whose_bytes_a_test_pins_is_not_converted_by_a_checkout():
    pins = pinned_fixtures()
    missing = [p for p in sorted(pins) if not (ROOT / p).is_file()]
    assert not missing, "pinned by %s, and not a file: %s" % ({pins[p] for p in missing}, missing)
    assert not_byte_exact(sorted(pins)) == []


def test_the_pinned_fixtures_include_the_defects_evidence_and_its_matcher():
    pins = pinned_fixtures()
    assert pins["tests/data/known_mozilla_defects/gdb-core.FSBroker14298.14187.1796087906.txt"] == "tests/data/known_mozilla_defects/sources.json"
    assert pins["tests/data/known_mozilla_defects/ci_mozilla_defects.py.txt"] == "tests/data/known_mozilla_defects/sources.json"
    assert "tests/vendor/bot-detector-2.0.0.esm.js" in pins and "ci/security-state/securitystate-result.json" in pins


def test_every_test_that_hashes_a_file_it_reads_is_listed():
    hashing = {p.name for folder in (ROOT / "tests", ROOT / "tests" / "unit") for p in folder.glob("test_*.py")
               if p.name != ME and HASHES_A_FILE.search(p.read_text(encoding="utf-8"))}
    assert hashing == set(HASHING_TESTS), "tests that hash a file and are not in HASHING_TESTS (or listed and no longer hashing): %s" % sorted(hashing ^ set(HASHING_TESTS))


def test_a_pinned_fixture_without_its_line_is_red_and_named(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "evidence.txt").write_bytes(b"a\nb\n")
    assert not_byte_exact(["data/evidence.txt"], tmp_path) == [
        "data/evidence.txt: text is 'unspecified', eol is 'unspecified': add `data/evidence.txt -text` to .gitattributes"]
    (tmp_path / ".gitattributes").write_text("data/** -text\n", encoding="utf-8")
    assert not_byte_exact(["data/evidence.txt"], tmp_path) == []
    (tmp_path / ".gitattributes").write_text("data/** text eol=lf\n", encoding="utf-8")
    assert not_byte_exact(["data/evidence.txt"], tmp_path) == []
    (tmp_path / ".gitattributes").write_text("data/** text\n", encoding="utf-8")
    assert len(not_byte_exact(["data/evidence.txt"], tmp_path)) == 1
