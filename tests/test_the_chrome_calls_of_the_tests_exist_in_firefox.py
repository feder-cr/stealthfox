"""Every chrome-scope call a test makes exists in the Firefox it runs on: the retail twins no longer fail at the run for a name Firefox 159 does not have.

The twins run chrome JS (Marionette, chrome scope) on retail Firefox 159 and on stock Playwright's Firefox, not only on ours. ``win.windowUtils.sendMouseEvent`` is in no Firefox 159 (its chrome
input is ``Window.synthesizeMouseEvent``), and the four cases of ``wrapper.e2e.stock_twin.tooltip`` all died with ``TypeError: win.windowUtils.sendMouseEvent is not a function`` after the engine had
been built. The check is static, no browser:

1. Every string of every test and script (ast; docstrings are prose and are not read) is scanned for ``windowUtils.<name>`` (also through a ``const u = win.windowUtils`` alias), for
   ``.synthesize<...>(`` calls, and for the keys of the dictionary literals those calls pass. The names are not listed here: they are the ones in ``ci/mozilla-chrome-api.json``, which
   ``scripts/extract_mozilla_chrome_api.py`` extracts from Mozilla's ``nsIDOMWindowUtils.idl`` and ``Window.webidl`` at the release tag (path, tag, sha256 of each source in the file); the type
   of each parameter, and so which argument is a dictionary, comes from the extracted signature.
2. A name that is neither in Mozilla's file nor in our engine's additions (``ours`` in the file) is red everywhere: no Firefox has it.
3. A name that is only ours (``jugglerSendMouseEvent``, the ``latency`` field) is red in code that runs on retail or on stock Firefox: ``_retail_reference.py``, ``_stock_twin.py`` and every
   file that imports them, found by their imports. Code that only drives our engine may call it.

Known-bad input: the old ``SEND_JS`` (``win.windowUtils.sendMouseEvent(...)``), below as text and as the file of the repository before the fix; ``jugglerSendMouseEvent`` and a ``latency`` field in a
twin; a name that is nowhere. Green: the new ``SEND_JS`` and the strings of every test of the repository.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import pytest

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "tests"
sys.path.insert(0, str(ROOT / "scripts"))

import extract_mozilla_chrome_api as extractor  # noqa: E402

pytestmark = pytest.mark.unit

#: The modules a test imports to run chrome JS on a browser that is not ours: the retail reference and the stock twin. The files that import them (and the files that import those) run there too.
RETAIL_MODULES = {"_retail_reference", "_stock_twin"}

_ALIAS = re.compile(r"\b(?:const|let|var)\s+(\w+)\s*=\s*[\w.]*\.windowUtils\b(?!\s*\.)")
_UTILS = re.compile(r"\bwindowUtils\s*\.\s*(\w+)")
_SYNTH = re.compile(r"\.\s*(synthesize\w*)\s*\(")


def api() -> Dict[str, Any]:
    return json.loads((ROOT / "ci" / "mozilla-chrome-api.json").read_text(encoding="utf-8"))


def _names(data: Dict[str, Any]) -> Dict[str, Set[str]]:
    m, o = data["mozilla"], data["ours"]
    utils = set().union(*m["window_utils"].values())
    ours_utils = set().union(*o["window_utils"].values())
    window = set(m["window"]["methods"]) | set(m["window"]["attributes"])
    ours_window = set(o["window"]["methods"]) | set(o["window"]["attributes"])
    return {"utils": utils, "ours_utils": ours_utils, "window": window, "ours_window": ours_window}


def _call_args(js: str, open_paren: int) -> List[str]:
    """The top-level arguments of the call whose ``(`` is at ``open_paren``."""
    depth, args, cur = 0, [], []
    for i in range(open_paren, len(js)):
        ch = js[i]
        if ch in "([{":
            depth += 1
            if depth == 1:
                continue
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                args.append("".join(cur).strip())
                return [a for a in args if a]
        if ch == "," and depth == 1:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    return [a for a in args + ["".join(cur).strip()] if a]


def _literal_keys(arg: str) -> List[str]:
    """The keys of an object literal (``{a, b: 1, "c": 2}``); anything that is not a literal, or a spread, has none to check."""
    if not (arg.startswith("{") and arg.endswith("}")):
        return []
    keys = []
    for entry in _call_args("(" + arg[1:-1] + ")", 0):
        m = re.match(r"""^["']?(\w+)["']?\s*(?::|$)""", entry)
        if m:
            keys.append(m.group(1))
    return keys


def calls_in(js: str, data: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """``(kind, owner, name)`` of every chrome call of ``js``: ``("utils", "", name)``, ``("window", "", name)`` and ``("field", dictionary, key)``."""
    out: List[Tuple[str, str, str]] = []
    out += [("utils", "", m.group(1)) for m in _UTILS.finditer(js)]
    for alias in _ALIAS.findall(js):
        out += [("utils", "", m.group(1)) for m in re.finditer(r"\b%s\s*\.\s*(\w+)" % re.escape(alias), js)]
    methods = data["mozilla"]["window"]["methods"]
    for m in _SYNTH.finditer(js):
        out.append(("window", "", m.group(1)))
        params = methods.get(m.group(1), {}).get("params", [])
        args = _call_args(js, m.end() - 1)
        for i, arg in enumerate(args[:len(params)]):
            if params[i][1] in data["mozilla"]["window"]["dictionaries"]:
                out += [("field", params[i][1], key) for key in _literal_keys(arg)]
    return out


def verdict(js: str, data: Dict[str, Any], runs_on_retail: bool, where: str) -> List[str]:
    """What is wrong with the chrome calls of ``js``, each with where, what, how to correct and which rule."""
    n, problems = _names(data), []
    fields = data["mozilla"]["window"]["dictionaries"]
    ours_fields = data["ours"]["window"]["dictionaries"]
    for kind, owner, name in calls_in(js, data):
        if kind == "utils":
            known, ours = name in n["utils"], name in n["ours_utils"]
            what = "windowUtils.%s" % name
        elif kind == "window":
            known, ours = name in n["window"], name in n["ours_window"]
            what = "Window.%s" % name
        else:
            known, ours = name in fields.get(owner, []), name in ours_fields.get(owner, [])
            what = "the field %s of %s" % (name, owner)
        tag = data["mozilla"]["ref"]
        if not known and not ours:
            problems.append("%s: %s is in no Firefox we run: it is not in Mozilla's sources at %s (ci/mozilla-chrome-api.json) nor in our engine's additions. Call the member Mozilla has for it "
                            "(look it up in %s), or correct the name; rule: a chrome call of a test exists in the Firefox it runs on" % (where, what, tag, ", ".join(extractor.SOURCES)))
        elif not known and runs_on_retail:
            problems.append("%s: %s exists only in our engine and this code runs on retail or stock Firefox %s, where it is not a function: use Mozilla's own member (Mozilla's sources at the tag), "
                            "or move the call to a file that drives only our engine; rule: nothing that runs on retail uses a name of ours" % (where, what, tag))
    return problems


def async_problems(js: str, data: Dict[str, Any], runs_on_retail: bool, where: str) -> List[str]:
    """Code that runs on retail or stock Firefox and synthesizes input from chrome must say ``isAsyncEnabled: true`` in the options of the call.

    With the default (false) the event goes through ``widget->DispatchEvent`` and never through APZ (nsContentUtils.cpp 10552-10560 at FIREFOX_159_0_RELEASE), has no layers id, and
    ``EventStateManager::DispatchCrossProcessEvent`` (EventStateManager.cpp 2199) gives it to the top process: a frame in another process never gets it. The options dictionary is the
    parameter whose type ends in ``Options`` in the extracted signature; it has to be a literal that carries the field as ``true``."""
    if not runs_on_retail:
        return []
    methods, problems = data["mozilla"]["window"]["methods"], []
    for m in _SYNTH.finditer(js):
        params = methods.get(m.group(1), {}).get("params", [])
        index = next((i for i, p in enumerate(params) if p[1].endswith("Options")), None)
        if index is None:
            continue
        args = _call_args(js, m.end() - 1)
        options = args[index] if index < len(args) else ""
        if not re.search(r"\bisAsyncEnabled\s*:\s*true\b", options):
            problems.append("%s: %s is called without isAsyncEnabled: true in its options (%r): the event goes through the widget, has no layers id, and reaches the top process instead of a frame in "
                            "another process. Add isAsyncEnabled: true to the options literal (Mozilla's EventUtils.js asyncEnabled sets it); rule: input synthesized from chrome on retail or stock "
                            "reaches a frame of another process" % (where, m.group(1), options))
    return problems


def _strings(tree: ast.AST) -> List[Tuple[int, str]]:
    """The string constants of a module, docstrings left out (a docstring is prose that may name what a test refuses)."""
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docs.add(id(first.value))
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def _imports(tree: ast.AST) -> Set[str]:
    out: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module.split(".")[0])
    return out


def files() -> Dict[Path, ast.AST]:
    out = {}
    for folder in ("tests", "scripts"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            if "vendor" in path.parts or "playwright-upstream" in path.parts or path == Path(__file__).resolve():
                continue
            try:
                out[path] = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
    return out


def retail_files(parsed: Dict[Path, ast.AST]) -> Set[Path]:
    """The files that run chrome JS on a browser that is not ours: the modules named in RETAIL_MODULES and, to a fixed point, every file that imports one of them."""
    modules = set(RETAIL_MODULES)
    found: Set[Path] = set()
    while True:
        more = {p for p, tree in parsed.items() if p not in found and (p.stem in modules or _imports(tree) & modules)}
        if not more:
            return found
        found |= more
        modules |= {p.stem for p in more}


def scan(parsed: Dict[Path, ast.AST], data: Dict[str, Any]) -> Tuple[List[str], int]:
    retail, problems, seen = retail_files(parsed), [], 0
    for path, tree in parsed.items():
        for line, text in _strings(tree):
            seen += len(calls_in(text, data))
            where = "%s:%d" % (path.relative_to(ROOT).as_posix(), line)
            problems += verdict(text, data, path in retail, where)
            problems += async_problems(text, data, path in retail, where)
    return problems, seen


# --------------------------------------------------------------------------------------------------------------------------- the data file

def test_the_data_file_says_where_every_name_comes_from():
    data = api()
    for side in ("mozilla", "ours"):
        assert [f["path"] for f in data[side]["files"]] == list(extractor.SOURCES), side
        for f in data[side]["files"]:
            assert re.fullmatch(r"[0-9a-f]{64}", f["sha256"]), "%s %s has no sha256" % (side, f["path"])
        assert re.fullmatch(r"[0-9a-f]{40}", data[side]["commit"]), "%s has no commit" % side
    assert re.fullmatch(r"FIREFOX_\d+_\d+(_\d+)?_RELEASE", data["mozilla"]["ref"]), "the Mozilla side is a release tag, not a branch: %r" % data["mozilla"]["ref"]


def test_what_is_ours_is_not_in_mozillas_file():
    data = api()
    n = _names(data)
    assert not (n["utils"] & n["ours_utils"]) and not (n["window"] & n["ours_window"])
    for name, extra in data["ours"]["window"]["dictionaries"].items():
        assert not set(extra) & set(data["mozilla"]["window"]["dictionaries"].get(name, [])), name
    assert n["ours_utils"], "our additions are empty: the file was extracted from a tree that has none, so the separation it exists for was not made"


# --------------------------------------------------------------------------------------------------------------------------- the known-bad input

OLD_SEND_JS = """
const [type, x, y, button, clicks] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const b = win.gBrowser.selectedBrowser.getBoundingClientRect();
win.focus();
win.windowUtils.sendMouseEvent(type, b.left + x, b.top + y, button, clicks, 0, false, 0, 0, true);
return JSON.stringify({ok: true});
"""


def test_the_old_send_js_is_red_because_firefox_159_has_no_sendmouseevent():
    problems = verdict(OLD_SEND_JS, api(), True, "old")
    assert len(problems) == 1 and "windowUtils.sendMouseEvent" in problems[0] and "no Firefox we run" in problems[0], problems


def test_a_name_of_ours_is_red_on_retail_and_green_on_ours():
    js = "win.windowUtils.jugglerSendMouseEvent(type, x, y, 0, 1, 0, false, 0, 0, true, false, 0, 0, 0);"
    assert len(verdict(js, api(), True, "twin")) == 1
    assert verdict(js, api(), False, "ours only") == []


def test_a_field_of_ours_in_the_options_of_synthesizemouseevent_is_red_on_retail():
    js = "win.synthesizeMouseEvent('mousemove', 1, 2, {button: 0, latency: 3}, {});"
    problems = verdict(js, api(), True, "twin")
    assert len(problems) == 1 and "latency" in problems[0] and "SynthesizeMouseEventData" in problems[0], problems
    assert verdict(js, api(), False, "ours only") == []


def test_a_field_that_is_in_no_dictionary_and_a_method_that_is_nowhere_are_red_everywhere():
    js = "win.synthesizeMouseEvent('mousemove', 1, 2, {butten: 0}, {toWindow: true}); win.synthesizeMouseEvnt('x', 1, 2);"
    assert len(verdict(js, api(), False, "x")) == 2


def test_a_value_read_through_windowutils_is_not_an_alias_of_it():
    js = "const p = win.windowUtils.toScreenRectInCSSUnits(1, 2, 0, 0); return [p.left, p.top];"
    assert verdict(js, api(), True, "x") == []


def test_the_alias_of_windowutils_is_read_too():
    js = "const u = win.windowUtils; out.push([u.layerManagerType, u.sendMouseEvent]);"
    problems = verdict(js, api(), False, "x")
    assert len(problems) == 1 and "sendMouseEvent" in problems[0], problems


def test_a_spread_and_a_variable_in_the_dictionary_are_not_read_as_keys():
    js = "win.synthesizeMouseEvent('mousemove', 1, 2, {...base, button}, opts);"
    assert verdict(js, api(), True, "x") == []


# --------------------------------------------------------------------------------------------------------------------------- the repository

def test_the_chrome_calls_of_every_test_and_script_exist_in_firefox_159():
    problems, seen = scan(files(), api())
    assert seen, "the scan found no chrome call at all: it reads nothing (a scan that finds nothing proves nothing)"
    assert not problems, "\n".join(problems)


def test_the_twins_are_found_by_their_imports_and_the_scan_reads_their_strings():
    parsed = files()
    found = {p.name for p in retail_files(parsed)}
    assert {"_retail_reference.py", "_stock_twin.py"} <= found, found
    assert any(n.endswith("_e2e.py") for n in found), "no test file imports the twins: the retail files are not found by their imports (%s)" % sorted(found)


def test_the_send_js_of_the_retail_reference_is_mozillas_synthesizemouseevent_with_mozillas_fields():
    import _retail_reference

    data = api()
    calls = calls_in(_retail_reference.SEND_JS, data)
    assert ("window", "", "synthesizeMouseEvent") in calls, calls
    fields = {name for kind, owner, name in calls if kind == "field"}
    assert {"button", "clickCount", "inputSource"} <= fields, calls
    assert verdict(_retail_reference.SEND_JS, data, True, "SEND_JS") == []
    assert "windowUtils.sendMouseEvent" not in _retail_reference.SEND_JS


def test_the_old_send_js_without_the_async_field_is_red_and_it_is_green_with_it():
    old = ("win.synthesizeMouseEvent(type, b.left + x, b.top + y, {button, clickCount: clicks, modifiers: 0, inputSource: 1}, "
           "{ignoreRootScrollFrame: false, isDOMEventSynthesized: true});")
    problems = async_problems(old, api(), True, "old")
    assert len(problems) == 1 and "isAsyncEnabled: true" in problems[0] and "synthesizeMouseEvent" in problems[0], problems
    assert async_problems(old.replace("isDOMEventSynthesized: true", "isDOMEventSynthesized: true, isAsyncEnabled: true"), api(), True, "new") == []
    assert len(async_problems(old.replace("isDOMEventSynthesized: true", "isAsyncEnabled: false"), api(), True, "false")) == 1
    assert len(async_problems("win.synthesizeMouseEvent('mousemove', 1, 2, {button: 0}, opts);", api(), True, "variable")) == 1
    assert len(async_problems("win.synthesizeMouseEvent('mousemove', 1, 2, {button: 0});", api(), True, "none")) == 1


def test_code_that_drives_only_our_engine_is_not_asked_for_the_async_field():
    assert async_problems("win.synthesizeMouseEvent('mousemove', 1, 2, {button: 0}, {});", api(), False, "ours") == []


def test_the_async_field_is_a_field_of_mozillas_options_in_the_extracted_data():
    assert "isAsyncEnabled" in api()["mozilla"]["window"]["dictionaries"]["SynthesizeMouseEventOptions"]


def test_the_send_js_of_the_retail_reference_reaches_a_frame_of_another_process():
    import _retail_reference

    assert async_problems(_retail_reference.SEND_JS, api(), True, "SEND_JS") == []
