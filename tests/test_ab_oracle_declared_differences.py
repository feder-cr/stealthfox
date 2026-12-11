"""The page oracle's declared differences (ci/ab-oracle-expected.json), judged against the runs of the engine's final candidate (run 46227711139 and candidate run 46792115974, Linux and Windows).

That run's A/B was red on 24 differences per system, all of them the bar of the main window above the content: seed 6 at 1.25 (106 device px as retail Firefox 159 measures it,
the published engine's core said 107) and seed 63 at 1.5 (the compact density that retail picks by itself under 720 CSS px, 73 CSS px instead of the normal 85). The DIFF lines
of that run are the data below, the same on both systems. The judge allows a difference only when a row of the file matches it exactly, is red on any other, red on a row that
does not show (stale), and never applies the rows to the A/A.

The A/B of run 46792115974 was red on 12 more differences per system, the same on both: the system colors Highlight and SelectedItem, rgb(0, 120, 215) on the published engine
and rgb(0, 120, 212) on the candidate, which is what retail Firefox 159 reads on Windows 11 builds 26100 and 26200.

The rows of those runs are kept in tests/data as the data of those runs; the live file holds the differences of the next release, empty when the published engine
already has them.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci_ab_oracle as ab  # noqa: E402
import ci_host_gate as gate  # noqa: E402

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "ci" / "ab-oracle-expected.json"  # the live file: the differences of the next release
RUN_ROWS = ROOT / "tests" / "data" / "ab_oracle_expected_runs_46227711139_46792115974.json"  # the rows of runs 46227711139 and 46792115974, as recorded
SMALL = {1.0: 3, 1.25: 3, 1.5: 3}

#: The 24 DIFF lines of the A/B of both systems in run 46227711139 (identical on Linux and Windows).
TODAY = """\
DIFF seed 6 dpr 1.25 leaf state.after_fullscreen.events.mousemove: firefox-70 [[0, 86], [0, 85]] | candidate [[0, 85], [0, 84]]
DIFF seed 6 dpr 1.25 leaf state.after_fullscreen.innerHeight: firefox-70 730 | candidate 731
DIFF seed 6 dpr 1.25 leaf state.after_fullscreen.mozInnerScreenY: firefox-70 85.5999984741211 | candidate 84.80000305175781
DIFF seed 6 dpr 1.25 leaf state.normal.events.mousemove: firefox-70 [[0, 86], [0, 85]] | candidate [[0, 85], [0, 84]]
DIFF seed 6 dpr 1.25 leaf state.normal.innerHeight: firefox-70 730 | candidate 731
DIFF seed 6 dpr 1.25 leaf state.normal.mozInnerScreenY: firefox-70 85.5999984741211 | candidate 84.80000305175781
DIFF seed 6 dpr 1.25 leaf surface.visualViewport.height: firefox-70 730.4000244140625 | candidate 731.2000122070312
DIFF seed 6 dpr 1.25 leaf surface.window.innerHeight: firefox-70 730 | candidate 731
DIFF seed 6 dpr 1.25 leaf surface.window.mozInnerScreenY: firefox-70 85.5999984741211 | candidate 84.80000305175781
DIFF seed 63 dpr 1.5 leaf state.after_fullscreen.events.click: firefox-70 [[0, 85]] | candidate [[0, 73]]
DIFF seed 63 dpr 1.5 leaf state.after_fullscreen.events.mousedown: firefox-70 [[0, 85]] | candidate [[0, 73]]
DIFF seed 63 dpr 1.5 leaf state.after_fullscreen.events.mousemove: firefox-70 [[0, 85], [0, 84]] | candidate [[0, 73], [0, 72]]
DIFF seed 63 dpr 1.5 leaf state.after_fullscreen.events.mouseup: firefox-70 [[0, 85]] | candidate [[0, 73]]
DIFF seed 63 dpr 1.5 leaf state.after_fullscreen.innerHeight: firefox-70 587 | candidate 599
DIFF seed 63 dpr 1.5 leaf state.after_fullscreen.mozInnerScreenY: firefox-70 84.66666412353516 | candidate 72.66666412353516
DIFF seed 63 dpr 1.5 leaf state.normal.events.click: firefox-70 [[0, 85]] | candidate [[0, 73]]
DIFF seed 63 dpr 1.5 leaf state.normal.events.mousedown: firefox-70 [[0, 85]] | candidate [[0, 73]]
DIFF seed 63 dpr 1.5 leaf state.normal.events.mousemove: firefox-70 [[0, 85], [0, 84]] | candidate [[0, 72], [0, 73]]
DIFF seed 63 dpr 1.5 leaf state.normal.events.mouseup: firefox-70 [[0, 85]] | candidate [[0, 73]]
DIFF seed 63 dpr 1.5 leaf state.normal.innerHeight: firefox-70 587 | candidate 599
DIFF seed 63 dpr 1.5 leaf state.normal.mozInnerScreenY: firefox-70 84.66666412353516 | candidate 72.66666412353516
DIFF seed 63 dpr 1.5 leaf surface.visualViewport.height: firefox-70 587.3333129882812 | candidate 599.3333129882812
DIFF seed 63 dpr 1.5 leaf surface.window.innerHeight: firefox-70 587 | candidate 599
DIFF seed 63 dpr 1.5 leaf surface.window.mozInnerScreenY: firefox-70 84.66666412353516 | candidate 72.66666412353516
"""
#: The 12 DIFF lines of the A/B of both systems in candidate run 46792115974 (identical on Linux and Windows), the ones left once the rows above were declared.
COLORS = """DIFF seed 0 dpr 1.0 leaf relaunch.surface.systemColors.Highlight: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 0 dpr 1.0 leaf relaunch.surface.systemColors.SelectedItem: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 0 dpr 1.0 leaf surface.systemColors.Highlight: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 0 dpr 1.0 leaf surface.systemColors.SelectedItem: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 2 dpr 1.0 leaf surface.systemColors.Highlight: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 2 dpr 1.0 leaf surface.systemColors.SelectedItem: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 4 dpr 1.0 leaf surface.systemColors.Highlight: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 4 dpr 1.0 leaf surface.systemColors.SelectedItem: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 6 dpr 1.25 leaf surface.systemColors.Highlight: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 6 dpr 1.25 leaf surface.systemColors.SelectedItem: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 63 dpr 1.5 leaf surface.systemColors.Highlight: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
DIFF seed 63 dpr 1.5 leaf surface.systemColors.SelectedItem: firefox-70 "rgb(0, 120, 215)" | candidate "rgb(0, 120, 212)"
"""
_LINE = re.compile(r"^DIFF seed (\d+) dpr ([\d.]+) leaf (\S+): firefox-70 (.*) \| candidate (.*)$")
DIFFS = [(int(m[1]), float(m[2]), m[3], json.loads(m[4]), json.loads(m[5])) for m in map(_LINE.match, (TODAY + COLORS).splitlines())]
#: The visits those runs made (seeds 0, 2, 4, 6 and 63, each at its own DPR), read from their recorded DIFF lines, not from the live ci/persona-seeds.json: the set of the
#: next run changes with the core's pool, the data of these runs does not. Every visit of a run has its systemColors lines, so none is missing from the lines.
RUN_VISITS = tuple(sorted({(dpr, seed) for seed, dpr, _leaf, _published, _candidate in DIFFS}, key=lambda visit: visit[1]))


def _put(items: dict, leaf: str, value) -> None:
    node = items
    *path, last = leaf.split(".")
    for name in path:
        node = node.setdefault(name, {})
    node[last] = value


def _visit(seed: int, side: int | None) -> dict:
    """What the page dumped in one visit: leaves that do not move, and, for the two seeds of the run, the leaves of today's differences with the value of one side (0 the published
    engine, 1 the candidate)."""
    items = {"surface": {"navigator": {"hardwareConcurrency": 8, "language": "en-US"}, "screen": {"width": 1920, "height": 1080}}, "text": {"fonts": ["Arial", "Segoe UI"]}}
    for s, dpr, leaf, published, candidate in DIFFS:
        if s == seed and not leaf.startswith(gate.RELAUNCH):  # a relaunch leaf is the second launch's copy of the first one's, made below
            _put(items, leaf, (published, candidate)[side])
    if seed == ab.RELAUNCH_SEED:
        items.update(copy.deepcopy(gate.relaunch_items(items)))
    return items


def dumps(side: int) -> dict:
    return {(dpr, seed): _visit(seed, side) for dpr, seed in RUN_VISITS}


def rows(os_name: str) -> list:
    return [r for r in ab.load_expected(RUN_ROWS) if r["os"] == os_name]


@pytest.fixture(autouse=True)
def small_floor(monkeypatch):
    monkeypatch.setattr(ab, "MIN_LEAVES", SMALL)


def judge(published, candidate, os_name="linux", declared=None, expected=RUN_VISITS):
    return ab.judge(published, candidate, [], expected=expected, declared=declared, os_name=os_name)


# -
# Today's run, as data.

@pytest.mark.parametrize("os_name", ["linux", "windows"])
def test_the_old_judge_is_red_on_the_36_differences_of_the_runs_and_the_new_one_is_green_with_the_rows(os_name):
    without = judge(dumps(0), dumps(1))
    assert without["verdict"] == "red" and len(without["differences"]) == 36
    assert {(d["seed"], d["dpr"], d["leaf"], json.dumps(d["a"]), json.dumps(d["b"])) for d in without["differences"]} == {(s, d, leaf, json.dumps(p), json.dumps(c)) for s, d, leaf, p, c in DIFFS}
    report = judge(dumps(0), dumps(1), os_name, declared=ab.load_expected(RUN_ROWS))
    assert report["verdict"] == "green", report["problems"]
    assert len(report["declared"]) == 36 and report["differences"] == [] and report["stale"] == []


def test_the_file_has_a_row_per_os_seed_and_leaf_of_the_run_with_its_two_values_and_exactly_the_keys():
    document = json.loads(RUN_ROWS.read_text(encoding="utf-8"))
    assert document["format"] == "ab-oracle-expected/1"
    got = document["differences"]
    assert len(got) == 72
    for row in got:
        assert sorted(row) == sorted(["id", "os", "seed", "dpr", "leaf", "published", "candidate", "reason"]), "no field that says who decided, nothing else"
    for os_name in ("linux", "windows"):
        assert sorted((r["seed"], r["dpr"], r["leaf"], json.dumps(r["published"]), json.dumps(r["candidate"])) for r in got if r["os"] == os_name) == \
            sorted((s, d, leaf, json.dumps(p), json.dumps(c)) for s, d, leaf, p, c in DIFFS)
    assert len({r["id"] for r in got}) == 72


def test_every_row_says_the_retail_source_the_core_function_and_the_leaf():
    for row in ab.load_expected(RUN_ROWS):
        reason = row["reason"]
        if "systemColors" in row["leaf"]:
            assert "nsLookAndFeel.cpp:188" in reason and "captures/firefox-159.0/windows-server-2025/syscolors/2026-12-01" in reason, row["id"]
            assert "captures/firefox-159.0/windows-11-arm/syscolors/2026-12-02" in reason and "46828919060" in reason and "only build 20348 reads 215" in reason, row["id"]
            continue
        assert "45672953042" in reason and "45679625406" in reason and "retail window-geometry capture workflow" in reason, row["id"]
        assert "window_frame.chrome_height_device" in reason and "This leaf: " in reason, row["id"]
        assert ("106 device px" in reason) if row["seed"] == 6 else ("720 CSS px" in reason and "gUIDensity" in reason and "compact" in reason), row["id"]


@pytest.mark.parametrize("path", [FILE, RUN_ROWS], ids=["live", "run"])
def test_a_file_of_rows_has_its_format_and_no_name_of_who_decided_and_no_local_path(path):
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == ab.EXPECTED_FORMAT
    ab.load_expected(path)
    assert not any(name in path.read_text(encoding="utf-8").lower() for name in ("decided_by", "c:\\", "/home/"))


@pytest.mark.parametrize("path", [FILE, RUN_ROWS], ids=["live", "run"])
def test_the_rows_are_for_visits_that_a_run_makes(path):
    from persona_cover import load_visits

    if path == RUN_ROWS:
        # the visits of the recorded runs are the five seeds, each at its own dpr
        assert RUN_VISITS == ((1.0, 0), (1.0, 2), (1.0, 4), (1.25, 6), (1.5, 63))
    # the live rows are judged against the visits the live sets make (ci/persona-seeds.json); the rows of the recorded runs against the visits those runs made
    live = {(dpr, seed) for kind in ("candidate", "final") for seed, dpr in load_visits(kind)}
    visits = live if path == FILE else set(RUN_VISITS)
    for row in ab.load_expected(path):
        assert (row["dpr"], row["seed"]) in visits, "%s names a visit that no seed set makes: it could never show, and never be stale" % row["id"]


# -
# What stays red.

def test_a_difference_that_no_row_covers_is_red_and_the_rows_stay_applied():
    candidate = dumps(1)
    candidate[(1.0, 2)]["surface"]["navigator"]["language"] = "it-IT"
    report = judge(dumps(0), candidate, declared=ab.load_expected(RUN_ROWS))
    assert report["verdict"] == "red" and len(report["declared"]) == 36
    assert [(d["seed"], d["leaf"], d["a"], d["b"]) for d in report["differences"]] == [(2, "surface.navigator.language", "en-US", "it-IT")]
    assert report["problems"] == ["seed 2 dpr 1.0 surface.navigator.language: \"en-US\" vs \"it-IT\""]


def test_a_leaf_of_a_row_with_another_value_than_the_row_says_is_red_and_its_row_is_stale():
    candidate = dumps(1)
    candidate[(1.25, 6)]["surface"]["window"]["innerHeight"] = 732  # a row says 731
    report = judge(dumps(0), candidate, declared=ab.load_expected(RUN_ROWS))
    assert report["verdict"] == "red"
    assert [(d["seed"], d["leaf"], d["a"], d["b"]) for d in report["differences"]] == [(6, "surface.window.innerHeight", 730, 732)]
    assert report["stale"] == ["linux-seed6-surface.window.innerHeight"]


def test_a_row_of_another_seed_dpr_or_os_does_not_cover_the_same_leaf():
    rows_linux = [r for r in ab.load_expected(RUN_ROWS) if r["os"] == "linux"]
    assert judge(dumps(0), dumps(1), "windows", declared=rows_linux)["verdict"] == "red", "the rows of another os do not apply"
    report = judge(dumps(0), dumps(1), declared=[dict(r, dpr=1.0) if r["seed"] == 6 else r for r in rows_linux])
    assert report["verdict"] == "red" and {d["seed"] for d in report["differences"]} == {6}, "a row of another dpr does not cover seed 6"


def test_a_row_that_does_not_show_is_red_and_says_it_is_stale_and_to_remove_it():
    candidate = dumps(1)
    candidate[(1.5, 63)] = _visit(63, 0)  # the candidate reads what the published engine reads at seed 63: its 36 - 19 rows are gone from the run
    report = judge(dumps(0), candidate, declared=ab.load_expected(RUN_ROWS))
    assert report["verdict"] == "red" and len(report["stale"]) == 17 and report["differences"] == []
    assert any("the declared difference 'linux-seed63-state.normal.innerHeight'" in p and "does not show in this run: it is stale, remove it" in p for p in report["problems"])


def test_when_the_published_engine_is_the_candidate_s_own_work_every_row_is_stale():
    report = judge(dumps(1), dumps(1), declared=ab.load_expected(RUN_ROWS))
    assert report["verdict"] == "red" and len(report["stale"]) == 36 and report["declared"] == [] and report["differences"] == []


def test_a_row_of_a_visit_this_run_did_not_make_is_not_judged_here():
    only = ((1.0, 0),)
    report = judge({k: v for k, v in dumps(0).items() if k in only}, {k: v for k, v in dumps(1).items() if k in only}, declared=ab.load_expected(RUN_ROWS), expected=only)
    assert report["verdict"] == "green", report["problems"]
    assert len(report["declared"]) == 4 and report["stale"] == [], "seed 0 at 1.0 has its four color rows (two leaves, two launches) and none of the bar rows of seeds 6 and 63"


# -
# The A/A, the files and the command line.

def _write(directory: Path, name: str, engine: str, visits: dict) -> None:
    ab.write_json(directory / name, ab.pack(engine, visits))


@pytest.fixture
def the_runs_visits(monkeypatch):
    """The command line asks `select_visits` for the visits to compare; these tests judge the recorded runs, so it answers with the visits those runs made, not the live set's."""
    monkeypatch.setattr(ab, "select_visits", lambda *args, **kwargs: list(RUN_VISITS))


