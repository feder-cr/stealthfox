"""No code of this repository arms a thread dump that copies the frames of every thread without the GIL: that dump crashes a live process.

``faulthandler.dump_traceback_later`` (and pytest's ``faulthandler_timeout``, which arms it), and ``faulthandler.dump_traceback`` with ``all_threads`` true or
defaulted, walk the frames of every thread with ``_Py_DumpTracebackThreads``: CPython documents it as "for debug purpose only ... after a segmentation fault, at
fatal error". Its watchdog is a C thread that does not hold the GIL while the process keeps running, so it reads a frame another thread is freeing. The Windows
part 3 of the e2e lost five workers that way, inside ``dump_frame`` of ``faulthandler_thread`` (two full dumps), all on the one test that runs 2 minutes with about 50
threads. The e2e stack watchdog is ``tests/_stack_watchdog.py``, a Python thread that writes ``sys._current_frames()`` holding the GIL.

What is read, as code and never as text: the ``.py`` files of ``tests/``, ``scripts/`` and ``src/`` with ``ast`` (a call, through ``import faulthandler``, an alias
of it, or ``from faulthandler import ...``; a comment or a string that names the function is not a call); ``pyproject.toml`` with a TOML parser, and
``pytest.ini``, ``setup.cfg`` and ``tox.ini`` with ``configparser``, for the key ``faulthandler_timeout`` and for it inside ``addopts``; the strings of the
``conftest.py`` files and of ``scripts/`` (an ``addopts`` or a ``-o`` argument); the lines of ``.github/workflows/*.yml`` that are not comments.

Vendored code is excluded only where the repository already has an exclusion list: ``norecursedirs`` of ``[tool.pytest.ini_options]`` in ``pyproject.toml``
(``playwright-upstream``, the vendored suite of Playwright, which is not in the tree). The Playwright client vendored in ``src/invisible_playwright/_pw`` has no
list and is read like the rest.

Known-bad inputs, each on a tree in ``tmp_path``: the two lines of ``tests/conftest.py`` of 03425bb8, every form of the call, every place the timeout can be set.
Each has its positive next to it: ``dump_traceback(all_threads=False)``, ``faulthandler.enable(all_threads=True)`` (a dump at the death of the process), a comment
and a string that name the function, a workflow comment, an excluded folder. The green case is the state of the repository.
"""
from __future__ import annotations

import ast
import configparser
import re
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
CODE_DIRS = ("tests", "scripts", "src")
ALWAYS_SKIPPED = {"__pycache__"}
TIMEOUT_NAME = re.compile(r"faulthandler[-_]timeout")
RULE = ("the rule: no thread dump that reads the frames of every thread without the GIL (faulthandler.dump_traceback_later, pytest's faulthandler_timeout, "
        "dump_traceback with all_threads) may be armed in a live process, because it crashed the Windows part 3 worker")
FIX = "use tests/_stack_watchdog.py (arm and cancel), a Python thread that writes sys._current_frames() holding the GIL"


def _say(where: str, what: str) -> str:
    return "%s: %s. How to fix: %s. %s" % (where, what, FIX, RULE)


def _pyproject(root: Path) -> dict:
    path = root / "pyproject.toml"
    return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _pytest_tables(data: dict) -> list:
    tool = data.get("tool", {}).get("pytest", {})
    return [t for t in (tool.get("ini_options"), tool if "ini_options" not in tool else None) if isinstance(t, dict)]


def excluded_dirs(root: Path) -> set:
    """The only exclusion list the repository has: norecursedirs of pytest, in pyproject.toml."""
    out = set(ALWAYS_SKIPPED)
    for table in _pytest_tables(_pyproject(root)):
        out.update(table.get("norecursedirs", []))
    return out


def python_files(root: Path, folders=CODE_DIRS):
    skipped = excluded_dirs(root)
    for folder in folders:
        base = root / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if not skipped.intersection(path.relative_to(root).parts):
                yield path


