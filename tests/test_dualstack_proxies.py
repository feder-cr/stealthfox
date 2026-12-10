"""The fake proxies of the dual-stack lab (``_dualstack_proxies``) do what their docstring says, on loopback only.

FamilyTargets on the IPv4 and the IPv6 loopback (TCP and UDP, the same port for both families) answer with the family of the socket they listen on, so the family a connection arrived by is
read from the SITE, and the record of the proxy is a second witness. A fake resolver gives a name with both families, one with IPv6 only and one with IPv4 only. What is held:

* HTTP and SOCKS5, under each exit policy, for each of the five targets of the lab (``lab.DESTINATIONS``): the family used is a function of the policy and of what the target offers,
  and a target the policy cannot reach is a failure with its own code (SOCKS5 0x03 for a literal, 0x04 for a name; HTTP 502), recorded;
* the ATYP of a SOCKS5 request is the one the client sent (1, 3, 4); credentials (RFC 1929 and Basic) are asked when configured;
* SOCKS5 UDP ``both`` / ``v4`` / ``none`` towards IPv4 and IPv6 sites, the relay living as long as the control connection;
* SOCKS4 (a literal) and SOCKS4a (a name), the absolute form of an HTTP request forwarded in origin form, HTTPS with a certificate made here;
* nothing outside the lab is dialled or written in the record; every thread of a proxy is gone after ``stop``;
* the command line prints its ports and READY, serves, and closes on SIGTERM (CTRL_BREAK on Windows).

Needs the IPv6 loopback: without it the tests FAIL and say so (a machine without it cannot run the lab).
"""
from __future__ import annotations

import json
import select
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

import h2.config
import h2.connection
import h2.events
import pytest

import _dualstack_dns as dns
import _dualstack_lab as lab
import _dualstack_proxies as px
from _doh_servers import make_certificate

pytestmark = pytest.mark.unit

LOOP4 = lab.v4(127, 0, 0, 1)
LOOP6 = lab.v6(0, 0, 0, 0, 0, 0, 0, 1)
#: Outside the lab (the shared address space of RFC 6598): a proxy must refuse these without dialling.
OUTSIDE4 = lab.v4(100, 64, 0, 1)
OUTSIDE_NAMED = lab.v4(100, 64, 0, 2)
#: A socket or a wait that has not finished in this many seconds is stuck, not slow: a bound for a failure message, never a pace.
DEAD_MAN = 20.0
DUAL, V6ONLY, V4ONLY, FALLBACK, OUTSIDE_NAME = lab.NAMES["dual"], lab.NAMES["v6only"], lab.NAMES["v4only"], "fallback.test", "outside.test"


def resolve(name: str) -> List[Tuple[int, str]]:
    """The fake resolver: the IPv4 address is listed FIRST for the dual name, so a policy that puts IPv6 first has to reorder what it was given."""
    table = {DUAL: [(4, LOOP4), (6, LOOP6)], V6ONLY: [(6, LOOP6)], V4ONLY: [(4, LOOP4)], FALLBACK: [(6, LOOP6), (4, LOOP4)], OUTSIDE_NAME: [(4, OUTSIDE_NAMED)]}
    return list(table.get(name, []))


# ---------------------------------------------------------------------------------------------------------------------------------------------- the sites

def _bind_pair(kind: int) -> Tuple[socket.socket, socket.socket]:
    """One IPv4 and one IPv6 loopback socket of ``kind`` on the SAME port (a name of two families has one port)."""
    last: Optional[OSError] = None
    for _ in range(50):
        first = socket.socket(socket.AF_INET, kind)
        second = socket.socket(socket.AF_INET6, kind)
        try:
            first.bind((LOOP4, 0))
            second.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            second.bind((LOOP6, first.getsockname()[1]))
        except OSError as failure:
            last = failure
            first.close()
            second.close()
            continue
        return first, second
    pytest.fail("no port was free on both the IPv4 and the IPv6 loopback in 50 tries (last error: %s)" % last)


class FamilyTargets:
    """TCP and UDP sites on both loopbacks. A TCP site reads one request head and answers ``HTTP 200`` whose body is its family (4 or 6); a UDP site answers the datagram with it."""

    def __init__(self) -> None:
        self.heads: List[str] = []
        self.udp_families: List[int] = []
        self._lock = threading.Lock()
        self._stop_r, self._stop_w = socket.socketpair()
        self._sockets: Dict[socket.socket, Tuple[str, int]] = {}
        self._threads: List[threading.Thread] = []

    def start(self) -> None:
        try:
            probe = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            probe.bind((LOOP6, 0))
            probe.close()
        except OSError as failure:
            pytest.fail("this machine has no IPv6 loopback address (%s): the dual-stack lab cannot be tested without it" % failure)
        tcp4, tcp6 = _bind_pair(socket.SOCK_STREAM)
        udp4, udp6 = _bind_pair(socket.SOCK_DGRAM)
        only4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        only4.bind((LOOP4, 0))
        for listener in (tcp4, tcp6, only4):
            listener.listen(32)
        self.tcp_port, self.udp_port, self.v4_only_port = tcp4.getsockname()[1], udp4.getsockname()[1], only4.getsockname()[1]
        for sock, what in ((tcp4, ("tcp", 4)), (tcp6, ("tcp", 6)), (only4, ("tcp", 4)), (udp4, ("udp", 4)), (udp6, ("udp", 6))):
            self._sockets[sock] = what
        self._loop_thread = self._spawn(self._loop)

    def _spawn(self, target: Callable[..., None], *args: Any) -> threading.Thread:
        thread = threading.Thread(target=target, args=args, daemon=True, name="site-%s" % target.__name__)
        with self._lock:
            self._threads.append(thread)
        thread.start()
        return thread

    def _loop(self) -> None:
        while True:
            ready, _, _ = select.select(list(self._sockets) + [self._stop_r], [], [])
            if self._stop_r in ready:
                return
            for sock in ready:
                transport, family = self._sockets[sock]
                if transport == "tcp":
                    conn, _peer = sock.accept()
                    self._spawn(self._answer, conn, family)
                    continue
                try:
                    data, source = sock.recvfrom(65535)
                except OSError:
                    continue
                with self._lock:
                    self.udp_families.append(family)
                sock.sendto(str(family).encode(), source)

    def _answer(self, conn: socket.socket, family: int) -> None:
        with conn:
            conn.settimeout(DEAD_MAN)
            try:
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        return
                    data += chunk
                with self._lock:
                    self.heads.append(data.split(b"\r\n\r\n", 1)[0].decode("latin-1"))
                body = str(family).encode()
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
            except OSError:
                return

    def stop(self) -> List[str]:
        self._stop_w.close()
        for thread in list(self._threads):
            thread.join(DEAD_MAN)
        survivors = [t.name for t in self._threads if t.is_alive()]
        for sock in self._sockets:
            sock.close()
        self._stop_r.close()
        return survivors


