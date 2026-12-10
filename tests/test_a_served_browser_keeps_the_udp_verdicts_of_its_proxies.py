"""A served browser measures the exit of a proxy endpoint once, and keeps it for its own life.

The core waits for the whole exit of a proxy (the addresses a site sees through it and, for SOCKS5, the final UDP verdict) before the proxy
is declared to the engine, and a browser keeps the exits per endpoint of ANY kind of proxy (`invisible_core._udp_exit.ExitCache`, one per
core `Browser`). The wrapper's served browser (`BrowserDispatcher`) is that browser for the contexts of its clients, so it keeps ONE cache
and passes it on every context proxy: the first context given an endpoint pays the wait, the later ones reuse the exit, and a second
served browser starts with nothing of the first one's.

No network and no engine: the measurement is a fake that counts its calls, and the connection records the commands. The zone and the
language of these contexts are written by the caller: the subject here is the cache, not what the exit decides (see
`test_a_context_with_a_proxy_of_its_own_follows_the_exit_of_that_proxy.py`).
"""
from __future__ import annotations

import pytest

from invisible_core import _geo
from invisible_core.juggler.connection import EventListeners
from invisible_playwright._juggler.server import BrowserDispatcher, Server
from _browser_census import closes_with_the_test
from _lab_egress import an_exit

pytestmark = pytest.mark.unit

PROXY = {"server": "socks5://192.0.2.10:1080", "username": "u", "password": "p"}
OTHER = {"server": "socks5://192.0.2.11:1080", "username": "u", "password": "p"}
#: What the caller writes for a context here, so that no geoip lookup is made (the addresses are of the documentation range).
WRITTEN = {"timezoneId": "Europe/Rome", "locale": "it-IT"}


class _Connection(EventListeners):
    def __init__(self):
        super().__init__()
        closes_with_the_test(self)
        self.sent = []

    def startup_send(self, method, params=None):
        return self.send(method, params, timeout=None)

    def send(self, method, params=None, session=None, timeout=30):
        self.sent.append((method, params))
        return {"browserContextId": "CTX"}


class _Measurements:
    """The fake of `_geo.measure_exit`: the exit the core would measure through the proxy, counted per endpoint."""

    def __init__(self, exit=None):
        self.exit = exit if exit is not None else an_exit(verdict="coherent")
        self.calls = []

    def __call__(self, proxy=None, stun_servers=(), **kw):
        self.calls.append(proxy["server"])
        return self.exit


@pytest.fixture()
def measured(monkeypatch):
    fake = _Measurements()
    monkeypatch.setattr(_geo, "measure_exit", fake)
    return fake


def _served_browser():
    return BrowserDispatcher(Server(), None, _Connection(), "151.0")


def _context_proxy_commands(browser, proxy):
    browser.conn.sent.clear()
    browser._apply_context_options("CTX", dict(WRITTEN, proxy=dict(proxy)))
    return [p for m, p in browser.conn.sent if m == "Browser.setContextProxy"]


def test_two_contexts_of_one_served_browser_given_one_endpoint_measure_it_once(measured):
    browser = _served_browser()
    first = _context_proxy_commands(browser, PROXY)
    second = _context_proxy_commands(browser, PROXY)
    assert [c["udp"] for c in first + second] == ["coherent", "coherent"]
    assert measured.calls == [PROXY["server"]], "one cache, one exit: the second context measured again"


def test_another_endpoint_of_the_same_served_browser_is_measured_of_its_own(measured):
    browser = _served_browser()
    _context_proxy_commands(browser, PROXY)
    _context_proxy_commands(browser, OTHER)
    _context_proxy_commands(browser, OTHER)
    assert measured.calls == [PROXY["server"], OTHER["server"]]


def test_two_served_browsers_do_not_share_a_cache(measured):
    from invisible_core._udp_exit import ExitCache      # the name of the core 74, imported where it is used
    one, other = _served_browser(), _served_browser()
    assert isinstance(one.exit_cache, ExitCache) and isinstance(other.exit_cache, ExitCache)
    assert one.exit_cache is not other.exit_cache
    _context_proxy_commands(one, PROXY)
    _context_proxy_commands(other, PROXY)
    assert measured.calls == [PROXY["server"], PROXY["server"]], "the second browser reused an exit of the first"


