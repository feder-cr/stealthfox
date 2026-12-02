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

How long the page is listened to. What must not happen is an event that arrives on its own, so the test has to look for
a while after the page is born, and a fixed pause would judge the machine. The wait is a condition in the page, with the
deadline of 30 s the suite gives a wait for something that must happen (the condition always holds on a healthy run):
`TURNS` turns of the refresh driver have run (a turn is the tick an input is delivered on, so a crossing made by the host
reaches the page by one of them), and `WINDOW_MS` of the document's own clock have gone by since its birth. Both are lower
bounds: a slow machine only makes the window longer, so it can make this check weaker and never red. `WINDOW_MS` is three
times the longest delay measured (160 ms), and `TURNS` is the 29 turns of that window at 60 Hz, rounded up to 30.

Two tests, one launch each, on Linux and on Windows:

* no input: the page the test serves on 127.0.0.1 hears nothing; the same after a page that stood on `about:blank` for
  the same window and was then navigated;
* the first input: after that, one `page.mouse.move(x, y)` is the first event the page hears, and every event of it is
  trusted and at (x, y) in client coordinates. The point is not the centre of the screen, so a crossing at the centre
  cannot pass for the move.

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

#: Turns of the refresh driver, and milliseconds of the document's clock, the page is listened to (see the docstring).
TURNS = 30
WINDOW_MS = 480

#: Where the move goes: inside the default viewport, and not at its centre.
X, Y = 211, 137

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


def _listened(page):
    """Until the page has been listened to for `TURNS` turns and `WINDOW_MS` since its birth (a condition, with a deadline)."""
    page.wait_for_function("([turns, ms]) => window.__turns >= turns && performance.now() >= ms",
                           arg=[TURNS, WINDOW_MS], timeout=30_000)


def _heard(page):
    return page.evaluate("() => window.__ev")


def _launch(binary, seed):
    from invisible_playwright import InvisiblePlaywright

    return InvisiblePlaywright(seed=seed, binary_path=binary, headless=True, humanize=False)


def test_a_page_sees_no_pointer_or_mouse_event_before_the_first_input_on_the_hidden_display(firefox_binary):
    with Sites() as sites:
        sites.route("A", "/listening", PAGE)
        with _launch(firefox_binary, 7201) as browser:
            # a page served on 127.0.0.1, listened to from the first line of its head, with no input of any kind
            page = browser.new_page()
            page.goto(sites.url("A", "/listening"), wait_until="load", timeout=30_000)
            _listened(page)
            assert _heard(page) == [], "the page heard %r with no input made" % _heard(page)

            # about:blank first: a page that stood there for the same window, then navigated, hears nothing either
            second = browser.new_page()
            second.evaluate("() => { %s }" % RECORDER)
            _listened(second)
            assert _heard(second) == [], "about:blank heard %r with no input made" % _heard(second)
            second.goto(sites.url("A", "/listening"), wait_until="load", timeout=30_000)
            _listened(second)
            assert _heard(second) == [], "the page navigated to after about:blank heard %r with no input made" % _heard(second)


def test_the_first_event_a_page_sees_is_the_one_the_first_mouse_move_makes(firefox_binary):
    with Sites() as sites:
        sites.route("A", "/listening", PAGE)
        with _launch(firefox_binary, 7202) as browser:
            page = browser.new_page()
            page.goto(sites.url("A", "/listening"), wait_until="load", timeout=30_000)
            _listened(page)
            before = _heard(page)

            page.mouse.move(X, Y)
            page.wait_for_function("([x, y]) => window.__ev.some(e => e.t === 'mousemove' && e.x === x && e.y === y)",
                                   arg=[X, Y], timeout=30_000)
            events = _heard(page)

    assert before == [], "the page heard %r before the move" % before
    assert events, "the page heard nothing of the move"
    first = events[0]
    assert (first["x"], first["y"]) == (X, Y), "the first event of the page is %r, not at the move's point %r" % (first, (X, Y))
    assert first["t"] in ("pointerover", "pointerenter", "mouseover", "mouseenter", "pointermove", "mousemove"), (
        "the first event of the page is %r, not an over, an enter or a move" % first)
    assert all(e["trusted"] for e in events), "an event of the move is not trusted: %r" % [e for e in events if not e["trusted"]]
    assert all((e["x"], e["y"]) == (X, Y) for e in events), "an event of the move is not at %r: %r" % ((X, Y), events)
    made_by_a_move_alone = {"pointermove", "mousemove", "pointerover", "mouseover", "pointerenter", "mouseenter"}
    assert {e["t"] for e in events} <= made_by_a_move_alone, (
        "a move made an event a move does not make: %r" % sorted({e["t"] for e in events} - made_by_a_move_alone))
