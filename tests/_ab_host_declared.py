"""The row the host oracle's declared list carried while the published engine was the 68 or the 69 and the candidate no longer spawned the graphics probe.

ci/ab-host-expected.json declares what the published engine of today and the candidate differ by, which is nothing now (the published engine is the 70, which does not spawn
gfxtest either, so the row would be stale in every run). The mechanism of a declared `proc` difference (the kind and the paths only that process touched, the A/B only, the stale
check) is tested with this row, as a row of the tests' own.
"""
from __future__ import annotations

import copy

GFXTEST_ROW = {
    "id": "gfxtest-69",
    "os": "linux",
    "category": "proc",
    "name": "gfxtest",
    "published": "present",
    "candidate": "absent",
    "reason": "the 69 no longer spawns the graphics probe gfxtest (GFX_PROBE_BINARY, widget/gtk/GfxInfo.cpp:55; commit 0e896e4ee1, the probe never reads the host); the paths only that process touched go with it",
}


def gfxtest_rows() -> list:
    return [copy.deepcopy(GFXTEST_ROW)]