def _faulthandler_names(tree: ast.AST):
    modules, functions = set(), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name == "faulthandler")
        elif isinstance(node, ast.ImportFrom) and node.module == "faulthandler":
            functions.update({a.asname or a.name: a.name for a in node.names})
    return modules, functions


def _all_threads_is_false(call: ast.Call) -> bool:
    """dump_traceback(file, all_threads): only a literal False is proof that one thread is dumped."""
    for keyword in call.keywords:
        if keyword.arg == "all_threads":
            return isinstance(keyword.value, ast.Constant) and keyword.value.value is False
    return len(call.args) >= 2 and isinstance(call.args[1], ast.Constant) and call.args[1].value is False


def calls_in_source(source: str) -> list:
    """(line, text) of every call to faulthandler.dump_traceback_later and of faulthandler.dump_traceback that dumps every thread."""
    tree = ast.parse(source)
    modules, functions = _faulthandler_names(tree)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in modules:
            name = func.attr
        elif isinstance(func, ast.Name) and func.id in functions:
            name = functions[func.id]
        else:
            continue
        if name == "dump_traceback_later":
            found.append((node.lineno, "faulthandler.dump_traceback_later is armed"))
        elif name == "dump_traceback" and not _all_threads_is_false(node):
            found.append((node.lineno, "faulthandler.dump_traceback dumps every thread (all_threads is true or defaulted)"))
    return found


def timeout_strings_in_source(source: str) -> list:
    """(line, text) of every string of the code that names pytest's faulthandler_timeout (an addopts, a -o argument, a command line)."""
    return [(n.lineno, "a string names pytest's faulthandler_timeout: %r" % n.value[:80])
            for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str) and TIMEOUT_NAME.search(n.value)]


def python_problems(root: Path) -> list:
    out = []
    for path in python_files(root):
        where = path.relative_to(root).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            found = calls_in_source(source)
        except (SyntaxError, UnicodeDecodeError, ValueError) as error:
            out.append(_say(where, "the file cannot be read as Python (%s), so it cannot be shown free of the dump" % error))
            continue
        out += [_say("%s:%d" % (where, line), what) for line, what in found]
    return out


def string_problems(root: Path) -> list:
    """The strings of every conftest.py and of scripts/ that name faulthandler_timeout."""
    paths = [p for p in python_files(root, ("tests",)) if p.name == "conftest.py"] + list(python_files(root, ("scripts",)))
    out = []
    for path in paths:
        try:
            found = timeout_strings_in_source(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError, ValueError):
            continue  # python_problems already says that a file cannot be read
        out += [_say("%s:%d" % (path.relative_to(root).as_posix(), line), what) for line, what in found]
    return out


def _value_names_timeout(value) -> bool:
    return bool(TIMEOUT_NAME.search(" ".join(value) if isinstance(value, list) else str(value)))


def config_problems(root: Path) -> list:
    out = []
    for table in _pytest_tables(_pyproject(root)):
        if "faulthandler_timeout" in table:
            out.append(_say("pyproject.toml [tool.pytest.ini_options]", "faulthandler_timeout is set (it arms dump_traceback_later for every test)"))
        if _value_names_timeout(table.get("addopts", "")):
            out.append(_say("pyproject.toml [tool.pytest.ini_options] addopts", "addopts names faulthandler_timeout"))
    for name, section in (("pytest.ini", "pytest"), ("setup.cfg", "tool:pytest"), ("tox.ini", "pytest")):
        path = root / name
        if not path.is_file():
            continue
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(path.read_text(encoding="utf-8"))
        if parser.has_option(section, "faulthandler_timeout"):
            out.append(_say("%s [%s]" % (name, section), "faulthandler_timeout is set (it arms dump_traceback_later for every test)"))
        if parser.has_option(section, "addopts") and _value_names_timeout(parser.get(section, "addopts")):
            out.append(_say("%s [%s] addopts" % (name, section), "addopts names faulthandler_timeout"))
    return out


