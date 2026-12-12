"""The executor of one cell of the dual-stack matrix (``_dualstack_cells``) does what its docstring says, with no browser.

What is held:

* the case: its defaults, the ports a destination needs, and a refusal (with where, what and how to correct it) for a key it does not read, a destination it does not know, a declaration or a context on the retail side;
* the visits: the address of each destination (``?v=n``, no port for the hint site at 443, the IPv6 literal in brackets), the code of Firefox's error page, what a document says, and the rule of the extra visits that
  looks for HTTP/3 (a count: it stops one visit after the first h3, at the budget, and at anything that is not ``ok``);
* the candidates of WebRTC: the parse of an ICE line, the class of an address from the plan of the lab (``mdns``, ``<client>.lan4``, ``<router>.wan4``, ``private``, ``other``), the relations between candidates, and that no
  address of any kind reaches the output (the sources hold no address as text, an error is redacted);
* the roads: the prefs the retail browser is given for each kind of proxy, the ``proxy`` of the wrapper, the environment of the core's process;
* the script of the page as text (the same text on every side, no timer, the gathering ends at an event) and its answer unwrapped;
* a whole measurement on a fake tab (visits, the extra visits, an error page, WebRTC, the session, a reading that fails is ``unmeasured``), and a launch that fails (ours and retail) written as ``launch.ok = false`` with no visit.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

import _dualstack_cells as cells
import _dualstack_lab as lab
import _dualstack_services as services

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def no_settling_deadline(monkeypatch):
    """A fake tab does not change by itself: the deadline of the wait for an error page is over at the first look, so a test that has none does not wait for it."""
    monkeypatch.setattr(cells, "SETTLE_DEADLINE_S", 0.0)

HERE = Path(__file__).resolve().parent
QUIC_DEADLINE_DEFAULT = cells.QUIC_DEADLINE_S
HTTP3_PREF = "network.http.http3.disable_when_third_party_roots_found"
SITE_PORT = 40001
HINT_PORT = 443
STUN_PORT = 40002


def case_of(**changes: Any) -> Dict[str, Any]:
    raw: Dict[str, Any] = {"name": "unit", "destinations": ["dual", "lit6"], "site_port": SITE_PORT}
    raw.update(changes)
    return raw


def parsed(side: str = "ours", **changes: Any) -> Dict[str, Any]:
    return cells.parse_case(case_of(**changes), side)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the case

def test_a_case_has_its_defaults():
    case = parsed()
    assert case["road"] == {"kind": "direct"} and case["h3_visits"] == 0 and case["webrtc"] is None and case["session"] is False
    assert case["prefs"] == {} and case["contexts"] == [] and case["declaration"] is None and case["seed"] == cells.DEFAULT_SEED
    assert case["site_port"] == SITE_PORT and "hint_port" not in case


def test_the_ports_a_destination_needs_are_asked_for():
    with pytest.raises(cells.CaseError, match="site_port"):
        cells.parse_case({"name": "x", "destinations": ["dual"]}, "ours")
    with pytest.raises(cells.CaseError, match="hint_port"):
        cells.parse_case({"name": "x", "destinations": ["h3hint"]}, "ours")
    assert cells.parse_case({"name": "x", "destinations": ["h3hint"], "hint_port": HINT_PORT}, "ours")["hint_port"] == HINT_PORT
    # a destination of a context needs the port too
    with pytest.raises(cells.CaseError, match="site_port"):
        cells.parse_case({"name": "x", "contexts": [{"name": "c", "road": {"kind": "direct"}, "destinations": ["dual"]}]}, "ours")


@pytest.mark.parametrize("changes, text", [
    ({"typo": 1}, "typo"),
    ({"destinations": ["dual", "nowhere"]}, "nowhere"),
    ({"destinations": ["dual", "dual"]}, "twice"),
    ({"road": {"kind": "ftp", "host": "h", "port": 1}}, "ftp"),
    ({"road": {"kind": "socks5", "host": "h"}}, "port"),
    ({"road": {"kind": "socks5", "host": "h", "port": 1, "user": "u"}}, "user and password"),
    ({"road": {"kind": "direct", "host": "h"}}, "direct"),
    ({"h3_visits": -1}, "h3_visits"),
    ({"webrtc": {"stun": ["name"]}}, "stun_port"),
    ({"webrtc": {"stun": ["other"], "stun_port": 1}}, "stun"),
    ({"webrtc": {"permission": "yes"}}, "permission"),
    ({"prefs": {"a": 1.5}}, "prefs"),
    ({"name": ""}, "name"),
])
def test_a_case_that_cannot_be_run_is_refused_with_where_and_how(changes, text):
    with pytest.raises(cells.CaseError) as failure:
        parsed(**changes)
    message = str(failure.value)
    assert text in message and message.startswith("case "), message
    assert ". " in message, "the message must say how to correct it: " + message


def test_declaration_and_contexts_are_for_ours_only():
    with pytest.raises(cells.CaseError, match="ours only"):
        parsed("retail", declaration="x")
    context = {"name": "px", "road": {"kind": "socks5", "host": "h", "port": 1}, "destinations": ["dual"]}
    with pytest.raises(cells.CaseError, match="ours only"):
        parsed("retail", contexts=[context])
    case = parsed("ours-remote", contexts=[context], declaration="x")
    assert case["contexts"][0]["name"] == "px" and case["declaration"] == "x"
    with pytest.raises(cells.CaseError, match="name"):
        parsed("ours", contexts=[context, context])
    with pytest.raises(cells.CaseError, match="name"):
        parsed("ours", contexts=[dict(context, name="default")])


def test_the_prefs_both_browsers_get():
    assert cells.effective_prefs(parsed(prefs={"network.http.happy_eyeballs_enabled": True})) == {"network.http.happy_eyeballs_enabled": True, HTTP3_PREF: False}
    with_permission = parsed(webrtc={"permission": True, "stun": [], "stun_port": None}, prefs={"media.navigator.streams.fake": False, "a.b": 1})
    prefs = cells.effective_prefs(with_permission)
    assert prefs["media.navigator.permission.disabled"] is True, "the permission is given without a prompt"
    assert prefs["media.navigator.permission.fake"] is True, "a fake device counts as capturing (DeviceListener::CapturingAudio), the condition that stops the host addresses being hidden"
    assert prefs["media.navigator.streams.fake"] is False, "a pref of the case wins over the media prefs"
    assert prefs["a.b"] == 1 and prefs[HTTP3_PREF] is False
    assert cells.effective_prefs(parsed(prefs={HTTP3_PREF: True}))[HTTP3_PREF] is True, "a pref of the case wins"
    assert "media.navigator.permission.disabled" not in cells.effective_prefs(parsed(webrtc={"permission": False}))


# ---------------------------------------------------------------------------------------------------------------------------------------------- the roads and the environment

def test_the_wrapper_is_given_the_proxy_of_a_road():
    assert cells.ours_proxy({"kind": "direct"}) is None
    assert cells.ours_proxy({"kind": "socks5", "host": "px.test", "port": 7}) == {"server": "socks5://px.test:7"}
    got = cells.ours_proxy({"kind": "http", "host": "px.test", "port": 8, "user": "u", "password": "p"})
    assert got == {"server": "http://px.test:8", "username": "u", "password": "p"}


def test_the_retail_browser_is_given_the_road_by_its_prefs():
    assert cells.retail_road_prefs({"kind": "direct"}) == {"network.proxy.type": 0}
    http = cells.retail_road_prefs({"kind": "http", "host": "px.test", "port": 8})
    assert http["network.proxy.type"] == 1 and http["network.proxy.http"] == "px.test" and http["network.proxy.http_port"] == 8
    assert http["network.proxy.ssl"] == "px.test" and http["network.proxy.ssl_port"] == 8, "an https page goes through the http proxy"
    for kind, version in (("socks5", 5), ("socks4", 4)):
        socks = cells.retail_road_prefs({"kind": kind, "host": "px.test", "port": 9})
        assert socks["network.proxy.socks"] == "px.test" and socks["network.proxy.socks_port"] == 9 and socks["network.proxy.socks_version"] == version
        assert socks["network.proxy.socks_remote_dns"] is True
    tls = cells.retail_road_prefs({"kind": "https", "host": "px.test", "port": 10})
    assert tls["network.proxy.type"] == 2 and "HTTPS%20px.test%3A10" in tls["network.proxy.autoconfig_url"], tls
    with pytest.raises(cells.RoadUnsupported, match="credentials"):
        cells.retail_road_prefs({"kind": "http", "host": "px.test", "port": 8, "user": "u", "password": "p"})


def test_the_output_never_says_the_credentials_of_a_road():
    road = {"kind": "socks5", "host": "px.test", "port": 7, "user": "someone", "password": "secret"}
    assert cells.road_record(road) == {"kind": "socks5", "host": "px.test", "port": 7}


def test_the_environment_of_the_process_of_the_core():
    base = {"PATH": "x", "STEALTHFOX_WEBRTC_NETWORK": "inherited", "KEEP": "1"}
    plain = cells.cell_environment(parsed(), "ours", base)
    assert "STEALTHFOX_WEBRTC_NETWORK" not in plain, "a declaration the caller had is not the case's"
    assert plain["KEEP"] == "1" and "REQUESTS_CA_BUNDLE" not in plain
    full = cells.cell_environment(parsed(ca_bundle="ca.pem", geoip_mmdb="geo.mmdb", declaration="v4=a;v6=0;p6="), "ours", base)
    assert full["REQUESTS_CA_BUNDLE"] == "ca.pem" and full["STEALTHFOX_GEOIP_MMDB"] == "geo.mmdb" and full["STEALTHFOX_WEBRTC_NETWORK"] == "v4=a;v6=0;p6="
    retail = cells.cell_environment(parsed("retail", ca_bundle="ca.pem"), "retail", base)
    assert "REQUESTS_CA_BUNDLE" not in retail, "the core's variables are for the core's process"


# ---------------------------------------------------------------------------------------------------------------------------------------------- the addresses of the visits

def test_the_address_of_each_destination():
    case = parsed(destinations=list(cells.DESTINATIONS), hint_port=HINT_PORT)
    expected = {"dual": "dual.test", "v6only": "v6only.test", "v4only": "v4only.test"}
    for key, host in expected.items():
        assert cells.visit_url(case, key, 3) == "https://%s:%d/family?v=3" % (host, SITE_PORT)
    assert cells.visit_url(case, "lit6", 1) == "https://[%s]:%d/family?v=1" % (lab.SITE6, SITE_PORT)
    assert cells.visit_url(case, "lit4", 1) == "https://%s:%d/family?v=1" % (lab.SITE4, SITE_PORT)
    assert cells.visit_url(case, "h3hint", 2) == "https://h3hint.test/family?v=2", "the hint site is at 443: no port in the address"
    assert cells.visit_url(dict(case, hint_port=HINT_PORT + 1), "h3hint", 2) == "https://h3hint.test:%d/family?v=2" % (HINT_PORT + 1)


def test_the_udp_stun_servers_of_ours_are_the_lab_stun_over_ipv4_and_over_ipv6_in_brackets():
    servers = cells.exit_stun_servers(STUN_PORT)
    assert servers == ["%s:%d" % (services.STUN4, STUN_PORT), "[%s]:%d" % (services.STUN6, STUN_PORT)]
    assert parsed(udp_stun=servers)["udp_stun"] == servers and parsed()["udp_stun"] == []
    with pytest.raises(cells.CaseError, match="ours only"):
        parsed("retail", udp_stun=servers)
    for bad in ("x", [1], [""]):
        with pytest.raises(cells.CaseError, match="udp_stun"):
            parsed(udp_stun=bad)


def test_the_stun_servers_of_a_case():
    webrtc = {"permission": False, "stun": ["name", "lit4", "lit6"], "stun_port": STUN_PORT}
    assert cells.stun_servers(webrtc) == ["stun:stun.test:%d" % STUN_PORT, "stun:%s:%d" % (services.STUN4, STUN_PORT), "stun:[%s]:%d" % (services.STUN6, STUN_PORT)]
    assert cells.stun_servers({"permission": True, "stun": [], "stun_port": None}) == []


@pytest.mark.parametrize("text, code", [
    ("about:neterror?e=connectionFailure&u=https%3A//dual.test/&c=UTF-8&d=x", "connectionFailure"),
    ("unknown error: Reached error page: about:neterror?e=dnsNotFound&u=https%3A//v6only.test%3A1/", "dnsNotFound"),
    ("Reached error page: about:certerror?e=nssFailure2&u=x&d=y", "nssFailure2"),
    ("about:neterror", "unknown"),
    ("https://dual.test/family", None),
    ("NS_ERROR_CONNECTION_REFUSED", None),
    (None, None),
])
def test_the_code_of_the_error_page(text, code):
    assert cells.error_code(text) == code


def test_what_a_document_says():
    ok = cells.read_page({"uri": "u", "text": json.dumps({"family": 6, "protocol": "h2"}), "hop": "h2"})
    assert ok == {"family": 6, "protocol": "h2", "next_hop": "h2"}
    unread_hop = cells.read_page({"text": '{"family": 4, "protocol": "h3"}'})
    assert unread_hop["next_hop"] == cells.UNMEASURED, "a hop the page did not give is unmeasured, never a guess"
    unread_protocol = cells.read_page({"text": '{"family": 4}', "hop": "h2"})
    assert unread_protocol["protocol"] == cells.UNMEASURED
    for bad in ({"text": ""}, {"text": "not json"}, {"text": '{"family": 5}'}, {"text": "[]"}, None):
        with pytest.raises(ValueError):
            cells.read_page(bad)


@pytest.mark.parametrize("seen, budget, more", [
    ([("ok", "h2")], 1, False),                                     # the budget is the number of visits it may have
    ([("ok", "h2")], 4, True),
    ([("ok", "h2"), ("ok", "h2"), ("ok", "h2")], 4, True),
    ([("ok", "h2"), ("ok", "h2"), ("ok", "h2"), ("ok", "h2")], 4, False),
    ([("ok", "h2"), ("ok", "h3")], 4, True),                        # the first h3 gets a confirmation
    ([("ok", "h2"), ("ok", "h3"), ("ok", "h3")], 4, False),
    ([("ok", "h2"), ("ok", "h3"), ("ok", "h2")], 4, False),         # whatever the confirmation says
    ([("ok", "h3")], 4, True),
    ([("ok", "h3"), ("ok", "h3")], 4, False),
    ([("ok", "h2"), ("ok", "h3")], 2, False),                       # the budget ends it before the confirmation
    ([("error:connectionFailure", None)], 4, False),                # a refusal does not change by itself
    ([("unmeasured", None)], 4, False),
])
def test_the_extra_visits_that_look_for_http3(seen, budget, more):
    assert cells.another_visit(seen, budget) is more


# ---------------------------------------------------------------------------------------------------------------------------------------------- the candidates

def line(address: str, port: int, kind: str = "host", protocol: str = "UDP", related: Optional[str] = None, related_port: int = 0) -> str:
    text = "candidate:%d 1 %s 2122252543 %s %d typ %s" % (len(address) + port, protocol, address, port, kind)
    if related is not None:
        text += " raddr %s rport %d" % (related, related_port)
    return text + " generation 0"


def test_an_ice_line_is_parsed():
    host = cells.parse_candidate(line("a1b2.local", 5000))
    assert host == {"type": "host", "protocol": "udp", "address": "a1b2.local", "port": 5000, "related_address": None, "related_port": None}
    mapped = cells.parse_candidate("a=" + line(lab.SITE4, 6000, "srflx", related=lab.SITE6, related_port=7000))
    assert mapped["type"] == "srflx" and mapped["related_port"] == 7000 and mapped["related_address"] == lab.SITE6
    assert cells.parse_candidate(line(lab.SITE4, 9, protocol="TCP") + " tcptype active")["protocol"] == "tcp"
    for bad in ("", "candidate:1 1 UDP 1", "candidate:1 1 UDP 1 x y typ host", "foo bar baz qux quux corge grault garply"):
        assert cells.parse_candidate(bad) is None


def test_the_class_of_an_address_is_the_name_the_plan_gives_it():
    home = lab.client("cli46")
    exit4 = lab.router(home.router).wan4.client
    assert cells.address_class(home.v4.client) == "cli46.lan4"
    assert cells.address_class(home.v6.client) == "cli46.lan6"
    assert cells.address_class(exit4) == "rt46.wan4", "the address a NAT44 home is seen from is its router's WAN"
    assert cells.address_class(lab.client("cli6").v6.client) == "cli6.lan6"
    assert cells.address_class("0123abcd.local") == "mdns"
    assert cells.address_class(lab.v4(10, 1, 2, 3)) == "private"
    assert cells.address_class(lab.v4(172, 20, 0, 1)) == "private"
    assert cells.address_class(lab.v6(0xFD00, 0, 0, 0, 0, 0, 0, 5)) == "private"
    assert cells.address_class("%s%%eth0" % lab.v6(0xFE80, 0, 0, 0, 0, 0, 0, 5)) == "private", "a zone id is read through"
    assert cells.address_class(lab.SITE4) == "other" and cells.address_class(lab.v4(8, 8, 8, 8)) == "other" and cells.address_class("not an address") == "other"


def test_a_candidate_is_described_without_its_address():
    home = lab.client("cli46")
    parsed_host = cells.parse_candidate(line(home.v6.client, 4444))
    described = cells.describe_candidate(parsed_host)
    assert described == {"type": "host", "protocol": "udp", "family": 6, "port": 4444, "related_port": None, "address_class": "cli46.lan6"}
    mdns = cells.describe_candidate(cells.parse_candidate(line("x.local", 4445)))
    assert mdns["family"] is None and mdns["address_class"] == "mdns", "a name has no family a page can read"
    srflx = cells.describe_candidate(cells.parse_candidate(line(lab.router("rt46").wan4.client, 5555, "srflx", related=home.v4.client, related_port=4446)))
    assert srflx["address_class"] == "rt46.wan4" and srflx["related_port"] == 4446 and set(srflx) == {"type", "protocol", "family", "port", "related_port", "address_class"}


def candidates(*lines: str) -> List[Dict[str, Any]]:
    return [cells.parse_candidate(item) for item in lines]


def test_the_relations_between_candidates():
    home = lab.client("cli46")
    match = candidates(line(home.v6.client, 4000), line(home.v6.client, 4000, "srflx", related=home.v6.client, related_port=4000))
    assert cells.relations_of(match)["srflx_matches_host"] == [{"family": 6, "protocol": "udp", "matches_host": True}]
    other_port = candidates(line(home.v6.client, 4000), line(home.v6.client, 4001, "srflx"))
    assert cells.relations_of(other_port)["srflx_matches_host"][0]["matches_host"] is False
    through_nat = candidates(line(home.v4.client, 4000), line(lab.router("rt46").wan4.client, 4000, "srflx"))
    assert cells.relations_of(through_nat)["srflx_matches_host"][0]["matches_host"] is False, "the same port at another address is not a match"
    hidden = candidates(line("name.local", 4000), line(lab.router("rt46").wan4.client, 4000, "srflx"))
    assert cells.relations_of(hidden)["srflx_matches_host"][0]["matches_host"] is False, "a name is not known to be an address"


def _beside(address: str) -> str:
    """Another address of the same /64 (the host a declared prefix and a random identifier give), built from the number of the plan's address."""
    return str(ipaddress.ip_address(int(ipaddress.ip_address(address)) ^ 0xABCD))


