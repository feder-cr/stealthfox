"""The exit address of the lab: what a launch of an e2e test is told about where it leaves from, so that no test asks a service of the internet.

A launch (``InvisiblePlaywright(...)``, ``launch_server(...)``) composes its session in the core (``invisible_core.prepare_session_geo``), and the first step
of it is ``invisible_core._geo.measure_exit``: with no proxy, HTTP requests to "what is my address" services (api64.ipify.org, icanhazip.com and the services
of one family: ``_geo._NAME_ECHOES``), whose answer is looked up in the GeoIP database for the zone, the language and the position of the session, and whose
families (``Exit.v4``, ``Exit.v6``) are what the declared network follows.
Every e2e test that names neither ``timezone=`` nor ``proxy=`` (222 launches in 125 files), and every test that names only a zone, therefore depended on
those services and on the network of the runner reaching them. The product is not wrong to ask: a user has no other way to know their exit. A TEST has one:
it declares it.

This module is that declaration, made once per session by the autouse fixture of ``conftest.py`` (``_the_lab_declares_the_exit``):

* the question with NO proxy is answered :data:`LAB_EGRESS_IP` (the echo seam of the core, ``_geo._http_get``, is the replaced function: the echoes of IPv4
  answers it, the echoes of IPv6 find no route, so the lab exit has no IPv6 and the address a site sees is derived from the IPv4 one), a public address (so the core does not refuse it as unroutable) that the GeoIP database of
  the lab (``scripts/ci_lab_geoip.py``: one record for every public address that is not one of its six exits) maps to New York, en-US. The same session
  as before on every runner, whatever its address and whatever its network;
* the question WITH a proxy is answered by the proxy of the lab it goes through, never by a service of the internet. The product asks it HTTPS
  (``https://api64.ipify.org`` through the proxy by name, or by address through a SOCKS proxy, ``_geo._LITERAL_ECHOES``), and no proxy of the tests can answer a TLS request as the service: a proxy that FORWARDS for real
  (``Socks5TcpOnly``, the gateway of ``tests/_socks_servers.py``, the SOCKS5 server of ``test_proxy_socks_auth_e2e.py``) carried it to the
  internet, and the launch was told the address of whatever machine ran the test, which on a GitHub runner changed (NAT) in the middle of a session:
  ``ProxyEgressDrifted``. Such a proxy DECLARES its exit (``_socks_servers.declare_exit``) and this module answers with it, with no request at all;
  as a backstop it refuses to forward the question (``_socks_servers.asks_the_world``), and the autouse fixture ``_no_test_asks_the_world_where_it_leaves_from``
  of ``conftest.py`` fails the test that made it. A proxy that refuses everything past loopback (the DoH gateways, the HTTP proxy of the tests) cannot
  carry the question anywhere: it is not declared, and its question goes to the discovery, which it refuses. A test that replaces the question
  (``tests/_udp_line.egress_by_proxy``) does it with ``monkeypatch`` for its own duration, which undoes to this answer and not to the network;
* the database is the lab's too: when ``STEALTHFOX_GEOIP_MMDB`` is not set (a developer's machine; the CI legs set it) it is built here, from the same table
  and the same bytes, instead of the core asking GitHub which database is the latest.

A test that must prove the measurement itself asks for the fixture ``local_egress_echo``: the real function, against an echo service of its own on
loopback. Nothing in a test goes to the internet to know an address.
"""
from __future__ import annotations

import importlib.util
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from _servers import LocalServer
from _socks_servers import declared_exit6_of, declared_exit_of

ROOT = Path(__file__).resolve().parent.parent


def _address(*parts: int) -> str:
    return ".".join(str(part) for part in parts)


#: The exit every e2e launch with no proxy declares. A public address that is in no reserved range and in none of the six exits of the lab database, so
#: the lab database answers it with its one record for the rest of the public space (US, America/New_York, en-US), the same on every machine.
LAB_EGRESS_IP = _address(8, 8, 8, 8)


class Reply:
    """What an echo of the core answers, as ``_geo._ask`` reads it: the text, and ``raise_for_status`` (nothing to raise)."""

    def __init__(self, text: str) -> None:
        self.text = text

    def raise_for_status(self) -> None:
        pass


def question_of(url: str) -> "Tuple[Optional[str], bool]":
    """``(question, by_literal)`` of an echo URL of the core (``v4`` or ``v6``), or ``(None, False)`` for any other URL."""
    from invisible_core import _geo

    for question, urls in _geo._NAME_ECHOES.items():
        if url in urls:
            return question, False
    for question, urls in _geo._LITERAL_ECHOES.items():
        if url in urls:
            return question, True
    return None, False


def answer(url: str, address: Optional[str]) -> Reply:
    """What the echo at ``url`` says when the exit is ``address`` (``None``: an exit with no address at all): the address as the text of a
    by-name echo, the ``ip=`` line of a by-literal one. An echo of one family has no route to an exit of the other: the request fails, as it
    does on a network that has not that family."""
    import ipaddress

    question, by_literal = question_of(url)
    if question is None:
        raise AssertionError("%s is not an echo of the core" % url)
    if isinstance(address, tuple):
        # An exit with both families, ``(v4, v6)``: each echo answers with its own (the address a site sees is derived by the core from the two).
        v4, v6 = address
        address = {"v4": v4, "v6": v6}[question]
    wanted = {"v4": 4, "v6": 6}.get(question)
    if address is None or (wanted is not None and ipaddress.ip_address(address).version != wanted):
        raise ConnectionError("no route over IPv%s to the echo" % (wanted or "?"))
    return Reply("fl=1\nip=%s\nts=0\n" % address if by_literal else address)


