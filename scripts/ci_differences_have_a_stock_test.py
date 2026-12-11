#!/usr/bin/env python3
"""No difference from retail is declared without the test that compares it (Python >= 3.11, standard library only).

THE RULE is the decision file named by the `rule` of the repository's configuration (a path such as `docs/decisions/<id>.md`): a sentence
that says "the browser differs from Firefox retail or stock" as a residual, known or intended gap, written in code, in a document, in a decision or
in an exception file, exists only with the reference to a test that measures it against retail or stock, on the network or the machine where it
shows. That test is in a round, and the gap is its declared expectation. The case that bought the rule is #651: the text said "only IPv4" and no round had IPv6.

    python <this script> [--root <repo>] [--config <file>] [--main-ref origin/main] [--inventory]

THIS FILE IS THE SAME TEXT IN EVERY REPOSITORY.
THE REFERENCE COPY is the one in the core (`oss-invisible/core`, `scripts/ci_differences_have_a_stock_test.py`); the wrapper (`scripts/ci_differences_have_a_stock_test.py`)
and the series (`tools/differences_have_a_stock_check.py`) each carry a copy of it, and the test of each repository pins the sha256 of its own copy; a change is made in
the core and copied byte for byte into the other two, with the sha256 in the three tests updated.
What differs is in the repository's own configuration, `ci/differences-have-a-stock-test.json`
(or `tools/differences-have-a-stock-test.json`, the first that exists): its `rule` says which decision file is printed in every problem line
(the check refuses, exit 2, when that file is not in the repository), its `kind` says how that repository's rounds are read and the rest of the
file says where they are. Nothing in this script names a repository. One function, `report`, builds every line the check prints; where the
repository has `tools/failure.py` it builds the line with that constructor, and otherwise it writes the same line without the leading FAIL.

THE CHECK
1. SCAN. Every tracked text file (`git ls-files`; a NUL byte in the first 8 KiB means binary and the file is skipped), except this script, the
   configuration, the rule file (the decision that defines the form), the exception files (EXCEPTION FILES below) and the excluded files (EXCLUDED FILES below), is searched, case-insensitively and on word edges, for the sentence that
   says the browser is not as retail or stock is. A sentence counts when it says "the browser differs from retail or stock" and NAMES retail
   or stock in that same sentence (stock Playwright is another product: not a term), or when it calls a difference declared, known, residual,
   intentional, deliberate or remaining with no reference named at all (the bare form, below). Four shapes say so (the name of the marker is the
   `marker` of a debt entry):
     * "difference from retail": (1) a word of difference (difference, deviation, divergence, differ, differs, different, diverge) followed by
       from, against, versus or vs and then retail or stock, with or without "the", "our" or "Firefox" ("a difference from retail", "differs from
       Firefox stock", "different from the stock one"); (2) a difference that is declared, known, residual, intentional, deliberate or remaining,
       in a sentence that also names its reference, before it or after it ("a known difference of the screen against the retail", "a retail browser
       would also show IPv6, and that is a known difference");
     * "differenza dal retail": the same in Italian (differenza, divergenza, diverso, differisce, scostamento; dal, dallo, contro, rispetto al;
       differenza residua, nota, dichiarata).
     * "unlike retail": "unlike retail", "unlike stock", "unlike the Firefox retail".
     * "residual difference", the bare form, English only: residual, known, declared, intentional, deliberate or remaining, then up to two words
       on the same clause, then difference, deviation or divergence, singular or plural, and nothing is asked of the rest of the sentence ("a declared
       residual difference", "DECLARED RESIDUAL DIFFERENCE.", "a known deviation of the screen"). A difference that is called declared is a difference
       of the browser from something, and from retail or stock whether or not the sentence says so (the case #651 wrote "Declared residual
       difference: ... shows only IPv4" and named no reference); it needs the reference as any other. The rules that take a sentence away (below)
       apply to it as to the others, and two more apply to it alone (NOT occurrences): a sentence that compares two builds of ours, and a sentence
       that names Playwright.
   A sentence ends at a full stop, an exclamation or a question mark followed by a space or a line break, and at a blank line; shape (1) is also
   cut at a colon or a semicolon. A line break inside a sentence (and a comment leader after it) does not end it; in code it ends it unless the
   lines are one comment or one string, and a Markdown heading is a sentence of its own.
   NOT occurrences: a statement about retail or stock ("stock does not read the adapters", "behaves like stock"); retail or stock in the next
   sentence (it completes no shape but the bare form, which needs no reference at all); for the bare form only, a sentence that names a comparison
   of two builds of ours (the A/B: "A/B", or "our release" together with "our candidate", or "release and candidate"; "the declared differences of
   the A/B between our release and our candidate") and a sentence that names Playwright (upstream or stock: a difference from Playwright is not one
   from Firefox retail); "undeclared differences"; "unlike retail-capture.yml" (a name that goes on with a hyphen or a letter
   is another word); a phrase quoted whole ("ours differs from stock"); and a clause that, before the word of difference, states a condition, a
   verdict or a generic rule: when, whenever, if, unless, until, whether, where, se, red, every, any, each, all ("fails when the lists differ from
   retail", "every difference from retail is a leak", "RED, ours differs from stock"); and a negation, the past or a hypothesis that stands next
   to the word of difference: no, not, never, nothing, without, was, were, would, with at most 3 words between it and the
   marker, the words separated only by spaces or by a line break and a comment leader, and no punctuation between ("no difference from retail",
   "it does not differ from retail", "it was the only divergence from stock"; with a comma between, or 4 words, the sentence is read as it
   stands: in "not met, the rows differ from stock" the negation no longer reaches the marker); in Markdown, a sentence under the `**Why.**` or `**Don't.**`
   part of a decision; in Python, the message of a `raise` (the verdict of a check).
2. REFERENCE. Every occurrence needs `stock-test: <path>::<name>` in the same paragraph. The paragraph is
     * text and Markdown: up to the blank line;
     * a code comment: the contiguous block of comment lines; a docstring or any multi-line string: its paragraph up to the blank line inside it;
       a code line that is neither is the line (with the strings that continue it) and the comment block right above it;
     * JSON: the same object (the innermost one that holds the string; a `"stock_test": "<path>::<name>"` field is the same reference).
   `<name>` is a function or a class (`def <name>`, `class <name>`), a gtest `Suite.Case` (the macro TEST, TEST_F or TEST_P), or the title of a
   JavaScript case in double quotes (`::"the title"`).
3. VERIFIED. The file exists; it holds that test; the test is in a round, as the `kind` of the configuration reads rounds (below).
4. DEBT. The occurrences of today without a reference are the `debt` of the configuration, a list of
   {"file", "marker", "nth", "closes", "why"}: the file, the marker (its name above), the n-th occurrence of that marker in the file (never a
   line: lines move), the line of the plan that closes it ("<plan>: <label>"), and why it is not done yet. The debt is compared with the one of
   `origin/main` and may only SHORTEN. Red: an entry that main does not have; an occurrence with no reference and no entry; an entry that matches no
   occurrence without a reference ("stale"). While main has no configuration, or no debt in it, the debt of the change that creates it is the base.

EXCEPTION FILES (`exception_files` in the configuration, a list of {"file": "<repo path>", "list": "<key of the list in that JSON file>"})
  A file that lists exceptions to a comparison with retail or stock is read by its structure, never by its description: the scan skips it, and the
  check reads the JSON. Every entry of the list is an object with "stock_test": "<path>::<name>" that passes the reference check of step 3 (the
  file exists, holds the test, the test is in a round); an entry without it, or with a reference that is not good, is a problem, and an entry of an
  exception file never goes to the debt. An empty list requires nothing and is no debt. A listed file that is not there, is not JSON, or whose key
  is not a list refuses the check (exit 2), as any other broken configuration does.

EXCLUDED FILES (`exclude` in the configuration, a list of {"path": "<path>", "why": "<why>"}; absent is the same as empty)
  A file that only speaks of a comparison between two builds of ours (a tool that judges the published engine against a candidate, its tests and
  its data) is taken out of the scan by its file, not by a rule of the text. `path` is an exact path of the repository or a strict glob: fnmatch on
  each segment between the slashes, so `*` never crosses a `/`, and `**` is not read (the entry is a problem). The scan skips every tracked file an
  entry takes, and `--inventory` prints, for each entry, the files it takes. Red, each as a line with where, what and how to correct it: an entry
  with no `path` or no `why` (or an empty one); an entry whose `path` takes no tracked file (an old exclusion); an entry that `--main-ref` does not
  have, once main has an `exclude` list (as for the debt, the list may only shorten; while main has no `exclude`, the one of the change is the base).

KINDS (`kind` in the configuration; a test is in a round when ANY round of its kind covers it)
  core      {"kind": "core", "selection_from": "<tests/test_...py>"}
            The rounds are the pytest commands of the workflows (`.github/workflows/*.yml`), read by the function `invocations(root)` of the
            test file named in `selection_from` (the same reading that says a selection runs on Linux and on Windows). A round covers a file when its
            paths and --ignore take it in and its marker expression (`-m`, addopts included) holds for the marks of the test (the module
            `pytestmark`, the decorators of the class and of the function).
  wrapper   {"kind": "wrapper", "lists": ["ci/required-suites.json"]}
            The rounds are the rows of the lists: a test is in a round when a row names its file whole (`tests/x.py`) or the test itself
            (`tests/x.py::name`) in its "tests".
  series    {"kind": "series",
             "python": [{"prefix": "tools/tests/", "workflow": ".github/workflows/checks.yml", "runs": "python -m pytest -q tools/tests",
                         "systems": ["linux"]}],
             "node": [{"glob": "automation/*/src/juggler/tests/*.test.mjs", "runner": "tools/export_gate.py", "contains": "*.test.mjs",
                       "systems": ["linux"]}],
             "gtest_suites": "tools/gtest-suites.json"}
            A python test is in a round when its file is under a `prefix` and the `workflow` still holds the command `runs` on a line that is not a
            comment; a node case when its file matches a `glob` and the `runner` still holds `contains`; a gtest `Suite.Case` when the suites file has
            a row {"suite": "Suite"} (its `windows_only` and `linux_only` say the systems).

EVERY PROBLEM is one line: `<file>:<line>: <what>. Fix: <how>. Rule: <the `rule` of the configuration>`.
`--inventory` prints every occurrence (file:line, marker, nth, reference or none) and exits 0.
Exit codes: 0 green; 1 red; 2 the check could not run (no configuration, no `rule` or a rule file that is not there, no readable origin/main,
rounds that cannot be read): never green.
"""
from __future__ import annotations

