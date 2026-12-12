"""The number of an engine, read from the tag of its seal: the one parser the tests have.

``firefox-N`` is the tag of a release, ``firefox-N-candidate`` the tag a gate gives the seal of a candidate (the core's own ``Seal.contract_n`` is 0 for the second by
its own choice, so it does not say which engine is under test). Only the number counts: ``firefox-64`` and ``firefox-64-candidate`` are both 64.
"""
from __future__ import annotations

import re
from typing import Optional

_ENGINE_TAG = re.compile(r"^firefox-(\d+)(?:-candidate)?$")


def engine_number_of_tag(tag: Optional[str]) -> Optional[int]:
    """N of ``firefox-N`` or ``firefox-N-candidate``, or None for any other tag."""
    m = _ENGINE_TAG.match(tag or "")
    return int(m.group(1)) if m else None
