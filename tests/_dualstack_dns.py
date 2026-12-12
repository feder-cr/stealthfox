"""The DNS server of the dual-stack lab: authoritative for the test zone, UDP and TCP, with a record of every query.

    python tests/_dualstack_dns.py serve --ns NAME --log FILE [--port 53] --bind ADDRESS [--bind ADDRESS ...] [--zone FILE]

The zone is ``build_zone(extra)``, the one table: ``_dualstack_lab.ZONE_RECORDS`` (dual.test with A and AAAA, v6only.test with AAAA only, v4only.test with A only) and the names of the services
(``_dualstack_services.zone_records()``: stun.test, h3hint.test with its HTTPS record, the DoH provider of the tests, the hosts the core asks where it leaves from), which the services hand in:
this module imports nothing of them. The server of ``ds-srv`` is given the complete zone as a JSON file (``--zone``, written by ``_dualstack_services.py zone``). A, AAAA and HTTPS (type 65,
RFC 9460, written as ``encode_https`` reads it) are answered from the table; any other name is NXDOMAIN, and any other type of a name of the zone (HTTPS of a name with no such record included)
is NODATA (an answer with no record). Nothing is forwarded and nothing is recursive: a name outside the zone is answered here, never asked elsewhere.

The record (``--log``, one JSON object per line, flushed at every query) holds the name, the type (as its mnemonic, or ``TYPE<n>``), the family of the client (4 or 6, an IPv4-mapped
source counts as 4), the label of the client of the plan whose own address it is (``unknown`` for any other, including a source the plan does not name) and the namespace given at
start-up (``--ns``). The server prints ``READY`` alone on a line once every socket is bound and listening.

Reusable by the pieces that follow (a fake proxy that resolves, DoH, STUN by name): :class:`ZoneServer` takes the zone and the log, and ``answer`` is the pure function from a query to
a response.
"""
from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dualstack_lab as lab  # noqa: E402

TYPES = {1: "A", 28: "AAAA", 65: "HTTPS", 2: "NS", 5: "CNAME", 6: "SOA", 15: "MX", 16: "TXT", 12: "PTR", 255: "ANY"}
CLASS_IN = 1
NOERROR, FORMERR, NXDOMAIN = 0, 1, 3
TTL = 1
#: The SvcParamKeys of RFC 9460 section 14.3.2 that a record of the zone can carry, by their presentation name. The wire form lists them in increasing order of the number.
SVC_PARAM_NAMES = {1: "alpn", 2: "no-default-alpn", 3: "port", 4: "ipv4hint", 6: "ipv6hint"}
#: A UDP answer longer than this is truncated (TC) and the client retries over TCP; the zone's answers are far shorter.
UDP_LIMIT = 512


class Query:
    def __init__(self, ident: int, flags: int, name: str, qtype: int, qclass: int, question: bytes) -> None:
        self.ident, self.flags, self.name, self.qtype, self.qclass, self.question = ident, flags, name, qtype, qclass, question

    @property
    def type_name(self) -> str:
        return TYPES.get(self.qtype, "TYPE%d" % self.qtype)


def parse(packet: bytes) -> Optional[Query]:
    """The first question of a query, or None when the packet is not a well-formed query (too short, a response, a compressed name in the question, no question)."""
    if len(packet) < 12:
        return None
    ident, flags, qdcount = struct.unpack(">HHH", packet[:6])
    if flags & 0x8000 or qdcount < 1:
        return None
    labels: List[str] = []
    at = 12
    while True:
        if at >= len(packet):
            return None
        size = packet[at]
        if size & 0xC0:
            return None
        at += 1
        if size == 0:
            break
        if at + size > len(packet):
            return None
        labels.append(packet[at:at + size].decode("ascii", "replace").lower())
        at += size
    if at + 4 > len(packet):
        return None
    qtype, qclass = struct.unpack(">HH", packet[at:at + 4])
    return Query(ident, flags, ".".join(labels), qtype, qclass, packet[12:at + 4])


def _wire_name(name: str) -> bytes:
    """A domain name in wire form (no compression); the root, ``.``, is the one zero byte."""
    out = b""
    for label in name.rstrip(".").split("."):
        if label:
            out += bytes([len(label)]) + label.encode("ascii")
    return out + b"\x00"


