"""A real drag from the top document into a frame of another site ends as it does on stock Firefox with stock Playwright.

The drag-and-drop points cross the process boundary as whole numbers: the parent sends the drop point to the frame's process, and the end point of the drag
to the source's. If either one is off by the offset between the window's real chrome and its declared chrome, the frame's element under the cursor is not the
element that gets the drop, and ``dragend`` carries a point that is not the last one the drag reported.

THE VERDICT IS "THE SAME AS STOCK" (``_stock_twin``): Playwright's own Firefox, driven by the stock Playwright client, does the same drag first, on the same local pages, at the same
window size and scale, and ours must read what stock reads. What the page reads is the relation, and no number of ours is its expected value.

What it does, per display case (the four of the window tests), on each browser, with the client's own mouse (``page.mouse.move``, ``down``, ``move`` in steps, ``up``): a page of the top
site holds a draggable box at its top left and, lower right, a frame of another site, 400x300 at (200, 100). The frame holds two boxes, 120x120, at (40, 60) (``target``) and (220, 60)
(``other``). The mouse goes down on the box, moves in twelve steps to the centre of ``target`` (300, 220 in the top document) and goes up. The record, from the page's own events:

  * ``dragstarts``: how many ``dragstart`` the top document heard;
  * ``drops``: how many ``drop`` events the frame heard, the id of the element each was dispatched at, the id of ``document.elementFromPoint`` at the event's ``clientX/Y`` (the element
    under the cursor), and the client point it carries;
  * ``dragover``: whether the frame heard any (a count of them depends on the speed of the machine, so it is a yes or no in the verdict, and the count is in the record);
  * ``end_minus_last``: ``dragend``'s ``clientX/Y`` less the last ``drag`` event's, in the top document (a drag whose end point is moved by the offset reads a ``dragend`` that is not where
    the drag was last seen: stock's difference is whatever it is, and ours is the same, exactly).

Ours equals stock in the dragstart count, the drop count and the element each drop reaches and the one under the cursor, within one CSS pixel in the client point of the drop, exactly in
``end_minus_last``. The record also has the scales of each browser (page and chrome ``devicePixelRatio``, and the real scale of the screen from chrome scope), printed when it differs.

The engine that answers these values is not released yet: with the real chrome offset in the points the drop target or ``dragend`` is off, so this test is RED on the engine of the pin
where they differ, on purpose. It enters the suite with the engine release.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from _fission_frames import Sites, wait_frame
from _stock_twin import Chrome, both, differences, run_twin
from _window_origin import CASES, DEADLINE_S, wait_for

pytestmark = pytest.mark.e2e

#: The box that is dragged: 80x50 at (20, 20) of the top document; the mouse goes down at its centre.
SOURCE = (60, 45)
#: The frame: 400x300 at (200, 100). The centre of ``target`` in the frame is (100, 120), so (300, 220) in the top document.
FRAME_AT = (200, 100)
TARGET_IN_FRAME = (100, 120)
STEPS = 12

TOP = """<!doctype html><meta charset=utf-8><title>drag</title>
<style>html,body{margin:0;padding:0;height:100%%}
#src{position:absolute;left:20px;top:20px;width:80px;height:50px;background:#9bd}
#f{position:absolute;left:200px;top:100px;width:400px;height:300px;border:0}</style>
<body><div id=src draggable=true>drag</div><iframe id=f src="%s"></iframe><script>
window.__drag = {starts: 0, drags: [], end: null};
const point = e => ({cx: e.clientX, cy: e.clientY, sx: e.screenX, sy: e.screenY});
document.getElementById('src').addEventListener('dragstart', e => {
  window.__drag.starts++;
  e.dataTransfer.setData('text/plain', 'x');
  e.dataTransfer.effectAllowed = 'copy';
});
document.addEventListener('drag', e => { window.__drag.drags.push(point(e)); }, true);
document.addEventListener('dragend', e => { window.__drag.end = point(e); }, true);
</script>"""

FRAME = """<!doctype html><meta charset=utf-8><title>drop</title>
<style>html,body{margin:0;padding:0;height:100%}
.box{position:absolute;top:60px;width:120px;height:120px}
#target{left:40px;background:#bd9}#other{left:220px;background:#db9}</style>
<body><div id=target class=box>target</div><div id=other class=box>other</div><script>
window.__drop = {drops: [], overs: 0};
document.addEventListener('dragover', e => { e.preventDefault(); window.__drop.overs++; }, true);
document.addEventListener('drop', e => {
  e.preventDefault();
  const under = document.elementFromPoint(e.clientX, e.clientY);
  window.__drop.drops.push({at: e.target.id, under: under && under.id, cx: e.clientX, cy: e.clientY});
}, true);
</script>"""


def _drag(page) -> None:
    page.mouse.move(*SOURCE)
    page.mouse.down()
    page.mouse.move(FRAME_AT[0] + TARGET_IN_FRAME[0], FRAME_AT[1] + TARGET_IN_FRAME[1], steps=STEPS)
    page.mouse.up()


def _steps(sites, page, chrome: Chrome) -> Dict[str, Any]:
    """What one browser does and what the page reads of it. {"scales": ..., "measured": {...}}."""
    page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
    frame = wait_frame(page, sites.origin["B"], "/drop", seconds=DEADLINE_S)
    wait_for(page, lambda: frame.evaluate("() => document.readyState") == "complete")
    origin = page.evaluate("() => { const r = document.getElementById('f').getBoundingClientRect(); return [r.left, r.top]; }")
    assert tuple(origin) == FRAME_AT, "the frame is at %r in the top document, the test placed it at %r" % (origin, FRAME_AT)
    scales = chrome.scales(page)

    _drag(page)

    wait_for(page, lambda: page.evaluate("() => window.__drag.end") is not None or page.evaluate("() => window.__drag.starts") == 0, 10)
    wait_for(page, lambda: len(frame.evaluate("() => window.__drop.drops")) >= 1, 5)       # stock may drop nothing: then the wait ends and the record says so
    drag: Dict[str, Any] = page.evaluate("() => window.__drag")
    drops: List[Dict[str, Any]] = frame.evaluate("() => window.__drop.drops")
    overs = frame.evaluate("() => window.__drop.overs")
    last = drag["drags"][-1] if drag["drags"] else None
    end = drag["end"]
    return {"scales": scales,
            "measured": {"dragstarts": drag["starts"], "drops": len(drops), "drop_at": [d["at"] for d in drops], "drop_under": [d["under"] for d in drops],
                         "drop_client": [[d["cx"], d["cy"]] for d in drops], "dragover": overs > 0, "dragovers": overs,
                         "end_minus_last": [end["cx"] - last["cx"], end["cy"] - last["cy"]] if (end and last) else None, "drag_events": len(drag["drags"])}}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_drag_from_the_top_into_a_frame_of_another_site_ends_as_on_stock(firefox_binary, monkeypatch, case):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads of the record
    with Sites() as sites:
        sites.route("A", "/page", lambda handler: TOP % sites.url("B", "/drop"))
        sites.route("B", "/drop", FRAME)
        stock, ours = run_twin(case, firefox_binary, lambda page, chrome: _steps(sites, page, chrome))
    # the count of dragovers and of drag events depends on the machine's speed: they are in the record, not in the verdict
    left_out = ("dragovers", "drag_events")
    stock_m = {k: v for k, v in stock["measured"].items() if k not in left_out}
    ours_m = {k: v for k, v in ours["measured"].items() if k not in left_out}
    # the point of a drop is a device pixel, rounded to CSS: one CSS pixel; everything else exactly
    differing = differences(stock_m, ours_m, {"drop_client": 1.0}, "measured")
    assert not differing, (
        "%s: the drag of ours does not end as stock's does (dragend less the last drag event, the drop target, the drop count):\n  %s%s"
        % (case, "\n  ".join(differing), both(case, stock, ours)))