@pytest.fixture(scope="module")
def sites():
    found = FamilyTargets()
    found.start()
    yield found
    survivors = found.stop()
    assert not survivors, "the test sites left threads alive after stop: %s" % survivors


# ---------------------------------------------------------------------------------------------------------------------------------------------- the proxies under test

class Records:
    """What the proxies of a test wrote: a list read after the fact, and ``wait_for`` that returns when a record that satisfies the predicate has arrived (no sleep)."""

    def __init__(self) -> None:
        self._items: List[Dict[str, Any]] = []
        self._arrived = threading.Condition()

    def __call__(self, record: Dict[str, Any]) -> None:
        with self._arrived:
            self._items.append(record)
            self._arrived.notify_all()

    def all(self) -> List[Dict[str, Any]]:
        with self._arrived:
            return list(self._items)

    def of(self, proxy: px.Proxy) -> List[Dict[str, Any]]:
        return [r for r in self.all() if r["proxy"] == proxy.config.name]

    def wait_for(self, proxy: px.Proxy, what: str, **fields: Any) -> Dict[str, Any]:
        def match() -> Optional[Dict[str, Any]]:
            for record in self._items:
                if record["proxy"] == proxy.config.name and all(record.get(k) == v for k, v in fields.items()):
                    return record
            return None

        with self._arrived:
            if not self._arrived.wait_for(lambda: match() is not None, DEAD_MAN):
                pytest.fail("no record of %s (%s) from %s in %.0f s; the records were: %s" % (what, fields, proxy.config.name, DEAD_MAN, json.dumps(self._items, sort_keys=True)))
            return match()  # type: ignore[return-value]


class Env:
    def __init__(self, resolver: px.Resolver) -> None:
        self.records = Records()
        self.resolver = resolver
        self.proxies: List[px.Proxy] = []

    def proxy(self, kind: str, host: str = LOOP4, allow: Tuple[Any, ...] = (), **options: Any) -> px.Proxy:
        config = px.ProxyConfig(name="%s-%d" % (kind, len(self.proxies)), kind=kind, host=host, port=0, **options)
        started = px.Proxy(config, self.resolver, self.records, allow)
        started.start()
        self.proxies.append(started)
        return started


@pytest.fixture
def env(sites):
    """A factory of started proxies on the fake resolver; each is stopped after the test and must leave no thread (of its own or of the test) alive."""
    before = set(threading.enumerate())
    made = Env(resolve)
    yield made
    survivors: List[str] = []
    for proxy in made.proxies:
        survivors += proxy.stop()
    assert not survivors, "proxies left threads alive after stop: %s" % survivors
    left = sorted(t.name for t in threading.enumerate() if t not in before and t.is_alive())
    assert not left, "threads started during the test are still alive after the proxies stopped: %s" % left


# ---------------------------------------------------------------------------------------------------------------------------------------------- clients

