"""The screencast's frame / acknowledgement path, with no browser: a fake engine
that keeps the engine's own flow control, a reader thread shaped like
`invisible_core.juggler.connection.Connection`, and the shipped `PageDispatcher`
between them.

⛔ WHY THIS FILE EXISTS. The engine lets ONE frame be in flight until the
wrapper acknowledges it (`kMaxFramesInFlight = 1` in nsScreencastService.cpp,
and the heartbeat only repeats a frame when nothing is in flight). So a frame
the wrapper receives and does not acknowledge ends the stream for good: no
more frames, no error, `page.screencast.start(on_frame=...)` returned and
nothing ever arrives. That is an intermittency by construction, and it has
exactly one trigger on this side: a frame handled while `_screencast_id` is
still None.

`op_screencast_start` set the id AFTER `send("Page.startScreencast")` returned.
The reader thread wakes the caller on the reply and carries on reading, so a
frame sitting behind the reply in the pipe is handled by the reader while the
caller has not yet run its next line: the handler saw no id, dropped the frame
without an ack, and the engine waited for that ack forever.

The tests below drive that ordering on purpose (a frame right behind the
reply is the engine's WORST timing, and the real engine produces it whenever
the capture is already done by the time the reply is read) and then run many
start / stop cycles in several threads with random delays between the reply
and the frame, and random stops in the middle of a frame.

Known-bad, run before this file was trusted: set `_screencast_id` after `send`
returns as it was, or read it outside `_screencast_lock` in
`PageDispatcher._on_screencast_frame` -> every test that says "stall" goes red;
hand the frame held during a start up AFTER the lock is let go in
`op_screencast_start` -> the test that says "early" goes red.

No test here waits a fixed time for an outcome: each waits for the event the
product promises (a frame reached the client, a reply was delivered, a barrier
command came back through the engine and the reader). The `_wait_for`
and `wait()` calls have a generous ceiling that only turns a hang into a failure
naming what was awaited.
"""
from __future__ import annotations

import queue
import random
import threading
import time
from types import SimpleNamespace

import pytest

from invisible_core.juggler.connection import EventListeners


