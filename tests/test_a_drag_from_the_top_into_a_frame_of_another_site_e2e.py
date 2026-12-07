"""A real drag from the top document ends as it does on stock Firefox with stock Playwright, in a frame of another site and in the top document.

The drag-and-drop points cross the process boundary as whole numbers: the parent sends the drop point to the frame's process, and the end point of the drag
to the source's. If either one is off by the offset between the window's real chrome and its declared chrome, the frame's element under the cursor is not the
element that gets the drop, and ``dragend`` carries a point that is not the last one the drag reported.

THE VERDICT IS "THE SAME AS STOCK" (``_stock_twin``): Playwright's own Firefox, driven by the stock Playwright client, does the same drag first, on the same local pages, at the same
window size and scale, and ours must read what stock reads. What the page reads is the relation, and no number of ours is its expected value.

What it does, per display case (the four of the window tests), on each browser, with the client's own mouse (``page.mouse.move``, ``down``, ``move`` in steps, ``up``), twice: a page of the top
site holds a draggable box at its top left, a drop box in the top document (120x120 at (20, 200)) and, lower right, a frame of another site, 400x300 at (200, 100). The frame holds two boxes,
120x120, at (40, 60) (``target``) and (220, 60) (``other``). The mouse goes down on the dragged box and moves in twelve steps to the centre of ``target`` (300, 220 in the top document), and then,
on a fresh load of the page, to the centre of the drop box of the top document (80, 260). Both pages record every drag event they hear (``_drag_record``): for ``dragstart`` and ``drag``
at the source, ``dragenter``, ``dragover``, ``dragleave`` and ``drop`` where the drag goes, and ``dragend`` at the source, the type, the target's id, the id of the element under the cursor, the
client and screen points, ``buttons``, ``mozInputSource``, ``dataTransfer.types``, ``effectAllowed``, ``dropEffect``, ``mozUserCancelled``, whether ``mozSourceNode`` is null and ``isTrusted``;
the ``dragend`` point; and ``dragend``'s client point less the last ``drag``'s.

THE TWIN RULE (``_drag_record.DECLARED``): stock's frame is in-process (stock Playwright's Firefox sets ``fission.webContentIsolationStrategy=0``) and its drag is Juggler's synthetic one, so
the buttons, ``drag`` at the source (count and presence), the ``dragend`` point less the last ``drag`` and, in the frame, ``effectAllowed``, ``dropEffect`` and ``mozSourceNode`` are in the record
and NOT compared with stock; so are, for the drop in the frame only, the top document's ``dragleave`` into the frame (stock's top hears one at the body when the cursor enters the subdocument;
retail with the frame out of process has none) and the ``dropEffect`` of the top ``dragend`` (the frame's drop result, which crosses processes). The report of the test lists what differs there
(``recorded_differences``), and the retail capture (the round ``drag`` of the core's window-geometry workflow) decides them. Routing and targets, client points, ``rel``, types, trusted, the input
source, and the effects of the top document (``dragend``'s too, in the drop in the top document) are compared.

Ours equals stock in every compared field, within one CSS pixel in a client point, and through the relation of the screen point to the client point (stock's window
stands where it stands and ours where it declares, so the screen numbers themselves are in the record and not in the verdict; ``_drag_record`` says why, field by field). The record also has
the scales of each browser (page and chrome ``devicePixelRatio``, and the real scale of the screen from chrome scope), printed when it differs.

The engine that answers these values is not released yet: with the real chrome offset in the points the drop target or ``dragend`` is off, so this test is RED on the engine of the pin
where they differ, on purpose. It enters the suite with the engine release.
"""
from __future__ import annotations

from typing import Any, Dict, Tuple

import pytest
from _drag_record import RECORDER_JS, read_events, read_record, recorded, verdict
from _fission_frames import Sites, wait_frame
from _stock_twin import Chrome, run_twin
from _window_origin import CASES, DEADLINE_S, wait_for

pytestmark = pytest.mark.e2e

#: The box that is dragged: 80x50 at (20, 20) of the top document; the mouse goes down at its centre.
SOURCE = (60, 45)
#: The frame: 400x300 at (200, 100). The centre of ``target`` in the frame is (100, 120), so (300, 220) in the top document.
FRAME_AT = (200, 100)
TARGET_IN_FRAME = (100, 120)
#: The drop box of the top document: 120x120 at (20, 200); its centre.
TOP_DROP = (80, 260)
STEPS = 12
#: The two drops, in this order: the one the engine's fission path serves and the one that must keep working. kind -> where the mouse goes up.
DROPS: Dict[str, Tuple[int, int]] = {"frame": (FRAME_AT[0] + TARGET_IN_FRAME[0], FRAME_AT[1] + TARGET_IN_FRAME[1]), "top": TOP_DROP}