import argparse
import ast
import bisect
import fnmatch
import importlib.util
import io
import json
import re
import subprocess
import sys
import tokenize
from pathlib import Path
from typing import NamedTuple

CONFIG_PATHS = ("ci/differences-have-a-stock-test.json", "tools/differences-have-a-stock-test.json")
SYSTEMS = ("linux", "windows")
NO_RULE = "none (the configuration that names it was not read)"

# What the check looks for is one sentence that says the browser is not as retail or stock is. Three shapes name retail or stock in it. (1) A word
# of difference followed by what it is from: "a difference from retail", "differs from Firefox stock". (2) A difference that is declared, known,
# residual, intentional, deliberate or remaining, in a sentence that also names its reference, before it or after it ("a known difference of the screen
# against retail", "a retail browser would also show IPv6, and that is a known difference"). (3) "unlike retail". A fourth, the bare form (English
# only), is such an adjective and then a difference, a deviation or a divergence within two words, with no reference in the sentence: the case #651
# wrote "Declared residual difference" and the paragraph named retail only in the sentence after it. A statement about retail or stock
# ("stock does not read") says no difference. A sentence goes on over a line break (and a comment leader) and ends at a full stop, "!" or "?"
# followed by a space and at a blank line; shape (1) is also cut at ":" and ";" (a clause). GAP is what may stand inside one.
_LEAD = r"(?:(?:///?|#|\*)[ \t]*)?"
_BREAK = r"[ \t]*\r?\n[ \t]*" + _LEAD + r"(?=\S)"
_GAP = r"(?:[^.!?:;\n]|\.(?=\S)|" + _BREAK + ")"            # inside a clause
_SENTENCE = r"(?:[^.!?\n]|\.(?=\S)|" + _BREAK + ")"         # inside a sentence
_SEP = r"(?:[ \t]+|[ \t]*\r?\n[ \t]*" + _LEAD + ")"
_TERM = r"(?<![\w-])(?:retail|stock)(?![\w-])(?![ \t]+Playwright)"      # `stock Playwright` is the other product: not the term


def _forms(plain: str, named: str, preposition: str, article: str) -> str:
    """The regular expression of one language: shape (1) from `plain` words of difference, `preposition` and `article`; shape (2) from `named`."""
    term = r"(?:%s%s)?(?:Firefox%s)?(?:retail|stock)(?![\w-])(?![ \t]+Playwright)" % (article, _SEP, _SEP)
    return "|".join((r"(?:%s)(?![\w-])%s{0,120}?(?<![\w-])%s%s%s" % (plain, _GAP, preposition, _SEP, term),
                     r"%s%s{0,200}?%s" % (named, _SENTENCE, _TERM),
                     r"%s%s{0,200}?(?<![\w-])%s" % (_TERM, _SENTENCE, named)))


