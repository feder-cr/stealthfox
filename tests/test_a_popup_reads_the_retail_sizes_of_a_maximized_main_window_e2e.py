"""A popup opened from a maximized main window reads the sizes retail Firefox reads, at every declared scale.

What it fixes: ``window.open(url, '', features)`` from a window the browser has stored as maximized. The size a popup gets depends on the feature string: a
``width`` and a ``height`` give the content size asked for; a popup that names no size (``popup``) or only one of the two takes the rest from the main window (its
content area, less the popup's own frame); the screen and the scale decide the numbers. The expectations are retail Firefox 159 on Windows, measured, with a
maximized main window whose state the browser has stored, per display case: scale 1.0, 1.25 and 1.5 on a 1920x1080 panel and scale 2.0 on a 1600x1200 one (device
pixels), the four cases of ``_window_origin.CASES``.

Each popup reads its own window twice: in its first inline script (the moment a page's first script can look) and at ``load``. Both readings are asserted, one test
function per feature string, each in a fresh browser and page with ONE popup per case:

  * ``width=500,height=400``: inner 500x400 at every scale; outer 516x480, 514x478, 514x478, 513x476; ``visualViewport.height`` 399.5 at 2.0 and 400 elsewhere.
  * ``popup``: inner 1920x968, 1536x752, 1280x609, 800x489; outer 1936x1048, 1550x830, 1295x687, 813x565; ``visualViewport.height`` 968, 752, 608.67, 488.5.
  * ``width=500``: inner 500x856, 500x662, 501x533, 500x428.
  * ``height=400``: inner 1280x400, 1280x401, 1153x400, 720x400.
  * ``width=300,height=200``: 300x200 at every scale.
  * ``width=800,height=600``: 800x600, 800x600, 800x594, 787x476.

A popup that names a position and no size (``left=100,top=100``, ``left=5000,top=5000``) opens normal, not maximized, at the size the main window stored, at the page's
position kept inside the work area (retail Firefox 159 on Windows, measured, the same main window): inner, outer and ``screenX``/``screenY`` are asserted.

  * ``left=100,top=100``: inner 1280x856, 1280x662, 1153x533, 720x428; outer 1296x936, 1294x741, 1168x611, 733x504; screen 100,96, 100,75, 100,61, 67,48.
  * ``left=5000,top=5000``: the same sizes, moved to the right edge, the same top: screen 624,96, 242,75, 112,61, 67,48.

Also read, and named in the failure message but not asserted (no retail value was measured for them): ``visualViewport.width``, and ``screenX``, ``screenY`` for the
feature strings that name no position. ``devicePixelRatio`` is asserted equal to the case's scale.

Why a page reads it: the size of a popup it opened, and the outer size around it, are one line of script; a popup whose sizes are the host window manager's is a
browser that does not run on Windows. Linux and Windows run the same assertions: the declaration, not the host, is what is read.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import pytest
from _fission_frames import Sites
from _window_origin import CASES, DEADLINE_S, launch_case, settled, wait_for

pytestmark = pytest.mark.e2e

#: The four cases in the order of their scale: 1.0, 1.25, 1.5, 2.0 (the keys of ``_window_origin.CASES``, in the order of the numbers below).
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

#: case -> (inner, outer or None, visualViewport.height or None): retail's numbers; None where retail was not measured for the feature string.
Row = Tuple[Tuple[int, int], Optional[Tuple[int, int]], Optional[float]]


def _table(*rows: Row) -> Dict[str, Row]:
    return dict(zip(ORDER, rows))


SIZED = _table(((500, 400), (516, 480), 400), ((500, 400), (514, 478), 400), ((500, 400), (514, 478), 400), ((500, 400), (513, 476), 399.5))
POPUP_ONLY = _table(((1920, 968), (1936, 1048), 968), ((1536, 752), (1550, 830), 752), ((1280, 609), (1295, 687), 608.67), ((800, 489), (813, 565), 488.5))
WIDTH_ONLY = _table(((500, 856), None, None), ((500, 662), None, None), ((501, 533), None, None), ((500, 428), None, None))
HEIGHT_ONLY = _table(((1280, 400), None, None), ((1280, 401), None, None), ((1153, 400), None, None), ((720, 400), None, None))
SMALL = _table(((300, 200), None, None), ((300, 200), None, None), ((300, 200), None, None), ((300, 200), None, None))
MEDIUM = _table(((800, 600), None, None), ((800, 600), None, None), ((800, 594), None, None), ((787, 476), None, None))


def _read_popup(firefox_binary: str, case: str, features: str, viewport: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """One popup of ``features`` from a real click on a fresh page, read in its first script and at load (the load reading after two equal looks).

    ``viewport`` is the one the user gives ``new_page``; without it the page takes the viewport the core declares for the main window."""
    with Sites() as sites:
        sites.route("A", "/page", TOP)
        sites.route("A", "/popup", POPUP)
        with launch_case(firefox_binary, case) as browser:
            page = browser.new_page(viewport=viewport) if viewport else browser.new_page()
            page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
            page.evaluate("([url, features]) => { window.__popupUrl = url; window.__popupFeatures = features; }", [sites.url("A", "/popup"), features])
            with page.expect_popup(timeout=30000) as opened:
                page.mouse.click(*OPEN)         # the client's own click: a trusted event, so window.open is allowed
            popup = opened.value
            try:
                popup.wait_for_load_state("load", timeout=30000)
                wait_for(popup, lambda: popup.evaluate(READ)["load"] is not None, DEADLINE_S)
                return settled(popup, lambda: popup.evaluate(READ))
            finally:
                popup.close()


#: case -> (inner, outer, screen): retail's numbers for a popup that names a position and no size, with the screen position the page's left and top give.
Placed = Tuple[Tuple[int, int], Tuple[int, int], Tuple[int, int]]


def _placed(*rows: Placed) -> Dict[str, Placed]:
    return dict(zip(ORDER, rows))


NEAR = _placed(((1280, 856), (1296, 936), (100, 96)), ((1280, 662), (1294, 741), (100, 75)), ((1153, 533), (1168, 611), (100, 61)), ((720, 428), (733, 504), (67, 48)))
FAR = _placed(((1280, 856), (1296, 936), (624, 96)), ((1280, 662), (1294, 741), (242, 75)), ((1153, 533), (1168, 611), (112, 61)), ((720, 428), (733, 504), (67, 48)))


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
