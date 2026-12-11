"""What a frame of another site sees of the top viewport while the top scrolls, and when a lazy frame loads, is what stock Firefox with stock Playwright sees.

A frame of another site runs in another process. It does not know where it is in the window: the parent tells it, as a matrix and as the part of the top viewport
that shows the frame (the remote document's visible rect). ``IntersectionObserver`` of a document in that frame, and the ``loading=lazy`` frames inside it,
read that rect. If the matrix the parent sends is moved from the real chrome offset to the declared one and the rect is not moved with it, the frame sees the
viewport shifted: its observer reports a ratio that is not the visible part of the frame, and a lazy frame loads too early or too late. Both are readable by any page.

THE VERDICT IS "THE SAME AS STOCK" (``_stock_twin``): Playwright's own Firefox, driven by the stock Playwright client, does the same steps first, on the same local pages, at the same
window size and scale; ours must read what stock reads, step by step. No expected value is computed here: not a ratio from geometry, not a margin of a pref.

  1. The intersection of a frame, per display case (the four of the window tests). The top page is tall and holds a frame of another site, 300x300, at document y 1000. The frame's
     page has a box ``#t`` of 300x300. Its script makes a NEW ``IntersectionObserver`` (threshold [0]) at every look, whose first callback always comes, and reports ``isIntersecting``,
     ``intersectionRatio``, ``rootBounds`` and the ``intersectionRect``. The top scrolls (``scrollTo``) so that the frame's top sits at a chosen place in the viewport: 100 (all visible), -50,
     -150, -250 (the top part clipped), -320 (all above: none visible), the viewport height less 60 (the bottom part clipped), the viewport height plus 20 (all below), and 100 again. At each step
     the test waits until the top's own ``getBoundingClientRect`` of the frame is where the scroll put it, and then until two looks of the frame, 100 ms apart, agree. Ours equals stock's at every
     step: ``isIntersecting``, ``rootBounds`` (null for a frame of another site), the ratio within a CSS pixel of the frame's height, and the intersection rectangle within a CSS pixel. The step "all above"
     is the one the candidate showed different.
  2. Lazy frames, per display case. (a) A ``loading=lazy`` frame of another site in the top document, at document y 4000, with its top 640 CSS pixels below the viewport and then 560: whether it was
     requested at each. (b) A ``loading=lazy`` frame of a third site INSIDE a frame of another site, at y 200 of that frame, which is itself at document y 4000, with its top 24 CSS pixels below the
     viewport's bottom edge and then 24 above it: whether it was requested at each. The server's own record of requests says what was asked (the requests of each browser have a path of their own). The
     "not yet" side is watched for 1.5 s, the "near" side is waited for up to 6 s; ours equals stock's in every one of them.

THE TWIN RULE (``DECLARED``): stock's cross-site frame is in the top's process (stock Playwright's Firefox sets ``fission.webContentIsolationStrategy=0``) and ours is not. A field of a step that
depends on that is in the record and not compared with stock, and the retail capture decides it. Declared: ``box`` (the size of ``boundingClientRect``) of the two steps where the frame is fully out of
view ("all above", "all below"). In Mozilla's code a fission frame scrolled fully out of view reads an empty ``boundingClientRect``: DOMIntersectionObserver.cpp 792-794 returns early when there is no
in-process root frame, after the transform chain HitTestingTreeNode.cpp 298-328, BrowserChild.cpp 3751-3778 and UnitTransforms.h 343-351; Mozilla's own web-platform meta
(testing/web-platform/meta/intersection-observer/cross-origin-iframe.sub.html.ini) marks that out-of-view step FAIL under fission. Stock's frame is in-process, so it reads the rectangle, and ours,
as every retail fission frame, does not. The ``box`` of the steps where the frame is in view stays compared (both sides agree there), and so does every other field of every step.
``recorded_differences`` of the report lists what differs in the declared fields.

The record also has the scales of each browser (page and chrome ``devicePixelRatio``, and the real scale of the screen from chrome scope).

The engine that answers these values is not released yet: with a matrix moved and a rect not moved, the readings and the lazy loads differ from stock's, so this test is RED there, on purpose.
stock-test: tests/test_intersection_and_lazy_loading_in_a_frame_of_another_site_e2e.py::test_the_intersection_of_a_frame_of_another_site_is_what_stock_reads
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from _fission_frames import Sites, wait_frame
from _stock_twin import IN_PROCESS_FRAME, Chrome, both, run_twin, split_differences
from _window_origin import CASES, DEADLINE_S, observe, settled, wait_for

pytestmark = pytest.mark.e2e

FRAME_SIZE = 300
#: The frame's top in the top document, in CSS pixels.
IO_TOP = 1000
LAZY_TOP = 4000
#: One CSS pixel: scroll and boxes are snapped to device pixels.
TOLERANCE_PX = 1.0
WATCH_S = 1.5
#: The fields of a step of the intersection record that are recorded and not compared with stock, with the reason (``_stock_twin.REASONS``): a pattern of canonical paths of ``measured``
#: (``steps.all above.box*``), and ``IN_PROCESS_FRAME`` or ``SYNTHETIC_DRAG``. The boundingClientRect of the observer's entry (``box``) at the two steps where the frame is fully out of view is
#: the empty rectangle of a fission frame (DOMIntersectionObserver.cpp 792-794, early return with no in-process root frame; HitTestingTreeNode.cpp 298-328, BrowserChild.cpp 3751-3778,
#: UnitTransforms.h 343-351; Mozilla's web-platform meta cross-origin-iframe.sub.html.ini marks the step FAIL under fission) and the whole rectangle in stock's in-process frame: recorded, and the
#: retail capture decides it. The step names are those of ``_steps_of``.
DECLARED: Dict[str, str] = {"steps.all above.box*": IN_PROCESS_FRAME, "steps.all below.box*": IN_PROCESS_FRAME}
NEAR_WAIT_S = 6

TOP_IO = """<!doctype html><meta charset=utf-8><title>io</title>
<style>html,body{margin:0;padding:0}body{height:4000px}
#f{position:absolute;left:20px;top:%dpx;width:300px;height:300px;border:0}</style>
<body><iframe id=f src="%%s"></iframe>""" % IO_TOP

FRAME_IO = """<!doctype html><meta charset=utf-8><title>io</title>
<style>html,body{margin:0;padding:0}#t{width:300px;height:300px;background:#9bd}</style><body><div id=t></div>"""

