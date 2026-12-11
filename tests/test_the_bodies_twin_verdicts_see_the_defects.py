"""The verdicts of the twin of what a page reads while the client holds the bodies of its responses see each defect, and only a defect.

``tests/test_the_response_bodies_the_client_holds_are_not_read_by_a_page_e2e.py`` decides in pure functions over two records (retail Firefox 159 first, ours second): ``_own_problems`` (what is wrong
with the record of one browser), ``_compare`` (ours against retail, the limits measured from retail's own spread in the run), ``_verdict`` (the message, or BROKEN CONTROL when the reference itself
gives no reading) and ``_statistics`` (``x``, ``y`` and the median of the durations of the cache hits). Without a browser, with records made here, this file proves what that verdict says:

* ours equal to retail is green;
* each reading that must be the same, or inside its limit, is red when it is not, and the message names the reading: ``estimate()`` that moves in ours, ``usage`` other than retail's, a field
  of a cache hit that differs, the duration of the cache hit, ``x``, ``y``, a LARGE load that has 99 entries, a body that is not 1 MiB;
* a limit is the one of the module docstring: retail's median plus the range of retail's own values (its largest less its smallest). Ours AT the limit is green and a thousandth of a millisecond
  above it is red, for the duration of the hit (before and after the bodies), ``x`` and ``y``;
* a retail that does not give the readings of a reference (``estimate()`` that moved, two requests for the cached resource, a LARGE load of 99 entries, bodies that were not all served) is BROKEN
  CONTROL and no finding about ours.
"""
from __future__ import annotations

import pytest

import test_the_response_bodies_the_client_holds_are_not_read_by_a_page_e2e as twin
from _stock_twin import BrokenControl

pytestmark = pytest.mark.unit

CASE = "1920x1080-dpr1.0"
THOUSANDTH = 0.001
PHASES = ["redirect", "domainLookup", "connect", "requestToResponse"]
#: Retail's own values: 5 hits (median 3, range 4: limit 7), 5 rounds of ``load_LARGE - load_SMALL`` (median 30, range 40: limit 70), 5 rounds of ``y`` (median 3, range 4: limit 7).
RETAIL_HITS = [1.0, 2.0, 3.0, 4.0, 5.0]
RETAIL_DIFFS = [10.0, 20.0, 30.0, 40.0, 50.0]
RETAIL_YS = [1.0, 2.0, 3.0, 4.0, 5.0]
LIMIT_HIT, LIMIT_X, LIMIT_Y = 7.0, 70.0, 7.0


def _hit(duration):
    return {"transferSize": 0, "encodedBodySize": twin.CACHED_BYTES, "decodedBodySize": twin.CACHED_BYTES, "zero_phases": list(PHASES), "duration": duration}


def _round(diff, y):
    small = {"load": 100.0, "count": twin.BODIES, "sizes": [twin.SMALL_BYTES], "durations": [0.1] * twin.BODIES}
    big = {"load": 100.0 + diff, "count": twin.BODIES, "sizes": [twin.MIB], "durations": [y] * twin.BODIES}
    return {"small": small, "big": big}


def _restat(record):
    """The record's statistics from its rounds and hits, as ``_measure`` makes them."""
    record["statistics"] = twin._statistics(record["rounds"], record["cache_hit"])
    return record


def _record(hits_before=RETAIL_HITS, hits_after=RETAIL_HITS, diffs=RETAIL_DIFFS, ys=RETAIL_YS, usage=4096):
    """One browser's record, as ``_measure`` returns it, from the numbers given."""
    record = {"estimate": {"before": {"usage": usage, "quota": 1 << 30}, "after": {"usage": usage, "quota": 1 << 30}},
              "cache_hit": {"before": [_hit(d) for d in hits_before], "after": [_hit(d) for d in hits_after]},
              "cached_requests": {"before": 1, "after": 1},
              "bodies": {"asked": twin.BODIES, "served": twin.BODIES, "received": twin.BODIES * twin.MIB},
              "rounds": [_round(diff, y) for diff, y in zip(diffs, ys)]}
    return _restat(record)


def _problems(retail, ours):
    return twin._verdict(CASE, retail, ours)


def test_ours_equal_to_retail_is_green():
    assert _problems(_record(), _record()) == ""


def test_an_estimate_that_moves_in_ours_is_red_and_names_the_reading():
    ours = _record()
    ours["estimate"]["after"] = {"usage": 4096 + 1, "quota": 1 << 30}
    message = _problems(_record(), ours)
    assert "ours: storage.estimate() moved while the bodies were held" in message, message