def workflow_problems(root: Path) -> list:
    out = []
    folder = root / ".github" / "workflows"
    for path in sorted(folder.glob("*.yml")) if folder.is_dir() else []:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = re.split(r"(?:^|\s)#", line, maxsplit=1)[0]
            if TIMEOUT_NAME.search(code):
                out.append(_say("%s:%d" % (path.relative_to(root).as_posix(), number), "the workflow sets pytest's faulthandler_timeout: %s" % code.strip()[:100]))
    return out


def problems(root: Path) -> list:
    return python_problems(root) + string_problems(root) + config_problems(root) + workflow_problems(root)


def _tree(tmp_path: Path, files: dict) -> Path:
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_no_file_of_the_repository_arms_a_gil_free_thread_dump():
    found = problems(ROOT)
    assert not found, "\n".join(found)


# The two lines of tests/conftest.py of 03425bb8, which the e2e of the Windows part 3 ran.
OLD_CONFTEST = '''import faulthandler


def pytest_runtest_setup(item):
    handle = open("w.log", "a")
    faulthandler.dump_traceback_later(150.0, repeat=True, file=handle)


def pytest_runtest_teardown(item, nextitem):
    faulthandler.cancel_dump_traceback_later()
'''


def test_the_conftest_of_03425bb8_is_red_and_names_the_file_and_the_line(tmp_path):
    found = problems(_tree(tmp_path, {"tests/conftest.py": OLD_CONFTEST}))
    assert len(found) == 1
    assert found[0].startswith("tests/conftest.py:6: faulthandler.dump_traceback_later is armed. How to fix: use tests/_stack_watchdog.py")
    assert "crashed the Windows part 3 worker" in found[0]


@pytest.mark.parametrize("source, line", [
    ("import faulthandler\nfaulthandler.dump_traceback_later(1)\n", 2),
    ("import faulthandler as fh\nfh.dump_traceback_later(1, repeat=True)\n", 2),
    ("from faulthandler import dump_traceback_later\ndump_traceback_later(1)\n", 2),
    ("from faulthandler import dump_traceback_later as arm\ndef f():\n    arm(1)\n", 3),
    ("import faulthandler\nfaulthandler.dump_traceback()\n", 2),
    ("import faulthandler\nfaulthandler.dump_traceback(all_threads=True)\n", 2),
    ("import faulthandler, sys\nfaulthandler.dump_traceback(sys.stderr, True)\n", 2),
    ("import faulthandler\nfaulthandler.dump_traceback(all_threads=some_flag)\n", 2),
    ("from faulthandler import dump_traceback\ndump_traceback(None)\n", 2),
])
@pytest.mark.parametrize("folder", ["tests", "scripts", "src/pkg"])
def test_every_form_of_the_call_is_red_in_every_folder(tmp_path, folder, source, line):
    found = python_problems(_tree(tmp_path, {folder + "/a.py": source}))
    assert [f.split(":")[0:2] for f in found] == [["%s/a.py" % folder, str(line)]]


def test_a_file_that_cannot_be_parsed_is_red_and_not_skipped(tmp_path):
    found = python_problems(_tree(tmp_path, {"scripts/broken.py": "def (:\n"}))
    assert len(found) == 1 and found[0].startswith("scripts/broken.py: the file cannot be read as Python")


@pytest.mark.parametrize("source", [
    "import faulthandler\nfaulthandler.dump_traceback(all_threads=False)\n",
    "import faulthandler, sys\nfaulthandler.dump_traceback(sys.stderr, False)\n",
    "import faulthandler\nfaulthandler.enable(all_threads=True)\nfaulthandler.cancel_dump_traceback_later()\n",
    "# faulthandler.dump_traceback_later(1)\nx = 'faulthandler.dump_traceback_later(1)'\n",
    '"""faulthandler.dump_traceback_later(1)"""\n',
    "def dump_traceback_later(x):\n    return x\ndump_traceback_later(1)\n",
    "class faulthandler:\n    def dump_traceback_later(self): ...\nfaulthandler().dump_traceback_later()\n",
])
def test_the_uses_that_do_not_crash_a_live_process_are_green(tmp_path, source):
    assert python_problems(_tree(tmp_path, {"tests/a.py": source})) == []


