"""Every page or frame that an e2e test asks the fake sites for is a route that the same file registers.

``Sites`` (``tests/_fission_frames.py``) answers a path that nobody routed with a 404 and an EMPTY body, in no error. A page that is loaded from such a path is an empty document: the test
goes on and fails later, in a place that does not say why. The intersection twin did that: the frame's source was ``sites.url("B", "/io")``, the route of that path was dropped in one commit
and ``_register`` did not get it back, so ``document.getElementById('t')`` was null and ``IntersectionObserver.observe`` threw, in a frame whose request was answered 404.

The rule (a red closes by a written rule that a test imposes on every file): in each test module that runs ``Sites()``, every ``X.url(site, path)`` call, and every
``wait_frame``/``frame_of`` call that names a site and a path (``X.url(site)`` or ``X.origin[site]``, and the path), has a ``X.route(site, path, ...)`` call in the same module.

HOW THE PATHS ARE READ (``ast``, no browser). A path is its text where it is a string. A part that is computed (``"/io-" + tag``, ``"/h%d" % n``, an f-string) is a wildcard, so ``"/io-" + tag`` asked
and ``"/io-" + tag`` routed are the same page. A site that is a name (a loop variable) is any site. A path that is only a name (``sites.url(site, path)``) is any route of that site: it is
resolved at run time, and the module must at least route something for it. The scope is the module: a registration is in a helper that the tests of the module call, and the module is the unit
that holds both ends, so the check does not follow calls.

THE EXEMPTIONS are listed in ``EXEMPT`` with the reason; an entry that no call uses any more is itself red, so the list cannot outlive its case.

Known-bad input: the intersection file as it was (``sites.url("B", "/io")`` asked, ``B /io`` never routed), and a snippet of the same shape. Green: the file with the route back, a snippet that routes it,
and the paths with a computed part. The scan must find calls: a scan that reads no ``url`` and no ``route`` of a file that has both is red, so a change of the call shapes cannot turn the check into a pass.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

import pytest

pytestmark = pytest.mark.unit

TESTS = Path(__file__).resolve().parent

#: (file name, site, path as the scan reads it) -> why this asked path is no page that a browser loads. A path that is asked and compared, never requested.
EXEMPT: Dict[Tuple[str, str, str], str] = {
    ("test_fission_frames_workers_storage_and_special_frames_e2e.py", "B", "/"):
        "the expected scope of a service worker (the folder of its script) is compared with the scope the page reads; no request is made for it",
}

#: A frame lookup: ``wait_frame(page, origin, path)`` and ``frame_of(page, origin, path)``, ``origin`` being ``X.url(site)`` or ``X.origin[site]``.
FRAME_LOOKUPS = ("wait_frame", "frame_of")

_SPEC = re.compile(r"%[-#0 +]*\d*(?:\.\d+)?[sdrifx]")
_FORMAT_FIELD = re.compile(r"\{[^{}]*\}")


class Use(NamedTuple):
    kind: str       # "url" or "route"
    site: str       # "A", "B", "C" or "*" (not a literal)
    path: str       # the text, a computed part as "*"
    line: int


def _shape(node: ast.AST) -> str:
    """The text of a path expression, a computed part as ``*``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _shape(node.left) + _shape(node.right)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
        return _SPEC.sub("*", node.left.value)
    if isinstance(node, ast.JoinedStr):
        return "".join(_shape(part.value) if isinstance(part, ast.Constant) or not isinstance(part, ast.FormattedValue) else "*" for part in node.values)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format"
            and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str)):
        return _FORMAT_FIELD.sub("*", node.func.value.value)
    return "*"


def _site(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and node.value in ("A", "B", "C"):
        return node.value
    return "*"


def _is_url_call(node: ast.AST, args: int) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "url" and len(node.args) == args and not node.keywords


def _origin_site(node: ast.AST) -> Optional[str]:
    """The site of an origin expression: ``X.url("B")`` or ``X.origin["B"]``; None for anything else."""
    if _is_url_call(node, 1):
        return _site(node.args[0])
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "origin":
        return _site(node.slice)
    return None


def uses_in(source: str) -> List[Use]:
    """Every path a module asks the fake sites for (``url``) and every one it registers (``route``), in source order."""
    out: List[Use] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        if _is_url_call(node, 2):
            out.append(Use("url", _site(node.args[0]), _shape(node.args[1]), node.lineno))
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "route" and len(node.args) >= 3 and isinstance(node.args[0], (ast.Constant, ast.Name)):
            out.append(Use("route", _site(node.args[0]), _shape(node.args[1]), node.lineno))
        elif isinstance(node.func, ast.Name) and node.func.id in FRAME_LOOKUPS and len(node.args) >= 3:
            site = _origin_site(node.args[1])
            if site is not None:
                out.append(Use("url", site, _shape(node.args[2]), node.lineno))
    return out


def runs_sites(source: str) -> bool:
    """Whether the module builds a ``Sites()`` (a call, not a name in text)."""
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Sites" for n in ast.walk(ast.parse(source)))


def _same_page(asked: Use, routed: Use) -> bool:
    if "*" not in (asked.site, routed.site) and asked.site != routed.site:
        return False
    if asked.path == "*" or routed.path == "*":
        return True
    pattern = lambda text: re.compile(".*".join(re.escape(part) for part in text.split("*")))  # noqa: E731
    return bool(pattern(asked.path).fullmatch(routed.path) or pattern(routed.path).fullmatch(asked.path))


def unrouted(source: str, name: str = "<module>") -> List[str]:
    """What the module asks for that it does not route, one line each: where, what, how to correct, which rule. ``[]`` when each is routed or exempt."""
    uses = uses_in(source)
    routes = [u for u in uses if u.kind == "route"]
    problems: List[str] = []
    for asked in (u for u in uses if u.kind == "url"):
        if (name, asked.site, asked.path) in EXEMPT:
            continue
        if not any(_same_page(asked, routed) for routed in routes):
            problems.append(
                "%s:%d asks the fake sites for %s %s and nothing in the module routes it: an unrouted path is a 404 with an empty body (tests/_fission_frames.py), so the page that loads it is "
                "an empty document. Add sites.route(%r, %r, <page>) where the module registers its pages (the rule: every page a test asks the fake sites for is a route of the same module)"
                % (name, asked.line, "site " + asked.site, repr(asked.path), asked.site, asked.path))
    return problems


def _modules() -> Dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(TESTS.glob("*.py")) if path.name != Path(__file__).name
            and "Sites(" in path.read_text(encoding="utf-8") and runs_sites(path.read_text(encoding="utf-8"))}