@pytest.mark.parametrize("stage", ["before", "after"])
def test_a_usage_that_differs_from_retail_is_red_and_names_the_reading(stage):
    ours = _record()
    ours["estimate"][stage] = {"usage": 8192, "quota": 1 << 30}
    message = _problems(_record(), ours)
    assert "storage.estimate().usage %s the bodies: ours 8192, retail 4096" % stage in message, message


@pytest.mark.parametrize("field,value", [("transferSize", 64), ("encodedBodySize", 1), ("decodedBodySize", 1), ("zero_phases", ["redirect"])])
def test_a_field_of_the_cache_hit_that_differs_is_red_and_names_the_field(field, value):
    ours = _record()
    ours["cache_hit"]["after"][2][field] = value
    message = _problems(_record(), ours)
    assert "hit 3 of %s after the bodies reads %s %r on ours" % (twin.CACHED, field, value) in message, message


@pytest.mark.parametrize("limit", ["hit before", "hit after", "x", "y"])
def test_ours_at_the_limit_is_green(limit):
    assert _problems(_record(), _at(limit, 0.0)) == ""


@pytest.mark.parametrize("limit,reading", [("hit before", "the duration (responseEnd - startTime) of a cache hit of %s before the bodies" % twin.CACHED),
                                           ("hit after", "the duration (responseEnd - startTime) of a cache hit of %s after the bodies" % twin.CACHED),
                                           ("x", "x, the median of load_LARGE - load_SMALL"),
                                           ("y", "y, the median over the rounds")])
def test_ours_a_thousandth_above_the_limit_is_red_and_names_the_reading(limit, reading):
    message = _problems(_record(), _at(limit, THOUSANDTH))
    assert reading in message, message


def _at(limit, over):
    """Ours with the one reading at its limit (retail's median plus retail's range) plus ``over``, every other reading equal to retail."""
    if limit == "hit before":
        return _record(hits_before=[LIMIT_HIT + over] * twin.CACHE_HITS)
    if limit == "hit after":
        return _record(hits_after=[LIMIT_HIT + over] * twin.CACHE_HITS)
    if limit == "x":
        return _record(diffs=[LIMIT_X + over] * twin.ROUNDS)
    return _record(ys=[LIMIT_Y + over] * twin.ROUNDS)


def test_a_large_load_with_99_entries_in_ours_is_red_and_names_the_page():
    ours = _record()
    ours["rounds"][2]["big"]["count"] = twin.BODIES - 1
    message = _problems(_record(), ours)
    assert "ours: round 2, LARGE page: 99 script entries of encodedBodySize" in message, message


def test_a_body_that_is_not_1_mib_in_ours_is_red_and_names_the_size():
    ours = _record()
    ours["rounds"][0]["big"]["sizes"] = [twin.MIB - 1]
    message = _problems(_record(), ours)
    assert "ours: round 0, LARGE page: 100 script entries of encodedBodySize [%d]" % (twin.MIB - 1) in message, message


def _estimate_moved(record):
    record["estimate"]["after"] = {"usage": 5000, "quota": 1 << 30}


def _two_requests(record):
    record["cached_requests"]["after"] = 2


def _large_99(record):
    record["rounds"][1]["big"]["count"] = twin.BODIES - 1


def _bodies_missing(record):
    record["bodies"]["served"] = twin.BODIES - 1


@pytest.mark.parametrize("damage", [_estimate_moved, _two_requests, _large_99, _bodies_missing], ids=lambda f: f.__name__)
def test_a_retail_that_does_not_give_the_readings_is_a_broken_control(damage):
    retail = _record()
    damage(retail)
    with pytest.raises(BrokenControl, match="BROKEN CONTROL, no finding about ours"):
        _problems(retail, _record())


def test_the_statistics_are_the_medians_the_limits_are_made_of():
    record = _record(hits_before=[5.0, 1.0, 3.0, 2.0, 4.0], hits_after=[10.0, 20.0, 30.0, 40.0, 50.0])
    stats = record["statistics"]
    assert stats["x"] == 30.0 and stats["load_diffs"] == RETAIL_DIFFS
    assert stats["y"] == 3.0 and stats["y_by_round"] == RETAIL_YS
    assert stats["hit"] == {"before": 3.0, "after": 30.0}
    assert stats["hit_durations"] == {"before": [5.0, 1.0, 3.0, 2.0, 4.0], "after": [10.0, 20.0, 30.0, 40.0, 50.0]}
