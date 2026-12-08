"""A route does not turn the context's cache off: the server sends the interception command and no cache command.

Playwright upstream pairs the two in `doUpdateRequestInterception`
(`packages/playwright-core/src/server/firefox/ffBrowser.ts`, v1.61.0 line 351):
`Browser.setRequestInterception` and `Browser.setCacheDisabled` carry the same
flag. This server sent both until 0.62.0, and the second one is read by every
site the context visits: with the cache off the engine loads each request with
LOAD_BYPASS_CACHE, which puts `Pragma: no-cache` and `Cache-Control: no-cache`
on it (measured on the published 0.62.0, 2026-12-08: the document and each of
its resources, at every load of a page that existed when the route was set). A
Firefox sends those headers only for a forced reload. What the pages then ask
the network is tests/test_a_context_route_leaves_the_cache_on_e2e.py.
"""
from __future__ import annotations

import pytest

from invisible_core.juggler.connection import EventListeners
from invisible_playwright._juggler.server import (
    BrowserContextDispatcher, BrowserDispatcher, Server,
)
from _browser_census import closes_with_the_test


class _Engine(EventListeners):
    """Records every command the server sends."""

    def __init__(self):
        super().__init__()
        closes_with_the_test(self)
        self.sent = []

    def startup_send(self, method, params=None):
        return self.send(method, params, timeout=None)

    def send(self, method, params=None, session=None, timeout=30.0):
        self.sent.append((method, params))
        return {}


def _context(context_id="C1"):
    engine = _Engine()
    browser = BrowserDispatcher(Server(), None, engine, "151.0", session_seed=1)
    context = BrowserContextDispatcher(browser.server, browser, {}, context_id)
    browser.contexts.append(context)
    return engine, context


def _flags(engine, command):
    return [p for m, p in engine.sent if m == command]


def _cache_commands(engine):
    return [(m, p) for m, p in engine.sent if "cache" in m.lower()]


@pytest.mark.unit
def test_a_route_intercepts_its_context_and_sends_no_cache_command():
    engine, context = _context("C1")

    context.op_set_interception({"patterns": [{"glob": "**/*"}]})

    assert _flags(engine, "Browser.setRequestInterception") == [
        {"browserContextId": "C1", "enabled": True}]
    assert _cache_commands(engine) == [], (
        "a route sent a cache command: %r" % _cache_commands(engine))


@pytest.mark.unit
def test_the_last_route_gone_sends_no_cache_command_either():
    engine, context = _context("C1")
    context.op_set_interception({"patterns": [{"glob": "**/*"}]})
    engine.sent.clear()

    context.op_set_interception({"patterns": []})

    assert _flags(engine, "Browser.setRequestInterception") == [
        {"browserContextId": "C1", "enabled": False}]
    assert _cache_commands(engine) == [], (
        "the end of the routes sent a cache command: %r"
        % _cache_commands(engine))


@pytest.mark.unit
def test_the_default_context_is_addressed_by_absence():
    engine, context = _context(None)

    context.op_set_interception({"patterns": [{"glob": "**/*"}]})

    assert _flags(engine, "Browser.setRequestInterception") == [
        {"enabled": True}]
    assert _cache_commands(engine) == []
