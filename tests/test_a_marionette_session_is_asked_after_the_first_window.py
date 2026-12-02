"""A Marionette session is asked for only after the launch has a window: the twins no longer wait 300 s for an answer that cannot come.

The wrapper launches the engine with ``-silent``: there is no window at start-up. Marionette's ``WebDriver:NewSession`` waits for the end of the browser's start-up, which only a window ends,
so a test that asked for the session before its first ``new_page()`` never got its answer and the socket gave up after 300 s (the twins ``run_retail_twin`` and ``_on_ours``: every
stock twin and every retail twin of the engine candidate, both systems). Two checks, no browser:

1. The order is written in the signature and the call sites. ``Chrome`` takes the page of the launch as a required argument, and a scan of every test and script (ast) refuses a function that
   makes a session (``_Marionette(...)``, ``marionette_active_port(...)``, ``WebDriver:NewSession``, or a helper or class that does, found by name across the files) before the
   first ``new_page()`` of the same function, or a ``Popen`` that opens ``about:blank``. A helper that opens no window of its own is checked at its callers.
2. The behaviour, on a Marionette that answers ``NewSession`` only once a window exists, as the engine does: ``_on_ours`` and ``run_retail_twin`` get their answer, and the same fake
   times out for a session asked first.

Known-bad input: ``chrome = Chrome()`` before ``browser.new_page()`` (both twins, the old files), and the synthetic old order below. Green: the page first, then ``Chrome(page)``.
"""
from __future__ import annotations

import ast
import contextlib
import inspect
import pathlib
from typing import Dict, List, Optional, Set, Tuple

import pytest

import _retail_reference
import _stock_twin
import webfont_probe

pytestmark = pytest.mark.unit

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent

NEW_SESSION = "WebDriver:NewSession"
#: The names that open a Marionette connection; a function that calls one is a session helper or a launcher with a session, and the names it carries join the set.
PRIMITIVES = {"_Marionette", "marionette_active_port"}
#: What starts a browser: a function that calls one of these is a launcher, and every session it asks for needs a window before it.
LAUNCHERS = {"InvisiblePlaywright", "launch_case", "launch", "Popen"}


def _name(call: ast.Call) -> Optional[str]:
    target = call.func
    return target.id if isinstance(target, ast.Name) else target.attr if isinstance(target, ast.Attribute) else None


def _own_calls(function: ast.AST) -> List[ast.Call]:
    """The calls in the body of ``function`` itself, not in a function, lambda or class defined inside it."""
    calls: List[ast.Call] = []
    stack = list(function.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call):
            calls.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return calls


def _opens_a_window(call: ast.Call) -> bool:
    if _name(call) == "new_page":
        return True
    if _name(call) == "Popen":
        return any(isinstance(x, ast.Constant) and x.value == "about:blank" for arg in call.args for x in ast.walk(arg))
    return False