TOP = """<!doctype html><meta charset=utf-8><title>drag</title>
<style>html,body{margin:0;padding:0;height:100%%}
#src{position:absolute;left:20px;top:20px;width:80px;height:50px;background:#9bd}
#top_target{position:absolute;left:20px;top:200px;width:120px;height:120px;background:#bd9}
#f{position:absolute;left:200px;top:100px;width:400px;height:300px;border:0}</style>
<body><div id=src draggable=true>drag</div><div id=top_target>drop</div><iframe id=f src="%s"></iframe><script>
document.getElementById('src').addEventListener('dragstart', e => {
  e.dataTransfer.setData('text/plain', 'x');
  e.dataTransfer.effectAllowed = 'copy';
});
document.getElementById('top_target').addEventListener('dragover', e => e.preventDefault());
document.getElementById('top_target').addEventListener('drop', e => e.preventDefault());
</script><script>""" + RECORDER_JS + """</script>"""

FRAME = """<!doctype html><meta charset=utf-8><title>drop</title>
<style>html,body{margin:0;padding:0;height:100%}
.box{position:absolute;top:60px;width:120px;height:120px}
#target{left:40px;background:#bd9}#other{left:220px;background:#db9}</style>
<body><div id=target class=box>target</div><div id=other class=box>other</div><script>
document.addEventListener('dragover', e => e.preventDefault(), true);
document.addEventListener('drop', e => e.preventDefault(), true);
</script><script>""" + RECORDER_JS + """</script>"""


def _drag(page, to: Tuple[int, int]) -> None:
    page.mouse.move(*SOURCE)
    page.mouse.down()
    page.mouse.move(to[0], to[1], steps=STEPS)
    page.mouse.up()


def _heard(document, kind: str) -> bool:
    return any(e["type"] == kind for e in read_events(document))


def _one_drop(sites, page, kind: str) -> Dict[str, Any]:
    """A fresh load of the page, one drag that ends at ``kind``'s point, and the record of what both documents heard."""
    page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
    frame = wait_frame(page, sites.origin["B"], "/drop", seconds=DEADLINE_S)
    wait_for(page, lambda: frame.evaluate("() => document.readyState") == "complete")
    origin = page.evaluate("() => { const r = document.getElementById('f').getBoundingClientRect(); return [r.left, r.top]; }")
    assert tuple(origin) == FRAME_AT, "the frame is at %r in the top document, the test placed it at %r" % (origin, FRAME_AT)

    _drag(page, DROPS[kind])

    wait_for(page, lambda: _heard(page, "dragend") or not _heard(page, "dragstart"), 10)
    receiver = frame if kind == "frame" else page
    wait_for(page, lambda: _heard(receiver, "drop"), 5)       # stock may drop nothing: then the wait ends and the record says so
    return read_record(page, frame)


def _steps(sites, page, chrome: Chrome) -> Dict[str, Any]:
    """What one browser does and what the page reads of it. {"scales": ..., "measured": {"frame": record, "top": record}}."""
    page.goto(sites.url("A", "/page"), wait_until="load", timeout=30000)
    scales = chrome.scales()
    return {"scales": scales, "measured": {kind: _one_drop(sites, page, kind) for kind in DROPS}}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_drag_from_the_top_into_a_frame_of_another_site_ends_as_on_stock(firefox_binary, monkeypatch, case, record_property):
    monkeypatch.setenv("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS", "1")      # the chrome-scope reads of the record
    with Sites() as sites:
        sites.route("A", "/page", lambda handler: TOP % sites.url("B", "/drop"))
        sites.route("B", "/drop", FRAME)
        stock, ours = run_twin(case, firefox_binary, lambda page, chrome: _steps(sites, page, chrome))
    for kind in DROPS:
        record_property("recorded_differences_%s" % kind, "\n".join(recorded(stock["measured"][kind], ours["measured"][kind], kind, "%s drop" % kind)))
        message = verdict(case, kind, stock["measured"][kind], ours["measured"][kind])
        assert not message, message
