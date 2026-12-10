"""The DNS trap of the dual-stack lab: a resolver that records every query it receives and refuses it.

    python tests/_dualstack_trap.py serve --ns NAME --log FILE [--port 53] --bind ADDRESS [--bind ADDRESS ...]

A browser behind a proxy must not ask any resolver of its own machine for a name: the proxy resolves. The resolver the browser's machine names (the ``resolv.conf`` of its namespace) is this
trap, so a query that reaches it is a LEAK of the system resolver, measured. It is the zone server of ``_dualstack_dns.py`` with an empty zone (nothing is served, nothing is forwarded),
whose every answer is rewritten to REFUSED (RCODE 5). The record is the one of the zone server: the name, the type, the family and the client of the plan, the namespace given at start-up.
The server prints ``READY`` alone on a line once every socket is bound and listening.
"""
from __future__ import annotations

import argparse
import struct
import sys
import threading
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dualstack_dns as dns  # noqa: E402
import _dualstack_lab as lab  # noqa: E402

REFUSED = 5
#: The bits of the flags word the rewrite replaces: the authoritative-answer bit and the four bits of the response code.
AA_AND_RCODE = 0x040F


class RefusingServer(dns.ZoneServer):
    """The zone server with an empty zone, answering REFUSED to every query it can read (a packet it cannot read gets no answer, as in the zone server)."""

    def _handle(self, packet: bytes, source: str, over_tcp: bool) -> Optional[bytes]:
        response = super()._handle(packet, source, over_tcp)
        if response is None:
            return None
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
    server = RefusingServer(args.bind, args.port, {}, lab.JsonLog(args.log), args.ns)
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
