"""Where stock's frame is in the top's process and ours is not, a field that depends on that is recorded, never compared with stock: the declared list of each stock twin. No browser.

Stock Playwright's Firefox sets ``fission.webContentIsolationStrategy=0``, so its cross-site frame shares the top's process; ours is in another process. A field that depends on the frame being in
another process (or on stock's drag being Juggler's synthetic one) is not what stock reads and so is not compared with stock: the retail capture of the case decides it. The mechanism is
``_stock_twin.split_differences`` with a declared list per twin (a pattern of canonical paths of the record, and the reason: ``IN_PROCESS_FRAME`` or ``SYNTHETIC_DRAG``). The twins that have a list:
the drag twin (``_drag_record.DECLARED``, tested in ``test_the_drag_twin_records_every_event_the_page_reads.py``) and the intersection twin (``DECLARED`` of its file, the ``box`` of the two steps where the frame is
fully out of view, which Mozilla's code reads empty in a fission frame). The select and the tooltip twins compare with retail, not with stock, and have no list.

Known-bad input: the old comparison (``differences``) turned every field that differs into a red, so a declared field that differs was red and nothing said why. Green: a declared field that differs is
recorded with its reason and the verdict stays green; a field that is not declared and differs is red; a list that names a field the record does not have, or a reason that is not one of the two,
is red; and the ``boundingClientRect`` of the intersection twin is declared for the out-of-view steps only.
"""
from __future__ import annotations

import copy
from typing import Any, Dict

import pytest

import test_intersection_and_lazy_loading_in_a_frame_of_another_site_e2e as intersection
from _stock_twin import IN_PROCESS_FRAME, REASONS, SYNTHETIC_DRAG, canonical, leaf_paths, split_differences, stale_entries

pytestmark = pytest.mark.unit


def _measured() -> Dict[str, Any]:
    """The shape of ``measured`` of the intersection twin: the viewport height and, per step (the names of the twin's own steps), what the observer of the frame read."""
    step = {"top": 100, "isIntersecting": True, "ratio": 1.0, "rootBounds": None, "box": [300, 300], "inter_y": 0, "inter_h": 300}
    return {"viewport_height": 700, "steps": {name: copy.deepcopy(step) for name, _ in intersection._steps_of(700)}}


def test_a_declared_field_that_differs_is_green_and_recorded_with_its_reason():
    stock, ours = {"a": {"x": 1, "y": 2}}, {"a": {"x": 1, "y": 3}}
    red, recorded = split_differences(stock, ours, {"a.y": IN_PROCESS_FRAME}, {}, "twin")
    assert red == [] and len(recorded) == 1, (red, recorded)
    assert "twin.a.y: stock 2, ours 3" in recorded[0] and "recorded, not compared" in recorded[0] and IN_PROCESS_FRAME in recorded[0], recorded


def test_a_field_that_is_not_declared_and_differs_is_red_and_not_recorded():
    stock, ours = {"a": {"x": 1, "y": 2}}, {"a": {"x": 5, "y": 3}}
    red, recorded = split_differences(stock, ours, {"a.y": SYNTHETIC_DRAG}, {}, "twin")
    assert len(red) == 1 and "twin.a.x: stock 1, ours 5" in red[0], red
    assert len(recorded) == 1 and "twin.a.y" in recorded[0] and SYNTHETIC_DRAG in recorded[0], recorded
    assert len(split_differences(stock, ours, {}, {}, "twin")[0]) == 2, "with no list every difference is red"


def test_a_field_that_one_side_does_not_have_is_declared_or_red_like_any_other():
    stock, ours = {"a": {"x": 1}}, {"a": {"x": 1, "y": 3}}
    assert split_differences(stock, ours, {}, {}, "t")[0] == ["t.a.y: only ours has it"]
    assert split_differences(stock, ours, {"a.y": IN_PROCESS_FRAME}, {}, "t")[0] == []


