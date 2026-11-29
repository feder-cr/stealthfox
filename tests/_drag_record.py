"""What the drag twin records of a drag, and how two records are compared: every drag event the page hears, in the top document and in the frame, never a number of ours.

``RECORDER_JS`` is the script both pages run: for each of ``dragstart``, ``drag``, ``dragenter``, ``dragover``, ``dragleave``, ``drop`` and ``dragend`` (heard at the document, after the
page's own handlers, so ``dataTransfer.types`` is what the page has set by then) it keeps, in ``window.__events``, the fields of ``FIELDS``:

  type, at (the id of the event's target), under (the id of ``document.elementFromPoint`` at the event's client point), cx/cy (clientX/Y), sx/sy (screenX/Y), buttons, input (mozInputSource),
  types (dataTransfer.types), allowed (effectAllowed), effect (dropEffect), cancelled (mozUserCancelled), source_null (whether mozSourceNode is null), trusted (isTrusted).

``record(top_events, frame_events)`` is what one browser leaves: for each document (the top one, where the drag starts and ends and a drop can land, and the frame) the events that happen once
or a few times (``once``: dragstart, dragenter, dragleave, drop, dragend, in the order the page heard them) whole, and for ``drag`` and ``dragover``, which repeat as often as the mouse moves
and as a timer fires, their count, their first and last event and the ids they were dispatched at. ``end_minus_last`` is ``dragend``'s client point less the last ``drag``'s, in the top
document.

HOW TWO RECORDS ARE COMPARED (``compare``): exactly, in every field that is the same on every machine (the type, the target, the buttons, the input source, the data transfer, the effects, the
user's cancel, whether the source node is null, trusted, the end point less the last drag point); in a CSS pixel for the client points
(``TOLERANCES``: the point of a drag is a device pixel that crosses a process and is rounded to CSS, the tolerance the twin has always had for the drop point); and through the relation for
the screen points. ``screenX/Y`` is where the window stands on the screen: stock's is the real place of its window and ours is the declared one, so the two are not the same number
and no number of ours is the expected one. What the page reads is the same in both: where a point is on the screen relative to where the top document's first event is (``rel``: ``screen -
client`` of the event, less that of the first event of the top document). It is 0 for every event of the top document and the frame's place in it for a frame's event, in a browser whose
window stands anywhere. The absolute screen points and the origin are in the record, printed when the two differ, and not in the comparison. The count of ``dragover`` events and the count of ``drag`` events at the source are in the record
and not in the comparison: both are timer-driven. In retail, OLE calls ``DragOver`` of the drop target periodically even when the mouse does not move, and
``nsNativeDragTarget::DragOver`` (widget/windows/nsNativeDragTarget.cpp) fires ``drag`` at the source each time, so the count of ``drag`` events, like that of ``dragover``, depends on
the speed of the machine. What is compared is that ``drag`` fired at the source at least once, on both sides: a browser whose source never hears ``drag`` is red, stock's included (then
there is no reference), and a count of 1 or more that differs is the same page.
"""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, List, Optional

from _stock_twin import both, differences

#: The events of a drag, in the order a drag starts, goes over and ends.
TYPES = ("dragstart", "drag", "dragenter", "dragover", "dragleave", "drop", "dragend")
#: Events that repeat (every mouse move, every timer tick): the record keeps their count, their first and last event.
REPEATED = ("drag", "dragover")
#: What the page keeps of each event, and so what the record has of it.
FIELDS = ("type", "at", "under", "cx", "cy", "sx", "sy", "buttons", "input", "types", "allowed", "effect", "cancelled", "source_null", "trusted")
#: A CSS pixel for a client point and for the relation of the screen point to the client one; every other number exactly.
TOLERANCES: Dict[str, float] = {"cx": 1.0, "cy": 1.0, "rel": 1.0}
#: Keys of the record that are in it and not in the comparison, and why (the count of ``drag`` and of ``dragover`` is left out in ``_comparable``: a timer fires them, so it depends on the speed of the machine).
NOT_COMPARED = {
    "sx": "the real place of stock's window and the declared one of ours: compared through rel",
    "sy": "the real place of stock's window and the declared one of ours: compared through rel",
    "screen_origin": "screen minus client of the first event of the top document: where the window stands",
}