# ---- the rule, on every module of the tests ------------------------------------------------------------------------------------------

def test_every_page_an_e2e_test_asks_the_fake_sites_for_is_routed_by_its_module():
    problems: List[str] = []
    for name, source in _modules().items():
        problems += unrouted(source, name)
    assert not problems, "\n" + "\n".join(problems)


def test_an_exemption_that_no_call_uses_is_red():
    used = set()
    for name, source in _modules().items():
        used |= {(name, u.site, u.path) for u in uses_in(source) if u.kind == "url"}
    stale = sorted(set(EXEMPT) - used)
    assert not stale, "EXEMPT lists a path that no module asks for any more (remove it, with its reason): %r" % (stale,)


def test_the_scan_reads_the_calls_of_the_modules_it_judges():
    """A scan that finds no ``url`` or no ``route`` in a module that has them judges nothing; the modules are checked one by one for that."""
    modules = _modules()
    assert len(modules) >= 17, "the scan found %d modules that run Sites(); the tests of the fission frames and the twins are at least that: %s" % (len(modules), sorted(modules))
    for name, source in modules.items():
        uses = uses_in(source)
        kinds = {u.kind for u in uses}
        assert kinds == {"url", "route"}, "%s runs Sites() and the scan read %s of it (calls read: %d)" % (name, sorted(kinds) or "nothing", len(uses))
    intersection = uses_in(modules["test_intersection_and_lazy_loading_in_a_frame_of_another_site_e2e.py"])
    assert {("url", "B", "/io"), ("route", "B", "/io")} <= {(u.kind, u.site, u.path) for u in intersection}, "the intersection file is read without its frame page"


# ---- known bad and known good ---------------------------------------------------------------------------------------------------------

#: The shape of the intersection file when it was red: the frame's source is B /io and only A is routed.
OLD_REGISTER = '''
def _intersection(sites, page, chrome, tag):
    page.goto(sites.url("A", "/io-" + tag))
    frame = wait_frame(page, sites.origin["B"], "/io", seconds=30)

def _register(sites, tag):
    sites.route("A", "/io-" + tag, lambda handler: TOP_IO % sites.url("B", "/io"))
    sites.route("B", "/leaf-top-" + tag, LEAF)
    sites.route("C", "/leaf-nested-" + tag, LEAF)
'''

NEW_REGISTER = OLD_REGISTER.replace('    sites.route("B", "/leaf-top-"', '    sites.route("B", "/io", FRAME_IO)\n    sites.route("B", "/leaf-top-"')


def test_the_old_intersection_register_is_red_and_says_where_what_and_how_to_correct():
    problems = unrouted(OLD_REGISTER, "old.py")
    assert len(problems) == 2, problems        # the url in the page of A and the frame lookup
    assert all("old.py:" in p and "site B" in p and "'/io'" in p and "sites.route('B', '/io'" in p for p in problems), problems


def test_the_register_with_the_route_back_is_green():
    assert unrouted(NEW_REGISTER, "new.py") == []


def test_a_route_of_another_site_does_not_answer_for_the_asked_site():
    source = 'def f(s):\n    s.url("B", "/x")\n    s.route("A", "/x", "page")\n'
    assert len(unrouted(source, "snippet.py")) == 1


def test_a_computed_part_of_a_path_is_the_same_page_on_both_sides():
    green = 'def f(s, tag):\n    s.url("A", "/page-" + tag)\n    s.url("B", "/h%d" % 1)\n    s.route("A", "/page-" + tag, "p")\n    s.route("B", "/h%d" % 2, "p")\n'
    assert unrouted(green, "snippet.py") == []
    red = 'def f(s, tag):\n    s.url("A", "/page-" + tag)\n    s.route("A", "/other-" + tag, "p")\n'
    assert len(unrouted(red, "snippet.py")) == 1


def test_a_loop_over_the_sites_routes_every_site():
    source = 'def f(s):\n    s.url("C", "/file.bin")\n    for site in ("A", "B", "C"):\n        s.route(site, "/file.bin", "x")\n'
    assert unrouted(source, "snippet.py") == []


def test_the_files_of_the_tests_read_the_old_intersection_file_as_red():
    """The file as it was when the route was gone (the register without ``B /io``), cut from the real file: the real shape, not only a snippet."""
    source = (TESTS / "test_intersection_and_lazy_loading_in_a_frame_of_another_site_e2e.py").read_text(encoding="utf-8")
    old = source.replace('    sites.route("B", "/io", FRAME_IO)\n', "")
    assert old != source, "the intersection file does not route B /io in the form this check removes"
    assert unrouted(old, "test_intersection_and_lazy_loading_in_a_frame_of_another_site_e2e.py"), "the file without the route of B /io is not red"
    assert unrouted(source, "test_intersection_and_lazy_loading_in_a_frame_of_another_site_e2e.py") == []