def test_a_context_proxy_command_carries_the_verdict_the_cache_holds(monkeypatch):
    """The cache holds the whole exit (core 74): the command carries its UDP verdict and its IPv6, and nothing is measured."""
    def nothing_is_measured(proxy=None, stun_servers=(), **kw):
        raise AssertionError("the cache held the exit: nothing is measured")
    monkeypatch.setattr(_geo, "measure_exit", nothing_is_measured)
    browser = _served_browser()
    browser.exit_cache.remember(PROXY, an_exit(verdict="no", v6="3fff:0:1:2::abcd"))
    command, = _context_proxy_commands(browser, PROXY)
    assert command["udp"] == "no" and command["v6"] is True and command["browserContextId"] == "CTX"


def test_a_verdict_that_could_not_be_compared_is_declared_unmeasured_and_not_kept(monkeypatch):
    """An exit that saw no address (the relay was silent, no echo answered) has no verdict to compare with: the command declares `unmeasured`, and
    the exit says nothing of the proxy, so the next context asks again (the core keeps only an exit that SAW an address)."""
    from invisible_core._exit import Exit, UdpProbe
    fake = _Measurements(Exit(None, None, None, UdpProbe("silent"), RuntimeError("no echo answered")))
    monkeypatch.setattr(_geo, "measure_exit", fake)
    browser = _served_browser()
    assert [c["udp"] for c in _context_proxy_commands(browser, PROXY)] == ["unmeasured"]
    assert [c["udp"] for c in _context_proxy_commands(browser, PROXY)] == ["unmeasured"]
    assert len(fake.calls) == 2, "an exit that saw no address was kept"


def test_an_exit_that_saw_an_address_is_kept_whatever_its_udp_verdict(monkeypatch):
    """The exit is ONE fact (core 74): what a page sees through that proxy (its addresses and its relay) is kept when the exit saw an address, and
    every later context behind the same endpoint declares the same fact without a measurement."""
    fake = _Measurements(an_exit(verdict="unmeasured"))
    monkeypatch.setattr(_geo, "measure_exit", fake)
    browser = _served_browser()
    assert [c["udp"] for c in _context_proxy_commands(browser, PROXY) + _context_proxy_commands(browser, PROXY)] == ["unmeasured"] * 2
    assert fake.calls == [PROXY["server"]]


def test_the_launch_hands_its_verdict_to_the_cache_of_the_browser_it_serves():
    """`op_launch` builds the served browser, then gives its cache the exit the launch's geo step measured for the session's proxy (as the core's
    `launch(exit=)` does for its `Browser`): the first context given that endpoint measures nothing. The cache keeps an exit that saw an address and
    only that."""
    import inspect

    from invisible_core._udp_exit import ExitCache
    from invisible_playwright._juggler import server
    source = inspect.getsource(server.BrowserTypeDispatcher.op_launch)
    assert 'browser.exit_cache.remember(params["proxy"], launch_exit)' in source
    assert source.index("browser = (self.browser_class or BrowserDispatcher)(") < source.index("exit_cache.remember(")
    assert source.index("exit_cache.remember(") < source.index('return {"browser": browser.channel}')
    cache = ExitCache()
    cache.remember(PROXY, an_exit(verdict="coherent"))
    cache.remember(OTHER, an_exit(verdict="unmeasured", v4=None))
    assert cache.exit_for(PROXY, lambda: pytest.fail("measured")).udp_verdict == "coherent"
    assert cache.key(OTHER) not in cache._exits, "an exit that saw no address is not kept"


