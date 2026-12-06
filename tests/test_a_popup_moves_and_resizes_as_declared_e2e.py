"""A popup of the maximized window moves, resizes and clamps in the DECLARED window, not in the host's.

The page's ``moveBy``, ``moveTo``, ``resizeBy`` and ``resizeTo`` read the declared position and size of the window, add what the page asked, and send the
absolute result to the parent, which applies it to the real window. A popup whose declared position or frame is not its real one (on Linux the window manager
puts the popup where it likes, and its frame is the host's) must still answer these calls as the retail window does. Three things, per display case (the four of
the window tests), each in a popup of its own opened by a real click, ``window.open(url, '_blank', 'width=500,height=400')``:

  1. ``resizeBy(0, 0)``: ``innerWidth``, ``innerHeight``, ``outerWidth`` and ``outerHeight`` are what RETAIL read, before and after the same call, in a popup of a profile whose store holds the main window
     (``MOMENTS``, below: the stored state, the formula of ``scripts/retail_popup_formula.py`` with the stored spec). At a real 150% that popup is 500 inside and 515 outside and the call takes it to 501 (the device
     rounding of the real window, which the call sends back to it). If the parent converted the declared outer size into the real one with the wrong frame, the real inner size would move by the difference of the
     two frames. The page is watched for 1.5 s after the call, so a change that arrives late is seen. The first popup of a NEW profile (no main-window entry in the store yet) is a device pixel narrower
     (inner 499, outer 514): that is the state of a profile nothing has changed, not of a user's, and no test expects it.
  2. ``moveBy(10, 10)``: ``screenX`` and ``screenY`` grow by exactly 10 CSS pixels, from the position the popup read before. If the parent took the real position of
     the window as the base, the declared and the real positions would differ by what the host's window manager decided, and the popup would jump.
  3. ``moveBy(10, 10)`` and then ``moveTo(99999, 0)``, the sequence the retail capture ran: ``screenX`` and ``screenY`` after each call are the numbers RETAIL read in the stored state
     (``MOVE_TO``, below, with the capture and the derivation). The clamp is the page's (``nsGlobalWindowOuter::CheckSecurityLeftAndTop``: it keeps the window inside
     the available rectangle of the screen the page reads, with the outer width in CSS pixels that Mozilla rounds by its edges), so the page can learn the real
     frame of the window from where the popup stops if the clamp reads any of it from the host.

Why a page reads it: a script that moves a window by ten and sees it move by another number, or that throws a window to the far right and reads where it stops,
is reading the host's window manager and its frame.

The engine that answers these values is not released yet: on the engine of the pin the clamp and the moves are the host's where the declared and the real window
differ, so this test is RED there, on purpose. It enters the suite with the engine release.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest
from _fission_frames import Sites
from _window_origin import CASES, DEADLINE_S, launch_case, observe, settled, wait_for

pytestmark = pytest.mark.e2e

#: What RETAIL read: the file ``scripts/extract_retail_popup_move_resize.py`` writes from the ``popup-move-to`` capture (retail Firefox 159.0 on Windows, four launches per display case; the file carries the run id, the RetailCaptures commit, the browser's build id and
#: installer sha256, the sha256 of ``firefox.exe`` and ``xul.dll`` and of each raw.json, verified against the capture's meta.json). Every phase expects what a popup reads in the STORED state: a real user's profile
#: holds the main window's entry in its store (any maximize, resize or activation after the chrome loads writes it, AppWindow.cpp :2549, :2561, :2625, :2771) and Mozilla's ``LoadPersistentWindowState``
#: (AppWindow.cpp:2322-2350) gives a popup that stored spec. The extractor refuses to write the file unless the formula with the stored spec reproduces every popup captured with the entry in the store, so the
#: first popup of this test is expected like the others. The numbers are the capture's, never typed or computed here.
_RETAIL = json.loads((Path(__file__).resolve().parent.parent / "ci" / "retail-popup-move-resize.json").read_text(encoding="utf-8"))
#: Phase 1 (``initial``, ``resized``).
MOMENTS = {case: phases["resize_by_zero"] for case, phases in _RETAIL["cases"].items()}
#: Phase 3 (``moved``, ``moved_to``).
MOVE_TO = {case: phases["move_to_far_right"] for case, phases in _RETAIL["cases"].items()}
#:
#: Why ``moveTo(99999, 0)`` stops at 1022 at scale 1.25: Mozilla's ``CheckSecurityLeftAndTop`` (dom/base/nsGlobalWindowOuter.cpp) clamps
#: ``x_css = availLeft + availWidth - W``, where ``W`` is the outer width ROUNDED BY ITS EDGES, ``CSSIntRect::Round(deviceRect / scale).width``
#: (gfx/2d/BaseRect.h: ``W = round(x_dev / s + w_dev / s) - round(x_dev / s)``), not the ``outerWidth`` the page reads. At 1.25 the window is at x_dev 16 and
#: w_dev 643: ``W = round(12.8 + 514.4) - round(12.8) = 527 - 13 = 514``, so ``x_css = 1536 - 514 = 1022`` (availLeft + availWidth is 1920 / 1.25 = 1536).
#: The parent then moves to ``devPos = RoundedToInt(1022 * 1.25) = 1278`` (1277.5 rounds up), and the page reads back ``screenX = RoundedToInt(1278 / 1.25) =
#: round(1022.4) = 1022``. The stop is a result of the clamp, the device rounding and the read-back, so it is the capture's number and not a formula of the page.


def _retail(case: str) -> Tuple[Tuple[int, int], Tuple[int, int], int]:
    """(moved (screenX, screenY), moved_to (screenX, screenY), outerWidth) of retail in phase 3, in the stored state."""
    m = MOVE_TO[case]
    return tuple(m["moved"]["screen"]), tuple(m["moved_to"]["screen"]), m["moved_to"]["outer"][0]


#: The button that opens the popup: ``position:fixed`` at (20, 20), 160x40 CSS pixels; its centre is the point of the real click.
OPEN = (100, 40)
FEATURES = "width=500,height=400"
#: How long the window is watched after a call that must change nothing, in seconds.
WATCH_S = 1.5

TOP = """<!doctype html><meta charset=utf-8><title>popup</title>
<style>html,body{margin:0;padding:0;height:100%}
#open{position:fixed;left:20px;top:20px;width:160px;height:40px;margin:0}</style>
<body><button id=open>popup</button><script>
document.getElementById('open').addEventListener('click', () => { window.open(window.__popupUrl, '_blank', window.__popupFeatures); });
</script>"""

POPUP = "<!doctype html><meta charset=utf-8><title>popup</title><body style=margin:0>x"

READ = """() => ({iw: innerWidth, ih: innerHeight, ow: outerWidth, oh: outerHeight, sx: screenX, sy: screenY,
                 availL: screen.availLeft, availW: screen.availWidth})"""
SIZE = "() => [innerWidth, innerHeight, outerWidth, outerHeight]"
POSITION = "() => [screenX, screenY]"


def _open(page, sites) -> Any:
    """``window.open`` from a real click on the page's button; the popup, loaded."""
    page.evaluate("([url, features]) => { window.__popupUrl = url; window.__popupFeatures = features; }", [sites.url("A", "/popup"), FEATURES])
    with page.expect_popup(timeout=30000) as opened:
        page.mouse.click(*OPEN)         # the client's own click: a trusted event, so window.open is allowed
    popup = opened.value
    popup.wait_for_load_state("load", timeout=30000)
    return popup