def test_the_public_address_of_a_family_is_what_the_plan_says_a_server_sees():
    public = cells.public_addresses()
    home = lab.client("cli46")
    assert ipaddress.ip_address(home.v6.client) in public[6] and ipaddress.ip_address(lab.router("rt46").wan4.client) in public[4]
    assert ipaddress.ip_address(home.v4.client) not in public[4], "the private address of a home behind NAT44 is not public"
    assert all(ipaddress.ip_address(c.exit_address(f)) in public[f] for c in lab.CLIENTS for f in (4, 6) if c.exit_address(f) is not None)


def test_the_host_candidates_against_the_public_address_of_each_family():
    home = lab.client("cli46")
    same = cells.relations_of(candidates(line(home.v4.client, 4000), line(home.v6.client, 4001), line(lab.router("rt46").wan4.client, 4002, "srflx", related=home.v4.client, related_port=4000)))
    assert same["host_is_public"] == {"v4": False, "v6": True}, "the host at the address the lab sees is public; the private one of IPv4 is not"
    assert same["has_srflx"] == {"v4": True, "v6": False}
    built = cells.relations_of(candidates(line(home.v4.client, 4000), line(_beside(home.v6.client), 4001), line(home.v6.client, 4001, "srflx")))
    assert built["host_is_public"]["v6"] is False and built["has_srflx"]["v6"] is True, "a host built from the prefix is not the public address"
    mixed = cells.relations_of(candidates(line(home.v6.client, 4001), line(_beside(home.v6.client), 4001, protocol="TCP")))
    assert mixed["host_is_public"]["v6"] is False, "one host that is not public is the reading"
    hidden = cells.relations_of(candidates(line("name.local", 4000)))
    assert hidden["host_is_public"] == {"v4": None, "v6": None} and hidden["has_srflx"] == {"v4": False, "v6": False}, "a name has no address to compare"
    assert cells.relations_of([])["host_is_public"] == {"v4": None, "v6": None}
    assert cells.relations_of(candidates(line(home.v6.client, 4001)), public={4: set(), 6: set()})["host_is_public"]["v6"] is False, "the public addresses are the ones given"


def test_consecutive_host_ports_of_the_two_families():
    home = lab.client("cli46")
    consecutive = candidates(line(home.v4.client, 4000), line(home.v6.client, 4001))
    assert cells.relations_of(consecutive)["host_udp_ports_consecutive"] is True
    far = candidates(line(home.v4.client, 4000), line(home.v6.client, 4005))
    assert cells.relations_of(far)["host_udp_ports_consecutive"] is False
    one_family = candidates(line(home.v4.client, 4000), line(home.v4.client, 4001, protocol="TCP"))
    assert cells.relations_of(one_family)["host_udp_ports_consecutive"] is None, "nothing to compare is not an agreement"
    assert cells.relations_of([])["host_udp_ports_consecutive"] is None and cells.relations_of([])["srflx_matches_host"] == []