# the wait is paid off the loop ------------------------------------------------------------------------------------
def test_a_context_proxy_that_is_being_measured_holds_up_no_other_command_of_the_browser(monkeypatch):
    """The core WAITS for the exit (about 11 s for a first SOCKS5 endpoint) inside `new_context(proxy=...)`. That call is
    answered by a worker of the transport (`InProcessTransport._work`), never by the asyncio loop that carries every
    command of the client: while a first context's measurement is held, a second `new_context` of the same browser is
    answered. Red if the wait ran on the loop (it would never come back to read the second command)."""
    import asyncio
    import threading

    from invisible_playwright._juggler.transport import InProcessTransport

    entered, release = threading.Event(), threading.Event()

    def held(proxy=None, stun_servers=(), **kw):
        entered.set()
        # Bounded, so that a wait that blocks the loop fails this test instead of hanging it.
        assert release.wait(8), "the measurement was never released"
        return an_exit(verdict="coherent")
    monkeypatch.setattr(_geo, "measure_exit", held)

    async def scenario():
        server = Server()
        transport = InProcessTransport(asyncio.get_running_loop(), server)
        replies = {}
        got = {1: asyncio.Event(), 2: asyncio.Event()}

        def on_message(message):
            if message.get("id") in got:
                replies[message["id"]] = message
                got[message["id"]].set()
        transport.on_message = on_message
        await transport.connect()
        browser = BrowserDispatcher(server, None, _Connection(), "151.0")
        try:
            transport.send({"id": 1, "guid": browser.guid, "method": "newContext", "params": dict(WRITTEN, proxy=dict(PROXY))})
            await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(None, entered.wait, 8), 10)
            assert entered.is_set(), "the first context's measurement never began"
            transport.send({"id": 2, "guid": browser.guid, "method": "newContext", "params": {}})
            try:
                await asyncio.wait_for(got[2].wait(), 5)
            finally:
                release.set()
            await asyncio.wait_for(got[1].wait(), 10)
        finally:
            release.set()
            transport.request_stop()
            await asyncio.wait_for(transport.wait_until_stopped(), 30)
        return replies

    replies = asyncio.run(scenario())
    assert "error" not in replies[2] and "error" not in replies[1], replies
    assert replies[1]["result"]["context"]["guid"] != replies[2]["result"]["context"]["guid"]


def test_four_or_more_proxied_contexts_waiting_at_once_leave_the_workers_free(monkeypatch):
    """A scraping client opens several proxied contexts together. Each waits for its proxy's verdict; none may hold one of the
    transport's four workers (`InProcessTransport.WORKERS`), or the next command of that client waits behind the measurements.
    Five measurements are held at once and a sixth command, a context without a proxy, is answered; then all are released and all six
    get replies, and no thread of the waiting is left after the stop. Red when the wait holds the worker that took the command."""
    import asyncio
    import threading
    import time

    from invisible_playwright._juggler.transport import InProcessTransport

    ENDPOINTS = 5
    started = threading.Semaphore(0)
    release = threading.Event()

    def held(proxy=None, stun_servers=(), **kw):
        started.release()
        assert release.wait(20), "the measurement was never released"
        return an_exit(verdict="coherent")
    monkeypatch.setattr(_geo, "measure_exit", held)

    def entered_count():
        count = 0
        while started.acquire(blocking=False):
            count += 1
        return count

    async def scenario():
        loop = asyncio.get_running_loop()
        server = Server()
        transport = InProcessTransport(loop, server)
        got = {n: asyncio.Event() for n in range(1, ENDPOINTS + 2)}
        replies = {}

        def on_message(message):
            if message.get("id") in got:
                replies[message["id"]] = message
                got[message["id"]].set()
        transport.on_message = on_message
        await transport.connect()
        browser = BrowserDispatcher(server, None, _Connection(), "151.0")
        began = 0
        try:
            for n in range(1, ENDPOINTS + 1):
                proxy = {"server": "socks5://192.0.2.%d:1080" % (20 + n), "username": "u", "password": "p"}
                transport.send({"id": n, "guid": browser.guid, "method": "newContext", "params": dict(WRITTEN, proxy=proxy)})
            # Wait for as many as can begin (all five, when none holds a worker), then send the other command.
            deadline = time.monotonic() + 3
            while began < ENDPOINTS and time.monotonic() < deadline:
                began += entered_count()
                await asyncio.sleep(0.02)
            transport.send({"id": ENDPOINTS + 1, "guid": browser.guid, "method": "newContext", "params": {}})
            try:
                await asyncio.wait_for(got[ENDPOINTS + 1].wait(), 4)
                sixth_answered_while_held = True
            except asyncio.TimeoutError:
                sixth_answered_while_held = False
            release.set()
            for n in got:
                await asyncio.wait_for(got[n].wait(), 20)
        finally:
            release.set()
            transport.request_stop()
            await asyncio.wait_for(transport.wait_until_stopped(), 30)
        return began, sixth_answered_while_held, replies

    began, sixth_answered_while_held, replies = asyncio.run(scenario())
    assert sixth_answered_while_held, "the sixth command waited behind the measurements (%d began)" % began
    assert began == ENDPOINTS
    assert sorted(replies) == list(range(1, ENDPOINTS + 2))
    assert not [m for m in replies.values() if "error" in m], replies
    assert len({m["result"]["context"]["guid"] for m in replies.values()}) == ENDPOINTS + 1
    for t in [t for t in threading.enumerate() if t.name == "invpw-answer-later"]:
        t.join(5)        # the server has seen its work end; the thread is a moment from its last line
    assert not [t for t in threading.enumerate() if t.name == "invpw-answer-later"], "a thread of the waiting is left"