def encode_https(text: str) -> bytes:
    """The RDATA of an HTTPS record (RFC 9460) from its presentation form ``PRIORITY TARGET [key=value ...]``: the priority, the target name (``.`` for the owner itself) and the parameters
    in INCREASING order of their key whatever the order they are written in (a client may refuse a record whose keys are not ascending). Keys: ``alpn=h3,h2`` (each id with its length byte),
    ``no-default-alpn``, ``port=N``, ``ipv4hint=A,B`` and ``ipv6hint=A,B`` (the addresses, 4 and 16 bytes each). Raises ValueError, naming the word, on anything else."""
    words = text.split()
    if len(words) < 2 or not words[0].isdigit():
        raise ValueError("an HTTPS record is 'PRIORITY TARGET [key=value ...]', got %r" % text)
    params: Dict[int, bytes] = {}
    for word in words[2:]:
        key, _, value = word.partition("=")
        numbers = [n for n, name in SVC_PARAM_NAMES.items() if name == key]
        if not numbers:
            raise ValueError("HTTPS record %r: %r is not one of %s" % (text, key, ", ".join(sorted(SVC_PARAM_NAMES.values()))))
        number = numbers[0]
        if number in params:
            raise ValueError("HTTPS record %r: %s is given twice" % (text, key))
        if key == "alpn":
            params[number] = b"".join(bytes([len(i)]) + i.encode("ascii") for i in value.split(","))
        elif key == "no-default-alpn":
            params[number] = b""
        elif key == "port":
            params[number] = struct.pack(">H", int(value))
        else:
            family = socket.AF_INET if key == "ipv4hint" else socket.AF_INET6
            params[number] = b"".join(socket.inet_pton(family, a) for a in value.split(","))
    out = struct.pack(">H", int(words[0])) + _wire_name(words[1])
    for number in sorted(params):
        out += struct.pack(">HH", number, len(params[number])) + params[number]
    return out


def _rdata(kind: str, value: str) -> bytes:
    if kind == "HTTPS":
        return encode_https(value)
    return socket.inet_pton(socket.AF_INET if kind == "A" else socket.AF_INET6, value)


def answer(query: Query, zone: Dict[str, Dict[str, List[str]]]) -> bytes:
    """The response to ``query``: NXDOMAIN for a name not in the zone, NODATA for a type the name has no record of, the records otherwise (the name of the question echoed, the RD bit kept, AA set)."""
    records = zone.get(query.name)
    rcode = NXDOMAIN if records is None else NOERROR
    kind = TYPES.get(query.qtype, "")
    rdatas = [_rdata(kind, a) for a in (records or {}).get(kind, [])] if query.qclass == CLASS_IN and kind in ("A", "AAAA", "HTTPS") else []
    flags = 0x8000 | 0x0400 | (query.flags & 0x0100) | rcode
    out = struct.pack(">HHHHHH", query.ident, flags, 1, len(rdatas), 0, 0) + query.question
    for data in rdatas:
        out += struct.pack(">HHHIH", 0xC00C, query.qtype, CLASS_IN, TTL, len(data)) + data
    return out


class ZoneServer:
    """UDP and TCP sockets on every address of ``binds`` (port ``port``); ``log`` receives one record per query. ``start`` returns once every socket listens; ``stop`` closes them."""

    def __init__(self, binds: Sequence[str], port: int, zone: Dict[str, Dict[str, List[str]]], log: Optional[Callable[[Dict[str, object]], None]], namespace: str) -> None:
        self.binds, self.port, self.zone, self.log, self.namespace = list(binds), port, zone, log, namespace
        self._sockets: List[socket.socket] = []
        self._threads: List[threading.Thread] = []
        self._connections: List[Tuple[threading.Thread, socket.socket]] = []
        self._lock = threading.Lock()
        self._closing = threading.Event()
        #: The port each socket got (a ``port`` of 0 is the system's pick): ``(address, "udp" | "tcp")`` -> port, filled by ``start``.
        self.ports: Dict[Tuple[str, str], int] = {}

    def _family(self, address: str) -> int:
        return socket.AF_INET6 if ":" in address else socket.AF_INET

    def start(self) -> None:
        for address in self.binds:
            family = self._family(address)
            udp = socket.socket(family, socket.SOCK_DGRAM)
            tcp = socket.socket(family, socket.SOCK_STREAM)
            for sock in (udp, tcp):
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                self._sockets.append(sock)
            tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            udp.bind((address, self.port))
            tcp.bind((address, self.port))
            tcp.listen(16)
            self.ports[(address, "udp")] = udp.getsockname()[1]
            self.ports[(address, "tcp")] = tcp.getsockname()[1]
            self._spawn(self._udp_loop, udp)
            self._spawn(self._tcp_loop, tcp)

    def _spawn(self, target: Callable[..., None], *args: object) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        self._threads.append(thread)

    def stop(self) -> None:
        """Closes every socket and returns when no thread of the server is alive. On Linux ``close`` does not wake a thread blocked in ``recvfrom`` or ``accept`` on that socket, ``shutdown`` does: it comes first.
        The loops end, then the threads of the connections they accepted; a thread that does not end within ``STOP_DEADLINE`` is an error naming it."""
        self._closing.set()
        for sock in self._sockets:
            _release(sock)
        _join_all(self._threads, "the loop")
        with self._lock:
            connections = list(self._connections)
        for _thread, connection in connections:
            _release(connection)
        _join_all([thread for thread, _connection in connections], "the connection")

    def _tag(self, query: "Query") -> Dict[str, object]:
        """Fields a subclass adds to the record of a query (none here)."""
        return {}

    def _handle(self, packet: bytes, source: str, over_tcp: bool) -> Optional[bytes]:
        query = parse(packet)
        if query is None:
            return None
        if self.log is not None:
            mapped = source.split("%", 1)[0].lower().startswith("::ffff:")
            self.log({"name": query.name, "type": query.type_name, "family": 6 if ":" in source and not mapped else 4,
                      "client": lab.client_of_source(source), "ns": self.namespace, "transport": "tcp" if over_tcp else "udp", **self._tag(query)})
        response = answer(query, self.zone)
        if not over_tcp and len(response) > UDP_LIMIT:
            response = struct.pack(">HHHHHH", query.ident, 0x8200 | 0x0400 | (query.flags & 0x0100), 1, 0, 0, 0) + query.question
        return response

    def _udp_loop(self, sock: socket.socket) -> None:
        while not self._closing.is_set():
            try:
                packet, peer = sock.recvfrom(4096)
            except OSError:
                return
            if self._closing.is_set() or peer is None:      # ``shutdown`` woke the read with nothing in it
                return
            response = self._handle(packet, peer[0], False)
            if response is not None:
                try:
                    sock.sendto(response, peer)
                except OSError:
                    pass

    def _tcp_loop(self, listener: socket.socket) -> None:
        while not self._closing.is_set():
            try:
                connection, peer = listener.accept()
            except OSError:
                return
            with self._lock:
                if self._closing.is_set():
                    connection.close()
                    return
                thread = threading.Thread(target=self._tcp_connection, args=(connection, peer[0]), daemon=True)
                self._connections.append((thread, connection))
            thread.start()

    def _tcp_connection(self, connection: socket.socket, source: str) -> None:
        with connection:
            connection.settimeout(30)
            try:
                while True:
                    head = _read_exactly(connection, 2)
                    if head is None:
                        return
                    packet = _read_exactly(connection, struct.unpack(">H", head)[0])
                    if packet is None:
                        return
                    response = self._handle(packet, source, True)
                    if response is None:
                        return
                    connection.sendall(struct.pack(">H", len(response)) + response)
            except OSError:
                return


