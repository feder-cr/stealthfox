r"""No difference from retail is declared without the test that compares it (CLAUDE.md, Invariants; `.claude/rules/test.md`, "Gate e verdetto").

`scripts/ci_differences_have_a_stock_test.py` reads every tracked text file for the markers of a difference
that is declared from retail (the words are listed in the script) and asks, in the paragraph of each, for `stock-test: <path>::<name>`: a file that exists, holding that
test, in a round. The occurrences of today without a reference are the `debt` of `ci/differences-have-a-stock-test.json`, which may only shorten
against `origin/main`. The script is the same text in the core, the wrapper and the series; what differs is the configuration of each. Here the kind is
`wrapper`: the rounds are the rows of `ci/required-suites.json`.

This file runs the script on this repository (green), and on small repositories made here, one fault each: the declaration with no reference, with
a reference to a file or a test that is not there, or to a test no row of the list names; a debt entry that main does not have; a stale entry; the same
checks for a code comment and for a JSON object. The test itself must be in the unit rows on Linux and on Windows.

The markers are written here in pieces (`WORDS`), because this file is scanned like every other.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci_differences_have_a_stock_test.py"
CONFIG = "ci/differences-have-a-stock-test.json"
LIST = "ci/required-suites.json"
THIS = "tests/test_differences_have_a_stock_test.py"
WORDS = {
    "residual": "residual" + " " + "difference",
    "known": "known" + " " + "difference",
    "unlike": "unlike" + " " + "retail",
    "italian": "differenza" + " " + "nota",
    "plural_capitals": "KNOWN" + " " + "DIFFERENCES",
    "retail_does_not": "retail" + " " + "does" + " " + "not",
}
NO_CONFIG = object()

THE_TEST = "def test_the_difference_is_measured():\n    assert True\n"
REF = "stock-test: tests/test_stock.py::test_the_difference_is_measured"
WRAPPER_CONFIG = {"kind": "wrapper", "lists": [LIST]}


def rows_of(*tests: str, systems=("linux", "windows")) -> str:
    return json.dumps([{"id": "w.unit", "os": list(systems), "tests": list(tests)}])


def entry(file: str, marker: str = WORDS["known"], nth: int = 1) -> dict:
    return {"file": file, "marker": marker, "nth": nth, "closes": "74: a line", "why": "the test is not written yet"}


def git(repo: Path, *args: str) -> None:
    done = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=85809106+feder-cr@users.noreply.github.com", *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def make_repo(tmp_path: Path, files: dict, config: dict, main=NO_CONFIG) -> Path:
    """A repository: `files` and `config` in the working tree (added), `main` as origin/main's copy of the debt (NO_CONFIG: main has no configuration)."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    if main is not NO_CONFIG:
        (repo / CONFIG).parent.mkdir(parents=True, exist_ok=True)
        (repo / CONFIG).write_text(json.dumps(dict(config, debt=main)), encoding="utf-8")
    (repo / "README.txt").write_text("nothing here\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--no-verify", "-m", "main")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    (repo / CONFIG).parent.mkdir(parents=True, exist_ok=True)
    (repo / CONFIG).write_text(json.dumps(config), encoding="utf-8")
    git(repo, "add", "-A")
    return repo


def wrapper_repo(tmp_path: Path, files: dict, debt=(), main=NO_CONFIG, rows: str | None = None) -> Path:
    """A repository of the wrapper kind; by default its list has one row, on both systems, that names tests/test_stock.py whole."""
    files = {LIST: rows if rows is not None else rows_of("tests/test_stock.py"), **files}
    return make_repo(tmp_path, files, dict(WRAPPER_CONFIG, debt=list(debt)), main=main)


def run(repo: Path) -> tuple[int, str]:
    done = subprocess.run([sys.executable, str(SCRIPT), "--root", str(repo)], capture_output=True, text=True, encoding="utf-8")
    return done.returncode, done.stdout + done.stderr


