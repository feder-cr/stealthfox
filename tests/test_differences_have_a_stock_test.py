r"""The static check for a gap with retail or stock that is written down: it needs the test that compares it.

`scripts/ci_differences_have_a_stock_test.py` reads every tracked text file for the sentences that say the browser is not as retail or stock is (the forms
are listed in the script) and asks, in the paragraph of each, for `stock-test: <path>::<name>`: a file that exists, holding that test, in a round. The
rule it prints is the decision named by the `rule` of `ci/differences-have-a-stock-test.json`. The occurrences of today without a reference are the `debt`
of that file, which may only shorten against `origin/main`. The script is the same text in the core, the wrapper and the series; what differs is the
configuration of each. Here the kind is `wrapper`: the rounds are the rows of `ci/required-suites.json`.

This file runs the script on this repository (green), and on small repositories made here, one fault each: the sentence with no reference, with a
reference to a file or a test that is not there, or to a test no row of the list names; a debt entry that main does not have; a stale entry; a rule file
that is not there; the same checks for a code comment and for a JSON object. Which sentences are occurrences and which are not is tested with the words of
each written apart. The test itself must be in the unit rows on Linux and on Windows.

The words of negation, of the past and of hypothesis (no, not, never, nothing, without, was, were, would) take a sentence away only next to the
marker; the exception files named in the configuration are read by their structure, never by their description. The cases are at the end.

The bare form: residual, known, declared, intentional, deliberate or remaining, then at most two words, then difference, deviation or divergence, with no
retail or stock in the sentence, is a marker of its own, and the rules that take a sentence away apply to it.

The sentences are written here in pieces (`WORDS`, `OCCURRENCES`), because this file is scanned like every other.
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
    "known": "known" + " " + "difference",
    "marker": "difference" + " " + "from" + " " + "retail",
    "unlike": "unlike" + " " + "retail",
    "italian": "differenza" + " " + "nota",
    "plural_capitals": "KNOWN" + " " + "DIFFERENCES",
}
MARKER = WORDS["marker"]
BARE = "residual" + " " + "difference"
RULE = "docs/decisions/wrapper-17-a-difference-from-retail-cites-its-stock-test.md"
NO_CONFIG = object()

THE_TEST = "def test_the_difference_is_measured():\n    assert True\n"
REF = "stock-test: tests/test_stock.py::test_the_difference_is_measured"
WRAPPER_CONFIG = {"kind": "wrapper", "lists": [LIST], "rule": RULE}


def rows_of(*tests: str, systems=("linux", "windows")) -> str:
    return json.dumps([{"id": "w.unit", "os": list(systems), "tests": list(tests)}])


def entry(file: str, marker: str = MARKER, nth: int = 1) -> dict:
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
    (repo / RULE).parent.mkdir(parents=True, exist_ok=True)
    (repo / RULE).write_text("the rule\n", encoding="utf-8")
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


def wrapper_repo(tmp_path: Path, files: dict, debt=(), main=NO_CONFIG, rows: str | None = None, **config) -> Path:
    """A repository of the wrapper kind; by default its list has one row, on both systems, that names tests/test_stock.py whole."""
    files = {LIST: rows if rows is not None else rows_of("tests/test_stock.py"), **files}
    return make_repo(tmp_path, files, dict(WRAPPER_CONFIG, debt=list(debt), **config), main=main)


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
    assert "docs/a.md:1:" in out and MARKER in out
    assert "Fix: write the test that measures" in out and "stock-test: <path>::<name>" in out
    assert out.count("Rule: " + RULE) == out.count("Fix: ") and RULE in out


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
    code, out = run(wrapper_repo(tmp_path, {"src/a.py": "# the known\n# difference from retail is IPv4 only.\nX = 1\n"}))
    assert code == 1 and "src/a.py:1:" in out, out


OCCURRENCES = (
    ("A", "difference", "from", "retail"),
    ("ours", "differs", "from", "Firefox", "stock"),
    ("unlike", "the", "retail", "it", "has", "none"),
    ("una", "differenza", "dal", "retail"),
    ("diverso", "dallo", "stock"),
    ("a", "known", "difference", "of", "the", "screen", "against", "the", "retail"),
    ("a", "retail", "browser", "shows", "IPv6", "and", "that", "is", "a", "known", "difference"),
    ("a", "difference", "of", "ours", "from", "retail", "159"),
)
NOT_OCCURRENCES = (
    ("stock", "does", "not", "read", "the", "adapters"),
    ("retail", "does", "not", "read", "them"),
    ("it", "behaves", "like", "stock"),
    ("every", "difference", "from", "retail", "is", "a", "leak"),
    ("a", "test", "fails", "when", "the", "lists", "differ", "from", "retail"),
    ("no", "difference", "from", "retail", "is", "declared"),
    ("RED,", "ours", "differs", "from", "stock"),
    ("this", "differs", "from", "stock", "Playwright"),
    ("the", "declared", "differences", "of", "the", "A/B", "between", "our", "release", "and", "our", "candidate"),
)


def sentences(groups) -> dict:
    """One file for each group of words: the words of a sentence, written apart so that this file holds none of them as text."""
    return {"docs/n%d.md" % i: " ".join(words) + ".\n" for i, words in enumerate(groups)}


def test_a_sentence_that_names_retail_or_stock_as_what_the_browser_differs_from_is_an_occurrence(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(OCCURRENCES)))
    assert code == 1 and out.count("is declared with no") == len(OCCURRENCES), out
    for i in range(len(OCCURRENCES)):
        assert "docs/n%d.md:1:" % i in out, (i, out)


def test_a_statement_about_retail_or_stock_that_says_no_difference_is_no_occurrence(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(NOT_OCCURRENCES)))
    assert code == 0 and "0 occurrences" in out, out


def test_a_debt_entry_cannot_name_a_marker_that_is_no_longer_one(tmp_path):
    old = entry("docs/a.md", "declared" + " " + "difference")
    code, out = run(wrapper_repo(tmp_path, {"docs/a.md": "nothing here.\n"}, debt=[old]))
    assert code == 1 and "is not one of the markers" in out, out


def test_the_rule_file_defines_the_form_and_is_not_scanned(tmp_path):
    code, out = run(wrapper_repo(tmp_path, {RULE: declared("the rule.")}))
    assert code == 0 and "0 occurrences" in out, out


def test_a_rule_file_that_is_not_there_cannot_be_checked(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.")})
    (repo / RULE).unlink()
    code, out = run(repo)
    assert code == 2 and "the check cannot run" in out and RULE in out and "is not a file of this repository" in out, out


def test_a_configuration_with_no_rule_cannot_be_checked(tmp_path):
    repo = wrapper_repo(tmp_path, {"docs/a.md": declared("x.")})
    config = json.loads((repo / CONFIG).read_text(encoding="utf-8"))
    del config["rule"]
    (repo / CONFIG).write_text(json.dumps(config), encoding="utf-8")
    code, out = run(repo)
    assert code == 2 and "has no `rule`" in out, out


# ------------------------------------------------------------------------------------------------------------------ the paragraph of code and of JSON
def test_the_paragraph_of_a_code_comment_is_its_comment_block(tmp_path):
    block = "# A %s from retail: the screen.\n# %s\nX = 1\n" % (WORDS["known"], REF)
    apart = "# A %s from retail: the screen.\n\n# %s\nX = 1\n" % (WORDS["known"], REF)
    files = {"tests/test_stock.py": THE_TEST}
    code, out = run(wrapper_repo(tmp_path / "block", dict(files, **{"src/a.py": block})))
    assert code == 0, out
    code, out = run(wrapper_repo(tmp_path / "apart", dict(files, **{"src/a.py": apart})))
    assert code == 1 and "src/a.py:1:" in out, out


def test_the_paragraph_of_a_docstring_is_its_text_up_to_the_blank_line(tmp_path):
    inside = 'def f():\n    """A %s from retail here.\n    %s\n\n    Other text.\n    """\n' % (WORDS["known"], REF)
    after = 'def f():\n    """A %s from retail here.\n\n    %s\n    """\n' % (WORDS["known"], REF)
    files = {"tests/test_stock.py": THE_TEST}
    code, out = run(wrapper_repo(tmp_path / "inside", dict(files, **{"src/a.py": inside})))
    assert code == 0, out
    code, out = run(wrapper_repo(tmp_path / "after", dict(files, **{"src/a.py": after})))
    assert code == 1 and "src/a.py:2:" in out, out


def test_the_paragraph_of_a_json_string_is_its_object(tmp_path):
    same = json.dumps([{"id": 1, "note": "a %s from retail. %s" % (WORDS["known"], REF)}, {"id": 2}], indent=1)
    field = json.dumps([{"id": 1, "note": "a %s from retail." % WORDS["known"], "stock_test": REF.split(": ")[1]}], indent=1)
    other = json.dumps([{"id": 1, "note": "a %s from retail." % WORDS["known"]}, {"id": 2, "note": REF}], indent=1)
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


# ------------------------------------------------------------------------------------------------------------------ a negation next to the marker
NEGATION_APART = (      # the negation does not stand next to the marker: the sentence is a difference
    ("with", "a", "matrix", "moved", "and", "a", "rect", "not", "moved,", "the", "readings", "and", "the", "lazy", "loads", "differ", "from", "stock's"),
    ("it", "is", "not", "a", "very", "big", "visible", "difference", "from", "retail"),
    ("nothing", "here,", "a", "difference", "from", "retail"),
)
NEGATION_NEXT = (       # the word stands next to the marker, or a condition word is in the clause: no difference is declared
    ("no", "difference", "from", "retail"),
    ("it", "does", "not", "differ", "from", "retail"),
    ("it", "was", "the", "only", "divergence", "from", "stock"),
    ("declaring", "it", "would", "be", "a", "divergence", "from", "retail"),
    ("nothing", "says", "it", "differs", "from", "retail"),
    ("when", "the", "lists", "are", "one", "two", "three", "four", "five", "and", "they", "differ", "from", "retail"),
)


def test_a_negation_that_does_not_stand_next_to_the_marker_leaves_the_sentence_a_difference(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(NEGATION_APART)))
    assert code == 1 and out.count("is declared with no") == len(NEGATION_APART), out
    for i in range(len(NEGATION_APART)):
        assert "docs/n%d.md:1:" % i in out, (i, out)


def test_a_negation_a_past_or_a_hypothesis_next_to_the_marker_takes_the_claim_away(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(NEGATION_NEXT)))
    assert code == 0 and "0 occurrences" in out, out


def test_a_negation_before_a_line_break_and_a_comment_leader_still_reaches_the_marker(tmp_path):
    comment = "# it does not\n# " + " ".join(("differ", "from", "retail")) + "\nX = 1\n"
    code, out = run(wrapper_repo(tmp_path, {"src/a.py": comment}))
    assert code == 0 and "0 occurrences" in out, out


# ------------------------------------------------------------------------------------------------------------------ the bare form
BARE_OCCURRENCES = (    # an adjective and a difference, with no retail or stock named: a declared gap all the same
    ("a", "declared", "residual", "difference"),
    ("DECLARED", "RESIDUAL", "DIFFERENCE"),
    ("a", "known", "difference.", "Retail", "shows", "IPv6"),       # retail is in the next sentence: the bare form needs none
    ("an", "intentional", "deviation", "of", "the", "screen"),
    ("a", "deliberate", "divergence"),
    ("the", "remaining", "differences", "are", "small"),
    ("a", "known", "and", "intentional", "difference"),             # two words between
)
BARE_NOT_OCCURRENCES = (
    ("a", "known", "but", "very", "small", "difference"),           # three words between
    ("the", "undeclared", "differences", "are", "refused"),
    ("a", "non-residual", "difference"),
    ("a", "known,", "tiny", "difference"),                          # a comma breaks it
    ("no", "known", "difference", "is", "left"),
    ("it", "is", "not", "a", "declared", "difference"),
    ("it", "was", "a", "deliberate", "difference"),
    ("when", "a", "known", "difference", "is", "found", "the", "check", "fails"),
    ("RED,", "a", "declared", "difference"),
    ("every", "intentional", "deviation", "needs", "a", "test"),
    ("the", "phrase", '"a', "known", 'difference"', "is", "the", "bare", "form"),
)


def test_the_bare_form_is_an_occurrence_with_a_marker_of_its_own(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(BARE_OCCURRENCES)))
    assert code == 1 and out.count('"%s" is declared with no' % BARE) == len(BARE_OCCURRENCES), out
    for i in range(len(BARE_OCCURRENCES)):
        assert "docs/n%d.md:1:" % i in out, (i, out)


def test_what_takes_a_sentence_away_takes_the_bare_form_away(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(BARE_NOT_OCCURRENCES)))
    assert code == 0 and "0 occurrences" in out, out


BARE_OF_OUR_BUILDS = (     # a comparison of two builds of ours is not a difference from retail: the bare form does not count
    ("the", "declared", "differences", "of", "the", "A/B", "between", "our", "release", "and", "our", "candidate"),
    ("a", "known", "difference", "of", "the", "A/B"),
    ("the", "intentional", "deviations", "between", "our", "release", "and", "our", "candidate"),
    ("the", "intentional", "deviations", "between", "our", "candidate", "and", "our", "release"),
    ("the", "declared", "differences", "between", "the", "release", "and", "candidate", "builds"),
    ("The", "A/B", "lists", "the", "declared", "differences."),
)
BARE_NEAR_OUR_BUILDS = (   # the sentence does not name a comparison of two builds of ours: still a bare occurrence
    ("a", "declared", "difference", "between", "our", "release", "and", "the", "previous", "one"),
    ("a", "known", "difference", "of", "our", "candidate"),
    ("a", "known", "deviation", "of", "the", "file", "a/b"),
    ("a", "known", "difference.", "The", "A/B", "compares", "our", "release", "and", "our", "candidate"),     # the A/B is in the next sentence
    ("the", "known", "difference", "of", "the", "release", "or", "the", "candidate"),
)
BARE_OF_PLAYWRIGHT = (     # the sentence is about Playwright, which is another product: the bare form does not count
    ("a", "deliberate", "divergence", "from", "upstream", "Playwright"),
    ("a", "known", "difference", "from", "playwright"),
    ("the", "declared", "deviation", "of", "this", "client,", "which", "Playwright", "does", "not", "have"),
)
BARE_NEAR_PLAYWRIGHT = (   # Playwright is not named in the sentence of the bare form: still an occurrence
    ("a", "deliberate", "divergence", "from", "upstream.", "Playwright", "does", "the", "same"),
    ("Playwright", "is", "the", "reference.", "A", "known", "difference", "remains"),
    ("a", "known", "difference", "from", "playwright-core-ish", "names"),                # a word that goes on with a hyphen is another word
    ("a", "known", "difference", "from", "retail", "and", "from", "Playwright"),           # a sentence that names retail keeps its own marker
)


def test_a_bare_difference_between_two_builds_of_ours_is_no_occurrence(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(BARE_OF_OUR_BUILDS)))
    assert code == 0 and "0 occurrences" in out, out


def test_a_bare_difference_in_a_sentence_that_does_not_compare_two_builds_of_ours_is_an_occurrence(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(BARE_NEAR_OUR_BUILDS)))
    assert code == 1 and out.count('"%s" is declared with no' % BARE) == len(BARE_NEAR_OUR_BUILDS), out
    for i in range(len(BARE_NEAR_OUR_BUILDS)):
        assert "docs/n%d.md:1:" % i in out, (i, out)


def test_a_bare_difference_in_a_sentence_that_names_playwright_is_no_occurrence(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(BARE_OF_PLAYWRIGHT)))
    assert code == 0 and "0 occurrences" in out, out


def test_a_bare_difference_in_a_sentence_that_does_not_name_playwright_is_an_occurrence(tmp_path):
    code, out = run(wrapper_repo(tmp_path, sentences(BARE_NEAR_PLAYWRIGHT)))
    assert code == 1 and out.count("is declared with no") == len(BARE_NEAR_PLAYWRIGHT), out
    for i in range(len(BARE_NEAR_PLAYWRIGHT)):
        assert "docs/n%d.md:1:" % i in out, (i, out)


def test_a_raise_and_a_why_part_say_no_bare_difference(tmp_path):
    said = " ".join(("a", "declared", "difference"))
    files = {"src/a.py": 'def f():\n    raise ValueError("%s is refused")\n' % said,
             "docs/decisions/a.md": "**Why.** %s is what the test compares.\n" % said.capitalize()}
    code, out = run(wrapper_repo(tmp_path / "taken", files))
    assert code == 0 and "0 occurrences" in out, out
    code, out = run(wrapper_repo(tmp_path / "rule", {"docs/decisions/b.md": "**Rule.**\n\n- %s.\n" % said.capitalize()}))
    assert code == 1 and "docs/decisions/b.md:3:" in out, out


def test_the_bare_form_is_green_with_a_reference_in_its_paragraph_or_in_the_debt(tmp_path):
    said = " ".join(("a", "known", "deviation"))
    code, out = run(wrapper_repo(tmp_path / "ref", {"docs/a.md": "It is %s. %s\n" % (said, REF), "tests/test_stock.py": THE_TEST}))
    assert code == 0 and "1 occurrences (1 with a reference" in out, out
    code, out = run(wrapper_repo(tmp_path / "debt", {"docs/a.md": "It is %s.\n" % said}, debt=[entry("docs/a.md", BARE)]))
    assert code == 0 and "1 in the debt" in out, out


def test_a_sentence_that_names_retail_keeps_its_marker_and_the_bare_form_counts_only_where_no_other_does(tmp_path):
    named = declared("it is only IPv4.")
    both = named + "\n" + " ".join(("Later,", "a", "deliberate", "divergence.")) + "\n"
    code, out = run(wrapper_repo(tmp_path, {"docs/a.md": both}, debt=[entry("docs/a.md", MARKER, 1), entry("docs/a.md", BARE, 1)]))
    assert code == 0 and "2 in the debt" in out and "2 occurrences" in out, out
    code, out = run(wrapper_repo(tmp_path / "named", {"docs/a.md": named}))
    assert code == 1 and out.count('"%s" is declared with no' % MARKER) == 1 and BARE not in out, out


# ------------------------------------------------------------------------------------------------------------------ the excluded files
def exclusion(path: str, why: str = "these files only compare two builds of ours") -> dict:
    return {"path": path, "why": why}


def test_a_file_taken_by_exclude_gives_no_occurrences_and_one_that_is_not_taken_does(tmp_path):
    files = {"tools/ab_one.py": declared("one"), "tools/ab_two.py": declared("two"), "docs/other.md": declared("three")}
    code, out = run(wrapper_repo(tmp_path / "none", files, debt=[entry("tools/ab_one.py"), entry("tools/ab_two.py"), entry("docs/other.md")]))
    assert code == 0 and "3 occurrences" in out, out
    code, out = run(wrapper_repo(tmp_path / "taken", files, debt=[entry("docs/other.md")], exclude=[exclusion("tools/ab_*.py")]))
    assert code == 0 and "1 occurrences" in out, out
    code, out = run(wrapper_repo(tmp_path / "left", files, debt=[entry("docs/other.md")], exclude=[exclusion("tools/ab_one.py")]))
    assert code == 1 and "tools/ab_two.py:1:" in out and "is declared with no" in out, out


def test_a_glob_of_exclude_never_crosses_a_slash(tmp_path):
    files = {"tools/ab_one.py": declared("one"), "tools/deep/ab_two.py": declared("two")}
    code, out = run(wrapper_repo(tmp_path, files, exclude=[exclusion("tools/*.py")]))
    assert code == 1 and "tools/deep/ab_two.py:1:" in out and "tools/ab_one.py" not in out.split("Rule:")[0], out


def test_an_entry_of_exclude_with_no_why_is_red(tmp_path):
    for i, why in enumerate((None, "", "  ")):
        item = {"path": "tools/ab_one.py"} if why is None else exclusion("tools/ab_one.py", why)
        code, out = run(wrapper_repo(tmp_path / str(i), {"tools/ab_one.py": declared("one")}, exclude=[item]))
        assert code == 1 and "has no `why`" in out and "tools/ab_one.py" in out and "Fix:" in out, (why, out)


def test_an_entry_of_exclude_that_takes_no_tracked_file_is_red(tmp_path):
    code, out = run(wrapper_repo(tmp_path, {"tools/ab_one.py": declared("one")}, exclude=[exclusion("tools/ab_*.py"), exclusion("tools/gone_*.py")]))
    assert code == 1 and "`tools/gone_*.py` of `exclude` takes no tracked file" in out and out.count("takes no tracked file") == 1, out


def test_an_entry_of_exclude_with_no_path_or_a_recursive_one_is_red(tmp_path):
    for i, item in enumerate(({"why": "a reason"}, exclusion("tools/**/ab_one.py"), exclusion("/tools/ab_one.py"))):
        code, out = run(wrapper_repo(tmp_path / str(i), {"tools/ab_one.py": declared("one")}, exclude=[item]))
        assert code == 1 and "no usable `path`" in out and "Fix:" in out, (item, out)


def test_an_exclude_that_is_not_a_list_of_objects_cannot_be_checked(tmp_path):
    code, out = run(wrapper_repo(tmp_path, {}, exclude=["tools/ab_one.py"]))
    assert code == 2 and "`exclude` of" in out and "is not a list of objects" in out, out


def test_exclude_may_only_shorten_against_main_and_is_the_base_while_main_has_none(tmp_path):
    files = {"tools/ab_one.py": declared("one"), "tools/ab_two.py": declared("two")}
    code, out = run(wrapper_repo(tmp_path / "base", files, main=[], exclude=[exclusion("tools/ab_*.py")]))
    assert code == 0, out                               # main has `exclude` too (the helper copies the key): nothing grows
    repo = wrapper_repo(tmp_path / "grows", files, main=[], exclude=[exclusion("tools/ab_one.py")])
    config = json.loads((repo / CONFIG).read_text(encoding="utf-8"))
    config["exclude"] = [exclusion("tools/ab_one.py"), exclusion("tools/ab_two.py")]
    (repo / CONFIG).write_text(json.dumps(config), encoding="utf-8")
    code, out = run(repo)
    assert code == 1 and "`exclude` grows: the entry `tools/ab_two.py` is not in `exclude` of origin/main" in out, out
    assert out.count("`exclude` grows") == 1, out
    repo = wrapper_repo(tmp_path / "nokey", files, main=[])                  # main has no `exclude` at all: the one of the change is the base
    config = json.loads((repo / CONFIG).read_text(encoding="utf-8"))
    assert "exclude" not in config
    config["exclude"] = [exclusion("tools/ab_*.py")]
    (repo / CONFIG).write_text(json.dumps(config), encoding="utf-8")
    code, out = run(repo)
    assert code == 0 and "0 occurrences" in out, out


def test_the_inventory_lists_the_files_each_entry_of_exclude_takes(tmp_path):
    files = {"tools/ab_one.py": declared("one"), "tools/ab_two.py": declared("two"), "docs/other.md": declared("three")}
    repo = wrapper_repo(tmp_path, files, exclude=[exclusion("tools/ab_*.py", "the two tools"), exclusion("tools/nothing.py")])
    done = subprocess.run([sys.executable, str(SCRIPT), "--root", str(repo), "--inventory"], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "exclude tools/ab_*.py: 2 files: tools/ab_one.py, tools/ab_two.py | the two tools" in done.stdout, done.stdout
    assert "exclude tools/nothing.py: 0 files: none |" in done.stdout, done.stdout
    assert "docs/other.md:1:" in done.stdout and "tools/ab_one.py:1:" not in done.stdout, done.stdout


# The files the `exclude` of the real configuration takes, one list for each entry: only the tools of the A/B oracles (the published engine against the
# candidate, two builds of ours) and their tests. A path or a glob that takes a file that is not one of them is red here.
EXPECTED_EXCLUDED = {
    "scripts/ci_ab_host.py": ["scripts/ci_ab_host.py"],
    "scripts/ci_ab_network.py": ["scripts/ci_ab_network.py"],
    "scripts/ci_ab_oracle.py": ["scripts/ci_ab_oracle.py"],
    "tests/test_ab_host.py": ["tests/test_ab_host.py"],
    "tests/test_ab_host_e2e.py": ["tests/test_ab_host_e2e.py"],
    "tests/test_ab_oracle_declared_differences.py": ["tests/test_ab_oracle_declared_differences.py"],
}


def test_the_exclude_of_the_wrapper_takes_exactly_the_files_of_the_ab_tools():
    done = subprocess.run([sys.executable, str(SCRIPT), "--root", str(ROOT), "--inventory"], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    taken = {}
    for line in done.stdout.splitlines():
        if line.startswith("exclude "):
            head = line[len("exclude "):].split(" | ")[0]
            path, _, rest = head.partition(": ")
            taken[path] = [] if rest.endswith("none") else rest.partition(" files: ")[2].split(", ")
    assert taken == EXPECTED_EXCLUDED, taken
    assert [e["path"] for e in json.loads((ROOT / CONFIG).read_text(encoding="utf-8"))["exclude"]] == list(EXPECTED_EXCLUDED)


# ------------------------------------------------------------------------------------------------------------------ the exception files
EXCEPTIONS = "ci/exceptions.json"
LISTED = [{"file": EXCEPTIONS, "list": "exceptions"}]
STOCK_FILE = "tests/test_stock.py"
GOOD_REFERENCE = STOCK_FILE + "::test_the_difference_is_measured"


def exceptions_repo(tmp_path: Path, body, **config) -> Path:
    """A repository whose configuration lists EXCEPTIONS (its text: `body`, a JSON value or a string) and that holds the test STOCK_FILE."""
    text = body if isinstance(body, str) else json.dumps(body, indent=1)
    return wrapper_repo(tmp_path, {EXCEPTIONS: text, STOCK_FILE: THE_TEST}, **dict({"exception_files": LISTED}, **config))


def test_an_empty_list_of_an_exception_file_requires_nothing_and_is_no_debt(tmp_path):
    code, out = run(exceptions_repo(tmp_path, {"exceptions": []}))
    assert code == 0 and "0 occurrences" in out and "0 in the debt" in out, out


def test_an_entry_of_an_exception_file_with_a_good_stock_test_is_green(tmp_path):
    code, out = run(exceptions_repo(tmp_path, {"exceptions": [{"what": "x", "stock_test": GOOD_REFERENCE}]}))
    assert code == 0 and "0 in the debt" in out, out


def test_an_entry_of_an_exception_file_without_a_stock_test_is_red_and_never_debt(tmp_path):
    body = {"exceptions": [{"what": "x", "stock_test": GOOD_REFERENCE}, {"what": "y"}]}
    code, out = run(exceptions_repo(tmp_path, body))
    assert code == 1 and "has no `stock_test`" in out and EXCEPTIONS + ":7:" in out and "0 in the debt" in out, out
    assert "Fix: add \"stock_test\"" in out and "Rule: " in out, out


def test_an_entry_of_an_exception_file_with_a_bad_reference_is_red(tmp_path):
    for label, reference, said in (("file", "%s/test_nowhere.py::test_x" % STOCK_FILE.rpartition("/")[0], "does not exist"),
                                   ("test", STOCK_FILE + "::test_another_one", "does not hold the test test_another_one"),
                                   ("shape", "no-double-colon", "is not written <path>::<name>")):
        code, out = run(exceptions_repo(tmp_path / label, {"exceptions": [{"stock_test": reference}]}))
        assert code == 1 and said in out and EXCEPTIONS + ":3:" in out, (label, out)


def test_a_marker_in_the_description_of_a_listed_file_is_no_occurrence(tmp_path):
    body = {"_provenance": declared("what it lists."), "exceptions": []}
    code, out = run(exceptions_repo(tmp_path / "listed", body))
    assert code == 0 and "0 occurrences" in out, out
    code, out = run(wrapper_repo(tmp_path / "unlisted", {EXCEPTIONS: json.dumps(body)}))
    assert code == 1 and EXCEPTIONS + ":1:" in out and "is declared with no" in out, out


def test_a_listed_file_that_is_missing_or_not_json_or_has_no_list_cannot_be_checked(tmp_path):
    repo = exceptions_repo(tmp_path / "missing", {"exceptions": []})
    (repo / EXCEPTIONS).unlink()
    code, out = run(repo)
    assert code == 2 and "the check cannot run" in out and "is not a file of this repository" in out and RULE in out, out
    code, out = run(exceptions_repo(tmp_path / "text", "[not json"))
    assert code == 2 and "the check cannot run" in out and "is not JSON" in out, out
    for label, body in (("object", {"exceptions": {}}), ("absent", {"other": []}), ("array", [])):
        code, out = run(exceptions_repo(tmp_path / label, body))
        assert code == 2 and "the check cannot run" in out and "is not a list" in out, (label, out)
    code, out = run(exceptions_repo(tmp_path / "shape", {"exceptions": []}, exception_files=[{"file": EXCEPTIONS}]))
    assert code == 2 and "is not a list of {file, list}" in out, out


PINNED_SHA256 = "f282a978059aebf708be48e3be1ccc8c00ed0b212afd97ed258614efb86178ce"


def test_the_script_of_this_repository_is_the_pinned_copy_of_the_reference():
    import hashlib

    found = hashlib.sha256(SCRIPT.read_bytes()).hexdigest()
    assert found == PINNED_SHA256, (
        "the script of this repository is not the pinned copy: the reference copy is `scripts/ci_differences_have_a_stock_test.py` in the core "
        "(`oss-invisible/core`); a change is made there and copied byte for byte into the wrapper (`scripts/ci_differences_have_a_stock_test.py`) "
        "and the series (`tools/differences_have_a_stock_check.py`), and PINNED_SHA256 is updated in the test of each of the three repositories "
        f"(found {found})"
    )