def _run(directory: Path, capsys, *argv) -> tuple:
    rc = ab.main(["compare", "--engine-tag", "firefox-70", str(directory), *argv])
    return rc, capsys.readouterr().out


def test_the_rows_are_applied_to_the_a_b_from_the_files_and_never_to_the_a_a(tmp_path, monkeypatch, capsys, the_runs_visits):
    monkeypatch.setattr(ab, "EXPECTED_FILE", RUN_ROWS)
    _write(tmp_path, "dump-70.json", "firefox-70", dumps(0))
    _write(tmp_path, "dump-candidate.json", "candidate", dumps(1))
    _write(tmp_path, ab.again_name("firefox-70"), "firefox-70-again", dumps(1))
    for leg in ("linux-x86_64", "win-x86_64"):
        rc, out = _run(tmp_path, capsys, "--leg", leg)
        assert rc == 0 and "AB ORACLE OK: 0 differences, 0 problems" in out
        assert out.count("DECLARED ") == 36 and "DIFF seed" not in out and "36 differences declared in ci/ab-oracle-expected.json" in out
    rc, out = _run(tmp_path, capsys, "--a-a", "--leg", "linux-x86_64")
    report = json.loads((tmp_path / "diff-a-a.json").read_text(encoding="utf-8"))
    assert rc == 2 and report["declared"] == [] and report["stale"] == [] and len(report["differences"]) == 36, "the A/A is held to equality, whatever the file says"
    assert out.count("DIFF seed") == 36 and "DECLARED" not in out