def declared(text: str = "", reference: str = "") -> str:
    return "A %s from retail: %s\n%s\n" % (WORDS["known"], text, reference)


# ------------------------------------------------------------------------------------------------------------------ this repository
def test_the_repository_is_green():
    code, out = run(ROOT)
    assert code == 0, out
    assert "green" in out


def test_the_configuration_names_the_kind_and_a_debt_of_well_formed_entries():
    cfg = json.loads((ROOT / CONFIG).read_text(encoding="utf-8"))
    assert cfg["kind"] == "wrapper" and cfg["lists"] == [LIST]
    for item in cfg["debt"]:
        assert set(item) == {"file", "marker", "nth", "closes", "why"}, item
        assert (ROOT / item["file"]).is_file(), item


def test_this_test_is_in_the_unit_rows_on_linux_and_on_windows():
    spec = importlib.util.spec_from_file_location("_differences_script", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    cfg = json.loads((ROOT / CONFIG).read_text(encoding="utf-8"))
    rounds = dict(script.rounds_of(ROOT, cfg, THIS, "test_the_repository_is_green"))
    assert rounds.get(LIST + ":wrapper.unit.all.linux") == {"linux"}, rounds
    assert rounds.get(LIST + ":wrapper.unit.all.windows") == {"windows"}, rounds


# ------------------------------------------------------------------------------------------------------------------ the reference
def test_a_declared_difference_with_no_reference_is_red(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("it is only IPv4.")})
    code, out = run(repo)
    assert code == 1, out
    assert "docs/a.md:1:" in out and WORDS["known"] in out
    assert "Fix: write the test that measures the difference against retail or stock" in out and "stock-test: <path>::<name>" in out
    assert "Rule: CLAUDE.md, Invariants" in out


def test_a_reference_to_a_test_that_exists_in_a_round_is_green(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("it is only IPv4.", REF), "tests/test_stock.py": THE_TEST})
    code, out = run(repo)
    assert code == 0, out
    assert "1 occurrences (1 with a reference" in out


