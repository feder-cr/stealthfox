"""The two display cases larger than any runner, and the retail numbers they are compared with.

A persona of 2560x1440 (scale 1.0 and 1.25) declares a maximized window larger than the screen of every GitHub runner (1920x1080 at most). That is the case in which Windows
once answered a maximized window with the HOST's own rectangle instead of the declared one, whenever the declared size covered the host's work area on both axes: the page then read the
host's screen. The retail numbers of these two cases are not typed: they are read from ``ci/retail-window-geometry-2560x1440.json``, which
``scripts/extract_retail_big_window.py`` writes from a retail capture at 2560x1440 (the capture order is in the plan of the work, ``C:/ff/coord/PIANO-72.md``; the runners' display driver offers
no such mode, the round 12 run recorded ``resolution not set (code -2, now [1600, 1200])``). Without that file the tests of these cases are RED with BROKEN CONTROL: a case with no retail value
is not a case that passed.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

#: case id -> (display scale, panel in device pixels).
BIG_CASES: Dict[str, Tuple[float, Tuple[int, int]]] = {
    "2560x1440-dpr1.0": (1.0, (2560, 1440)),
    "2560x1440-dpr1.25": (1.25, (2560, 1440)),
}

DATA_PATH = Path(__file__).resolve().parent.parent / "ci" / "retail-window-geometry-2560x1440.json"


def retail(case: str) -> Dict[str, Any]:
    """What retail read for ``case``: ``{"maximized": {...}, "popups": {features: {...}}}``. Fails the test with BROKEN CONTROL when the capture is not in the repository."""
    if not DATA_PATH.is_file():
        raise AssertionError(
            "BROKEN CONTROL: %s does not exist: there is no retail capture at 2560x1440 in the repository, so this case has no retail value to compare with "
            "(none is typed; the capture order is in the plan, scripts/extract_retail_big_window.py writes the file from it)" % DATA_PATH.relative_to(DATA_PATH.parent.parent))
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    if case not in data.get("cases", {}):
        raise AssertionError("BROKEN CONTROL: %s has no case %s (it has %r)" % (DATA_PATH.name, case, sorted(data.get("cases", {}))))
    return data["cases"][case]


def launch_big(firefox_binary: str, case: str, **extra: Any):
    """The product on one of the cases above: seed 42, the panel and the scale pinned, headless, no humanizing (``_window_origin.launch_case`` for the four runner-sized cases)."""
    from invisible_playwright import InvisiblePlaywright

    dpr, panel = BIG_CASES[case]
    pin = {"screen.width": panel[0], "screen.height": panel[1], "screen.dpr": dpr}
    return InvisiblePlaywright(seed=42, pin=pin, binary_path=firefox_binary, headless=True, humanize=False, **extra)