class FakeEngine(EventListeners):
    """The engine's screencast and the Connection around it, in two threads.

    The engine side keeps the real rules:
      * one session per page, its id fresh on every start;
      * a frame is produced only while NOTHING is in flight, and counts as in
        flight until an ack that names the CURRENT session arrives;
      * after a stop no frame is produced for the old session;
      * the reply to a command is written before any frame that follows it.
    The connection side keeps the real shape: `send` waits on an Event that the
    READER thread sets, and the reader goes straight on to the next message.
    """

    def __init__(self, frame_delay=0.0):
        EventListeners.__init__(self)
        self.page = None
        self.frame_delay = frame_delay
        self.commands = queue.Queue()
        self.output = queue.Queue()
        self._pending = {}
        self._next_id = 0
        self._lock = threading.Lock()
        self.session_number = 0
        self.active = None
        self.in_flight = 0
        self.not_before = 0.0
        self.frames_sent = 0
        self.acks_accepted = 0
        self.acks_ignored = 0
        # Every ack the client posted, in order, and where the reader stood
        # when it delivered the reply to the last `Page.stopScreencast`
        # (the number of posts and what `snapshot()` counted at that moment).
        self.posts = []
        self.snapshot = lambda: None
        self.stop_mark = None
        self.frames_delivered = 0
        self._stop_ids = set()
        self.errors = []
        self._closing = False
        self._engine = threading.Thread(target=self._engine_loop, daemon=True)
        self._reader = threading.Thread(target=self._reader_loop, daemon=True)
        self._engine.start()
        self._reader.start()

    # -- Connection side ------------------------------------------------------
    def send(self, method, params=None, session=None, timeout=30):
        with self._lock:
            self._next_id += 1
            msg_id = self._next_id
            ready = threading.Event()
            box = []
            self._pending[msg_id] = (ready, box)
            if method == "Page.stopScreencast":
                self._stop_ids.add(msg_id)
        self.commands.put((msg_id, method, params or {}))
        if not ready.wait(10):
            raise TimeoutError("%s: no reply" % method)
        return box[0]

    def post(self, method, params=None, session=None):
        with self._lock:
            self._next_id += 1
            msg_id = self._next_id
            self.posts.append((method, params))
            if method == "Page.stopScreencast":
                self._stop_ids.add(msg_id)
        self.commands.put((msg_id, method, params or {}))

    def acks_posted(self):
        return sum(1 for method, _ in list(self.posts)
                   if method == "Page.screencastFrameAck")

    def barrier(self):
        """A no-op command that goes through the engine's command queue and
        whose reply goes through the reader: when it returns, everything the
        client posted before it has been counted and everything the engine
        had already written has been handled. What the reader posts WHILE it
        is handled is behind the barrier, so a second one settles that too."""
        self.send("Test.barrier")

    def _reader_loop(self):
        while True:
            item = self.output.get()
            if item is None:
                return
            kind, a, b = item
            try:
                if kind == "reply":
                    with self._lock:
                        entry = self._pending.pop(a, None)
                    if a in self._stop_ids:
                        self.stop_mark = (len(self.posts), self.snapshot())
                    if entry is not None:
                        entry[1].append(b)
                        entry[0].set()
                else:
                    self.page._on_juggler_event(a, b)
                    if a == "Page.screencastFrame":
                        # Counted when the page's handler has RETURNED: a frame
                        # it took and acknowledged has its ack in `posts` by now.
                        self.frames_delivered += 1
            except Exception as failure:  # the real reader records and carries on
                self.errors.append(repr(failure))

    # -- engine side ----------------------------------------------------------
    def _engine_loop(self):
        while not self._closing:
            try:
                msg_id, method, params = self.commands.get(timeout=0.0003)
            except queue.Empty:
                self._maybe_frame()
                continue
            if method == "Page.startScreencast":
                if self.active is not None:
                    self.output.put(("reply", msg_id, {"error": "already running"}))
                    continue
                self.session_number += 1
                self.active = "cast-%d" % self.session_number
                self.in_flight = 0
                self.not_before = time.monotonic() + self.frame_delay
                self.output.put(("reply", msg_id, {"screencastId": self.active}))
            elif method == "Page.stopScreencast":
                self.active = None
                self.output.put(("reply", msg_id, {}))
            elif method == "Test.barrier":
                self.output.put(("reply", msg_id, {}))
            elif method == "Page.screencastFrameAck":
                if self.active is not None and params.get("screencastId") == self.active:
                    if self.in_flight:
                        self.in_flight -= 1
                    self.acks_accepted += 1
                    self.not_before = 0.0
                else:
                    self.acks_ignored += 1
            self._maybe_frame()

    def _maybe_frame(self):
        if (self.active is not None and self.in_flight < 1
                and time.monotonic() >= self.not_before):
            self.in_flight += 1
            self.frames_sent += 1
            self.output.put(("event", "Page.screencastFrame", {
                "data": "/9j/ZmFrZQ==", "deviceWidth": 640, "deviceHeight": 480,
                "timestamp": time.time()}))

    def close(self):
        self._closing = True
        self.output.put(None)
        self._engine.join(2)
        self._reader.join(2)


def _page(engine):
    from invisible_playwright._juggler.server import JugglerServer, PageDispatcher
    server = JugglerServer()
    up = []
    server.attach(type("R", (), {"emit_message": lambda self, m: up.append(m)})())
    page = object.__new__(PageDispatcher)
    page.server = server
    page.guid = "page@1"
    page.session = "session-1"
    page.disposed = False
    page._screencast_id = None
    page._screencast_lock = threading.Lock()
    page._screencast_starting = False
    page._screencast_early = None
    page._screencast_stop_pending = False
    page._screencast_changed = threading.Condition(page._screencast_lock)
    page.context = SimpleNamespace(browser=SimpleNamespace(conn=engine))
    engine.page = page
    return page, up


def _frames(up):
    return [m for m in up if m.get("method") == "screencastFrame"]


