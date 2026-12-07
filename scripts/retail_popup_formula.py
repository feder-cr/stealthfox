"""The size of a popup opened with ``window.open(url, '', 'width=W,height=H')`` from a maximized main window, as a formula of the scale, the work area and the frame: what Mozilla's code computes.

The numbers of a popup are not typed anywhere in the wrapper: ``scripts/extract_retail_popup_move_resize.py`` applies this formula to every retail capture of a popup (the later popups of a browser, the popups of a
second session of a profile whose store holds the main window, the older window-geometry rounds) and refuses to write ``ci/retail-popup-move-resize.json`` unless the formula reproduces every one of them.

The chain (Firefox 159, the code is unchanged in the series; every step is in device pixels, the only CSS detours are the shell size and the spec):

  1. ``AppWindow::CreateNewContentWindow`` makes the window and spins until the chrome is loaded (AppWindow.cpp:2225-2275).
  2. ``AppWindow::SizeShell`` (AppWindow.cpp:2408): the spec is the XUL attribute (CSS integer) plus ``R(NC / s)`` (windowDiff :2418, :2441-2442); ``SetSpecifiedSize`` (:1249) gives the window ``w0 = R(spec * s)``
     (:1272-1273). The attribute is the store of the XUL (``GetPersistentValue`` :1598, outer to inner by ``ConvertWindowSize`` :1572) or, with no store, ``browser-init.js:129-135``: ``int(min(0.9 * avail, 1280 or 1040))``.
  3. ``LoadPersistentWindowState`` (AppWindow.cpp:2322-2350): a popup gets the stored spec of the MAIN window when the store has the entry, and keeps its own spec when it has not. The entry is written by any
     maximize, resize or activation after the chrome has loaded (AppWindow.cpp :2549, :2561, :2625, :2771): a profile that ever opened a window for a user holds it; a NEW profile that was never changed does not.
  4. ``SizeOpenedWindow`` (nsWindowWatcher.cpp:2262, inner size on both axes :2473-2483): ``A = R(asked * s)``, then ``SetPrimaryContentSize`` (AppWindow.cpp:2116) and ``SizeShellToWithLimit`` (:2490): the shell is
     ``R(R(c0 / s) * s)`` for the client ``c0`` the window has at birth (``GetPrimaryRemoteTabSize`` :2086-2088), and the window becomes ``max(w0 + (A - shell), A)`` (:2505).

The formula, per axis, in device pixels (``R(x) = floor(x + 0.5)``, ``NSToIntRound``)::

    w0 = R(S * s)          c0 = w0 - NC - T          W = w0 + R(ask * s) - R(css(c0) * s)
    client = W - NC       inner = css(client - T)    outer = R(W / s)       resizeBy(0, 0): W' = R(outer * s)

``S`` is the spec the window is born with: the FRESH spec (the popup keeps its own, ``attr + R(NC_popup / s)``) or the STORED spec (the main window's, ``attr + R(NC_main / s)`` converted through the store). ``NC`` is the
popup's non-client size (``2 * border`` wide; ``client_top + border`` high), ``T`` its toolbar (``popup_ui - client_top`` high, 0 wide), ``css(d)`` the CSS size of ``d`` device pixels by app units per device pixel
(``round(60 / s)``, 60 app units a CSS pixel). The frame (``border``, ``client_top``, ``popup_ui``) is read from the retail capture by the extractor.
"""
from __future__ import annotations

import math
from typing import Dict, NamedTuple, Tuple

#: The popup of the test: ``width=500,height=400``.
ASK = (500, 400)
#: The two states of the store the popup is born in.
FRESH = "fresh"
STORED = "stored"
SPECS = (FRESH, STORED)
#: ``browser-init.js:129-135``: the CSS size of the main window with no store, at most 1280 by 1040.
ATTR_LIMIT = (1280, 1040)
ATTR_FRACTION = 0.9
AXES = ("w", "h")


class Frame(NamedTuple):
    """The frame of the popup in device pixels: the border, the client origin below the top of the window, and the chrome above the content (the toolbar included)."""
    border: int
    client_top: int
    ui: int


def round_half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def css_of_device(d: int, scale: float) -> int:
    """``StealthCssOfDevice``: the CSS size of ``d`` device pixels, by app units per device pixel."""
    per_device = max(1, round_half_up(60.0 / scale))
    return round_half_up(d * per_device / 60.0)


def _specs(scale: float, avail_css: Tuple[int, int], frame: Frame):
    attr = tuple(int(min(avail_css[axis] * ATTR_FRACTION, ATTR_LIMIT[axis])) for axis in (0, 1))
    main_nc = (2 * frame.border, frame.border)
    popup_nc = (2 * frame.border, frame.client_top + frame.border)
    toolbar = (0, frame.ui - frame.client_top)
    spec = []
    for axis in (0, 1):
        fresh = attr[axis] + round_half_up(popup_nc[axis] / scale)
        main = attr[axis] + round_half_up(main_nc[axis] / scale)
        stored = css_of_device(round_half_up(main * scale) - main_nc[axis], scale) + round_half_up(main_nc[axis] / scale)
        spec.append({FRESH: fresh, STORED: stored})
    return spec, popup_nc, toolbar


def popup_sizes(scale: float, avail_css: Tuple[int, int], frame: Frame, spec: str, ask: Tuple[int, int] = ASK) -> Dict[str, Dict[str, int]]:
    """Per axis (``w``, ``h``): ``spec`` (CSS), ``window`` (device), ``inner`` and ``outer`` (CSS) of the popup as opened, and ``resized_window``, ``resized_inner``, ``resized_outer`` after ``resizeBy(0, 0)``."""
    if spec not in SPECS:
        raise ValueError("the spec is %r, not one of %r" % (spec, SPECS))
    specs, nc, toolbar = _specs(scale, avail_css, frame)
    out: Dict[str, Dict[str, int]] = {}
    for axis, name in enumerate(AXES):
        s = specs[axis][spec]
        w0 = round_half_up(s * scale)
        c0 = w0 - nc[axis] - toolbar[axis]
        window = w0 + round_half_up(ask[axis] * scale) - round_half_up(css_of_device(c0, scale) * scale)
        outer = round_half_up(window / scale)
        resized = round_half_up(outer * scale)
        out[name] = {
            "spec": s,
            "window": window,
            "inner": css_of_device(window - nc[axis] - toolbar[axis], scale),
            "outer": outer,
            "resized_window": resized,
            "resized_inner": css_of_device(resized - nc[axis] - toolbar[axis], scale),
            "resized_outer": round_half_up(resized / scale),
        }
    return out


def observed_sizes(inner: Tuple[int, int], outer: Tuple[int, int], window: Tuple[int, int]) -> Dict[str, Dict[str, int]]:
    """What a capture read, in the shape of ``popup_sizes`` for one moment (``window`` is the size of the native window rect)."""
    return {name: {"inner": inner[axis], "outer": outer[axis], "window": window[axis]} for axis, name in enumerate(AXES)}


def expected_for_moment(sizes: Dict[str, Dict[str, int]], moment: str) -> Dict[str, Dict[str, int]]:
    """The formula's numbers for the moment ``initial`` (as opened) or ``resized`` (after ``resizeBy(0, 0)``), in the shape of ``observed_sizes``."""
    keys = {"initial": ("inner", "outer", "window"), "resized": ("resized_inner", "resized_outer", "resized_window")}[moment]
    return {name: {"inner": sizes[name][keys[0]], "outer": sizes[name][keys[1]], "window": sizes[name][keys[2]]} for name in AXES}
