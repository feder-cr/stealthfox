#!/usr/bin/env python3
"""No difference from retail is declared without the test that compares it (Python >= 3.11, standard library only).

THE RULE (CLAUDE.md, Invariants, "Nessuna differenza dal retail si dichiara senza il test che la confronta"; .claude/rules/test.md, "Gate e verdetto"):
a residual, known or intended difference from Firefox retail or stock, written in code, in a document, in a decision or in an exception file,
exists only with the reference to a test that measures it against retail or stock, on the network or the machine where it shows. That test is in a
round, and the difference is its declared expectation. The case that bought the rule is #651: the text said "only IPv4" and no round had IPv6.

    ci_differences_have_a_stock_test.py [--root <repo>] [--config <file>] [--main-ref origin/main] [--inventory]

THIS FILE IS THE SAME TEXT IN EVERY REPOSITORY. What differs is in the repository's own configuration, `ci/differences-have-a-stock-test.json`
(or `tools/differences-have-a-stock-test.json`, the first that exists): its `kind` says how that repository's rounds are read and the
rest of the file says where they are. Nothing in this script names a repository.

THE CHECK
1. SCAN. Every tracked text file (`git ls-files`; a NUL byte in the first 8 KiB means binary and the file is skipped), except this script and the
   configuration, is searched for the MARKERS (below), case-insensitively, on word edges, the plural being the same marker. "undeclared differences"
   and "unlike retail-capture.yml" are not occurrences. A marker may wrap onto the next line (and past a comment leader).
2. REFERENCE. Every occurrence needs `stock-test: <path>::<name>` in the same paragraph. The paragraph is
     * text and Markdown: up to the blank line;
     * a code comment: the contiguous block of comment lines; a docstring or any multi-line string: its paragraph up to the blank line inside it;
       a code line that is neither is the line (with the strings that continue it) and the comment block right above it;
     * JSON: the same object (the innermost one that holds the string; a `"stock_test": "<path>::<name>"` field is the same reference).
   `<name>` is a function or a class (`def <name>`, `class <name>`), a gtest `Suite.Case` (the macro TEST, TEST_F or TEST_P), or the title of a
   JavaScript case in double quotes (`::"the title"`).
3. VERIFIED. The file exists; it holds that test; the test is in a round, as the `kind` of the configuration reads rounds (below).
4. DEBT. The occurrences of today without a reference are the `debt` of the configuration, a list of
   {"file", "marker", "nth", "closes", "why"}: the file, the marker (its name in MARKERS), the n-th occurrence of that marker in the file (never a
   line: lines move), the line of the plan that closes it ("<plan>: <label>"), and why it is not done yet. The debt is compared with the one of
   `origin/main` and may only SHORTEN. Red: an entry that main does not have; an occurrence with no reference and no entry; an entry that matches no
   occurrence without a reference ("stale"). While main has no configuration, or no debt in it, the debt of the change that creates it is the base.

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

EVERY PROBLEM is one line: `<file>:<line>: <what>. Fix: <how>. Rule: <rule>`.
`--inventory` prints every occurrence (file:line, marker, nth, reference or none) and exits 0.
Exit codes: 0 green; 1 red; 2 the check could not run (no configuration, no readable origin/main, rounds that cannot be read): never green.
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

RULE = 'CLAUDE.md, Invariants, "Nessuna differenza dal retail si dichiara senza il test che la confronta"'
CONFIG_PATHS = ("ci/differences-have-a-stock-test.json", "tools/differences-have-a-stock-test.json")
SYSTEMS = ("linux", "windows")

# A marker: (its name, the words it is written with, and optionally what must follow). A word is a regular expression; the words are joined by a
# space, or by a line break and the leader of a comment (`#`, `//`, `*`) so that a wrapped line is still one marker.
# "retail does not" and "stock does not" are a claim only when a verb follows ("retail does not read the adapters"); at the end of a clause
# ("a record retail does not.") they stand for a verb said before and claim nothing.
_CLAUSE = r"(?=[ \t]*\r?\n?[ \t]*[A-Za-z])"
MARKERS = (
    ("residual difference", ("residual", "differences?")),
    ("known difference", ("known", "differences?")),
    ("declared difference", ("declared", "differences?")),
    ("known deviation", ("known", "deviations?")),
    ("intentional difference", ("intentional", "differences?")),
    ("deliberate difference", ("deliberate", "differences?")),
    ("differenza residua", ("differenz[ae]", "residu[ae]")),
    ("differenza nota", ("differenz[ae]", "not[ae]")),
    ("differenza dichiarata", ("differenz[ae]", "dichiarat[ae]")),
    ("unlike retail", ("unlike", "retail")),
    ("retail does not", ("retail", "does", "not"), _CLAUSE),
    ("stock does not", ("stock", "does", "not"), _CLAUSE),
)
_SEP = r"(?:[ \t]+|[ \t]*\r?\n[ \t]*(?:(?:///?|#|\*)[ \t]*)?)"
MARKER_RE = re.compile(
    "|".join("(?P<m%d>(?<!\\w)%s(?![\\w-])%s)" % (i, _SEP.join(m[1]), m[2] if len(m) > 2 else "") for i, m in enumerate(MARKERS)), re.IGNORECASE)
MARKER_NAMES = tuple(m[0] for m in MARKERS)

REF_RE = re.compile(r"stock-test:[ \t]*(?P<path>[^\s:`'\"<>()\[\]|]+)::(?P<name>\"[^\"\r\n]+\"|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?)")
REF_JSON_RE = re.compile(r"\"stock_test\"[ \t]*:[ \t]*\"(?P<path>[^\"\s:]+)::(?P<name>[^\"\s]+)\"")
CLOSES_RE = re.compile(r"^\d+: \S.*$")

PY_SUFFIXES = {".py", ".pyi"}
HASH_SUFFIXES = {".sh", ".bash", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".ps1", ".gitignore", ".gitattributes"}
SLASH_SUFFIXES = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".rs", ".java", ".go", ".css"}
JSON_SUFFIXES = {".json"}


class Refused(Exception):
    """The check cannot run (exit code 2)."""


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
        raise Refused("git cannot be run: %s" % err)
    if check and done.returncode != 0:
        raise Refused("git %s failed: %s" % (" ".join(args), done.stderr.strip()))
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
        matches = list(MARKER_RE.finditer(text))
        if not matches:
            continue
        suffix = Path(rel).suffix.lower() if Path(rel).suffix else Path(rel).name.lower()
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        newlines = [m.start() for m in re.finditer("\n", text)]
        facts = python_facts(text) if suffix in PY_SUFFIXES else None
        counts: dict[str, int] = {}
        for m in matches:
            name = MARKER_NAMES[int(m.lastgroup[1:])]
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
        raise Refused("the core kind needs `selection_from`, the test file that reads the pytest commands of the workflows; %r is not a file" % where)
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location("_selection_reader_of_the_rounds", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        invocations = module.invocations(root)
    except Exception as err:   # an import that is missing (pytest, yaml) or a workflow that does not parse: the rounds cannot be read
        raise Refused("the rounds of the workflows cannot be read through %s: %s: %s" % (where, type(err).__name__, err))
    finally:
        sys.path.remove(str(path.parent))
    marks = python_marks(source, name) or set()
    found = []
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
            found.append((inv["at"], set(inv["systems"])))
    return found


def rounds_wrapper(root: Path, cfg: dict, rel: str, name: str, source: str) -> list[tuple[str, set[str]]]:
    found = []
    for listing in cfg.get("lists", []):
        try:
            rows = json.loads((root / listing).read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise Refused("the list of suites %s cannot be read: %s" % (listing, err))
        for row in rows:
            for entry in row.get("tests", []):
                path, _, node = entry.partition("::")
                if path.replace("\\", "/") == rel and (not node or node == name):
                    found.append(("%s:%s" % (listing, row.get("id", "?")), set(row.get("os", SYSTEMS))))
    return found


def rounds_series(root: Path, cfg: dict, rel: str, name: str, source: str) -> list[tuple[str, set[str]]]:
    found = []
    for item in cfg.get("python", []):
        if rel.startswith(item["prefix"]) and Path(rel).name.startswith("test_") and rel.endswith(".py"):
            workflow = root / item["workflow"]
            text = workflow.read_text(encoding="utf-8") if workflow.is_file() else ""
            for n, row in enumerate(text.splitlines(), 1):
                if item["runs"] in row and not row.lstrip().startswith("#"):
                    found.append(("%s:%d" % (item["workflow"], n), set(item.get("systems", ["linux"]))))
                    break
    for item in cfg.get("node", []):
        runner = root / item["runner"]
        if fnmatch.fnmatch(rel, item["glob"]) and runner.is_file() and item["contains"] in runner.read_text(encoding="utf-8"):
            found.append((item["runner"], set(item.get("systems", ["linux"]))))
    suites = cfg.get("gtest_suites")
    if suites and Path(rel).suffix.lower() in {".cc", ".cpp", ".cxx", ".h", ".hpp"}:
        try:
            rows = json.loads((root / suites).read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise Refused("the suites file %s cannot be read: %s" % (suites, err))
        suite = name.partition(".")[0]
        for row in rows:
            if row.get("suite") == suite:
                systems = {"windows"} if row.get("windows_only") else {"linux"} if row.get("linux_only") else set(SYSTEMS)
                found.append((suites + ":" + suite, systems))
    return found


KINDS = {"core": rounds_core, "wrapper": rounds_wrapper, "series": rounds_series}


def rounds_of(root: Path, cfg: dict, rel: str, name: str) -> list[tuple[str, set[str]]]:
    """The rounds that cover the test `name` of the file `rel`, [(where, systems)], for the kind of the configuration."""
    kind = cfg.get("kind")
    if kind not in KINDS:
        raise Refused("the configuration says kind %r; the kinds are %s" % (kind, ", ".join(sorted(KINDS))))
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


def main_debt(root: Path, ref: str, config_rel: str) -> list | None:
    """The debt of the configuration of `ref`; None when main has no configuration (or no debt in it) yet."""
    if git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False).returncode != 0:
        raise Refused("%s cannot be read: the debt may only shorten against it. Fix: fetch it (git fetch origin main)" % ref)
    if Path(config_rel).is_absolute() or not git(root, "ls-tree", "--name-only", ref, "--", config_rel).stdout.strip():
        return None   # a configuration given from outside the repository (--config) has no copy on main
    shown = git(root, "show", "%s:%s" % (ref, config_rel))
    try:
        debt = json.loads(shown.stdout).get("debt")
    except ValueError as err:
        raise Refused("the configuration of %s is not JSON: %s" % (ref, err))
    return debt if isinstance(debt, list) else None


def entry_lines(config_text: str) -> list[int]:
    """The line of each entry of `debt` in the configuration (an entry is a flat object)."""
    start = config_text.find('"debt"')
    lines = []
    for m in re.finditer(r"\{[^{}]*\}", config_text[start:] if start >= 0 else ""):
        lines.append(config_text.count("\n", 0, start + m.start()) + 1)
    return lines


# ---------------------------------------------------------------------------------------------------------------------- the verdict
def problem(where: str, what: str, fix: str) -> str:
    return "%s: %s. Fix: %s. Rule: %s" % (where, what, fix, RULE)


FIX_WRITE = ("write the test that measures the difference against retail or stock and put `stock-test: <path>::<name>` in the paragraph, "
             "or remove the difference")


def judge(root: Path, cfg: dict, config_rel: str, config_text: str, main_ref: str, skip: set[str]) -> tuple[list[str], dict]:
    problems: list[str] = []
    debt = cfg.get("debt", [])
    if not isinstance(debt, list) or not all(isinstance(e, dict) for e in debt):
        raise Refused("`debt` of %s is not a list of objects" % config_rel)
    where_entry = entry_lines(config_text)

    def at(i: int) -> str:
        return "%s:%d" % (config_rel, where_entry[i] if i < len(where_entry) else 1)

    entries: dict[tuple, int] = {}
    for i, e in enumerate(debt):
        bad = [k for k in ("file", "marker", "nth", "closes", "why") if k not in e]
        if bad:
            problems.append(problem(at(i), "a debt entry lacks %s" % ", ".join(bad), "write {file, marker, nth, closes, why}"))
            continue
        if e["marker"] not in MARKER_NAMES:
            problems.append(problem(at(i), "the marker %r of a debt entry is not one of the markers" % e["marker"],
                                    "use one of: " + ", ".join(MARKER_NAMES)))
        if not isinstance(e["nth"], int) or e["nth"] < 1:
            problems.append(problem(at(i), "`nth` of a debt entry is not a positive integer", "count the occurrences of the marker in the file from 1"))
        if not isinstance(e["closes"], str) or not CLOSES_RE.match(e["closes"]):
            problems.append(problem(at(i), "`closes` of a debt entry is not written \"<plan>: <label>\"", "name the line of the plan that closes it, e.g. \"74: E1\""))
        if not isinstance(e["why"], str) or not e["why"].strip():
            problems.append(problem(at(i), "a debt entry has no `why`", "say why the test is not written yet"))
        if debt_key(e) in entries:
            problems.append(problem(at(i), "two debt entries name the same occurrence (%s, %s, %s)" % debt_key(e), "keep one"))
        entries[debt_key(e)] = i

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
                    problems.append(problem(where, "the reference `stock-test: %s::%s` of \"%s\" is not good: %s (%s)" % (path, name, occ.marker, wrong, occ.text[:100]),
                                            "point it at a test that exists and runs in a round, or " + FIX_WRITE))
            continue
        key = (occ.file, occ.marker, occ.nth)
        if key in entries:
            in_debt.add(key)
            continue
        problems.append(problem(where, "\"%s\" is declared with no `stock-test:` reference in its paragraph and is not in the debt (%s)" % (occ.marker, occ.text[:100]), FIX_WRITE))

    for key, i in entries.items():
        if key not in in_debt:
            problems.append(problem(at(i), "stale debt entry: no occurrence without a reference is the #%s \"%s\" of %s" % (key[2], key[1], key[0]),
                                    "remove the entry (the debt shortens with the code), and renumber `nth` if an occurrence before it went"))

    main = main_debt(root, main_ref, config_rel)
    if main is not None:
        main_keys = {debt_key(e) for e in main if isinstance(e, dict)}
        for key, i in entries.items():
            if key not in main_keys:
                problems.append(problem(at(i), "the debt grows: the entry (%s, %s, %s) is not in the debt of %s" % (key + (main_ref,)),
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
    raise Refused("no configuration: write %s" % " or ".join(CONFIG_PATHS))


def run(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="No difference from retail is declared without the test that compares it.")
    ap.add_argument("--root", default=None, help="the repository (default: the one of the current directory)")
    ap.add_argument("--config", default=None, help="the configuration (default: ci/ or tools/ differences-have-a-stock-test.json)")
    ap.add_argument("--main-ref", default="origin/main", help="where the debt of main is read from")
    ap.add_argument("--inventory", action="store_true", help="print every occurrence and exit 0")
    args = ap.parse_args(argv)
    try:
        root = Path(args.root or git(Path.cwd(), "rev-parse", "--show-toplevel").stdout.strip()).resolve()
        config_rel, config_path = find_config(root, args.config)
        config_text = config_path.read_text(encoding="utf-8")
        try:
            cfg = json.loads(config_text)
        except ValueError as err:
            raise Refused("%s is not JSON: %s" % (config_rel, err))
        skip = {config_rel, Path(__file__).name}
        if args.inventory:
            for occ in scan(root, skip):
                print("%s:%d: %s #%d %s | %s" % (occ.file, occ.line, occ.marker, occ.nth,
                                                  "; ".join("%s::%s" % r for r in occ.refs) or "NO REFERENCE", occ.text[:100]))
            return 0
        problems, counts = judge(root, cfg, config_rel, config_text, args.main_ref, skip)
    except Refused as err:
        print("differences-have-a-stock-test: the check cannot run: %s" % err)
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