def test_the_a_b_from_the_files_is_red_on_the_old_command_line_data_without_the_rows_and_names_the_stale_one_with_them(tmp_path, monkeypatch, capsys, the_runs_visits):
    empty = tmp_path / "none.json"
    empty.write_text(json.dumps({"format": ab.EXPECTED_FORMAT, "differences": []}), encoding="utf-8")
    monkeypatch.setattr(ab, "EXPECTED_FILE", empty)
    _write(tmp_path, "dump-70.json", "firefox-70", dumps(0))
    _write(tmp_path, "dump-candidate.json", "candidate", dumps(1))
    rc, out = _run(tmp_path, capsys, "--leg", "linux-x86_64")
    assert rc == 1 and out.count("DIFF seed") == 36 and "AB ORACLE FAILED: 36 differences, 36 problems" in out
    monkeypatch.setattr(ab, "EXPECTED_FILE", RUN_ROWS)
    _write(tmp_path, "dump-candidate.json", "candidate", dumps(0))
    rc, out = _run(tmp_path, capsys, "--leg", "win-x86_64")
    assert rc == 1 and out.count("is stale, remove it") == 36 and "FAIL the declared difference 'windows-seed6-state.normal.innerHeight'" in out


# -
# The file itself.

def _document(tmp_path, **change):
    row = {"id": "a", "os": "linux", "seed": 6, "dpr": 1.25, "leaf": "surface.window.innerHeight", "published": 730, "candidate": 731, "reason": "why"}
    document = {"format": ab.EXPECTED_FORMAT, "differences": [row]}
    document.update(change)
    path = tmp_path / "expected.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_a_row_must_have_exactly_its_keys_one_place_and_one_id_and_a_reason(tmp_path):
    assert len(ab.load_expected(_document(tmp_path))) == 1
    good = json.loads(_document(tmp_path).read_text(encoding="utf-8"))["differences"][0]
    for bad in (dict(good, decided_by="x"), {k: v for k, v in good.items() if k != "candidate"}, dict(good, os="macos"), dict(good, reason=" ")):
        path = _document(tmp_path, differences=[bad])
        with pytest.raises(SystemExit):
            ab.load_expected(path)
    with pytest.raises(SystemExit):
        ab.load_expected(_document(tmp_path, differences=[good, dict(good, id="b")]))  # one place twice
    with pytest.raises(SystemExit):
        ab.load_expected(_document(tmp_path, differences=[good, dict(good, leaf="x")]))  # one id twice
    with pytest.raises(SystemExit):
        ab.load_expected(_document(tmp_path, format="ab-host-expected/1"))


