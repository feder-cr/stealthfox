"""The watcher of the close-loop e2e (tests/test_closing_one_of_four_browsers_does_not_hold_the_loop_e2e.py) samples the loop's thread
every few ms; it must never wait on a disk. It took a stack with its source lines (`traceback.format_stack`, which reads the files
through linecache) when the loop's lateness crossed 30 ms: the first time in the process, on a Windows runner, it waited for those
files, sampled nothing meanwhile, and the control saw 0, 32 and 31 ms of a loop held 400 ms (candidates 46583548241, 46854589434,
47405642032). The watcher reads frames from the frame objects alone.
"""
from __future__ import annotations

import ast
import linecache
import sys
import textwrap
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

E2E = Path(__file__).resolve().parent / "test_closing_one_of_four_browsers_does_not_hold_the_loop_e2e.py"
#: Calls that read source files (or may): none of them in the watcher's class.
READS_SOURCE = {("traceback", "format_stack"), ("traceback", "extract_stack"), ("traceback", "format_list"),
                ("traceback", "print_stack"), ("traceback", "StackSummary"), ("linecache", "getline"), ("linecache", "getlines"),
                ("linecache", "checkcache"), ("inspect", "stack"), ("inspect", "getframeinfo"), ("inspect", "getsourcefile")}


def _client():
    for node in ast.parse(E2E.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "_CLIENT":
            return eval(compile(ast.Expression(node.value), str(E2E), "eval"), {"textwrap": textwrap})
    raise AssertionError("no _CLIENT in %s" % E2E)


def _instrument(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Instrument":
            return node
    raise AssertionError("no class Instrument in the client")


def test_the_watcher_calls_nothing_that_reads_a_source_file():
    found = []
    for node in ast.walk(_instrument(ast.parse(_client()))):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and (node.value.id, node.attr) in READS_SOURCE:
            found.append("%s.%s (line %d of the client)" % (node.value.id, node.attr, node.lineno))
    assert not found, "the watcher of the close-loop e2e reads source files: %s" % ", ".join(found)


def test_a_stack_of_the_watcher_names_file_line_and_function_without_linecache(monkeypatch):
    method = next(n for n in _instrument(ast.parse(_client())).body if isinstance(n, ast.FunctionDef) and n.name == "frames_of")
    method.decorator_list = []
    scope = {}
    exec(compile(ast.Module(body=[method], type_ignores=[]), "<client>", "exec"), scope)

    def no_disk(*_a, **_k):
        raise AssertionError("linecache was asked for a source line")
    monkeypatch.setattr(linecache, "getline", no_disk)
    monkeypatch.setattr(linecache, "getlines", no_disk)
    monkeypatch.setattr(linecache, "checkcache", no_disk)

    def inner():
        return scope["frames_of"](sys._getframe(), 2)
    text = inner()
    lines = text.split("\n")
    assert len(lines) == 2, text
    assert lines[-1].startswith(__file__) and lines[-1].endswith(" inner"), text
    assert lines[0].endswith(" test_a_stack_of_the_watcher_names_file_line_and_function_without_linecache"), text