def _functions(tree: ast.AST) -> List[Tuple[ast.AST, Optional[str]]]:
    """Every function with the class it is a method of (None for the others), nested ones too."""
    found: List[Tuple[ast.AST, Optional[str]]] = []

    def visit(node: ast.AST, owner: Optional[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append((child, owner))
                visit(child, None)
            elif isinstance(child, ast.ClassDef):
                visit(child, child.name)
            else:
                visit(child, owner)

    visit(tree, None)
    return found


def sessions_before_a_window(sources: Dict[str, str]) -> List[str]:
    """Where a session is asked for before the first window of its function: one line per place, ``file:line``, what and how to correct it."""
    functions = [(path, function, owner, _own_calls(function)) for path, source in sources.items() for function, owner in _functions(ast.parse(source))]
    creators: Set[str] = set(PRIMITIVES)

    def asks(call: ast.Call) -> bool:
        return _name(call) in creators or (bool(call.args) and isinstance(call.args[0], ast.Constant) and call.args[0].value == NEW_SESSION)

    helpers: Set[int] = set()
    grew = True
    while grew:
        grew = False
        for index, (_, function, owner, calls) in enumerate(functions):
            if index in helpers or not any(asks(c) for c in calls):
                continue
            if not any(_opens_a_window(c) or _name(c) in LAUNCHERS for c in calls):
                helpers.add(index)
                creators.add(owner if function.name == "__init__" and owner else function.name)
                grew = True
    out: List[str] = []
    for index, (path, function, _, calls) in enumerate(functions):
        if index in helpers:
            continue
        windows = [(c.lineno, c.col_offset) for c in calls if _opens_a_window(c)]
        for call in calls:
            if asks(call) and not any(at < (call.lineno, call.col_offset) for at in windows):
                out.append("%s:%d: %s asks for a Marionette session before any page of %s() is open (NewSession is answered only once a window exists, and the wrapper launches "
                           "with -silent: the socket times out after 300 s); open the page first (page = browser.new_page()), then ask for the session" % (path, call.lineno, _name(call) or NEW_SESSION, function.name))
    return out


def _sources() -> Dict[str, str]:
    files: Dict[str, str] = {}
    for folder in ("tests", "scripts"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            if "vendor" in path.parts or "__pycache__" in path.parts:
                continue
            files[path.relative_to(ROOT).as_posix()] = path.read_text(encoding="utf-8")
    return files


def test_no_test_or_script_asks_for_a_session_before_its_first_page():
    found = sessions_before_a_window(_sources())
    assert not found, "\n".join(found)


OLD_ORDER = """
def run(firefox_binary, case):
    with launch_case(firefox_binary, case) as browser:
        chrome = Chrome()
        return measure(browser.new_page(), chrome)
"""
OLD_ORDER_THROUGH_A_HELPER = """
def open_chrome(port):
    m = _Marionette(port)
    m.call("WebDriver:NewSession", {})
    return m

def test_it(firefox_binary):
    with InvisiblePlaywright(binary_path=firefox_binary) as browser:
        m = open_chrome(1)
        browser.new_page()
"""
OLD_ORDER_RAW = """
def test_it(firefox_binary):
    with InvisiblePlaywright(binary_path=firefox_binary) as browser:
        m = _Marionette(marionette_active_port())
        m.call("WebDriver:NewSession", {})
        page = browser.new_page()
"""
NEW_ORDER = """
class Chrome:
    def __init__(self, page):
        self._m = _Marionette(marionette_active_port())

def run(firefox_binary, case):
    with launch_case(firefox_binary, case) as browser:
        page = browser.new_page()
        chrome = Chrome(page)
        return measure(page, chrome)

def retail():
    process = subprocess.Popen([exe, "-no-remote", "about:blank"])
    m = _Marionette(marionette_active_port())
    m.call("WebDriver:NewSession", {})
"""


@pytest.mark.parametrize("source", [OLD_ORDER, OLD_ORDER_THROUGH_A_HELPER, OLD_ORDER_RAW], ids=["class", "helper", "raw"])
def test_the_scan_sees_the_old_order(source):
    sources = {"synthetic.py": source + "\nclass Chrome:\n    def __init__(self):\n        self._m = _Marionette(marionette_active_port())\n"}
    assert sessions_before_a_window(sources), "the scan does not see a session asked for before the first page:\n" + source


def test_the_scan_lets_the_page_first_through():
    assert sessions_before_a_window({"synthetic.py": NEW_ORDER}) == []


def test_chrome_takes_the_page_and_nothing_makes_it_without():
    parameters = list(inspect.signature(_stock_twin.Chrome).parameters.values())
    assert [p.name for p in parameters] == ["page"] and parameters[0].default is inspect.Parameter.empty, (
        "Chrome must take the page of the launch as its one required argument (found %r): without it the session can be asked before the window exists" % (parameters,))
    with pytest.raises(TypeError):
        _stock_twin.Chrome(None)


# ----------------------------------------------------------------------------------------------------------- the behaviour, on a Marionette that waits for a window

class World:
    """The engine started with ``-silent``: no window until a page is opened. ``NewSession`` is answered then, and times out as the socket does before it."""

    def __init__(self) -> None:
        self.window = False
        self.sessions = 0


@pytest.fixture
def world(monkeypatch):
    state = World()

    class FakeMarionette:
        def __init__(self, port, timeout=120.0):
            self.closed = False

        def call(self, name, params=None):
            if name == NEW_SESSION:
                if not state.window:
                    raise TimeoutError("timed out: no answer to WebDriver:NewSession (the engine has no window)")
                state.sessions += 1
            return {"value": "{}"}

        def close(self):
            self.closed = True

    class FakePage:
        def evaluate(self, expression):
            return {}

    class FakeBrowser:
        def new_page(self):
            state.window = True
            return FakePage()

    @contextlib.contextmanager
    def launch_case(binary, case, **kwargs):
        state.window = False
        yield FakeBrowser()

    monkeypatch.setattr(webfont_probe, "_Marionette", FakeMarionette)
    monkeypatch.setattr(webfont_probe, "marionette_active_port", lambda *a, **k: 1)
    monkeypatch.setattr(_stock_twin, "launch_case", launch_case)
    monkeypatch.setattr(_retail_reference, "launch_case", launch_case)
    return state


def test_the_fake_engine_does_not_answer_a_session_asked_before_its_first_page(world):
    marionette = webfont_probe._Marionette(webfont_probe.marionette_active_port())
    with pytest.raises(TimeoutError):
        marionette.call(NEW_SESSION, {"capabilities": {"alwaysMatch": {}}})


def test_ours_gets_the_answer_of_its_session_in_a_twin(world):
    record = _stock_twin._on_ours("1920x1080-dpr1.0", "not-launched", lambda page, chrome: {"scales": chrome.scales()})
    assert world.sessions == 1
    assert record["scales"]["page"] == {}


def test_ours_gets_the_answer_of_its_session_in_a_retail_twin(world, monkeypatch):
    scales = {"scales": {"chrome_outer": [800, 600], "chrome_inner": [790, 500]}}

    class FakeRetail:
        def __init__(self, executable, dpr):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def set_inner_size(self, inner):
            return {"outer": [800, 600], "inner": [790, 500], "asked_outer": [800, 600]}

    monkeypatch.setattr(_retail_reference, "retail_executable", lambda: "retail")
    monkeypatch.setattr(_retail_reference, "RetailSession", FakeRetail)
    monkeypatch.setattr(_retail_reference, "RetailDriver", lambda session: object())
    retail, ours = _retail_reference.run_retail_twin("1920x1080-dpr1.0", "not-launched", lambda driver: {"scales": dict(scales["scales"])})
    assert world.sessions == 1
    assert ours["scales"]["chrome_outer"] == [800, 600] and retail["scales"]["window_asked_outer"] == [800, 600]