def _settled_popup(popup) -> Dict[str, Any]:
    """The popup once it is the size it was asked and two looks in a row agree."""
    return settled(popup, lambda: popup.evaluate(READ))


def _phase_resize_by_zero(page, sites, case: str) -> None:
    popup = _open(page, sites)
    try:
        before = _settled_popup(popup)
        opened = tuple(MOMENTS[case]["initial"]["inner"])
        assert (before["iw"], before["ih"]) == opened, "%s: the popup is %rx%r inside before the call, retail reads %rx%r (it was asked 500x400) (%r)" % (
            case, before["iw"], before["ih"], opened[0], opened[1], before)
        popup.evaluate("() => { window.resizeBy(0, 0); }")
        after = observe(popup, lambda: tuple(popup.evaluate(SIZE)), WATCH_S)
        was = (before["iw"], before["ih"], before["ow"], before["oh"])
        resized = MOMENTS[case]["resized"]
        expected = (*resized["inner"], *resized["outer"])
        assert after == [expected], (
            "%s: after resizeBy(0, 0) the page read (innerWidth, innerHeight, outerWidth, outerHeight) %r; retail reads %r (the window was %r before the call)" % (
                case, after, expected, was))
    finally:
        popup.close()


def _phase_move_by(page, sites, case: str) -> None:
    popup = _open(page, sites)
    try:
        before = _settled_popup(popup)
        popup.evaluate("() => { window.moveBy(10, 10); }")
        expected: Tuple[int, int] = (before["sx"] + 10, before["sy"] + 10)
        wait_for(popup, lambda: tuple(popup.evaluate(POSITION)) == expected, DEADLINE_S)
        after = settled(popup, lambda: tuple(popup.evaluate(POSITION)))
        assert tuple(after) == expected, (
            "%s: moveBy(10, 10) from (screenX, screenY) = (%r, %r) leaves it at %r, it must be exactly %r" % (case, before["sx"], before["sy"], tuple(after), expected))
    finally:
        popup.close()


