"""A stop that arrives while `page.screencast.start()` still waits for the engine's reply leaves nothing running in the engine.

⛔ WHY THIS FILE EXISTS. `op_screencast_start` stores the screencast id only when the engine has answered. A stop in that window
(`page.screencast.stop()` from another thread, a page close, a detach) read `_screencast_id`, found None and returned without
`Page.stopScreencast`; then the start stored the id and the engine kept capturing, frames handed up and acknowledged, and the next
`start()` raised "a screencast is already running". The two ways to stop have two answers, and each case below is one of them:

* `op_screencast_stop` (a worker thread) WAITS for the start to end (a condition on the page's lock, notified from both exits of
  the start) and stops the id the start stored;
* `_stop_screencast` (close and detach, which can be the reader thread, the one that delivers the start's reply) must NOT wait: it
  leaves a flag and the start, where it would store the id, drops the held frame and stops the engine's screencast itself.

The fake engine holds the reply to `Page.startScreencast` until the test lets it go, so the stop is in the middle of the start
by construction and not by luck. Every wait is on an event with a deadline: the deadline only turns a hang into a failure that
names what was awaited, it never decides an outcome. No fixed pause.

Known-bad, run before this file was trusted: the server of 9005c0b5 (a stop that does not wait) -> the first case is red by its
assertion on the stops the engine received.
"""
from __future__ import annotations

import threading

import pytest

from invisible_core.juggler.connection import EventListeners, ProtocolError, TargetClosedError

from test_screencast_ack_race import START, _frames, _page

pytestmark = pytest.mark.unit

#: Only a guard against a hang: an outcome is decided by the engine's state, never by how long a wait took.
DEADLINE = 30

FRAME = {"data": "/9j/ZmFrZQ==", "deviceWidth": 640, "deviceHeight": 480, "timestamp": 1.5}


class HeldEngine(EventListeners):
    """The engine's answer to `Page.startScreencast` is held until `release`, then it is the reply, a refusal, or the pipe closing.

    One screencast at a time, as in the engine: a second start while one runs is refused. `stopped` has the id each stop ended.
    """

    def __init__(self, outcome="reply"):
        EventListeners.__init__(self)
        self.outcome = outcome
        self.hold = True
        self.in_flight = threading.Event()
        self.release = threading.Event()
        self.active = None
        self.counter = 0
        self.stopped = []
        self.posted = []
        self._lock = threading.Lock()

    def _stop(self):
        with self._lock:
            if self.active is not None:
                self.stopped.append(self.active)
            self.active = None

    def send(self, method, params=None, session=None, timeout=30):
        if method == "Page.startScreencast":
            if self.hold:
                self.in_flight.set()
                assert self.release.wait(DEADLINE), "nobody released the start's reply"
            if self.outcome == "error":
                raise ProtocolError("Page.startScreencast: invalid screencast size")
            if self.outcome == "closed":
                raise TargetClosedError("Page.startScreencast: the pipe is closed")
            with self._lock:
                if self.active is not None:
                    raise ProtocolError("Page.startScreencast: a screencast is already running")
                self.counter += 1
                self.active = "cast-%d" % self.counter
                return {"screencastId": self.active}
        if method == "Page.stopScreencast":
            self._stop()
        return {}

    def post(self, method, params=None, session=None):
        self.posted.append((method, params))
        if method == "Page.stopScreencast":
            self._stop()

    def stop_commands(self):
        return [m for m, _ in self.posted if m == "Page.stopScreencast"]

    def acks(self):
        return [m for m, _ in self.posted if m == "Page.screencastFrameAck"]


class Call(threading.Thread):
    """A call on its own thread, with how it ended. `also` is set when it ends, whichever way."""

    def __init__(self, fn, also=None):
        super().__init__(daemon=True)
        self.fn = fn
        self.also = also
        self.finished = threading.Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.fn()
        except BaseException as failure:  # reported by the test, with the rest
            self.error = failure
        finally:
            self.finished.set()
            if self.also is not None:
                self.also.set()

    def ended(self):
        assert self.finished.wait(DEADLINE), "the call never ended: it hangs"
        return self


def a_stop_is_inside(page, settled):
    """Sets `settled` when a stop is WAITING for the start (the page's condition is entered) - and a stop that returned sets it
    through its `Call` - so the test lets the start's reply go only when the stop is in the middle of `op_screencast_stop`."""
    class Watching(threading.Condition):
        def wait(self, *args, **kwargs):
            settled.set()
            return super().wait(*args, **kwargs)

    page._screencast_changed = Watching(page._screencast_lock)


def start_held(page, engine):
    start = Call(lambda: page.op_screencast_start(START))
    start.start()
    assert engine.in_flight.wait(DEADLINE), "the start never reached the engine"
    return start