_EN_ADJECTIVES = r"(?:residual|known|declared|intentional|deliberate|remaining)"
_EN_NAMED = r"%s%s(?:differences?|deviations?)(?![\w-])" % (_EN_ADJECTIVES, _SEP)
# The bare form: the adjective, up to two words on the same clause, then the difference; no reference is asked of the sentence.
_EN_BARE = r"(?<![\w-])%s(?:%s[\w'-]+){0,2}%s(?:differences?|deviations?|divergences?)(?![\w-])" % (_EN_ADJECTIVES, _SEP, _SEP)
_IT_NAMED = r"(?:differenz[ae]%s(?:residu|not|dichiarat)[ae]|scostament[oi]%s(?:residu|not|dichiarat)[oi])(?![\w-])" % (_SEP, _SEP)
MARKERS = (
    ("difference from retail", _forms(r"differences?|deviations?|differs?|differing|different|diverges?|divergences?", _EN_NAMED,
                                      r"(?:from|against|versus|vs\.?)", "(?:the|our)")),
    ("differenza dal retail", _forms(r"differenz[ae]|divergenz[ae]|divers[oaie]|differisc\w+|scostament\w+", _IT_NAMED,
                                     r"(?:dal|dallo|dai|contro|rispetto%s(?:al|allo))" % _SEP, "(?:il|lo)")),
    ("unlike retail", r"unlike[ \t]+(?:the[ \t]+|our[ \t]+)?(?:Firefox[ \t]+)?(?:retail|stock)(?![\w-])(?![ \t]+Playwright)"),
)
MARKER_RE = re.compile("|".join("(?P<m%d>(?<!\\w)(?:%s))" % (i, m[1]) for i, m in enumerate(MARKERS)), re.IGNORECASE)
# The bare form is read after the others and only where none of them matched: a sentence that names retail or stock keeps the marker (and the
# `nth`) it has always had, so the debt entries written for it stay as they are.
BARE = ("residual difference", _EN_BARE)
BARE_RE = re.compile("(?<!\\w)(?:%s)" % BARE[1], re.IGNORECASE)
MARKER_NAMES = tuple(m[0] for m in MARKERS) + (BARE[0],)
# The bare form says "a declared difference" and no more, so the sentence it stands in tells what the difference is from. Two sentences are about
# something else than a difference from Firefox retail, and the bare form does not count there: a comparison of two builds of ours (the A/B: "A/B",
# or "our release" together with "our candidate", or "release and candidate"), and a difference from Playwright (upstream or stock), which is
# another product. The shapes that name retail or stock are not touched by either.
_SENTENCE_END = re.compile(r"[.!?][ \t]*(?:\r?\n|[ \t])|\r?\n[ \t]*\r?\n")
_BUILDS_OF_OURS = (re.compile(r"(?<![\w/.-])A/B(?![\w/])"),
                   re.compile(r"(?<![\w-])release[ \t]+and[ \t]+(?:our[ \t]+)?candidate(?![\w-])", re.IGNORECASE),
                   re.compile(r"(?<![\w-])our[ \t]+release(?![\w-])[\s\S]*?(?<![\w-])our[ \t]+candidate(?![\w-])|"
                              r"(?<![\w-])our[ \t]+candidate(?![\w-])[\s\S]*?(?<![\w-])our[ \t]+release(?![\w-])", re.IGNORECASE))
_PLAYWRIGHT = re.compile(r"(?<![\w-])Playwright(?![\w-])", re.IGNORECASE)


def sentence_around(text: str, found: re.Match) -> str:
    """The sentence the match stands in: from the end of the last sentence break before it to the next one after it."""
    before = [b for b in _SENTENCE_END.finditer(text, max(0, found.start() - 600), found.start())]
    after = _SENTENCE_END.search(text, found.end())
    return text[before[-1].end() if before else max(0, found.start() - 600):after.start() + 1 if after else len(text)]


def is_about_something_else(text: str, found: re.Match) -> bool:
    """Does the sentence of a bare match compare two builds of ours or name Playwright: a difference that is not one from Firefox retail?"""
    sentence = sentence_around(text, found)
    return _PLAYWRIGHT.search(sentence) is not None or any(rule.search(sentence) for rule in _BUILDS_OF_OURS)


def find_markers(text: str) -> list[tuple[re.Match, str]]:
    """Every marker of the text as (match, name), in the order of the text: the shapes that name retail or stock first, then the bare form
    where it does not overlap one of them and its sentence is not about two builds of ours or about Playwright."""
    named = [(m, MARKER_NAMES[int(m.lastgroup[1:])]) for m in MARKER_RE.finditer(text)]
    bare = [(m, BARE[0]) for m in BARE_RE.finditer(text)
            if not any(n.start() < m.end() and m.start() < n.end() for n, _ in named) and not is_about_something_else(text, m)]
    return sorted(named + bare, key=lambda pair: pair[0].start())
# What comes before the marker, in its own clause, can take the claim away: a condition ("fails when the lists differ from retail"), the verdict
# of a comparison ("RED, ours differs from stock"), a generic statement ("every difference from retail is a leak"), a negation ("no difference
# from retail"), a hypothesis ("would be a divergence from retail") or the past ("it was the only divergence from stock") says no difference of
# the browser from retail is declared now. The condition words, the verdict and the generic words bear on the whole clause: one of them in the last
# 60 characters before the marker is enough (_NO_CLAIM). The words of negation, of the past and of hypothesis bear on the marker only when they stand
# next to it: at most 3 words between the word and the start of the marker, the words separated only by spaces or by a line break followed by a
# comment leader, with no punctuation between (a comma, a colon, a semicolon, a quote or a bracket breaks it), so that the
# negation of "not met, the rows differ from stock" does not reach the marker (_NO_CLAIM_NEXT).
_CLAUSE_START = re.compile(r"[.!?:;][ \t]*(?:\r?\n|[ \t])|\r?\n[ \t]*\r?\n")
_NO_CLAIM = re.compile(r"(?<![\w-])(?:when|whenever|if|unless|until|whether|where|red|every|any|each|all|se)(?![\w-])", re.IGNORECASE)
_NEXT_SEP = r"(?:[ \t]+|[ \t]*\r?\n[ \t]*(?:(?:/{2,3}|/\*|#|\*)[ \t]*)?)"
_NO_CLAIM_NEXT = re.compile(r"(?<![\w-])(?:no|not|never|nothing|without|was|were|would)(?![\w-])(?:%s[\w-]+){0,3}%s?$" % (_NEXT_SEP, _NEXT_SEP),
                            re.IGNORECASE)


_RULE_PART = re.compile(r"^\*\*(Rule|Enforced by|Why|Files|Don't)\.\*\*")


def explains_a_rule(lines: list[str], at: int) -> bool:
    """Is line `at` (1-based) of a decision under its `**Why.**` or `**Don't.**` part: the reason for a rule and what it forbids declare no difference."""
    for n in range(at, 0, -1):
        part = _RULE_PART.match(lines[n - 1].strip())
        if part:
            return part.group(1) in ("Why", "Don't")
    return False


def raise_spans(text: str) -> list[tuple[int, int]]:
    """The lines of every `raise` statement of a Python source: the message of an exception is the verdict of a check, not a declaration."""
    try:
        return [(n.lineno, n.end_lineno) for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Raise)]
    except (SyntaxError, ValueError):
        return []


