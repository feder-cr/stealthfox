"""The wrapper's own list of known Mozilla defects (ci/mozilla-defects.json) is a list the core's matcher accepts, and it names the crash the A/A control of the A/B oracle met.

The matcher is the copy of the core's main beside the evidence (tests/data/known_mozilla_defects/, with its sha256 in `sources.json`); the tests do not use the network. The record
of the crash is built from the real gdb text of the core that run 46539190316 left: the `FSBroker` thread of a `-backgroundtask` process at its exit.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci_crash_evidence as crash  # noqa: E402

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data" / "known_mozilla_defects"
CORE = "core.FSBroker14298.14187.1796087906"


@pytest.fixture()
def matcher(tmp_path):
    path = tmp_path / "ci_mozilla_defects.py"
    path.write_bytes((DATA / "ci_mozilla_defects.py.txt").read_bytes())
    spec = importlib.util.spec_from_file_location("ci_mozilla_defects_copy", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.path = path
    return module


def the_crash() -> dict:
    return crash.crash_record((DATA / "gdb-core.FSBroker14298.14187.1796087906.txt").read_text(encoding="utf-8"), CORE, None, 1796087900.0)


def test_the_list_is_a_list_the_matchers_check_accepts_for_the_engine_it_was_seen_on(matcher):
    rows = matcher.load(ROOT / "ci" / "mozilla-defects.json")
    assert matcher.problems(rows, "159.0") == [] and matcher.problems(rows, "159.0.1") == []
    assert matcher.problems(rows, "160.0"), "the port that moves the engine re-justifies the row or drops it"


def test_the_list_holds_d31_and_names_no_frame_because_the_top_frames_depend_on_the_runner(matcher):
    rows = matcher.load(ROOT / "ci" / "mozilla-defects.json")
    assert [row["id"] for row in rows] == ["D31"]
    signature = rows[0]["signature"]
    assert signature == {"process": "backgroundtask", "phase": ["run", "exit"], "thread": "FSBroker",
                         "reason": "MOZ_CRASH(mozilla::detail::MutexImpl::mutexLock: pthread_mutex_lock failed)"}
    assert rows[0]["firefox"] == {"from": "159.0", "to": "159.*"} and rows[0]["seen"].endswith("/actions/runs/46539190316/job/142310624770")


def test_the_crash_of_the_real_core_matches_d31_and_no_other_core_does(matcher):
    rows = matcher.load(ROOT / "ci" / "mozilla-defects.json")
    assert matcher.match(rows, "159.0", the_crash())["id"] == "D31"
    for change in ({"thread": "Socket Thread"}, {"phase": "startup"}, {"process": "gpu"}, {"reason": "MOZ_CRASH(x)"}):
        assert matcher.match(rows, "159.0", dict(the_crash(), **change)) is None


def test_the_a_a_judges_the_core_of_d31_with_the_list_of_the_wrapper_and_is_not_red(matcher, tmp_path, monkeypatch):
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / "application.ini").write_text("[App]\nVersion=159.0\n", encoding="utf-8")
    monkeypatch.setenv(crash.MATCHER_ENV, str(matcher.path))
    launch = {"n": 9, "label": {"seed": 63, "dpr": 1.5, "launch": "ab-visit"}, "returncode": 0, "cores": [CORE, CORE], "dmp": [],
              "crash_records": [{"core": CORE, "record": the_crash()}]}
    notes: list = []
    assert crash.exit_problems([launch], "firefox-70-again", False, notes=notes, measurements_complete=True, binary=str(engine / "firefox")) == []
    assert len(notes) == 1 and notes[0].startswith("known Mozilla defect D31 (not filed): ")
    assert crash.DEFECTS_LIST == ROOT / "ci" / "mozilla-defects.json"
    lines = crash.exit_problems([launch], "firefox-70-again", False, notes=[], measurements_complete=False, missing=["no dump of dpr1.0_seed64"], binary=str(engine / "firefox"))
    assert lines and "the crash matched D31" in "\n".join(lines) and "no dump of dpr1.0_seed64" in "\n".join(lines)
    assert json.loads((ROOT / "ci" / "mozilla-defects.json").read_text(encoding="utf-8"))[0]["id"] == "D31"


def test_the_crash_the_oracle_dated_in_run_is_d31_too(matcher):
    """The background task ends by itself while the browser runs: the A/A of run 47700941455 (playwright PR 601) recorded the same FSBroker crash with phase
    `run`, the core's own exit dated against the browser's close. D31 names both phases; a crash at startup is still no D31."""
    rows = matcher.load(ROOT / "ci" / "mozilla-defects.json")
    assert matcher.match(rows, "159.0", dict(the_crash(), phase="run"))["id"] == "D31"
    assert matcher.match(rows, "159.0", dict(the_crash(), phase="startup")) is None