def test_a_proxied_context_whose_wait_fails_is_answered_with_the_error_and_leaves_no_context(monkeypatch):
    """An answer that comes later still ends: a failure of the work is the client's error reply, with the client's id."""
    import asyncio

    from invisible_playwright._juggler.transport import InProcessTransport

    def broken(proxy=None, stun_servers=(), **kw):
        raise RuntimeError("the measurement broke")
    monkeypatch.setattr(_geo, "measure_exit", broken)

    async def scenario():
        server = Server()
        transport = InProcessTransport(asyncio.get_running_loop(), server)
        done, replies = asyncio.Event(), {}

        def on_message(message):
            if message.get("id") == 7:
                replies[7] = message
                done.set()
        transport.on_message = on_message
        await transport.connect()
        conn = _Connection()
        browser = BrowserDispatcher(server, None, conn, "151.0")
        try:
            transport.send({"id": 7, "guid": browser.guid, "method": "newContext", "params": dict(WRITTEN, proxy=dict(PROXY))})
            await asyncio.wait_for(done.wait(), 10)
        finally:
            transport.request_stop()
            await asyncio.wait_for(transport.wait_until_stopped(), 30)
        return replies[7], conn

    reply, conn = asyncio.run(scenario())
    assert "result" not in reply and "the measurement broke" in reply["error"]["error"]["message"]
    assert [m for m, _ in conn.sent if m == "Browser.removeBrowserContext"], "the context made before the failure was left"


def test_the_exit_of_the_launch_reaches_the_cache_of_the_served_browser_whole_and_its_verdict_is_declared(monkeypatch):
    """The exit the launcher measured travels in the prefs as ONE fact (`EXIT_PREF`): the proxy of the launch is declared with the verdict that exit
    derives, and a context given the SAME proxy shows that same exit with no measurement (the cache of the served browser has it)."""
    import json

    from invisible_playwright._juggler import server as module
    from invisible_playwright._juggler.server import COMPOSED_PREF, EXIT_PREF, BrowserTypeDispatcher, JugglerServer
    exit = an_exit(verdict="no", v6="3fff:0:1:2::abcd")
    monkeypatch.setattr(_geo, "measure_exit", lambda *a, **k: pytest.fail("the launch's exit was measured again"))
    engine = _Connection()
    seen = {}

    def fake_launch(executable, profile_dir, **kwargs):
        seen.update(kwargs)
        return engine

    monkeypatch.setattr(module.juggler, "launch", fake_launch)
    server = JugglerServer()
    server.attach(type("R", (), {"emit_message": lambda self, m: None})())
    try:
        channel = BrowserTypeDispatcher(server).op_launch({
            "executablePath": "x", "proxy": dict(PROXY),
            "firefoxUserPrefs": {COMPOSED_PREF: True, EXIT_PREF: json.dumps(exit.to_wire())}})
        browser = server.object(channel["browser"]["guid"])
        assert seen["proxy"]["udp"] == "no", "the proxy of the launch is not declared with the verdict of the exit that travelled"
        command, = _context_proxy_commands(browser, PROXY)
        assert command["udp"] == "no" and command["v6"] is True
    finally:
        server.shutdown()