def test_the_webrtc_of_the_output_from_the_state_of_the_page():
    home = lab.client("cli46")
    state = {"done": True, "gathering": "complete", "gum": "granted", "error": None,
             "candidates": [line(home.v4.client, 4000), line(home.v6.client, 4001), line(lab.router("rt46").wan4.client, 4000, "srflx", related=home.v4.client, related_port=4000), "garbage"]}
    errors: List[str] = []
    result = cells.webrtc_result(state, True, errors)
    assert result["gathering"] == "complete" and result["permission"] is True and result["get_user_media"] == "granted"
    assert [c["address_class"] for c in result["candidates"]] == ["cli46.lan4", "cli46.lan6", "rt46.wan4"]
    assert result["relations"]["host_udp_ports_consecutive"] is True
    assert errors == ["webrtc: 1 candidate lines are not ICE candidates"]
    text = json.dumps(result)
    for address in (home.v4.client, home.v6.client, lab.router("rt46").wan4.client):
        assert address not in text, "an address reached the output"
    assert cells.webrtc_result(dict(state, gum="granted"), False, [])["get_user_media"] is None, "no permission asked, no reading of it"


def test_a_webrtc_that_could_not_be_read_is_unmeasured_not_empty():
    result = cells.webrtc_unmeasured(True)
    assert result["gathering"] == cells.UNMEASURED and result["candidates"] == [] and result["relations"]["host_udp_ports_consecutive"] is None


def test_an_error_carries_no_address():
    home = lab.client("cli46")
    for address in (home.v4.client, home.v6.client, lab.SITE6):
        for text in ("connect to %s failed" % address, "connect to [%s]:443 failed" % address, "peer %s:443 reset" % address):
            assert address not in cells.redact(text), text
    assert cells.redact("about:blank, v4only.test and 12:30:45 stay readable").startswith("about:blank, v4only.test")
    assert len(cells.redact("x" * 1000)) == 400
    assert cells.error_of(RuntimeError("no route to %s" % lab.SITE4)) == {"class": "RuntimeError", "message": "no route to <address>"}


def test_the_sources_of_the_executor_hold_no_address():
    text = (HERE / "_dualstack_cells.py").read_text(encoding="utf-8") + (HERE / "test_dualstack_cells.py").read_text(encoding="utf-8")
    assert not re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text), "an IPv4 address is written as text"
    assert not re.findall(r"\b[0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){3,}\b", text), "an IPv6 address is written as text"


# ---------------------------------------------------------------------------------------------------------------------------------------------- the script of the page

def test_the_script_of_the_page_is_one_text_for_every_side():
    text = cells.call_text("1 + 1")
    assert text.startswith("(function () { try { var value = (1 + 1);") and "JSON.stringify" in text
    source = cells.injection_source("1 + 1")
    assert source.startswith("document.documentElement.setAttribute('%s', " % cells.ANSWER_ATTRIBUTE) and text in source
    assert cells.unwrap(json.dumps({"ok": True, "value": {"a": 1}})) == {"a": 1}
    assert cells.unwrap(json.dumps({"ok": True, "value": None})) is None
    with pytest.raises(cells.CellScriptError, match="no answer"):
        cells.unwrap(None)
    with pytest.raises(cells.CellScriptError, match="ReferenceError"):
        cells.unwrap(json.dumps({"ok": False, "error": "ReferenceError: x is not defined"}))


def test_the_page_is_capturing_while_the_ice_gathers():
    """Firefox 159 shows the host addresses only while the window actively captures (or has a persistent permission): the stream is taken before the connection, kept, and never stopped by the script."""
    script = cells.webrtc_start_js([], True)
    assert len(re.findall(r"\bgather\b", script)) == 2 and script.index("getUserMedia") < script.index("begin.then(gather)"), "the connection is made only by gather, which runs after the stream is granted"
    assert "window.__cellStream = stream" in script, "the page keeps the stream"
    assert not re.search(r"\.stop\(|getTracks|removeTrack|\.close\(", script), "nothing in the script ends the capture"
    assert cells.MEDIA_PREFS["media.navigator.permission.fake"] is True and cells.MEDIA_PREFS["media.navigator.streams.fake"] is True


def test_the_webrtc_script_ends_at_an_event_and_uses_no_timer():
    for permission in (True, False):
        script = cells.webrtc_start_js(cells.stun_servers({"permission": permission, "stun": ["name", "lit6"], "stun_port": STUN_PORT}), permission)
        assert "icegatheringstatechange" in script and "'complete'" in script and "createDataChannel" in script and "createOffer" in script and "setLocalDescription" in script
        assert not re.search(r"set(?:Timeout|Interval)\(|requestAnimationFrame", script), "a timer of the page decides when the gathering ends"
        config = json.loads(script[script.rindex("})(") + 3:-1])
        assert config["permission"] is permission and config["servers"][0] == "stun:stun.test:%d" % STUN_PORT
    assert "getUserMedia({audio: true})" in cells.webrtc_start_js([], True), "the permission is exercised by the same call a page makes"
    assert cells.WEBRTC_READ_JS == "window.__cellRtc || null"
    assert "nextHopProtocol" in cells.READ_JS and "documentURI" in cells.READ_JS
    assert "resolvedOptions().timeZone" in cells.SESSION_JS and "navigator.languages" in cells.SESSION_JS


# ---------------------------------------------------------------------------------------------------------------------------------------------- a whole measurement on a fake tab

class FakeTab(cells.Tab):
    """A tab that answers from a table: what each address does, what the page says, and the state of the WebRTC after a number of looks."""

    def __init__(self, behaviour: Dict[str, Any], rtc: Optional[Dict[str, Any]] = None, looks: int = 2, failing: Optional[str] = None) -> None:
        self.behaviour, self.rtc, self.looks, self.failing = behaviour, rtc, looks, failing
        self.visited: List[str] = []
        self.url: Optional[str] = None
        self.reads = 0
        self.last: Optional[str] = None

    def goto(self, url: str) -> Optional[str]:
        self.visited.append(url)
        self.last = url
        what = self.behaviour(url)
        if what.get("error"):
            self.url = "about:neterror?e=%s&u=x" % what["error"]
            return "Reached error page: " + self.url
        self.url = url
        return what.get("raise")

    def current_url(self) -> Optional[str]:
        return self.url

    def page_eval(self, code: str) -> Any:
        if self.failing == code:
            raise cells.CellScriptError("the script threw in the page: boom")
        if code == cells.READ_JS:
            what = self.behaviour(self.last)
            return {"uri": self.last, "text": json.dumps({"family": what["family"], "protocol": what["protocol"]}), "hop": what.get("hop", what["protocol"])}
        if code == cells.SESSION_JS:
            return {"timezone": "Europe/Rome", "language": "it-IT", "languages": ["it-IT", "it"]}
        if code == cells.WEBRTC_READ_JS:
            self.reads += 1
            return dict(self.rtc, done=self.reads >= self.looks, gathering="complete" if self.reads >= self.looks else "gathering")
        assert "icegatheringstatechange" in code, code
        return None

    def pause(self) -> None:
        pass


def opened(tab: cells.Tab, extra: Optional[Dict[str, cells.Tab]] = None) -> cells.Opened:
    return cells.Opened(tab, (lambda road: extra[road["host"]]) if extra else None)


def measure(tab: cells.Tab, **changes: Any) -> Dict[str, Any]:
    case = parsed(**changes)
    record = cells.new_record("ours", case["name"])
    cells.measure_tabs(opened(tab), case, record)
    return record


def h3_after_the_first(url: str) -> Dict[str, Any]:
    n = int(url.rsplit("v=", 1)[1])
    return {"family": 6, "protocol": "h2" if n == 1 else "h3"}


def test_the_visits_of_a_cell_and_the_extra_ones_that_look_for_http3():
    tab = FakeTab(h3_after_the_first)
    record = measure(tab, destinations=["dual"], h3_visits=4)
    rows = record["visits"]
    assert [(r["n"], r["protocol"], r["outcome"]) for r in rows] == [(1, "h2", "ok"), (2, "h3", "ok"), (3, "h3", "ok")], "the first h3 and its confirmation, and no more"
    assert all(r["context"] == "default" and r["dest"] == "dual" and r["family"] == 6 and r["next_hop"] == r["protocol"] for r in rows)
    assert [u.rsplit("?", 1)[1] for u in tab.visited] == ["v=1", "v=2", "v=3"]


def test_a_destination_that_never_gets_http3_stops_at_the_budget_and_one_that_fails_stops_at_once():
    def behaviour(url: str) -> Dict[str, Any]:
        return {"error": "connectionFailure"} if "lit6" in url or "[" in url else {"family": 4, "protocol": "h2"}

    record = measure(FakeTab(behaviour), destinations=["v4only", "lit6"], h3_visits=2)
    by_dest = {d: [r for r in record["visits"] if r["dest"] == d] for d in ("v4only", "lit6")}
    assert [r["n"] for r in by_dest["v4only"]] == [1, 2, 3] and {r["protocol"] for r in by_dest["v4only"]} == {"h2"}
    assert len(by_dest["lit6"]) == 1
    failed = by_dest["lit6"][0]
    assert failed["outcome"] == "error:connectionFailure" and failed["family"] is None and failed["protocol"] is None and failed["next_hop"] is None
    assert record["errors"] == []


def test_a_visit_that_could_not_be_read_is_unmeasured_and_says_why():
    def behaviour(url: str) -> Dict[str, Any]:
        return {"raise": "Page.goto: something odd"} if "dual" in url else {"family": 4, "protocol": "h2"}

    record = measure(FakeTab(behaviour, failing=cells.READ_JS), destinations=["dual", "v4only"])
    assert [r["outcome"] for r in record["visits"]] == [cells.UNMEASURED, cells.UNMEASURED]
    assert len(record["errors"]) == 2 and "no error page and no NS_ERROR name to read" in record["errors"][0] and "could not be read" in record["errors"][1]
    assert all(r["family"] is None and r["protocol"] is None for r in record["visits"])


def test_a_session_and_a_webrtc_are_read_when_asked():
    home = lab.client("cli46")
    rtc = {"candidates": [line(home.v4.client, 4000), line(home.v6.client, 4001), line(lab.router("rt46").wan4.client, 4000, "srflx", related=home.v4.client, related_port=4000)],
           "gum": "granted", "error": None}
    tab = FakeTab(lambda url: {"family": 6, "protocol": "h2"}, rtc, looks=3)
    record = measure(tab, destinations=["dual"], session=True, webrtc={"permission": True, "stun": ["name", "lit4"], "stun_port": STUN_PORT})
    assert record["session"] == {"timezone": "Europe/Rome", "language": "it-IT", "languages": ["it-IT", "it"]}
    assert tab.reads == 3, "the page is looked at until the gathering is complete"
    assert record["webrtc"]["gathering"] == "complete" and record["webrtc"]["get_user_media"] == "granted"
    assert [c["address_class"] for c in record["webrtc"]["candidates"]] == ["cli46.lan4", "cli46.lan6", "rt46.wan4"]
    assert tab.visited[-1] == "https://dual.test:%d/family?v=0" % SITE_PORT, "WebRTC runs on a document of a destination the cell reached"
    assert record["errors"] == []
    assert set(record["webrtc"]) == {"permission", "gathering", "candidates", "relations", "get_user_media"}


