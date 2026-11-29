"""The drag twin records every drag event the page reads, for a drop in a frame of another site and for a drop in the top document, and a difference in any field is red. No browser: fake pages.

The twin (``tests/test_a_drag_from_the_top_into_a_frame_of_another_site_e2e.py``) used to keep a few numbers of the drag (the count of ``dragstart``, the drop target and the client point of the drop,
the end point less the last drag point) and judged nothing else, and only for a drop in a frame. A drag whose ``dragenter`` went to the wrong element, whose ``dataTransfer`` came out empty, whose
``dropEffect`` was ``none`` or whose events were not trusted read as the same as stock's. Now (``tests/_drag_record.py``) both pages keep every event, and the verdict compares ours with stock's
field by field, for the drop in the frame and for the drop in the top document.

Known-bad input: the module of the record does not exist in the old files (every test below fails at its import), and the old record had no ``dragenter``, ``dragleave``, ``dataTransfer`` or
``isTrusted`` of any event, so a record whose one field is changed read as the same. Green: the whole record of each drop kind with every field of every event, two equal records, a window that stands
somewhere else (the screen points all shifted: the same page reads), the count of ``dragover`` not in the verdict, and a message that prints both records whole.

The twin rule (``_drag_record.DECLARED``): stock's frame is in-process and its drag is Juggler's synthetic one, so the buttons, ``drag`` at the source (count and presence), the dragend point less the
last drag and, in the frame, ``effectAllowed``, ``dropEffect`` and ``mozSourceNode`` are recorded and not compared; for the drop in the frame only, so are the top's ``dragleave`` into the frame (stock's top
hears one, retail's and ours do not) and the ``dropEffect`` of the top ``dragend``; a difference there is green and in ``recorded``; the same ``dragend`` effect difference in the drop in the top
document is red; a difference in any other field is red; the list names only fields the record has; and a drag that does not reach the frame is red through the fields that are shared. Known-bad input:
the old comparison, where all of them were red.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

import _drag_record as rec
from _stock_twin import IN_PROCESS_FRAME, REASONS, SYNTHETIC_DRAG, stale_entries
import test_a_drag_from_the_top_into_a_frame_of_another_site_e2e as twin

pytestmark = pytest.mark.unit

CASE = "1920x1080-dpr1.5"
#: Where the top document stands on the screen (screen minus client) in the fake browsers.
WINDOW = (7, 85)


def _event(kind: str, at: str, cx: float, cy: float, *, origin: Tuple[float, float] = WINDOW, under: Optional[str] = None, **override: Any) -> Dict[str, Any]:
    """A raw event as the page's recorder keeps it, in a document that stands at ``origin`` on the screen."""
    raw: Dict[str, Any] = {
        "type": kind, "at": at, "under": under if under is not None else at, "cx": cx, "cy": cy, "sx": cx + origin[0], "sy": cy + origin[1], "buttons": 1, "input": 1,
        "types": ["text/plain"], "allowed": "copy", "effect": "copy", "cancelled": False, "source_null": False, "trusted": True,
    }
    raw.update(override)
    return raw