def test_a_folder_in_norecursedirs_is_the_only_one_left_out(tmp_path):
    call = "import faulthandler\nfaulthandler.dump_traceback_later(1)\n"
    pyproject = '[tool.pytest.ini_options]\nnorecursedirs = ["playwright-upstream"]\n'
    root = _tree(tmp_path, {"pyproject.toml": pyproject, "tests/playwright-upstream/a.py": call, "tests/vendor/b.py": call})
    assert [f.split(":")[0] for f in python_problems(root)] == ["tests/vendor/b.py"]
    assert excluded_dirs(root) == {"__pycache__", "playwright-upstream"}


@pytest.mark.parametrize("pyproject", [
    '[tool.pytest.ini_options]\nfaulthandler_timeout = 300\n',
    '[tool.pytest.ini_options]\naddopts = "-m unit -o faulthandler_timeout=300"\n',
    '[tool.pytest.ini_options]\naddopts = ["-m", "unit", "--faulthandler-timeout=300"]\n',
    '[tool.pytest]\nfaulthandler_timeout = 300\n',
])
def test_the_timeout_of_pytest_in_pyproject_is_red(tmp_path, pyproject):
    found = config_problems(_tree(tmp_path, {"pyproject.toml": pyproject}))
    assert len(found) == 1 and found[0].startswith("pyproject.toml [tool.pytest")


@pytest.mark.parametrize("name, section", [("pytest.ini", "pytest"), ("setup.cfg", "tool:pytest"), ("tox.ini", "pytest")])
def test_the_timeout_of_pytest_in_an_ini_file_is_red(tmp_path, name, section):
    found = config_problems(_tree(tmp_path, {name: "[%s]\nfaulthandler_timeout = 300\n" % section}))
    assert len(found) == 1 and found[0].startswith("%s [%s]" % (name, section))
    found = config_problems(_tree(tmp_path / "b", {name: "[%s]\naddopts = -x --faulthandler-timeout=9\n" % section}))
    assert len(found) == 1 and found[0].startswith("%s [%s] addopts" % (name, section))


def test_a_config_with_no_timeout_is_green(tmp_path):
    files = {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = "-m unit"\ntimeout = 420\n', "pytest.ini": "[pytest]\naddopts = -x\n",
             "tox.ini": "[tox]\nenvlist = a\n[testenv]\ncommands = pytest -o faulthandler_timeout=3\n", "setup.cfg": "[flake8]\nmax-line-length = 9\n"}
    assert config_problems(_tree(tmp_path, files)) == []


def test_a_conftest_and_a_script_that_name_the_timeout_in_a_string_are_red(tmp_path):
    root = _tree(tmp_path, {
        "tests/conftest.py": "def pytest_configure(config):\n    config.addinivalue_line('addopts', '--faulthandler-timeout=9')\n",
        "scripts/run.py": "ARGS = ['pytest', '-o', 'faulthandler_timeout=9']\n",
        "tests/test_a.py": "ARGS = ['-o', 'faulthandler_timeout=9']\n",
    })
    assert [f.split(":")[0:2] for f in string_problems(root)] == [["tests/conftest.py", "2"], ["scripts/run.py", "1"]]


def test_a_workflow_that_sets_the_timeout_is_red_and_a_comment_is_not(tmp_path):
    root = _tree(tmp_path, {".github/workflows/a.yml": "jobs:\n  t:\n    steps:\n      # pytest -o faulthandler_timeout=9 is what not to do\n"
                                                       "      - run: pytest -o faulthandler_timeout=300 tests  # not this\n"
                                                       "      - run: pytest --faulthandler-timeout 5\n"
                                                       "      - run: pytest tests  # --faulthandler-timeout 5\n"})
    assert [f.split(":")[0:2] for f in workflow_problems(root)] == [[".github/workflows/a.yml", "5"], [".github/workflows/a.yml", "6"]]
