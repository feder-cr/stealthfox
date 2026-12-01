"""A served browser measures the UDP exit of a proxy endpoint once, and keeps the final verdict for its own life.

The core waits for the FINAL verdict of a SOCKS5 proxy before the proxy is declared to the engine, and a browser keeps
the verdicts per endpoint (`invisible_core._udp_exit.UdpExitCache`, one per core `Browser`). The wrapper's served browser
(`BrowserDispatcher`) is that browser for the contexts of its clients, so it keeps ONE cache and passes it on every
context proxy: the first context given an endpoint pays the wait, the later ones reuse the verdict, and a second served
browser starts with nothing of the first one's.

No network and no engine: the measurement is a fake that counts its calls, and the connection records the commands.
"""
from __future__ import annotations

import pytest

from invisible_core import _udp_exit
from invisible_core._udp_exit import UdpExitCache
from invisible_core.juggler.connection import EventListeners
from invisible_playwright._juggler.server import BrowserDispatcher, Server
from _browser_census import closes_with_the_test

pytestmark = pytest.mark.unit

PROXY = {"server": "socks5://192.0.2.10:1080", "username": "u", "password": "p"}
OTHER = {"server": "socks5://192.0.2.11:1080", "username": "u", "password": "p"}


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
    """The fake of `_udp_exit._measured`: what the core would measure through the proxy, counted per endpoint."""

    def __init__(self, verdict="coherent"):
        self.verdict = verdict
        self.calls = []

    def __call__(self, proxy, udp_stun_servers):
        self.calls.append(proxy["server"])
        return self.verdict, True


@pytest.fixture()
def measured(monkeypatch):
    fake = _Measurements()
    monkeypatch.setattr(_udp_exit, "_measured", fake)
    return fake


def _served_browser():
    return BrowserDispatcher(Server(), None, _Connection(), "151.0")


def _context_proxy_commands(browser, proxy):
    browser.conn.sent.clear()
    browser._apply_context_options("CTX", {"proxy": dict(proxy)})
    return [p for m, p in browser.conn.sent if m == "Browser.setContextProxy"]


def test_two_contexts_of_one_served_browser_given_one_endpoint_measure_it_once(measured):
    browser = _served_browser()
    first = _context_proxy_commands(browser, PROXY)
    second = _context_proxy_commands(browser, PROXY)
    assert [c["udp"] for c in first + second] == ["coherent", "coherent"]
    assert measured.calls == [PROXY["server"]], "one cache, one verdict: the second context measured again"


def test_another_endpoint_of_the_same_served_browser_is_measured_of_its_own(measured):
    browser = _served_browser()
    _context_proxy_commands(browser, PROXY)
    _context_proxy_commands(browser, OTHER)
    _context_proxy_commands(browser, OTHER)
    assert measured.calls == [PROXY["server"], OTHER["server"]]


def test_two_served_browsers_do_not_share_a_cache(measured):
    one, other = _served_browser(), _served_browser()
    assert isinstance(one.udp_exit_cache, UdpExitCache) and isinstance(other.udp_exit_cache, UdpExitCache)
    assert one.udp_exit_cache is not other.udp_exit_cache
    _context_proxy_commands(one, PROXY)
    _context_proxy_commands(other, PROXY)
    assert measured.calls == [PROXY["server"], PROXY["server"]], "the second browser reused a verdict of the first"


def test_a_context_proxy_command_carries_the_verdict_the_cache_holds(monkeypatch):
    def nothing_is_measured(proxy, udp_stun_servers):
        raise AssertionError("the cache held the verdict: nothing is measured")
    monkeypatch.setattr(_udp_exit, "_measured", nothing_is_measured)
    browser = _served_browser()
    browser.udp_exit_cache.remember(PROXY, "no")
    command, = _context_proxy_commands(browser, PROXY)
    assert command["udp"] == "no" and command["browserContextId"] == "CTX"


def test_a_verdict_that_could_not_be_compared_is_declared_unmeasured_and_not_kept(monkeypatch):
    fake = _Measurements("unmeasured")
    monkeypatch.setattr(_udp_exit, "_measured", lambda proxy, servers: (fake(proxy, servers)[0], False))
    browser = _served_browser()
    assert [c["udp"] for c in _context_proxy_commands(browser, PROXY)] == ["unmeasured"]
    assert [c["udp"] for c in _context_proxy_commands(browser, PROXY)] == ["unmeasured"]
    assert len(fake.calls) == 2, "an inconclusive verdict is measured again, never kept"


def test_the_launch_hands_its_verdict_to_the_cache_of_the_browser_it_serves():
    """`op_launch` builds the served browser, then gives its cache the verdict the launch's geo step measured for the
    session's proxy (as the core's `launch` does for its `Browser`): the first context given that endpoint measures nothing."""
    import inspect

    from invisible_playwright._juggler import server
    source = inspect.getsource(server.BrowserTypeDispatcher.op_launch)
    assert 'browser.udp_exit_cache.remember(params["proxy"], udp_exit)' in source
    assert source.index("browser = (self.browser_class or BrowserDispatcher)(") < source.index("udp_exit_cache.remember(")
    assert source.index("udp_exit_cache.remember(") < source.index('return {"browser": browser.channel}')
    cache = UdpExitCache()
    cache.remember(PROXY, "coherent")
    cache.remember(OTHER, "unmeasured")
    assert cache.final_for(PROXY) == "coherent"
    assert UdpExitCache.key(OTHER) not in cache._values, "an unmeasured verdict is not kept"