def is_claim(text: str, suffix: str, lines: list[str], facts, found: re.Match, raises: list) -> bool:
    """Does the match state a gap between the browser and retail or stock? False for what a clause before it takes away (_NO_CLAIM, and
    _NO_CLAIM_NEXT when the word stands next to the marker), for a phrase quoted whole ("ours differs from stock": a mention), for a match that
    runs over lines that are not one comment, one string or one paragraph of prose, in Markdown for a sentence under the `**Why.**` or
    `**Don't.**` part of a decision, and in Python for the message of a `raise`."""
    start = found.start()
    before = text[max(0, start - 400):start]
    boundaries = list(_CLAUSE_START.finditer(before))
    if boundaries:
        before = before[boundaries[-1].end():]
    if _NO_CLAIM.search(before[-60:]) or _NO_CLAIM_NEXT.search(before):
        return False
    if suffix not in JSON_SUFFIXES:
        quote = re.search(r"([\"`])[^\"`\n]{0,20}$", text[max(0, start - 21):start])
        if quote and re.match(r"[^\"`\n]{0,30}" + re.escape(quote.group(1)), text[found.end():]):
            return False
    first = text.count("\n", 0, start) + 1
    last = text.count("\n", 0, found.end()) + 1
    if suffix == ".md" and explains_a_rule(lines, first):
        return False
    if any(a <= first <= b for a, b in raises):
        return False
    if last == first:
        return True
    if suffix in JSON_SUFFIXES:
        return False                    # a JSON string does not wrap
    if suffix in PY_SUFFIXES and facts is not None:
        comment_only, spans, _ = facts
        return all(n in comment_only or any(s <= n <= e for s, e in spans) for n in range(first, last + 1))
    if suffix in HASH_SUFFIXES or suffix in SLASH_SUFFIXES:
        return all(lines[n - 1].lstrip().startswith(("#", "//", "/*", "*")) for n in range(first, last + 1))
    return not (suffix == ".md" and lines[first - 1].lstrip().startswith("#"))      # a Markdown heading is a sentence of its own


_NAME = r"\"[^\"\r\n]+\"|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?"
REF_RE = re.compile(r"stock-test:[ \t]*(?P<path>[^\s:`'\"<>()\[\]|]+)::(?P<name>%s)" % _NAME)
EXC_REF_RE = re.compile(r"(?P<path>[^\s:]+)::(?P<name>%s)" % _NAME)
REF_JSON_RE = re.compile(r"\"stock_test\"[ \t]*:[ \t]*\"(?P<path>[^\"\s:]+)::(?P<name>[^\"\s]+)\"")
CLOSES_RE = re.compile(r"^\d+: \S.*$")

PY_SUFFIXES = {".py", ".pyi"}
HASH_SUFFIXES = {".sh", ".bash", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".ps1", ".gitignore", ".gitattributes"}
SLASH_SUFFIXES = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".rs", ".java", ".go", ".css"}
JSON_SUFFIXES = {".json"}


class Refused(Exception):
    """The check cannot run (exit code 2). Its text is a line built by `report`."""


# The rule every line names, and the constructor of the failures of the repository when it has one (tools/failure.py). Set by `bind_rule`.
_STATE: dict = {"rule": None, "failure": None}


def report(where: str, what: str, fix: str) -> str:
    """The one place that builds a line the check prints: `<where>: <what>. Fix: <fix>. Rule: <rule>`. A repository with `tools/failure.py`
    gets the line from that constructor (`FAIL <where>: ...`, the rule being the id of its decision file); any other gets the same line without FAIL."""
    rule, failure = _STATE["rule"], _STATE["failure"]
    if failure is not None:
        return str(failure.Failure(where, what, fix, rule.removeprefix("docs/decisions/").removesuffix(".md")))
    return "%s: %s. Fix: %s. Rule: %s" % (where, what, fix, rule or NO_RULE)


def refusal(what: str, fix: str) -> str:
    return report("differences-have-a-stock-test", "the check cannot run: " + what, fix)


def bind_rule(root: Path, config_rel: str, cfg: dict) -> None:
    """Read `rule` of the configuration: a file of this repository. Refuses (exit 2) when it is not there; from then on every line names it."""
    _STATE["rule"] = _STATE["failure"] = None
    rule = cfg.get("rule")
    if not isinstance(rule, str) or not rule.strip():
        raise Refused(refusal("%s has no `rule`" % config_rel, "add \"rule\": \"docs/decisions/<id>.md\" to %s, the decision file that holds this rule" % config_rel))
    _STATE["rule"] = rule
    target = (root / rule).resolve()
    inside = target == root.resolve() or root.resolve() in target.parents
    if not inside or not target.is_file():
        raise Refused(refusal("the rule file %s of %s is not a file of this repository" % (rule, config_rel),
                              "write the decision at %s, or point `rule` in %s at the decision that holds the rule" % (rule, config_rel)))
    library = root / "tools" / "failure.py"
    if library.is_file() and re.fullmatch(r"docs/decisions/[a-z][a-z0-9]*(?:-[a-z0-9]+)+\.md", rule):
        spec = importlib.util.spec_from_file_location("_failure_of_the_repository", library)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _STATE["failure"] = module


class Occurrence(NamedTuple):
    file: str
    marker: str
    nth: int
    line: int
    text: str            # the line the marker starts on, trimmed
    refs: tuple          # ((path, name), ...) found in the paragraph


# ---------------------------------------------------------------------------------------------------------------------- git
def git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as err:
        raise Refused(refusal("git cannot be run: %s" % err, "install git and put it on the PATH, then run the check again"))
    if check and done.returncode != 0:
        raise Refused(refusal("git %s failed: %s" % (" ".join(args), done.stderr.strip()), "run the same git command by hand in the repository and correct what it reports"))
    return done


def tracked_files(root: Path) -> list[str]:
    out = git(root, "ls-files", "-z").stdout
    return sorted(p for p in out.split("\0") if p)