def echoes_of(address: Optional[str]) -> Callable[..., Reply]:
    """A replacement for ``_geo._http_get`` that answers every echo of the core as an exit with ``address`` would (:func:`answer`), whatever the proxy."""
    def echo(url: str, proxies: Optional[Dict[str, Any]] = None, *args: Any, **kwargs: Any) -> Reply:
        return answer(url, address)

    return echo


class DeclaredExit:
    """The replacement of ``_geo._http_get``, the echo seam of the measurement of the exit: counts the questions it answers. A question with no
    proxy is answered :attr:`ip`; one behind a proxy that forwards for real is answered the exit that proxy declared (``_socks_servers.declare_exit``);
    one behind a proxy that declared nothing (a proxy that refuses the world) is passed on to what answered it before. ``direct_questions`` counts
    the measurements made with no proxy: a session with no proxy asks the question of IPv4 once for each measurement, trying its echoes in order, so
    the first echo of IPv4 is asked once per measurement whatever answers (the echo of IPv6 is not counted: it is a
    second question); ``proxied_questions`` lists the proxy of every request made through one."""

    def __init__(self, original: Callable[..., Any], ip: str = LAB_EGRESS_IP) -> None:
        self.original = original
        self.ip = ip
        self.direct_questions = 0
        self.proxied_questions: List[Any] = []

    def __call__(self, url: str, proxies: Optional[Dict[str, Any]] = None, *args: Any, **kwargs: Any) -> Any:
        if not proxies:
            from invisible_core import _geo

            if url == _geo._NAME_ECHOES["v4"][0]:
                self.direct_questions += 1
            return answer(url, self.ip)
        server = proxies.get("https") or proxies.get("http")
        self.proxied_questions.append(server)
        declared = declared_exit_of(server)
        if declared is not None:
            declared6 = declared_exit6_of(server)
            return answer(url, (declared, declared6) if declared6 is not None else declared)
        return self.original(url, proxies, *args, **kwargs)


def an_exit(*, verdict: Optional[str] = None, v4: Optional[str] = "203.0.113.7", v6: Optional[str] = None) -> Any:
    """An ``invisible_core.Exit`` by hand, as the measurement would have made it, for a test that is not about the measurement: ``v4`` and ``v6``
    are the exits (addresses of the documentation ranges), the address a site sees is ``v6`` or else ``v4`` (the order Firefox connects in), and
    ``verdict`` (``coherent``, ``no``, ``unmeasured`` or ``None``: the road has no relay) is the UDP verdict the probe of the relay makes it."""
    from invisible_core._exit import Exit, UdpProbe

    probe = {None: None,
             "coherent": UdpProbe("mapped", v4, v6),
             "no": UdpProbe("refused"),
             "unmeasured": UdpProbe("silent")}[verdict]
    return Exit(v6 or v4, v4, v6, probe, None)


def lab_geoip() -> Any:
    """The module ``scripts/ci_lab_geoip.py`` (its ``NETWORKS`` table is where the addresses of the lab's exits are)."""
    spec = importlib.util.spec_from_file_location("ci_lab_geoip_of_the_tests", ROOT / "scripts" / "ci_lab_geoip.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lab_database_bytes() -> bytes:
    """The GeoIP database of the lab, from ``scripts/ci_lab_geoip.py`` (the same bytes on every run)."""
    return lab_geoip().build_bytes()


def use_the_lab_database(patch: Any, directory: Path, environ: Optional[Dict[str, str]] = None) -> Optional[Path]:
    """Point ``STEALTHFOX_GEOIP_MMDB`` at the lab database when nothing does yet (a CI leg has set it, and its sha256 is the pin's). ``patch`` is a
    ``pytest.MonkeyPatch``: the variable goes back with it. Returns the file written, or None when the variable was already set."""
    import os

    seen = os.environ if environ is None else environ
    if seen.get("STEALTHFOX_GEOIP_MMDB"):
        return None
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "geoip-aio-all.mmdb"
    path.write_bytes(lab_database_bytes())
    patch.setenv("STEALTHFOX_GEOIP_MMDB", str(path))
    return path


def install(patch: Any, directory: Path) -> Optional[DeclaredExit]:
    """Declare the exit of the lab for the duration of ``patch`` (a ``pytest.MonkeyPatch``). None when the core is not importable: the user-path e2e
    files run in an environment that has not got it and make their own."""
    try:
        from invisible_core import _geo
    except ImportError:
        return None
    declared = DeclaredExit(_geo._http_get)
    patch.setattr(_geo, "_http_get", declared)
    use_the_lab_database(patch, directory)
    return declared


class EchoService:
    """What the three services of the product answer, on loopback: the address of the caller as the body, and the number of questions it was asked."""

    def __init__(self, answer: str = LAB_EGRESS_IP) -> None:
        owner = self
        self.answer = answer
        self.questions = 0

        class Handler(BaseHTTPRequestHandler):
            timeout = 5

            def do_GET(self) -> None:
                owner.questions += 1
                body = owner.answer.encode("ascii")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any, **kwargs: Any) -> None:
                pass

        self._server = LocalServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/" % self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
