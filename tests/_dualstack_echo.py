"""The echo server of the dual-stack lab: an HTTP server that answers with the family the client arrived with.

    python tests/_dualstack_echo.py serve --log FILE [--ports-file FILE]

One listening socket on the IPv6 wildcard with IPV6_V6ONLY off, so an IPv4 client and an IPv6 client reach the same socket (an IPv4 client appears as an IPv4-mapped address, and counts
as 4). ``GET /family`` answers ``{"family": 4}`` or ``{"family": 6}`` as text/plain (a page of JSON would be drawn by the browser's JSON viewer, and the probe reads the text), with
``Access-Control-Allow-Origin: *``. Any other path is a 404 with an empty body. The record (``--log``, one JSON object per line) holds the family and the path of each request and never
the client's address. The port is chosen by the system (port 0) and published: the server writes ``{"port": N}`` to ``--ports-file`` and prints it, then prints ``READY`` alone on a line once it is listening.

Reusable: :func:`family_of` is the one place that turns a peer address into 4 or 6, and :class:`EchoServer` is the socket and the handler.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _dualstack_lab as lab  # noqa: E402

FAMILY_PATH = "/family"


def family_of(peer: str) -> int:
    """6 for an IPv6 peer, 4 for an IPv4 peer and for an IPv4-mapped IPv6 one (what a dual-stack socket shows of an IPv4 client)."""
    text = peer.split("%", 1)[0].lower()
    if text.startswith("::ffff:") or ":" not in text:
        return 4
    return 6


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: "EchoServer"

    def do_GET(self) -> None:  # noqa: N802  (the name http.server calls)
        path = self.path.split("?", 1)[0]
        family = family_of(self.client_address[0])
        self.server.record({"family": family, "path": path})
        if path != FAMILY_PATH:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        body = json.dumps({"family": family}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


class EchoServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, port: int, log: Optional[lab.JsonLog]) -> None:
        self._log = log
        super().__init__((lab.ANY6, port), _Handler)

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()

    def record(self, record: dict) -> None:
        if self._log is not None:
            self._log(record)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--log", type=Path, required=True)
    serve.add_argument("--port", type=int, default=0, help="0 (the default): the system chooses, and the port is published")
    serve.add_argument("--ports-file", type=Path, help="write {\"port\": N} here before READY")
    args = parser.parse_args(argv)
    server = EchoServer(args.port, lab.JsonLog(args.log))
    port = server.server_address[1]
    if args.ports_file is not None:
        args.ports_file.write_text(json.dumps({"port": port}) + "\n", encoding="utf-8")
    print(json.dumps({"port": port}), flush=True)
    print(lab.READY_LINE, flush=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
