"""With `headless=True` a page sees no pointer or mouse event until the test's own first input.

What it proves: the engine runs on the core's own hidden display (an Xvfb on Linux, a private desktop on Windows), and
the host pointer is not part of it. A page that listens from the first line of its `<head>` hears nothing at all with no
input: no `pointerover`, `pointerenter`, `mouseover` or `mouseenter` at the centre of the screen, no move, no wheel. The
first thing it hears is what the test's own `page.mouse.move` makes, at the point the test asked for, trusted.

Why it matters: an event the page hears before any input is an input nobody made. A real user's page gets its first
`mouseover` when the pointer enters it, at the place the pointer is, never at the centre of the screen on its birth. The
pointer of the host is the one thing the hidden display must not give the page: whatever the machine's cursor is doing
(the runner's, a person's at their desk) is not something a page may read.

Measured on the published engine (run 46840604601 of this repository): every page on Linux got a trusted
`pointerover`, `pointerenter`, `mouseover` and `mouseenter` at the centre of the screen with no input at all, 42 to 160 ms
after its birth, and Windows got none. The engine makes its window ignore the host pointer on that display, on both systems.

How the proof is made, with no clock. What must not happen is an event that arrives on its own, and "nothing arrived in
some time" would judge the machine. So the proof is an outcome: after `TURNS` frames of the page (a count of the page's own
`requestAnimationFrame` turns, never a time) the test makes ONE input, a `page.mouse.move` to a point that is not the centre
of the screen, and waits until the page has recorded it. The page must then have recorded, as its very first pointer or
mouse event, the one that move made: an over, an enter or a move at that point, trusted. A crossing made by the host pointer
is synthesized on layout and paint, within the first frames of a page, so it lands before the move and is the first event
the page recorded: the test is red on it, with the event in the message.

Two tests, one launch each, on Linux and on Windows:

* the first input, in three situations: the page the test serves on 127.0.0.1 (first document of its tab); a page that
  stood on `about:blank` (the recorder is put there by the test); and a page that stood on `about:blank` for its frames with
  no input and was then navigated to the served page. In each, the sentinel move is the first event recorded;
* the first input in full: on the served page, the move is the first event, and every event of it is trusted, at (x, y) in
  client coordinates, and of a kind a move alone makes.

The listeners are on `window` in the capture phase (a `mouseenter` does not bubble) and on `document`. The humaniser is off:
the move is one move, not a stroke from somewhere else.
"""
from __future__ import annotations

import pytest
from _fission_frames import Sites

pytestmark = pytest.mark.e2e

#: Every pointer and mouse event a page can be given by a pointer that moves, presses or wheels.
TYPES = ["pointerover", "pointerout", "pointerenter", "pointerleave", "pointermove", "pointerdown", "pointerup",
         "mouseover", "mouseout", "mouseenter", "mouseleave", "mousemove", "mousedown", "mouseup", "click", "wheel",
         "contextmenu"]

#: Frames of the page (its own `requestAnimationFrame` turns) before the sentinel move is made (see the docstring).
TURNS = 30

#: Where the moves go: inside the default viewport, and not at its centre. One per situation of the first test.
X, Y = 211, 137
POINTS = [(211, 137), (173, 251), (329, 97)]
FIRST_KINDS = ("pointerover", "pointerenter", "mouseover", "mouseenter", "pointermove", "mousemove")

#: The recorder: the page runs it from the first line of its `<head>`, and the test runs it on `about:blank`.
RECORDER = """
window.__ev = [];
window.__turns = 0;
(function () {
  const types = %s;
  for (const where of [window, document]) {
    const name = where === window ? 'window' : 'document';
    for (const t of types) {
      where.addEventListener(t, e => {
        window.__ev.push({t: t, via: name, trusted: e.isTrusted, x: e.clientX, y: e.clientY});
      }, true);
    }
  }
  const turn = () => { window.__turns++; requestAnimationFrame(turn); };
  requestAnimationFrame(turn);
})();
""" % repr(TYPES)

