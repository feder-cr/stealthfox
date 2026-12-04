"""A popup opened from a maximized main window reads the sizes retail Firefox reads, at every declared scale.

What it fixes: ``window.open(url, '', features)`` from a window the browser has stored as maximized. The size a popup gets depends on the feature string: a
``width`` and a ``height`` give the content size asked for; a popup that names no size (``popup``) or only one of the two takes the rest from the main window (its
content area, less the popup's own frame); the screen and the scale decide the numbers. The expectations are retail Firefox 159 on Windows, measured, with a
maximized main window whose state the browser has stored, per display case: scale 1.0, 1.25 and 1.5 on a 1920x1080 panel and scale 2.0 on a 1600x1200 one (device
pixels), the four cases of ``_window_origin.CASES``.

NO NUMBER OF RETAIL IS TYPED HERE. Every retail value is read from ``ci/retail-popup-sizes.json``, which ``scripts/extract_retail_popup_sizes.py`` extracts from the retail
capture (round 12 of the window-geometry capture: the ``popup_sizes`` step of each raw.json, launch ``a`` checked against launch ``b``, and the ``popup`` rows of
``captures/WINDOW_GEOMETRY_POPUP_FRAME.csv`` checked against it; the file carries the round, the run, the browser's version, build id and installer sha256, and the sha256 of every
file read). A hand table in this docstring was wrong once (an outer width of 514 at scale 1.5, the value of 1.25; retail read 515), which is why there is none.

Each popup reads its own window twice: in its first inline script (the moment a page's first script can look) and at ``load``. Both readings are asserted, one test
function per feature string, each in a fresh browser and page with ONE popup per case:

  * ``width=500,height=400``, ``popup``: inner size, outer size and ``visualViewport.height`` (the two the capture of the feature string gave and the test has always compared);
  * ``width=500``, ``height=400``, ``width=300,height=200``, ``width=800,height=600``: inner size.

A popup that names a position and no size (``left=100,top=100``, ``left=5000,top=5000``) opens normal, not maximized, at the size the main window stored, at the page's
position kept inside the work area (the same main window): inner, outer and ``screenX``/``screenY`` are asserted.

Also read, and named in the failure message but not asserted (the extract carries no value for them): ``visualViewport.width``, and ``screenX``, ``screenY`` for the
feature strings that name no position. ``devicePixelRatio`` is asserted equal to the case's scale.

Why a page reads it: the size of a popup it opened, and the outer size around it, are one line of script; a popup whose sizes are the host window manager's is a
browser that does not run on Windows. Linux and Windows run the same assertions: the declaration, not the host, is what is read.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import pytest
from _fission_frames import Sites
import _retail_window_formula as formula
from _window_origin import CASES, DEADLINE_S, launch_case, settled, wait_for

pytestmark = pytest.mark.e2e

#: The four cases in the order of their scale: 1.0, 1.25, 1.5, 2.0 (the keys of ``_window_origin.CASES``, in the order of their scale).
ORDER = ["1920x1080-dpr1.0", "1920x1080-dpr1.25", "1920x1080-dpr1.5", "1600x1200-dpr2.0"]

#: The button that opens the popup: ``position:fixed`` at (20, 20), 160x40 CSS pixels; its centre is the point of the real click.
OPEN = (100, 40)

TOP = """<!doctype html><meta charset=utf-8><title>main</title>
<style>html,body{margin:0;padding:0;height:100%}
#open{position:fixed;left:20px;top:20px;width:160px;height:40px;margin:0}</style>
<body><button id=open>popup</button><script>
document.getElementById('open').addEventListener('click', () => { window.open(window.__popupUrl, '', window.__popupFeatures); });
</script>"""

#: The first inline script records the window as it is when the script runs; the load listener records it again at ``load``.
POPUP = """<!doctype html><meta charset=utf-8><title>popup</title><body style=margin:0>x<script>
function read() {
  return {iw: innerWidth, ih: innerHeight, ow: outerWidth, oh: outerHeight, vw: visualViewport.width, vh: visualViewport.height,
          dpr: devicePixelRatio, sx: screenX, sy: screenY};
}
window.__first = read();
window.addEventListener('load', () => { window.__load = read(); });
</script>"""

READ = "() => ({first: window.__first, load: window.__load || null})"

#: The retail numbers: the file the extraction script writes from the capture (``scripts/extract_retail_popup_sizes.py``); nothing below is typed.
RETAIL = json.loads((Path(__file__).resolve().parent.parent / "ci" / "retail-popup-sizes.json").read_text(encoding="utf-8"))["cases"]

#: case -> (inner, outer or None, visualViewport.height or None): retail's numbers for a feature string; the outer size and the viewport height are compared for these two strings.
Row = Tuple[Tuple[int, int], Optional[Tuple[int, int]], Optional[float]]
COMPARES_OUTER_AND_VIEWPORT = ("width=500,height=400", "popup")


def _table(features: str) -> Dict[str, Row]:
    """The rows of one feature string, for the four cases, from the extract."""
    rows: Dict[str, Row] = {}
    for case in ORDER:
        r = RETAIL[case][features]
        both = features in COMPARES_OUTER_AND_VIEWPORT
        rows[case] = (tuple(r["inner"]), tuple(r["outer"]) if both else None, r["vv_height"] if both else None)
    return rows


SIZED = _table("width=500,height=400")
POPUP_ONLY = _table("popup")
WIDTH_ONLY = _table("width=500")
HEIGHT_ONLY = _table("height=400")
SMALL = _table("width=300,height=200")
MEDIUM = _table("width=800,height=600")


def _read_popup(firefox_binary: str, case: str, features: str, viewport: Optional[Dict[str, int]] = None, launch=launch_case) -> Dict[str, Any]:
    """One popup of ``features`` from a real click on a fresh page, read in its first script and at load (the load reading after two equal looks).

    ``viewport`` is the one the user gives ``new_page``; without it the page takes the viewport the core declares for the main window."""
    with Sites() as sites:
        sites.route("A", "/page", TOP)
        sites.route("A", "/popup", POPUP)
        with launch(firefox_binary, case) as browser:
            page = browser.new_page(viewport=viewport) if viewport else browser.new_page()
            page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
            page.evaluate("([url, features]) => { window.__popupUrl = url; window.__popupFeatures = features; }", [sites.url("A", "/popup"), features])
            with page.expect_popup(timeout=30000) as opened:
                page.mouse.click(*OPEN)         # the client's own click: a trusted event, so window.open is allowed
            popup = opened.value
            try:
                popup.wait_for_load_state("load", timeout=30000)
                wait_for(popup, lambda: popup.evaluate(READ)["load"] is not None, DEADLINE_S)
                reading = settled(popup, lambda: popup.evaluate(READ))
                reading["avail"] = page.evaluate("() => [screen.availWidth, screen.availHeight]")
                return reading
            finally:
                popup.close()


#: case -> (inner, outer, screen): retail's numbers for a popup that names a position and no size, with the screen position the page's left and top give.
Placed = Tuple[Tuple[int, int], Tuple[int, int], Tuple[int, int]]


def _placed(features: str) -> Dict[str, Placed]:
    """The rows of one feature string that names a position and no size, for the four cases, from the extract."""
    return {case: (tuple(RETAIL[case][features]["inner"]), tuple(RETAIL[case][features]["outer"]), tuple(RETAIL[case][features]["screen"])) for case in ORDER}


NEAR = _placed("left=100,top=100")
FAR = _placed("left=5000,top=5000")


def _check_placed(firefox_binary: str, case: str, features: str, table: Dict[str, Placed]) -> None:
    inner, outer, screen = table[case]
    reading = _read_popup(firefox_binary, case, features)
    for when in ("first", "load"):
        r = reading[when]
        label = "%s, window.open(url, '', %r), read in the %s" % (case, features, "first inline script" if when == "first" else "load event")
        assert r is not None, "%s: nothing was read" % label
        seen = "(inner %rx%r, outer %rx%r, screen %r,%r)" % (r["iw"], r["ih"], r["ow"], r["oh"], r["sx"], r["sy"])
        assert (r["iw"], r["ih"]) == inner, "%s: the popup is %rx%r inside, retail reads %rx%r %s" % (label, r["iw"], r["ih"], inner[0], inner[1], seen)
        assert (r["ow"], r["oh"]) == outer, "%s: outerWidth x outerHeight is %rx%r, retail reads %rx%r %s" % (label, r["ow"], r["oh"], outer[0], outer[1], seen)
        assert (r["sx"], r["sy"]) == screen, "%s: screenX, screenY is %r,%r, retail reads %r,%r %s" % (label, r["sx"], r["sy"], screen[0], screen[1], seen)


def _check(firefox_binary: str, case: str, features: str, table: Dict[str, Row]) -> None:
    inner, outer, vv_height = table[case]
    scale = CASES[case][0]
    reading = _read_popup(firefox_binary, case, features)
    for when in ("first", "load"):
        r = reading[when]
        label = "%s, window.open(url, '', %r), read in the %s" % (case, features, "first inline script" if when == "first" else "load event")
        assert r is not None, "%s: nothing was read" % label
        seen = "(inner %rx%r, outer %rx%r, visualViewport %rx%r, devicePixelRatio %r, screen %r,%r)" % (
            r["iw"], r["ih"], r["ow"], r["oh"], r["vw"], r["vh"], r["dpr"], r["sx"], r["sy"])
        assert (r["iw"], r["ih"]) == inner, "%s: the popup is %rx%r inside, retail reads %rx%r %s" % (label, r["iw"], r["ih"], inner[0], inner[1], seen)
        assert r["dpr"] == scale, "%s: devicePixelRatio is %r, the case declares %r %s" % (label, r["dpr"], scale, seen)
        if outer is not None:
            assert (r["ow"], r["oh"]) == outer, "%s: outerWidth x outerHeight is %rx%r, retail reads %rx%r %s" % (label, r["ow"], r["oh"], outer[0], outer[1], seen)
        if vv_height is not None:
            assert r["vh"] == pytest.approx(vv_height, abs=0.01), "%s: visualViewport.height is %r, retail reads %r %s" % (label, r["vh"], vv_height, seen)


@pytest.mark.parametrize("case", ORDER)
def test_a_popup_with_a_width_and_a_height_reads_the_retail_sizes(firefox_binary, case):
    _check(firefox_binary, case, "width=500,height=400", SIZED)


@pytest.mark.parametrize("case", ORDER)
def test_a_popup_with_no_size_reads_the_retail_sizes_of_the_main_window(firefox_binary, case):
    _check(firefox_binary, case, "popup", POPUP_ONLY)


@pytest.mark.parametrize("case", ORDER)
def test_a_popup_with_only_a_width_reads_the_retail_height(firefox_binary, case):
    _check(firefox_binary, case, "width=500", WIDTH_ONLY)


@pytest.mark.parametrize("case", ORDER)
def test_a_popup_with_only_a_height_reads_the_retail_width(firefox_binary, case):
    _check(firefox_binary, case, "height=400", HEIGHT_ONLY)


@pytest.mark.parametrize("case", ORDER)
def test_a_small_popup_reads_its_size_at_every_scale(firefox_binary, case):
    _check(firefox_binary, case, "width=300,height=200", SMALL)


@pytest.mark.parametrize("case", ORDER)
def test_a_medium_popup_reads_the_retail_size_at_every_scale(firefox_binary, case):
    _check(firefox_binary, case, "width=800,height=600", MEDIUM)


@pytest.mark.parametrize("case", ORDER)
def test_a_popup_with_a_position_and_no_size_opens_normal_at_the_stored_size_where_asked(firefox_binary, case):
    _check_placed(firefox_binary, case, "left=100,top=100", NEAR)


@pytest.mark.parametrize("case", ORDER)
def test_a_popup_with_a_position_far_off_screen_opens_normal_at_the_right_edge(firefox_binary, case):
    _check_placed(firefox_binary, case, "left=5000,top=5000", FAR)


#: A viewport the user sets, and a popup that names no size under it: Playwright's contract, kept. The viewport is the user's choice, so it pins the popup as it
#: pins the page, where the viewport only declared for the main window leaves the popup to its own window (the tests above).
USER_VIEWPORT = {"width": 1000, "height": 700}


def test_a_popup_with_no_size_reads_the_viewport_the_user_set(firefox_binary):
    case = ORDER[0]
    r = _read_popup(firefox_binary, case, "popup", USER_VIEWPORT)["load"]
    assert r is not None, "%s, viewport %r: nothing was read at load" % (case, USER_VIEWPORT)
    seen = "(inner %rx%r, outer %rx%r, devicePixelRatio %r)" % (r["iw"], r["ih"], r["ow"], r["oh"], r["dpr"])
    assert (r["iw"], r["ih"]) == (USER_VIEWPORT["width"], USER_VIEWPORT["height"]), (
        "%s, new_page(viewport=%r), window.open(url, '', 'popup'): the popup is %rx%r inside, as stock Playwright it reads the viewport %s" % (
            case, USER_VIEWPORT, r["iw"], r["ih"], seen))


@pytest.mark.parametrize("features", [formula.SIZED, "popup"])
@pytest.mark.parametrize("case", sorted(formula.BIG_CASES))
def test_a_popup_of_a_persona_larger_than_any_runner_reads_the_retail_sizes(firefox_binary, case, features):
    """A persona whose screen (2560x1440, scale 1.0 and 1.25) is larger than the screen of every runner: the popup reads what retail reads on such a display.

    No retail capture exists at that size: the expected numbers are the formula of ``tests/_retail_window_formula.py`` (the persona's work area, which the page reads, and the retail border, chrome
    and popup frame of the same scale from ``ci/retail-window-formula.json``). ``popup`` takes its size from the main window, so a main window that is the host's rectangle and not the declared
    one gives a popup of another size."""
    scale = formula.BIG_CASES[case][0]
    frame = formula.load()["scales"][str(scale)]
    reading = _read_popup(firefox_binary, case, features, launch=formula.launch_big)
    avail = reading["avail"]
    window = formula.expected_window(avail, scale, frame["border"], frame["ui"])
    expected = formula.expected_popup(features, window, tuple(frame["popup_frame"]), scale, avail)
    for when in ("first", "load"):
        r = reading[when]
        label = "%s, window.open(url, '', %r), read in the %s" % (case, features, "first inline script" if when == "first" else "load event")
        assert r is not None, "%s: nothing was read" % label
        seen = "(inner %rx%r, outer %rx%r, devicePixelRatio %r, screen %r,%r; work area %r)" % (r["iw"], r["ih"], r["ow"], r["oh"], r["dpr"], r["sx"], r["sy"], avail)
        assert (r["iw"], r["ih"]) == expected["inner"], "%s: the popup is %rx%r inside, retail reads %rx%r %s" % (label, r["iw"], r["ih"], expected["inner"][0], expected["inner"][1], seen)
        assert r["dpr"] == scale, "%s: devicePixelRatio is %r, the case declares %r %s" % (label, r["dpr"], scale, seen)
        assert (r["ow"], r["oh"]) == expected["outer"], "%s: outerWidth x outerHeight is %rx%r, retail reads %rx%r %s" % (label, r["ow"], r["oh"], expected["outer"][0], expected["outer"][1], seen)
        if "screen" in expected:
            assert (r["sx"], r["sy"]) == expected["screen"], "%s: screenX, screenY is %r,%r, retail reads %r,%r %s" % (label, r["sx"], r["sy"], expected["screen"][0], expected["screen"][1], seen)
