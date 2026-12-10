"""A session with no proxy that leaves from an exit with IPv6 declares IPv6 to the engine (no browser).

THE BOUNDARY. A launch measures where it leaves from (the echoes of ``invisible_core._geo``, asked through ``_geo._http_get``) and composes the
environment of the engine from that: ``STEALTHFOX_WEBRTC_NETWORK`` says ``v6=1`` and the /64 of the exit when the exit has IPv6, and ``v6=0`` when it has not.
Before the exit was read as one fact, a direct session declared ``v6=0`` whatever the network said, while the page behind it was reachable over IPv6: the
engine hid an IPv6 the host had, and a page that asked for one saw a network that did not match the exit.

THE TEST, from the network up to where the launch composes the declaration. The network is falsified at ``_geo._http_get`` (the one place both versions of the
core ask through): the echoes of IPv6 answer an address of the documentation range, the others the exit of the lab. The launch then runs as a user's does
(``InvisiblePlaywright.__enter__``: the measurement, the language build, the prefs, the environment) up to the instant it would start the driver, where the
environment it composed is read. No engine runs and nothing leaves the machine. The zone is named (``timezone="America/New_York"``): a session with no proxy derives the address a site sees from the two families and, with IPv6,
it is the IPv6 one, which the GeoIP database of the lab has no record for. The control is an exit with no IPv6, which declares ``v6=0`` in every version:
the test tells "follows the exit" from "always declares IPv6".
"""
from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from _ipv6_documentation import V6_EXIT, V6_PREFIX
from _lab_egress import LAB_EGRESS_IP, use_the_lab_database
from invisible_playwright import launcher

pytestmark = pytest.mark.unit

NETWORK = "STEALTHFOX_WEBRTC_NETWORK"
#: The echoes of the core that answer over IPv6 only (an AAAA record and no A record): the others answer over IPv4.
V6_ECHO_HOSTS = {"api6.ipify.org", "ipv6.icanhazip.com"}


class _Reply:
    """What an echo answers, as the core reads it: the text, and ``raise_for_status`` (nothing to raise)."""

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class _Reached(Exception):
    """The launch got as far as starting the driver: the environment of the engine is composed."""


def _network(host_has_ipv6):
    """The network where the echoes are asked: the exit of the lab over IPv4 and, when ``host_has_ipv6``, an address of 3fff::/20 over IPv6."""
    def http_get(url, proxies=None, timeout=None, **_kwargs):
        host = urlsplit(url).hostname
        if host in V6_ECHO_HOSTS:
            if not host_has_ipv6:
                raise ConnectionError("no route over IPv6 to %s" % host)
            return _Reply(V6_EXIT)
        return _Reply(LAB_EGRESS_IP)

    return http_get


def _declaration_of_a_launch(monkeypatch, tmp_path, declared_engine, host_has_ipv6):
    """``STEALTHFOX_WEBRTC_NETWORK`` of the environment the launch composed for the engine, on a network with or without IPv6."""
    from invisible_core import _geo

    use_the_lab_database(monkeypatch, tmp_path / "lab-geoip")
    monkeypatch.setattr(_geo, "_http_get", _network(host_has_ipv6))
    composed = []
    build_env = launcher.InvisiblePlaywright._build_env

    def recording(self, prefs):
        env = build_env(self, prefs)
        composed.append(env)
        return env

    def the_driver_starts():
        raise _Reached()

    monkeypatch.setattr(launcher.InvisiblePlaywright, "_build_env", recording)
    monkeypatch.setattr(launcher, "sync_playwright", the_driver_starts)
    session = launcher.InvisiblePlaywright(seed=7, headless=False, timezone="America/New_York")
    with pytest.raises(_Reached):
        session.__enter__()
    assert len(composed) == 1, "the launch composed the environment %d times before it started the driver" % len(composed)
    return composed[0][NETWORK]


def test_a_direct_session_on_an_exit_with_ipv6_declares_it_with_the_prefix_of_the_exit(monkeypatch, tmp_path, declared_engine):
    declared = _declaration_of_a_launch(monkeypatch, tmp_path, declared_engine, host_has_ipv6=True)
    assert declared.endswith(";v6=1;p6=%s" % V6_PREFIX), (
        "the exit of this launch has IPv6 (%s, so the prefix %s) and the declaration to the engine says %r" % (V6_EXIT, V6_PREFIX, declared))


def test_a_direct_session_on_an_exit_with_no_ipv6_declares_none(monkeypatch, tmp_path, declared_engine):
    """The control next to the test above: the same launch on a network with no IPv6 declares ``v6=0`` and no prefix."""
    declared = _declaration_of_a_launch(monkeypatch, tmp_path, declared_engine, host_has_ipv6=False)
    assert declared.endswith(";v6=0;p6="), "the exit of this launch has no IPv6 and the declaration to the engine says %r" % declared