def test_the_os_of_a_leg_is_the_one_of_the_two_the_gate_runs_and_any_other_is_refused():
    assert (ab.os_of_leg("linux-x86_64"), ab.os_of_leg("win-x86_64")) == ("linux", "windows")
    with pytest.raises(SystemExit):
        ab.os_of_leg("leg")
    with pytest.raises(ValueError):
        ab.compare_visits({}, {}, [], declared=[{"os": "linux"}])


def test_a_run_applies_the_rows_of_its_leg_to_the_a_b_only_and_a_published_engine_that_differs_from_itself_is_a_broken_control_whatever_the_rows_say(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ab, "EXPECTED_FILE", RUN_ROWS)

    def fake(sequence):
        queue = iter(sequence)
        return lambda *args, **kwargs: (next(queue), [])

    monkeypatch.setattr(ab, "_dump_visits", fake([dumps(0), dumps(0), dumps(1)]))
    assert ab.run_ab("win-x86_64", tmp_path / "out", "firefox-70", ("pub", None), "cand", tmp_path / "s.json", list(RUN_VISITS)) == 0
    assert len(json.loads((tmp_path / "out" / "diff.json").read_text(encoding="utf-8"))["declared"]) == 36
    assert json.loads((tmp_path / "out" / "diff-a-a.json").read_text(encoding="utf-8"))["declared"] == []
    monkeypatch.setattr(ab, "_dump_visits", fake([dumps(0), dumps(1)]))  # the published engine against itself reads what the candidate reads
    assert ab.run_ab("linux-x86_64", tmp_path / "out2", "firefox-70", ("pub", None), "cand", tmp_path / "s.json", list(RUN_VISITS)) == 2
    assert "BROKEN CONTROL" in capsys.readouterr().out