def test_a_reference_to_a_file_that_is_not_there_is_red(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.", "stock-test: tests/test_nowhere.py::test_the_difference_is_measured")})
    code, out = run(repo)
    assert code == 1 and "tests/test_nowhere.py does not exist" in out, out


def test_a_reference_to_a_test_that_is_not_in_the_file_is_red(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.", "stock-test: tests/test_stock.py::test_another_one"), "tests/test_stock.py": THE_TEST})
    code, out = run(repo)
    assert code == 1 and "does not hold the test test_another_one" in out, out


def test_a_reference_to_a_class_is_a_test_that_is_there(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.", "stock-test: tests/test_stock.py::TestStock"),
                                   "tests/test_stock.py": "class TestStock:\n    def test_it(self):\n        pass\n"})
    code, out = run(repo)
    assert code == 0, out


def test_a_reference_in_another_paragraph_does_not_count(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.") + "\n" + REF + "\n", "tests/test_stock.py": THE_TEST})
    code, out = run(repo)
    assert code == 1 and "docs/a.md:1:" in out, out


def test_a_test_that_no_row_names_is_red_until_a_row_names_it(tmp_path):
    files = {"docs/a.md": declared("x.", REF), "tests/test_stock.py": THE_TEST}
    code, out = run(wrapper_repo(tmp_path / "other", files, rows=rows_of("tests/test_other.py")))
    assert code == 1 and "is in no round of this repository" in out, out
    code, out = run(wrapper_repo(tmp_path / "named", files, rows=rows_of("tests/test_stock.py")))
    assert code == 0, out
    code, out = run(wrapper_repo(tmp_path / "node", files, rows=rows_of("tests/test_stock.py::test_the_difference_is_measured", systems=("linux",))))
    assert code == 0, out
    code, out = run(wrapper_repo(tmp_path / "another_node", files, rows=rows_of("tests/test_stock.py::test_another_one")))
    assert code == 1 and "is in no round of this repository" in out, out


# ------------------------------------------------------------------------------------------------------------------ what is a marker
def test_undeclared_differences_and_a_workflow_name_after_unlike_retail_are_not_markers(tmp_path):
    text = "The undeclared differences are refused.\nUnlike retail-capture.yml, this one runs.\nThe plural of a marker, as a word, is not a marker either: declared.\n"
    code, out = run(wrapper_repo(tmp_path, {"docs/a.md": text}))
    assert code == 0 and "0 occurrences" in out, out


def test_a_marker_in_the_plural_or_in_italian_or_in_capitals_is_one(tmp_path):
    text = "%s from the retail.\n\nUna %s del retail.\n\n%s of the screen.\n" % (WORDS["plural_capitals"], WORDS["italian"], WORDS["unlike"].capitalize())
    code, out = run(wrapper_repo(tmp_path, {"docs/a.md": text}))
    assert code == 1 and out.count("is declared with no") == 3, out


def test_a_marker_that_wraps_onto_the_next_line_is_one(tmp_path):
    code, out = run(wrapper_repo(tmp_path, {"src/a.py": "# the known\n# difference is IPv4 only.\nX = 1\n"}))
    assert code == 1 and "src/a.py:1:" in out, out


def test_retail_does_not_at_the_end_of_a_clause_is_no_claim(tmp_path):
    text = "A record that %s.\n\nHere %s read the adapters.\n" % (WORDS["retail_does_not"], WORDS["retail_does_not"])
    code, out = run(wrapper_repo(tmp_path, {"docs/a.md": text}))
    assert code == 1 and out.count("is declared with no") == 1 and "docs/a.md:3:" in out, out


# ------------------------------------------------------------------------------------------------------------------ the paragraph of code and of JSON
def test_the_paragraph_of_a_code_comment_is_its_comment_block(tmp_path):
    block = "# A %s: the screen.\n# %s\nX = 1\n" % (WORDS["known"], REF)
    apart = "# A %s: the screen.\n\n# %s\nX = 1\n" % (WORDS["known"], REF)
    files = {"tests/test_stock.py": THE_TEST}
    code, out = run(wrapper_repo(tmp_path / "block", dict(files, **{"src/a.py": block})))
    assert code == 0, out
    code, out = run(wrapper_repo(tmp_path / "apart", dict(files, **{"src/a.py": apart})))
    assert code == 1 and "src/a.py:1:" in out, out


def test_the_paragraph_of_a_docstring_is_its_text_up_to_the_blank_line(tmp_path):
    inside = 'def f():\n    """A %s here.\n    %s\n\n    Other text.\n    """\n' % (WORDS["known"], REF)
    after = 'def f():\n    """A %s here.\n\n    %s\n    """\n' % (WORDS["known"], REF)
    files = {"tests/test_stock.py": THE_TEST}
    code, out = run(wrapper_repo(tmp_path / "inside", dict(files, **{"src/a.py": inside})))
    assert code == 0, out
    code, out = run(wrapper_repo(tmp_path / "after", dict(files, **{"src/a.py": after})))
    assert code == 1 and "src/a.py:2:" in out, out


def test_the_paragraph_of_a_json_string_is_its_object(tmp_path):
    same = json.dumps([{"id": 1, "note": "a %s. %s" % (WORDS["known"], REF)}, {"id": 2}], indent=1)
    field = json.dumps([{"id": 1, "note": "a %s." % WORDS["known"], "stock_test": REF.split(": ")[1]}], indent=1)
    other = json.dumps([{"id": 1, "note": "a %s." % WORDS["known"]}, {"id": 2, "note": REF}], indent=1)
    files = {"tests/test_stock.py": THE_TEST}
    for label, body, green in (("same", same, True), ("field", field, True), ("other", other, False)):
        code, out = run(wrapper_repo(tmp_path / label, dict(files, **{"ci/x.json": body})))
        assert (code == 0) is green, (label, out)


# ------------------------------------------------------------------------------------------------------------------ the debt
def test_an_occurrence_in_the_debt_is_green_and_one_out_of_it_is_red(tmp_path):
    files = {"docs/a.md": declared("x."), "docs/b.md": declared("y.")}
    code, out = run(wrapper_repo(tmp_path / "all", files, debt=[entry("docs/a.md"), entry("docs/b.md")]))
    assert code == 0 and "2 in the debt" in out, out
    code, out = run(wrapper_repo(tmp_path / "one", files, debt=[entry("docs/a.md")]))
    assert code == 1 and "docs/b.md:1:" in out and "not in the debt" in out, out


def test_the_debt_is_the_base_while_main_has_no_configuration(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.")}, debt=[entry("docs/a.md")], main=NO_CONFIG)
    code, out = run(repo)
    assert code == 0 and "main has no debt yet" in out, out


def test_a_debt_entry_that_main_does_not_have_is_red(tmp_path):
    files = {"docs/a.md": declared("x."), "docs/b.md": declared("y.")}
    both = [entry("docs/a.md"), entry("docs/b.md")]
    code, out = run(wrapper_repo(tmp_path / "grows", files, debt=both, main=both[:1]))
    assert code == 1 and "the debt grows" in out and "docs/b.md" in out and "ci/differences-have-a-stock-test.json:" in out, out
    code, out = run(wrapper_repo(tmp_path / "same", files, debt=both, main=both))
    assert code == 0, out
    code, out = run(wrapper_repo(tmp_path / "shorter", {"docs/a.md": declared("x.")}, debt=both[:1], main=both))
    assert code == 0, out


def test_a_stale_debt_entry_is_red(tmp_path):
    ghost = entry("docs/gone.md")
    code, out = run(wrapper_repo(tmp_path / "gone", {"docs/a.md": declared("x.")}, debt=[entry("docs/a.md"), ghost], main=[entry("docs/a.md"), ghost]))
    assert code == 1 and "stale debt entry" in out and "docs/gone.md" in out, out
    done = {"docs/a.md": declared("x.", REF), "tests/test_stock.py": THE_TEST}
    code, out = run(wrapper_repo(tmp_path / "done", done, debt=[entry("docs/a.md")], main=[entry("docs/a.md")]))
    assert code == 1 and "stale debt entry" in out, out


def test_a_debt_entry_is_found_by_its_nth_occurrence_and_not_by_its_line(tmp_path):
    two = {"docs/a.md": declared("one.") + "\n" + declared("two.")}
    code, out = run(wrapper_repo(tmp_path / "second", two, debt=[entry("docs/a.md", nth=2)]))
    assert code == 1 and "docs/a.md:1:" in out and "docs/a.md:4:" not in out, out
    shifted = {"docs/a.md": "A new first line.\n\n" + declared("one.") + "\n" + declared("two.")}
    both = [entry("docs/a.md", nth=1), entry("docs/a.md", nth=2)]
    code, out = run(wrapper_repo(tmp_path / "shifted", shifted, debt=both))
    assert code == 0, out


def test_a_malformed_debt_entry_is_red(tmp_path):
    bad = dict(entry("docs/a.md"), closes="somewhere")
    code, out = run(wrapper_repo(tmp_path, {"docs/a.md": declared("x.")}, debt=[bad]))
    assert code == 1 and "`closes` of a debt entry" in out, out


# ------------------------------------------------------------------------------------------------------------------ the check that cannot run
def test_a_repository_with_no_configuration_cannot_be_checked(tmp_path):
    repo = tmp_path / "bare"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    code, out = run(repo)
    assert code == 2 and "no configuration" in out, out


def test_a_missing_main_cannot_be_compared_with(tmp_path):
    repo = wrapper_repo(tmp_path, {})
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    code, out = run(repo)
    assert code == 2 and "origin/main cannot be read" in out, out


def test_a_list_of_suites_that_cannot_be_read_cannot_be_checked(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.", REF), "tests/test_stock.py": THE_TEST}, rows="[not json")
    code, out = run(repo)
    assert code == 2 and "the list of suites ci/required-suites.json cannot be read" in out, out