def test_a_webrtc_that_never_completes_says_so_and_keeps_what_it_has(monkeypatch):
    home = lab.client("cli46")
    tab = FakeTab(lambda url: {"family": 4, "protocol": "h2"}, {"candidates": [line(home.v4.client, 4000)], "gum": None, "error": None}, looks=10 ** 9)
    monkeypatch.setattr(cells, "WEBRTC_DEADLINE_S", 0.0)       # the deadline only ends a hang: here it is over at the first look
    record = measure(tab, destinations=["v4only"], webrtc={"permission": False, "stun": [], "stun_port": None})
    assert record["webrtc"]["gathering"] == "gathering" and len(record["webrtc"]["candidates"]) == 1
    assert any("did not reach 'complete'" in e for e in record["errors"])


def test_webrtc_with_no_document_to_run_on_is_unmeasured():
    record = measure(FakeTab(lambda url: {"error": "connectionFailure"}), destinations=["dual"], webrtc={"permission": True, "stun": [], "stun_port": None})
    assert record["webrtc"] == cells.webrtc_unmeasured(True)
    assert any("no destination" in e for e in record["errors"])


def test_the_session_that_cannot_be_read_is_unmeasured_not_a_value():
    record = measure(FakeTab(lambda url: {"family": 4, "protocol": "h2"}, failing=cells.SESSION_JS), destinations=[], session=True)
    assert record["session"] == {"timezone": "unmeasured", "language": "unmeasured", "languages": "unmeasured"}
    assert len(record["errors"]) == 1 and "session" in record["errors"][0]


def test_the_contexts_of_a_case_are_visited_with_their_own_tab():
    default = FakeTab(lambda url: {"family": 6, "protocol": "h2"})
    second = FakeTab(lambda url: {"family": 4, "protocol": "h2"})
    case = parsed(destinations=["dual"], contexts=[{"name": "proxied", "road": {"kind": "socks5", "host": "px.test", "port": 7}, "destinations": ["dual", "v4only"]}])
    record = cells.new_record("ours", "unit")
    cells.measure_tabs(opened(default, {"px.test": second}), case, record)
    assert [(r["context"], r["dest"], r["family"]) for r in record["visits"]] == [("default", "dual", 6), ("proxied", "dual", 4), ("proxied", "v4only", 4)]
    assert len(default.visited) == 1 and len(second.visited) == 2


# ---------------------------------------------------------------------------------------------------------------------------------------------- the record and the launch

def test_the_record_has_its_fixed_keys_and_is_json():
    record = cells.new_record("retail", "unit")
    assert set(record) == {"side", "case", "prefs_that_differ", "tls", "launch", "visits", "webrtc", "session", "errors", "road", "declaration"}
    assert record["tls"] == "acceptInsecureCerts" and cells.new_record("ours", "u")["tls"] == "ignore_https_errors" and cells.new_record("ours-remote", "u")["tls"] == "ignore_https_errors"
    assert record["launch"] == {"ok": False, "error": None} and record["webrtc"] is None and record["session"] is None
    json.dumps(record)


def test_a_launch_of_ours_that_fails_is_a_record_and_not_an_exception(monkeypatch):
    import invisible_playwright

    class Refusing:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def __enter__(self) -> Any:
            raise RuntimeError("the core refuses a proxy whose exit is %s" % lab.SITE4)

        def __exit__(self, *exc: Any) -> None:
            return None

    monkeypatch.setattr(invisible_playwright, "InvisiblePlaywright", Refusing)
    case = parsed(road={"kind": "socks5", "host": "px.test", "port": 7}, prefs={"a.b": True})
    record = cells.new_record("ours", "unit")
    cells.run_side("ours", case, record)
    assert record["launch"] == {"ok": False, "error": {"class": "RuntimeError", "message": "the core refuses a proxy whose exit is <address>"}}
    assert record["visits"] == [] and record["webrtc"] is None
    assert record["prefs_that_differ"] == {"a.b": True, HTTP3_PREF: False} and record["road"] == {"kind": "socks5", "host": "px.test", "port": 7}


def test_the_wrapper_is_launched_with_the_prefs_the_road_and_the_certificates_of_the_case(monkeypatch, tmp_path):
    import invisible_playwright

    seen: Dict[str, Any] = {}

    class Page:
        def __init__(self, options: Dict[str, Any]) -> None:
            self.options = options

    class Browser:
        def new_page(self, **options: Any) -> Page:
            seen["page_options"] = options
            return Page(options)

    class Context:
        """What a persistent launch gives back (the case has a CA to trust): its default context, and the browser that owns it."""
        browser = Browser()

    class Recording:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            seen["args"], seen["kwargs"] = args, kwargs

        def __enter__(self) -> Any:
            seen["environment"] = {k: os.environ.get(k) for k in ("REQUESTS_CA_BUNDLE", "STEALTHFOX_GEOIP_MMDB", "STEALTHFOX_WEBRTC_NETWORK")}
            return Context()

        def _patch_new_context_defaults(self, browser: Any) -> None:
            seen["patched"] = browser

        def __exit__(self, *exc: Any) -> None:
            seen["closed"] = True

    monkeypatch.setattr(invisible_playwright, "InvisiblePlaywright", Recording)
    monkeypatch.setattr(cells, "measure_tabs", lambda opened, case, record: seen.setdefault("measured", True))
    monkeypatch.setattr(cells, "trusting_profile", lambda stack, case: tmp_path)       # the profile of the case is the subject of the tests of the trust model
    case = parsed(road={"kind": "http", "host": "px.test", "port": 8, "user": "u", "password": "p"}, prefs={"a.b": 1}, ca_bundle="ca.pem", geoip_mmdb="geo.mmdb", declaration="v4=a;v6=0;p6=",
                  webrtc={"permission": True, "stun": [], "stun_port": None}, seed=7)
    record = cells.new_record("ours", "unit")
    cells.run_side("ours", case, record)
    assert record["launch"]["ok"] is True and seen["measured"] and seen["closed"]
    assert seen["args"] == (7,) and seen["kwargs"]["headless"] is True
    assert seen["kwargs"]["udp_stun_servers"] is None, "a case that names no STUN servers leaves the launch on the defaults"
    assert seen["kwargs"]["proxy"] == {"server": "http://px.test:8", "username": "u", "password": "p"}
    assert seen["kwargs"]["extra_prefs"] == {"a.b": 1, HTTP3_PREF: False, "media.navigator.permission.disabled": True, "media.navigator.permission.fake": True,
                                         "media.navigator.streams.fake": True}
    assert record["prefs_that_differ"][HTTP3_PREF] is False, "the record lists it among the prefs set beyond the defaults of the retail build"
    assert seen["page_options"] == {"ignore_https_errors": True}
    assert seen["environment"] == {"REQUESTS_CA_BUNDLE": "ca.pem", "STEALTHFOX_GEOIP_MMDB": "geo.mmdb", "STEALTHFOX_WEBRTC_NETWORK": "v4=a;v6=0;p6="}
    assert record["declaration"] == "v4=a;v6=0;p6=" and "password" not in json.dumps(record) and record["road"] == {"kind": "http", "host": "px.test", "port": 8}
    assert os.environ.get("REQUESTS_CA_BUNDLE") != "ca.pem", "the environment of the process is what it was when the run ends"


def test_the_wrapper_is_launched_with_the_udp_stun_servers_of_the_case(monkeypatch):
    import invisible_playwright

    seen: Dict[str, Any] = {}

    class Recording:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            seen["kwargs"] = kwargs

        def __enter__(self) -> Any:
            return object()

        def __exit__(self, *exc: Any) -> None:
            return None

    monkeypatch.setattr(invisible_playwright, "InvisiblePlaywright", Recording)
    monkeypatch.setattr(cells, "measure_tabs", lambda opened, case, record: None)
    servers = cells.exit_stun_servers(STUN_PORT)
    cells.run_side("ours", parsed(udp_stun=servers), cells.new_record("ours", "unit"))
    assert seen["kwargs"]["udp_stun_servers"] == servers and servers[1].startswith("[") and servers[1].endswith("]:%d" % STUN_PORT)
    assert "udp_stun" not in cells.side_prefs("retail", parsed("retail")) and "udp_stun" not in cells.effective_prefs(parsed(udp_stun=servers)), "no pref carries it: the retail browser has no such input"


def test_a_retail_launch_that_fails_is_a_record_too(monkeypatch):
    def missing() -> str:
        raise cells.retail.MissingReference("MISSING REFERENCE: no retail Firefox 159")

    monkeypatch.setattr(cells.retail, "retail_executable", missing)
    record = cells.new_record("retail", "unit")
    cells.run_side("retail", parsed("retail"), record)
    assert record["launch"]["ok"] is False and record["launch"]["error"]["class"] == "MissingReference" and record["visits"] == []

    monkeypatch.setattr(cells.retail, "retail_executable", lambda: "firefox")
    record = cells.new_record("retail", "unit")
    cells.run_side("retail", parsed("retail", road={"kind": "http", "host": "px.test", "port": 8, "user": "u", "password": "p"}), record)
    assert record["launch"]["error"]["class"] == "RoadUnsupported" and "credentials" in record["launch"]["error"]["message"] and record["visits"] == []


def test_the_retail_session_is_given_the_certificate_capability_and_the_prefs_of_the_case(monkeypatch, tmp_path):
    made: Dict[str, Any] = {}

    class Fake(cells.CellRetailSession):
        def __enter__(self) -> "Fake":
            made["prefs"], made["capabilities"], made["executable"] = self.prefs, self.capabilities, self.executable
            return self

        def __exit__(self, *exc: Any) -> None:
            made["closed"] = True

    monkeypatch.setattr(cells, "CellRetailSession", Fake)
    monkeypatch.setattr(cells.retail, "retail_executable", lambda: "firefox")
    monkeypatch.setattr(cells, "measure_tabs", lambda opened, case, record: made.setdefault("tab", type(opened.default).__name__))
    case = parsed("retail", prefs={"network.http.happy_eyeballs_enabled": True}, road={"kind": "socks5", "host": "px.test", "port": 7})
    record = cells.new_record("retail", "unit")
    cells.run_side("retail", case, record)
    assert made["capabilities"] == {"acceptInsecureCerts": True} and made["executable"] == "firefox" and made["tab"] == "RetailTab" and made["closed"] is True
    assert made["prefs"]["network.http.happy_eyeballs_enabled"] is True and made["prefs"]["network.proxy.socks"] == "px.test"
    assert made["prefs"][HTTP3_PREF] is False and record["prefs_that_differ"][HTTP3_PREF] is False