PAGE = """<!doctype html><html><head><meta charset=utf-8><title>listening</title>
<script>%s</script>
<style>html,body{margin:0;height:100%%}</style></head><body></body></html>""" % RECORDER


def _frames(page):
    """Until the page has run `TURNS` frames of its own (a count of its turns, with a deadline)."""
    page.wait_for_function("(turns) => window.__turns >= turns", arg=TURNS, timeout=30_000)


def _heard(page):
    return page.evaluate("() => window.__ev")


def _launch(binary, seed):
    from invisible_playwright import InvisiblePlaywright

    return InvisiblePlaywright(seed=seed, binary_path=binary, headless=True, humanize=False)


def _the_move_is_the_first_event(page, point, where):
    """One move after the frames; it must be recorded, and be the first event the page recorded."""
    _frames(page)
    page.mouse.move(*point)
    page.wait_for_function("([x, y]) => window.__ev.some(e => e.t === 'mousemove' && e.x === x && e.y === y)",
                           arg=list(point), timeout=30_000)
    events = _heard(page)
    first = events[0]
    assert first["t"] in FIRST_KINDS and (first["x"], first["y"]) == point and first["trusted"], (
        "%s: the first event the page recorded is %r, not an over, an enter or a move of the move at %r; all: %r" % (where, first, point, events))


def test_a_page_sees_no_pointer_or_mouse_event_before_the_first_input_on_the_hidden_display(firefox_binary):
    with Sites() as sites:
        sites.route("A", "/listening", PAGE)
        with _launch(firefox_binary, 7201) as browser:
            # a page served on 127.0.0.1, listened to from the first line of its head
            page = browser.new_page()
            page.goto(sites.url("A", "/listening"), wait_until="load", timeout=30_000)
            _the_move_is_the_first_event(page, POINTS[0], "the served page")

            # about:blank itself, with the recorder put there by the test
            blank = browser.new_page()
            blank.evaluate("() => { %s }" % RECORDER)
            _the_move_is_the_first_event(blank, POINTS[1], "about:blank")

            # about:blank first, its frames run with no input, then navigated: the pointer of this tab has not been moved by the
            # test before its sentinel, so a crossing the page hears first can only be one nobody made
            later = browser.new_page()
            later.evaluate("() => { %s }" % RECORDER)
            _frames(later)
            later.goto(sites.url("A", "/listening"), wait_until="load", timeout=30_000)
            _the_move_is_the_first_event(later, POINTS[2], "the page navigated to after about:blank")


def test_the_first_event_a_page_sees_is_the_one_the_first_mouse_move_makes(firefox_binary):
    with Sites() as sites:
        sites.route("A", "/listening", PAGE)
        with _launch(firefox_binary, 7202) as browser:
            page = browser.new_page()
            page.goto(sites.url("A", "/listening"), wait_until="load", timeout=30_000)
            _frames(page)

            page.mouse.move(X, Y)
            page.wait_for_function("([x, y]) => window.__ev.some(e => e.t === 'mousemove' && e.x === x && e.y === y)",
                                   arg=[X, Y], timeout=30_000)
            events = _heard(page)

    assert events, "the page heard nothing of the move"
    first = events[0]
    assert first["t"] in FIRST_KINDS and (first["x"], first["y"]) == (X, Y), (
        "the first event of the page is %r, not an over, an enter or a move at the move's point %r; all: %r" % (first, (X, Y), events))
    assert all(e["trusted"] for e in events), "an event of the move is not trusted: %r" % [e for e in events if not e["trusted"]]
    assert all((e["x"], e["y"]) == (X, Y) for e in events), "an event of the move is not at %r: %r" % ((X, Y), events)
    assert {e["t"] for e in events} <= set(FIRST_KINDS), (
        "a move made an event a move does not make: %r" % sorted({e["t"] for e in events} - set(FIRST_KINDS)))