def read_text(path: Path) -> str | None:
    """The text of a file; None for a binary (a NUL byte in the first 8 KiB) or a file that is not there."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------------------------------------------------- paragraphs
def _blank_paragraph(lines: list[str], at: int, lo: int = 1, hi: int | None = None) -> tuple[int, int]:
    """The run of non-blank lines around line `at` (1-based), inside [lo, hi]."""
    hi = len(lines) if hi is None else hi
    a = b = at
    while a > lo and lines[a - 2].strip():
        a -= 1
    while b < hi and lines[b].strip():
        b += 1
    return a, b


def _comment_block(lines: list[str], at: int, is_comment) -> tuple[int, int]:
    a = b = at
    while a > 1 and is_comment(a - 1):
        a -= 1
    while b < len(lines) and is_comment(b + 1):
        b += 1
    return a, b


def _comment_above(lines: list[str], at: int, is_comment) -> int:
    a = at
    while a > 1 and is_comment(a - 1):
        a -= 1
    return a


def python_facts(text: str):
    """(comment-only lines, multi-line string spans, the kinds of tokens of each line) from tokenize; None when the source does not tokenize."""
    comment_only, spans, kinds = set(), [], {}
    string_types = {"STRING", "FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END"}
    skip = {"NEWLINE", "NL", "INDENT", "DEDENT", "ENDMARKER", "ENCODING"}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            name = tokenize.tok_name[tok.type]
            row = tok.start[0]
            if name == "COMMENT":
                if not tok.line[:tok.start[1]].strip():
                    comment_only.add(row)
                kinds.setdefault(row, set()).add("#")
            elif name in string_types:
                for r in range(row, tok.end[0] + 1):
                    kinds.setdefault(r, set()).add("S")
                if tok.end[0] > row and name != "FSTRING_START":
                    spans.append((row, tok.end[0]))
            elif name not in skip:
                kinds.setdefault(row, set()).add("C")
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    return comment_only, spans, kinds


def paragraph(suffix: str, text: str, lines: list[str], offset: int, line: int, facts) -> tuple[str, int]:
    """(the text of the paragraph that holds the occurrence, the line it starts on)."""
    def join(a: int, b: int) -> tuple[str, int]:
        return "\n".join(lines[a - 1:b]), a

    if suffix in JSON_SUFFIXES:
        return _json_paragraph(text, offset, lines, line)
    if suffix in PY_SUFFIXES and facts is not None:
        comment_only, spans, kinds = facts
        for s, e in spans:
            if s <= line <= e:
                return join(*_blank_paragraph(lines, line, s, e))
        if line in comment_only:
            return join(*_comment_block(lines, line, lambda n: n in comment_only))
        a = b = line
        while a > 1 and kinds.get(a - 1) == {"S"}:
            a -= 1
        while b < len(lines) and kinds.get(b + 1) == {"S"}:
            b += 1
        return join(_comment_above(lines, a, lambda n: n in comment_only), b)
    if suffix in HASH_SUFFIXES or (suffix in PY_SUFFIXES):
        def is_comment(n: int) -> bool:
            return lines[n - 1].lstrip().startswith("#")
        if is_comment(line):
            return join(*_comment_block(lines, line, is_comment))
        return join(_comment_above(lines, line, is_comment), line)
    if suffix in SLASH_SUFFIXES:
        def is_slash_comment(n: int) -> bool:
            return lines[n - 1].lstrip().startswith(("//", "/*", "*"))
        if is_slash_comment(line):
            return join(*_comment_block(lines, line, is_slash_comment))
        return join(_comment_above(lines, line, is_slash_comment), line)
    return join(*_blank_paragraph(lines, line))


def _json_paragraph(text: str, offset: int, lines: list[str], line: int) -> tuple[str, int]:
    """The innermost object that holds the offset, without the objects inside it; the string alone when no object holds it."""
    spans, stack, in_str, esc = [], [], False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            spans.append((stack.pop(), i + 1))
    holding = [(s, e) for s, e in spans if s <= offset < e]
    if holding:
        s, e = max(holding)
        chars = list(text[s:e])
        for cs, ce in spans:
            if s < cs and ce <= e:
                for k in range(cs - s, ce - s):
                    if chars[k] not in "\r\n":
                        chars[k] = " "
        return "".join(chars), text.count("\n", 0, s) + 1
    a = text.rfind('"', 0, offset)
    b = text.find('"', offset)
    if a < 0 or b < 0:
        return lines[line - 1], line
    return text[a:b + 1], line


# ---------------------------------------------------------------------------------------------------------------------- scan
def scan(root: Path, skip: set[str]) -> list[Occurrence]:
    out = []
    for rel in tracked_files(root):
        if rel in skip or Path(rel).name in skip:
            continue
        text = read_text(root / rel)
        if text is None:
            continue
        suffix = Path(rel).suffix.lower() if Path(rel).suffix else Path(rel).name.lower()
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        facts = python_facts(text) if suffix in PY_SUFFIXES else None
        found = find_markers(text)
        raises = raise_spans(text) if found and suffix in PY_SUFFIXES else []
        matches = [(m, name) for m, name in found if is_claim(text, suffix, lines, facts, m, raises)]
        if not matches:
            continue
        newlines = [m.start() for m in re.finditer("\n", text)]
        counts: dict[str, int] = {}
        for m, name in matches:
            counts[name] = counts.get(name, 0) + 1
            line = bisect.bisect_left(newlines, m.start()) + 1
            body, _ = paragraph(suffix, text, lines, m.start(), line, facts)
            refs = tuple((r.group("path").replace("\\", "/"), r.group("name")) for r in REF_RE.finditer(body))
            if suffix in JSON_SUFFIXES:
                refs += tuple((r.group("path").replace("\\", "/"), r.group("name")) for r in REF_JSON_RE.finditer(body))
            out.append(Occurrence(rel, name, counts[name], line, lines[line - 1].strip(), refs))
    return out


# ---------------------------------------------------------------------------------------------------------------------- is the test there
def find_test(source: str, rel: str, name: str) -> str | None:
    """None when `rel` holds the test `name`; else what is missing."""
    suffix = Path(rel).suffix.lower()
    if suffix in {".cc", ".cpp", ".cxx", ".h", ".hpp"}:
        suite, dot, case = name.partition(".")
        if not dot:
            return "a gtest is named Suite.Case, and `%s` has no dot" % name
        if re.search(r"\bTEST(?:_F|_P)?\s*\(\s*%s\s*,\s*%s\s*\)" % (re.escape(suite), re.escape(case)), source):
            return None
        return "no TEST, TEST_F or TEST_P(%s, %s) in it" % (suite, case)
    if suffix in {".js", ".mjs", ".cjs", ".ts"}:
        title = name.strip('"')
        if re.search(r"\b(?:test|it)(?:\.\w+)?\s*\(\s*([\"'`])%s\1" % re.escape(title), source):
            return None
        return "no test or it case titled \"%s\" in it" % title
    if re.search(r"^[ \t]*(?:async[ \t]+)?(?:def|class)[ \t]+%s\b" % re.escape(name), source, re.MULTILINE):
        return None
    return "no `def %s` and no `class %s` in it" % (name, name)


def python_marks(source: str, name: str) -> set[str] | None:
    """The pytest marks of the function or class `name`: the module's `pytestmark`, the decorators and `pytestmark` of its classes, its own decorators."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None

    def marks_in(node) -> set[str]:
        return set(re.findall(r"(?:pytest\.)?mark\.(\w+)", ast.unparse(node)))

    def pytestmark_of(body) -> set[str]:
        found: set[str] = set()
        for stmt in body:
            if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets):
                found |= marks_in(stmt.value)
        return found

    def walk(body, inherited: set[str]) -> set[str] | None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                own = inherited | {m for d in node.decorator_list for m in marks_in(d)}
                if node.name == name:
                    return own | (pytestmark_of(node.body) if isinstance(node, ast.ClassDef) else set())
                if isinstance(node, ast.ClassDef):
                    found = walk(node.body, own | pytestmark_of(node.body))
                    if found is not None:
                        return found
        return None

    return walk(tree.body, pytestmark_of(tree.body))


def marker_expression_holds(expr: str, marks: set[str]) -> bool:
    """pytest's `-m` expression over the marks of a test (`not slow and not e2e`); an expression that cannot be read selects the test."""
    expr = expr.strip()
    if not expr:
        return True
    try:
        tree = ast.parse(expr, mode="eval").body
    except SyntaxError:
        return True

    def value(node) -> bool:
        if isinstance(node, ast.BoolOp):
            parts = [value(v) for v in node.values]
            return all(parts) if isinstance(node.op, ast.And) else any(parts)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not value(node.operand)
        if isinstance(node, ast.Name):
            return node.id in marks
        return True

    return value(tree)


