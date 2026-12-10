"""The DNS trap of the dual-stack lab: a resolver that records every query it receives and refuses it, except those of Firefox's connectivity service, which it answers.

    python tests/_dualstack_trap.py serve --ns NAME --log FILE [--port 53] --bind ADDRESS [--bind ADDRESS ...]

A browser behind a proxy must not ask any resolver of its own machine for a name: the proxy resolves. The resolver the browser's machine names (the ``resolv.conf`` of its namespace) is this
trap, so a query that reaches it is a LEAK of the system resolver, measured. It is the zone server of ``_dualstack_dns.py`` whose every answer is rewritten to REFUSED (RCODE 5), nothing is forwarded. The one exception are the four names
of Firefox's connectivity service (``_dualstack_services.CONNECTIVITY_HOSTS``): a retail Firefox behind a proxy at home asks them of the home's DNS (the service checks DNS_v4, DNS_v6, DNS_HTTPS and the NAT64 name
with native lookups, whatever the road of the pages is) and gets the answers of the internet, and without a reply the service says that DNS_HTTPS is not available, so the browser stops asking the HTTPS record of a
site (nsHttpChannel.cpp ``canUseHTTPSRRonNetwork``). The trap answers those names as the zone of the lab does (``_dualstack_services.connectivity_zone``) and marks their record
(``lab.TRAP_CONNECTIVITY_FIELD``), so that the report tells them from the leaks. Every other name is a leak. The record is the one of the zone server: the name, the type, the family and the client of the
plan, the namespace given at start-up.
The server prints ``READY`` alone on a line once every socket is bound and listening.
"""
from __future__ import annotations

import argparse
import struct
import sys
import threading
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dualstack_dns as dns  # noqa: E402
import _dualstack_lab as lab  # noqa: E402
import _dualstack_services as services  # noqa: E402

REFUSED = 5
#: The bits of the flags word the rewrite replaces: the authoritative-answer bit and the four bits of the response code.
AA_AND_RCODE = 0x040F


class RefusingServer(dns.ZoneServer):
    """The zone server whose zone is the connectivity service's names alone (``_dualstack_services.connectivity_zone``): those are answered and their record is marked, every other query it can read is
    answered REFUSED (a packet it cannot read gets no answer, as in the zone server)."""

    def __init__(self, binds: Sequence[str], port: int, log: Callable[[Dict[str, object]], None], namespace: str) -> None:
        super().__init__(binds, port, services.connectivity_zone(), log, namespace)

    def _tag(self, query: dns.Query) -> Dict[str, object]:
        return {lab.TRAP_CONNECTIVITY_FIELD: True} if query.name in self.zone else {}

    def _handle(self, packet: bytes, source: str, over_tcp: bool) -> Optional[bytes]:
        response = super()._handle(packet, source, over_tcp)
        if response is None:
            return None
        query = dns.parse(packet)
        if query is not None and query.name in self.zone:
            return response
        flags = struct.unpack(">H", response[2:4])[0]
        return response[:2] + struct.pack(">H", (flags & ~AA_AND_RCODE) | REFUSED) + response[4:]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--ns", required=True, help="the namespace this server runs in, written in every record")
    serve.add_argument("--log", type=Path, required=True)
    serve.add_argument("--port", type=int, default=lab.DNS_PORT)
    serve.add_argument("--bind", action="append", required=True)
    args = parser.parse_args(argv)
    server = RefusingServer(args.bind, args.port, lab.JsonLog(args.log), args.ns)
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