#: A new observer at every look: its first callback is always queued, whatever the thresholds, and carries the state now.
LOOK = """() => new Promise(resolve => {
  const io = new IntersectionObserver(entries => {
    const e = entries[entries.length - 1];
    io.disconnect();
    const box = r => r && {x: r.x, y: r.y, w: r.width, h: r.height};
    resolve({isIntersecting: e.isIntersecting, ratio: e.intersectionRatio, rootBounds: box(e.rootBounds),
             box: box(e.boundingClientRect), inter: box(e.intersectionRect)});
  }, {threshold: [0]});
  io.observe(document.getElementById('t'));
})"""

TOP_BOX = """() => { const r = document.getElementById('f').getBoundingClientRect(); return {top: r.top, vh: document.documentElement.clientHeight}; }"""

FRAME_LAZY_HOST = """<!doctype html><meta charset=utf-8><title>host</title>
<style>html,body{margin:0;padding:0}iframe{position:absolute;left:0;top:200px;width:100px;height:50px;border:0}</style>
<body><iframe loading=lazy src="%s"></iframe>"""

LEAF = "<!doctype html><meta charset=utf-8><title>leaf</title><body>leaf"


def _top_lazy(height: int, loading: str, src: str) -> str:
    """The top page of the lazy cases: a tall page with ONE frame of another site at document y ``LAZY_TOP``, ``height`` high; ``loading`` is the attribute's value."""
    return ("<!doctype html><meta charset=utf-8><title>lazy</title>"
            "<style>html,body{margin:0;padding:0}body{height:9000px}"
            "iframe{position:absolute;left:20px;top:%dpx;width:300px;height:%dpx;border:0}</style>"
            '<body><iframe id=f loading=%s src="%s"></iframe>' % (LAZY_TOP, height, loading, src))


def _steps_of(vh: float) -> List[List[Any]]:
    return [["all visible", 100], ["top 50 clipped", -50], ["top 150 clipped", -150], ["top 250 clipped", -250], ["all above", -320],
            ["bottom 240 clipped", vh - 60], ["all below", vh + 20], ["all visible again", 100]]


def _scroll_so_that_the_frame_top_is(page, frame_top: float, to: float) -> None:
    """Scrolls the top so that an element at document y ``frame_top`` has its top ``to`` CSS pixels below the top of the viewport."""
    page.evaluate("(y) => window.scrollTo(0, y)", frame_top - to)


def _intersection(sites, page, chrome: Chrome, tag: str) -> Dict[str, Any]:
    page.goto(sites.url("A", "/io-" + tag), wait_until="load", timeout=30000)
    frame = wait_frame(page, sites.origin["B"], "/io", seconds=DEADLINE_S)
    wait_for(page, lambda: frame.evaluate("() => document.readyState") == "complete")
    scales = chrome.scales()
    vh = page.evaluate(TOP_BOX)["vh"]
    steps: Dict[str, Any] = {}
    for name, step_top in _steps_of(vh):
        page.evaluate("(y) => window.scrollTo(0, y)", IO_TOP - step_top)
        wait_for(page, lambda: abs(page.evaluate(TOP_BOX)["top"] - step_top) <= TOLERANCE_PX)
        reading = settled(page, lambda: frame.evaluate(LOOK))
        inter = reading["inter"] or {"y": 0, "h": 0}
        steps[name] = {"top": round(page.evaluate(TOP_BOX)["top"]), "isIntersecting": reading["isIntersecting"], "ratio": round(reading["ratio"], 4),
                       "rootBounds": reading["rootBounds"], "box": [reading["box"]["w"], reading["box"]["h"]], "inter_y": round(inter["y"], 2), "inter_h": round(inter["h"], 2)}
    return {"scales": scales, "measured": {"viewport_height": vh, "steps": steps}}


