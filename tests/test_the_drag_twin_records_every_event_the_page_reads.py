"""The drag twin records every drag event the page reads, for a drop in a frame of another site and for a drop in the top document, and a difference in any field is red. No browser: fake pages.

The twin (``tests/test_a_drag_from_the_top_into_a_frame_of_another_site_e2e.py``) used to keep a few numbers of the drag (the count of ``dragstart``, the drop target and the client point of the drop,
the end point less the last drag point) and judged nothing else, and only for a drop in a frame. A drag whose ``dragenter`` went to the wrong element, whose ``dataTransfer`` came out empty, whose
``dropEffect`` was ``none`` or whose events were not trusted read as the same as stock's. Now (``tests/_drag_record.py``) both pages keep every event, and the verdict compares ours with stock's
field by field, for the drop in the frame and for the drop in the top document.

Known-bad input: the module of the record does not exist in the old files (every test below fails at its import), and the old record had no ``dragenter``, ``dragleave``, ``dataTransfer`` or
``isTrusted`` of any event, so a record whose one field is changed read as the same. Green: the whole record of each drop kind with every field of every event, two equal records, a window that stands
somewhere else (the screen points all shifted: the same page reads), the count of ``dragover`` and of ``drag`` (a timer's) not in the verdict and a drag that never fires red, and a message that prints both records whole.
"""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, List, Optional, Tuple

import pytest

import _drag_record as rec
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


def _walk(drop_kind: str, window: Tuple[float, float] = WINDOW, dragovers: int = 3, drags: int = 5) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(the top document's events, the frame's) of one drag that ends in the frame (``frame``) or in the top document (``top``)."""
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
        top.append(_event("dragend", "src", 300, 220, origin=window, effect="copy"))
    else:
        top.append(_event("dragenter", "top_target", 80, 260, origin=window))
        top += [_event("dragover", "top_target", 80, 260, origin=window) for _ in range(dragovers)]
        top.append(_event("drop", "top_target", 80, 260, origin=window))
        top.append(_event("dragend", "src", 80, 260, origin=window, effect="copy"))
    return top, frame


def _record(drop_kind: str, **kwargs: Any) -> Dict[str, Any]:
    return rec.record(*_walk(drop_kind, **kwargs))


def _red(stock: Dict[str, Any], ours: Dict[str, Any]) -> List[str]:
    return rec.compare(stock, ours)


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
    assert _red(_record(kind), _record(kind)) == []
    assert rec.verdict(CASE, kind, _record(kind), _record(kind)) == ""


@pytest.mark.parametrize("kind", KINDS)
def test_a_window_that_stands_somewhere_else_reads_the_same(kind):
    assert _red(_record(kind), _record(kind, window=(0, 0))) == [], "stock's window is where it is and ours where it declares: the screen points are not the verdict"
    assert _red(_record(kind), _record(kind, window=(-3, 140))) == []


@pytest.mark.parametrize("kind", KINDS)
def test_the_count_of_dragover_is_in_the_record_and_not_in_the_verdict(kind):
    stock, ours = _record(kind, dragovers=3), _record(kind, dragovers=9)
    assert stock != ours and _red(stock, ours) == []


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


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", sorted(CHANGED))
def test_a_difference_in_any_field_of_any_event_is_red(kind, field):
    stock = _record(kind)
    for place in _where(kind):
        value = CHANGED[field] if _at(stock, place)[field] != CHANGED[field] else "changed-" + str(field)
        found = _red(stock, _mutate(stock, place, field, value))
        assert found and field in found[0], "a changed %s of the %s event %r is not red: %r" % (field, kind, place, found)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", ["cx", "cy"])
def test_a_client_point_is_red_by_more_than_a_css_pixel_and_not_by_one(kind, field):
    stock = _record(kind)
    for place in _where(kind):
        event = _at(stock, place)
        assert _red(stock, _mutate(stock, place, field, event[field] + 1.0)) == [], "one CSS pixel is what a point that crosses a process is rounded by"
        found = _red(stock, _mutate(stock, place, field, event[field] + 2.0))
        assert found and field in found[0], (place, found)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", ["sx", "sy"])
def test_a_screen_point_that_moves_alone_is_red_through_its_relation(kind, field):
    """The window's place is not judged; a screen point that is not where its client point is (a drop point off by the chrome's offset) is."""
    stock = _record(kind)
    top, frame = _walk(kind)
    (frame or top)[-1][field] += 5
    ours = rec.record(top, frame)
    found = _red(stock, ours)
    assert found and "rel" in found[0], found


@pytest.mark.parametrize("kind", KINDS)
def test_drag_must_fire_at_the_source_at_least_once_and_its_count_is_not_judged(kind):
    """Retail fires ``drag`` from a timer too (OLE's DragOver, nsNativeDragTarget): a different count of 1 or more is the same page, and none at all is not."""
    stock, ours = _record(kind, drags=5), _record(kind, drags=2)
    assert stock != ours and _red(stock, ours) == []
    assert _red(_record(kind, drags=1), _record(kind, drags=40)) == []
    none = _red(stock, _record(kind, drags=0))
    assert any("ours heard no drag event at the source" in f for f in none), none
    none = _red(_record(kind, drags=0), ours)
    assert any("stock heard no drag event at the source" in f for f in none), none
    both = _red(_record(kind, drags=0), _record(kind, drags=0))
    assert len(both) == 2, "no drag on either side is not an agreement: %r" % both


@pytest.mark.parametrize("kind", KINDS)
def test_the_end_point_less_the_last_drag_point_is_judged_exactly(kind):
    stock = _record(kind)
    ours = copy.deepcopy(stock)
    ours["end_minus_last"][0] += 1
    found = _red(stock, ours)
    assert found and "end_minus_last" in found[0], found
    ours["end_minus_last"] = None
    assert _red(stock, ours), "an end that is not read is a difference, never an agreement"


@pytest.mark.parametrize("kind", KINDS)
def test_an_event_that_ours_does_not_hear_is_red(kind):
    stock = _record(kind)
    top, frame = _walk(kind)
    for events in (frame, top):
        events[:] = [e for e in events if e["type"] != "drop"]
    found = _red(stock, rec.record(top, frame))
    assert found, "a drop that never came is not the same as one that did"


def test_a_drop_that_ends_in_the_other_place_is_red():
    assert _red(_record("frame"), _record("top"))


@pytest.mark.parametrize("kind", KINDS)
def test_the_verdict_prints_both_records_whole(kind):
    stock, ours = _record(kind), _record(kind)
    ours["top"]["once"][0]["effect"] = "move"
    message = rec.verdict(CASE, kind, stock, ours)
    assert CASE in message and "effect" in message
    assert "  stock: " + json.dumps(stock, sort_keys=True) in message and "  ours:  " + json.dumps(ours, sort_keys=True) in message
