"""The extractor of the chrome names reads methods, attributes, constants, members of ``Window`` and dictionaries from a small IDL and WebIDL, and records what it read.

``scripts/extract_mozilla_chrome_api.py`` writes ``ci/mozilla-chrome-api.json`` from Mozilla's sources, which the wrapper's CI does not have: the test that scans the chrome calls of the tests
(``test_the_chrome_calls_of_the_tests_exist_in_firefox.py``) trusts the file, so the extractor is checked here on samples that carry what a real file carries: comments with the names of
other members, multi-line signatures, ``[attributes]`` before and inside a member, a preprocessor line, a dictionary with a parent, a ``partial interface``, and a line of ours. No browser, no source tree.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import extract_mozilla_chrome_api as ex  # noqa: E402

pytestmark = pytest.mark.unit

IDL = """
/* the interface; a comment that names void notAMethod(); and const long NOT_A_CONSTANT = 1; */
[scriptable, uuid(11111111-2222-3333-4444-555555555555)]
interface nsIOther : nsISupports {
  void otherMethod();
};

[scriptable, uuid(aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee)]
interface nsIDOMWindowUtils : nsISupports {
  // void commentedOut();
  const long MODIFIER_ALT = 0x0001;
  const unsigned long LONG_ONE = 1;
  readonly attribute float displayDPI;
  attribute boolean paintFlashing;
#ifdef XP_WIN
  void windowsOnly();
#endif
  [can_run_script]
  void sendWheelEvent(in float aX,
                      in float aY,
                      [optional] in nsISynthesizedEventCallback aCallback);
  [implicit_jscontext] DOMRect toScreenRectInCSSUnits(in float aX, in float aY);
};
"""
OURS_IDL = IDL.replace("  void windowsOnly();", "  void windowsOnly();\n  [can_run_script] void jugglerSend(in AString aType);  // STEALTH-HOOK(automation/input)")

WEBIDL = """
interface Window : EventTarget {
  readonly attribute WindowProxy window;
};
dictionary SynthesizeEventData {
  unsigned long identifier = 0;
  float pressure;
};
dictionary SynthesizeMouseEventData : SynthesizeEventData {
  // long ghost;
  long button = 0;
  required long clickCount;
  short inputSource = 1;
};
dictionary SynthesizeMouseEventOptions {
  boolean toWindow = false;
};
partial interface Window {
  /** undefined notThis(); */
  undefined scrollByLines(long numLines, optional ScrollOptions options = {});
  [ChromeOnly, Throws]
  boolean synthesizeMouseEvent(DOMString type, float offsetX, float offsetY,
                               optional SynthesizeMouseEventData mouseEventData = {},
                               optional SynthesizeMouseEventOptions options = {},
                               optional VoidFunction callback);
  [ChromeOnly] readonly attribute boolean chromeFlag;
};
interface WindowOrWorkerGlobalScope { undefined notWindow(); };
"""
OURS_WEBIDL = WEBIDL.replace("  short inputSource = 1;", "  short inputSource = 1;\n  double latency = 0;  // STEALTH-HOOK(fingerprint/input/latency)")


def test_window_utils_reads_methods_attributes_and_constants_of_that_interface_only():
    got = ex.window_utils(IDL)
    assert got["methods"] == ["sendWheelEvent", "toScreenRectInCSSUnits", "windowsOnly"], got
    assert got["attributes"] == ["displayDPI", "paintFlashing"], got
    assert got["constants"] == ["LONG_ONE", "MODIFIER_ALT"], got


def test_window_reads_members_of_the_interface_and_its_partial_with_signature_and_chrome_only():
    got = ex.window(WEBIDL)
    assert sorted(got["methods"]) == ["scrollByLines", "synthesizeMouseEvent"], got["methods"]
    assert sorted(got["attributes"]) == ["chromeFlag", "window"], got["attributes"]
    assert got["methods"]["synthesizeMouseEvent"]["chrome_only"] is True
    assert got["methods"]["scrollByLines"]["chrome_only"] is False
    assert got["attributes"]["chromeFlag"]["chrome_only"] is True
    assert got["methods"]["synthesizeMouseEvent"]["params"] == [
        ["type", "DOMString"], ["offsetX", "float"], ["offsetY", "float"],
        ["mouseEventData", "SynthesizeMouseEventData"], ["options", "SynthesizeMouseEventOptions"], ["callback", "VoidFunction"]]


def test_dictionaries_carry_the_fields_of_their_parents_and_not_those_of_comments():
    got = ex.window(WEBIDL)["dictionaries"]
    assert got["SynthesizeMouseEventData"] == ["button", "clickCount", "identifier", "inputSource", "pressure"], got
    assert got["SynthesizeMouseEventOptions"] == ["toWindow"], got


def test_what_is_only_in_our_tree_is_separated_from_what_is_in_mozillas():
    mozilla, ours = ex.extract(IDL, WEBIDL), ex.extract(OURS_IDL, OURS_WEBIDL)
    only = ex.only_in_ours(mozilla, ours)
    assert only["window_utils"] == {"methods": ["jugglerSend"], "attributes": [], "constants": []}, only
    assert only["window"]["dictionaries"] == {"SynthesizeMouseEventData": ["latency"]}, only
    assert only["window"]["methods"] == [] and only["window"]["attributes"] == [], only
    assert ex.only_in_ours(mozilla, mozilla) == {"window_utils": {"methods": [], "attributes": [], "constants": []}, "window": {"methods": [], "attributes": [], "dictionaries": {}}}


def _repo(path: Path, idl: str, webidl: str, tag: str) -> None:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@users.noreply.github.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@users.noreply.github.com", "PATH": __import__("os").environ["PATH"]}
    for rel, text in ((ex.WINDOW_UTILS_IDL, idl), (ex.WINDOW_WEBIDL, webidl)):
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"], ["tag", tag]):
        subprocess.run(["git", "-C", str(path)] + cmd, check=True, env=env, capture_output=True)


def test_the_file_records_the_path_the_tag_the_commit_and_the_sha256_of_what_was_read(tmp_path):
    _repo(tmp_path / "m", IDL, WEBIDL, "FIREFOX_1_0_RELEASE")
    _repo(tmp_path / "o", OURS_IDL, OURS_WEBIDL, "ours")
    data = ex.build(tmp_path / "m", "FIREFOX_1_0_RELEASE", tmp_path / "o", "ours")
    assert data["mozilla"]["ref"] == "FIREFOX_1_0_RELEASE" and len(data["mozilla"]["commit"]) == 40
    assert data["mozilla"]["files"] == [
        {"path": ex.WINDOW_UTILS_IDL, "sha256": hashlib.sha256(IDL.encode()).hexdigest()},
        {"path": ex.WINDOW_WEBIDL, "sha256": hashlib.sha256(WEBIDL.encode()).hexdigest()}]
    assert data["ours"]["files"][0]["sha256"] == hashlib.sha256(OURS_IDL.encode()).hexdigest()
    assert data["mozilla"]["window_utils"]["methods"] == ["sendWheelEvent", "toScreenRectInCSSUnits", "windowsOnly"]
    assert data["ours"]["window_utils"]["methods"] == ["jugglerSend"]


def test_a_source_that_is_not_at_the_tag_is_an_error_not_an_empty_file(tmp_path):
    _repo(tmp_path / "m", IDL, WEBIDL, "FIREFOX_1_0_RELEASE")
    with pytest.raises(subprocess.CalledProcessError):
        ex.build(tmp_path / "m", "FIREFOX_2_0_RELEASE", tmp_path / "m", "FIREFOX_1_0_RELEASE")
