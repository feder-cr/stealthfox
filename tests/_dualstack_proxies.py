"""The fake proxies of the dual-stack lab: HTTP, HTTPS, SOCKS5 and SOCKS4, each with an exit policy and a record of what it received.

    python tests/_dualstack_proxies.py serve --config FILE --dns ADDRESS --dns-port PORT --log FILE [--allow FILE] [--ports-file FILE]

``FILE`` (``--config``) is a JSON list with one object per proxy: ``name``, ``type`` (``http`` | ``https`` | ``socks5`` | ``socks4``), ``host`` and ``port`` to listen on (port 0: an
ephemeral one), and optionally ``policy`` (default ``v6first``), ``udp`` (SOCKS5 only, default ``both``), ``user`` and ``password`` (HTTP Basic, SOCKS5 RFC 1929), ``cert`` and ``key``
(PEM paths, required by ``https``), ``h2`` (``https`` only: offer HTTP/2 by ALPN and accept CONNECT inside a stream). The server prints one JSON line with the ports it got (``{"ports": {name: {"host": ..., "port": ...}}}``), then ``READY`` alone on a line once every
socket listens. SIGTERM, SIGINT and CTRL_BREAK close everything: the listeners, the connections, the UDP relays and every thread (the exit code is 1 if a thread outlived the close).

THE EXIT POLICY (``policy``): which family the proxy uses towards the sites.

* ``v4`` / ``v6``: only that family. A literal of the other family fails (SOCKS5 reply 0x03, SOCKS4 0x5B, HTTP 502); a name with no address of the family fails (SOCKS5 0x04, HTTP 502).
* ``v6first`` / ``v4first``: both; for a name with an A and an AAAA record the first family is tried first and the other one when the connection fails (what getaddrinfo does with
  RFC 6724 and a client that has both). ``v6first`` is the default, as it is for a proxy that resolves with the system resolver of a dual-stack host.

THE NAMES. The proxy never uses the resolver of the system: a name goes to the function given to the constructor (``name -> [(family, address)]``, family 4 or 6), and :class:`DnsResolver`
is the one that asks the lab's DNS server (A and AAAA, ``_dualstack_dns`` codec) at the address and port it is given. A name that is an IP literal (a SOCKS5 DOMAINNAME carrying digits,
as getaddrinfo takes it) is its own address and is not asked.

THE LAB ONLY. A literal, or an address the resolver gives, that is not loopback or in the documentation ranges (the ranges of ``_dualstack_lab``) is refused (SOCKS5 0x02, SOCKS4 0x5B,
HTTP 403) and never dialled, unless a network of ``allow`` (the constructor parameter, ``--allow FILE``: a JSON list of CIDR networks the lab owns, such as its public exits and the addresses its
services stand for) holds it: those are added to the two defaults, never instead of them; its text is never written in the record. A UDP datagram to such an address is dropped and recorded the same way.

SOCKS5 UDP (``udp``): ``both`` relays datagrams to the families the exit policy allows (``preference(policy)``, the rule of the connections: ``v4`` IPv4 only, ``v6`` IPv6 only, ``v4first`` and
``v6first`` both) from the proxy's own exit sockets (one per family), and drops (and records, ``dropped_family``) a datagram to a family the policy does not allow, so the relay carries exactly the
families the exit has; ``v4`` relays only IPv4 ones and drops (and records) the datagrams to IPv6 ones; ``extra`` relays IPv4 and IPv6 whatever the policy is (the incoherent relay: it carries
a family the exit lacks); ``none`` refuses UDP ASSOCIATE with reply 0x07. BND.ADDR is the local address of the control connection; the replies come back with the SOCKS5 header and the
ATYP of their source; the relay lives as long as the control connection. ``strict`` relays like ``both``
and applies RFC 1928 section 7: the association is bound to the address and the SOURCE PORT of the client's first datagram, a datagram from another source port (or address) is dropped and
recorded (``dropped_source``, with ``source_port`` and ``reason``), and a DST.ADDR / DST.PORT that is not zero in the UDP ASSOCIATE limits the association to that source from the first datagram.

HTTP/2 (``h2: true`` on an ``https`` proxy): ALPN offers ``h2`` and ``http/1.1``; a client that picks ``http/1.1`` or sends no ALPN is served as before. In h2 a request is CONNECT with ``:authority``
(RFC 9113 section 8.5) and the stream is the tunnel, with the exit policy of every other request. The record has ``form`` ``h2``, ``authority`` (the RAW value of ``:authority``, as it arrived, null only
when the target is outside the lab), ``status`` (what the proxy answered) and the outcome: ``ok`` (tunnel opened), ``bad_authority`` (400: the value is not ``host:port`` with an IPv6 literal in
brackets, RFC 3986; the proxy never corrects it), ``no_address`` (502: a name that does not resolve) and the other outcomes above.

THE RECORD (``--log``, one JSON object per line, flushed at every request): ``proxy``, ``type``, ``policy``, ``udp`` (SOCKS5, else null), ``command`` (``CONNECT``, a method such as ``GET``,
``UDP_ASSOCIATE``, ``UDP``, ``AUTH``, ``BIND``...), ``target_kind`` (``name`` | ``lit4`` | ``lit6``), ``target`` (the name, or a literal that is in the lab), ``port``, ``atyp`` (SOCKS5), ``family``
(the family used towards the site, 4, 6 or null), ``outcome`` (``ok``, ``family_not_allowed``, ``no_address``, ``connect_failed``, ``refused_outside_lab``, ``auth_failed``, ...). A datagram
adds ``direction`` (``out`` towards the site, ``in`` back to the client) and ``size``; an HTTP request adds ``form`` (``connect``, ``absolute`` or ``h2``).

Reusable by the pieces that follow: :class:`Proxy` (one proxy: ``start``, ``stop``, ``port``), :class:`ProxyConfig`, :class:`DnsResolver`, and the pure helpers ``preference``,
``order``, ``inside_lab``, ``parse_udp``. The wire code is written here, from the RFCs (1928, 1929, SOCKS4 and 4a, 9110), because the proxies of ``_socks_servers`` and ``_http_proxy`` are
loopback-only and carry the guard of those suites.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import select
import signal
import socket
import ssl
import struct
import sys
import threading
from base64 import b64encode
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dualstack_dns as dns  # noqa: E402
import _dualstack_lab as lab  # noqa: E402

try:      # HTTP/2 needs the h2 package, a development dependency of the wrapper: a proxy without ``h2`` does not need it
    import h2.config as h2_config
    import h2.connection as h2_connection
    import h2.events as h2_events
    import h2.exceptions as h2_exceptions
except ImportError:      # pragma: no cover - depends on the environment
    h2_config = h2_connection = h2_events = h2_exceptions = None

HTTP, HTTPS, SOCKS5, SOCKS4 = "http", "https", "socks5", "socks4"
KINDS = (HTTP, HTTPS, SOCKS5, SOCKS4)
V4, V6, V6FIRST, V4FIRST = "v4", "v6", "v6first", "v4first"
POLICIES = (V4, V6, V6FIRST, V4FIRST)
UDP_BOTH, UDP_V4, UDP_NONE, UDP_STRICT, UDP_EXTRA = "both", "v4", "none", "strict", "extra"
UDP_MODES = (UDP_BOTH, UDP_V4, UDP_NONE, UDP_STRICT, UDP_EXTRA)

ATYP_V4, ATYP_NAME, ATYP_V6 = 1, 3, 4
KIND_NAME, KIND_LIT4, KIND_LIT6 = "name", "lit4", "lit6"

OK = "ok"
FAMILY_NOT_ALLOWED = "family_not_allowed"
NO_ADDRESS = "no_address"
CONNECT_FAILED = "connect_failed"
OUTSIDE_LAB = "refused_outside_lab"
AUTH_FAILED = "auth_failed"
NO_METHOD = "no_method"
BAD_REQUEST = "bad_request"
NOT_SUPPORTED = "command_not_supported"
BAD_AUTHORITY = "bad_authority"
DROPPED_SOURCE = "dropped_source"
UDP_REFUSED = "udp_refused"
DROPPED_FAMILY = "dropped_family"
DROPPED_FRAGMENT = "dropped_fragment"
FORWARDED = "forwarded"
DELIVERED = "delivered"
SEND_FAILED = "send_failed"
CLOSED = "closed"

#: Bounds on a peer that goes silent (a dead-man, never a wait for an event): a handshake, a dial, a DNS answer.
HANDSHAKE_SECONDS = 30.0
CONNECT_SECONDS = 30.0
DNS_SECONDS = 5.0
JOIN_SECONDS = 30.0
HEAD_LIMIT = 65536

Resolver = Callable[[str], Sequence[Tuple[int, str]]]
Log = Callable[[Dict[str, Any]], None]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the lab's addresses

def _network(address: str, prefix: int) -> "ipaddress.IPv4Network | ipaddress.IPv6Network":
    return ipaddress.ip_network((address, prefix))


#: What a proxy of the lab may reach: loopback (the unit tests), the three IPv4 documentation ranges and the IPv6 documentation range (the lab's own addresses are in them).
LAB_NETWORKS = (
    _network(lab.v4(127, 0, 0, 0), 8),
    _network(lab.v6(0, 0, 0, 0, 0, 0, 0, 1), 128),
    _network(lab.v4(192, 0, 2, 0), 24),
    _network(lab.v4(198, 51, 100, 0), 24),
    _network(lab.v4(203, 0, 113, 0), 24),
    _network(lab.v6(0x2001, 0xDB8, 0, 0, 0, 0, 0, 0), 32),
)
ANY4 = lab.v4(0, 0, 0, 0)


def _unmapped(host: str) -> str:
    """``host`` without its zone id, and an IPv4-mapped IPv6 address (what a dual-stack socket shows of an IPv4 peer) as the IPv4 address."""
    text = host.split("%", 1)[0]
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return text
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return str(parsed)


def address_of(host: str) -> Optional[Tuple[int, str]]:
    """``(family, canonical text)`` when ``host`` is an IP literal (brackets allowed), else None."""
    try:
        parsed = ipaddress.ip_address(host.strip("[]").split("%", 1)[0])
    except ValueError:
        return None
    return parsed.version, str(parsed)


def inside_lab(address: str, networks: Sequence["ipaddress.IPv4Network | ipaddress.IPv6Network"] = LAB_NETWORKS) -> bool:
    """True when ``address`` is in ``networks`` (the default: loopback and the documentation ranges). Anything that is not an address is not in the lab."""
    try:
        parsed = ipaddress.ip_address(_unmapped(address))
    except ValueError:
        return False
    return any(parsed.version == net.version and parsed in net for net in networks)


def load_networks(path: Path) -> Tuple["ipaddress.IPv4Network | ipaddress.IPv6Network", ...]:
    """The networks of an ``--allow`` file: a JSON list of CIDR strings (what the lab owns besides loopback and the documentation ranges: public exits, the prefixes it hands out, the
    addresses its services stand for). ValueError names the entry that is not a network."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("%s must hold a JSON list of CIDR networks, it holds %s" % (path, type(raw).__name__))
    return tuple(ipaddress.ip_network(str(entry), strict=False) for entry in raw)