def test_both_browsers_are_given_the_pref_that_keeps_http3_on_with_the_root_of_the_lab(monkeypatch):
    """The root of the lab is a third-party root: Firefox 159 would turn HTTP/3 off for it (Http3Session.cpp:2791-2808), in retail and in ours alike. Red if either side loses the pref."""
    import invisible_playwright

    seen: Dict[str, Any] = {}

    class Recording:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            seen["ours"] = kwargs["extra_prefs"]

        def __enter__(self) -> Any:
            raise RuntimeError("stop here: the prefs are what is read")

        def __exit__(self, *exc: Any) -> None:
            return None

    class Fake(cells.CellRetailSession):
        def __enter__(self) -> "Fake":
            seen["retail"] = self.prefs
            raise RuntimeError("stop here: the prefs are what is read")

    monkeypatch.setattr(invisible_playwright, "InvisiblePlaywright", Recording)
    monkeypatch.setattr(cells, "CellRetailSession", Fake)
    monkeypatch.setattr(cells.retail, "retail_executable", lambda: "firefox")
    for side in ("ours", "retail"):
        cells.run_side(side, parsed(side), cells.new_record(side, "unit"))
    assert seen["ours"][HTTP3_PREF] is False and seen["retail"][HTTP3_PREF] is False


def test_the_command_line_writes_the_record_whatever_the_launch_did(monkeypatch, tmp_path):
    def missing() -> str:
        raise cells.retail.MissingReference("no retail")

    monkeypatch.setattr(cells.retail, "retail_executable", missing)
    case_file, out = tmp_path / "case.json", tmp_path / "out" / "record.json"
    case_file.write_text(json.dumps(case_of()), encoding="utf-8")
    assert cells.main(["run", "--side", "retail", "--case", str(case_file), "--out", str(out)]) == 0
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["side"] == "retail" and record["case"] == "unit" and record["launch"]["ok"] is False and record["visits"] == []
    case_file.write_text(json.dumps(case_of(declaration="x")), encoding="utf-8")
    assert cells.main(["run", "--side", "retail", "--case", str(case_file), "--out", str(out)]) == 2
    assert json.loads(out.read_text(encoding="utf-8"))["launch"]["error"]["class"] == "CaseError"



# ---------------------------------------------------------------------------------------------------------------------------------------------- the failures of a navigation, and the trust of the retail browser

@pytest.mark.parametrize("text, name", [
    ("Page.goto: NS_ERROR_UNKNOWN_HOST\nCall log:\n  - navigating to x", "NS_ERROR_UNKNOWN_HOST"),
    ("Page.goto: NS_ERROR_CONNECTION_REFUSED at https://dual.test/", "NS_ERROR_CONNECTION_REFUSED"),
    ("Page.goto: Timeout 60000ms exceeded", None),
    (None, None),
])
def test_the_name_mozilla_gives_a_failed_navigation(text, name):
    assert cells.error_name(text) == name


def test_a_navigation_that_failed_with_no_error_page_is_an_outcome_with_the_name_of_the_error():
    def behaviour(url: str) -> Dict[str, Any]:
        return {"raise": "Page.goto: NS_ERROR_UNKNOWN_HOST"} if "v6only" in url else {"family": 4, "protocol": "h2"}

    record = measure(FakeTab(behaviour), destinations=["v6only", "v4only"], h3_visits=3)
    rows = {r["dest"]: r for r in record["visits"] if r["n"] == 1}
    assert rows["v6only"]["outcome"] == "error:NS_ERROR_UNKNOWN_HOST" and rows["v6only"]["family"] is None
    assert len([r for r in record["visits"] if r["dest"] == "v6only"]) == 1 and record["errors"] == []
    # the error page, when there is one, is read first: it is what the retail browser says too
    assert cells.read_visit(FakeTab(lambda url: {"error": "dnsNotFound"}), "default", "dual", 1, "x", [])["outcome"] == "error:dnsNotFound"


def pem_of(*bodies: str) -> str:
    return "".join("-----BEGIN CERTIFICATE-----\n%s\n-----END CERTIFICATE-----\n" % body for body in bodies)


def test_the_certificates_of_a_pem_file_are_its_bodies():
    text = "-----BEGIN CERTIFICATE-----\nQUJD\nREVG\n-----END CERTIFICATE-----\n" + pem_of("R0hJ")
    assert cells.pem_bodies(text) == ["QUJDREVG", "R0hJ"] and cells.pem_bodies("") == []
    assert 'addCertFromBase64(base64, "C,,")' in cells.TRUST_ROOT_JS, "trusted for TLS sites, as a root a user installed"


