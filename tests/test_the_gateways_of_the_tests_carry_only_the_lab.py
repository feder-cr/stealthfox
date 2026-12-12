"""The proxies of the tests carry only the lab's destinations: any other is refused and recorded, never forwarded.

The e2e tests run in the gate of the candidate, where no test may depend on a real service. A proxy of the tests that relayed a CONNECT or a datagram for
real would carry the background requests of the browser behind it (a name of the vendor, a captive-portal check, a telemetry endpoint) to the internet, and
a verdict would then depend on whether the runner reaches them. What this holds, on the helpers themselves (no browser):

* :func:`_socks_servers.is_lab_destination`: loopback, the documentation ranges, the addresses of this host's own interfaces and ``localhost`` are the lab's;
  a public address, a name of the internet and a public IPv6 address are not (an IPv4-mapped one is judged as the IPv4 address it carries);
* the base :class:`_socks_servers.Gateway` (and with it ``Gateway(tcp_from_exit=True)``): a CONNECT to a public address or to a name is answered with reply 2
  and never opened upstream, a CONNECT to a loopback server is carried; a datagram of the UDP relay to a public address or a name is dropped, one to a lab
  address is sent; each refusal is recorded (time since the gateway started, address type, destination as received, port, protocol ``tcp`` or ``udp``);
* ``Socks5TcpOnly`` and the SOCKS5 server of ``test_proxy_socks_auth_e2e.py`` (``_Socks5AuthRecorder``) do the same for CONNECT;
* the record is written, always, when the gateway is closed, under ``$RUNNER_TEMP/invpw-evidence/<gateway>/`` (the folder the e2e jobs upload), once even
  if the gateway is closed twice; off a runner (no ``RUNNER_TEMP``) nothing is written;
* the gateway of ``test_ipv6_literal_connect_e2e.py``, which narrows the rule to the listener it carries to, still carries the mapped destination and refuses
  a loopback server that is not the one mapped.

* the interfaces of this host: read by ``psutil.net_if_addrs`` in every form it gives (a zone id, upper case, an IPv4-mapped address, an interface with
  no IPv4); a reading that fails (``psutil`` raises or does not import, ``_witness`` does not import, an entry is not an address, no address at all)
  RAISES, in the gateway and in the witness, and is never an empty list (an empty list made every address of this host "not the lab's", silently);
  a guard reads them ONCE, when it is made, and judges every destination against that reading (a browser behind a gateway retried a refused DoH
  hundreds of times per test, and each refusal read the interfaces of the host again in the process of the measurement);
* every refusal says its reason (the lab's rule, or the narrower one of the gateway: the DoH gateway refuses an address of this host by its own rule),
  and the record says once, per gateway, the interfaces it read and how.

Known-bad inputs: a CONNECT to ``8.8.8.8:443`` (a public address), to ``detectportal.firefox.com:80`` (a name) and to a public IPv6 address; a datagram to
``8.8.8.8:443`` and to a name; each must be refused and recorded, and nothing must be opened or sent for it.
"""
from __future__ import annotations

import collections
import json
import socket
import struct
import sys
import threading
import time

import pytest

import _socks_servers as servers
from _ipv6_documentation import V6_NOT_THE_LAB
from _socks_servers import Socks5TcpOnly, coherent, is_lab_destination

pytestmark = pytest.mark.unit

PUBLIC_V4 = "8.8.8.8"
PUBLIC_V6 = V6_NOT_THE_LAB   # an IPv6 destination the lab refuses: of 3fff::/20, and not of ``_socks_servers.LAB_NETWORKS`` nor an echo of the core
NAME = "detectportal.firefox.com"

#: Address types of a SOCKS5 request (RFC 1928).
V4, NAMED, V6 = 1, 3, 4


@pytest.fixture(autouse=True)
def _no_own_addresses(monkeypatch):
    """The addresses of this machine's interfaces are not a fact of the test (a runner may have a public one): none, unless a test names them (or
    undoes this, to read them through a fake ``psutil``)."""
    monkeypatch.setattr(servers, "_own_interfaces", lambda: {})