def kind_of(family: int) -> str:
    return KIND_LIT4 if family == 4 else KIND_LIT6


# ---------------------------------------------------------------------------------------------------------------------------------------------- the exit policy

def preference(policy: str) -> Tuple[int, ...]:
    """The families the exit of ``policy`` may use, the one tried first first."""
    if policy == V4:
        return (4,)
    if policy == V6:
        return (6,)
    if policy == V6FIRST:
        return (6, 4)
    if policy == V4FIRST:
        return (4, 6)
    raise ValueError("no exit policy %r (%s)" % (policy, ", ".join(POLICIES)))


def order(policy: str, addresses: Sequence[Tuple[int, str]]) -> List[Tuple[int, str]]:
    """The addresses a connection may be tried to, in the order it is tried: the families of the policy only, the preferred family first, the resolver's order inside a family."""
    rank = {family: place for place, family in enumerate(preference(policy))}
    return sorted(((f, a) for f, a in addresses if f in rank), key=lambda pair: rank[pair[0]])


# ---------------------------------------------------------------------------------------------------------------------------------------------- configuration

@dataclass(frozen=True)
class ProxyConfig:
    name: str
    kind: str
    host: str
    port: int = 0
    policy: str = V6FIRST
    udp: str = UDP_BOTH
    user: Optional[str] = None
    password: Optional[str] = None
    cert: Optional[str] = None
    key: Optional[str] = None
    h2: bool = False

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("a proxy needs a name")
        if self.kind not in KINDS:
            raise ValueError("proxy %r: type %r is not one of %s" % (self.name, self.kind, ", ".join(KINDS)))
        if self.policy not in POLICIES:
            raise ValueError("proxy %r: policy %r is not one of %s" % (self.name, self.policy, ", ".join(POLICIES)))
        if self.udp not in UDP_MODES:
            raise ValueError("proxy %r: udp %r is not one of %s" % (self.name, self.udp, ", ".join(UDP_MODES)))
        if self.kind == HTTPS and not (self.cert and self.key):
            raise ValueError("proxy %r: an https proxy needs cert and key" % self.name)
        if self.h2 and self.kind != HTTPS:
            raise ValueError("proxy %r: h2 is an option of an https proxy, not of %s" % (self.name, self.kind))
        if (self.user is None) != (self.password is None):
            raise ValueError("proxy %r: user and password go together" % self.name)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ProxyConfig":
        known = {"name", "type", "host", "port", "policy", "udp", "user", "password", "cert", "key", "h2"}
        extra = sorted(set(raw) - known)
        if extra:
            raise ValueError("proxy %r: unknown keys %s (known: %s)" % (raw.get("name"), ", ".join(extra), ", ".join(sorted(known))))
        if "host" not in raw or "type" not in raw:
            raise ValueError("proxy %r: host and type are required" % raw.get("name"))
        return cls(name=str(raw.get("name", "")), kind=raw["type"], host=raw["host"], port=int(raw.get("port", 0)), policy=raw.get("policy", V6FIRST),
                   udp=raw.get("udp", UDP_BOTH), user=raw.get("user"), password=raw.get("password"), cert=raw.get("cert"), key=raw.get("key"), h2=bool(raw.get("h2", False)))