# ---------------------------------------------------------------------------------------------------------------------- the rounds of each kind
# Each reader answers: the rounds that cover the test `name` of the file `rel`, as [(where, systems)]. An empty list is "in no round".
def rounds_core(root: Path, cfg: dict, rel: str, name: str, source: str) -> list[tuple[str, set[str]]]:
    where = cfg.get("selection_from")
    path = root / where if where else None
    if path is None or not path.is_file():
        raise Refused(refusal("the core kind needs `selection_from`, the test file that reads the pytest commands of the workflows; %r is not a file" % where,
                              "set `selection_from` in the configuration to the test file that defines invocations(root)"))
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location("_selection_reader_of_the_rounds", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        invocations = module.invocations(root)
    except Exception as err:   # an import that is missing (pytest, yaml) or a workflow that does not parse: the rounds cannot be read
        raise Refused(refusal("the rounds of the workflows cannot be read through %s: %s: %s" % (where, type(err).__name__, err),
                              "make the workflows under .github/workflows parse and install what %s imports" % where))
    finally:
        sys.path.remove(str(path.parent))
    marks = python_marks(source, name) or set()
    covering = []
    for inv in invocations:
        place, paths, ignores, expr = inv["selection"]
        if place not in (".", ""):
            continue
        if any(rel == ig.rstrip("/") or rel.startswith(ig.rstrip("/") + "/") or fnmatch.fnmatch(rel, ig) for ig in ignores):
            continue
        taken = not paths
        for p in paths:
            base, _, node = p.partition("::")
            base = base.rstrip("/")
            if "<computed>" in p:
                continue
            if base in ("", ".") or rel.startswith(base + "/") or (rel == base and (not node or node == name)):
                taken = True
        if taken and marker_expression_holds(expr, marks):
            covering.append((inv["at"], set(inv["systems"])))
    return covering


def rounds_wrapper(root: Path, cfg: dict, rel: str, name: str, source: str) -> list[tuple[str, set[str]]]:
    covering = []
    for listing in cfg.get("lists", []):
        try:
            rows = json.loads((root / listing).read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise Refused(refusal("the list of suites %s cannot be read: %s" % (listing, err), "make %s valid JSON, or correct the path in `lists` of the configuration" % listing))
        for row in rows:
            for entry in row.get("tests", []):
                path, _, node = entry.partition("::")
                if path.replace("\\", "/") == rel and (not node or node == name):
                    covering.append(("%s:%s" % (listing, row.get("id", "?")), set(row.get("os", SYSTEMS))))
    return covering


def rounds_series(root: Path, cfg: dict, rel: str, name: str, source: str) -> list[tuple[str, set[str]]]:
    covering = []
    for item in cfg.get("python", []):
        if rel.startswith(item["prefix"]) and Path(rel).name.startswith("test_") and rel.endswith(".py"):
            workflow = root / item["workflow"]
            text = workflow.read_text(encoding="utf-8") if workflow.is_file() else ""
            for n, row in enumerate(text.splitlines(), 1):
                if item["runs"] in row and not row.lstrip().startswith("#"):
                    covering.append(("%s:%d" % (item["workflow"], n), set(item.get("systems", ["linux"]))))
                    break
    for item in cfg.get("node", []):
        runner = root / item["runner"]
        if fnmatch.fnmatch(rel, item["glob"]) and runner.is_file() and item["contains"] in runner.read_text(encoding="utf-8"):
            covering.append((item["runner"], set(item.get("systems", ["linux"]))))
    suites = cfg.get("gtest_suites")
    if suites and Path(rel).suffix.lower() in {".cc", ".cpp", ".cxx", ".h", ".hpp"}:
        try:
            rows = json.loads((root / suites).read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise Refused(refusal("the suites file %s cannot be read: %s" % (suites, err), "make %s valid JSON, or correct `gtest_suites` in the configuration" % suites))
        suite = name.partition(".")[0]
        for row in rows:
            if row.get("suite") == suite:
                systems = {"windows"} if row.get("windows_only") else {"linux"} if row.get("linux_only") else set(SYSTEMS)
                covering.append((suites + ":" + suite, systems))
    return covering


KINDS = {"core": rounds_core, "wrapper": rounds_wrapper, "series": rounds_series}


def rounds_of(root: Path, cfg: dict, rel: str, name: str) -> list[tuple[str, set[str]]]:
    """The rounds that cover the test `name` of the file `rel`, [(where, systems)], for the kind of the configuration."""
    kind = cfg.get("kind")
    if kind not in KINDS:
        raise Refused(refusal("the configuration says kind %r; the kinds are %s" % (kind, ", ".join(sorted(KINDS))),
                              "set `kind` in the configuration to one of %s" % ", ".join(sorted(KINDS))))
    source = (root / rel).read_text(encoding="utf-8", errors="replace")
    return KINDS[kind](root, cfg, rel, name, source)


def check_reference(root: Path, cfg: dict, path: str, name: str) -> tuple[str | None, list]:
    """(what is wrong with the reference or None, the rounds that cover the test)."""
    target = (root / path).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        return "the file %s is outside the repository" % path, []
    if not target.is_file():
        return "the file %s does not exist" % path, []
    source = target.read_text(encoding="utf-8", errors="replace")
    missing = find_test(source, path, name)
    if missing:
        return "%s does not hold the test %s (%s)" % (path, name, missing), []
    rounds = rounds_of(root, cfg, path, name)
    if not rounds:
        return "the test %s::%s is in no round of this repository" % (path, name), []
    return None, rounds


# ---------------------------------------------------------------------------------------------------------------------- the debt
def debt_key(entry: dict) -> tuple:
    return entry.get("file"), entry.get("marker"), entry.get("nth")


def main_list(root: Path, ref: str, config_rel: str, key: str) -> list | None:
    """The list `key` (`debt` or `exclude`) of the configuration of `ref`; None when main has no configuration (or no such list in it) yet."""
    if git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False).returncode != 0:
        raise Refused(refusal("%s cannot be read: the debt may only shorten against it" % ref, "fetch it with git fetch origin main, or give --main-ref a ref that exists"))
    if Path(config_rel).is_absolute() or not git(root, "ls-tree", "--name-only", ref, "--", config_rel).stdout.strip():
        return None   # a configuration given from outside the repository (--config) has no copy on main
    shown = git(root, "show", "%s:%s" % (ref, config_rel))
    try:
        found = json.loads(shown.stdout).get(key)
    except ValueError as err:
        raise Refused(refusal("the configuration of %s is not JSON: %s" % (ref, err), "correct the JSON of the configuration on %s" % ref))
    return found if isinstance(found, list) else None


def entry_lines(config_text: str) -> list[int]:
    """The line of each entry of `debt` in the configuration (an entry is a flat object)."""
    start = config_text.find('"debt"')
    lines = []
    for m in re.finditer(r"\{[^{}]*\}", config_text[start:] if start >= 0 else ""):
        lines.append(config_text.count("\n", 0, start + m.start()) + 1)
    return lines


# ---------------------------------------------------------------------------------------------------------------------- the excluded files
def list_of_objects(cfg: dict, key: str, config_rel: str, shape: str) -> list:
    """The list `key` of the configuration (absent: empty); refuses (exit 2) a value that is not a list of objects."""
    listed = cfg.get(key, [])
    if not isinstance(listed, list) or not all(isinstance(e, dict) for e in listed):
        raise Refused(refusal("`%s` of %s is not a list of objects" % (key, config_rel), "write `%s` in %s as a list of %s" % (key, config_rel, shape)))
    return listed


def matches_path(pattern: str, rel: str) -> bool:
    """A path is an exact path of the repository or a strict glob: fnmatch on each segment, so `*` never crosses a `/`."""
    parts, names = pattern.split("/"), rel.split("/")
    return len(parts) == len(names) and all(fnmatch.fnmatchcase(n, p) for p, n in zip(parts, names))


def excluded_files(cfg: dict, config_rel: str, files: list[str]) -> list[tuple[dict, list[str]]]:
    """Each entry of `exclude` with the tracked files it takes ([] for an entry that is malformed or takes none)."""
    out = []
    for e in list_of_objects(cfg, "exclude", config_rel, "{path, why}"):
        pattern = e.get("path")
        ok = isinstance(pattern, str) and pattern.strip() and "**" not in pattern and not pattern.startswith("/")
        out.append((e, [rel for rel in files if matches_path(pattern, rel)] if ok else []))
    return out


def judge_exclude(cfg: dict, config_rel: str, config_text: str, files: list[str], main: list | None, main_ref: str) -> list[str]:
    """The problems of `exclude`: an entry with no `path` (or a recursive or absolute one), with no `why`, that takes no tracked file (an old
    exclusion), or, when main has the list, that main does not have."""
    problems: list[str] = []
    lines = element_lines(config_text, "exclude")
    main_paths = None if main is None else {m.get("path") for m in main if isinstance(m, dict)}
    for i, (e, taken) in enumerate(excluded_files(cfg, config_rel, files)):
        where = "%s:%d" % (config_rel, lines[i] if i < len(lines) else 1)
        pattern = e.get("path")
        if not isinstance(pattern, str) or not pattern.strip() or "**" in pattern or pattern.startswith("/"):
            problems.append(report(where, "an entry of `exclude` has no usable `path` (%r)" % (pattern,),
                                    "write `path` as a path of the repository or a glob with no `**`, e.g. \"scripts/ci_ab_*.py\""))
            continue
        if not isinstance(e.get("why"), str) or not e["why"].strip():
            problems.append(report(where, "the entry `%s` of `exclude` has no `why`" % pattern, "say why the files only speak of what they are, never of a difference from retail or stock"))
        if not taken:
            problems.append(report(where, "the entry `%s` of `exclude` takes no tracked file: an old exclusion" % pattern, "remove the entry, or correct its `path`"))
        if main_paths is not None and pattern not in main_paths:
            problems.append(report(where, "`exclude` grows: the entry `%s` is not in `exclude` of %s" % (pattern, main_ref),
                                    "`exclude` may only shorten; write the test that measures the difference, or " + FIX_WRITE))
    return problems


# ---------------------------------------------------------------------------------------------------------------------- the exception files
def exception_files(cfg: dict, config_rel: str) -> list[tuple[str, str]]:
    """The `exception_files` of the configuration as [(file, list key)]; refuses (exit 2) a value that is not a list of {file, list}."""
    listed = cfg.get("exception_files", [])
    well_formed = isinstance(listed, list) and all(
        isinstance(e, dict) and isinstance(e.get("file"), str) and e["file"].strip() and isinstance(e.get("list"), str) and e["list"].strip() for e in listed)
    if not well_formed:
        raise Refused(refusal("`exception_files` of %s is not a list of {file, list}" % config_rel,
                              "write `exception_files` in %s as a list of {\"file\": \"<repo path>\", \"list\": \"<key of the list in that JSON file>\"}" % config_rel))
    return [(Path(e["file"]).as_posix(), e["list"]) for e in listed]


def element_lines(text: str, key: str) -> list[int]:
    """The line each element of the list `key` starts on in the JSON text (empty when the list cannot be walked: the caller falls back to line 1)."""
    found = re.search(r'"%s"\s*:\s*\[' % re.escape(key), text)
    if not found:
        return []
    decoder, pos, out = json.JSONDecoder(), found.end(), []
    try:
        while True:
            while text[pos] in " \t\r\n,":
                pos += 1
            if text[pos] == "]":
                return out
            _, end = decoder.raw_decode(text, pos)
            out.append(text.count("\n", 0, pos) + 1)
            pos = end
    except (ValueError, IndexError):
        return out


def judge_exception_files(root: Path, cfg: dict, config_rel: str) -> list[str]:
    """The problems of the exception files: every entry of each list needs a `stock_test` that passes the reference check. Refuses (exit 2) a listed
    file that is not there, is not JSON, or whose key is not a list."""
    problems: list[str] = []
    for rel, key in exception_files(cfg, config_rel):
        path = (root / rel).resolve()
        if root.resolve() not in path.parents or not path.is_file():
            raise Refused(refusal("the exception file %s named in `exception_files` of %s is not a file of this repository" % (rel, config_rel),
                                  "write the file, or remove it from `exception_files` in %s" % config_rel))
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            data = json.loads(text)
        except ValueError as err:
            raise Refused(refusal("the exception file %s is not JSON: %s" % (rel, err), "correct the JSON of %s, or remove it from `exception_files` in %s" % (rel, config_rel)))
        items = data.get(key) if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise Refused(refusal("the key %r of the exception file %s is not a list" % (key, rel),
                                  "make %r a list in %s, or correct `list` in `exception_files` of %s" % (key, rel, config_rel)))
        lines = element_lines(text, key)
        fix = "add \"stock_test\": \"<path>::<name>\" naming the test that runs the comparison these exceptions are an expected outcome of, or remove the entry"
        for i, item in enumerate(items):
            where = "%s:%d" % (rel, lines[i] if i < len(lines) else 1)
            reference = item.get("stock_test") if isinstance(item, dict) else None
            if not isinstance(reference, str) or not reference.strip():
                problems.append(report(where, "an entry of the exception list `%s` has no `stock_test`" % key, fix))
                continue
            parsed = EXC_REF_RE.fullmatch(reference.strip().replace("\\", "/"))
            if not parsed:
                problems.append(report(where, "the `stock_test` %r of an entry of the exception list `%s` is not written <path>::<name>" % (reference, key), fix))
                continue
            wrong, _ = check_reference(root, cfg, parsed.group("path"), parsed.group("name"))
            if wrong:
                problems.append(report(where, "the `stock_test` %s of an entry of the exception list `%s` is not good: %s" % (reference, key, wrong),
                                        "point it at a test that exists and runs in a round, or " + fix))
    return problems


# ---------------------------------------------------------------------------------------------------------------------- the verdict
FIX_WRITE = ("write the test that measures it against retail or stock and put `stock-test: <path>::<name>` in the paragraph, "
             "or remove the difference")


def judge(root: Path, cfg: dict, config_rel: str, config_text: str, main_ref: str, skip: set[str]) -> tuple[list[str], dict]:
    problems: list[str] = []
    debt = cfg.get("debt", [])
    if not isinstance(debt, list) or not all(isinstance(e, dict) for e in debt):
        raise Refused(refusal("`debt` of %s is not a list of objects" % config_rel, "write `debt` in %s as a list of {file, marker, nth, closes, why}" % config_rel))
    where_entry = entry_lines(config_text)

    def at(i: int) -> str:
        return "%s:%d" % (config_rel, where_entry[i] if i < len(where_entry) else 1)

    entries: dict[tuple, int] = {}
    for i, e in enumerate(debt):
        bad = [k for k in ("file", "marker", "nth", "closes", "why") if k not in e]
        if bad:
            problems.append(report(at(i), "a debt entry lacks %s" % ", ".join(bad), "write {file, marker, nth, closes, why}"))
            continue
        if e["marker"] not in MARKER_NAMES:
            problems.append(report(at(i), "the marker %r of a debt entry is not one of the markers" % e["marker"],
                                    "use one of: " + ", ".join(MARKER_NAMES)))
        if not isinstance(e["nth"], int) or e["nth"] < 1:
            problems.append(report(at(i), "`nth` of a debt entry is not a positive integer", "count the occurrences of the marker in the file from 1"))
        if not isinstance(e["closes"], str) or not CLOSES_RE.match(e["closes"]):
            problems.append(report(at(i), "`closes` of a debt entry is not written \"<plan>: <label>\"", "name the line of the plan that closes it, e.g. \"74: E1\""))
        if not isinstance(e["why"], str) or not e["why"].strip():
            problems.append(report(at(i), "a debt entry has no `why`", "say why the test is not written yet"))
        if debt_key(e) in entries:
            problems.append(report(at(i), "two debt entries name the same occurrence (%s, %s, %s)" % debt_key(e), "delete the second of the two entries"))
        entries[debt_key(e)] = i

    problems += judge_exception_files(root, cfg, config_rel)
    files = tracked_files(root)
    problems += judge_exclude(cfg, config_rel, config_text, files, main_list(root, main_ref, config_rel, "exclude"), main_ref)
    occurrences = scan(root, skip)
    in_debt: set[tuple] = set()
    referenced = 0
    for occ in occurrences:
        where = "%s:%d" % (occ.file, occ.line)
        if occ.refs:
            referenced += 1
            for path, name in occ.refs:
                wrong, _ = check_reference(root, cfg, path, name)
                if wrong:
                    problems.append(report(where, "the reference `stock-test: %s::%s` of \"%s\" is not good: %s (%s)" % (path, name, occ.marker, wrong, occ.text),
                                            "point it at a test that exists and runs in a round, or " + FIX_WRITE))
            continue
        key = (occ.file, occ.marker, occ.nth)
        if key in entries:
            in_debt.add(key)
            continue
        problems.append(report(where, "\"%s\" is declared with no `stock-test:` reference in its paragraph and is not in the debt (%s)" % (occ.marker, occ.text), FIX_WRITE))

    for key, i in entries.items():
        if key not in in_debt:
            problems.append(report(at(i), "stale debt entry: no occurrence without a reference is the #%s \"%s\" of %s" % (key[2], key[1], key[0]),
                                    "remove the entry (the debt shortens with the code), and renumber `nth` if an occurrence before it went"))

    main = main_list(root, main_ref, config_rel, "debt")
    if main is not None:
        main_keys = {debt_key(e) for e in main if isinstance(e, dict)}
        for key, i in entries.items():
            if key not in main_keys:
                problems.append(report(at(i), "the debt grows: the entry (%s, %s, %s) is not in the debt of %s" % (key + (main_ref,)),
                                        "the debt may only shorten; " + FIX_WRITE))
    return problems, {"occurrences": len(occurrences), "referenced": referenced, "debt": len(in_debt), "main_has_debt": main is not None}


# ---------------------------------------------------------------------------------------------------------------------- main
def find_config(root: Path, given: str | None) -> tuple[str, Path]:
    for rel in ([given] if given else list(CONFIG_PATHS)):
        path = (root / rel) if not Path(rel).is_absolute() else Path(rel)
        if path.is_file():
            try:
                shown = path.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                shown = path.as_posix()
            return shown, path
    raise Refused(refusal("no configuration", "write %s" % " or ".join(CONFIG_PATHS)))


def run(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="No difference from retail is declared without the test that compares it.")
    ap.add_argument("--root", default=None, help="the repository (default: the one of the current directory)")
    ap.add_argument("--config", default=None, help="the configuration (default: ci/ or tools/ differences-have-a-stock-test.json)")
    ap.add_argument("--main-ref", default="origin/main", help="where the debt of main is read from")
    ap.add_argument("--inventory", action="store_true", help="print every occurrence and exit 0")
    args = ap.parse_args(argv)
    _STATE["rule"] = _STATE["failure"] = None
    try:
        root = Path(args.root or git(Path.cwd(), "rev-parse", "--show-toplevel").stdout.strip()).resolve()
        config_rel, config_path = find_config(root, args.config)
        config_text = config_path.read_text(encoding="utf-8")
        try:
            cfg = json.loads(config_text)
        except ValueError as err:
            raise Refused(refusal("%s is not JSON: %s" % (config_rel, err), "correct the JSON of %s" % config_rel))
        bind_rule(root, config_rel, cfg)
        excluded = excluded_files(cfg, config_rel, tracked_files(root))
        skip = {config_rel, cfg["rule"], Path(__file__).name} | {rel for rel, _ in exception_files(cfg, config_rel)} | {rel for _, taken in excluded for rel in taken}
        if args.inventory:
            for occ in scan(root, skip):
                print("%s:%d: %s #%d %s | %s" % (occ.file, occ.line, occ.marker, occ.nth,
                                                  "; ".join("%s::%s" % r for r in occ.refs) or "NO REFERENCE", occ.text))
            for e, taken in excluded:
                print("exclude %s: %d files: %s | %s" % (e.get("path"), len(taken), ", ".join(taken) or "none", e.get("why")))
            return 0
        problems, counts = judge(root, cfg, config_rel, config_text, args.main_ref, skip)
    except Refused as err:
        print(err)
        return 2
    for line in problems:
        print(line)
    base = "main has the debt" if counts["main_has_debt"] else "main has no debt yet, so this one is the base"
    print("differences-have-a-stock-test: %s, %d occurrences (%d with a reference, %d in the debt; %s)"
          % ("RED, %d problems" % len(problems) if problems else "green", counts["occurrences"], counts["referenced"], counts["debt"], base))
    return 1 if problems else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(run(sys.argv[1:]))