def _address(host: str, atyp: int) -> bytes:
    if atyp == V4:
        return b"\x01" + socket.inet_aton(host)
    if atyp == V6:
        return b"\x04" + socket.inet_pton(socket.AF_INET6, host)
    return b"\x03" + bytes([len(host)]) + host.encode()


def _connect(port: int, host: str, dport: int, atyp: int, credentials=None):
    """A SOCKS5 CONNECT to ``port`` of 127.0.0.1: the connected socket and the reply code."""
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    if credentials is None:
        s.sendall(b"\x05\x01\x00")
        assert s.recv(2) == b"\x05\x00"
    else:
        user, password = (c.encode() for c in credentials)
        s.sendall(b"\x05\x01\x02")
        assert s.recv(2) == b"\x05\x02"
        s.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password)
        assert s.recv(2) == b"\x01\x00"
    s.sendall(b"\x05\x01\x00" + _address(host, atyp) + struct.pack("!H", dport))
    reply = b""
    while len(reply) < 10:
        chunk = s.recv(10 - len(reply))
        if not chunk:
            break
        reply += chunk
    return s, (reply[1] if len(reply) > 1 else None)


class _Echo:
    """A TCP echo server on 127.0.0.1: the lab's server."""

    def __init__(self):
        self._listener = socket.socket()
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(8)
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    @staticmethod
    def _echo(conn):
        try:
            data = conn.recv(4096)
            conn.sendall(data)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self._listener.close()


def _the_echo_is_carried(port: int, echo_port: int, credentials=None) -> None:
    s, code = _connect(port, "127.0.0.1", echo_port, V4, credentials)
    try:
        assert code == 0, "a CONNECT to a loopback server was refused (reply %s)" % code
        s.sendall(b"ping")
        assert s.recv(4) == b"ping"
    finally:
        s.close()


def _fields(record: dict) -> tuple:
    return record["atyp"], record["destination"], record["port"], record["protocol"]


# -- what is the lab's -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("host", [
    "127.0.0.1", "127.9.9.9", "::1", "::ffff:127.0.0.1", "[::1]", "198.51.100.9", "198.51.100.5", "203.0.113.80", "203.0.113.7", "192.0.2.1",
    "2001:db8::1", "[2001:db8::1]", "localhost", "LOCALHOST", "localhost.", "page.localhost",
])
def test_these_are_the_labs(host):
    assert is_lab_destination(host), host


@pytest.mark.parametrize("host", [
    PUBLIC_V4, "1.1.1.1", PUBLIC_V6, "::ffff:8.8.8.8", "10.9.8.7", "192.168.1.20", "fe80::1", NAME, "api.ipify.org", "stun.l.google.com",
    "example.com", "page.test", "localhost.example.com", "",
])
def test_these_are_not_the_labs(host):
    assert not is_lab_destination(host), host


def test_the_ipv6_destination_the_tests_refuse_is_a_documentation_address_and_not_the_labs():
    """``PUBLIC_V6`` names no service that exists (RFC 9637) and is none of the lab's: a gateway refuses it for that and for no other reason."""
    import ipaddress

    address = ipaddress.ip_address(PUBLIC_V6)
    assert address in ipaddress.ip_network("3fff::/20"), "%s is not of 3fff::/20, the documentation range of IPv6 the tests use" % PUBLIC_V6
    assert not any(address in network for network in servers.LAB_NETWORKS), "%s is of the networks of the lab, so the gateway would carry it" % PUBLIC_V6
    assert not is_lab_destination(PUBLIC_V6)
    assert is_lab_destination("2001:db8::1"), "the control: a documentation address that IS the lab's is carried"


def test_an_address_of_an_interface_of_this_host_is_the_labs_and_no_other_private_one(monkeypatch):
    monkeypatch.setattr(servers, "_own_addresses", lambda: {"10.9.8.7", "fd00::7"})
    assert is_lab_destination("10.9.8.7") and is_lab_destination("fd00::7") and is_lab_destination("::ffff:10.9.8.7")
    assert not is_lab_destination("10.9.8.8") and not is_lab_destination("fd00::8")


