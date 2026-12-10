"""A launch of an e2e test is told where it leaves from; no service of the internet is asked (no browser).

The core's ``prepare_session_geo`` measures the exit of a session (``measure_exit``), and with no proxy that is HTTP requests to "what is my
address" services (the address a site sees, and the IPv4 and IPv6 exits). ``tests/_lab_egress.py`` and the session fixture ``_the_lab_declares_the_exit`` of ``tests/conftest.py`` declare the exit of the lab
instead, so that the 222 launches that name neither ``timezone=`` nor ``proxy=`` depend on nothing outside the machine. This file is the proof, on the
real composition of a session and with every way out of the process closed:

* a session composed with the declared exit asks the core's measurement once, gets the zone and the language of the lab database, and opens no
  connection and resolves no name (the socket and the resolver raise, and ``requests`` is not called);
* the same with a zone named by the caller: the question is still asked, and still answered here;
* a question behind a proxy is not answered here: it goes to what answered it before (the gateways of the tests answer it themselves);
* the test that must prove the measurement itself gets the real function against an echo service on loopback, and the services of the core are not asked;
* the conftest holds the declaration for the whole session, and a module-scoped browser is launched after it.
"""
from __future__ import annotations

import ast
import socket
from pathlib import Path

import pytest

import _lab_egress

pytestmark = pytest.mark.unit

TESTS = Path(__file__).resolve().parent


class _Closed(AssertionError):
    pass