def _wait_for(predicate, seconds):
    """Wait for something that is going to happen. EVERY CEILING IN THIS FILE
    (30 s, 10 s) is only a guard against a hang: when it runs out the test
    fails saying what it was waiting for, and it never decides an outcome by
    speed. What decides an outcome is the engine's state, read behind the
    barriers."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.0005)
    return predicate()


START = {"sendFrames": True, "record": False}


def test_a_frame_right_behind_the_start_reply_is_acknowledged_not_dropped():
    """The ordering, written out: the reply to `Page.startScreencast` and then,
    before the caller has run its next line, the first frame. Nothing is
    random here: the frame is delivered from inside `send`, after the reply
    exists and before `send` returns, which is the interleaving the reader
    thread produces when the caller is slow to wake.

    On the old code the frame found no id, was dropped, and was not acked: the
    engine's single in-flight slot stayed taken and no frame ever came again.
    """
    posted = []

    class Conn(EventListeners):
        page = None

        def send(self, method, params=None, session=None, timeout=30):
            if method == "Page.startScreencast":
                # The reply is decided; the reader hands the frame behind it
                # to the page before the caller's thread runs again.
                self.page._on_juggler_event("Page.screencastFrame", {
                    "data": "/9j/ZmFrZQ==", "deviceWidth": 1270,
                    "deviceHeight": 922, "timestamp": 1.5})
                return {"screencastId": "cast-1"}
            return {}

        def post(self, method, params=None, session=None):
            posted.append((method, params, session))

    conn = Conn()
    page, up = _page(conn)
    conn.page = page

    page.op_screencast_start(START)

    assert posted == [("Page.screencastFrameAck", {"screencastId": "cast-1"},
                       "session-1")], (
        "the first frame arrived while the start was being answered and was "
        "never acknowledged: the engine keeps one frame in flight until it is, "
        "so this stream is over before it began (%r)" % (posted,))
    frames = _frames(up)
    assert len(frames) == 1 and frames[0]["params"]["viewportWidth"] == 1270


def test_start_with_the_frame_behind_the_reply_never_stalls_200_times():
    """Many cycles, several threads, random gaps between reply and frame.

    A stall is a state, not a speed: a frame the page RECEIVED and never
    ACKNOWLEDGED, which with the engine's own flow control keeps its single
    in-flight slot taken for ever. After `start` returned and two barriers
    (everything the engine wrote has been handled by the reader), every frame
    the page's handler took has its ack posted, or has not been delivered yet.
    Only once that holds does the cycle wait for three frames, an event that
    has to come, with a guard ceiling.
    """
    cycles_per_thread, threads = 50, 4  # 200 cycles
    stalls = []
    errors = []
    lock = threading.Lock()

    def worker(seed):
        rng = random.Random(seed)
        engine = FakeEngine()
        page, up = _page(engine)
        try:
            for cycle in range(cycles_per_thread):
                engine.frame_delay = rng.choice((0.0, 0.0, 0.0002, 0.001, 0.004))
                before = len(_frames(up))
                delivered_before = engine.frames_delivered
                acks_before = engine.acks_posted()
                page.op_screencast_start(START)
                engine.barrier()
                engine.barrier()
                # Read in this order: the frames handled first, the acks after
                # (acks only grow), so a handled frame without its ack cannot
                # be mistaken for one still on its way.
                handled = engine.frames_delivered - delivered_before
                acked = engine.acks_posted() - acks_before
                if handled > acked:
                    with lock:
                        stalls.append((seed, cycle, engine.frame_delay, handled, acked))
                else:
                    got = _wait_for(lambda: len(_frames(up)) - before >= 3, 10)
                    if not got:
                        with lock:
                            stalls.append((seed, cycle, engine.frame_delay,
                                           "no third frame", len(_frames(up)) - before))
                page.op_screencast_stop({})
            with lock:
                errors.extend(engine.errors)
        finally:
            engine.close()

    pool = [threading.Thread(target=worker, args=(1000 + n,)) for n in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join(120)
    assert not any(t.is_alive() for t in pool)
    assert not errors, errors
    assert not stalls, (
        "%d of %d start cycles stalled: (seed, cycle, frame delay, frames the "
        "page handled, acks it posted) - a frame received and never "
        "acknowledged ends the stream: %r" % (len(stalls), cycles_per_thread * threads,
                                      stalls[:5]))


def test_stop_in_the_middle_of_a_frame_leaves_nothing_behind():
    """Stop at a varying moment relative to the frame: the id is gone when stop
    returns, no frame reaches the client and no ack goes out after the reader
    delivered the reply to the stop (the engine marks that moment), every ack
    the client posted is counted by the engine once the barriers have drained
    the pipe both ways, and nothing raised on the reader thread.

    The moment of the stop is chosen by how many frames the engine has
    produced when it is sent (0 to 3, so the stop falls anywhere from before
    the first frame to behind the third), not by a pause: the crossing with
    the reader is up to the threads, which is the point."""
    rng = random.Random(7)
    engine = FakeEngine()
    page, up = _page(engine)
    engine.snapshot = lambda: len(_frames(up))
    try:
        for cycle in range(200):
            engine.frame_delay = rng.choice((0.0, 0.0002, 0.001))
            target = engine.frames_sent + rng.choice((0, 1, 1, 2, 3))
            page.op_screencast_start(START)
            assert _wait_for(lambda: engine.frames_sent >= target, 10), (
                "cycle %d: the engine never produced frame %d (it produced %d)"
                % (cycle, target, engine.frames_sent))
            engine.stop_mark = None
            page.op_screencast_stop({})
            assert page._screencast_id is None
            mark = engine.stop_mark
            assert mark is not None, (
                "cycle %d: the stop returned and the reader had not delivered "
                "the engine's reply to it" % cycle)
            # Whatever was behind the stop in the pipe is dropped by the page.
            engine.barrier()
            engine.barrier()
            posts_then, frames_then = mark
            assert len(engine.posts) == posts_then, (
                "cycle %d: %d ack(s) went out after the reader delivered the "
                "reply to the stop" % (cycle, len(engine.posts) - posts_then))
            assert len(_frames(up)) == frames_then, (
                "cycle %d: a frame reached the client after the reader "
                "delivered the reply to the stop" % cycle)
            assert engine.acks_accepted + engine.acks_ignored == len(engine.posts), (
                "cycle %d: the engine counted %d acks of the %d the client "
                "posted" % (cycle, engine.acks_accepted + engine.acks_ignored,
                            len(engine.posts)))
        assert not engine.errors, engine.errors
        # Stopping twice stays a no-op.
        assert page.op_screencast_stop({}) is None
    finally:
        engine.close()


class _WatchedLock:
    """A lock that says when a thread starts waiting for it while it is held."""

    def __init__(self, contended):
        self._lock = threading.Lock()
        self._contended = contended

    def acquire(self, blocking=True, timeout=-1):
        if self._lock.locked():
            self._contended.set()
        return self._lock.acquire(blocking, timeout)

    def release(self):
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


def test_a_stop_while_the_early_frame_is_handed_up_returns_after_its_ack():
    """The frame that arrives while the start is being answered is handed up
    by the start's own thread once the id is in. A stop on another worker
    thread (the client's operations run on four) in the middle of that must not
    return before the frame and its ack are out: after the stop returns the
    client has had its last frame and the engine its last ack.

    Ordered by events, no timing. Thread A starts; the engine's reply to the
    start has the frame right behind it (as in the first test); the client's
    `emit_message` holds the frame on a gate. When A is in the gate, thread B
    stops. The gate opens when B has returned OR when B is waiting on the
    page's lock (the product holding the stop until the frame is out); it
    cannot open earlier, so the order the log shows is the product's.

    On the old code B takes the lock A had let go, clears the id and returns
    while A is still in the gate: the log is stop, frame, ack.
    """
    log = []
    log_lock = threading.Lock()

    def note(what):
        with log_lock:
            log.append(what)

    # Every ceiling below (30 s) is only a guard against a hang: if it runs out
    # the test fails saying what it waited for, and it never decides an outcome
    # by speed (see `_wait_for`).
    in_the_gate = threading.Event()
    open_gate = threading.Event()
    stop_is_over_or_waiting = threading.Event()

    class Client:
        def emit_message(self, message):
            if message.get("method") == "screencastFrame":
                in_the_gate.set()
                assert open_gate.wait(30), "nobody opened the gate"
                note("frame")

    class Conn(EventListeners):
        page = None

        def send(self, method, params=None, session=None, timeout=30):
            if method == "Page.startScreencast":
                self.page._on_juggler_event("Page.screencastFrame", {
                    "data": "/9j/ZmFrZQ==", "deviceWidth": 640,
                    "deviceHeight": 480, "timestamp": 1.5})
                return {"screencastId": "cast-1"}
            return {}

        def post(self, method, params=None, session=None):
            if method == "Page.screencastFrameAck":
                note("ack")

    conn = Conn()
    page, up = _page(conn)
    conn.page = page
    page.server.attach(Client())
    page._screencast_lock = _WatchedLock(stop_is_over_or_waiting)
    page._screencast_changed = threading.Condition(page._screencast_lock)

    failures = []

    def run(name, call):
        try:
            call()
        except BaseException as failure:  # reported below, with the log
            failures.append((name, repr(failure)))

    def stopper():
        page.op_screencast_stop({})
        note("stop returned")
        stop_is_over_or_waiting.set()

    a = threading.Thread(target=run, args=("start", lambda: page.op_screencast_start(START)))
    b = threading.Thread(target=run, args=("stop", stopper))
    a.start()
    try:
        assert in_the_gate.wait(30), "the early frame never reached the client"
        b.start()
        assert stop_is_over_or_waiting.wait(30), (
            "the stop neither returned nor waited for the page's lock")
    finally:
        open_gate.set()
        a.join(30)
        if b.ident is not None:
            b.join(30)
    assert not a.is_alive() and not b.is_alive(), "a thread never finished"
    assert not failures, failures
    assert "stop returned" in log and "ack" in log, log
    assert log.index("ack") < log.index("stop returned"), (
        "the stop returned before the ack of the frame held during the start: "
        "the frame and its ack went out after the stop was over (%r)" % (log,))
    assert log == ["frame", "ack", "stop returned"], log


def test_a_failed_start_does_not_leave_the_page_waiting_for_a_start():
    """If the engine refuses the start, the page is back to "no screencast":
    the next start is accepted and a frame meanwhile is not held for ever."""
    class Refusing(EventListeners):
        def __init__(self):
            EventListeners.__init__(self)
            self.refuse = True
            self.posted = []

        def send(self, method, params=None, session=None, timeout=30):
            if method == "Page.startScreencast":
                if self.refuse:
                    raise RuntimeError("invalid screencast size")
                return {"screencastId": "cast-2"}
            return {}

        def post(self, method, params=None, session=None):
            self.posted.append(method)

    conn = Refusing()
    page, up = _page(conn)
    with pytest.raises(RuntimeError):
        page.op_screencast_start(START)
    assert page._screencast_id is None and not page._screencast_starting
    page._on_juggler_event("Page.screencastFrame", {"data": "x"})
    assert not _frames(up) and not conn.posted
    conn.refuse = False
    page.op_screencast_start(START)
    assert page._screencast_id == "cast-2"


def test_closing_a_page_with_a_running_screencast_stops_it_once():
    """`_detach_listeners` asks the engine to stop a running screencast, once,
    and nothing comes after: no frame reaches the client and no ack goes out
    once the reader has delivered the engine's reply to that stop (the engine
    marks the moment). The barriers drain the pipe both ways instead of a
    pause."""
    engine = FakeEngine()
    page, up = _page(engine)
    engine.snapshot = lambda: len(_frames(up))
    try:
        page.lifecycle = SimpleNamespace(detach=lambda: None)
        page.injected = SimpleNamespace(detach=lambda: None)
        page.op_screencast_start(START)
        assert _wait_for(lambda: len(_frames(up)) >= 1, 30), "no frame ever arrived"
        page._detach_listeners()
        assert page._screencast_id is None
        engine.barrier()
        engine.barrier()
        assert engine.active is None, "the engine was not asked to stop"
        stops = [m for m, _ in engine.posts if m == "Page.stopScreencast"]
        assert len(stops) == 1, "the stop was asked %d times" % len(stops)
        assert engine.stop_mark is not None, "the reader never delivered the reply to the stop"
        posts_then, frames_then = engine.stop_mark
        assert len(engine.posts) == posts_then, "an ack went out after the stop"
        assert len(_frames(up)) == frames_then, "a frame reached the client after the stop"
        assert not engine.errors, engine.errors
    finally:
        engine.close()