# -- the TCP side of the base gateway --------------------------------------------------------------------------------------
@pytest.mark.parametrize("host, atyp", [(PUBLIC_V4, V4), (NAME, NAMED), (PUBLIC_V6, V6)], ids=["public_ipv4", "name", "public_ipv6"])
def test_a_connect_to_a_public_destination_is_refused_recorded_and_never_opened(host, atyp):
    with coherent() as gateway:
        opened = []
        gateway._open_upstream = lambda target: opened.append(target) or pytest.fail("the gateway opened a connection to %s" % (target,))
        s, code = _connect(gateway.port, host, 443, atyp)
        s.close()
        assert code == 2, "the reply to a CONNECT outside the lab is 2 (not allowed): %s" % code
        assert opened == []
        assert len(gateway.guard.records) == 1
        record = gateway.guard.records[0]
        assert _fields(record) == (atyp, host, 443, "tcp"), record
        assert record["t"] >= 0
        assert gateway.guard.refused("tcp") == [(host, 443)] and gateway.guard.refused("udp") == []
        assert (host, 443) in gateway.connects, "the CONNECT is still listed: the test sees what the browser asked for"


def test_a_connect_to_a_loopback_server_is_carried_and_leaves_no_refusal():
    echo = _Echo()
    try:
        with coherent() as gateway:
            _the_echo_is_carried(gateway.port, echo.port)
            assert gateway.guard.records == []
    finally:
        echo.close()


def test_a_gateway_with_credentials_refuses_the_same_way():
    with coherent(user="alice", password="s3cret") as gateway:
        s, code = _connect(gateway.port, PUBLIC_V4, 80, V4, ("alice", "s3cret"))
        s.close()
        assert code == 2 and gateway.guard.refused("tcp") == [(PUBLIC_V4, 80)]


def test_a_gateway_that_leaves_from_its_exit_refuses_a_public_connect_too():
    """``Gateway(tcp_from_exit=True)``: the connection of the gateway would leave from ``exit_host``; to a public address it is never made."""
    with servers.Gateway(udp="refuse", tcp_exit="203.0.113.7", udp_exit="203.0.113.7", exit_host="127.0.0.2", tcp_from_exit=True) as gateway:
        opened = []
        gateway._open_upstream = lambda target: opened.append(target) or pytest.fail("the gateway opened a connection to %s" % (target,))
        s, code = _connect(gateway.port, PUBLIC_V4, 443, V4)
        s.close()
        assert code == 2 and opened == [] and gateway.guard.refused("tcp") == [(PUBLIC_V4, 443)]
    echo = _Echo()
    try:
        with servers.Gateway(udp="refuse", tcp_exit="203.0.113.7", udp_exit="203.0.113.7", exit_host="127.0.0.2", tcp_from_exit=True) as gateway:
            _the_echo_is_carried(gateway.port, echo.port)
            assert gateway.guard.records == []
    finally:
        echo.close()


def test_the_questions_the_gateway_answers_itself_are_not_refusals():
    """The exit question (``api.ipify.org:80``) and the page of ``WEB_NAME`` are the lab's own answers, given before the rule."""
    with coherent() as gateway:
        s, code = _connect(gateway.port, "api.ipify.org", 80, NAMED)
        try:
            assert code == 0
            s.sendall(b"GET / HTTP/1.1\r\nHost: api.ipify.org\r\n\r\n")
            assert gateway.tcp_exit.encode() in s.recv(4096)
        finally:
            s.close()
        s, code = _connect(gateway.port, servers.WEB_NAME, 80, NAMED)
        s.close()
        assert code == 0 and gateway.guard.records == []