@pytest.fixture
def no_way_out(monkeypatch):
    """Every way out of the process raises: the connect, the name lookup, the request. What an offline runner does, said loudly."""
    tried = []

    def closed(what):
        def refuse(*args, **kwargs):
            tried.append(what)
            raise _Closed("%s was asked: a launch of an e2e test must not leave the machine" % what)
        return refuse

    monkeypatch.setattr(socket.socket, "connect", closed("socket.connect"))
    monkeypatch.setattr(socket, "create_connection", closed("socket.create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", closed("socket.getaddrinfo"))
    import requests

    monkeypatch.setattr(requests.sessions.Session, "request", closed("requests"))
    return tried


@pytest.fixture
def declared(monkeypatch, tmp_path):
    """What the session fixture of the conftest installs, installed for one test (the same function, with the patch of the test)."""
    monkeypatch.delenv("STEALTHFOX_GEOIP_MMDB", raising=False)
    exit_ = _lab_egress.install(monkeypatch, tmp_path)
    assert exit_ is not None
    return exit_


def test_a_session_composed_with_the_declared_exit_opens_no_connection_and_gets_the_zone_of_the_lab(declared, no_way_out):
    from invisible_core import prepare_session_geo

    geo = prepare_session_geo("", None, "auto", seed=7)
    assert no_way_out == [], "the composition left the machine: %s" % no_way_out
    assert declared.direct_questions == 1 and declared.proxied_questions == []
    assert geo.exit.seen == _lab_egress.LAB_EGRESS_IP and geo.exit.v4 == _lab_egress.LAB_EGRESS_IP and geo.exit.v6 is None
    assert geo.timezone == "America/New_York" and geo.locale.primary == "en-US", (geo.timezone, geo.locale)


def test_a_zone_named_by_the_caller_does_not_make_the_launch_ask_the_internet(declared, no_way_out):
    from invisible_core import prepare_session_geo

    geo = prepare_session_geo("Europe/Rome", None, "auto", seed=7)
    assert no_way_out == []
    assert declared.direct_questions == 1, "the core asks for the exit even when the zone is named: the question must be answered here"
    assert geo.timezone == "Europe/Rome" and geo.exit.seen == _lab_egress.LAB_EGRESS_IP


def test_the_lab_exit_is_a_public_address_the_lab_database_answers_as_new_york(tmp_path):
    import ipaddress

    import maxminddb

    assert ipaddress.ip_address(_lab_egress.LAB_EGRESS_IP).is_global, "a reserved address is refused by the core as not routable"
    path = tmp_path / "lab.mmdb"
    path.write_bytes(_lab_egress.lab_database_bytes())
    with maxminddb.open_database(str(path)) as reader:
        record = reader.get(_lab_egress.LAB_EGRESS_IP)
    assert record["country"]["iso_code"] == "US" and record["location"]["time_zone"] == "America/New_York", record


def _direct_url():
    """The echo a session with no proxy asks first of all (the one of IPv4): the question each direct measurement makes once."""
    from invisible_core import _geo

    return _geo._NAME_ECHOES["v4"][0]


def test_a_question_behind_a_proxy_goes_to_what_answered_it_before(monkeypatch):
    asked = []
    url = _direct_url()

    def before(url, proxies=None, *args, **kwargs):
        asked.append(proxies)
        return _lab_egress.Reply("203.0.113.9")

    exit_ = _lab_egress.DeclaredExit(before)
    proxies = {"http": "socks5://127.0.0.1:9", "https": "socks5://127.0.0.1:9"}
    assert exit_(url).text == _lab_egress.LAB_EGRESS_IP and asked == []
    assert exit_(url, {}).text == _lab_egress.LAB_EGRESS_IP and asked == []
    assert exit_(url, proxies=proxies, timeout=3).text == "203.0.113.9" and asked == [proxies]
    assert exit_.direct_questions == 2 and exit_.proxied_questions == ["socks5://127.0.0.1:9"]


def test_the_lab_exit_has_no_ipv6_and_an_echo_of_one_family_finds_no_route_to_the_other():
    """The lab exit is an IPv4 address: the echo of IPv4 and the one a site sees answer it, the echo of IPv6 has no route (as on a network with no IPv6)."""
    from invisible_core import _geo

    exit_ = _lab_egress.DeclaredExit(None)
    assert exit_(_geo._NAME_ECHOES["seen"][0]).text == _lab_egress.LAB_EGRESS_IP
    assert exit_(_geo._NAME_ECHOES["v4"][0]).text == _lab_egress.LAB_EGRESS_IP
    with pytest.raises(ConnectionError):
        exit_(_geo._NAME_ECHOES["v6"][0])
    assert exit_.direct_questions == 1, (
        "three echoes were asked with no proxy (the address a site sees, IPv4, IPv6) and %d counted as the question each measurement makes once; "
        "only the first echo of IPv4 is it" % exit_.direct_questions)
    assert _lab_egress.answer(_geo._LITERAL_ECHOES["v4"][0], "203.0.113.7").text == "fl=1\nip=203.0.113.7\nts=0\n"


def test_a_test_that_replaces_the_question_goes_back_to_the_declared_exit_not_to_the_network(monkeypatch, tmp_path):
    """The order a session makes: the fixture of the session installs first, the test's own ``monkeypatch`` replaces and then undoes."""
    from invisible_core import _geo

    url = _direct_url()
    with pytest.MonkeyPatch.context() as session:
        session.setenv("STEALTHFOX_GEOIP_MMDB", str(tmp_path / "set-by-a-leg"))
        declared = _lab_egress.install(session, tmp_path)
        with pytest.MonkeyPatch.context() as test:
            test.setattr(_geo, "_http_get", lambda *a, **k: _lab_egress.Reply("203.0.113.5"))
            assert _geo._http_get(url).text == "203.0.113.5"
        assert _geo._http_get(url).text == _lab_egress.LAB_EGRESS_IP and declared.direct_questions == 1


def test_a_database_set_by_a_leg_is_left_alone_and_none_is_made_when_not_set(monkeypatch, tmp_path):
    monkeypatch.setenv("STEALTHFOX_GEOIP_MMDB", str(tmp_path / "pinned.mmdb"))
    assert _lab_egress.use_the_lab_database(monkeypatch, tmp_path / "made") is None and not (tmp_path / "made").exists()
    monkeypatch.delenv("STEALTHFOX_GEOIP_MMDB")
    made = _lab_egress.use_the_lab_database(monkeypatch, tmp_path / "made")
    import os

    assert made is not None and made.read_bytes() == _lab_egress.lab_database_bytes() and os.environ["STEALTHFOX_GEOIP_MMDB"] == str(made)


def test_the_real_measurement_is_proved_against_an_echo_service_on_loopback(local_egress_echo):
    from invisible_core import _geo, _udp_exit

    found = _geo.measure_exit(None, _udp_exit.stun_servers(None))
    assert found.seen == _lab_egress.LAB_EGRESS_IP
    assert local_egress_echo.questions == 1, "the real function asked %d time(s) and only the echo of the test may be asked" % local_egress_echo.questions
    assert all(url.startswith("http://127.0.0.1:") for urls in _geo._NAME_ECHOES.values() for url in urls)
    assert len(_geo._NAME_ECHOES["v4"]) == 1 and not _geo._NAME_ECHOES["v6"] and not _geo._NAME_ECHOES["seen"], (
        "the lab exit has IPv4 only, and a session with no proxy asks the echo of IPv4: %r" % (_geo._NAME_ECHOES,))


def test_the_conftest_declares_the_exit_for_the_whole_session_and_before_any_module_browser():
    tree = ast.parse((TESTS / "conftest.py").read_text(encoding="utf-8"))
    fixtures = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and getattr(decorator.func, "attr", "") == "fixture":
                    fixtures[node.name] = {kw.arg: getattr(kw.value, "value", None) for kw in decorator.keywords}
    declaration = fixtures.get("_the_lab_declares_the_exit")
    assert declaration == {"scope": "session", "autouse": True}, (
        "the exit of the lab is declared by an autouse fixture of SESSION scope (a module-scoped browser is launched before any function-scoped one): %r"
        % (declaration,))
    assert fixtures["browser"].get("scope") == "module", "the conftest's module browser is the reason for the scope above"


# ---------------------------------------------------------------------------------------------------------------------------------------
#  The question WITH a proxy. The product asks it HTTPS (api.ipify.org:443 THROUGH the proxy), which no gateway of the tests can answer as the
#  service; a proxy of the tests that forwards for real carried it to the internet and the launch was told the address of the machine that runs
#  the test (a GitHub runner whose NAT changed in the middle of a session: ProxyEgressDrifted: the address seen at launch and the one seen later differed). A proxy that forwards
#  for real DECLARES its exit and the lab answers with it; the proxies of the tests are the only roads out of the test process in these tests, so
#  a question that reached one of them without being declared is refused there and fails the test.
# ---------------------------------------------------------------------------------------------------------------------------------------
LEFT = "left the machine"


@pytest.fixture
def what_would_leave(monkeypatch):
    """The CONNECTs a proxy of the tests would have made past loopback, with the internet closed: ``socket.create_connection`` is what every
    forwarding proxy of the tests uses to open its upstream. The list is what a runner would have sent to a service of the internet."""
    left = []
    real = socket.create_connection

    def spy(address, *args, **kwargs):
        host, port = address[0], address[1]
        if host in ("127.0.0.1", "localhost"):
            return real(address, *args, **kwargs)
        left.append("%s:%d" % (host, port))
        raise OSError("%s %s:%d: the internet is closed in this test" % (LEFT, host, port))

    monkeypatch.setattr(socket, "create_connection", spy)
    return left


def _socks5_tcp_only():
    from _socks_servers import Socks5TcpOnly

    proxy = Socks5TcpOnly()
    return proxy, {"server": "socks5://127.0.0.1:%d" % proxy.port}, _lab_egress.LAB_EGRESS_IP


def _socks5_with_credentials():
    # the proxy of tests/test_proxy_socks_auth_e2e.py (a file of the e2e: the class is the one that e2e test launches behind)
    from test_proxy_socks_auth_e2e import _PASS, _USER, _Socks5AuthRecorder

    proxy = _Socks5AuthRecorder()
    return proxy, {"server": "socks5://127.0.0.1:%d" % proxy.port, "username": _USER, "password": _PASS}, _lab_egress.LAB_EGRESS_IP


def _gateway_that_forwards():
    from _socks_servers import EXIT, coherent

    gateway = coherent()
    return gateway, gateway.proxy, EXIT


FORWARDING_PROXIES = [
    pytest.param(_socks5_tcp_only, id="Socks5TcpOnly"),
    pytest.param(_socks5_with_credentials, id="Socks5AuthRecorder"),
    pytest.param(_gateway_that_forwards, id="Gateway"),
]


def _proxies_of(endpoint):
    """The ``proxies`` mapping the core hands ``requests`` for a proxy (``_geo._proxies_for``): the same URL for both schemes, credentials in it."""
    server = endpoint["server"]
    if endpoint.get("username"):
        scheme, rest = server.split("://", 1)
        server = "%s://%s:%s@%s" % (scheme, endpoint["username"], endpoint["password"], rest)
    return {"http": server, "https": server}


def _stun_of(proxy):
    """The STUN servers the measurement asks through ``proxy``: the one its relay answers when it has one, else the defaults (a proxy that
    refuses UDP never sends a datagram)."""
    from _udp_line import measure_servers
    from invisible_core import _udp_exit

    return _udp_exit.stun_servers(measure_servers(proxy) if hasattr(proxy, "measure_servers") else None)


@pytest.mark.parametrize("make", FORWARDING_PROXIES)
def test_the_question_behind_a_proxy_that_forwards_never_reaches_the_internet(make, what_would_leave):
    """THE RED OF THE RUNNER: the lab declares the exit of a launch behind a proxy of the tests with ``DeclaredExit`` over the REAL echo seam. Until
    the proxy declared its exit, the proxied question went to the real function and from it through the proxy to the echo services of the internet."""
    from invisible_core import _geo

    proxy, endpoint, exit_ip = make()
    try:
        declared = _lab_egress.DeclaredExit(_geo._http_get)
        try:
            answer = declared(_direct_url(), _proxies_of(endpoint), timeout=3).text
        except Exception as error:      # the closed internet makes the real function fail: what it SENT is the verdict
            answer = error
    finally:
        proxy.close()
    assert what_would_leave == [], "the question of the exit was carried to the internet through %s: %s" % (endpoint["server"], what_would_leave)
    assert answer == exit_ip, "the proxy declares its exit and the lab answers it: %r" % (answer,)


@pytest.mark.parametrize("make", FORWARDING_PROXIES)
def test_a_forwarding_proxy_refuses_the_question_it_was_not_declared_for_and_the_test_fails(make, what_would_leave):
    """The backstop: the REAL measurement, not behind ``DeclaredExit`` (a test that replaced the question, a launch that does not go through it).
    The proxy refuses to forward the question, names it, and ``nobody_asked_the_world`` (which the autouse fixture of the conftest reads after every
    test) hands it over once. The measurement does not raise for it: no address is seen, and the error says why."""
    import _socks_servers
    from invisible_core import _geo

    _socks_servers.nobody_asked_the_world()
    proxy, endpoint, _exit = make()
    try:
        measured = _geo.measure_exit(endpoint, _stun_of(proxy), timeout=3, budget=6)
    finally:
        proxy.close()
    asked = _socks_servers.nobody_asked_the_world()
    assert measured.seen is None and measured.seen_error is not None, "a proxy that refuses the question gives no address: %r" % (measured,)
    assert what_would_leave == [], "a proxy of the tests forwarded the question of the exit: %s" % what_would_leave
    assert asked and all(endpoint["server"].split("://", 1)[1] in line and ":443" in line for line in asked), asked
    assert _socks_servers.nobody_asked_the_world() == [], "the questions are handed over once"


def test_a_proxy_that_refuses_the_world_keeps_its_question_for_what_answered_it_before():
    """A gateway that refuses everything past loopback (the DoH family, the HTTP proxy) cannot carry the question anywhere: it is not declared, and the
    lab leaves the question to the measurement, which the proxy refuses, as before."""
    from _doh_servers import DohGateway, FakeDoh

    asked = []

    def before(url, proxies=None, *args, **kwargs):
        asked.append(proxies["https"])
        return _lab_egress.Reply("203.0.113.9")

    with FakeDoh({}) as doh, DohGateway("closed", doh) as gateway:
        assert _lab_egress.DeclaredExit(before)(_direct_url(), {"https": gateway.server}).text == "203.0.113.9" and asked == [gateway.server]


def test_a_declared_exit_is_answered_without_asking_anyone_and_is_forgotten_with_the_proxy():
    import _socks_servers

    asked = []

    def before(url, proxies=None, *args, **kwargs):
        asked.append(proxies)
        return _lab_egress.Reply("203.0.113.9")

    exit_ = _lab_egress.DeclaredExit(before)
    url = _direct_url()
    _socks_servers.declare_exit("socks5://127.0.0.1:61999", "198.51.100.77")
    try:
        assert exit_(url, {"https": "socks5://127.0.0.1:61999"}).text == "198.51.100.77"
        assert exit_(url, {"https": "http://user:pw@127.0.0.1:61999"}).text == "198.51.100.77", "the scheme and the credentials are not the identity of a proxy"
        assert asked == [] and len(exit_.proxied_questions) == 2
    finally:
        _socks_servers.forget_exit("socks5://127.0.0.1:61999")
    assert exit_(url, {"https": "socks5://127.0.0.1:61999"}).text == "203.0.113.9" and len(asked) == 1


def test_the_services_a_proxy_refuses_are_the_services_of_the_core():
    """The list the proxies refuse (``_socks_servers.exit_services()``) covers every host the core asks: a name added to the core without it is red here (the
    addresses of the echoes by literal are read from the core into the list, so they are covered by construction)."""
    from urllib.parse import urlsplit

    import _socks_servers
    from invisible_core import _geo

    urls = [url for table in (_geo._NAME_ECHOES, _geo._LITERAL_ECHOES) for group in table.values() for url in group]
    hosts = {urlsplit(url).hostname for url in urls}
    covered = set(_socks_servers.exit_services())
    assert hosts <= covered, sorted(hosts - covered)


def test_the_conftest_fails_every_test_after_which_the_world_was_asked():
    tree = ast.parse((TESTS / "conftest.py").read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and getattr(decorator.func, "attr", "") == "fixture":
                    found[node.name] = ({kw.arg: getattr(kw.value, "value", None) for kw in decorator.keywords}, ast.unparse(node))
    guard = found.get("_no_test_asks_the_world_where_it_leaves_from")
    assert guard is not None and guard[0] == {"autouse": True}, "an autouse fixture reads the questions of the world after every test: %r" % (guard and guard[0],)
    assert "nobody_asked_the_world" in guard[1] and "pytest.fail" in guard[1], "and fails the test when there are any"