RECORDER_JS = """
window.__events = [];
(function () {
  const name = n => n ? (n.id || n.nodeName.toLowerCase()) : null;
  for (const type of %s) {
    document.addEventListener(type, e => {
      const dt = e.dataTransfer;
      window.__events.push({
        type: e.type, at: name(e.target), under: name(document.elementFromPoint(e.clientX, e.clientY)),
        cx: e.clientX, cy: e.clientY, sx: e.screenX, sy: e.screenY, buttons: e.buttons, input: e.mozInputSource,
        types: dt ? Array.from(dt.types) : null, allowed: dt ? dt.effectAllowed : null, effect: dt ? dt.dropEffect : null,
        cancelled: dt ? dt.mozUserCancelled : null, source_null: dt ? dt.mozSourceNode === null : null, trusted: e.isTrusted,
      });
    });
  }
})();
""" % json.dumps(list(TYPES))

READ_JS = "() => window.__events"


def read_events(document) -> List[Dict[str, Any]]:
    """The raw events a page or frame heard (``document`` is a Playwright page or frame)."""
    return document.evaluate(READ_JS)


def _event(raw: Dict[str, Any], origin: Optional[List[float]]) -> Dict[str, Any]:
    missing = [f for f in FIELDS if f not in raw]
    if missing:
        raise ValueError("a drag event the page recorded has no %s (an absent field is a difference, never an agreement): %r" % (", ".join(missing), raw))
    out = {f: raw[f] for f in FIELDS}
    out["rel"] = None if origin is None else [raw["sx"] - raw["cx"] - origin[0], raw["sy"] - raw["cy"] - origin[1]]
    return out


def _document(events: List[Dict[str, Any]], origin: Optional[List[float]]) -> Dict[str, Any]:
    once = [_event(e, origin) for e in events if e.get("type") not in REPEATED]
    repeated: Dict[str, Any] = {}
    for kind in REPEATED:
        of_kind = [_event(e, origin) for e in events if e.get("type") == kind]
        repeated[kind] = ({"count": len(of_kind), "first": of_kind[0], "last": of_kind[-1], "at": sorted({str(e["at"]) for e in of_kind})}
                          if of_kind else {"count": 0})
    return {"once": once, "repeated": repeated}


def record(top_events: List[Dict[str, Any]], frame_events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What one browser leaves of one drag: both documents' events, the end point less the last drag point, and the origin of the screen points."""
    origin = [top_events[0]["sx"] - top_events[0]["cx"], top_events[0]["sy"] - top_events[0]["cy"]] if top_events else None
    top = _document(top_events, origin)
    drags = [e for e in top_events if e.get("type") == "drag"]
    ends = [e for e in top_events if e.get("type") == "dragend"]
    last, end = (drags[-1] if drags else None), (ends[-1] if ends else None)
    return {"top": top, "frame": _document(frame_events, origin),
            "end_minus_last": [end["cx"] - last["cx"], end["cy"] - last["cy"]] if (end and last) else None,
            "screen_origin": origin}


def read_record(page, frame) -> Dict[str, Any]:
    """The record of a drag, read from the top page and from the frame."""
    return record(read_events(page), read_events(frame))


def _comparable(node: Any, key: str = "") -> Any:
    if isinstance(node, dict):
        return {k: _comparable(v, k) for k, v in node.items() if k not in NOT_COMPARED and not (key in REPEATED and k == "count")}
    if isinstance(node, list):
        return [_comparable(v, key) for v in node]
    return copy.deepcopy(node)


def compare(stock: Dict[str, Any], ours: Dict[str, Any], path: str = "drag") -> List[str]:
    """Every place where ours is not what stock is, as ``path: stock X, ours Y``; empty when the page reads the same."""
    out = differences(_comparable(stock), _comparable(ours), TOLERANCES, path)
    for side, record in (("stock", stock), ("ours", ours)):
        if record["top"]["repeated"]["drag"]["count"] < 1:
            out.append("%s.top.repeated.drag: %s heard no drag event at the source (it must fire at least once)" % (path, side))
    return out


def verdict(case: str, kind: str, stock: Dict[str, Any], ours: Dict[str, Any]) -> str:
    """The message of a red drag twin, with both records whole; empty when ours is what stock is."""
    differing = compare(stock, ours, "%s drop" % kind)
    if not differing:
        return ""
    return ("%s: the drag that ends in the %s of ours does not read what stock's does (every event, that drag fired at the source, dragend less the last drag):\n  %s%s"
            % (case, "frame of another site" if kind == "frame" else "top document", "\n  ".join(differing), both(case, stock, ours)))