# -- the UDP side of the base gateway --------------------------------------------------------------------------------------
def _associate(gateway):
    control = socket.create_connection(("127.0.0.1", gateway.port), timeout=5)
    control.sendall(b"\x05\x01\x00")
    assert control.recv(2) == b"\x05\x00"
    control.sendall(b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00")
    reply = b""
    while len(reply) < 10:
        reply += control.recv(10 - len(reply))
    assert reply[1] == 0, "the association was refused: %r" % reply
    return control, (socket.inet_ntoa(reply[4:8]), int.from_bytes(reply[8:10], "big"))


def _datagram(host: str, port: int, atyp: int, payload: bytes) -> bytes:
    return b"\x00\x00\x00" + _address(host, atyp) + struct.pack("!H", port) + payload


def test_a_datagram_to_a_public_destination_is_dropped_recorded_and_never_sent_and_one_to_a_lab_address_is_sent():
    from _waits import wait_until

    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    server.settimeout(10)
    client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    client.bind(("127.0.0.1", 0))
    with coherent() as gateway:
        sent = []
        carry = gateway._later
        gateway._later = lambda fn, what="a datagram": (sent.append(what), carry(fn, what))
        control, relay = _associate(gateway)
        try:
            client.sendto(_datagram(PUBLIC_V4, 443, V4, b"quic"), relay)
            client.sendto(_datagram(NAME, 443, NAMED, b"quic"), relay)
            client.sendto(_datagram(PUBLIC_V6, 443, V6, b"quic"), relay)
            # the control: the same relay carries a datagram to a lab address (this one is read by the server below)
            client.sendto(_datagram("127.0.0.1", server.getsockname()[1], V4, b"lab"), relay)
            data, _peer = server.recvfrom(4096)
            assert data == b"lab"
            wait_until(lambda: len(gateway.datagrams) >= 4, 30, lambda: time.sleep(0.01))
            assert len(sent) == 1 and sent[0].startswith("the datagram to 127.0.0.1:"), "only the lab's datagram was sent: %s" % sent
            assert [_fields(r) for r in gateway.guard.records] == [
                (V4, PUBLIC_V4, 443, "udp"), (NAMED, NAME, 443, "udp"), (V6, PUBLIC_V6, 443, "udp")]
            assert gateway.guard.refused("tcp") == []
            assert {(h, p) for h, p, _d in gateway.datagrams} >= {(PUBLIC_V4, 443), (NAME, 443)}, "the datagrams read are still listed"
            assert gateway.send_errors == []
        finally:
            control.close()
            client.close()
            server.close()


def test_the_documentation_addresses_and_the_fake_stun_are_the_labs_on_the_relay():
    client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    client.bind(("127.0.0.1", 0))
    client.settimeout(10)
    with coherent() as gateway:
        control, relay = _associate(gateway)
        try:
            request = b"\x00\x01\x00\x00\x21\x12\xa4\x42" + b"txid-of-12by"
            for number in (servers.STUN_NUMBER, servers.MEASURE_NUMBER):
                client.sendto(_datagram(number, servers.STUN_PORT, V4, request), relay)
                answer, _peer = client.recvfrom(4096)
                assert answer[10:12] == b"\x01\x01"
            client.sendto(_datagram(servers.STUN_NAME, servers.STUN_PORT, NAMED, request), relay)
            answer, _peer = client.recvfrom(4096)
            assert answer[10:12] == b"\x01\x01"
            assert gateway.guard.records == []
        finally:
            control.close()
            client.close()


def test_forward_only_to_only_narrows():
    """A host the test lists that is not the lab's is not forwarded either: the list never reopens the rule."""
    client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    client.bind(("127.0.0.1", 0))
    with coherent() as gateway:
        gateway.forward_only_to = {PUBLIC_V4}
        sent = []
        carry = gateway._later
        gateway._later = lambda fn, what="a datagram": (sent.append(what), carry(fn, what))
        control, relay = _associate(gateway)
        try:
            from _waits import wait_until

            client.sendto(_datagram(PUBLIC_V4, 443, V4, b"quic"), relay)
            wait_until(lambda: gateway.guard.records, 30, lambda: time.sleep(0.01))
            assert sent == [] and gateway.guard.refused("udp") == [(PUBLIC_V4, 443)]
        finally:
            control.close()
            client.close()


# -- the other proxies -----------------------------------------------------------------------------------------------------
def test_the_tcp_only_proxy_refuses_a_public_connect_and_carries_a_loopback_one():
    echo = _Echo()
    proxy = Socks5TcpOnly()
    try:
        for host, atyp in ((PUBLIC_V4, V4), (NAME, NAMED), (PUBLIC_V6, V6)):
            s, code = _connect(proxy.port, host, 443, atyp)
            s.close()
            assert code == 2, (host, code)
        assert [_fields(r) for r in proxy.guard.records] == [(V4, PUBLIC_V4, 443, "tcp"), (NAMED, NAME, 443, "tcp"), (V6, PUBLIC_V6, 443, "tcp")]
        _the_echo_is_carried(proxy.port, echo.port)
        assert len(proxy.guard.records) == 3
    finally:
        proxy.close()
        echo.close()


def test_the_proxy_that_asks_for_the_exit_still_fails_the_test_that_asked_the_world():
    """The question of the exit keeps its own backstop (``asks_the_world``) ahead of the rule, so a proxy that forgot to declare its exit is a red with its name."""
    proxy = Socks5TcpOnly()
    try:
        s, code = _connect(proxy.port, "api.ipify.org", 443, NAMED)
        s.close()
        assert code == 2 and len(servers.nobody_asked_the_world()) == 1
        assert proxy.guard.records == [], "the question of the exit is the backstop's, not a destination the rule refused"
    finally:
        proxy.close()


def test_the_socks5_server_with_authentication_refuses_a_public_connect_and_carries_a_loopback_one():
    from test_proxy_socks_auth_e2e import _USER, _PASS, _Socks5AuthRecorder

    echo = _Echo()
    proxy = _Socks5AuthRecorder()
    try:
        s, code = _connect(proxy.port, PUBLIC_V4, 443, V4, (_USER, _PASS))
        s.close()
        assert code == 2
        s, code = _connect(proxy.port, NAME, 80, NAMED, (_USER, _PASS))
        s.close()
        assert code == 2
        assert [_fields(r) for r in proxy.guard.records] == [(V4, PUBLIC_V4, 443, "tcp"), (NAMED, NAME, 80, "tcp")]
        _the_echo_is_carried(proxy.port, echo.port, (_USER, _PASS))
        assert len(proxy.guard.records) == 2 and (_USER, _PASS) in proxy.seen_creds
    finally:
        proxy.close()
        echo.close()


def test_the_doh_gateway_records_what_it_refuses_and_its_relay_is_the_labs_only():
    from _doh_servers import DohGateway, FakeDoh

    with FakeDoh({}) as doh, DohGateway("gw", doh, udp="relay") as gateway:
        s, code = _connect(gateway.port, PUBLIC_V4, 443, V4)
        s.close()
        assert code == 2 and gateway.refused == [(PUBLIC_V4, 443)]
        assert [_fields(r) for r in gateway.guard.records] == [(V4, PUBLIC_V4, 443, "tcp")]


def test_the_gateway_of_the_ipv6_literal_test_carries_only_what_it_maps():
    from test_ipv6_literal_connect_e2e import DOCUMENTATION, _GatewayToALocalListener, _Listener

    with _Listener() as listener:
        gateway = _GatewayToALocalListener({(DOCUMENTATION, 80): ("127.0.0.1", listener.port)})
        try:
            s, code = _connect(gateway.port, DOCUMENTATION, 80, V6)
            try:
                assert code == 0, "the mapped destination was not carried"
                s.sendall(b"GET / HTTP/1.1\r\n\r\n")
                assert s.recv(4096).startswith(b"HTTP/1.1 200")
            finally:
                s.close()
            s, code = _connect(gateway.port, "127.0.0.1", listener.port ^ 1, V4)        # loopback, but not the listener it maps to
            s.close()
            assert code == 2
            s, code = _connect(gateway.port, PUBLIC_V4, 443, V4)
            s.close()
            assert code == 2
            assert gateway.refused == [("127.0.0.1", listener.port ^ 1), (PUBLIC_V4, 443)]
            assert gateway.documentation_connects() == [(DOCUMENTATION, 80, V6)]
            assert [r["outcome"] for r in gateway.records] == [
                "carried to the listener of the lab", "refused", "refused"]
        finally:
            gateway.close()


# -- the record ------------------------------------------------------------------------------------------------------------
def test_the_record_is_written_when_the_gateway_is_closed_under_the_evidence_folder_and_once(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    gateway = coherent()
    s, code = _connect(gateway.port, NAME, 80, NAMED)
    s.close()
    assert code == 2
    gateway.close()
    gateway.close()
    files = sorted((tmp_path / "invpw-evidence").rglob("*.json"))
    assert sorted(f.name for f in files) == ["refused-destinations.json", "stun-bindings.json"], files   # one folder, once: the record and the STUN bindings next to it
    files = [f for f in files if f.name == "refused-destinations.json"]
    assert files[0].parent.parent.name == "socks5-gateway" and files[0].name == "refused-destinations.json"
    written = json.loads(files[0].read_text(encoding="utf-8"))
    assert written["gateway"] == "socks5-gateway"
    assert [_fields(r) for r in written["refused"]] == [(NAMED, NAME, 80, "tcp")] and written["refused"][0]["t"] >= 0


def test_a_gateway_that_refused_nothing_still_leaves_its_record(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    proxy = Socks5TcpOnly()
    proxy.close()
    files = sorted((tmp_path / "invpw-evidence" / "socks5-tcp-only").rglob("refused-destinations.json"))
    assert len(files) == 1 and json.loads(files[0].read_text(encoding="utf-8"))["refused"] == []


def test_off_a_runner_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    monkeypatch.chdir(tmp_path)
    gateway = coherent()
    s, _code = _connect(gateway.port, NAME, 80, NAMED)
    s.close()
    gateway.close()
    assert list(tmp_path.rglob("*")) == []
    assert servers.LabGuard("x").write_evidence() is None


# -- the interfaces of this host -------------------------------------------------------------------------------------------
_AF_LINK = -1   # psutil.AF_LINK on Windows: a MAC address, not an IP one
_Snicaddr = collections.namedtuple("snicaddr", "family address netmask broadcast ptp")


def _entry(family, address):
    return _Snicaddr(family, address, None, None, None)


#: What ``psutil.net_if_addrs()`` gives on a Windows runner, in its own forms: a MAC entry, an upper-case link-local address with a zone id, the
#: loopback pseudo-interface, an IPv4-mapped address, an interface with IPv6 only.
WINDOWS_LIKE = {
    "Ethernet": [_entry(_AF_LINK, "00-0D-3A-5B-1C-2D"), _entry(socket.AF_INET, "10.1.0.52"), _entry(socket.AF_INET6, "FE80::1C2D:3A5B%12")],
    "Loopback Pseudo-Interface 1": [_entry(socket.AF_INET6, "::1"), _entry(socket.AF_INET, "127.0.0.1")],
    "vEthernet (nat)": [_entry(socket.AF_INET6, "::FFFF:10.1.0.53")],
    "Teredo Tunneling Pseudo-Interface": [_entry(socket.AF_INET6, "2001:0:2851:782C::1")],
}


class _FakePsutil:
    __version__ = "fake"

    def __init__(self, table=None, error=None):
        self._table, self._error = table, error

    def net_if_addrs(self):
        if self._error is not None:
            raise self._error
        return self._table


def _real_interfaces(monkeypatch, psutil_module):
    """Undo the fixture (the real readers of ``_socks_servers`` and ``_witness``) and put ``psutil_module`` (None: not importable) in place of psutil."""
    monkeypatch.undo()
    monkeypatch.setitem(sys.modules, "psutil", psutil_module)


@pytest.mark.parametrize("broken", ["psutil_raises", "psutil_does_not_import", "the_witness_does_not_import"])
def test_interfaces_that_cannot_be_read_raise_and_are_never_an_empty_list(monkeypatch, broken):
    """The old reader returned an empty set on any failure: every address of this host then read as "not the lab's" and nothing said why."""
    if broken == "psutil_raises":
        _real_interfaces(monkeypatch, _FakePsutil(error=OSError("GetAdaptersAddresses failed")))
    elif broken == "psutil_does_not_import":
        _real_interfaces(monkeypatch, None)
    else:
        _real_interfaces(monkeypatch, _FakePsutil(WINDOWS_LIKE))
        monkeypatch.setitem(sys.modules, "_witness", None)
    for read in (servers._own_addresses, lambda: is_lab_destination("10.1.0.52"), lambda: servers.LabGuard("x")):
        with pytest.raises(Exception) as raised:
            read()
        assert type(raised.value).__name__ == "HostInterfacesUnreadable" or isinstance(raised.value, ImportError), raised.value
    # loopback and the documentation ranges are decided without the interfaces
    assert is_lab_destination("127.0.0.1") and is_lab_destination("198.51.100.5")


@pytest.mark.parametrize("table", [{}, {"Ethernet": [_entry(socket.AF_INET, "not-an-address")]}],
                         ids=["no_address_at_all", "an_entry_is_not_an_address"])
def test_an_empty_list_and_an_entry_that_is_not_an_address_are_a_failed_reading(monkeypatch, table):
    _real_interfaces(monkeypatch, _FakePsutil(table))
    with pytest.raises(Exception) as raised:
        servers._own_addresses()
    assert type(raised.value).__name__ == "HostInterfacesUnreadable", raised.value


def test_the_forms_psutil_gives_on_windows_are_read_as_the_addresses_they_are_and_written_once(tmp_path, monkeypatch):
    _real_interfaces(monkeypatch, _FakePsutil(WINDOWS_LIKE))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    for host in ("10.1.0.52", "::ffff:10.1.0.52", "fe80::1c2d:3a5b", "FE80::1C2D:3A5B%5", "[fe80::1c2d:3a5b%12]", "10.1.0.53", "2001:0:2851:782c::1"):
        assert is_lab_destination(host), host
    assert not is_lab_destination("10.1.0.54") and not is_lab_destination("fe80::1")
    path = servers.LabGuard("forms").write_evidence()
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["host_interfaces"]["interfaces"] == {
        "Ethernet": ["10.1.0.52", "fe80::1c2d:3a5b"], "Loopback Pseudo-Interface 1": ["::1", "127.0.0.1"],
        "vEthernet (nat)": ["10.1.0.53"], "Teredo Tunneling Pseudo-Interface": ["2001:0:2851:782c::1"]}
    assert "psutil.net_if_addrs()" in written["host_interfaces"]["read_by"]


def test_every_refusal_says_its_reason_and_the_doh_gateway_refuses_an_address_of_this_host_by_its_own_rule(monkeypatch):
    """In the gate a DoH gateway refused CONNECTs to an address of the runner (the witness of a probe): by its own rule (loopback only), which the
    record did not say. The base gateway judges the same address the lab's, and refuses a public one and a name by the lab's rule."""
    from _doh_servers import DohGateway, FakeDoh

    interfaces = {"Ethernet": ["10.1.0.52"], "lo": ["127.0.0.1"]}
    monkeypatch.setattr(servers, "_own_interfaces", lambda: interfaces)
    with FakeDoh({}) as doh, DohGateway("gw", doh) as gateway:
        s, code = _connect(gateway.port, "10.1.0.52", 61272, V4)
        s.close()
        assert code == 2
        [record] = [r for r in gateway.guard.records if r["destination"] == "10.1.0.52"]
        assert record["reason"].startswith("past loopback: the DoH gateway carries only loopback"), record
        assert gateway.guard.evidence()["host_interfaces"]["interfaces"] == interfaces
    with coherent() as gateway:
        gateway._open_upstream = lambda target: pytest.fail("the gateway opened a connection to %s" % (target,))
        for host, atyp in ((PUBLIC_V4, V4), (NAME, NAMED)):
            s, code = _connect(gateway.port, host, 443, atyp)
            s.close()
            assert code == 2
        assert [(r["destination"], r["reason"]) for r in gateway.guard.records] == [
            (PUBLIC_V4, "8.8.8.8 is not loopback, not in a documentation range and not one of the 2 addresses of this host's interfaces read when the gateway was made"),
            (NAME, "a name that is not localhost: a gateway of the tests resolves no name, the question would leave the machine")]
        assert is_lab_destination("10.1.0.52")
        written = gateway.guard.evidence()
        assert written["host_interfaces"]["interfaces"] == interfaces and [r["reason"] for r in written["refused"]] == [
            r["reason"] for r in gateway.guard.records]


class _CountingPsutil(_FakePsutil):
    """A ``psutil`` that counts how many times the interfaces were listed."""

    def __init__(self, table):
        super().__init__(table)
        self.readings = 0

    def net_if_addrs(self):
        self.readings += 1
        return super().net_if_addrs()


#: The address of the DoH the core declares (``network.trr.bootstrapAddr``): a gateway of the lab refuses it, and the browser behind it retries.
DECLARED_DOH = "162.159.61.4"


def test_a_guard_reads_the_interfaces_once_however_many_destinations_it_refuses(monkeypatch):
    """A gateway of the gate refused 117 and 254 CONNECTs to the declared DoH in two single tests (2296 in one leg): each refusal read the interfaces of
    the host again (``psutil.net_if_addrs``) in the process that runs the core's UDP measurement. The guard reads them once, when it is made, and judges
    every destination against that reading, so N refusals are N records and one reading, and the reason says when the reading was made."""
    psutil = _CountingPsutil(WINDOWS_LIKE)
    _real_interfaces(monkeypatch, psutil)
    refusals = 40
    with coherent() as gateway:
        assert psutil.readings == 1, "the guard reads the interfaces when it is made: %d readings" % psutil.readings
        gateway._open_upstream = lambda target: pytest.fail("the gateway opened a connection to %s" % (target,))
        for _ in range(refusals):
            s, code = _connect(gateway.port, DECLARED_DOH, 443, V4)
            s.close()
            assert code == 2
        assert gateway.guard.refused("tcp") == [(DECLARED_DOH, 443)] * refusals
        # an address of an interface is still the lab's, judged against the same reading; a datagram is judged the same way
        assert gateway.guard.admits("10.1.0.52", 443, V4, "tcp") and gateway.guard.admits("fe80::1c2d:3a5b", 443, V6, "udp")
        assert not gateway.guard.admits(PUBLIC_V4, 443, V4, "udp")
        assert psutil.readings == 1, "the interfaces of the host were read %d times for %d refusals and 3 decisions; once, when the guard was "             "made, is the rule" % (psutil.readings, refusals)
        assert {r["reason"] for r in gateway.guard.records if r["destination"] == DECLARED_DOH} == {
            "162.159.61.4 is not loopback, not in a documentation range and not one of the 6 addresses of this host's interfaces read when the gateway"
            " was made"}


def test_a_witness_that_cannot_read_the_interfaces_again_keeps_the_arrival_and_raises_when_read(monkeypatch):
    import _witness

    with _witness.Witness("127.0.0.1") as witness:
        def broken():
            raise _witness.HostInterfacesUnreadable("psutil.net_if_addrs() failed")

        monkeypatch.setattr(_witness, "host_addresses", broken)
        assert witness._is_host("10.200.0.1"), "an arrival the witness cannot judge is kept as the host's: a direct send is never hidden"
        with pytest.raises(_witness.HostInterfacesUnreadable):
            witness.heard()
        with pytest.raises(_witness.HostInterfacesUnreadable):
            witness.heard_foreign()