def _phase_move_to_the_far_right(page, sites, case: str) -> None:
    """The retail capture's sequence: the popup, ``moveBy(10, 10)``, ``moveTo(99999, 0)``; where the popup is after each call is what retail read."""
    moved, moved_to, outer_width = _retail(case)
    popup = _open(page, sites)
    try:
        before = _settled_popup(popup)
        popup.evaluate("() => { window.moveBy(10, 10); }")
        wait_for(popup, lambda: tuple(popup.evaluate(POSITION)) == moved, DEADLINE_S)
        after_by = _settled_popup(popup)
        assert (after_by["sx"], after_by["sy"]) == moved, (
            "%s: after moveBy(10, 10) the popup is at (screenX, screenY) = (%r, %r); retail read %r (the popup was %r before the call)"
            % (case, after_by["sx"], after_by["sy"], moved, before))
        popup.evaluate("() => { window.moveTo(99999, 0); }")
        wait_for(popup, lambda: tuple(popup.evaluate(POSITION)) == moved_to, DEADLINE_S)
        after = _settled_popup(popup)
        assert (after["sx"], after["sy"]) == moved_to, (
            "%s: after moveTo(99999, 0) the popup is at (screenX, screenY) = (%r, %r); retail read %r (availLeft %r, availWidth %r, outerWidth %r; "
            "the popup was at %r after moveBy)" % (case, after["sx"], after["sy"], moved_to, after["availL"], after["availW"], after["ow"], (after_by["sx"], after_by["sy"])))
        assert after["ow"] == outer_width, "%s: outerWidth is %r after the moves; retail read %r" % (case, after["ow"], outer_width)
    finally:
        popup.close()


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_popup_moves_and_resizes_as_declared(firefox_binary, case):
    with Sites() as sites:
        sites.route("A", "/page", TOP)
        sites.route("A", "/popup", POPUP)
        with launch_case(firefox_binary, case) as browser:
            page = browser.new_page()
            page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
            _phase_resize_by_zero(page, sites, case)
            _phase_move_by(page, sites, case)
            _phase_move_to_the_far_right(page, sites, case)