def _lazy(sites, page, chrome: Chrome, tag: str) -> Dict[str, Any]:
    """Whether each lazy frame was requested at each distance. The requests of one browser have a path with its tag, so the other's do not count."""
    measured: Dict[str, Any] = {}
    page.goto(sites.url("A", "/lazy-top-" + tag), wait_until="load", timeout=30000)
    scales = chrome.scales()
    vh = page.evaluate(TOP_BOX)["vh"]

    def requested_top() -> int:
        return len(sites.seen("B", "/leaf-top-" + tag))

    _scroll_so_that_the_frame_top_is(page, LAZY_TOP, vh + 640)
    measured["top_640_below"] = observe(page, requested_top, WATCH_S)[-1] > 0
    _scroll_so_that_the_frame_top_is(page, LAZY_TOP, vh + 560)
    measured["top_560_below"] = wait_for(page, lambda: requested_top() >= 1, NEAR_WAIT_S)

    page.goto(sites.url("A", "/lazy-nested-" + tag), wait_until="load", timeout=30000)
    wait_frame(page, sites.origin["B"], "/host-" + tag, seconds=DEADLINE_S)
    vh = page.evaluate(TOP_BOX)["vh"]

    def requested_nested() -> int:
        return len(sites.seen("C", "/leaf-nested-" + tag))

    # the lazy frame is at y 200 of its host: its top is 24 below the bottom edge of the viewport when the host's top is vh - 200 + 24
    _scroll_so_that_the_frame_top_is(page, LAZY_TOP, vh - 200 + 24)
    measured["nested_24_below"] = observe(page, requested_nested, WATCH_S)[-1] > 0
    _scroll_so_that_the_frame_top_is(page, LAZY_TOP, vh - 200 - 24)
    measured["nested_24_above"] = wait_for(page, lambda: requested_nested() >= 1, NEAR_WAIT_S)
    return {"scales": scales, "measured": measured}


def _register(sites: Sites, tag: str) -> None:
    sites.route("A", "/io-" + tag, lambda handler: TOP_IO % sites.url("B", "/io"))
    sites.route("B", "/io", FRAME_IO)
    sites.route("A", "/lazy-top-" + tag, lambda handler: _top_lazy(100, "lazy", sites.url("B", "/leaf-top-" + tag)))
    sites.route("A", "/lazy-nested-" + tag, lambda handler: _top_lazy(FRAME_SIZE, "eager", sites.url("B", "/host-" + tag)))
    sites.route("B", "/leaf-top-" + tag, LEAF)
    sites.route("B", "/host-" + tag, lambda handler: FRAME_LAZY_HOST % sites.url("C", "/leaf-nested-" + tag))
    sites.route("C", "/leaf-nested-" + tag, LEAF)


def _twin(case: str, firefox_binary: str, monkeypatch, steps) -> Any:
    """Stock first, ours second, each on pages of its own tag. The browsers are told apart by the order: the first call is stock's."""
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads of the record
    with Sites() as sites:
        order = iter(("stock", "ours"))
        for tag in ("stock", "ours"):
            _register(sites, tag)
        stock, ours = run_twin(case, firefox_binary, lambda page, chrome: steps(sites, page, chrome, next(order)))
    return stock, ours


TOLERANCES = {"ratio": TOLERANCE_PX / FRAME_SIZE + 0.001, "inter_y": TOLERANCE_PX, "inter_h": TOLERANCE_PX, "top": TOLERANCE_PX, "viewport_height": 0.0}


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_intersection_of_a_frame_of_another_site_is_what_stock_reads(firefox_binary, monkeypatch, case, record_property):
    stock, ours = _twin(case, firefox_binary, monkeypatch, _intersection)
    differing, recorded = split_differences(stock["measured"], ours["measured"], DECLARED, TOLERANCES, "measured")
    record_property("recorded_differences", "\n".join(recorded))
    assert not differing, (
        "%s: what the frame of another site reads of the scrolled top is not what stock reads (a step reads the ratio, isIntersecting, rootBounds and the intersection rectangle):\n  %s%s"
        % (case, "\n  ".join(differing), both(case, stock, ours)))


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_lazy_frame_loads_when_it_does_on_stock(firefox_binary, monkeypatch, case):
    stock, ours = _twin(case, firefox_binary, monkeypatch, _lazy)
    differing = split_differences(stock["measured"], ours["measured"], {}, {}, "measured")[0]
    assert not differing, (
        "%s: a lazy frame is requested at another distance than on stock (requested or not, at the four distances):\n  %s%s"
        % (case, "\n  ".join(differing), both(case, stock, ours)))