def test_a_stop_during_a_start_stops_the_screencast_the_engine_started():
    """The stop is inside `op_screencast_stop` while the reply is held. After the reply: the engine got ONE stop, for the id the
    start was given, nothing runs in it, and a new start is accepted (on the old code it said "already running")."""
    engine = HeldEngine()
    page, up = _page(engine)
    settled = threading.Event()
    a_stop_is_inside(page, settled)
    start = start_held(page, engine)
    stop = Call(lambda: page.op_screencast_stop({}), settled)
    stop.start()
    assert settled.wait(DEADLINE), "the stop neither returned nor waited for the start"
    engine.release.set()
    start.ended()
    stop.ended()
    assert start.error is None and stop.error is None, (start.error, stop.error)
    sent = engine.stopped
    assert sent == ["cast-1"], (
        "the stop arrived while the start waited for the engine and the engine was never told to stop: it stopped %r and "
        "still runs %r" % (sent, engine.active))
    assert engine.active is None
    assert page._screencast_id is None
    engine.hold = False
    assert page.op_screencast_start(START) == {}
    assert page._screencast_id == "cast-2"
    assert not page._screencast_starting and not page._screencast_stop_pending


def test_a_start_that_fails_ends_the_stop_that_waits_for_it():
    """The engine refuses the start while a stop waits: the stop returns (there is nothing to stop), nothing hangs, and the page
    is back to "no screencast"."""
    engine = HeldEngine(outcome="error")
    page, up = _page(engine)
    settled = threading.Event()
    a_stop_is_inside(page, settled)
    start = start_held(page, engine)
    stop = Call(lambda: page.op_screencast_stop({}), settled)
    stop.start()
    assert settled.wait(DEADLINE), "the stop neither returned nor waited for the start"
    engine.release.set()
    start.ended()
    stop.ended()
    assert isinstance(start.error, ProtocolError), start.error
    assert stop.error is None and stop.result is None, (stop.error, stop.result)
    assert engine.stopped == [] and engine.stop_commands() == []
    assert page._screencast_id is None and not page._screencast_starting
    engine.outcome, engine.hold = "reply", False
    assert page.op_screencast_start(START) == {}
    assert page._screencast_id == "cast-1"


def test_a_connection_that_drops_ends_the_stop_that_waits_for_the_start():
    """The pipe closes while a stop waits for a start: the reader answers every pending command with a "closed" mark
    (`Connection._read_loop`), `send` raises `TargetClosedError` in the start, and the start's failure branch wakes the stop. The
    stop returns, or raises the connection's error; it never hangs."""
    engine = HeldEngine(outcome="closed")
    page, up = _page(engine)
    settled = threading.Event()
    a_stop_is_inside(page, settled)
    start = start_held(page, engine)
    stop = Call(lambda: page.op_screencast_stop({}), settled)
    stop.start()
    assert settled.wait(DEADLINE), "the stop neither returned nor waited for the start"
    engine.release.set()
    start.ended()
    stop.ended()
    assert isinstance(start.error, TargetClosedError), start.error
    assert stop.error is None or isinstance(stop.error, TargetClosedError), stop.error
    assert page._screencast_id is None and not page._screencast_starting
    assert not page._screencast_stop_pending


def test_a_close_during_a_start_stops_the_engine_once_and_hands_nothing_up():
    """`_stop_screencast` (close, detach) does not wait: it returns while the reply is held, and the start, where it would store
    the id, stops the engine's screencast itself. The frame that arrived meanwhile is dropped: no hand-up, no ack."""
    engine = HeldEngine()
    page, up = _page(engine)
    start = start_held(page, engine)
    page._on_juggler_event("Page.screencastFrame", FRAME)  # held as the early frame
    closing = Call(page._stop_screencast)
    closing.start()
    closing.ended()  # still before the reply: it did not wait for the start
    assert closing.error is None, closing.error
    assert not start.finished.is_set()
    engine.release.set()
    start.ended()
    assert start.error is None, start.error
    assert engine.stopped == ["cast-1"], engine.stopped
    assert engine.stop_commands() == ["Page.stopScreencast"], engine.posted
    assert engine.active is None
    assert not _frames(up) and not engine.acks(), (_frames(up), engine.posted)
    assert page._screencast_id is None and page._screencast_early is None
    assert not page._screencast_starting and not page._screencast_stop_pending
    engine.hold = False
    assert page.op_screencast_start(START) == {}
    assert page._screencast_id == "cast-2"
    assert engine.stop_commands() == ["Page.stopScreencast"], "the new screencast was stopped too"


def test_a_close_during_a_start_that_fails_leaves_no_flag_for_the_next_start():
    """The start fails with a close pending: nothing runs, nothing is posted, and the flag is gone, so the next start is not
    cancelled by a close that was over."""
    engine = HeldEngine(outcome="error")
    page, up = _page(engine)
    start = start_held(page, engine)
    closing = Call(page._stop_screencast)
    closing.start()
    closing.ended()
    engine.release.set()
    start.ended()
    assert isinstance(start.error, ProtocolError), start.error
    assert not page._screencast_stop_pending and not page._screencast_starting
    engine.outcome, engine.hold = "reply", False
    assert page.op_screencast_start(START) == {}
    assert page._screencast_id == "cast-1"
    assert engine.stopped == [] and engine.stop_commands() == []