def read_head(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
    return data


def read_to_end(sock: socket.socket) -> bytes:
    data = b""
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            return data
        data += chunk


def recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise AssertionError("the proxy closed after %d of %d bytes" % (len(data), size))
        data += chunk
    return data


def body_of(response: bytes) -> str:
    return response.split(b"\r\n\r\n", 1)[1].decode("latin-1") if b"\r\n\r\n" in response else ""


def status_of(head: bytes) -> int:
    return int(head.split(b" ", 2)[1])


GET = b"GET /family HTTP/1.1\r\nHost: site\r\nConnection: close\r\n\r\n"


def connect_to_proxy(port: int, via: str = LOOP4, cafile: Optional[Path] = None) -> socket.socket:
    raw = socket.create_connection((via, port), timeout=DEAD_MAN)
    if cafile is None:
        return raw
    return ssl.create_default_context(cafile=str(cafile)).wrap_socket(raw, server_hostname="proxy.test")


def http_connect(proxy: px.Proxy, target: str, extra: str = "", via: str = LOOP4, cafile: Optional[Path] = None) -> Tuple[int, Optional[str]]:
    """``CONNECT target``, then ``GET`` through the tunnel: (status of the CONNECT, the body the site answered or None when there was no tunnel)."""
    with connect_to_proxy(proxy.port, via, cafile) as sock:
        sock.sendall(("CONNECT %s HTTP/1.1\r\nHost: %s\r\n%s\r\n" % (target, target, extra)).encode())
        status = status_of(read_head(sock))
        if status != 200:
            return status, None
        sock.sendall(GET)
        return status, body_of(read_to_end(sock))


def http_absolute(proxy: px.Proxy, url: str, extra: str = "", via: str = LOOP4, cafile: Optional[Path] = None) -> Tuple[int, str]:
    """An absolute-form request (what a browser sends an HTTP proxy for an http page): (status, body)."""
    host = url.split("/")[2]
    with connect_to_proxy(proxy.port, via, cafile) as sock:
        sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nProxy-Connection: keep-alive\r\n%s\r\n" % (url, host, extra)).encode())
        response = read_to_end(sock)
    return status_of(response), body_of(response)


class Socks5Reply(NamedTuple):
    sock: socket.socket
    rep: int
    atyp: int
    host: str
    port: int


def address_bytes(atyp: int, host: str) -> bytes:
    if atyp == 1:
        return socket.inet_pton(socket.AF_INET, host)
    if atyp == 4:
        return socket.inet_pton(socket.AF_INET6, host)
    return bytes((len(host),)) + host.encode()


def socks5_request(proxy: px.Proxy, command: int, atyp: int, host: str, port: int, via: str = LOOP4, user: Optional[str] = None, password: Optional[str] = None) -> Socks5Reply:
    sock = connect_to_proxy(proxy.port, via)
    sock.sendall(b"\x05\x01\x02" if user is not None else b"\x05\x01\x00")
    chosen = recv_exact(sock, 2)
    assert chosen == (b"\x05\x02" if user is not None else b"\x05\x00"), "the greeting was answered %r" % chosen
    if user is not None:
        sock.sendall(b"\x01" + bytes((len(user),)) + user.encode() + bytes((len(password or ""),)) + (password or "").encode())
        assert recv_exact(sock, 2) == b"\x01\x00", "the credentials were refused"
    sock.sendall(bytes((5, command, 0, atyp)) + address_bytes(atyp, host) + struct.pack(">H", port))
    head = recv_exact(sock, 4)
    bound_atyp = head[3]
    if bound_atyp == 1:
        bound = socket.inet_ntop(socket.AF_INET, recv_exact(sock, 4))
    elif bound_atyp == 4:
        bound = socket.inet_ntop(socket.AF_INET6, recv_exact(sock, 16))
    else:
        raise AssertionError("the reply carries ATYP %d" % bound_atyp)
    (bound_port,) = struct.unpack(">H", recv_exact(sock, 2))
    return Socks5Reply(sock, head[1], bound_atyp, bound, bound_port)


def socks5_get(proxy: px.Proxy, atyp: int, host: str, port: int, via: str = LOOP4) -> Tuple[int, Optional[str]]:
    """CONNECT then GET: (reply code, the body the site answered or None)."""
    reply = socks5_request(proxy, 1, atyp, host, port, via)
    with reply.sock:
        if reply.rep != 0:
            return reply.rep, None
        reply.sock.sendall(GET)
        return reply.rep, body_of(read_to_end(reply.sock))


# ---------------------------------------------------------------------------------------------------------------------------------------------- the five targets

def host_of(key: str) -> str:
    return {"dual": DUAL, "v6only": V6ONLY, "v4only": V4ONLY, "lit4": LOOP4, "lit6": LOOP6}[key]


def target_of(key: str, sites: FamilyTargets) -> Tuple[int, str, str]:
    """(SOCKS5 ATYP, host, the text of the CONNECT target) of one destination of the lab, standing at the TCP port of the sites."""
    host = host_of(key)
    atyp = {"lit4": 1, "lit6": 4}.get(key, 3)
    text = "[%s]" % host if key == "lit6" else host
    return atyp, host, "%s:%d" % (text, sites.tcp_port)


def offered(key: str) -> Tuple[int, ...]:
    """The families a target is reachable by: what the fake resolver lists for a name, the family of a literal."""
    literal = px.address_of(host_of(key))
    if literal is None:
        return tuple(sorted({family for family, _address in resolve(host_of(key))}))
    return (literal[0],)


def expected_family(policy: str, families: Tuple[int, ...]) -> Optional[int]:
    """The family an exit of ``policy`` leaves by when the target is reachable by ``families``: the first of its wishes that the target offers (4 + 6 = 10), None when none is."""
    first = 6 if policy.startswith("v6") else 4
    wishes = [first] + ([10 - first] if policy.endswith("first") else [])
    return next((family for family in wishes if family in families), None)


# ---------------------------------------------------------------------------------------------------------------------------------------------- HTTP and SOCKS5 under every policy

@pytest.mark.parametrize("key", lab.DESTINATIONS)
@pytest.mark.parametrize("policy", px.POLICIES)
@pytest.mark.parametrize("kind", [px.HTTP, px.SOCKS5])
def test_the_family_a_proxy_leaves_by_is_a_function_of_its_policy_and_of_the_target(env, sites, kind, policy, key):
    atyp, host, connect_target = target_of(key, sites)
    families = offered(key)
    want = expected_family(policy, families)
    proxy = env.proxy(kind, policy=policy)
    if kind == px.HTTP:
        status, body = http_connect(proxy, connect_target)
        worked, code = status == 200, status
    else:
        code, body = socks5_get(proxy, atyp, host, sites.tcp_port)
        worked = code == 0
    records = env.records.of(proxy)
    seen = "%s proxy, policy %s, target %s (offers %s): reply %s, site saw %r, records %s" % (kind, policy, key, families, code, body, json.dumps(records, sort_keys=True))
    assert len(records) == 1, "one request must leave one record: " + seen
    record = records[0]
    assert record["target_kind"] == {"lit4": "lit4", "lit6": "lit6"}.get(key, "name"), "the target was recorded as the wrong kind: " + seen
    if want is not None:
        assert worked and body == str(want), "the exit must be IPv%d: %s" % (want, seen)
        assert record["family"] == want and record["outcome"] == px.OK, "the record must say IPv%d: %s" % (want, seen)
        return
    literal = atyp != 3
    assert not worked and body is None, "no family of the policy is offered, the request must fail: " + seen
    assert code == (502 if kind == px.HTTP else (0x03 if literal else 0x04)), "the failure code is wrong: " + seen
    assert record["family"] is None and record["outcome"] == (px.FAMILY_NOT_ALLOWED if literal else px.NO_ADDRESS), "the failure must be recorded: " + seen


def test_a_first_family_that_cannot_connect_falls_back_to_the_other(env, sites):
    with pytest.raises(OSError):
        socket.create_connection((LOOP6, sites.v4_only_port), timeout=DEAD_MAN).close()
    proxy = env.proxy(px.HTTP, policy=px.V6FIRST)
    status, body = http_connect(proxy, "%s:%d" % (FALLBACK, sites.v4_only_port))
    records = env.records.of(proxy)
    assert (status, body) == (200, "4"), "the IPv6 address is first and refused, the IPv4 one must serve: status %s, body %r, records %s" % (status, body, records)
    assert records[0]["family"] == 4 and records[0]["outcome"] == px.OK, "the record must say IPv4: %s" % records


@pytest.mark.parametrize("atyp, host", [(1, LOOP4), (3, DUAL), (4, LOOP6)])
def test_the_atyp_of_a_socks5_request_is_recorded_as_the_client_sent_it(env, sites, atyp, host):
    proxy = env.proxy(px.SOCKS5)
    code, body = socks5_get(proxy, atyp, host, sites.tcp_port)
    records = env.records.of(proxy)
    assert code == 0 and body in ("4", "6"), "CONNECT with ATYP %d to %s: reply %s, body %r" % (atyp, host, code, body)
    assert [r["atyp"] for r in records] == [atyp], "the client sent ATYP %d, the record says %s" % (atyp, records)


def test_a_socks5_proxy_listening_on_ipv6_serves_a_name_of_both_families(env, sites):
    proxy = env.proxy(px.SOCKS5, host=LOOP6)
    code, body = socks5_get(proxy, 3, DUAL, sites.tcp_port, via=LOOP6)
    assert (code, body) == (0, "6"), "reached over the IPv6 loopback: reply %s, body %r, records %s" % (code, body, env.records.of(proxy))


# ---------------------------------------------------------------------------------------------------------------------------------------------- credentials

def test_socks5_asks_for_the_credentials_it_is_configured_with(env, sites):
    proxy = env.proxy(px.SOCKS5, user="u", password="p")
    with socket.create_connection((LOOP4, proxy.port), timeout=DEAD_MAN) as bare:
        bare.sendall(b"\x05\x01\x00")
        assert recv_exact(bare, 2) == b"\x05\xff", "a client that offers only 'no authentication' must be told there is no acceptable method"
    env.records.wait_for(proxy, "a greeting with no acceptable method", command="AUTH", outcome=px.NO_METHOD)
    with socket.create_connection((LOOP4, proxy.port), timeout=DEAD_MAN) as wrong:
        wrong.sendall(b"\x05\x01\x02")
        assert recv_exact(wrong, 2) == b"\x05\x02"
        wrong.sendall(b"\x01\x01u\x01x")
        assert recv_exact(wrong, 2) == b"\x01\x01", "a wrong password must be answered with a failure status"
    env.records.wait_for(proxy, "a refused login", command="AUTH", outcome=px.AUTH_FAILED)
    reply = socks5_request(proxy, 1, 1, LOOP4, sites.tcp_port, user="u", password="p")
    with reply.sock:
        reply.sock.sendall(GET)
        body = body_of(read_to_end(reply.sock))
    assert reply.rep == 0 and body == "4", "the right credentials must serve: reply %s, body %r" % (reply.rep, body)


def test_an_http_proxy_asks_for_basic_credentials_when_configured(env, sites):
    proxy = env.proxy(px.HTTP, user="u", password="p")
    target = "%s:%d" % (LOOP4, sites.tcp_port)
    status, _ = http_connect(proxy, target)
    assert status == 407, "a request with no credentials must get 407, got %s" % status
    env.records.wait_for(proxy, "a refused request", outcome=px.AUTH_FAILED)
    status, body = http_connect(proxy, target, "Proxy-Authorization: Basic dTpw\r\n")
    assert (status, body) == (200, "4"), "the Basic credentials u:p must serve: status %s, body %r" % (status, body)


# ---------------------------------------------------------------------------------------------------------------------------------------------- SOCKS5 UDP

def udp_request(atyp: int, host: str, port: int, payload: bytes = b"ping") -> bytes:
    return b"\x00\x00\x00" + bytes((atyp,)) + address_bytes(atyp, host) + struct.pack(">H", port) + payload


def udp_answer(data: bytes) -> Tuple[int, str, bytes]:
    """(ATYP, source address, payload) of a datagram of the relay."""
    assert data[:3] == b"\x00\x00\x00", "the relay's datagram has the header %r" % data[:3]
    atyp = data[3]
    size = 4 if atyp == 1 else 16
    host = socket.inet_ntop(socket.AF_INET if atyp == 1 else socket.AF_INET6, data[4:4 + size])
    return atyp, host, data[4 + size + 2:]


def udp_client(via: str) -> socket.socket:
    sock = socket.socket(socket.AF_INET6 if ":" in via else socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((via, 0))
    sock.settimeout(DEAD_MAN)
    return sock


def associate(proxy: px.Proxy, via: str) -> Socks5Reply:
    return socks5_request(proxy, 3, 4 if ":" in via else 1, via, 0, via=via)


@pytest.mark.parametrize("via", [LOOP4, LOOP6])
def test_socks5_udp_both_relays_to_ipv4_and_ipv6_sites_and_lives_as_long_as_its_control_connection(env, sites, via):
    proxy = env.proxy(px.SOCKS5, host=via, udp=px.UDP_BOTH)
    control = associate(proxy, via)
    assert control.rep == 0 and control.host == via, "BND.ADDR must be the local address of the control connection (%s): reply %s, bound %s" % (via, control.rep, control.host)
    assert control.atyp == (4 if ":" in via else 1), "BND.ADDR carries ATYP %d for a control connection over %s" % (control.atyp, via)
    client = udp_client(via)
    try:
        for atyp, host, family in ((1, LOOP4, 4), (4, LOOP6, 6)):
            client.sendto(udp_request(atyp, host, sites.udp_port), (control.host, control.port))
            answer_atyp, source, payload = udp_answer(client.recvfrom(65535)[0])
            assert (answer_atyp, source, payload) == (atyp, host, str(family).encode()), "datagram to the IPv%d site: ATYP %d, source %s, payload %r" % (family, answer_atyp, source, payload)
            out = env.records.wait_for(proxy, "the datagram out", command="UDP", direction="out", family=family, outcome=px.FORWARDED)
            assert out["atyp"] == atyp, "the datagram was sent with ATYP %d: %s" % (atyp, out)
            env.records.wait_for(proxy, "the datagram back", command="UDP", direction="in", family=family, outcome=px.DELIVERED, atyp=atyp)
        client.sendto(udp_request(3, DUAL, sites.udp_port), (control.host, control.port))
        answer_atyp, source, payload = udp_answer(client.recvfrom(65535)[0])
        assert (answer_atyp, payload) == (4, b"6"), "a datagram to a dual name under v6first must leave by IPv6: ATYP %d, payload %r" % (answer_atyp, payload)
    finally:
        client.close()
    control.sock.close()
    env.records.wait_for(proxy, "the end of the association", command="UDP_ASSOCIATE", outcome=px.CLOSED)


def test_socks5_udp_v4_relays_only_ipv4_and_drops_and_records_ipv6(env, sites):
    proxy = env.proxy(px.SOCKS5, udp=px.UDP_V4)
    control = associate(proxy, LOOP4)
    client = udp_client(LOOP4)
    mark = len(sites.udp_families)
    try:
        client.sendto(udp_request(4, LOOP6, sites.udp_port), (control.host, control.port))
        dropped = env.records.wait_for(proxy, "the dropped datagram", command="UDP", direction="out", outcome=px.DROPPED_FAMILY)
        assert dropped["family"] == 6 and dropped["atyp"] == 4, "the IPv6 datagram must be recorded as dropped with its family: %s" % dropped
        client.sendto(udp_request(1, LOOP4, sites.udp_port), (control.host, control.port))
        _atyp, _source, payload = udp_answer(client.recvfrom(65535)[0])
        assert payload == b"4", "an IPv4 datagram must still be relayed: payload %r" % payload
        client.sendto(udp_request(3, DUAL, sites.udp_port), (control.host, control.port))
        _atyp, _source, payload = udp_answer(client.recvfrom(65535)[0])
        assert payload == b"4", "a dual name must go out by IPv4 when the relay carries IPv4 only: payload %r" % payload
    finally:
        client.close()
        control.sock.close()
    reached = sites.udp_families[mark:]
    assert reached == [4, 4], "the IPv6 site must not receive anything; the sites saw families %s" % reached
    forwarded = [r for r in env.records.of(proxy) if r.get("outcome") == px.FORWARDED]
    assert all(r["family"] == 4 for r in forwarded), "no datagram may be recorded as forwarded over IPv6: %s" % forwarded


SITES_OF = {4: (1, LOOP4), 6: (4, LOOP6)}


def _udp_round(env, sites, proxy, sent: Tuple[int, ...]) -> Tuple[List[int], List[Dict[str, Any]]]:
    """Send one datagram to the loopback site of each family of ``sent``; (the families the sites saw, the records of the datagrams going out). The datagrams are sent one after the other:
    a relayed one is answered, a dropped one is awaited by its record, so no clock decides."""
    control = associate(proxy, LOOP4)
    client = udp_client(LOOP4)
    mark = len(sites.udp_families)
    try:
        for family in sent:
            atyp, host = SITES_OF[family]
            client.sendto(udp_request(atyp, host, sites.udp_port), (control.host, control.port))
            env.records.wait_for(proxy, "the datagram to the IPv%d site" % family, command="UDP", direction="out", family=family)
            if [r for r in env.records.of(proxy) if r.get("direction") == "out" and r.get("family") == family and r.get("outcome") == px.FORWARDED]:
                udp_answer(client.recvfrom(65535)[0])
    finally:
        client.close()
        control.sock.close()
    out = [r for r in env.records.of(proxy) if r.get("command") == "UDP" and r.get("direction") == "out"]
    return sites.udp_families[mark:], out


@pytest.mark.parametrize("udp", [px.UDP_BOTH, px.UDP_STRICT])
@pytest.mark.parametrize("policy,carried,refused", [(px.V4, 4, 6), (px.V6, 6, 4)])
def test_socks5_udp_both_and_strict_carry_only_the_families_of_the_exit_policy(env, sites, udp, policy, carried, refused):
    """The relay is coherent with the exit (the core's rule: it carries every family the exit has and none the exit lacks): the families of ``preference(policy)``, as for the connections."""
    proxy = env.proxy(px.SOCKS5, udp=udp, policy=policy)
    reached, out = _udp_round(env, sites, proxy, (refused, carried))
    assert reached == [carried], "under policy %s only the IPv%d site may receive a datagram; the sites saw families %s" % (policy, carried, reached)
    dropped = [r for r in out if r["outcome"] == px.DROPPED_FAMILY]
    assert [r["family"] for r in dropped] == [refused], "the datagram to the IPv%d site must be dropped and recorded with its family: %s" % (refused, out)
    assert [r["family"] for r in out if r["outcome"] == px.FORWARDED] == [carried], "only the IPv%d datagram may be forwarded: %s" % (carried, out)


@pytest.mark.parametrize("udp", [px.UDP_BOTH, px.UDP_STRICT])
@pytest.mark.parametrize("policy", [px.V6FIRST, px.V4FIRST])
def test_socks5_udp_both_and_strict_carry_both_families_when_the_policy_has_both(env, sites, udp, policy):
    proxy = env.proxy(px.SOCKS5, udp=udp, policy=policy)
    reached, out = _udp_round(env, sites, proxy, (4, 6))
    assert sorted(reached) == [4, 6], "under policy %s both sites must receive a datagram; the sites saw families %s" % (policy, reached)
    assert not [r for r in out if r["outcome"] == px.DROPPED_FAMILY], "no datagram may be dropped for its family under %s: %s" % (policy, out)


@pytest.mark.parametrize("policy", [px.V4, px.V6])
def test_socks5_udp_extra_carries_both_families_whatever_the_policy_is(env, sites, policy):
    """``extra`` is the incoherent relay: it carries the family the exit lacks."""
    assert px.UDP_EXTRA in px.UDP_MODES, "the mode extra must be in the vocabulary of the udp modes"
    proxy = env.proxy(px.SOCKS5, udp=px.UDP_EXTRA, policy=policy)
    reached, out = _udp_round(env, sites, proxy, (4, 6))
    assert sorted(reached) == [4, 6], "extra under policy %s must relay to both sites; the sites saw families %s" % (policy, reached)
    assert not [r for r in out if r["outcome"] == px.DROPPED_FAMILY], "extra must not drop a family: %s" % out


def test_socks5_udp_extra_is_read_from_a_configuration():
    config = px.ProxyConfig.from_dict({"name": "x", "type": "socks5", "host": LOOP4, "port": 0, "policy": "v4", "udp": "extra"})
    assert config.udp == px.UDP_EXTRA, "a configuration with udp extra must be accepted: %s" % config


def test_socks5_udp_none_refuses_the_association_with_reply_7(env):
    proxy = env.proxy(px.SOCKS5, udp=px.UDP_NONE)
    control = associate(proxy, LOOP4)
    control.sock.close()
    assert control.rep == 0x07, "UDP ASSOCIATE must be refused with reply 0x07, got 0x%02x" % control.rep
    refused = env.records.wait_for(proxy, "the refused association", command="UDP_ASSOCIATE", outcome=px.UDP_REFUSED)
    assert refused["udp"] == px.UDP_NONE, "the record must carry the udp mode: %s" % refused


# ---------------------------------------------------------------------------------------------------------------------------------------------- SOCKS4

def socks4_request(ip: bytes, name: Optional[str], dst: int) -> bytes:
    request = b"\x04\x01" + struct.pack(">H", dst) + ip + b"user\x00"
    return request + (name.encode() + b"\x00" if name is not None else b"")


def socks4_get(proxy: px.Proxy, ip: bytes, name: Optional[str], sites: FamilyTargets) -> Tuple[int, Optional[str]]:
    with socket.create_connection((LOOP4, proxy.port), timeout=DEAD_MAN) as sock:
        sock.sendall(socks4_request(ip, name, sites.tcp_port))
        reply = recv_exact(sock, 8)
        assert reply[0] == 0, "a SOCKS4 reply starts with version byte 0, got %d" % reply[0]
        if reply[1] != 0x5A:
            return reply[1], None
        sock.sendall(GET)
        return reply[1], body_of(read_to_end(sock))


def test_socks4_connects_to_an_ipv4_literal(env, sites):
    proxy = env.proxy(px.SOCKS4)
    code, body = socks4_get(proxy, socket.inet_aton(LOOP4), None, sites)
    record = env.records.of(proxy)[0]
    assert (code, body) == (0x5A, "4"), "SOCKS4 CONNECT to an IPv4 literal: reply 0x%02x, body %r" % (code, body)
    assert (record["target_kind"], record["family"], record["atyp"]) == ("lit4", 4, None), "the record of a SOCKS4 literal: %s" % record


def test_socks4_refuses_an_ipv4_literal_when_the_policy_is_ipv6_only(env, sites):
    proxy = env.proxy(px.SOCKS4, policy=px.V6)
    code, body = socks4_get(proxy, socket.inet_aton(LOOP4), None, sites)
    record = env.records.of(proxy)[0]
    assert (code, body) == (0x5B, None), "SOCKS4 to an IPv4 literal under policy v6 must be rejected (0x5B): 0x%02x" % code
    assert record["outcome"] == px.FAMILY_NOT_ALLOWED and record["family"] is None, "the rejection must be recorded: %s" % record


def test_socks4_has_no_field_for_a_literal_that_is_not_ipv4(env):
    proxy = env.proxy(px.SOCKS4)
    with pytest.raises(OSError):
        socket.inet_aton(LOOP6)        # the request has four bytes for the address: no client can send an IPv6 literal
    assert env.records.of(proxy) == [], "nothing was sent, so nothing may be recorded: %s" % env.records.of(proxy)


def test_socks4a_serves_a_name_and_records_it_as_a_name(env, sites):
    proxy = env.proxy(px.SOCKS4)
    code, body = socks4_get(proxy, b"\x00\x00\x00\x01", DUAL, sites)
    record = env.records.of(proxy)[0]
    assert (code, body) == (0x5A, "6"), "SOCKS4a CONNECT to a dual name under v6first: reply 0x%02x, body %r" % (code, body)
    assert (record["target_kind"], record["target"], record["family"]) == ("name", DUAL, 6), "the record of a SOCKS4a name: %s" % record


# ---------------------------------------------------------------------------------------------------------------------------------------------- HTTP forms and HTTPS

def url_of(key: str, sites: FamilyTargets) -> str:
    _atyp, _host, target = target_of(key, sites)
    return "http://%s/family" % target


@pytest.mark.parametrize("key", ["dual", "lit4", "lit6"])
def test_an_absolute_form_request_is_forwarded_in_origin_form(env, sites, key):
    proxy = env.proxy(px.HTTP)
    mark = len(sites.heads)
    status, body = http_absolute(proxy, url_of(key, sites))
    want = expected_family(px.V6FIRST, offered(key))
    record = env.records.of(proxy)[0]
    assert (status, body) == (200, str(want)), "absolute-form GET to %s: status %s, body %r (wanted IPv%s)" % (key, status, body, want)
    assert (record["command"], record["form"], record["family"]) == ("GET", "absolute", want), "the record of an absolute-form request: %s" % record
    head = sites.heads[mark:]
    assert len(head) == 1 and head[0].startswith("GET /family HTTP/1.1\r\n"), "the site must get the request line in origin form, it got %r" % head
    assert "proxy-connection" not in head[0].lower(), "hop-by-hop proxy headers must not reach the site: %r" % head


@pytest.fixture
def certificate(tmp_path):
    return make_certificate(tmp_path, dns_names=("proxy.test",), ip_addresses=(LOOP4,))[:2]


def test_an_https_proxy_serves_connect_and_absolute_form_behind_tls(env, sites, certificate):
    cert, key = certificate
    proxy = env.proxy(px.HTTPS, cert=str(cert), key=str(key))
    status, body = http_connect(proxy, "%s:%d" % (DUAL, sites.tcp_port), cafile=cert)
    assert (status, body) == (200, "6"), "CONNECT through TLS to a dual name under v6first: status %s, body %r" % (status, body)
    status, body = http_absolute(proxy, url_of("lit4", sites), cafile=cert)
    assert (status, body) == (200, "4"), "absolute form through TLS to an IPv4 literal: status %s, body %r" % (status, body)
    forms = [(r["command"], r["form"], r["type"]) for r in env.records.of(proxy)]
    assert forms == [("CONNECT", "connect", "https"), ("GET", "absolute", "https")], "the records of an https proxy: %s" % forms


# ---------------------------------------------------------------------------------------------------------------------------------------------- the lab only

def test_a_target_outside_the_lab_is_refused_without_being_dialled_or_written(env):
    http = env.proxy(px.HTTP)
    socks5 = env.proxy(px.SOCKS5)
    socks4 = env.proxy(px.SOCKS4)
    status, _ = http_connect(http, "%s:80" % OUTSIDE4)
    reply = socks5_request(socks5, 1, 1, OUTSIDE4, 80)
    reply.sock.close()
    with socket.create_connection((LOOP4, socks4.port), timeout=DEAD_MAN) as sock:
        sock.sendall(socks4_request(socket.inet_aton(OUTSIDE4), None, 80))
        reply4 = recv_exact(sock, 8)[1]
    assert (status, reply.rep, reply4) == (403, 0x02, 0x5B), "an address outside the lab must be refused (HTTP 403, SOCKS5 0x02, SOCKS4 0x5B); got %s, 0x%02x, 0x%02x" % (status, reply.rep, reply4)
    records = env.records.all()
    assert len(records) == 3 and all(r["outcome"] == px.OUTSIDE_LAB and r["target"] is None and r["family"] is None for r in records), "the refusals must be recorded without the address: %s" % records
    assert OUTSIDE4 not in json.dumps(records), "an address outside the lab must never be written in the record: %s" % records


def test_an_address_the_resolver_gives_outside_the_lab_is_refused_too(env):
    proxy = env.proxy(px.SOCKS5)
    reply = socks5_request(proxy, 1, 3, OUTSIDE_NAME, 80)
    reply.sock.close()
    records = env.records.of(proxy)
    assert reply.rep == 0x02, "a name that resolves outside the lab must be refused (0x02), got 0x%02x" % reply.rep
    assert records[0]["outcome"] == px.OUTSIDE_LAB and OUTSIDE_NAMED not in json.dumps(records), "the refusal must be recorded without the address: %s" % records


def test_an_address_the_allow_file_names_passes_the_guard(env, tmp_path):
    # The decision is read without sending anything: a test that is not e2e never leaves the machine, and nothing here could answer at a public address.
    allowed = tmp_path / "allow.json"
    allowed.write_text(json.dumps(["%s/32" % OUTSIDE4]), encoding="utf-8")
    networks = px.load_networks(allowed)
    assert [str(n) for n in networks] == ["%s/32" % OUTSIDE4], "the allow file must load as the networks it lists: %s" % list(networks)
    with_file = env.proxy(px.SOCKS5, allow=networks)
    dial, candidates = with_file._candidates(OUTSIDE4, False)
    assert (dial.outcome, dial.target, candidates) == (px.OK, OUTSIDE4, [(4, OUTSIDE4)]), "an address of the allow file must pass the guard and be tried: %s, %s" % (dial, candidates)
    assert px.inside_lab(LOOP4, with_file.networks), "the allow file adds to loopback and the documentation ranges, it does not replace them"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(["not-a-network"]), encoding="utf-8")
    with pytest.raises(ValueError):
        px.load_networks(bad)


def test_the_same_address_without_the_allow_file_is_refused_and_not_written(env):
    proxy = env.proxy(px.SOCKS5)
    dial, candidates = proxy._candidates(OUTSIDE4, False)
    assert (dial.outcome, dial.target, candidates) == (px.OUTSIDE_LAB, None, []), "without the allow file the address is outside the lab and is not tried: %s, %s" % (dial, candidates)
    reply = socks5_request(proxy, 1, 1, OUTSIDE4, 80)
    reply.sock.close()
    assert reply.rep == 0x02, "a CONNECT to it must be refused (0x02), got 0x%02x" % reply.rep
    assert OUTSIDE4 not in json.dumps(env.records.all()), "an address outside the lab must never be written in the record: %s" % env.records.all()


# ---------------------------------------------------------------------------------------------------------------------------------------------- the lab's DNS

class DnsFixture(NamedTuple):
    port: int
    queries: List[Dict[str, object]]


def _serve_zone(zone: Dict[str, Dict[str, List[str]]]):
    queries: List[Dict[str, object]] = []
    server = dns.ZoneServer([LOOP4], 0, zone, queries.append, "unit")
    server.start()
    return server, DnsFixture(server._sockets[0].getsockname()[1], queries)   # the UDP socket is the first one made


def test_the_lab_resolver_asks_a_and_aaaa_and_gives_what_the_zone_has():
    server, found = _serve_zone(lab.ZONE_RECORDS)
    try:
        resolver = px.DnsResolver(LOOP4, found.port)
        for name, records in lab.ZONE_RECORDS.items():
            want = [(4, a) for a in records.get("A", [])] + [(6, a) for a in records.get("AAAA", [])]
            assert resolver(name) == want, "%s: the zone has %s, the resolver gave %s" % (name, want, resolver(name))
        assert resolver("missing.test") == [], "a name the zone does not have must give an empty list"
    finally:
        server.stop()
    asked = {(q["name"], q["type"]) for q in found.queries}
    assert {("dual.test", "A"), ("dual.test", "AAAA"), ("missing.test", "A"), ("missing.test", "AAAA")} <= asked, "the lab DNS must have been asked for A and AAAA of each name: %s" % sorted(asked)


def test_a_proxy_that_resolves_with_the_lab_dns_reaches_the_site_the_zone_names(env, sites):
    server, found = _serve_zone({DUAL: {"A": [LOOP4], "AAAA": [LOOP6]}})
    try:
        env.resolver = px.DnsResolver(LOOP4, found.port)
        proxy = env.proxy(px.HTTP)
        status, body = http_connect(proxy, "%s:%d" % (DUAL, sites.tcp_port))
    finally:
        server.stop()
    assert (status, body) == (200, "6"), "a name of both families through the proxy and the lab DNS: status %s, body %r, records %s" % (status, body, env.records.of(proxy))
    asked = sorted(str(q["type"]) for q in found.queries)
    assert asked == ["A", "AAAA"], "the proxy must ask the lab DNS once for each family, it asked %s" % asked


# ---------------------------------------------------------------------------------------------------------------------------------------------- SOCKS5 UDP, strict (RFC 1928 section 7)

def test_strict_udp_accepts_the_first_datagram_and_binds_the_association_to_its_source_port(env, sites):
    proxy = env.proxy(px.SOCKS5, udp=px.UDP_STRICT)
    control = associate(proxy, LOOP4)
    first, other = udp_client(LOOP4), udp_client(LOOP4)
    mark = len(sites.udp_families)
    try:
        first.sendto(udp_request(1, LOOP4, sites.udp_port), (control.host, control.port))
        assert udp_answer(first.recvfrom(65535)[0])[2] == b"4", "the first datagram must be relayed and answered"
        other_port = other.getsockname()[1]
        other.sendto(udp_request(1, LOOP4, sites.udp_port), (control.host, control.port))
        dropped = env.records.wait_for(proxy, "the datagram of another source port", command="UDP", direction="out", outcome=px.DROPPED_SOURCE)
        assert dropped["source_port"] == other_port and dropped["reason"] == "bound", "the drop must name the source port and say the association was bound: %s" % dropped
        first.sendto(udp_request(1, LOOP4, sites.udp_port), (control.host, control.port))
        assert udp_answer(first.recvfrom(65535)[0])[2] == b"4", "the bound source must still be served after a foreign datagram"
    finally:
        first.close()
        other.close()
        control.sock.close()
    reached = sites.udp_families[mark:]
    assert reached == [4, 4], "only the two datagrams of the bound source may reach the site; the sites saw families %s" % reached


def test_strict_udp_holds_the_association_to_the_source_the_client_declared(env, sites):
    proxy = env.proxy(px.SOCKS5, udp=px.UDP_STRICT)
    declared, stranger = udp_client(LOOP4), udp_client(LOOP4)
    control = socks5_request(proxy, 3, 1, LOOP4, declared.getsockname()[1])
    mark = len(sites.udp_families)
    try:
        assert control.rep == 0, "UDP ASSOCIATE with a declared source must be granted: reply %s" % control.rep
        stranger.sendto(udp_request(1, LOOP4, sites.udp_port), (control.host, control.port))
        dropped = env.records.wait_for(proxy, "the datagram of an undeclared source", command="UDP", direction="out", outcome=px.DROPPED_SOURCE)
        assert dropped["source_port"] == stranger.getsockname()[1] and dropped["reason"] == "declared", "the drop must say the source is not the declared one: %s" % dropped
        declared.sendto(udp_request(1, LOOP4, sites.udp_port), (control.host, control.port))
        assert udp_answer(declared.recvfrom(65535)[0])[2] == b"4", "the declared source must be served, even after a stranger came first"
    finally:
        declared.close()
        stranger.close()
        control.sock.close()
    assert sites.udp_families[mark:] == [4], "only the declared source's datagram may reach the site; the sites saw %s" % sites.udp_families[mark:]


def test_strict_udp_relays_to_both_families_like_both(env, sites):
    proxy = env.proxy(px.SOCKS5, udp=px.UDP_STRICT)
    control = associate(proxy, LOOP4)
    client = udp_client(LOOP4)
    try:
        for atyp, host, family in ((1, LOOP4, 4), (4, LOOP6, 6)):
            client.sendto(udp_request(atyp, host, sites.udp_port), (control.host, control.port))
            answered = udp_answer(client.recvfrom(65535)[0])
            assert (answered[0], answered[2]) == (atyp, str(family).encode()), "strict must relay to the IPv%d site: %s" % (family, answered)
    finally:
        client.close()
        control.sock.close()


# ---------------------------------------------------------------------------------------------------------------------------------------------- HTTP/2 CONNECT (RFC 9113 section 8.5)

def h2_connect(proxy: px.Proxy, authority: str, cafile: Path) -> Tuple[Optional[int], str]:
    """CONNECT in an h2 stream with the ``:authority`` EXACTLY as given, then GET through the stream: (status, what the site answered: its body, or empty)."""
    context = ssl.create_default_context(cafile=str(cafile))
    context.set_alpn_protocols(["h2"])
    sock = context.wrap_socket(socket.create_connection((LOOP4, proxy.port), timeout=DEAD_MAN), server_hostname="proxy.test")
    try:
        assert sock.selected_alpn_protocol() == "h2", "the proxy must pick h2 when it is offered: it picked %r" % sock.selected_alpn_protocol()
        conn = h2.connection.H2Connection(config=h2.config.H2Configuration(client_side=True, header_encoding="utf-8"))
        conn.initiate_connection()
        conn.send_headers(1, [(":method", "CONNECT"), (":authority", authority)])
        sock.sendall(conn.data_to_send())
        status: Optional[int] = None
        received = b""
        done = False
        while not done:
            data = sock.recv(65536)
            if not data:
                break
            for event in conn.receive_data(data):
                if isinstance(event, h2.events.ResponseReceived):
                    status = int(dict(event.headers)[":status"])
                    if status == 200:
                        conn.send_data(1, GET)
                elif isinstance(event, h2.events.DataReceived):
                    received += event.data
                    conn.acknowledge_received_data(event.flow_controlled_length, event.stream_id)
                elif isinstance(event, (h2.events.StreamEnded, h2.events.StreamReset)):
                    done = True
            out = conn.data_to_send()
            if out:
                sock.sendall(out)
        return status, body_of(received)
    finally:
        sock.close()


H2_CASES = {
    "name": (lambda port: "%s:%d" % (DUAL, port), 200, "6", px.OK, "name"),
    "ipv4": (lambda port: "%s:%d" % (LOOP4, port), 200, "4", px.OK, "lit4"),
    "ipv6-in-brackets": (lambda port: "[%s]:%d" % (LOOP6, port), 200, "6", px.OK, "lit6"),
    "ipv6-without-brackets": (lambda port: "%s:%d" % (LOOP6, port), 400, "", px.BAD_AUTHORITY, None),
    "name-that-does-not-resolve": (lambda port: "nowhere.test:%d" % port, 502, "", px.NO_ADDRESS, "name"),
}


@pytest.mark.parametrize("case", sorted(H2_CASES))
def test_an_h2_connect_is_served_by_its_authority_and_the_raw_authority_is_recorded(env, sites, certificate, case):
    cert, key = certificate
    build, status_wanted, body_wanted, outcome, kind = H2_CASES[case]
    authority = build(sites.tcp_port)
    proxy = env.proxy(px.HTTPS, cert=str(cert), key=str(key), h2=True)
    mark = len(sites.heads)
    status, body = h2_connect(proxy, authority, cert)
    records = env.records.of(proxy)
    seen = "case %s, :authority %r: status %s, body %r, records %s" % (case, authority, status, body, json.dumps(records, sort_keys=True))
    assert (status, body) == (status_wanted, body_wanted), "the answer to the CONNECT is wrong: " + seen
    assert len(records) == 1, "one CONNECT must leave one record: " + seen
    record = records[0]
    assert (record["form"], record["command"], record["outcome"], record["status"], record["target_kind"]) == ("h2", "CONNECT", outcome, status_wanted, kind), "the record is wrong: " + seen
    assert record["authority"] == authority, "the proxy must record :authority exactly as it arrived: " + seen
    if status_wanted != 200:
        assert len(sites.heads) == mark, "a CONNECT the proxy refused must not have reached a site (the proxy does not correct the authority): " + seen


def test_an_https_proxy_with_h2_still_serves_a_client_that_does_not_ask_for_it(env, sites, certificate):
    cert, key = certificate
    proxy = env.proxy(px.HTTPS, cert=str(cert), key=str(key), h2=True)
    status, body = http_connect(proxy, "%s:%d" % (DUAL, sites.tcp_port), cafile=cert)
    records = env.records.of(proxy)
    assert (status, body) == (200, "6"), "an HTTP/1.1 CONNECT over TLS without ALPN: status %s, body %r, records %s" % (status, body, records)
    assert records[0]["form"] == "connect", "the request was not h2 and must not be recorded as one: %s" % records


def test_h2_is_an_option_of_an_https_proxy_only():
    with pytest.raises(ValueError, match="https proxy"):
        px.ProxyConfig.from_dict({"name": "a", "type": "http", "host": LOOP4, "h2": True})
    assert px.ProxyConfig.from_dict({"name": "a", "type": "https", "host": LOOP4, "cert": "c", "key": "k", "h2": True}).h2 is True


# ---------------------------------------------------------------------------------------------------------------------------------------------- configuration, closing, command line

def test_a_config_with_a_mistake_is_refused_with_the_mistake_named(tmp_path):
    for raw, words in (({"name": "a", "type": "gopher", "host": LOOP4}, "gopher"), ({"name": "a", "type": "http", "host": LOOP4, "policy": "v5"}, "v5"),
                       ({"name": "a", "type": "https", "host": LOOP4}, "cert and key"), ({"name": "a", "type": "socks5", "host": LOOP4, "user": "u"}, "go together"),
                       ({"name": "a", "type": "http", "host": LOOP4, "colour": 1}, "colour")):
        with pytest.raises(ValueError, match=words):
            px.ProxyConfig.from_dict(raw)
    twin = tmp_path / "twin.json"
    twin.write_text(json.dumps([{"name": "a", "type": "http", "host": LOOP4}, {"name": "a", "type": "socks5", "host": LOOP4}]), encoding="utf-8")
    with pytest.raises(ValueError, match="same name"):
        px.load_configs(twin)


def test_stopping_a_proxy_closes_its_connections_relays_and_threads(env, sites):
    proxy = env.proxy(px.SOCKS5)
    control = associate(proxy, LOOP4)
    tunnel = socks5_request(proxy, 1, 1, LOOP4, sites.tcp_port)
    idle = socket.create_connection((LOOP4, proxy.port), timeout=DEAD_MAN)
    try:
        survivors = proxy.stop()
        assert survivors == [], "threads outlived stop(): %s" % survivors
        assert control.sock.recv(1) == b"" and tunnel.sock.recv(1) == b"", "stop() must close the control connection of the relay and the tunnel"
    finally:
        for sock in (control.sock, tunnel.sock, idle):
            sock.close()


def test_the_serve_command_prints_its_ports_and_closes_on_the_signal(tmp_path, sites):
    server, found = _serve_zone({DUAL: {"A": [LOOP4], "AAAA": [LOOP6]}})
    config, ports, log, errors = tmp_path / "config.json", tmp_path / "ports.json", tmp_path / "log.jsonl", tmp_path / "stderr.txt"
    config.write_text(json.dumps([{"name": "web", "type": "http", "host": LOOP4, "port": 0}, {"name": "tunnel", "type": "socks5", "host": LOOP6, "port": 0, "udp": "v4"}]), encoding="utf-8")
    argv = [sys.executable, str(Path(px.__file__)), "serve", "--config", str(config), "--dns", LOOP4, "--dns-port", str(found.port), "--log", str(log), "--ports-file", str(ports)]
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    with open(errors, "w", encoding="utf-8") as stderr:
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=stderr, text=True, creationflags=flags)
    try:
        assert lab.wait_for_line(process, lab.READY_LINE, DEAD_MAN * 3), "the command did not print %s (exit %r): %s" % (lab.READY_LINE, process.poll(), errors.read_text(encoding="utf-8")[-800:])
        given = json.loads(ports.read_text(encoding="utf-8"))["ports"]
        assert sorted(given) == ["tunnel", "web"] and all(v["port"] > 0 for v in given.values()), "the ports line must name each proxy with its real port: %s" % given
        with socket.create_connection((LOOP4, given["web"]["port"]), timeout=DEAD_MAN) as sock:
            sock.sendall(("CONNECT %s:%d HTTP/1.1\r\nHost: x\r\n\r\n" % (DUAL, sites.tcp_port)).encode())
            assert status_of(read_head(sock)) == 200, "CONNECT through the command's http proxy by name"
            sock.sendall(GET)
            assert body_of(read_to_end(sock)) == "6", "the command's proxy must use the lab DNS and leave by IPv6"
        code, body = socks5_get(_Remote(given["tunnel"]["port"]), 3, DUAL, sites.tcp_port, via=LOOP6)
        assert (code, body) == (0, "6"), "the command's SOCKS5 proxy on IPv6: reply %s, body %r" % (code, body)
        process.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM)
        try:
            exit_code = process.wait(DEAD_MAN * 3)
        except subprocess.TimeoutExpired:
            pytest.fail("the command did not close on the signal in %.0f s: %s" % (DEAD_MAN * 3, errors.read_text(encoding="utf-8")[-800:]))
        assert exit_code == 0, "the command must close cleanly on the signal (exit 0), exit %r: %s" % (exit_code, errors.read_text(encoding="utf-8")[-800:])
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        server.stop()
    written = lab.read_jsonl(log)
    assert sorted({r["proxy"] for r in written}) == ["tunnel", "web"], "the log file must hold the records of both proxies: %s" % written


class _Remote:
    """Just the port of a proxy that runs in another process, for the client helpers."""

    def __init__(self, port: int) -> None:
        self.port = port