#: How long ``ZoneServer.stop`` waits for a thread to end after its socket was shut down: a bound for a thread that is stuck, never the condition of a wait that works.
STOP_DEADLINE = 30.0


def _release(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)      # wakes the thread blocked on it (Linux); an unconnected datagram socket answers ENOTCONN and wakes it all the same
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _join_all(threads: Sequence[threading.Thread], what: str) -> None:
    for thread in threads:
        thread.join(STOP_DEADLINE)
    alive = [thread.name for thread in threads if thread.is_alive()]
    if alive:
        raise RuntimeError("%s of the lab DNS did not end after stop: %s" % (what, alive))


def _read_exactly(connection: socket.socket, size: int) -> Optional[bytes]:
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            return None
        data += chunk
    return data


def build_zone(extra: Optional[Dict[str, Dict[str, List[str]]]] = None) -> Dict[str, Dict[str, List[str]]]:
    """THE table of the zone: the names of ``_dualstack_lab.ZONE_RECORDS`` and the names ``extra`` adds (the services of the lab hand theirs in, ``_dualstack_services.zone_records()``), a name
    in both being an error. Record type -> values: A and AAAA hold addresses, HTTPS holds the presentation form ``encode_https`` reads."""
    zone: Dict[str, Dict[str, List[str]]] = {name: {kind: list(values) for kind, values in records.items()} for name, records in lab.ZONE_RECORDS.items()}
    for name, records in (extra or {}).items():
        if name in zone:
            raise ValueError("the name %s is in the zone of the lab and in the names added to it: one table, one owner" % name)
        zone[name] = {kind: list(values) for kind, values in records.items()}
    return zone


def load_zone(path: Path) -> Dict[str, Dict[str, List[str]]]:
    """The complete zone written as JSON (``{name: {type: [values]}}``) by whoever assembled it: what the server of ``ds-srv`` is given with ``--zone``."""
    zone = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(zone, dict) or not all(isinstance(r, dict) for r in zone.values()):
        raise ValueError("%s is not a zone: expected {name: {type: [values]}}" % path)
    return {str(name).lower(): {str(kind): [str(v) for v in values] for kind, values in records.items()} for name, records in zone.items()}


def tally(records: Sequence[Dict[str, object]]) -> Dict[Tuple[str, str, str], int]:
    """(client, name, type) -> how many times it was asked: the form the summary of the probe prints."""
    out: Dict[Tuple[str, str, str], int] = {}
    for record in records:
        key = (str(record.get("client")), str(record.get("name")), str(record.get("type")))
        out[key] = out.get(key, 0) + 1
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--ns", required=True, help="the namespace this server runs in, written in every record")
    serve.add_argument("--log", type=Path, required=True)
    serve.add_argument("--port", type=int, default=lab.DNS_PORT)
    serve.add_argument("--bind", action="append", required=True)
    serve.add_argument("--zone", type=Path, help="the complete zone as JSON ({name: {type: [values]}}); without it the zone is that of the lab alone (_dualstack_lab.ZONE_RECORDS)")
    args = parser.parse_args(argv)
    server = ZoneServer(args.bind, args.port, load_zone(args.zone) if args.zone is not None else build_zone(), lab.JsonLog(args.log), args.ns)
    server.start()
    print(lab.READY_LINE, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
