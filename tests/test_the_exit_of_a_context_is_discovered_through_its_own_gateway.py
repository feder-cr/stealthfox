"""The core measures the exit of a context's proxy by asking the PROXY, by ADDRESS, and nothing else leaves.

When a context is given a SOCKS5 proxy, the core measures what it needs before it sends ``Browser.setContextProxy``
(``invisible_core._udp_exit.context_exit``, which is ``measure_exit`` on the road of that proxy): the exit through that proxy, with the services of the core
(``_geo._LITERAL_ECHOES``: the browser resolves names itself and a SOCKS5 proxy only ever gets an address, so the echoes are asked by literal, one
list per address family), and the UDP exit beside it. The destination is an address (ATYP 1 or 4), so the host's own resolver is never asked, through
the gateway of THAT context and no other. The DoH e2e declare this measurement away (their subject is the roads of the BROWSER, and the asserts on
the CONNECTs of a gateway would otherwise see the core's addresses), so this test keeps what the declaration hides: the measurement goes through the
gateway of the context, by address, only to the services of the core, each family's echoes in the core's order, and a gateway that refuses them never
makes the measurement say ``coherent``.
"""
import pytest
from urllib.parse import urlsplit

from invisible_core import _geo, _udp_exit

pytestmark = pytest.mark.unit


def _asked(question):
    """``(host, 443)`` of each echo of ``question`` (``v4``, ``v6``) the core asks by literal, in the core's order (https, so port 443)."""
    return [(urlsplit(url).hostname, 443) for url in _geo._LITERAL_ECHOES[question]]


ECHO4, ECHO6 = _asked("v4"), _asked("v6")
SERVICES = set(ECHO4 + ECHO6)


def test_the_exit_of_a_context_is_asked_to_its_own_gateway_by_address(gateway):
    mine = gateway("gw-mine")
    other = gateway("gw-other")
    command = _udp_exit.context_proxy_command(mine.proxy, _udp_exit.context_exit(mine.proxy))
    assert command is not None
    assert [c for c in mine.connects if c in ECHO4] == ECHO4, "the IPv4 echoes go through the gateway of the context, by address, in the core's order"
    assert [c for c in mine.connects if c in ECHO6] == ECHO6, "and the IPv6 echoes, in the core's order"
    assert set(mine.connects) <= SERVICES, "only the services of the core are asked through it: %s" % (mine.connects,)
    assert other.connects == [], "the gateway of another context never sees it: %s" % (other.connects,)


def test_a_gateway_that_refuses_the_services_never_gives_a_coherent_udp(gateway):
    gw = gateway("gw-refusing")
    command = _udp_exit.context_proxy_command(gw.proxy, _udp_exit.context_exit(gw.proxy))
    assert command["type"] == "socks"
    assert [c for c in gw.refused if c in ECHO4] == ECHO4, "the gateway refused the services: %s" % (gw.refused,)
    assert command["udp"] != "coherent", "a measurement that could not run is never coherent: %s" % (command,)