def load_configs(path: Path) -> List[ProxyConfig]:
    """The proxies of a config file: a JSON list of objects (or ``{"proxies": [...]}``); names must be unique."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("proxies", [])
    configs = [ProxyConfig.from_dict(item) for item in raw]
    names = [c.name for c in configs]
    if len(set(names)) != len(names):
        raise ValueError("two proxies have the same name in %s: %s" % (path, ", ".join(sorted(n for n in names if names.count(n) > 1))))
    return configs


# ---------------------------------------------------------------------------------------------------------------------------------------------- the lab's DNS, asked directly

QTYPE = {4: 1, 6: 28}
RCODE_NXDOMAIN = dns.NXDOMAIN


def build_query(name: str, qtype: int, ident: int) -> bytes:
    """A recursion-desired query for ``name`` of ``qtype`` (the wire form ``_dualstack_dns.parse`` reads)."""
    labels = name.rstrip(".").split(".")
    if any(not 0 < len(label) < 64 for label in labels):
        raise ValueError("%r is not a DNS name" % name)
    qname = b"".join(bytes((len(label),)) + label.encode("ascii") for label in labels) + b"\x00"
    return struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", qtype, dns.CLASS_IN)


def _skip_name(packet: bytes, at: int) -> int:
    while True:
        size = packet[at]
        if size & 0xC0 == 0xC0:
            return at + 2
        if size == 0:
            return at + 1
        at += 1 + size


def parse_response(packet: bytes) -> Tuple[int, int, bool, List[Tuple[int, bytes]]]:
    """``(ident, rcode, truncated, [(type, rdata)])`` of a response; ValueError when it is not one."""
    if len(packet) < 12:
        raise ValueError("a DNS response of %d bytes" % len(packet))
    ident, flags, qdcount, ancount = struct.unpack(">HHHH", packet[:8])
    if not flags & 0x8000:
        raise ValueError("a DNS packet that is not a response")
    at = 12
    try:
        for _ in range(qdcount):
            at = _skip_name(packet, at) + 4
        answers = []
        for _ in range(ancount):
            at = _skip_name(packet, at)
            rtype, _rclass, _ttl, rdlength = struct.unpack(">HHIH", packet[at:at + 10])
            at += 10
            answers.append((rtype, packet[at:at + rdlength]))
            at += rdlength
    except (IndexError, struct.error) as failure:
        raise ValueError("a truncated DNS response") from failure
    return ident, flags & 0x000F, bool(flags & 0x0200), answers


class DnsResolver:
    """``name -> [(family, address)]`` by asking the lab's DNS server at ``server``:``port`` for A and AAAA (UDP, one socket per question, nothing from the system resolver).
    A name the zone does not have gives an empty list; an answer that does not come, or is truncated, raises OSError."""

    def __init__(self, server: str, port: int, seconds: float = DNS_SECONDS) -> None:
        self.server, self.port, self.seconds = server, port, seconds

    def __call__(self, name: str) -> List[Tuple[int, str]]:
        found: List[Tuple[int, str]] = []
        for family in (4, 6):
            found += [(family, address) for address in self._ask(name, QTYPE[family], family)]
        return found

    def _ask(self, name: str, qtype: int, family: int) -> List[str]:
        ident = int.from_bytes(os.urandom(2), "big")
        query = build_query(name, qtype, ident)
        sock = socket.socket(socket.AF_INET6 if ":" in self.server else socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(self.seconds)
            sock.sendto(query, (self.server, self.port))
            while True:
                packet, _source = sock.recvfrom(4096)
                try:
                    got, rcode, truncated, answers = parse_response(packet)
                except ValueError:
                    continue
                if got != ident:
                    continue
                if truncated:
                    raise OSError("the DNS answer for %s type %d was truncated" % (name, qtype))
                if rcode == RCODE_NXDOMAIN:
                    return []
                if rcode != dns.NOERROR:
                    raise OSError("the DNS server answered rcode %d for %s type %d" % (rcode, name, qtype))
                wanted = socket.AF_INET if family == 4 else socket.AF_INET6
                return [socket.inet_ntop(wanted, data) for rtype, data in answers if rtype == qtype and len(data) == (4 if family == 4 else 16)]
        finally:
            sock.close()


# ---------------------------------------------------------------------------------------------------------------------------------------------- wire helpers

class ProtocolError(Exception):
    """The peer sent something that is not the protocol of this proxy."""


def recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("the peer closed after %d of %d bytes" % (len(data), size))
        data += chunk
    return data


def encode_address(host: str) -> bytes:
    """ATYP and address of an IP literal, SOCKS5 form (no port)."""
    literal = address_of(host)
    if literal is None:
        raise ValueError("%r is not an IP literal" % host)
    family, text = literal
    if family == 4:
        return bytes((ATYP_V4,)) + socket.inet_pton(socket.AF_INET, text)
    return bytes((ATYP_V6,)) + socket.inet_pton(socket.AF_INET6, text)


def socks5_reply(code: int, host: Optional[str] = None, port: int = 0) -> bytes:
    """A SOCKS5 reply: with the bound address when ``host`` is given, else the all-zero IPv4 form of a failure."""
    bound = encode_address(host) if host is not None else bytes((ATYP_V4,)) + bytes(4)
    return bytes((5, code, 0)) + bound + struct.pack(">H", port)


def parse_udp(packet: bytes) -> Optional[Tuple[int, int, str, int, bytes]]:
    """``(frag, atyp, host, port, payload)`` of a SOCKS5 UDP request header, or None when it is malformed (short, RSV not zero, unknown ATYP)."""
    if len(packet) < 4 or packet[:2] != b"\x00\x00":
        return None
    frag, atyp, at = packet[2], packet[3], 4
    if atyp == ATYP_V4:
        size, text = 4, lambda raw: socket.inet_ntop(socket.AF_INET, raw)
    elif atyp == ATYP_V6:
        size, text = 16, lambda raw: socket.inet_ntop(socket.AF_INET6, raw)
    elif atyp == ATYP_NAME and len(packet) > 4:
        size, at, text = packet[4], 5, lambda raw: raw.decode("utf-8", "replace")
    else:
        return None
    if len(packet) < at + size + 2:
        return None
    host = text(packet[at:at + size])
    (port,) = struct.unpack(">H", packet[at + size:at + size + 2])
    return frag, atyp, host, port, packet[at + size + 2:]


def parse_authority(raw: str) -> Optional[Tuple[str, int]]:
    """``(host, port)`` of the ``:authority`` of a CONNECT as RFC 3986 writes it: ``host:port``, an IPv6 literal inside brackets (returned without them). None when it cannot be read that way,
    an IPv6 literal written without brackets included (its colons cannot be told from the port's): nothing here guesses what the sender meant."""
    if raw.startswith("["):
        inner, closed, rest = raw[1:].partition("]")
        literal = address_of(inner) if closed else None
        if literal is None or literal[0] != 6 or not rest.startswith(":") or not rest[1:].isdigit() or int(rest[1:]) > 65535:
            return None
        return inner, int(rest[1:])
    host, colon, port = raw.rpartition(":")
    if not colon or not host or ":" in host or not port.isdigit() or int(port) > 65535:
        return None
    return host, int(port)


def _abort(sock: socket.socket) -> None:
    """End a connection another thread is blocked on: shutdown wakes a reader on Linux, and only closing does on Windows (SD_RECEIVE leaves a pending recv alone)."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass
    try:
        sock.close()
    except OSError:
        pass


def relay(a: socket.socket, b: socket.socket, stop: socket.socket) -> None:
    """Carry bytes both ways between two connected sockets until both ends are done, or ``stop`` (the read end of a pair whose write end is closed to stop) is readable. An end that
    closes first is passed on as a half-close (a TLS end as the end of the relay: closing the sending side of a TLS socket would drop the TLS state)."""
    other = {a: b, b: a}
    live = {a, b}
    while live:
        buffered = [s for s in live if isinstance(s, ssl.SSLSocket) and s.pending()]
        if buffered:
            ready = buffered
        else:
            ready, _, _ = select.select(list(live) + [stop], [], [])
            if stop in ready:
                return
        for source in ready:
            try:
                data = source.recv(65536)
                while isinstance(source, ssl.SSLSocket) and source.pending():
                    data += source.recv(source.pending())
            except OSError:
                data = b""
            sink = other[source]
            if not data:
                live.discard(source)
                if isinstance(sink, ssl.SSLSocket):
                    return
                try:
                    sink.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                continue
            try:
                sink.sendall(data)
            except OSError:
                return


@dataclass
class Dial:
    """What the exit made of one target: how it was named, what may be written down of it, the outcome, and the connected socket when it worked."""
    kind: str
    target: Optional[str]
    outcome: str
    family: Optional[int] = None
    upstream: Optional[socket.socket] = None
    detail: str = ""


class _Tunnel:
    """One CONNECT stream of an HTTP/2 connection: the socket to the site, and which of the two directions is still open."""

    def __init__(self, upstream: socket.socket) -> None:
        self.upstream = upstream
        self.up_open = True
        self.client_open = True


class _Association:
    """The state of one UDP ASSOCIATE: the client's address once it sent a datagram, and the exit sockets made so far (by family)."""

    def __init__(self, client_ip: str, relay_socket: socket.socket, declared_ip: Optional[str] = None, declared_port: Optional[int] = None) -> None:
        self.client_ip = client_ip
        #: ``strict`` only: what the client declared in UDP ASSOCIATE (None: zero), and the (address, port) the first datagram bound the association to.
        self.declared_ip, self.declared_port = declared_ip, declared_port
        self.bound: Optional[Tuple[str, int]] = None
        self.client: Optional[Tuple[Any, ...]] = None
        self.relay = relay_socket
        self.exits: Dict[int, socket.socket] = {}


# ---------------------------------------------------------------------------------------------------------------------------------------------- the proxy

class Proxy:
    """One proxy of the lab. ``start`` binds, listens and returns; ``stop`` closes everything it opened and returns the names of the threads that outlived it (an empty list is the
    clean close). ``resolve`` is the function of the names; ``log`` receives one dict per request."""

    def __init__(self, config: ProxyConfig, resolve: Resolver, log: Optional[Log] = None, allow: Sequence["ipaddress.IPv4Network | ipaddress.IPv6Network"] = ()) -> None:
        self.config, self.resolve, self.log = config, resolve, log
        #: What this proxy may reach: loopback and the documentation ranges always, and the networks of ``allow`` besides (the lab's public addresses).
        self.networks = LAB_NETWORKS + tuple(allow)
        self._lock = threading.Lock()
        self._threads: List[threading.Thread] = []
        self._live: set = set()
        self._closing = threading.Event()
        self._stop_r, self._stop_w = socket.socketpair()
        self._listener: Optional[socket.socket] = None
        self._accepting: Optional[threading.Thread] = None
        self._context: Optional[ssl.SSLContext] = None

    @property
    def port(self) -> int:
        if self._listener is None:
            raise RuntimeError("the proxy %r is not started" % self.config.name)
        return self._listener.getsockname()[1]

    # ---- life ------------------------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        cfg = self.config
        if cfg.kind == HTTPS:
            self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._context.load_cert_chain(cfg.cert, cfg.key)
            if cfg.h2:
                if h2_connection is None:
                    raise RuntimeError("proxy %r: h2 needs the h2 package (a development dependency of the wrapper)" % cfg.name)
                self._context.set_alpn_protocols(["h2", "http/1.1"])
        family = socket.AF_INET6 if ":" in cfg.host else socket.AF_INET
        listener = socket.socket(family, socket.SOCK_STREAM)
        try:
            if sys.platform != "win32":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0 if cfg.host == lab.ANY6 else 1)
            listener.bind((cfg.host, cfg.port))
            listener.listen(128)
        except OSError:
            listener.close()
            raise
        self._listener = listener
        self._accepting = self._spawn(self._accept_loop)

    def stop(self) -> List[str]:
        self._closing.set()
        self._stop_w.close()
        if self._accepting is not None:
            self._accepting.join(JOIN_SECONDS)
        if self._listener is not None:
            self._listener.close()
        with self._lock:
            live = list(self._live)
        for sock in live:
            _abort(sock)
        with self._lock:
            threads = list(self._threads)
        survivors = []
        for thread in threads:
            thread.join(JOIN_SECONDS)
            if thread.is_alive():
                survivors.append(thread.name)
        self._stop_r.close()
        return survivors

    def _inside(self, address: str) -> bool:
        return inside_lab(address, self.networks)

    def _spawn(self, target: Callable[..., None], *args: Any) -> threading.Thread:
        thread = threading.Thread(target=target, args=args, daemon=True, name="proxy-%s-%s" % (self.config.name, target.__name__))
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
        thread.start()
        return thread

    def _track(self, sock: socket.socket) -> None:
        with self._lock:
            self._live.add(sock)
        if self._closing.is_set():
            _abort(sock)

    def _untrack(self, sock: socket.socket) -> None:
        with self._lock:
            self._live.discard(sock)

    def _accept_loop(self) -> None:
        assert self._listener is not None
        while not self._closing.is_set():
            try:
                ready, _, _ = select.select([self._listener, self._stop_r], [], [])
            except (OSError, ValueError):
                return
            if self._stop_r in ready:
                return
            try:
                conn, _peer = self._listener.accept()
            except OSError:
                return
            self._spawn(self._serve, conn)

    # ---- the record ------------------------------------------------------------------------------------------------------------------------------
    def _record(self, command: str, outcome: str, *, kind: Optional[str] = None, target: Optional[str] = None, port: Optional[int] = None,
                atyp: Optional[int] = None, family: Optional[int] = None, **extra: Any) -> None:
        if self.log is None:
            return
        cfg = self.config
        record = {"proxy": cfg.name, "type": cfg.kind, "policy": cfg.policy, "udp": cfg.udp if cfg.kind == SOCKS5 else None, "command": command, "target_kind": kind,
                  "target": target, "port": port, "atyp": atyp, "family": family, "outcome": outcome}
        record.update(extra)
        self.log(record)

    def _record_dial(self, command: str, dial: Dial, port: int, atyp: Optional[int] = None, **extra: Any) -> None:
        if dial.detail:
            extra["error"] = dial.detail
        self._record(command, dial.outcome, kind=dial.kind, target=dial.target, port=port, atyp=atyp, family=dial.family, **extra)

    # ---- one connection --------------------------------------------------------------------------------------------------------------------------
    def _serve(self, conn: socket.socket) -> None:
        self._track(conn)
        current = conn
        try:
            conn.settimeout(HANDSHAKE_SECONDS)
            if self.config.kind == HTTPS:
                assert self._context is not None
                current = self._context.wrap_socket(conn, server_side=True)
                self._untrack(conn)
                self._track(current)
            handler = {HTTP: self._serve_http, HTTPS: self._serve_http, SOCKS5: self._serve_socks5, SOCKS4: self._serve_socks4}[self.config.kind]
            if self.config.h2 and isinstance(current, ssl.SSLSocket) and current.selected_alpn_protocol() == "h2":
                handler = self._serve_h2
            handler(current)
        except ProtocolError as failure:
            self._record("?", BAD_REQUEST, error=str(failure))
        except (OSError, ssl.SSLError, ValueError, struct.error):
            pass       # a peer that went away or sent a short or broken stream is not a request of the proxy
        finally:
            self._untrack(current)
            try:
                current.close()
            except OSError:
                pass

    # ---- the exit --------------------------------------------------------------------------------------------------------------------------------
    def _resolve_name(self, name: str) -> List[Tuple[int, str]]:
        numeric = address_of(name)
        if numeric is not None:
            return [numeric]
        return list(self.resolve(name))

    def _candidates(self, host: str, declared_name: bool) -> Tuple[Dial, List[Tuple[int, str]]]:
        """The Dial that names the target (outcome ``ok`` while nothing has failed) and the addresses to try, in order."""
        literal = None if declared_name else address_of(host)
        if literal is not None:
            family, text = literal
            kind = kind_of(family)
            if not self._inside(text):
                return Dial(kind, None, OUTSIDE_LAB), []
            if family not in preference(self.config.policy):
                return Dial(kind, text, FAMILY_NOT_ALLOWED), []
            return Dial(kind, text, OK), [(family, text)]
        try:
            found = self._resolve_name(host)
        except (OSError, ValueError) as failure:
            return Dial(KIND_NAME, host, NO_ADDRESS, detail=type(failure).__name__), []
        usable = [(f, a) for f, a in found if self._inside(a)]
        chosen = order(self.config.policy, usable)
        if not chosen:
            return Dial(KIND_NAME, host, OUTSIDE_LAB if found and not usable else NO_ADDRESS), []
        return Dial(KIND_NAME, host, OK), chosen

    def _dial(self, host: str, port: int, declared_name: bool = False) -> Dial:
        dial, candidates = self._candidates(host, declared_name)
        if dial.outcome != OK:
            return dial
        failures = []
        for family, text in candidates:
            sock = socket.socket(socket.AF_INET6 if family == 6 else socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(CONNECT_SECONDS)
                sock.connect((text, port))
                sock.settimeout(None)
            except OSError as failure:
                sock.close()
                failures.append("%s" % type(failure).__name__)
                continue
            dial.family, dial.upstream = family, sock
            return dial
        dial.outcome, dial.detail = CONNECT_FAILED, ",".join(failures)
        return dial

    # ---- HTTP and HTTPS ----------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _read_head(conn: socket.socket) -> Tuple[bytes, bytes]:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(65536)
            if not chunk:
                raise ConnectionError("the client closed before the end of the request head")
            data += chunk
            if len(data) > HEAD_LIMIT:
                raise ProtocolError("a request head of more than %d bytes" % HEAD_LIMIT)
        head, _, rest = data.partition(b"\r\n\r\n")
        return head, rest

    @staticmethod
    def _status(conn: socket.socket, status: int, reason: str, extra: str = "") -> None:
        conn.sendall(("HTTP/1.1 %d %s\r\n%sContent-Length: 0\r\nConnection: close\r\n\r\n" % (status, reason, extra)).encode("latin-1"))

    def _serve_http(self, conn: socket.socket) -> None:
        head, rest = self._read_head(conn)
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/"):
            raise ProtocolError("a request line that is not HTTP: %r" % lines[0][:60])
        method, target, _version = parts
        headers = [tuple(line.split(":", 1)) for line in lines[1:] if ":" in line]
        by_name = {key.strip().lower(): value.strip() for key, value in headers}
        split = None
        if method == "CONNECT":
            host, _, port_text = target.rpartition(":")
            if not host or not port_text.isdigit():
                self._status(conn, 400, "Bad Request")
                raise ProtocolError("a CONNECT target that is not host:port")
            host, port, form = host.strip("[]"), int(port_text), "connect"
        else:
            split = urlsplit(target)
            if split.scheme != "http" or not split.hostname:
                self._status(conn, 400, "Bad Request")
                raise ProtocolError("a request target that is neither CONNECT host:port nor an absolute http URL")
            host, port, form = split.hostname, split.port or 80, "absolute"
        if self.config.user is not None:
            expected = "Basic " + b64encode(("%s:%s" % (self.config.user, self.config.password)).encode("utf-8")).decode("ascii")
            if by_name.get("proxy-authorization") != expected:
                literal = address_of(host)
                self._record(method, AUTH_FAILED, kind=kind_of(literal[0]) if literal else KIND_NAME, target=host if literal is None or self._inside(host) else None, port=port, form=form)
                self._status(conn, 407, "Proxy Authentication Required", 'Proxy-Authenticate: Basic realm="lab"\r\n')
                return
        dial = self._dial(host, port)
        self._record_dial(method, dial, port, form=form)
        if dial.outcome != OK:
            code = 403 if dial.outcome == OUTSIDE_LAB else 502
            self._status(conn, code, "Forbidden" if code == 403 else "Bad Gateway")
            return
        upstream = dial.upstream
        assert upstream is not None
        try:
            conn.settimeout(None)
            if method == "CONNECT":
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                outgoing = rest
            else:
                assert split is not None
                path = (split.path or "/") + ("?" + split.query if split.query else "")
                passed = "".join("%s:%s\r\n" % (k, v) for k, v in headers if k.strip().lower() not in ("connection", "keep-alive") and not k.strip().lower().startswith("proxy-"))
                outgoing = ("%s %s HTTP/1.1\r\n%sConnection: close\r\n\r\n" % (method, path, passed)).encode("latin-1") + rest
            if outgoing:
                upstream.sendall(outgoing)
            relay(conn, upstream, self._stop_r)
        finally:
            upstream.close()

    # ---- HTTP/2: CONNECT in a stream (RFC 9113 section 8.5) ------------------------------------------------------------------------------------------
    @staticmethod
    def _h2_flush(conn: Any, tls: socket.socket) -> None:
        out = conn.data_to_send()
        if out:
            tls.sendall(out)

    @staticmethod
    def _h2_window(conn: Any, stream_id: int) -> int:
        try:
            return int(conn.local_flow_control_window(stream_id))
        except h2_exceptions.ProtocolError:
            return 0

    def _serve_h2(self, tls: socket.socket) -> None:
        """One thread per h2 connection: the TLS socket and the socket to the site of each tunnel stream, until the client ends the connection or the proxy stops."""
        tls.settimeout(None)
        conn = h2_connection.H2Connection(config=h2_config.H2Configuration(client_side=False, header_encoding=None))
        conn.initiate_connection()
        self._h2_flush(conn, tls)
        tunnels: Dict[int, _Tunnel] = {}
        try:
            while True:
                reading = {t.upstream: sid for sid, t in tunnels.items() if t.up_open and self._h2_window(conn, sid) > 0}
                if isinstance(tls, ssl.SSLSocket) and tls.pending():
                    ready = [tls]
                else:
                    ready, _, _ = select.select([tls, self._stop_r] + list(reading), [], [])
                    if self._stop_r in ready:
                        return
                if tls in ready and self._h2_receive(conn, tls, tunnels):
                    return
                for upstream in [u for u in ready if u in reading]:
                    if reading[upstream] in tunnels:
                        self._h2_from_site(conn, tunnels, reading[upstream])
                self._h2_flush(conn, tls)
        finally:
            for tunnel in tunnels.values():
                tunnel.upstream.close()

    def _h2_receive(self, conn: Any, tls: socket.socket, tunnels: Dict[int, _Tunnel]) -> bool:
        """Read and handle what the client sent; True when the connection is over."""
        try:
            data = tls.recv(65536)
            while isinstance(tls, ssl.SSLSocket) and tls.pending():
                data += tls.recv(tls.pending())
        except OSError:
            return True
        if not data:
            return True
        try:
            events = conn.receive_data(data)
        except h2_exceptions.ProtocolError:
            self._h2_flush(conn, tls)
            return True
        over = False
        for event in events:
            try:
                if isinstance(event, h2_events.RequestReceived):
                    self._h2_request(conn, tunnels, event)
                elif isinstance(event, h2_events.DataReceived):
                    self._h2_from_client(conn, tunnels, event)
                elif isinstance(event, h2_events.StreamEnded):
                    tunnel = tunnels.get(event.stream_id)
                    if tunnel is not None:
                        tunnel.client_open = False
                        try:
                            tunnel.upstream.shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                        if not tunnel.up_open:
                            self._h2_drop(conn, tunnels, event.stream_id, reset=False)
                elif isinstance(event, h2_events.StreamReset):
                    self._h2_drop(conn, tunnels, event.stream_id, reset=False)
                elif isinstance(event, h2_events.ConnectionTerminated):
                    over = True
            except h2_exceptions.ProtocolError:
                pass       # a stream that is already closed: nothing left to answer
        self._h2_flush(conn, tls)
        return over

    @staticmethod
    def _h2_drop(conn: Any, tunnels: Dict[int, _Tunnel], stream_id: int, reset: bool) -> None:
        tunnel = tunnels.pop(stream_id, None)
        if tunnel is not None:
            tunnel.upstream.close()
        if reset:
            try:
                conn.reset_stream(stream_id)
            except h2_exceptions.ProtocolError:
                pass

    def _h2_from_client(self, conn: Any, tunnels: Dict[int, _Tunnel], event: Any) -> None:
        tunnel = tunnels.get(event.stream_id)
        if tunnel is not None:
            try:
                tunnel.upstream.sendall(event.data)
            except OSError:
                self._h2_drop(conn, tunnels, event.stream_id, reset=True)
        conn.acknowledge_received_data(event.flow_controlled_length, event.stream_id)

    def _h2_from_site(self, conn: Any, tunnels: Dict[int, _Tunnel], stream_id: int) -> None:
        tunnel = tunnels[stream_id]
        try:
            data = tunnel.upstream.recv(max(1, min(65536, self._h2_window(conn, stream_id), conn.max_outbound_frame_size)))
        except OSError:
            data = b""
        try:
            if data:
                conn.send_data(stream_id, data)
                return
            tunnel.up_open = False
            conn.end_stream(stream_id)
        except h2_exceptions.ProtocolError:
            self._h2_drop(conn, tunnels, stream_id, reset=False)
            return
        if not tunnel.client_open:
            self._h2_drop(conn, tunnels, stream_id, reset=False)

    def _h2_request(self, conn: Any, tunnels: Dict[int, _Tunnel], event: Any) -> None:
        stream_id = event.stream_id
        first: Dict[str, str] = {}
        for name, value in event.headers:
            first.setdefault(name.decode("latin-1"), value.decode("utf-8", "replace"))
        method, authority = first.get(":method"), first.get(":authority")

        def refuse(status: int) -> None:
            conn.send_headers(stream_id, [(":status", str(status))], end_stream=True)

        if method != "CONNECT":
            self._record(method or "?", BAD_REQUEST, form="h2", authority=authority, status=405)
            refuse(405)
            return
        if self.config.user is not None:
            expected = "Basic " + b64encode(("%s:%s" % (self.config.user, self.config.password)).encode("utf-8")).decode("ascii")
            if first.get("proxy-authorization") != expected:
                self._record("CONNECT", AUTH_FAILED, form="h2", authority=authority, status=407)
                conn.send_headers(stream_id, [(":status", "407"), ("proxy-authenticate", 'Basic realm="lab"')], end_stream=True)
                return
        parsed = parse_authority(authority or "")
        if parsed is None:
            self._record("CONNECT", BAD_AUTHORITY, form="h2", authority=authority, status=400)
            refuse(400)
            return
        host, port = parsed
        dial = self._dial(host, port)
        status = 200 if dial.outcome == OK else 403 if dial.outcome == OUTSIDE_LAB else 502
        self._record_dial("CONNECT", dial, port, form="h2", authority=None if dial.outcome == OUTSIDE_LAB else authority, status=status)
        if dial.outcome != OK or dial.upstream is None:
            refuse(status)
            return
        conn.send_headers(stream_id, [(":status", "200")])
        tunnels[stream_id] = _Tunnel(dial.upstream)

    # ---- SOCKS4 and SOCKS4a --------------------------------------------------------------------------------------------------------------------------
    def _serve_socks4(self, conn: socket.socket) -> None:
        version, command, port, packed = struct.unpack(">BBH4s", recv_exact(conn, 8))
        if version != 4:
            raise ProtocolError("a SOCKS4 proxy was sent version byte %d" % version)
        self._read_until_nul(conn)         # the user id: no proxy of the lab asks for it
        name = None
        if packed[:3] == b"\x00\x00\x00" and packed[3] != 0:
            name = self._read_until_nul(conn).decode("utf-8", "replace")
        if command != 1:
            self._record("CMD%d" % command, NOT_SUPPORTED, port=port)
            conn.sendall(struct.pack(">BBH4s", 0, 0x5B, 0, bytes(4)))
            return
        dial = self._dial(name, port, declared_name=True) if name is not None else self._dial(socket.inet_ntop(socket.AF_INET, packed), port)
        self._record_dial("CONNECT", dial, port)
        if dial.outcome != OK:
            conn.sendall(struct.pack(">BBH4s", 0, 0x5B, 0, bytes(4)))
            return
        upstream = dial.upstream
        assert upstream is not None
        try:
            conn.sendall(struct.pack(">BBH4s", 0, 0x5A, 0, bytes(4)))
            conn.settimeout(None)
            relay(conn, upstream, self._stop_r)
        finally:
            upstream.close()

    @staticmethod
    def _read_until_nul(conn: socket.socket, limit: int = 512) -> bytes:
        data = b""
        while True:
            byte = recv_exact(conn, 1)
            if byte == b"\x00":
                return data
            data += byte
            if len(data) > limit:
                raise ProtocolError("a SOCKS4 string of more than %d bytes" % limit)

    # ---- SOCKS5 ----------------------------------------------------------------------------------------------------------------------------------
    def _serve_socks5(self, conn: socket.socket) -> None:
        version, count = recv_exact(conn, 2)
        if version != 5:
            raise ProtocolError("a SOCKS5 proxy was sent version byte %d" % version)
        methods = recv_exact(conn, count)
        wanted = 2 if self.config.user is not None else 0
        if wanted not in methods:
            self._record("AUTH", NO_METHOD)
            conn.sendall(b"\x05\xff")
            return
        conn.sendall(bytes((5, wanted)))
        if wanted == 2 and not self._socks5_login(conn):
            return
        version, command, _reserved, atyp = recv_exact(conn, 4)
        if version != 5:
            raise ProtocolError("a SOCKS5 request with version byte %d" % version)
        if atyp == ATYP_V4:
            host = socket.inet_ntop(socket.AF_INET, recv_exact(conn, 4))
        elif atyp == ATYP_V6:
            host = socket.inet_ntop(socket.AF_INET6, recv_exact(conn, 16))
        elif atyp == ATYP_NAME:
            host = recv_exact(conn, recv_exact(conn, 1)[0]).decode("utf-8", "replace")
        else:
            self._record("?", BAD_REQUEST, atyp=atyp)
            conn.sendall(socks5_reply(0x08))
            return
        (port,) = struct.unpack(">H", recv_exact(conn, 2))
        if command == 1:
            self._socks5_connect(conn, atyp, host, port)
        elif command == 3:
            self._socks5_associate(conn, atyp, host, port)
        else:
            self._record("BIND" if command == 2 else "CMD%d" % command, NOT_SUPPORTED, atyp=atyp, port=port)
            conn.sendall(socks5_reply(0x07))

    def _socks5_login(self, conn: socket.socket) -> bool:
        recv_exact(conn, 1)
        user = recv_exact(conn, recv_exact(conn, 1)[0]).decode("utf-8", "replace")
        password = recv_exact(conn, recv_exact(conn, 1)[0]).decode("utf-8", "replace")
        if (user, password) == (self.config.user, self.config.password):
            conn.sendall(b"\x01\x00")
            return True
        self._record("AUTH", AUTH_FAILED)
        conn.sendall(b"\x01\x01")
        return False

    #: The SOCKS5 reply code of each outcome of a failed dial (RFC 1928 section 6).
    _REPLY = {OUTSIDE_LAB: 0x02, FAMILY_NOT_ALLOWED: 0x03, NO_ADDRESS: 0x04, CONNECT_FAILED: 0x05}

    def _socks5_connect(self, conn: socket.socket, atyp: int, host: str, port: int) -> None:
        dial = self._dial(host, port, declared_name=atyp == ATYP_NAME)
        self._record_dial("CONNECT", dial, port, atyp)
        if dial.outcome != OK:
            conn.sendall(socks5_reply(self._REPLY[dial.outcome]))
            return
        upstream = dial.upstream
        assert upstream is not None
        try:
            local = upstream.getsockname()
            conn.sendall(socks5_reply(0x00, _unmapped(local[0]), local[1]))
            conn.settimeout(None)
            relay(conn, upstream, self._stop_r)
        finally:
            upstream.close()

    # ---- SOCKS5 UDP ----------------------------------------------------------------------------------------------------------------------------------
    def _socks5_associate(self, conn: socket.socket, atyp: int, host: str, port: int) -> None:
        literal = address_of(host) if atyp != ATYP_NAME else None
        requested = kind_of(literal[0]) if literal else KIND_NAME
        if self.config.udp == UDP_NONE:
            self._record("UDP_ASSOCIATE", UDP_REFUSED, kind=requested, atyp=atyp)
            conn.sendall(socks5_reply(0x07))
            return
        local = _unmapped(conn.getsockname()[0])
        relay_socket = socket.socket(socket.AF_INET6 if ":" in local else socket.AF_INET, socket.SOCK_DGRAM)
        declared_ip: Optional[str] = None
        declared_port: Optional[int] = None
        if self.config.udp == UDP_STRICT:
            if literal is not None and not ipaddress.ip_address(literal[1]).is_unspecified:
                declared_ip = literal[1]
            declared_port = port or None
        association = _Association(_unmapped(conn.getpeername()[0]), relay_socket, declared_ip, declared_port)
        try:
            relay_socket.bind((local, 0))
            conn.sendall(socks5_reply(0x00, local, relay_socket.getsockname()[1]))
            conn.settimeout(None)
            self._record("UDP_ASSOCIATE", OK, kind=requested, atyp=atyp, port=port)
            self._udp_loop(conn, association)
        finally:
            for sock in list(association.exits.values()) + [relay_socket]:
                sock.close()
            self._record("UDP_ASSOCIATE", CLOSED, kind=requested, atyp=atyp)

    def _udp_loop(self, control: socket.socket, association: _Association) -> None:
        """One thread per association: the client's datagrams, the replies of the exit sockets, and the control connection, until the control connection ends or the proxy stops."""
        while True:
            watched = [control, association.relay, self._stop_r] + list(association.exits.values())
            ready, _, _ = select.select(watched, [], [])
            if self._stop_r in ready:
                return
            if control in ready:
                try:
                    if not control.recv(4096):
                        return
                except OSError:
                    return
            if association.relay in ready:
                self._udp_out(association)
            for sock in [s for s in association.exits.values() if s in ready]:
                self._udp_in(association, sock)

    def _udp_record(self, direction: str, outcome: str, *, atyp: Optional[int] = None, host: Optional[str] = None, kind: Optional[str] = None, port: Optional[int] = None,
                    family: Optional[int] = None, size: int = 0, **extra: Any) -> None:
        shown = host if host is not None and (kind == KIND_NAME or self._inside(host)) else None
        self._record("UDP", outcome, kind=kind, target=shown, port=port, atyp=atyp, family=family, direction=direction, size=size, **extra)

    def _udp_out(self, association: _Association) -> None:
        try:
            packet, source = association.relay.recvfrom(65535)
        except OSError:
            return       # Windows reports an ICMP "port unreachable" of an earlier datagram as a reset on the next read
        ip = _unmapped(source[0])
        strict = self.config.udp == UDP_STRICT
        if ip != association.client_ip:
            if strict:
                self._udp_record("out", DROPPED_SOURCE, size=len(packet), source_port=source[1], reason="address")
            return
        if strict:
            reason = None
            if association.declared_ip is not None and ip != association.declared_ip:
                reason = "declared"
            elif association.declared_port is not None and source[1] != association.declared_port:
                reason = "declared"
            elif association.bound is not None and (ip, source[1]) != association.bound:
                reason = "bound"
            if reason is not None:
                self._udp_record("out", DROPPED_SOURCE, size=len(packet), source_port=source[1], reason=reason)
                return
            association.bound = (ip, source[1])
        association.client = source
        parsed = parse_udp(packet)
        if parsed is None:
            self._udp_record("out", BAD_REQUEST, size=len(packet))
            return
        frag, atyp, host, port, payload = parsed
        literal = None if atyp == ATYP_NAME else address_of(host)
        kind = kind_of(literal[0]) if literal else KIND_NAME
        if frag != 0:
            self._udp_record("out", DROPPED_FRAGMENT, atyp=atyp, host=host, kind=kind, port=port, size=len(payload))
            return
        if self.config.udp in (UDP_BOTH, UDP_STRICT):
            allowed = preference(self.config.policy)
        elif self.config.udp == UDP_EXTRA:
            allowed = (4, 6)
        else:
            allowed = (4,)
        try:
            found = [literal] if literal else self._resolve_name(host)
        except (OSError, ValueError):
            self._udp_record("out", NO_ADDRESS, atyp=atyp, host=host, kind=kind, port=port, size=len(payload))
            return
        usable = [(f, a) for f, a in found if self._inside(a)]
        if found and not usable:
            self._udp_record("out", OUTSIDE_LAB, atyp=atyp, host=host, kind=kind, port=port, size=len(payload))
            return
        if kind == KIND_NAME:
            candidates = [(f, a) for f, a in order(self.config.policy, usable) if f in allowed]
        else:
            candidates = [(f, a) for f, a in usable if f in allowed]
        if not candidates:
            self._udp_record("out", DROPPED_FAMILY if usable else NO_ADDRESS, atyp=atyp, host=host, kind=kind, port=port,
                             family=usable[0][0] if usable else None, size=len(payload))
            return
        family, text = candidates[0]
        sock = association.exits.get(family)
        if sock is None:
            sock = socket.socket(socket.AF_INET6 if family == 6 else socket.AF_INET, socket.SOCK_DGRAM)
            if family == 6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind((lab.ANY6 if family == 6 else ANY4, 0))
            association.exits[family] = sock
        try:
            sock.sendto(payload, (text, port))
        except OSError:
            self._udp_record("out", SEND_FAILED, atyp=atyp, host=host, kind=kind, port=port, family=family, size=len(payload))
            return
        self._udp_record("out", FORWARDED, atyp=atyp, host=host, kind=kind, port=port, family=family, size=len(payload))

    def _udp_in(self, association: _Association, sock: socket.socket) -> None:
        try:
            data, source = sock.recvfrom(65535)
        except OSError:
            return
        host = _unmapped(source[0])
        literal = address_of(host)
        if literal is None:
            return
        family, text = literal
        atyp = ATYP_V4 if family == 4 else ATYP_V6
        if not self._inside(text):
            self._udp_record("in", OUTSIDE_LAB, atyp=atyp, kind=kind_of(family), port=source[1], family=family, size=len(data))
            return
        if association.client is None:
            self._udp_record("in", "dropped_no_client", atyp=atyp, host=text, kind=kind_of(family), port=source[1], family=family, size=len(data))
            return
        header = b"\x00\x00\x00" + encode_address(text) + struct.pack(">H", source[1])
        try:
            association.relay.sendto(header + data, association.client)
        except OSError:
            self._udp_record("in", SEND_FAILED, atyp=atyp, host=text, kind=kind_of(family), port=source[1], family=family, size=len(data))
            return
        self._udp_record("in", DELIVERED, atyp=atyp, host=text, kind=kind_of(family), port=source[1], family=family, size=len(data))


# ---------------------------------------------------------------------------------------------------------------------------------------------- the command line

def serve(configs: Sequence[ProxyConfig], resolve: Resolver, log: Optional[Log], stopped: threading.Event, announce: Callable[[Dict[str, Any]], None],
          allow: Sequence["ipaddress.IPv4Network | ipaddress.IPv6Network"] = ()) -> int:
    """Start every proxy, ``announce`` their ports and READY, wait for ``stopped``, close everything. 0 when every thread ended, 1 when one outlived the close."""
    proxies = [Proxy(config, resolve, log, allow) for config in configs]
    started: List[Proxy] = []
    try:
        for proxy in proxies:
            proxy.start()
            started.append(proxy)
    except BaseException:
        for proxy in started:
            proxy.stop()
        raise
    announce({"ports": {p.config.name: {"host": p.config.host, "port": p.port} for p in proxies}})
    while not stopped.wait(1.0):      # a wait on the event, brought back to the interpreter once a second so that Windows delivers CTRL_BREAK to the handler
        pass
    survivors: List[str] = []
    for proxy in proxies:
        survivors += proxy.stop()
    if survivors:
        print("threads still alive after the close: %s" % ", ".join(survivors), file=sys.stderr, flush=True)
    return 1 if survivors else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    command = sub.add_parser("serve")
    command.add_argument("--config", type=Path, required=True)
    command.add_argument("--dns", required=True, help="the address of the lab's DNS server")
    command.add_argument("--dns-port", type=int, required=True)
    command.add_argument("--log", type=Path, required=True)
    command.add_argument("--allow", type=Path, help="a JSON list of CIDR networks the proxies may reach besides loopback and the documentation ranges")
    command.add_argument("--ports-file", type=Path, help="also write the line with the ports to this file")
    args = parser.parse_args(argv)
    configs = load_configs(args.config)
    allow = load_networks(args.allow) if args.allow is not None else ()
    stopped = threading.Event()

    def on_signal(_number: int, _frame: Any) -> None:
        stopped.set()

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), on_signal)

    def announce(ports: Dict[str, Any]) -> None:
        line = json.dumps(ports, sort_keys=True)
        if args.ports_file is not None:
            args.ports_file.write_text(line + "\n", encoding="utf-8")
        print(line, flush=True)
        print(lab.READY_LINE, flush=True)

    return serve(configs, DnsResolver(args.dns, args.dns_port), lab.JsonLog(args.log), stopped, announce, allow)


if __name__ == "__main__":
    raise SystemExit(main())