def test_the_retail_session_imports_each_root_of_the_bundle_before_any_visit(tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text(pem_of("QUJD", "REVG"), encoding="ascii")
    calls: List[Any] = []

    class Session(cells.CellRetailSession):
        def call(self, context: str, command: str, params: Dict[str, Any]) -> Any:
            calls.append((context, command, params["script"], params["args"]))
            return {"value": "{}"}

    session = Session("firefox", {}, cells.RETAIL_CAPABILITIES, str(bundle))
    session.trust_roots(session.trusted_ca)
    assert [(c[0], c[1], c[2] is cells.TRUST_ROOT_JS, c[3]) for c in calls] == [("chrome", "WebDriver:ExecuteScript", True, ["QUJD"]), ("chrome", "WebDriver:ExecuteScript", True, ["REVG"])]


def test_the_retail_output_says_when_it_trusts_the_ca_of_the_lab(monkeypatch):
    made: Dict[str, Any] = {}

    class Fake(cells.CellRetailSession):
        def __enter__(self) -> "Fake":
            made["trusted_ca"] = self.trusted_ca
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

    monkeypatch.setattr(cells, "CellRetailSession", Fake)
    monkeypatch.setattr(cells.retail, "retail_executable", lambda: "firefox")
    monkeypatch.setattr(cells, "measure_tabs", lambda opened, case, record: None)
    with_ca = cells.new_record("retail", "unit")
    cells.run_side("retail", parsed("retail", ca_bundle="lab-ca.pem"), with_ca)
    assert with_ca["tls"] == "acceptInsecureCerts+trusted_ca" and made["trusted_ca"] == "lab-ca.pem"
    without = cells.new_record("retail", "unit")
    cells.run_side("retail", parsed("retail"), without)
    assert without["tls"] == "acceptInsecureCerts" and made["trusted_ca"] is None
    assert cells.new_record("ours", "unit")["tls"] == "ignore_https_errors"


# ---------------------------------------------------------------------------------------------------------------------------------------------- ours trusts the CA of the lab as the retail browser does: in its profile

def trusting_fakes(monkeypatch, tmp_path, seen: Dict[str, Any], write_databases: bool = True) -> None:
    """A fake retail session that writes the databases of its profile the way the import of a root does (each root is appended to ``cert9.db``), a fake wrapper that reads the profile it is given when it starts (the
    stack removes the directory afterwards), and the retail executable."""
    import invisible_playwright

    class Page:
        def __init__(self, owner: str) -> None:
            self.owner = owner

    class Browser:
        def new_page(self, **options: Any) -> Page:
            seen["page"] = ("browser.new_page", options)
            return Page("browser")

        def new_context(self, **options: Any) -> Any:
            seen["context"] = options
            return type("Ctx", (), {"new_page": lambda self_: Page("context"), "close": lambda self_: None})()

    class Context:
        browser = Browser()

        def new_page(self, **options: Any) -> Page:
            seen["page"] = ("context.new_page", options)
            return Page("default context")

    class Retail(cells.CellRetailSession):
        def __enter__(self) -> "Retail":
            self._profile = str(tmp_path / "retail-profile")
            Path(self._profile).mkdir()
            seen["retail_started_with"] = (self.executable, self.trusted_ca, dict(self.prefs), dict(self.capabilities))
            if write_databases:
                Path(self._profile, "cert9.db").write_bytes(b"roots:")
                Path(self._profile, "key4.db").write_bytes(b"keys")
                Path(self._profile, "pkcs11.txt").write_text("configdir='sql:%s'" % self._profile)
            if self.trusted_ca:
                self.trust_roots(self.trusted_ca)
            return self

        def call(self, context: str, command: str, params: Dict[str, Any]) -> Any:
            assert (context, command, params["script"]) == ("chrome", "WebDriver:ExecuteScript", cells.TRUST_ROOT_JS)
            if Path(self._profile, "cert9.db").exists():
                with open(Path(self._profile, "cert9.db"), "ab") as database:
                    database.write(params["args"][0].encode("ascii") + b";")
            return {"value": "{}"}

        def __exit__(self, *exc: Any) -> None:
            seen["retail_closed"] = True

    class Ours:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            seen["args"], seen["kwargs"] = args, kwargs

        def __enter__(self) -> Any:
            seen["retail_closed_at_launch"] = seen.get("retail_closed", False)
            profile = seen["kwargs"].get("profile_dir")
            if profile is not None:
                seen["profile_files"] = sorted(path.name for path in Path(profile).iterdir())
                seen["cert9"] = Path(profile, "cert9.db").read_bytes()
                seen["profile"] = Path(profile)
            return Context() if profile is not None else Browser()

        def _patch_new_context_defaults(self, browser: Any) -> None:
            seen["patched"] = browser

        def __exit__(self, *exc: Any) -> None:
            return None

    monkeypatch.setattr(invisible_playwright, "InvisiblePlaywright", Ours)
    monkeypatch.setattr(cells, "CellRetailSession", Retail)
    monkeypatch.setattr(cells.retail, "retail_executable", lambda: "firefox")
    monkeypatch.setattr(cells, "measure_tabs", lambda opened, case, record: seen.setdefault("opened", opened))


def test_ours_starts_on_a_profile_whose_database_of_roots_the_retail_function_prepared(monkeypatch, tmp_path):
    """RED on the code that gives ours no profile: ``ignore_https_errors`` is the context's, and the browser's own requests (the DoH ones, of the default context) fail with SEC_ERROR_UNKNOWN_ISSUER where retail's trust the CA."""
    bundle = tmp_path / "ca.pem"
    bundle.write_text(pem_of("QUJD", "REVG"), encoding="ascii")
    seen: Dict[str, Any] = {}
    trusting_fakes(monkeypatch, tmp_path, seen)
    record = cells.new_record("ours", "unit")
    cells.run_side("ours", parsed(ca_bundle=str(bundle), seed=7), record)
    assert record["launch"] == {"ok": True, "error": None}, record["launch"]
    assert "retail_started_with" in seen, "ours was started with no retail browser to prepare a profile that trusts the CA of the case (it has no profile_dir: %s)" % seen["kwargs"].get("profile_dir")
    assert seen["retail_started_with"][:2] == ("firefox", str(bundle)), "the model is made by the retail executable, from the bundle of the case"
    assert seen["cert9"] == b"roots:QUJD;REVG;", "the database ours starts with holds each root the retail function imported, in order"
    assert seen["profile_files"] == ["cert9.db", "key4.db"], "the databases and nothing else (pkcs11.txt names the directory of the profile it was made in)"
    assert seen["retail_closed_at_launch"] is True, "the retail browser that made the model is closed before ours starts"
    assert seen["args"] == (7,), "the seed of the case is the seed of ours: the profile has no record of another"
    assert not seen["profile"].exists(), "the directory of the session is removed when the session ends"
    assert record["tls"] == cells.TLS_OURS_CA == "ignore_https_errors+trusted_ca"


def test_the_pages_of_ours_stay_in_new_contexts_of_the_browser_that_owns_the_profile(monkeypatch, tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text(pem_of("QUJD"), encoding="ascii")
    seen: Dict[str, Any] = {}
    trusting_fakes(monkeypatch, tmp_path, seen)
    cells.run_side("ours", parsed(ca_bundle=str(bundle)), cells.new_record("ours", "unit"))
    opened = seen["opened"]
    assert seen["page"] == ("browser.new_page", {"ignore_https_errors": True}), "a context of its own, not the page of the persistent default context"
    assert seen["patched"] is not None, "the contexts made from the persistent launch get the defaults of the profile, as those of a launch that is not persistent"
    opened.new_tab({"kind": "http", "host": "px.test", "port": 8})
    assert seen["context"] == {"ignore_https_errors": True, "proxy": {"server": "http://px.test:8"}}


def test_a_case_with_no_ca_prepares_no_profile_and_ours_starts_as_before(monkeypatch, tmp_path):
    seen: Dict[str, Any] = {}
    trusting_fakes(monkeypatch, tmp_path, seen)

    class NoRetail(cells.CellRetailSession):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise AssertionError("a retail browser was started to prepare a profile for a case that has no CA")

    monkeypatch.setattr(cells, "CellRetailSession", NoRetail)
    record = cells.new_record("ours", "unit")
    cells.run_side("ours", parsed(), record)
    assert seen["kwargs"].get("profile_dir") is None and "patched" not in seen
    assert seen["page"] == ("browser.new_page", {"ignore_https_errors": True}) and record["tls"] == cells.TLS_OURS == "ignore_https_errors"


def test_a_model_the_retail_browser_did_not_write_is_a_failed_launch_with_the_words(monkeypatch, tmp_path):
    bundle = tmp_path / "ca.pem"
    bundle.write_text(pem_of("QUJD"), encoding="ascii")
    seen: Dict[str, Any] = {}
    trusting_fakes(monkeypatch, tmp_path, seen, write_databases=False)
    record = cells.new_record("ours", "unit")
    cells.run_side("ours", parsed(ca_bundle=str(bundle)), record)
    assert record["launch"]["ok"] is False and record["launch"]["error"]["class"] == "RuntimeError" and "cert9.db" in record["launch"]["error"]["message"]
    assert "kwargs" not in seen and record["visits"] == [], "ours was not started on a profile with no roots"


def test_the_model_is_copied_into_a_new_directory_for_each_session(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    for name in cells.TRUST_DATABASE_FILES:
        (model / name).write_bytes(name.encode())
    (model / "pkcs11.txt").write_text("not copied")
    one, two = cells.copy_trust_model(model, tmp_path / "one"), cells.copy_trust_model(model, tmp_path / "two")
    assert sorted(p.name for p in one.iterdir()) == sorted(cells.TRUST_DATABASE_FILES) == sorted(p.name for p in two.iterdir())
    (one / "cert9.db").write_bytes(b"changed by the first session")
    assert (two / "cert9.db").read_bytes() == b"cert9.db" and (model / "cert9.db").read_bytes() == b"cert9.db"


def test_the_remote_side_is_left_as_it_is(monkeypatch):
    """``launch_server`` serves no persistent profile (remote.py: ``launchPersistentContext`` and ``profile_dir`` are not served): its record keeps saying ``ignore_https_errors``, and no model is prepared for it."""
    opened: List[Any] = []
    monkeypatch.setitem(cells.OPENERS, "ours-remote", lambda stack, case: opened.append(case["ca_bundle"]) or cells.Opened(object()))
    monkeypatch.setattr(cells, "measure_tabs", lambda opened_, case, record: None)
    monkeypatch.setattr(cells, "CellRetailSession", None)
    remote = cells.new_record("ours-remote", "unit")
    cells.run_side("ours-remote", parsed("ours-remote", ca_bundle="ca.pem"), remote)
    assert opened == ["ca.pem"] and remote["tls"] == cells.TLS_OURS


# ---------------------------------------------------------------------------------------------------------------------------------------------- the matrix keeps the raw records and one trust file for the whole lab

def test_the_report_folder_keeps_the_raw_record_of_every_run_and_the_lab_has_one_trust_file(tmp_path):
    import test_dualstack_matrix_e2e as e2e

    class Run:
        def __init__(self, record: Dict[str, Any]) -> None:
            self.record = record

    measured = type("M", (), {"ours": {"proxy-https/direct": Run({"case": "a"})}, "references": {"cli46:plain": Run({"case": "b"})},
                              "diagnoses": {"authority": (Run({"case": "c"}), Run({"case": "d"}))}})()
    e2e.write_records(measured, tmp_path / "records")
    assert sorted(p.name for p in (tmp_path / "records").iterdir()) == ["ours-authority.json", "ours-proxy-https_direct.json", "ref-authority.json", "ref-cli46_plain.json"]
    assert json.loads((tmp_path / "records" / "ref-authority.json").read_text(encoding="utf-8")) == {"case": "d"}, "a diagnosis keeps both of its records"
    assert json.loads((tmp_path / "records" / "ref-cli46_plain.json").read_text(encoding="utf-8")) == {"case": "b"}
    first, second = tmp_path / "sites.pem", tmp_path / "proxies.pem"
    first.write_text(pem_of("QUJD").rstrip("\n"), encoding="ascii")
    second.write_text(pem_of("REVG"), encoding="ascii")
    assert cells.pem_bodies(e2e._trust_of_the_lab(tmp_path, first, second).read_text(encoding="ascii")) == ["QUJD", "REVG"]


# ---------------------------------------------------------------------------------------------------------------------------------------------- a navigation that failed is settled before the next one, and a timeout is an outcome

def test_a_navigation_that_timed_out_is_error_timeout_with_its_limit_in_the_errors():
    assert cells.navigation_timeout("Page.goto: Timeout 60000ms exceeded.\nCall log:") == 60000 and cells.navigation_timeout("Page.goto: NS_ERROR_UNKNOWN_HOST") is None and cells.navigation_timeout(None) is None
    record = measure(FakeTab(lambda url: {"raise": "Page.goto: Timeout 60000ms exceeded."}), destinations=["v4only"], h3_visits=2)
    assert [(r["outcome"], r["family"]) for r in record["visits"]] == [("error:timeout", None)]
    assert record["errors"] == ["visit default/v4only/1: the navigation did not end within its limit of 60000 ms"]
    assert cells.GOTO_MS >= 30000, "the limit of a navigation is not under the 30 s the tests give a wait for something that must happen"


class SlowErrorPage(FakeTab):
    """The browser puts the page of the error in the tab only some looks after the navigation was refused, as the engine does: a navigation made before that is interrupted by it."""

    def __init__(self, looks_until_the_page: int) -> None:
        super().__init__(lambda url: {"family": 4, "protocol": "h2"})
        self.looks_until_the_page, self.looks = looks_until_the_page, 0
        self.interrupted: List[str] = []

    def goto(self, url: str) -> Optional[str]:
        if self.looks_until_the_page and self.looks < self.looks_until_the_page and self.visited and "v6only" in self.visited[-1]:
            self.interrupted.append(url)
        self.visited.append(url)
        if "v6only" in url:
            self.looks = 0
            self.url = url
            return "Page.goto: NS_ERROR_UNKNOWN_HOST"
        self.url = url
        return None

    def current_url(self) -> Optional[str]:
        if self.visited and "v6only" in self.visited[-1]:
            self.looks += 1
            if self.looks >= self.looks_until_the_page:
                self.url = "about:neterror?e=dnsNotFound&u=x"
        return self.url


def test_the_next_navigation_waits_for_the_page_of_the_error_of_the_last_one(monkeypatch):
    monkeypatch.setattr(cells, "SETTLE_DEADLINE_S", 30.0)
    tab = SlowErrorPage(looks_until_the_page=3)
    record = measure(tab, destinations=["v6only", "v4only"])
    assert [(r["dest"], r["outcome"]) for r in record["visits"]] == [("v6only", "error:NS_ERROR_UNKNOWN_HOST"), ("v4only", "ok")]
    assert tab.interrupted == [], "the next navigation came while the page of the error was still on its way"
    assert record["errors"] == []


# ---------------------------------------------------------------------------------------------------------------------------------------------- the QUIC connection of an Alt-Svc is waited for, as an event of the site's log

def quic_record(seq: int, host: str = "dual.test", family: int = 6, event: str = "handshake", port: int = SITE_PORT, transport: str = "quic", service: str = "site") -> Dict[str, Any]:
    return {"seq": seq, "service": service, "event": event, "transport": transport, "family": family, "host": host, "port": port}


def test_the_record_that_says_a_quic_connection_arrived():
    records = [quic_record(1), quic_record(2, host="v4only.test"), quic_record(3, transport="tcp"), quic_record(4, port=SITE_PORT + 1), quic_record(5, event="accept")]
    assert cells.quic_handshake(records, 0, "dual.test", SITE_PORT)["seq"] == 1
    assert cells.quic_handshake(records, 1, "dual.test", SITE_PORT) is None, "a connection before the visit is not the visit's"
    assert cells.quic_handshake(records, 0, "v4only.test", SITE_PORT)["seq"] == 2
    assert cells.quic_handshake(records, 0, "h3hint.test", SITE_PORT) is None, "another name is another connection"
    assert cells.quic_handshake([quic_record(7, host="")], 0, None, SITE_PORT)["family"] == 6, "an address has no server name: the port says which site"
    assert cells.quic_handshake([quic_record(8, service="echo")], 0, None, SITE_PORT) is None
    case = parsed(destinations=["dual", "lit6", "h3hint"], hint_port=HINT_PORT)
    assert cells.quic_target(case, "dual") == ("dual.test", SITE_PORT) and cells.quic_target(case, "lit6") == (None, SITE_PORT) and cells.quic_target(case, "h3hint") == ("h3hint.test", HINT_PORT)


class FakeClock:
    """The time of a test: it only moves when the tab says a visit took a second."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class QuicTab(FakeTab):
    """A tab on a site that serves the pages over h2 until the visit ``quic_from``, and from then over QUIC (the Alt-Svc map of the browser is ready): the site writes what it served in its log, each request with
    the query of the visit. A visit takes a second of the fake clock, nothing else moves it."""

    def __init__(self, log: Path, quic_from: Optional[int], clock: FakeClock, family: int = 6, handshake_at: Optional[int] = None) -> None:
        super().__init__(self.answer)
        self.log, self.quic_from, self.clock, self.family, self.handshake_at = log, quic_from, clock, family, handshake_at
        self.seq = 0
        self.events: List[str] = []

    def write(self, **record: Any) -> None:
        self.seq += 1
        with open(self.log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"seq": self.seq, "service": "site", "family": self.family, "port": SITE_PORT, "path": services.FAMILY_PATH, **record}) + "\n")

    def over_quic(self, n: int) -> bool:
        return self.quic_from is not None and n >= self.quic_from

    def answer(self, url: str) -> Dict[str, Any]:
        return {"family": self.family, "protocol": "h3" if self.over_quic(int(url.rsplit("v=", 1)[1])) else "h2"}

    def goto(self, url: str) -> Optional[str]:
        n = int(url.rsplit("v=", 1)[1])
        self.events.append("visit")
        self.clock.now += 1.0
        if self.handshake_at == n:
            self.write(event="handshake", transport="quic", host="dual.test", alpn="h3")
        quic = self.over_quic(n)
        self.write(event="request", transport="quic" if quic else "tcp", host="dual.test:%d" % SITE_PORT, alpn="h3" if quic else "h2", query="?v=%d" % n)
        return super().goto(url)

    def pause(self) -> None:
        self.events.append("pause")


def quic_case(log: Path, **changes: Any) -> Dict[str, Any]:
    return parsed(**{"destinations": ["dual"], "h3_visits": 4, "site_log": str(log), "quic_road": True, **changes})


def run_visits(tab: QuicTab, case: Dict[str, Any]) -> Dict[str, Any]:
    record = cells.new_record("ours", "unit")
    cells.visit_destination(tab, case, record, "default", "dual", tab.clock)
    return record


def reading(record: Dict[str, Any]) -> str:
    """What the matrix reads of the column h3 (``_dualstack_matrix``: the first visit that is ``ok`` and says h3)."""
    rows = [r for r in record["visits"] if r["outcome"] == "ok" and r["protocol"] == "h3"]
    return "h3/%s" % rows[0]["family"] if rows else "no-h3"


def test_the_request_over_quic_of_a_visit_is_the_record_with_its_query():
    records = [dict(quic_record(1), event="request", path="/family", query="?v=2", host="dual.test:%d" % SITE_PORT), dict(quic_record(2), event="request", path="/family", query="?v=3", host="")]
    assert cells.quic_request(records, 0, "dual.test", SITE_PORT, 2)["seq"] == 1
    assert cells.quic_request(records, 0, "dual.test", SITE_PORT, 3)["seq"] == 2
    assert cells.quic_request(records, 0, "dual.test", SITE_PORT, 4) is None, "no other visit's request"
    assert cells.quic_request(records, 1, "dual.test", SITE_PORT, 2) is None, "a request before the visit is not the visit's"
    assert cells.quic_request(records, 0, "v4only.test", SITE_PORT, 2) is None, "another name is another destination"
    assert cells.quic_request(records, 0, None, SITE_PORT, 2)["family"] == 6, "a literal has no name: the port says which site"
    assert cells.quic_request(records, 0, None, SITE_PORT + 1, 2) is None
    assert cells.quic_request([dict(quic_record(3), event="handshake", query="?v=2", path="/family")], 0, None, SITE_PORT, 2) is None, "a handshake is not a request"
    assert cells.quic_request([dict(quic_record(4, transport="tcp"), event="request", query="?v=2", path="/family")], 0, None, SITE_PORT, 2) is None, "a request over TCP is not QUIC"


def test_the_third_visit_is_the_one_served_over_quic_and_a_visit_more_confirms_it(tmp_path):
    log = tmp_path / "services.jsonl"
    tab = QuicTab(log, quic_from=3, clock=FakeClock())
    record = run_visits(tab, quic_case(log))
    rows = record["visits"]
    assert [(r["n"], r["protocol"]) for r in rows] == [(1, "h2"), (2, "h2"), (3, "h3"), (4, "h3")], "the third visit reads h3 and one more confirms it, and no more"
    assert [r["quic"]["request"] for r in rows] == [False, False, True, True] and rows[2]["quic"]["family"] == 6 and rows[0]["quic"]["family"] is None
    assert not any(r["quic"]["deadline"] for r in rows) and reading(record) == "h3/6"
    assert tab.events == ["visit"] * 4, "nothing between two visits: each visit is the stimulus of the next"


def test_a_visit_beyond_the_old_budget_is_still_waited_for(tmp_path):
    """RED on the code that spent a budget: ``h3_visits`` 2 gave three visits, all h2, and the column read no-h3, while the browser used QUIC from the sixth visit."""
    log = tmp_path / "services.jsonl"
    tab = QuicTab(log, quic_from=6, clock=FakeClock())
    record = cells.new_record("ours", "unit")
    cells.visit_destination(tab, quic_case(log, h3_visits=2), record, "default", "dual")
    assert [(r["n"], r["protocol"]) for r in record["visits"]] == [(1, "h2"), (2, "h2"), (3, "h2"), (4, "h2"), (5, "h2"), (6, "h3"), (7, "h3")]
    assert reading(record) == "h3/6"


def test_the_request_over_quic_at_the_second_visit_gives_h3_at_the_second(tmp_path):
    log = tmp_path / "services.jsonl"
    record = run_visits(QuicTab(log, quic_from=2, clock=FakeClock()), quic_case(log))
    assert [(r["n"], r["protocol"]) for r in record["visits"]] == [(1, "h2"), (2, "h3"), (3, "h3")] and reading(record) == "h3/6"


def test_a_first_visit_that_is_already_served_over_quic_gets_the_confirmation_only(tmp_path):
    log = tmp_path / "services.jsonl"
    record = run_visits(QuicTab(log, quic_from=1, clock=FakeClock()), quic_case(log))
    assert [(r["n"], r["protocol"], r["quic"]["request"]) for r in record["visits"]] == [(1, "h3", True), (2, "h3", True)]


def test_with_no_request_over_quic_the_deadline_ends_the_visits_and_the_reading_is_no_h3(tmp_path):
    log = tmp_path / "services.jsonl"
    clock = FakeClock()
    tab = QuicTab(log, quic_from=None, clock=clock, handshake_at=2)
    record = run_visits(tab, quic_case(log, h3_visits=1))
    rows = record["visits"]
    assert len(rows) == 1 + int(cells.QUIC_DEADLINE_S) and clock.now == len(rows), "a visit takes a second: the first, and the thirty of the deadline"
    assert {r["protocol"] for r in rows} == {"h2"} and reading(record) == "no-h3"
    assert [r["quic"]["deadline"] for r in rows] == [False] * (len(rows) - 1) + [True], "the record says the deadline ended it"
    assert not any(r["quic"]["request"] for r in rows) and rows[0]["quic"]["handshake"] is False and rows[-1]["quic"]["handshake"] is True, "the handshake alone is not the use of QUIC"
    assert cells.QUIC_DEADLINE_S == QUIC_DEADLINE_DEFAULT >= 30.0


def test_a_visit_that_fails_ends_the_repetition_at_once(tmp_path):
    log = tmp_path / "services.jsonl"
    record = cells.new_record("ours", "unit")
    cells.visit_destination(FakeTab(lambda url: {"error": "connectionFailure"}), quic_case(log), record, "default", "dual", FakeClock())
    assert [(r["outcome"], r["quic"]) for r in record["visits"]] == [("error:connectionFailure", None)]


@pytest.mark.parametrize("h3_visits", [0, 1, 4])
def test_a_network_with_no_udp_to_the_site_waits_for_nothing(tmp_path, h3_visits):
    """``quic_road`` false (cli46u, a proxy that carries no UDP): the event cannot come, so the budget of extra visits (0 in a case of the matrix: one visit) is all there is, and no visit looks at the log."""
    log = tmp_path / "services.jsonl"
    tab = QuicTab(log, quic_from=None, clock=FakeClock())
    record = run_visits(tab, quic_case(log, h3_visits=h3_visits, quic_road=False))
    assert [r["n"] for r in record["visits"]] == list(range(1, h3_visits + 2)), "the budget is spent as it was"
    assert all(r["quic"] is None for r in record["visits"]) and "pause" not in tab.events


def test_a_workload_with_no_extra_visits_makes_one_visit_even_where_udp_reaches_the_site(tmp_path):
    log = tmp_path / "services.jsonl"
    record = run_visits(QuicTab(log, quic_from=None, clock=FakeClock()), quic_case(log, h3_visits=0))
    assert [r["n"] for r in record["visits"]] == [1] and record["visits"][0]["quic"] is None


def test_the_case_says_whether_udp_reaches_the_site():
    assert parsed()["quic_road"] is False and parsed(quic_road=True)["quic_road"] is True
    with pytest.raises(cells.CaseError, match="quic_road"):
        parsed(quic_road="yes")


def test_a_case_with_no_log_waits_for_nothing(tmp_path):
    tab = QuicTab(tmp_path / "services.jsonl", quic_from=None, clock=FakeClock())
    record = cells.new_record("ours", "unit")
    cells.visit_destination(tab, parsed(destinations=["dual"], h3_visits=2), record, "default", "dual", tab.clock)
    assert [r["quic"] for r in record["visits"]] == [None, None, None] and "pause" not in tab.events


def test_the_case_carries_the_log_of_the_sites():
    assert parsed()["site_log"] is None and parsed(site_log="services.jsonl")["site_log"] == "services.jsonl"
    with pytest.raises(cells.CaseError, match="site_log"):
        parsed(site_log=3)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the connectivity service of the retail side

CONNECTIVITY_PREF, CAPTIVE_PREF = "network.connectivity-service.enabled", "network.captive-portal-service.enabled"


def test_the_retail_profile_has_the_connectivity_and_captive_portal_services_on_as_a_user_firefox_has_them():
    """Marionette's recommended prefs turn both off (remote/shared/RecommendedPreferences.sys.mjs:372 and :375); the defaults of Firefox 159 are connectivity-service true (modules/libpref/init/all.js:3261) and
    captive-portal-service true for the desktop browser (browser/app/profile/firefox.js:1492)."""
    assert cells.RETAIL_RESTORED_PREFS == {CAPTIVE_PREF: True, CONNECTIVITY_PREF: True}
    retail_prefs = cells.side_prefs("retail", parsed("retail"))
    assert retail_prefs[CONNECTIVITY_PREF] is True and retail_prefs[CAPTIVE_PREF] is True
    ours = cells.side_prefs("ours", parsed("ours"))
    assert CONNECTIVITY_PREF not in ours and CAPTIVE_PREF not in ours, "ours is not driven by Marionette: it keeps its own defaults, and the two prefs are not set in its profile"
    assert cells.effective_prefs(parsed("retail")).keys() == ours.keys(), "the prefs of both browsers are the same; the two of the retail side are on top of them"


def test_the_retail_session_is_launched_with_the_two_prefs_and_the_record_lists_them(monkeypatch):
    made: Dict[str, Any] = {}

    class Fake(cells.CellRetailSession):
        def __enter__(self) -> "Fake":
            made["prefs"] = self.prefs
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

    monkeypatch.setattr(cells, "CellRetailSession", Fake)
    monkeypatch.setattr(cells.retail, "retail_executable", lambda: "firefox")
    monkeypatch.setattr(cells, "measure_tabs", lambda opened, case, record: None)
    record = cells.new_record("retail", "unit")
    cells.run_side("retail", parsed("retail"), record)
    assert made["prefs"][CONNECTIVITY_PREF] is True and made["prefs"][CAPTIVE_PREF] is True
    assert record["prefs_that_differ"][CONNECTIVITY_PREF] is True and record["prefs_that_differ"][CAPTIVE_PREF] is True


def test_ours_is_launched_without_the_two_prefs(monkeypatch):
    import invisible_playwright

    made: Dict[str, Any] = {}

    class Refusing:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            made["extra_prefs"] = kwargs["extra_prefs"]

        def __enter__(self) -> Any:
            raise RuntimeError("stop here: only the arguments are read")

        def __exit__(self, *exc: Any) -> None:
            return None

    monkeypatch.setattr(invisible_playwright, "InvisiblePlaywright", Refusing)
    record = cells.new_record("ours", "unit")
    cells.run_side("ours", parsed("ours"), record)
    assert CONNECTIVITY_PREF not in made["extra_prefs"] and CAPTIVE_PREF not in made["extra_prefs"] and CONNECTIVITY_PREF not in record["prefs_that_differ"]


def test_a_pref_of_the_case_wins_over_the_restored_one():
    assert cells.side_prefs("retail", parsed("retail", prefs={CONNECTIVITY_PREF: False}))[CONNECTIVITY_PREF] is False


# ---------------------------------------------------------------------------------------------------------------------------------------------- the Firefox log of the selected runs (diagnosis)

def test_the_selected_runs_of_the_firefox_log_are_four_and_named_as_the_runs_are(tmp_path):
    import _dualstack_mozlog as mozlog
    import _dualstack_matrix as matrix
    import test_dualstack_matrix_e2e as e2e

    assert mozlog.SELECTED_RUNS == {"ours-proxy-socks5-both-v4", "ours-direct-cli46", "ours-remote-cli46", "retail-cli46_standard"}
    cell_ids = {c.id for c in matrix.cells_catalogue()}
    assert {r[len("ours-"):] for r in mozlog.SELECTED_RUNS if r.startswith("ours-")} <= cell_ids, "a selected cell that is not in the catalogue is never logged"
    assert e2e._run_name("retail-" + matrix.Reference("cli46", "standard").id) in mozlog.SELECTED_RUNS
    assert mozlog.MOZ_LOG.split(",") == ["timestamp", "sync", "nsHttp:5", "nsHostResolver:5", "TRR:5"] and "rotate" not in mozlog.MOZ_LOG


def test_a_run_that_is_not_selected_gets_no_log_variable_and_a_selected_one_a_file_of_its_own(tmp_path):
    import _dualstack_mozlog as mozlog

    assert mozlog.environment("ours-direct-cli4", tmp_path) == {} and mozlog.environment("retail-cli46_hint", tmp_path) == {}
    env = mozlog.environment("ours-direct-cli46", tmp_path)
    assert env["MOZ_LOG"] == mozlog.MOZ_LOG
    name = Path(env["MOZ_LOG_FILE"]).name
    assert name == "mozlog-ours-direct-cli46.%PID.moz.log", "the side and the cell are in the name, and Firefox puts the id of each process where %PID is"
    assert Path(env["MOZ_LOG_FILE"]).parent == tmp_path
    assert mozlog.environment("retail-cli46_standard", tmp_path)["MOZ_LOG_FILE"].endswith("mozlog-retail-cli46_standard.%PID.moz.log")


def test_the_core_lets_the_log_variables_through_to_the_engine():
    import _dualstack_mozlog as mozlog
    from invisible_core import _engine_env

    env = {"MOZ_LOG": mozlog.MOZ_LOG, "MOZ_LOG_FILE": "x.%PID.moz.log", "MOZ_DISABLE_SOCKET_PROCESS": "1", "PATH": "p"}
    kept = _engine_env.without_the_hosts(env)
    assert kept == {"MOZ_LOG": mozlog.MOZ_LOG, "MOZ_LOG_FILE": "x.%PID.moz.log", "PATH": "p"}, "the two variables arrive, the host's other MOZ_ variables do not"


def test_every_file_of_a_run_is_compressed_and_only_that_runs(tmp_path):
    import gzip
    import _dualstack_mozlog as mozlog

    (tmp_path / "mozlog-ours-direct-cli46.11.moz.log").write_bytes(b"main\n" * 100)
    (tmp_path / "mozlog-ours-direct-cli46.12.moz.log").write_bytes(b"socket\n")
    (tmp_path / "mozlog-ours-direct-cli46.13.moz.log.child-1").write_bytes(b"child\n")
    (tmp_path / "mozlog-ours-remote-cli46.21.moz.log").write_bytes(b"other run\n")
    made = mozlog.compress("ours-direct-cli46", tmp_path)
    assert [p.name for p in made] == ["mozlog-ours-direct-cli46.11.moz.log.gz", "mozlog-ours-direct-cli46.12.moz.log.gz", "mozlog-ours-direct-cli46.13.moz.log.child-1.gz"]
    assert gzip.open(made[0]).read() == b"main\n" * 100
    assert sorted(p.name for p in tmp_path.iterdir() if not p.name.endswith(".gz")) == ["mozlog-ours-remote-cli46.21.moz.log"], "the originals are gone, the other run's file is not touched"
    assert mozlog.compress("ours-direct-cli46", tmp_path) == [], "a second call finds nothing to compress"
    assert mozlog.compress("retail-cli46_standard", tmp_path) == [], "a run with no file is an empty list, not an error"


def test_the_report_says_which_file_each_selected_run_made_or_no_file_and_keeps_the_raw_trap_log(tmp_path):
    import gzip
    import json
    import _dualstack_mozlog as mozlog
    import test_dualstack_matrix_e2e as e2e

    work, report = tmp_path / "work", tmp_path / "report"
    (work / "mozlog").mkdir(parents=True)
    (work / "mozlog" / "mozlog-ours-direct-cli46.7.moz.log").write_bytes(b"line\n")
    made = mozlog.compress("ours-direct-cli46", work / "mozlog")
    trap = work / "trap-log.jsonl"
    trap.write_text('{"name": "a.test"}\n', encoding="utf-8")
    world = e2e.World("linux", work, None, work / "ca", work / "geo", lambda net: [], work / "s.jsonl", [], trap, {}, None, {"ours-direct-cli46": made, "retail-cli46_standard": []})
    said = e2e.write_diagnostic_logs(world, report, "dualstack-matrix-linux-1of4")
    assert said["ran"] == {"ours-direct-cli46": ["dualstack-matrix-linux-1of4.mozlog/mozlog-ours-direct-cli46.7.moz.log.gz"], "retail-cli46_standard": mozlog.NO_FILE}
    assert said["dns_trap_log"] == "dualstack-matrix-linux-1of4.mozlog/dns-trap-log.jsonl.gz" and said["modules"] == mozlog.MOZ_LOG
    folder = report / "dualstack-matrix-linux-1of4.mozlog"
    assert gzip.open(folder / "mozlog-ours-direct-cli46.7.moz.log.gz").read() == b"line\n"
    assert json.loads(gzip.open(folder / "dns-trap-log.jsonl.gz").read())["name"] == "a.test"
    world.trap_log = None
    assert e2e.write_diagnostic_logs(world, report, "dualstack-matrix-windows-1of3")["dns_trap_log"] == mozlog.NO_FILE


# ---------------------------------------------------------------------------------------------------------------------------------------------- the proof of the Windows DNS and the record of the fake proxies are in the artifact

def test_the_questions_of_the_dns_proof_are_in_the_log_before_every_run_and_no_run_reads_them(tmp_path):
    """The proof asks the lab's DNS for dual.test: those two records are the lab's own diagnosis. Whatever mark a run takes (none included), its slice of the log starts after them."""
    import test_dualstack_matrix_e2e as e2e

    assert "diagnostic" in e2e.World.__dataclass_fields__ and hasattr(e2e, "prove_the_dns"), "the world does not know which records of the DNS log are the lab's own"
    log = tmp_path / "dns-log.jsonl"
    log.write_text("", encoding="utf-8")
    said: List[str] = []

    class Windows:
        def dns_proof(self) -> str:
            with open(log, "a", encoding="utf-8") as file:
                file.write('{"name": "dual.test", "type": "A"}\n{"name": "dual.test", "type": "AAAA"}\n')
            return "dual.test A: ok"

    description: Dict[str, Any] = {}
    diagnostic = e2e.prove_the_dns(Windows(), log, description, said.append)
    assert diagnostic == {log: 2} and description["dns_proof"] == "dual.test A: ok" and "dual.test A: ok" in said[0]
    world = e2e.World("windows", tmp_path, None, tmp_path / "ca", tmp_path / "geo", lambda net: [], tmp_path / "s.jsonl", [], None, {}, log, diagnostic=diagnostic)
    marks = world.marks()
    assert marks[log] == 2
    with open(log, "a", encoding="utf-8") as file:
        file.write('{"name": "dual.test", "type": "HTTPS"}\n')
    assert [r["type"] for r in world.since(marks, log)] == ["HTTPS"]
    assert [r["type"] for r in world.since({}, log)] == ["HTTPS"], "a run with no mark of its own does not read the proof either"


def test_a_dns_proof_that_fails_or_cannot_be_printed_is_said_in_the_description_and_the_lab_goes_on(tmp_path):
    import test_dualstack_matrix_e2e as e2e

    assert hasattr(e2e, "prove_the_dns"), "the lab has no proof of the Windows DNS"
    log = tmp_path / "dns-log.jsonl"
    log.write_text('{"name": "dual.test", "type": "A"}\n', encoding="utf-8")

    class Broken:
        def dns_proof(self) -> str:
            raise RuntimeError("powershell is gone")

    def no_print(text: str) -> None:
        raise OSError("closed")

    description: Dict[str, Any] = {}
    assert e2e.prove_the_dns(Broken(), log, description, no_print) == {log: 1}
    assert "RuntimeError: powershell is gone" in description["dns_proof"] and "OSError: closed" in description["dns_proof_print_error"], description


def test_the_report_keeps_the_record_of_every_proxy_process_and_says_where_it_is(tmp_path):
    """In proxy-http-v6 and proxy-https-v6 the record (command, target_kind, target, family, outcome of each request) tells who resolved dual.test; it goes into <stem>.mozlog/ of the artifact like the trap's."""
    import gzip
    import _dualstack_mozlog as mozlog
    import test_dualstack_matrix_e2e as e2e

    work, report = tmp_path / "work", tmp_path / "report"
    work.mkdir()
    line = '{"command": "CONNECT", "family": null, "outcome": "no_address", "target": "dual.test", "target_kind": "name"}\n'
    px, pxa = work / "proxies-px-log.jsonl", work / "proxies-pxa-log.jsonl"
    px.write_bytes(line.encode("utf-8"))      # pxa never started a request: its file does not exist
    world = e2e.World("linux", work, None, work / "ca", work / "geo", lambda net: [], work / "s.jsonl", [px, pxa], None, {}, None)
    said = e2e.write_diagnostic_logs(world, report, "dualstack-matrix-linux-2of4")
    assert said.get("proxy_logs") == {"proxies-px": "dualstack-matrix-linux-2of4.mozlog/proxies-px-log.jsonl.gz", "proxies-pxa": mozlog.NO_FILE}, said
    assert gzip.open(report / "dualstack-matrix-linux-2of4.mozlog" / "proxies-px-log.jsonl.gz").read().decode("utf-8") == line
    px.write_text("", encoding="utf-8")
    said = e2e.write_diagnostic_logs(world, report, "dualstack-matrix-linux-2of4")
    assert gzip.open(report / "dualstack-matrix-linux-2of4.mozlog" / "proxies-px-log.jsonl.gz").read() == b"", "a proxy that saw nothing leaves an empty record: that is a reading too"