def test_a_pattern_reads_a_list_index_as_any_and_a_star_as_any_run():
    stock = {"top": {"once": [{"buttons": 1, "at": "a"}, {"buttons": 1, "at": "b"}]}}
    ours = {"top": {"once": [{"buttons": 0, "at": "a"}, {"buttons": 0, "at": "c"}]}}
    red, recorded = split_differences(stock, ours, {"*.buttons": SYNTHETIC_DRAG}, {}, "d")
    assert [r.split(":")[0] for r in red] == ["d.top.once[1].at"] and len(recorded) == 2, (red, recorded)
    assert canonical("d.top.once[12].buttons", "d") == "top.once[].buttons" and canonical("twin.a.y", "twin") == "a.y"


def test_a_list_that_names_a_missing_field_or_a_reason_that_is_not_declared_is_red():
    record = {"a": {"x": 1}, "list": [{"y": 2}]}
    assert stale_entries({"a.x": IN_PROCESS_FRAME, "list[].y": SYNTHETIC_DRAG, "a.*": IN_PROCESS_FRAME}, record) == []
    stale = stale_entries({"a.gone": IN_PROCESS_FRAME, "a.x": "because"}, record)
    assert len(stale) == 2 and "a.gone names no field of the record" in stale[0] and "'because', which is not one of" in stale[1], stale
    assert sorted(REASONS) == sorted([IN_PROCESS_FRAME, SYNTHETIC_DRAG])
    assert sorted(leaf_paths(record)) == ["a.x", "list[].y"]


# ---- the intersection twin -------------------------------------------------------------------------------------------------------------------------------------------------------------

OUT_OF_VIEW = ("all above", "all below")


def test_the_intersection_twin_declares_the_box_of_the_out_of_view_steps_and_its_list_is_well_formed():
    assert intersection.DECLARED == {"steps.all above.box*": IN_PROCESS_FRAME, "steps.all below.box*": IN_PROCESS_FRAME}, "the box of the steps where the frame is fully out of view is declared, and nothing else"
    assert stale_entries(intersection.DECLARED, _measured()) == [], "a declared step that the twin does not have is a stale line"
    names = [name for name, _ in intersection._steps_of(700)]
    assert all(name in names for name in OUT_OF_VIEW)


@pytest.mark.parametrize("step", OUT_OF_VIEW)
def test_an_empty_bounding_client_rect_of_a_frame_out_of_view_is_recorded_and_not_red(step):
    stock, ours = _measured(), _measured()
    ours["steps"][step]["box"] = [0, 0]
    red, recorded = split_differences(stock, ours, intersection.DECLARED, intersection.TOLERANCES, "measured")
    assert red == [] and len(recorded) == 2 and all(IN_PROCESS_FRAME in r and step in r for r in recorded), (red, recorded)
    red_old, _ = split_differences(stock, ours, {}, intersection.TOLERANCES, "measured")
    assert len(red_old) == 2, "on the old list (nothing declared) the same difference is red"


@pytest.mark.parametrize("step", [name for name, _ in intersection._steps_of(700) if name not in OUT_OF_VIEW])
def test_the_bounding_client_rect_of_a_step_where_the_frame_is_in_view_stays_compared(step):
    stock, ours = _measured(), _measured()
    ours["steps"][step]["box"] = [300, 0]
    red, recorded = split_differences(stock, ours, intersection.DECLARED, intersection.TOLERANCES, "measured")
    assert len(red) == 1 and "measured.steps.%s.box[1]" % step in red[0] and recorded == [], (red, recorded)


@pytest.mark.parametrize("step", OUT_OF_VIEW)
@pytest.mark.parametrize("field,value", [("isIntersecting", False), ("ratio", 0.5), ("rootBounds", {"x": 0}), ("inter_y", 40), ("inter_h", 10), ("top", 140)])
def test_every_other_field_of_an_out_of_view_step_is_red(step, field, value):
    stock, ours = _measured(), _measured()
    ours["steps"][step][field] = value
    red, _ = split_differences(stock, ours, intersection.DECLARED, intersection.TOLERANCES, "measured")
    assert red and field in red[0], red


def test_the_lazy_frame_twin_compares_every_field():
    stock, ours = {"top_640_below": False, "top_560_below": True}, {"top_640_below": True, "top_560_below": True}
    red, recorded = split_differences(stock, ours, {}, {}, "measured")
    assert red == ["measured.top_640_below: stock False, ours True"] and recorded == []