def _walk(drop_kind: str, window: Tuple[float, float] = WINDOW, dragovers: int = 3, drags: int = 5, leave_into_frame: bool = True,
          end_effect: str = "copy") -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(the top document's events, the frame's) of one drag that ends in the frame (``frame``) or in the top document (``top``). ``leave_into_frame``: the top hears a ``dragleave`` at the body
    with the frame under the cursor (stock's, in a drop in the frame); ``end_effect``: the ``dropEffect`` of the top ``dragend``."""
    top = [_event("dragstart", "src", 60, 45, origin=window, types=["text/plain"], effect="none")]
    top += [_event("drag", "src", 90, 82, origin=window) for _ in range(drags)]
    top.append(_event("dragenter", "src", 70, 50, origin=window))
    top += [_event("dragover", "src", 70, 50, origin=window) for _ in range(dragovers)]
    top.append(_event("dragleave", "src", 90, 90, origin=window))
    frame: List[Dict[str, Any]] = []
    if drop_kind == "frame":
        fo = (window[0] + 200, window[1] + 100)
        frame.append(_event("dragenter", "body", 5, 80, origin=fo))
        frame += [_event("dragover", "target", 100, 120, origin=fo) for _ in range(dragovers)]
        frame.append(_event("dragleave", "body", 40, 100, origin=fo))
        frame.append(_event("drop", "target", 100, 120, origin=fo))
        if leave_into_frame:
            top.append(_event("dragleave", "body", 300, 220, origin=window, under="f"))
        top.append(_event("dragend", "src", 300, 220, origin=window, effect=end_effect))
    else:
        top.append(_event("dragenter", "top_target", 80, 260, origin=window))
        top += [_event("dragover", "top_target", 80, 260, origin=window) for _ in range(dragovers)]
        top.append(_event("drop", "top_target", 80, 260, origin=window))
        top.append(_event("dragend", "src", 80, 260, origin=window, effect=end_effect))
    return top, frame


def _record(drop_kind: str, **kwargs: Any) -> Dict[str, Any]:
    return rec.record(*_walk(drop_kind, **kwargs))


def _red(stock: Dict[str, Any], ours: Dict[str, Any], kind: str) -> List[str]:
    return rec.compare(stock, ours, kind)


KINDS = ("frame", "top")


class FakePage:
    """What the twin reads of a page or a frame: ``evaluate`` of the one read expression answers the events."""

    def __init__(self, events: List[Dict[str, Any]]) -> None:
        self.events, self.asked = events, []

    def evaluate(self, expression: str) -> Any:
        self.asked.append(expression)
        assert expression == rec.READ_JS, "a read the fake does not know: %r" % expression
        return copy.deepcopy(self.events)


# ---- the record has every field of every event, for both drops ----------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_the_record_carries_every_field_of_every_event_a_drop_leaves(kind):
    top, frame = _walk(kind)
    record = rec.record(top, frame)
    for document, events in (("top", top), ("frame", frame)):
        once = [e for e in events if e["type"] not in rec.REPEATED]
        assert [e["type"] for e in record[document]["once"]] == [e["type"] for e in once], (document, record[document]["once"])
        for got, raw in zip(record[document]["once"], once):
            for field in rec.FIELDS:
                assert got[field] == raw[field], "%s %s: the record has %r of %s, the page said %r" % (document, raw["type"], got.get(field), field, raw[field])
            assert got["rel"] is not None
        for repeated in rec.REPEATED:
            of_kind = [e for e in events if e["type"] == repeated]
            got = record[document]["repeated"][repeated]
            assert got["count"] == len(of_kind)
            if of_kind:
                for end, raw in (("first", of_kind[0]), ("last", of_kind[-1])):
                    assert all(got[end][f] == raw[f] for f in rec.FIELDS), (document, repeated, end, got[end], raw)


@pytest.mark.parametrize("kind", KINDS)
def test_the_record_has_the_events_of_each_drop_where_the_page_hears_them(kind):
    record = _record(kind)
    types = lambda document: [e["type"] for e in record[document]["once"]]
    assert types("top")[0] == "dragstart" and types("top")[-1] == "dragend"
    assert record["top"]["repeated"]["drag"]["count"] == 5, "the count of drag events at the source is in the record, and not judged"
    assert record["end_minus_last"] == ([300 - 90, 220 - 82] if kind == "frame" else [80 - 90, 260 - 82])
    if kind == "frame":
        assert types("frame") == ["dragenter", "dragleave", "drop"] and "drop" not in types("top")
        assert record["frame"]["repeated"]["dragover"]["at"] == ["target"]
    else:
        assert types("frame") == [] and record["frame"]["repeated"]["dragover"] == {"count": 0}
        assert "drop" in types("top") and [e for e in record["top"]["once"] if e["type"] == "drop"][0]["at"] == "top_target"
    end = [e for e in record["top"]["once"] if e["type"] == "dragend"][0]
    assert (end["cx"], end["cy"]) == ((300, 220) if kind == "frame" else (80, 260)), "the dragend point is in the record"


def test_the_screen_point_is_kept_and_related_to_the_first_event_of_the_top_document():
    record = _record("frame")
    drop = record["frame"]["once"][-1]
    assert (drop["sx"], drop["sy"]) == (100 + WINDOW[0] + 200, 120 + WINDOW[1] + 100), "the absolute screen point is in the record"
    assert drop["rel"] == [200, 100], "a frame's event is, on the screen, the frame's place in the top document from the top document's own"
    assert record["top"]["once"][0]["rel"] == [0, 0] and record["screen_origin"] == list(WINDOW)


def test_an_event_without_a_field_is_refused_never_read_as_the_same():
    top, frame = _walk("frame")
    del frame[-1]["trusted"]
    with pytest.raises(ValueError, match="trusted"):
        rec.record(top, frame)


def test_the_twin_reads_both_documents_through_the_one_read():
    top, frame = _walk("frame")
    page, frame_page = FakePage(top), FakePage(frame)
    assert rec.read_record(page, frame_page) == rec.record(top, frame)
    assert page.asked == [rec.READ_JS] and frame_page.asked == [rec.READ_JS]


def test_both_pages_run_the_recorder_and_the_recorder_keeps_every_field_of_every_type():
    for name, html in (("top", twin.TOP), ("frame", twin.FRAME)):
        assert rec.RECORDER_JS.strip() in html, "the %s page does not run the recorder" % name
    for kind in rec.TYPES:
        assert '"%s"' % kind in rec.RECORDER_JS, "the recorder does not listen for %s" % kind
    keys = {"type": "e.type", "at": "name(e.target)", "under": "elementFromPoint", "cx": "e.clientX", "cy": "e.clientY", "sx": "e.screenX", "sy": "e.screenY", "buttons": "e.buttons",
            "input": "e.mozInputSource", "types": "dt.types", "allowed": "dt.effectAllowed", "effect": "dt.dropEffect", "cancelled": "dt.mozUserCancelled",
            "source_null": "dt.mozSourceNode", "trusted": "e.isTrusted"}
    assert sorted(keys) == sorted(rec.FIELDS), "a field of the record has no line in this check"
    for field, read in keys.items():
        assert field + ":" in rec.RECORDER_JS and read in rec.RECORDER_JS, "the recorder does not keep %s from %s" % (field, read)


def test_the_twin_does_both_drops_with_a_place_for_each():
    assert list(twin.DROPS) == ["frame", "top"], "the drop in the frame and the drop in the top document, one after the other, each on a fresh page"
    assert twin.DROPS["top"][0] < twin.FRAME_AT[0], "the top document's drop box is outside the frame"
    assert 'id=top_target' in twin.TOP and 'id=target' in twin.FRAME


# ---- the comparison --------------------------------------------------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_two_equal_records_are_the_same(kind):
    assert _red(_record(kind), _record(kind), kind) == []
    assert rec.verdict(CASE, kind, _record(kind), _record(kind)) == ""


@pytest.mark.parametrize("kind", KINDS)
def test_a_window_that_stands_somewhere_else_reads_the_same(kind):
    assert _red(_record(kind), _record(kind, window=(0, 0)), kind) == [], "stock's window is where it is and ours where it declares: the screen points are not the verdict"
    assert _red(_record(kind), _record(kind, window=(-3, 140)), kind) == []


@pytest.mark.parametrize("kind", KINDS)
def test_the_count_of_dragover_is_in_the_record_and_not_in_the_verdict(kind):
    stock, ours = _record(kind, dragovers=3), _record(kind, dragovers=9)
    assert stock != ours and _red(stock, ours, kind) == []


def _where(kind: str) -> List[Tuple[str, str, str]]:
    """(document, section, which) of each event whose fields the verdict must judge: every once event, and the first and last of each repeated type."""
    record = _record(kind)
    places: List[Tuple[str, str, str]] = []
    for document in ("top", "frame"):
        places += [(document, "once", str(i)) for i in range(len(record[document]["once"]))]
        for repeated in rec.REPEATED:
            if record[document]["repeated"][repeated]["count"]:
                places += [(document, repeated, "first"), (document, repeated, "last")]
    return places


def _at(record: Dict[str, Any], place: Tuple[str, str, str]) -> Dict[str, Any]:
    document, section, which = place
    return record[document]["once"][int(which)] if section == "once" else record[document]["repeated"][section][which]


def _mutate(record: Dict[str, Any], place: Tuple[str, str, str], field: str, value: Any) -> Dict[str, Any]:
    out = copy.deepcopy(record)
    _at(out, place)[field] = value
    return out


#: field -> a value that no stock would read there.
CHANGED = {"type": "dragexit", "at": "other", "under": "other", "buttons": 0, "input": 0, "types": [], "allowed": "none", "effect": "none", "cancelled": True, "source_null": True, "trusted": False}


def _declared(kind: str, place: Tuple[str, str, str], field: str) -> bool:
    """Whether ``field`` of the event at ``place`` of the record of a drop in ``kind`` is one the twin rule leaves out of the comparison with stock (``rec.DECLARED``)."""
    document, section, _ = place
    if field == "buttons" or section == "drag" or (document == "frame" and field in ("allowed", "effect", "source_null")):
        return True
    if kind == "frame" and document == "top" and section == "once":
        event = _at(_record(kind), place)
        if event["type"] == "dragend" and field == "effect":
            return True
        if event["type"] == "dragleave" and event["under"] == "f" and field not in ("type", "under"):      # it is moved only while it is a leave under the frame
            return True
    return False


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", sorted(CHANGED))
def test_a_difference_in_any_compared_field_of_any_event_is_red(kind, field):
    stock = _record(kind)
    seen = 0
    for place in _where(kind):
        value = CHANGED[field] if _at(stock, place)[field] != CHANGED[field] else "changed-" + str(field)
        found = _red(stock, _mutate(stock, place, field, value), kind)
        if _declared(kind, place, field):
            assert found == [], "%s of %r is declared as not compared with stock and it is red: %r" % (field, place, found)
            continue
        seen += 1
        assert found and any(field in f for f in found), "a changed %s of the %s event %r is not red: %r" % (field, kind, place, found)
    assert seen or field == "buttons", "no place of the %s record was judged for %s" % (kind, field)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", sorted(CHANGED))
def test_a_difference_in_a_declared_field_is_green_and_recorded(kind, field):
    stock = _record(kind)
    for place in _where(kind):
        if not _declared(kind, place, field):
            continue
        value = CHANGED[field] if _at(stock, place)[field] != CHANGED[field] else "changed-" + str(field)
        ours = _mutate(stock, place, field, value)
        assert _red(stock, ours, kind) == [], (place, field)
        kept = rec.recorded(stock, ours, kind)
        assert kept and field in kept[0] and "recorded, not compared" in kept[0] and ("in-process frame in stock" in kept[0] or "synthetic drag in stock" in kept[0]), kept


def test_the_declared_list_names_only_what_the_record_has_and_a_reason_each():
    assert rec.DECLARED, "the twin rule is declared"
    stale = stale_entries(rec.DECLARED, rec.comparable(_record("frame"), "frame"), rec.comparable(_record("top"), "top"))
    assert stale == [], "a declared field that no record has is a stale line: %r" % stale
    assert stale_entries({"top.once[].nothing": IN_PROCESS_FRAME, "*.buttons": "no reason"}, _record("frame")) == [
        "top.once[].nothing names no field of the record", "*.buttons has the reason 'no reason', which is not one of %s" % sorted(REASONS)]


def test_the_declared_fields_are_the_ones_the_rule_names_and_the_reason_is_in_the_code_comment():
    assert rec.DECLARED == {"*.buttons": SYNTHETIC_DRAG, "top.repeated.drag.*": SYNTHETIC_DRAG, "end_minus_last*": SYNTHETIC_DRAG, "frame.*.allowed": IN_PROCESS_FRAME,
                            "frame.*.effect": IN_PROCESS_FRAME, "frame.*.source_null": IN_PROCESS_FRAME, "top.into_frame*": IN_PROCESS_FRAME,
                            "top.dragend_effect*": IN_PROCESS_FRAME}
    source = (Path(rec.__file__)).read_text(encoding="utf-8")
    for needle in ("synthetic Juggler drag", "no OLE loop", "in-process", "FilterDropEffect", "window-geometry workflow", "the frame drop only"):
        assert needle in source, "the reason %r is not in the comment of the declared list" % needle


@pytest.mark.parametrize("kind", KINDS)
def test_the_effects_of_the_top_document_are_compared_and_the_ones_of_the_frame_are_not(kind):
    stock = _record(kind)
    for field in ("allowed", "effect"):
        top_events = [e for e in stock["top"]["once"] if e["type"] in ("dragstart", "dragend")]
        for i, e in enumerate(stock["top"]["once"]):
            if e in top_events:
                ours = copy.deepcopy(stock)
                ours["top"]["once"][i][field] = "none" if e[field] != "none" else "link"
                if kind == "frame" and e["type"] == "dragend" and field == "effect":
                    assert _red(stock, ours, kind) == [], "the dropEffect of the top dragend of a drop in the frame is the frame's result, which crosses processes: not compared"
                else:
                    assert _red(stock, ours, kind), "the %s of the top document's %s is compared" % (field, e["type"])
        for i, e in enumerate(stock["frame"]["once"]):
            ours = copy.deepcopy(stock)
            ours["frame"]["once"][i][field] = "none" if e[field] != "none" else "link"
            assert _red(stock, ours, kind) == [], "the %s of the frame's %s is not compared" % (field, e["type"])


@pytest.mark.parametrize("kind", KINDS)
def test_stock_without_a_drag_event_and_buttons_is_the_same_page_as_ours_with_them(kind):
    """Stock's synthetic drag: no ``drag`` at the source, buttons 0, and so no end point less the last drag. Ours has them all."""
    top, frame = _walk(kind, drags=0)
    for e in top + frame:
        e["buttons"] = 0
    stock, ours = rec.record(top, frame), _record(kind)
    assert stock["end_minus_last"] is None and ours["end_minus_last"] is not None
    assert _red(stock, ours, kind) == [], _red(stock, ours, kind)
    kept = rec.recorded(stock, ours, kind)
    assert any("repeated.drag" in k and "synthetic drag in stock" in k for k in kept) and any("end_minus_last" in k for k in kept) and any(".buttons" in k for k in kept), kept
    assert rec.verdict(CASE, kind, stock, ours) == ""


def test_a_drag_that_does_not_reach_the_frame_is_red_for_the_shared_fields():
    """The routing is compared: ours that never reaches the frame (no event there), or reaches another element, is red."""
    stock = _record("frame")
    top, frame = _walk("frame")
    assert _red(stock, rec.record(top, []), "frame"), "no event in the frame is not the same as the frame's events"
    top, frame = _walk("frame")
    for e in frame:
        e["at"] = "other"
    found = _red(stock, rec.record(top, frame), "frame")
    assert found and any(".at" in f for f in found), found
    top, frame = _walk("frame")
    for e in frame:
        e["trusted"] = False
    assert any(".trusted" in f for f in _red(stock, rec.record(top, frame), "frame"))
    top, frame = _walk("frame")
    frame[-1]["cx"] += 30
    assert any(".cx" in f for f in _red(stock, rec.record(top, frame), "frame"))


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", ["cx", "cy"])
def test_a_client_point_is_red_by_more_than_a_css_pixel_and_not_by_one(kind, field):
    stock = _record(kind)
    for place in _where(kind):
        if _declared(kind, place, field):
            continue     # ``drag`` at the source is recorded, not compared (stock's synthetic drag has none)
        event = _at(stock, place)
        assert _red(stock, _mutate(stock, place, field, event[field] + 1.0), kind) == [], "one CSS pixel is what a point that crosses a process is rounded by"
        found = _red(stock, _mutate(stock, place, field, event[field] + 2.0), kind)
        assert found and field in found[0], (place, found)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", ["sx", "sy"])
def test_a_screen_point_that_moves_alone_is_red_through_its_relation(kind, field):
    """The window's place is not judged; a screen point that is not where its client point is (a drop point off by the chrome's offset) is."""
    stock = _record(kind)
    top, frame = _walk(kind)
    (frame or top)[-1][field] += 5
    ours = rec.record(top, frame)
    found = _red(stock, ours, kind)
    assert found and "rel" in found[0], found


@pytest.mark.parametrize("kind", KINDS)
def test_the_count_and_the_presence_of_drag_at_the_source_are_recorded_and_not_compared(kind):
    """Retail fires ``drag`` from a timer too (OLE's DragOver, nsNativeDragTarget) and stock's synthetic drag does not: the count and the presence are in the record and decided by retail."""
    stock, ours = _record(kind, drags=5), _record(kind, drags=2)
    assert stock != ours and _red(stock, ours, kind) == []
    assert _red(_record(kind, drags=1), _record(kind, drags=40), kind) == []
    assert _red(stock, _record(kind, drags=0), kind) == [] and _red(_record(kind, drags=0), ours, kind) == [] and _red(_record(kind, drags=0), _record(kind, drags=0), kind) == []
    assert rec.recorded(stock, _record(kind, drags=0), kind), "what differs is recorded"


@pytest.mark.parametrize("kind", KINDS)
def test_the_end_point_less_the_last_drag_point_is_recorded_and_not_compared(kind):
    stock = _record(kind)
    ours = copy.deepcopy(stock)
    ours["end_minus_last"][0] += 1
    assert _red(stock, ours, kind) == []
    assert any("end_minus_last" in k for k in rec.recorded(stock, ours, kind))
    ours["end_minus_last"] = None
    assert _red(stock, ours, kind) == [] and any("end_minus_last" in k for k in rec.recorded(stock, ours, kind))


@pytest.mark.parametrize("kind", KINDS)
def test_an_event_that_ours_does_not_hear_is_red(kind):
    stock = _record(kind)
    top, frame = _walk(kind)
    for events in (frame, top):
        events[:] = [e for e in events if e["type"] != "drop"]
    found = _red(stock, rec.record(top, frame), kind)
    assert found, "a drop that never came is not the same as one that did"


def test_a_drop_that_ends_in_the_other_place_is_red():
    assert _red(_record("frame"), _record("top"), "frame")


@pytest.mark.parametrize("kind", KINDS)
def test_the_verdict_prints_both_records_whole(kind):
    stock, ours = _record(kind), _record(kind)
    ours["top"]["once"][0]["effect"] = "move"
    message = rec.verdict(CASE, kind, stock, ours)
    assert CASE in message and "effect" in message
    assert "  stock: " + json.dumps(stock, sort_keys=True) in message and "  ours:  " + json.dumps(ours, sort_keys=True) in message


# ---- the top's leave into the frame and the top dragend's dropEffect: in-process frame in stock, the frame drop only --------------------------------------------------------------------------

def test_the_leave_into_the_frame_and_the_dropeffect_of_the_top_dragend_of_the_frame_drop_are_recorded_and_not_compared():
    """Stock's top hears one more ``dragleave`` (at the body, the frame under the cursor) and its ``dragend`` reads the effect ``copy``; ours has no such leave and ``move``, as retail's."""
    stock = rec.record(*_walk("frame", leave_into_frame=True, end_effect="copy"))
    ours = rec.record(*_walk("frame", leave_into_frame=False, end_effect="move"))
    assert len([e for e in stock["top"]["once"] if e["type"] == "dragleave"]) == len([e for e in ours["top"]["once"] if e["type"] == "dragleave"]) + 1
    assert _red(stock, ours, "frame") == [], _red(stock, ours, "frame")
    assert rec.verdict(CASE, "frame", stock, ours) == ""
    kept = rec.recorded(stock, ours, "frame")
    assert any("into_frame" in k and "recorded, not compared: in-process frame in stock" in k for k in kept), kept
    assert any("dragend_effect" in k and "stock 'copy', ours 'move'" in k and "recorded, not compared: in-process frame in stock" in k for k in kept), kept


def test_the_leave_into_the_frame_is_moved_out_of_the_top_events_and_only_that_one():
    top_once = rec.comparable(_record("frame"), "frame")["top"]
    assert [(e["type"], e["under"]) for e in top_once["into_frame"]] == [("dragleave", "f")]
    assert [e["type"] for e in top_once["once"]] == ["dragstart", "dragenter", "dragleave", "dragend"], "the leave at the source stays and is compared"
    assert "effect" not in top_once["once"][-1] and top_once["dragend_effect"] == ["copy"]
    assert rec.comparable(_record("top"), "top") == rec._comparable(_record("top")), "the drop in the top document is compared whole"


def test_a_leave_at_the_source_that_ours_does_not_hear_is_red_in_the_frame_drop():
    stock = rec.record(*_walk("frame"))
    top, frame = _walk("frame", leave_into_frame=False)
    top[:] = [e for e in top if not (e["type"] == "dragleave" and e["under"] == "src")]
    assert _red(stock, rec.record(top, frame), "frame"), "only the leave under the frame is declared"


def test_the_same_dragend_effect_difference_in_the_top_drop_is_red():
    stock = rec.record(*_walk("top", end_effect="copy"))
    ours = rec.record(*_walk("top", end_effect="move"))
    found = _red(stock, ours, "top")
    assert found and "effect" in found[0] and "stock 'copy', ours 'move'" in found[0], found
    assert rec.recorded(stock, ours, "top") == []
    assert rec.verdict(CASE, "top", stock, ours) != ""


def test_a_kind_that_is_neither_top_nor_frame_is_refused():
    with pytest.raises(ValueError, match="'top' document or in the 'frame'"):
        rec.compare(_record("frame"), _record("frame"), "somewhere")
