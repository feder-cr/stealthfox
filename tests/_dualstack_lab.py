"""The dual-stack network lab of the wrapper's network tests: the plan of its addresses, and the building and tearing down of the network (Linux and Windows).

One plan, here. The DNS server (``_dualstack_dns.py``), the echo server (``_dualstack_echo.py``) and the probe (``scripts/dualstack_probe.py``) read the addresses, the names, the
ports and the clients from this module and keep no copy. No address is written out as text in this repository: the plan builds its addresses from numbers (``v4``, ``v6``), as
``scripts/ci_lab_geoip.py`` does. The sites, the DNS and the services are in the documentation ranges; the exits of the homes are public (the core accepts only public exits, and our engine refuses the documentation
IPv6 range as a prefix): IPv4 networks of ``scripts/ci_lab_geoip.py`` NETWORKS, IPv6 prefixes in 3000::/5 (its NETWORKS6), read from that script.

WHAT THE LAB IS. A browser reads three facts about the network before it asks for an IPv6 address (netwerk/dns/GetAddrInfo.cpp: ``SkipIPv6DNSLookup`` asks
``nsINetworkLinkService::HasNonLocalIPv6Address``):

* Linux (netwerk/system/netlink/NetlinkService.cpp, ``CalculateIDForFamily``): a default route of the family whose gateway has its MAC in the neighbour table. An address on
  ``lo`` is not enough. So every client has a veth to the server namespace, a default route per family it has, and a PERMANENT neighbour entry for each gateway (the browser sees
  the route at start-up, whatever the neighbour discovery has done by then).
* Windows (netwerk/system/win32/nsNotifyAddrListener.cpp): an adapter that is up, is not the software loopback, and has an IPv6 address that is neither link-local nor loopback. An
  address added to the runner's own adapter took the runner off the network (wrapper ci/required-suites.json, runs 43314251547 and 43334169682), and the software loopback takes no
  address, so the lab is one Microsoft KM-TEST Loopback adapter made with devcon.

THE NAMESPACES (Linux), the topology of ``LinuxLab``. Every name below is written with the default prefix ``ds``; the prefix is the one of ``ns_prefix()`` (the variable ``DUALSTACK_NS_PREFIX``,
one to four of [a-z0-9], ``ds`` when it is not set), so that two labs with two prefixes live side by side on one machine: every name that lives in the namespace space of the machine (the namespaces,
the veth ends before they are moved, ``/etc/netns/<ns>``) carries the prefix, and nothing of a lab is added to the root namespace (the addresses, routes, neighbours and rules are all inside its own
namespaces). ``ds-srv`` holds the sites, the DNS and the services on a dummy interface and forwards nothing. A home is a router and its client:
``ds-rt4``/``ds-cli4`` (IPv4 only, NAT44), ``ds-rt46``/``ds-cli46`` (dual stack: NAT44 and IPv6 routed without NAT) and ``ds-rt46u``/``ds-cli46u`` (as the last, and the router drops every
forwarded UDP datagram except those to port 53 of the lab's DNS); ``ds-cli6`` (IPv6 only) is linked to the server without a router. ``ds-px`` is the namespace of the proxies (public WAN, forwarding
off) and ``ds-clipx`` the browser behind a proxy: its default routes lead to ``ds-px``, which forwards nothing, and its resolver is a trap (``_dualstack_trap.py``). ``/etc/netns/<ns>/resolv.conf``
and ``nsswitch.conf`` (``hosts: files dns``) are read by ``ip netns exec``, so the resolver of the host never answers in place of the lab.

Everything here that starts a process closes it with its whole tree (``kill_tree``).
"""
from __future__ import annotations

import glob
import importlib.util
import ipaddress
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from _ports import process_name, who_holds
from _waits import wait_until

HERE = Path(__file__).resolve().parent
DNS_SCRIPT = HERE / "_dualstack_dns.py"
ECHO_SCRIPT = HERE / "_dualstack_echo.py"
TRAP_SCRIPT = HERE / "_dualstack_trap.py"

#: What a server prints, alone on a line, once its sockets are bound and it is listening: the probe waits for this line, never for a time.
READY_LINE = "READY"
#: How many characters of the end of a failed server's stderr go into the message of the error.
STDERR_TAIL = 1500


# ---------------------------------------------------------------------------------------------------------------------------------------------- addresses

def v4(a: int, b: int, c: int, d: int) -> str:
    """A dotted address from its four numbers."""
    return ".".join(str(n) for n in (a, b, c, d))


def v6(*groups: int) -> str:
    """The compressed text of an IPv6 address from its eight 16-bit groups."""
    if len(groups) != 8:
        raise ValueError("an IPv6 address has eight groups, got %d" % len(groups))
    value = 0
    for group in groups:
        value = (value << 16) | group
    return str(ipaddress.IPv6Address(value))


#: The wildcard of an IPv6 listening socket (dual stack with IPV6_V6ONLY off), by number like every other address.
ANY6 = str(ipaddress.IPv6Address(0))

# ---------------------------------------------------------------------------------------------------------------------------------------------- the plan

#: The prefix of the names a lab owns in the namespace space of the machine: the variable that sets it, the default, and what it may be (it ends up in an interface name, at most 15 characters, see ``temp_link_names``).
PREFIX_VARIABLE = "DUALSTACK_NS_PREFIX"
DEFAULT_NS_PREFIX = "ds"
PREFIX_PATTERN = re.compile(r"[a-z0-9]{1,4}")
#: The label of the server namespace (the routers and the clients are named by their own labels).
SERVER_LABEL = "srv"
#: The longest name of a network interface the kernel takes.
IFACE_NAME_MAX = 15

#: The sites (what the names of the zone and the literals point to) and the DNS, both on the dummy interface of the server namespace.
SITE4 = v4(198, 51, 100, 65)
SITE6 = v6(0x2001, 0xDB8, 0x651, 0, 0, 0, 0, 0x65)
DNS4 = v4(198, 51, 100, 53)
DNS6 = v6(0x2001, 0xDB8, 0x651, 0, 0, 0, 0, 0x53)
#: The addresses the DNS server listens on and the sites answer on.
DNS_BINDS = (DNS4, DNS6)
DNS_PORT = 53
#: The echo server binds port 0 and publishes the port it got (``--ports-file``, read by ``read_echo_port``): no port of the lab is fixed but the DNS port, which a resolver
#: configuration cannot name.

#: The zone the lab answers for: name -> {record type: [addresses]}. Any other name is NXDOMAIN; any other type of these names is NODATA.
NAMES = {"dual": "dual.test", "v6only": "v6only.test", "v4only": "v4only.test"}
ZONE_RECORDS: Dict[str, Dict[str, List[str]]] = {
    NAMES["dual"]: {"A": [SITE4], "AAAA": [SITE6]},
    NAMES["v6only"]: {"AAAA": [SITE6]},
    NAMES["v4only"]: {"A": [SITE4]},
}
#: The suffix the Windows name-resolution policy rule covers.
ZONE_SUFFIX = ".test"


class LabError(RuntimeError):
    """The lab could not be built, or a step of it failed: the probe could not measure."""


def checked_prefix(value: str) -> str:
    """``value`` when it is a prefix of the lab (one to four of [a-z0-9]), ``LabError`` otherwise."""
    if PREFIX_PATTERN.fullmatch(value) is None:
        raise LabError("%s is %r: a prefix is one to four characters of [a-z0-9]" % (PREFIX_VARIABLE, value))
    return value


def ns_prefix() -> str:
    """The prefix of this lab: ``DUALSTACK_NS_PREFIX`` (checked), ``ds`` when it is not set."""
    value = os.environ.get(PREFIX_VARIABLE)
    return DEFAULT_NS_PREFIX if value is None else checked_prefix(value)


def namespace_name(label: str, prefix: Optional[str] = None) -> str:
    """The namespace of ``label`` under ``prefix`` (this lab's when None): ``<prefix>-<label>``. The prefix has no dash, so two prefixes never make the same name."""
    return "%s-%s" % (ns_prefix() if prefix is None else checked_prefix(prefix), label)


def server_ns(prefix: Optional[str] = None) -> str:
    return namespace_name(SERVER_LABEL, prefix)


def temp_link_names(count: int, prefix: Optional[str] = None) -> Tuple[str, str]:
    """The names the two ends of the ``count``-th veth pair have in the root namespace, between their creation and their move into the namespaces: ``<prefix>-ta<count>`` and ``<prefix>-tb<count>``.
    They are the one thing of a lab that is in the root namespace, so they carry the prefix like everything else that is named there."""
    base = ns_prefix() if prefix is None else checked_prefix(prefix)
    names = ("%s-ta%d" % (base, count), "%s-tb%d" % (base, count))
    if any(len(n) > IFACE_NAME_MAX for n in names):
        raise LabError("the veth end %s is longer than %d characters, the longest name the kernel takes" % (max(names, key=len), IFACE_NAME_MAX))
    return names


@dataclass(frozen=True)
class Leg:
    """One family of one client: its own address, its gateway and the prefix length. For a client the gateway is the address of its router on the LAN (or of the server, when it has no
    router); for the WAN leg of a router ``client`` is the router's own address and ``gateway`` the server's end of the link."""
    client: str
    gateway: str
    prefix: int


@lru_cache(maxsize=None)
def _geoip_tables() -> Tuple[Dict[str, Tuple[Any, ...]], Dict[str, Tuple[Any, ...]]]:
    """``(NETWORKS, NETWORKS6)`` of scripts/ci_lab_geoip.py: the one table of the lab's public networks (the core accepts only public exits, and the GeoIP database of every leg is made from
    it), read from the script itself so that no network is written twice."""
    spec = importlib.util.spec_from_file_location("ci_lab_geoip_of_the_lab", HERE.parent / "scripts" / "ci_lab_geoip.py")
    if spec is None or spec.loader is None:
        raise LabError("scripts/ci_lab_geoip.py cannot be loaded from %s" % HERE.parent)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.NETWORKS, module.NETWORKS6


def _network_of(country: str, version: int) -> Any:
    table = _geoip_tables()[0 if version == 4 else 1]
    found = [ipaddress.ip_network(cidr) for cidr, row in table.items() if row[0] == country]
    if len(found) != 1:
        raise LabError("the GeoIP table of scripts/ci_lab_geoip.py has %d IPv%d networks for %s, the plan needs exactly one" % (len(found), version, country))
    return found[0]


def wan4(country: str) -> Leg:
    """The IPv4 WAN link of a router whose exit is the network of ``country``: the router is the .5 of the /24 (as the tests of the GeoIP database look it up), the server the .1."""
    base = int(_network_of(country, 4).network_address)
    return Leg(str(ipaddress.IPv4Address(base + 5)), str(ipaddress.IPv4Address(base + 1)), 24)


def subnet6(country: str, index: int) -> Leg:
    """The ``index``-th /64 of the /48 of ``country`` (3000::/5, scripts/ci_lab_geoip.py NETWORKS6): the host is ::2, its gateway ::1."""
    base = int(_network_of(country, 6).network_address) + (index << 64)
    return Leg(str(ipaddress.IPv6Address(base + 2)), str(ipaddress.IPv6Address(base + 1)), 64)


def lan6(country: str) -> Leg:
    """The first /64 of the /48 of ``country``: the client is ::2, its gateway ::1."""
    return subnet6(country, 0)


def link6(country: str) -> Leg:
    """The second /64 of the /48 of ``country``: the IPv6 WAN link of a router (the router ::2, the server ::1). The LAN prefix is routed through it, without NAT."""
    return subnet6(country, 1)


@dataclass(frozen=True)
class Router:
    """A router namespace of a home (or a namespace of proxies, which forwards nothing). ``wan4`` and ``wan6`` are its links to the server namespace (None: none of that family).
    ``behind`` names the router of a home it hangs from, through an uplink on that home's extended LAN (``up4``, ``up6``: ``client`` is its own address on it, ``gateway`` the home router's):
    the home router routes to it without translation, and it has routes back to the home's clients."""
    label: str
    wan4: Optional[Leg]
    wan6: Optional[Leg]
    forwards: bool = True
    nat44: bool = False
    drops_udp: bool = False
    behind: Optional[str] = None
    up4: Optional[Leg] = None
    up6: Optional[Leg] = None

    @property
    def ns(self) -> str:
        return namespace_name(self.label)


@dataclass(frozen=True)
class Client:
    """A client namespace: its LAN legs (``v4``, ``v6``), the router it sits behind (None: linked to the server directly), whether it has a direct road out (``direct``: False for the
    browser that is meant to reach the world only through a proxy), and the resolver its resolv.conf names (None: the lab's DNS of each family it has)."""
    label: str
    v4: Optional[Leg]
    v6: Optional[Leg]
    router: Optional[str] = None
    direct: bool = True
    resolver: Optional[Tuple[str, ...]] = None

    @property
    def ns(self) -> str:
        return namespace_name(self.label)

    @property
    def families(self) -> Tuple[int, ...]:
        """The families of its LAN legs."""
        return tuple(f for f, leg in ((4, self.v4), (6, self.v6)) if leg is not None)

    @property
    def reach(self) -> Tuple[int, ...]:
        """The families over which it reaches the sites: its own, or none when it has no direct road."""
        return self.families if self.direct else ()

    @property
    def nameservers(self) -> Tuple[str, ...]:
        """What the namespace's resolv.conf names: the resolver of the plan, or the lab's DNS of each family the client has (IPv4 first)."""
        if self.resolver is not None:
            return self.resolver
        return tuple(a for a, leg in ((DNS4, self.v4), (DNS6, self.v6)) if leg is not None)

    def exit_address(self, family: int) -> Optional[str]:
        """The source address a server sees of this client over ``family`` (None: it has none): its own IPv6 address, and its IPv4 address, which is the router's WAN address when the
        router translates it."""
        leg = self.v4 if family == 4 else self.v6
        if leg is None:
            return None
        home = router(self.router) if self.router else None
        if family == 4 and home is not None and home.nat44 and home.wan4 is not None:
            return home.wan4.client
        return leg.client

    @property
    def seen(self) -> Tuple[str, ...]:
        """The source addresses a server sees of this client: its IPv4 exit and its IPv6 one."""
        return tuple(a for a in (self.exit_address(4), self.exit_address(6)) if a is not None)


#: THE table of the routers: each one's links to the server. Exits are public: the IPv4 network is the one of ``scripts/ci_lab_geoip.py`` NETWORKS for the country named, the IPv6 prefix
#: one of its NETWORKS6 (3000::/5, see there). A home's IPv4 and IPv6 exits are in different countries on purpose.
ROUTERS: Tuple[Router, ...] = (
    Router("rt4", wan4("JP"), None, nat44=True),
    Router("rt46", wan4("DE"), link6("PT"), nat44=True),
    Router("rt46u", wan4("IN"), link6("ES"), nat44=True, drops_udp=True),
    Router("px", wan4("BR"), lan6("KR"), forwards=False),
    # The proxies of context A: reachable from the dual-stack home over its extended LAN (private IPv4, a second /64 of the home's prefix, no translation) and leaving by an exit of their own.
    Router("pxa", wan4("AU"), lan6("AU"), forwards=False, behind="rt46", up4=Leg(v4(192, 168, 146, 2), v4(192, 168, 146, 1), 24), up6=subnet6("PT", 2)),
)

#: The LAN of the proxies (the namespace of the proxies is the gateway of ``clipx``): where the proxies listen and where the DNS trap listens.
PROXY_LAN4 = v4(192, 168, 200, 1)
PROXY_LAN6 = v6(0x3000, 0x651, 0xC, 0, 0, 0, 0, 1)

#: THE table of the clients (the one place their addresses are written). Homes: ``cli4`` (IPv4 only, NAT44), ``cli46`` (dual stack: NAT44 and IPv6 routed without NAT), ``cli46u`` (as cli46,
#: and the router drops every forwarded UDP datagram except those to port 53 of the lab's DNS), ``cli6`` (IPv6 only, linked to the server without a router), ``clipx`` (the browser behind a
#: proxy: its default routes lead to the proxies' namespace, which forwards nothing, and its resolver is a trap that records every query and refuses it).
CLIENTS: Tuple[Client, ...] = (
    Client("cli4", Leg(v4(192, 168, 4, 2), v4(192, 168, 4, 1), 24), None, router="rt4"),
    Client("cli6", None, lan6("CA")),
    Client("cli46", Leg(v4(192, 168, 46, 2), v4(192, 168, 46, 1), 24), lan6("PT"), router="rt46"),
    Client("cli46u", Leg(v4(192, 168, 47, 2), v4(192, 168, 47, 1), 24), lan6("ES"), router="rt46u"),
    Client("clipx", Leg(v4(192, 168, 200, 2), PROXY_LAN4, 24), Leg(v6(0x3000, 0x651, 0xC, 0, 0, 0, 0, 2), PROXY_LAN6, 64), router="px", direct=False,
           resolver=(PROXY_LAN4, PROXY_LAN6)),
)
DUAL_STACK = "cli46"
LABEL_ON_WINDOWS = "windows"
#: The client whose resolver is the trap.
PROXY_CLIENT = "clipx"
#: The namespace of the proxies of context A, and the home it is reachable from.
CONTEXT_PROXY = "pxa"

#: What the names of a lab look like under any prefix, for the teardown that is asked for everything: ``<prefix>-<label of the plan>`` and a veth end of the root namespace.
LAB_NAME_AFTER_PREFIX = "-(?:%s)" % "|".join(re.escape(l) for l in (SERVER_LABEL,) + tuple(r.label for r in ROUTERS) + tuple(c.label for c in CLIENTS))
TEMP_LINK_AFTER_PREFIX = "-t[ab][0-9]+"


def client(label: str) -> Client:
    for c in CLIENTS:
        if c.label == label:
            return c
    raise KeyError("no client %r in the plan (%s)" % (label, ", ".join(c.label for c in CLIENTS)))


def context_proxy_host(family: int = 4) -> str:
    """The address the proxies of context A listen on, as the home reaches it: ``pxa``'s address on the home's extended LAN (private IPv4, or the second /64 of the home's IPv6 prefix)."""
    leg = router(CONTEXT_PROXY).up4 if family == 4 else router(CONTEXT_PROXY).up6
    if leg is None:
        raise KeyError("the proxies of context A have no IPv%d address on the extended LAN" % family)
    return leg.client


def context_proxy_exits() -> Tuple[str, ...]:
    """The addresses a site sees of a connection the proxies of context A open (their own public exits, IPv4 then IPv6). A connection that reaches the sites from the exit of the home
    (``client(DUAL_STACK).seen``) while the context is in use did not go through them: it is a leak."""
    wan = router(CONTEXT_PROXY)
    return tuple(leg.client for leg in (wan.wan4, wan.wan6) if leg is not None)


def router(label: Optional[str]) -> Router:
    for r in ROUTERS:
        if r.label == label:
            return r
    raise KeyError("no router %r in the plan (%s)" % (label, ", ".join(r.label for r in ROUTERS)))


def client_of_source(address: str) -> str:
    """The label of the client a server sees at ``address`` (a source address; ``Client.seen``: the router's WAN address for a home with NAT44), ``unknown`` for any other. A zone id and an
    IPv4-mapped form are read through."""
    text = address.split("%", 1)[0]
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return "unknown"
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    for c in CLIENTS:
        if any(ipaddress.ip_address(seen) == parsed for seen in c.seen):
            return c.label
    return "unknown"


# ---------------------------------------------------------------------------------------------------------------------------------------------- the cases

#: The five destinations of a case, in the order they are visited: the three names of the zone, the IPv6 literal of the site and the IPv4 literal of the site.
DESTINATIONS = ("dual", "v6only", "v4only", "lit6", "lit4")


def destination_host(key: str) -> str:
    if key in NAMES:
        return NAMES[key]
    if key == "lit6":
        return "[%s]" % SITE6
    if key == "lit4":
        return SITE4
    raise KeyError(key)


def destination_url(key: str, port: int) -> str:
    return "http://%s:%d/family" % (destination_host(key), port)


ERROR = "error"


def expected(families: Sequence[int], key: str) -> str:
    """What a retail Firefox that reaches the sites over ``families`` reads for ``key``: the family the echo saw (``4`` or ``6``, a dual-stack name prefers IPv6), or ``error`` (a page of
    errors: no address of a family it has, or no route)."""
    has4, has6 = 4 in families, 6 in families
    if key == "dual":
        return "6" if has6 else "4" if has4 else ERROR
    if key == "v6only" or key == "lit6":
        return "6" if has6 else ERROR
    if key == "v4only" or key == "lit4":
        return "4" if has4 else ERROR
    raise KeyError(key)


# ---------------------------------------------------------------------------------------------------------------------------------------------- processes

def run(argv: Sequence[str], check: bool = True, timeout: float = 120.0) -> "subprocess.CompletedProcess[str]":
    """A command, its output captured. ``check``: a failure raises ``LabError`` with the command and what it said."""
    try:
        done = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as failure:
        raise LabError("cannot run %s: %s" % (" ".join(argv), failure)) from failure
    if check and done.returncode != 0:
        raise LabError("%s exited %d: %s %s" % (" ".join(argv), done.returncode, done.stdout.strip(), done.stderr.strip()))
    return done


def kill_tree(pid: int) -> None:
    """The process and everything below it, killed; nothing if it is gone already, and a process that ends while the tree is being collected is not an error: a server of the lab that exits at
    once (the case this is called for) is exactly the one that may be gone before ``children`` reads it, and the error to report is its own, not that of the race."""
    import psutil

    try:
        root = psutil.Process(pid)
        victims = root.children(recursive=True) + [root]
    except psutil.Error:
        return
    for victim in victims:
        try:
            victim.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(victims, timeout=30)


def wait_for_line(process: "subprocess.Popen[str]", wanted: str, seconds: float) -> bool:
    """True once ``process`` has printed ``wanted`` alone on a line; False when it ends or ``seconds`` pass first. A thread reads the pipe, so the wait is on the line."""
    lines: "queue.Queue[Optional[str]]" = queue.Queue()

    def pump() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line.strip())
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    end = time.monotonic() + seconds
    while True:
        try:
            line = lines.get(timeout=max(0.0, end - time.monotonic()))
        except queue.Empty:
            return False
        if line is None:
            return False
        if line == wanted:
            return True


class ServerProcess:
    """A server of the lab (DNS or echo) as a child process: started with a prefix (``ip netns exec ds-srv`` on Linux), ready when it prints ``READY``, closed with its tree."""

    def __init__(self, name: str, argv: Sequence[str], folder: Path) -> None:
        self.name, self.argv, self.folder = name, list(argv), folder
        self.process: Optional["subprocess.Popen[str]"] = None
        self._stderr = None

    def start(self, seconds: float = 60.0) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self._stderr = open(self.stderr_path, "w", encoding="utf-8")
        self.process = subprocess.Popen(self.argv, stdout=subprocess.PIPE, stderr=self._stderr, text=True)
        if not wait_for_line(self.process, READY_LINE, seconds):
            code = self._exit_code()
            self.stop()
            raise LabError(self.failure(code))

    def _exit_code(self, seconds: float = 10.0) -> Optional[int]:
        """The exit code of a server whose output ended (the process may be a moment from being reaped), None if it still runs after ``seconds`` (a bound, never a pace)."""
        assert self.process is not None
        try:
            return self.process.wait(seconds)
        except subprocess.TimeoutExpired:
            return None

    @property
    def stderr_path(self) -> Path:
        return self.folder / ("%s.stderr.txt" % self.name)

    def failure(self, code: Optional[int]) -> str:
        """What a server that did not report ``READY`` says: its exit code and the end of its stderr (read once the server is closed, so every byte it wrote is there)."""
        try:
            said = self.stderr_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError as failure:
            said = "(its stderr cannot be read: %s)" % failure
        return "the %s server did not report %s (exit %r), its stderr ends: %s" % (self.name, READY_LINE, code, said[-STDERR_TAIL:] if said else "(nothing)")

    @property
    def pid(self) -> int:
        return self.process.pid if self.process is not None else 0

    def stop(self) -> None:
        if self.process is not None:
            kill_tree(self.process.pid)
            try:
                self.process.wait(30)
            except Exception:       # the process is gone already
                pass
            self.process = None
        if self._stderr is not None:
            self._stderr.close()
            self._stderr = None


def dns_argv(namespace: str, log: Path) -> List[str]:
    argv = [sys.executable, str(DNS_SCRIPT), "serve", "--ns", namespace, "--log", str(log), "--port", str(DNS_PORT)]
    for address in DNS_BINDS:
        argv += ["--bind", address]
    return argv


def echo_argv(log: Path, ports_file: Path) -> List[str]:
    return [sys.executable, str(ECHO_SCRIPT), "serve", "--log", str(log), "--ports-file", str(ports_file)]


def held_addresses() -> List[Tuple[int, str]]:
    """``(family, address)`` of the services (``_dualstack_services.addresses_to_hold``): what the server namespace and the Windows adapter hold besides the sites and the DNS. A services module
    that cannot be read, or a core that asks an echo host it has no family for, is a lab that cannot be built (``LabError``), never a crash of the probe."""
    try:
        import _dualstack_services as services

        return services.addresses_to_hold()
    except (ImportError, AttributeError, ValueError, RuntimeError) as failure:
        raise LabError("the addresses of the services: %s: %s" % (type(failure).__name__, failure)) from failure


def echo_host_names() -> List[str]:
    """The hosts the core asks where it leaves from (``_dualstack_services.echo_hosts``), sorted; ``LabError`` when they cannot be read."""
    try:
        import _dualstack_services as services

        return sorted(services.echo_hosts()[0])
    except (ImportError, AttributeError, ValueError, RuntimeError) as failure:
        raise LabError("the echo hosts of the core: %s: %s" % (type(failure).__name__, failure)) from failure


def connectivity_host_names() -> List[str]:
    """The names of the connectivity service of Firefox (``_dualstack_services.CONNECTIVITY_HOSTS``: example.org, cloudflare-dns.com, firefox-portal-detection.com, ipv4only.arpa): the zone answers them as the
    internet does, so on Windows the name-resolution policy sends them to the lab's DNS too; ``LabError`` when they cannot be read."""
    try:
        import _dualstack_services as services

        return list(services.CONNECTIVITY_HOSTS)
    except (ImportError, AttributeError) as failure:
        raise LabError("the names of the connectivity service: %s: %s" % (type(failure).__name__, failure)) from failure


def trap_argv(namespace: str, log: Path) -> List[str]:
    """The DNS trap of the proxies' namespace: it listens on the LAN addresses of the proxies, records every query that arrives and refuses it (a leak of the system resolver), except the four names of Firefox's connectivity
    service, which it answers and marks (``trap_queries`` tells them apart)."""
    argv = [sys.executable, str(TRAP_SCRIPT), "serve", "--ns", namespace, "--log", str(log), "--port", str(DNS_PORT)]
    for address in (PROXY_LAN4, PROXY_LAN6):
        argv += ["--bind", address]
    return argv


def read_echo_port(ports_file: Path) -> int:
    """The port the echo server got, from the file it wrote before it printed ``READY``."""
    try:
        return int(json.loads(ports_file.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError) as failure:
        raise LabError("the echo server published no port in %s: %s" % (ports_file, failure)) from failure


# ---------------------------------------------------------------------------------------------------------------------------------------------- Linux

def firewall_tool() -> str:
    """The tool that makes NAT and filters: nft when it is installed, otherwise iptables (and ip6tables). Neither is an error of the lab: it cannot be built."""
    if shutil.which("nft"):
        return "nft"
    if shutil.which("iptables") and shutil.which("ip6tables"):
        return "iptables"
    raise LabError("neither nft nor iptables and ip6tables is installed: the homes' NAT44 and the UDP filter cannot be made")


class LinuxLab:
    """The namespaces, veths, routes, neighbours, NAT, filters and resolver files of the plan. Needs root and iproute2 (and nft or iptables). ``teardown`` removes everything with the
    prefix of the lab (``ns_prefix()``), whatever state a failed build left.

    THE TOPOLOGY. ``ds-srv`` holds the sites, the DNS and the addresses of the services on a dummy interface, forwards nothing, and has a link to each router and to ``ds-cli6``.
    A home is a router namespace (``ds-rt4``, ``ds-rt46``, ``ds-rt46u``) with its client behind it: the router forwards, translates IPv4 (NAT44, masquerade on its WAN) and routes the
    client's IPv6 prefix without translation; ``ds-rt46u`` also drops every forwarded UDP datagram except those to port 53 of the lab's DNS. ``ds-px`` is the namespace of the proxies:
    public WAN links to the server, forwarding OFF, a LAN to ``ds-clipx`` whose default routes lead to it, so a direct connection of that client cannot succeed. Every gateway has a PERMANENT
    neighbour entry in the namespace that uses it, so the browser sees its routes at start-up."""

    ETC = Path("/etc/netns")

    def __init__(self) -> None:
        self.forwarding: Dict[str, Dict[str, str]] = {}
        self.firewall = ""
        self.fast_reject = False
        self._links = 0
        self._neighbours: List[Tuple[str, str, str, str, str]] = []

    @staticmethod
    def ip(*args: str, ns: Optional[str] = None, check: bool = True) -> "subprocess.CompletedProcess[str]":
        return run(["ip"] + (["-n", ns] if ns else []) + list(args), check=check)

    @staticmethod
    def sysctl(ns: str, setting: str) -> None:
        run(["ip", "netns", "exec", ns, "sysctl", "-qw", setting])

    @staticmethod
    def sysctl_read(ns: str, key: str) -> str:
        return run(["ip", "netns", "exec", ns, "sysctl", "-n", key]).stdout.strip()

    @staticmethod
    def exec_prefix(ns: str) -> List[str]:
        return ["ip", "netns", "exec", ns]

    def mac(self, ns: str, device: str) -> str:
        info = json.loads(self.ip("-j", "link", "show", "dev", device, ns=ns).stdout)
        return info[0]["address"]

    def namespaces(self) -> List[str]:
        return [server_ns()] + [r.ns for r in ROUTERS] + [c.ns for c in CLIENTS]

    # ------------------------------------------------------------------------------------------------------------------------------------ building blocks

    def link(self, ns_a: str, dev_a: str, ns_b: str, dev_b: str) -> None:
        """A veth pair, one end in each namespace under its name, both up."""
        self._links += 1
        first, second = temp_link_names(self._links)
        self.ip("link", "add", first, "type", "veth", "peer", "name", second)
        for temporary, ns, device in ((first, ns_a, dev_a), (second, ns_b, dev_b)):
            self.ip("link", "set", temporary, "netns", ns)
            self.ip("link", "set", temporary, "name", device, ns=ns)
            self.sysctl(ns, "net.ipv6.conf.%s.accept_ra=0" % device)
            self.ip("link", "set", device, "up", ns=ns)

    def add_address(self, ns: str, device: str, address: str, prefix: int) -> None:
        self.ip("addr", "add", "%s/%d" % (address, prefix), "dev", device, *(["nodad"] if ":" in address else []), ns=ns)

    def default_route(self, ns: str, device: str, gateway: str) -> None:
        self.ip(*(["-6"] if ":" in gateway else []), "route", "add", "default", "via", gateway, "dev", device, ns=ns)

    def gateway_is(self, ns: str, device: str, gateway: str, peer_ns: str, peer_device: str) -> None:
        """Remember that ``ns`` reaches ``gateway`` through ``device``, whose other end is ``peer_device`` of ``peer_ns``: ``permanent_neighbours`` writes the entry once every link exists."""
        self._neighbours.append((ns, device, gateway, peer_ns, peer_device))

    def permanent_neighbours(self) -> None:
        for ns, device, gateway, peer_ns, peer_device in self._neighbours:
            self.ip(*(["-6"] if ":" in gateway else []), "neigh", "replace", gateway, "lladdr", self.mac(peer_ns, peer_device), "dev", device, "nud", "permanent", ns=ns)

    def _sysctls(self, ns: str) -> None:
        """Every setting of a new namespace the plan relies on, written EXPLICITLY at its creation: a new namespace inherits these from the namespace the runner started in (which runs Docker, and
        so forwards IPv4), and a value nobody wrote is a value the lab does not control. Forwarding is 1 in the routers of the homes and 0 in every other namespace (the server, the proxies,
        the clients); router advertisements are not accepted (the plan's addresses and routes are static); the reverse-path filter is off (the lab's paths are symmetric, and a filter in
        a router that translates would be a second, silent policy)."""
        forwards = ns in [r.ns for r in ROUTERS if r.forwards]
        for setting in ("net.ipv4.ip_forward=%d" % forwards, "net.ipv6.conf.all.forwarding=%d" % forwards,
                        "net.ipv6.conf.all.accept_ra=0", "net.ipv6.conf.default.accept_ra=0",
                        "net.ipv4.conf.all.rp_filter=0", "net.ipv4.conf.default.rp_filter=0"):
            self.sysctl(ns, setting)

    # ------------------------------------------------------------------------------------------------------------------------------------ the build

    def build(self) -> None:
        if not sys.platform.startswith("linux") or os.geteuid() != 0:
            raise LabError("the Linux lab needs root on Linux (ip netns): running as uid %s on %s" % (getattr(os, "geteuid", lambda: "?")(), sys.platform))
        if shutil.which("ip") is None:
            raise LabError("iproute2 (the ip command) is not installed")
        self.firewall = firewall_tool()
        self.teardown()
        for ns in self.namespaces():
            self.ip("netns", "add", ns)
            self.ip("link", "set", "lo", "up", ns=ns)
            self._sysctls(ns)
        self._server()
        for r in ROUTERS:
            self._router(r)
        for c in CLIENTS:
            self._client(c)
        self.permanent_neighbours()
        for r in ROUTERS:
            self._firewall(r)
        for c in CLIENTS:
            self._resolver_files(c.ns, c.nameservers)
        for r in ROUTERS:
            if not r.forwards:
                self._resolver_files(r.ns, (DNS4, DNS6))
        self.forwarding = {ns: {"ipv4": self.sysctl_read(ns, "net.ipv4.ip_forward"), "ipv6": self.sysctl_read(ns, "net.ipv6.conf.all.forwarding")} for ns in self.namespaces()}
        for ns, seen in self.forwarding.items():
            routes = ns in [r.ns for r in ROUTERS if r.forwards]
            if seen != ({"ipv4": "1", "ipv6": "1"} if routes else {"ipv4": "0", "ipv6": "0"}):
                raise LabError("%s forwards as %r: only the routers of the homes forward, every other namespace (the server, the proxies, the clients) must not" % (ns, seen))

    def _server(self) -> None:
        """The server: the sites, the DNS and the addresses of the services on a dummy interface; nothing is forwarded."""
        self.ip("link", "add", "lab0", "type", "dummy", ns=server_ns())
        self.ip("link", "set", "lab0", "up", ns=server_ns())
        for address in (SITE4, DNS4):
            self.add_address(server_ns(), "lab0", address, 32)
        for address in (SITE6, DNS6):
            self.add_address(server_ns(), "lab0", address, 128)
        for family, address in held_addresses():
            self.add_address(server_ns(), "lab0", address, 32 if family == 4 else 128)

    def _router(self, r: Router) -> None:
        """The WAN of a router: a link to the server with its public addresses, the router's default routes through the server's end."""
        device = "s-" + r.label
        self.link(server_ns(), device, r.ns, "wan0")
        for leg in (r.wan4, r.wan6):
            if leg is None:
                continue
            self.add_address(server_ns(), device, leg.gateway, leg.prefix)
            self.add_address(r.ns, "wan0", leg.client, leg.prefix)
            self.default_route(r.ns, "wan0", leg.gateway)
            self.gateway_is(r.ns, "wan0", leg.gateway, server_ns(), device)
        if r.behind is not None:
            self._uplink(r)

    def _uplink(self, r: Router) -> None:
        """The uplink of a router that hangs from a home: a link to the home's router on the extended LAN (the home router gets the gateway address, no translation), and routes back to the
        home's clients through it (the default routes stay on the WAN, so what the router itself opens leaves by its own exit)."""
        home = router(r.behind)
        self.link(home.ns, "lan1", r.ns, "up0")
        for leg in (r.up4, r.up6):
            if leg is None:
                continue
            self.add_address(home.ns, "lan1", leg.gateway, leg.prefix)
            self.add_address(r.ns, "up0", leg.client, leg.prefix)
            self.gateway_is(r.ns, "up0", leg.gateway, home.ns, "lan1")
        for c in CLIENTS:
            if c.router != r.behind:
                continue
            for leg, uplink in ((c.v4, r.up4), (c.v6, r.up6)):
                if leg is not None and uplink is not None:
                    prefix = ipaddress.ip_interface("%s/%d" % (leg.client, leg.prefix)).network
                    self.ip(*(["-6"] if ":" in leg.client else []), "route", "add", str(prefix), "via", uplink.gateway, "dev", "up0", ns=r.ns)

    def _client(self, c: Client) -> None:
        """A client: its link to its router (or to the server), its addresses and default routes; the server's route back to its IPv6 prefix through the router's WAN."""
        home = router(c.router) if c.router else None
        near_ns, near_device = (home.ns, "lan0") if home is not None else (server_ns(), "s-" + c.label)
        self.link(near_ns, near_device, c.ns, "eth0")
        for leg in (c.v4, c.v6):
            if leg is None:
                continue
            self.add_address(near_ns, near_device, leg.gateway, leg.prefix)
            self.add_address(c.ns, "eth0", leg.client, leg.prefix)
            self.default_route(c.ns, "eth0", leg.gateway)
            self.gateway_is(c.ns, "eth0", leg.gateway, near_ns, near_device)
        if home is not None and home.wan6 is not None and c.v6 is not None and home.forwards:
            prefix = ipaddress.ip_interface("%s/%d" % (c.v6.client, c.v6.prefix)).network
            self.ip("-6", "route", "add", str(prefix), "via", home.wan6.client, "dev", "s-" + home.label, ns=server_ns())
            self.gateway_is(server_ns(), "s-" + home.label, home.wan6.client, home.ns, "wan0")

    # ------------------------------------------------------------------------------------------------------------------------------------ NAT and filters

    def _tool(self, ns: str, *argv: str) -> None:
        run(["ip", "netns", "exec", ns] + list(argv))

    def _firewall(self, r: Router) -> None:
        nft = self.firewall == "nft"
        if r.nat44:
            if nft:
                self._tool(r.ns, "nft", "add", "table", "ip", "dsnat")
                self._tool(r.ns, "nft", "add", "chain", "ip", "dsnat", "post", "{ type nat hook postrouting priority 100 ; }")
                self._tool(r.ns, "nft", "add", "rule", "ip", "dsnat", "post", "oifname", "wan0", "masquerade")
            else:
                self._tool(r.ns, "iptables", "-w", "-t", "nat", "-A", "POSTROUTING", "-o", "wan0", "-j", "MASQUERADE")
        if r.drops_udp:
            # What came back for something that was let out passes; the DNS of the lab (port 53, over UDP) is let out; every other forwarded UDP datagram is dropped.
            if nft:
                self._tool(r.ns, "nft", "add", "table", "inet", "dsfilter")
                self._tool(r.ns, "nft", "add", "chain", "inet", "dsfilter", "forward", "{ type filter hook forward priority 0 ; policy accept ; }")
                for rule in (["ct", "state", "established,related", "accept"], ["ip", "daddr", DNS4, "udp", "dport", str(DNS_PORT), "accept"],
                             ["ip6", "daddr", DNS6, "udp", "dport", str(DNS_PORT), "accept"], ["meta", "l4proto", "udp", "drop"]):
                    self._tool(r.ns, "nft", "add", "rule", "inet", "dsfilter", "forward", *rule)
            else:
                for tool, dns in (("iptables", DNS4), ("ip6tables", DNS6)):
                    self._tool(r.ns, tool, "-w", "-A", "FORWARD", "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT")
                    self._tool(r.ns, tool, "-w", "-A", "FORWARD", "-p", "udp", "-d", dns, "--dport", str(DNS_PORT), "-j", "ACCEPT")
                    self._tool(r.ns, tool, "-w", "-A", "FORWARD", "-p", "udp", "-j", "DROP")
        if not r.forwards and r.behind is None and nft:
            # The proxies' namespace forwards nothing, so a direct connection of its client gets no answer; a refusal at the entrance makes the browser's error immediate instead of a timeout.
            self._tool(r.ns, "nft", "add", "table", "inet", "dsreject")
            self._tool(r.ns, "nft", "add", "chain", "inet", "dsreject", "entrance", "{ type filter hook prerouting priority -300 ; }")
            self._tool(r.ns, "nft", "add", "rule", "inet", "dsreject", "entrance", "iifname", "lan0", "fib", "daddr", "type", "unicast", "reject")
            self.fast_reject = True

    def _resolver_files(self, ns: str, nameservers: Sequence[str]) -> None:
        folder = self.ETC / ns
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "resolv.conf").write_text("".join("nameserver %s\n" % a for a in nameservers), encoding="utf-8")
        # The host's own nsswitch.conf with its hosts line replaced: the other databases (passwd, group) stay as the host has them.
        host = Path("/etc/nsswitch.conf")
        lines = host.read_text(encoding="utf-8").splitlines() if host.is_file() else []
        kept = [line for line in lines if not line.lstrip().startswith("hosts:")]
        (folder / "nsswitch.conf").write_text("\n".join(kept + ["hosts: files dns", ""]), encoding="utf-8")

    def describe(self) -> Dict[str, Any]:
        """What the network looks like from each namespace, for the record: addresses, routes, neighbours, forwarding, and the NAT and filter rules as the tool prints them."""
        out: Dict[str, Any] = {"firewall": self.firewall, "fast_reject_of_the_proxies": self.fast_reject, "forwarding": self.forwarding}
        for ns in self.namespaces():
            rules = run(["ip", "netns", "exec", ns, "nft", "list", "ruleset"] if self.firewall == "nft" else ["ip", "netns", "exec", ns, "iptables-save"], check=False).stdout
            folder = self.ETC / ns
            out[ns] = {
                "addr": run(["ip", "-n", ns, "addr", "show"], check=False).stdout,
                "route4": run(["ip", "-n", ns, "route", "show"], check=False).stdout,
                "route6": run(["ip", "-n", ns, "-6", "route", "show"], check=False).stdout,
                "neigh": run(["ip", "-n", ns, "neigh", "show"], check=False).stdout,
                "rules": rules,
                "resolv.conf": (folder / "resolv.conf").read_text(encoding="utf-8") if (folder / "resolv.conf").is_file() else "",
            }
        return out

    @classmethod
    def teardown(cls, prefix: Optional[str] = None, everything: bool = False) -> None:
        """The namespaces of the lab of ``prefix`` (this lab's when None) deleted, and the processes in them, their resolver folders and any veth end a failed build left in the root namespace;
        with ``everything``, those of a lab of any prefix. Nothing else is touched; safe to call twice."""
        owner = PREFIX_PATTERN.pattern if everything else re.escape(ns_prefix() if prefix is None else checked_prefix(prefix))
        wanted, temporary = re.compile(owner + LAB_NAME_AFTER_PREFIX), re.compile(owner + TEMP_LINK_AFTER_PREFIX)
        names = [line.split()[0] for line in run(["ip", "netns", "list"], check=False).stdout.splitlines() if line.strip()]
        for name in names:
            if wanted.fullmatch(name):
                for pid in run(["ip", "netns", "pids", name], check=False).stdout.split():
                    if pid.isdigit():
                        kill_tree(int(pid))
                run(["ip", "netns", "delete", name], check=False)
        if cls.ETC.is_dir():
            for folder in cls.ETC.iterdir():
                if wanted.fullmatch(folder.name):
                    shutil.rmtree(folder, ignore_errors=True)
        try:
            links = [item.get("ifname", "") for item in json.loads(run(["ip", "-j", "link", "show"], check=False).stdout or "[]")]
        except ValueError:
            links = []
        for link in links:
            if temporary.fullmatch(link):
                run(["ip", "link", "delete", link], check=False)


# ---------------------------------------------------------------------------------------------------------------------------------------------- Windows

ADAPTER_ALIAS = "ds-lab"
ADAPTER_DESCRIPTION = "Microsoft KM-TEST Loopback Adapter"
DEVCON_PATTERNS = (r"C:\Program Files (x86)\Windows Kits\10\Tools\*\x64\devcon.exe", r"C:\Program Files (x86)\Windows Kits\10\Tools\x64\devcon.exe")
LOOPBACK_HARDWARE_ID = "*MSLOOP"


def powershell(script: str, check: bool = True, timeout: float = 180.0) -> "subprocess.CompletedProcess[str]":
    return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "$ErrorActionPreference = 'Stop'; " + script], check=check, timeout=timeout)


def find_devcon() -> Optional[str]:
    for pattern in DEVCON_PATTERNS:
        found = sorted(glob.glob(pattern))
        if found:
            return found[-1]
    return None


#: What the Windows lab does not make, and why: configuration -> (why, what that costs). The probe and the tests of the matrix read it to say "not here" with the reason, never to skip silently.
WINDOWS_WHY_OS: Dict[str, Tuple[str, str]] = {
    "direct IPv6 only": (
        "The runner's own IPv4 stays: an address added to the runner's adapter took it off the network (ci/required-suites.json, runs 43314251547 and 43334169682), and removing its IPv4 "
        "would do the same. The software loopback takes no address, so the only adapter the lab can own is the loopback adapter, and the runner keeps its own road beside it.",
        "No Windows leg proves a client that has no IPv4 at all; the Linux leg (ds-cli6) is the only one."),
    "home with NAT44": (
        "There are no network namespaces: every connection of the lab is local, on the one adapter, so no router stands between the browser and the sites and no address is translated.",
        "The echo sees the address the browser chose, never a translated one; the NAT44 behaviour is proved on Linux only."),
    "dual-stack network that filters UDP": (
        "No namespaces and no router to drop a forwarded datagram: a local connection is never forwarded, and a host firewall rule on the one adapter would also cut the lab's own DNS.",
        "The cells that need UDP dropped are Linux only."),
    "proxies with an exit of their own, reached from a home": (
        "There is one adapter and no second network: a proxy of the lab listens on an address of that adapter and a connection it opens to a site leaves from the adapter's own address, which is "
        "also the browser's, so a connection that bypasses the proxy cannot be told from one that went through it by its source.",
        "The leak of context A past its proxy is measured on Linux only (ds-pxa and its exit)."),
    "browser with a proxy and no direct road": (
        "The browser shares the one adapter with the sites, so it has a direct road to everything the adapter holds; there is no namespace whose routes lead only to the proxies.",
        "A leak past the proxy cannot be measured by a missing road on Windows; the Linux leg (ds-clipx) measures it."),
}


def windows_addresses() -> List[Tuple[str, int]]:
    """Every address of the Windows adapter, with its prefix length: the sites and the DNS, the addresses of the services (``_dualstack_services.addresses_to_hold``), the dual-stack home's
    own addresses (its LAN legs, with their prefix) and the exit of its router (the public IPv4 address its NAT44 would show). The lab's addresses are hosts (/32, /128)."""
    out: List[Tuple[str, int]] = [(SITE4, 32), (DNS4, 32), (SITE6, 128), (DNS6, 128)]
    out += [(address, 32 if family == 4 else 128) for family, address in held_addresses()]
    home = client(DUAL_STACK)
    out += [(leg.client, leg.prefix) for leg in (home.v4, home.v6) if leg is not None]
    wan = router(home.router).wan4
    if wan is not None:
        out.append((wan.client, 32))
    return list(dict.fromkeys(out))


#: The command that lists the request queues of the kernel's HTTP service (http.sys) with their process ids and registered URLs.
NETSH_REQUEST_QUEUES = ["netsh", "http", "show", "servicestate", "view=requestq", "verbose=yes"]
#: The processes that are never stopped as a holder: 0 (idle) and 4 (System, the kernel itself: its HTTP service is what holds the registration for the process that made it).
UNSTOPPABLE_PIDS = (0, 4)
#: The runner's own agents (image names without .exe), which run the job and are never stopped as a holder.
RUNNER_AGENTS = ("Runner.Listener", "Runner.Worker", "hosted-compute-agent", "provisioner")
#: The IIS services that register ``HTTP://*:80/`` for a pool with no worker process (the request queue lists no process id: nothing but the service that made the registration holds it), in the order they are
#: stopped: the site service first, the one it depends on after it.
WEB_SERVICES = ("W3SVC", "WAS")
#: How long a service is given to reach ``Stopped`` (the limit of the wait on its state, never a fixed pause).
SERVICE_STOP_SECONDS = 60.0
#: The variable that names the folder of the report of a part (``_dualstack_matrix.REPORT_VARIABLE``): the netsh text read by ``_free_http_port`` is written there when it is set.
REPORT_DIR_VARIABLE = "DUALSTACK_REPORT_DIR"
_URL_PORT = re.compile(r"^[a-z]+://(?:\[[^\]]*\]|[^:/]*):(\d+)(?:/|$)", re.IGNORECASE)
_QUEUE_NAME = re.compile(r"request queue name:", re.IGNORECASE)
_QUEUE_NAME_VALUE = re.compile(r"request queue name:[ \t]*(.*?)(?=\s+(?:Properties|Version|State|Registered URLs|Process IDs|Number of [a-z ]+):|$)", re.IGNORECASE | re.MULTILINE)
_PROCESS_IDS = re.compile(r"process ids\s*:((?:\s+\d+(?=\s|$))*)", re.IGNORECASE)
_REGISTERED_URLS = re.compile(r"registered urls\s*:((?:\s+[a-z][a-z0-9+.-]*://\S+)*)", re.IGNORECASE)


@dataclass(frozen=True)
class RequestQueue:
    """One request queue of http.sys as ``netsh http show servicestate view=requestq`` lists it: its name, the processes attached to it, the URLs registered on it and the text of its block as netsh
    printed it."""

    name: str
    pids: Tuple[int, ...]
    urls: Tuple[str, ...]
    raw: str = field(default="", compare=False)

    def raw_lines_without_urls_off(self, port: int) -> List[str]:
        """The lines of the block as netsh printed them (stripped), without the registered URLs of another port: the format as it is, and no URL that is not the holder's."""
        out = []
        for part in self.raw.splitlines():
            part = part.strip()
            match = _URL_PORT.match(part)
            if part and (match is None or int(match.group(1)) == port):
                out.append(part)
        return out

    def urls_on(self, port: int) -> Tuple[str, ...]:
        """The registered URLs whose port is ``port`` (``HTTP://+:80/``, ``HTTP://*:80/x``, ``HTTP://host:80/``; not 8080)."""
        found = []
        for url in self.urls:
            match = _URL_PORT.match(url)
            if match is not None and int(match.group(1)) == port:
                found.append(url)
        return tuple(found)


def parse_request_queues(text: str) -> List[RequestQueue]:
    """The request queues in the text of ``netsh http show servicestate view=requestq verbose=yes``, read by their labels and not by their lines (so the text as netsh prints it, one item to a line, and
    the same text with its lines joined by spaces, as the refusal of a run printed it, read the same): each queue starts at a ``Request queue name:`` label and goes to the next one; the integers after
    ``Process IDs:`` and the ``scheme://...`` words after ``Registered URLs:`` of the block belong to it; the block is kept as netsh printed it (its blank lines dropped)."""
    begins: List[int] = []
    for match in _QUEUE_NAME.finditer(text):
        line_start = text.rfind("\n", 0, match.start()) + 1
        begins.append(line_start if not text[line_start:match.start()].strip() else match.start())
    queues: List[RequestQueue] = []
    for index, begin in enumerate(begins):
        block = text[begin:begins[index + 1] if index + 1 < len(begins) else len(text)]
        name = _QUEUE_NAME_VALUE.search(block)
        pids = [int(word) for found in _PROCESS_IDS.finditer(block) for word in found.group(1).split()]
        urls = [word for found in _REGISTERED_URLS.finditer(block) for word in found.group(1).split()]
        queues.append(RequestQueue(name.group(1).strip() if name else "", tuple(pids), tuple(urls), "\n".join(line.rstrip() for line in block.splitlines() if line.strip())))
    return queues


def queues_holding(queues: Sequence[RequestQueue], port: int) -> List[RequestQueue]:
    """The queues with a registered URL on ``port``: the registrations that make http.sys listen on the wildcard of that port, which a bind to one address of it is refused for (WinError 10013)."""
    return [queue_ for queue_ in queues if queue_.urls_on(port)]


def netsh_request_queues() -> str:
    """The text netsh prints for the request queues of http.sys (empty when netsh says nothing)."""
    return run(NETSH_REQUEST_QUEUES, check=False, timeout=60).stdout


def services_of_pid(pid: int) -> List[str]:
    """The names of the Windows services hosted by process ``pid`` (Win32_Service ProcessId): empty when it is not a service."""
    out = powershell("Get-CimInstance -ClassName Win32_Service -Filter 'ProcessId = %d' | ForEach-Object { $_.Name }" % pid, check=False).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def stop_service(name: str) -> None:
    """Stops service ``name`` (and the services that depend on it); returns when it is stopped (``Stop-Service`` waits for it)."""
    powershell("Stop-Service -Name '%s' -Force" % name)


def stop_service_and_wait(name: str, seconds: float = SERVICE_STOP_SECONDS) -> str:
    """Stops service ``name`` (the services that depend on it first) and waits for its STATE: ``WaitForStatus('Stopped', <limit>)``, never a fixed pause. Returns ``"not installed"`` for a service the
    machine does not have, ``"stopped"`` for one that is stopped (it was, or it is now); a service that is not ``Stopped`` when the limit ends (or that refused to stop) is a ``LabError`` with the state
    read last."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise LabError("the name of a service to stop is a plain name, not %r" % name)
    script = (
        "$limit = [TimeSpan]::FromSeconds(%d); $note = ''; "
        "$service = Get-Service -Name '%s' -ErrorAction SilentlyContinue; "
        "if ($null -eq $service) { 'not installed' } else { "
        "foreach ($target in (@($service.DependentServices | Where-Object { $_.Status -ne 'Stopped' }) + @($service))) { "
        "if ($target.Status -ne 'Stopped') { "
        "try { $target.Stop() } catch { $note = ' (stop of ' + $target.Name + ': ' + $_.Exception.Message + ')' }; "
        "try { $target.WaitForStatus('Stopped', $limit) } catch [System.ServiceProcess.TimeoutException] { }; "
        "$target.Refresh() } }; "
        "$service.Refresh(); [string]$service.Status + $note }" % (int(seconds), name))
    answer = powershell(script, timeout=seconds * 3 + 60).stdout.strip().splitlines()
    state = answer[-1].strip() if answer else ""
    if state == "not installed":
        return state
    if state == "Stopped":
        return "stopped"
    raise LabError("service %s is not Stopped %.0f s after it was asked to stop: the state read last is %r (tests/_dualstack_lab.py, stop_service_and_wait)" % (name, seconds, state or "nothing"))


def ancestor_pids() -> set:
    """The pid of this process and of every ancestor of it (the whole parent chain, read with psutil)."""
    import psutil

    found = {os.getpid()}
    try:
        found.update(parent.pid for parent in psutil.Process().parents())
    except psutil.Error:
        found.add(os.getppid())
    return found


def is_runner_agent(pid: int) -> bool:
    """True when the image of process ``pid`` is one of ``RUNNER_AGENTS``."""
    name = process_name(str(pid)).lower()
    return name.removesuffix(".exe") in {agent.lower() for agent in RUNNER_AGENTS}


def stop_process(pid: int) -> None:
    """Stops process ``pid`` and returns when it has ended."""
    powershell("Stop-Process -Id %d -Force; Wait-Process -Id %d -ErrorAction SilentlyContinue" % (pid, pid))


def http_port_target() -> Tuple[List[str], int]:
    """``(the addresses, the port)`` of the portal server (``_dualstack_services`` plan): the one service of the lab whose port is below 1024 and fixed, which http.sys can hold."""
    try:
        import _dualstack_services as services

        plan = services.default_plan()
        return list(plan.portal), plan.portal_port
    except (ImportError, AttributeError, ValueError, RuntimeError) as failure:
        raise LabError("the address and the port of the portal server: %s: %s" % (type(failure).__name__, failure)) from failure


def port_refusals(addresses: Sequence[str], port: int) -> List[str]:
    """``address: refusal`` for each address a TCP socket cannot be bound to at ``port`` (the sockets are closed at once); empty when the port is free on all of them."""
    out: List[str] = []
    for address in addresses:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind((address, port))
        except OSError as failure:
            out.append("%s: %s" % (address, failure))
        finally:
            sock.close()
    return out


class WindowsLab:
    """One KM-TEST loopback adapter with the lab's addresses, and a name-resolution policy rule for the zone. ``online`` (optional) is the probe's check that the runner is still on the
    network, returning ``(reachable, detail)``; ``checks`` is the record of it after each step (empty without one)."""

    def __init__(self, online: Optional[Callable[[], Tuple[bool, str]]] = None) -> None:
        self.online = online
        self.checks: List[Dict[str, Any]] = []
        self.nrpt_rule: Optional[str] = None
        self.adapter_made = False
        #: Each holder of the portal's port the lab stopped (``_free_http_port``): the record of it, in ``state()``.
        self.freed: List[str] = []
        #: Each holder the lab would not stop (a process that runs the job, a system process) and why: named in the refusal.
        self.kept: List[str] = []

    def check_online(self, after: str) -> None:
        if self.online is None:
            return
        ok, detail = self.online()
        self.checks.append({"after": after, "online": ok, "detail": detail})
        if not ok:
            raise LabError("the runner is off the network after %s (%s)" % (after, detail))

    def build(self) -> None:
        if sys.platform != "win32":
            raise LabError("the Windows lab runs on Windows")
        import ctypes

        if not ctypes.windll.shell32.IsUserAnAdmin():
            raise LabError("the Windows lab needs an administrator (devcon installs a device, the policy rule is machine-wide)")
        devcon = find_devcon()
        if devcon is None:
            raise LabError("devcon.exe not found: searched %s" % "; ".join(DEVCON_PATTERNS))
        self.check_online("start")
        inf = os.path.join(os.environ.get("windir", r"C:\Windows"), "inf", "netloop.inf")
        self.teardown()
        done = run([devcon, "install", inf, LOOPBACK_HARDWARE_ID], check=False, timeout=300)
        if done.returncode not in (0, 1):      # 1 is "installed, a reboot is wanted": the adapter works without one
            raise LabError("devcon install %s %s exited %d: %s %s" % (inf, LOOPBACK_HARDWARE_ID, done.returncode, done.stdout.strip(), done.stderr.strip()))
        self.adapter_made = True
        self._wait_for_adapter()
        self.check_online("the adapter was made")
        self._addresses()
        self.check_online("the addresses were added")
        self._free_http_port()
        self.check_online("the port of the portal server was freed")
        self._nrpt()
        self.check_online("the name-resolution rule was added")

    def _save_netsh(self, when: str, text: str) -> None:
        """The text of netsh as it was printed, ``netsh-requestq-<when>.txt`` in the folder of the report of the part (``DUALSTACK_REPORT_DIR``, uploaded with it); nothing is written when the variable is not
        set, and a folder that cannot be written is said on stderr and does not stop the build."""
        folder = os.environ.get(REPORT_DIR_VARIABLE)
        if not folder:
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            with open(Path(folder) / ("netsh-requestq-%s.txt" % when), "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
        except OSError as failure:
            print("the lab could not save the netsh text (%s) in %s: %s" % (when, folder, failure), file=sys.stderr, flush=True)

    def _free_http_port(self) -> None:
        """The port of the portal server (80) must be bindable on the lab's addresses before the services bind it. On a runner the kernel's HTTP service (http.sys) can hold a URL registration on
        port 80 for some process (IIS, a service of the image): its sockets show as the System process listening on the wildcard, and a bind to one address is refused (WinError 10013). The
        request queues with a URL on that port are read from netsh. A queue with processes attached is stopped through the service that hosts each process (the process, when it is no service); a queue
        with NO process attached (an IIS pool with no worker: ``DefaultAppPool`` on ``HTTP://*:80/``) is held by the web services themselves, and W3SVC then WAS are stopped, each waited for by its state.
        Then netsh is read again and must show no URL on the port, else the lab stops (``LabError``) with the whole text of netsh; then a bind must work. A process that runs the job (this one, any
        ancestor of it, a runner agent) or the System process is never stopped; a shared svchost is stopped through its services, because the registration belongs to the process. The text of netsh,
        before and after, is saved in the folder of the report."""
        addresses, port = http_port_target()
        own = ancestor_pids()
        before = netsh_request_queues()
        self._save_netsh("before", before)
        for queue_ in queues_holding(parse_request_queues(before), port):
            urls = ", ".join(queue_.urls_on(port))
            if not queue_.pids:
                for name in WEB_SERVICES:
                    state = stop_service_and_wait(name)
                    self.freed.append("service %s %s (request queue %s, %s, no process attached)" % (name, state, queue_.name, urls))
                continue
            for pid in queue_.pids:
                if pid in UNSTOPPABLE_PIDS or pid in own or is_runner_agent(pid):
                    why = "the System process" if pid in UNSTOPPABLE_PIDS else "an ancestor of the lab process" if pid in own else "a runner agent"
                    self.kept.append("process %d %s (request queue %s, %s) is %s and is not stopped" % (pid, process_name(str(pid)), queue_.name, urls, why))
                    continue
                services = services_of_pid(pid)
                for name in services:
                    stop_service(name)
                    self.freed.append("service %s (pid %d, request queue %s, %s)" % (name, pid, queue_.name, urls))
                if not services:
                    stop_process(pid)
                    self.freed.append("process %d (request queue %s, %s)" % (pid, queue_.name, urls))
        for line in self.freed:
            print("the lab stopped the holder of port %d: %s" % (port, line), file=sys.stderr, flush=True)
        after = netsh_request_queues()
        self._save_netsh("after", after)
        left = queues_holding(parse_request_queues(after), port)
        if left:
            raise LabError(
                "the lab was not built, no finding about ours: http.sys still has a URL registered on port %d after the holders were stopped (tests/_dualstack_lab.py, WindowsLab._free_http_port); "
                "queues left: %s; stopped before: %s; not stopped: %s; the text of `%s` read again, as netsh printed it:\n%s"
                % (port, ", ".join("%s: %s" % (q.name, ", ".join(q.urls_on(port))) for q in left), "; ".join(self.freed) or "nothing", "; ".join(self.kept) or "nothing", " ".join(NETSH_REQUEST_QUEUES), after))
        refused = port_refusals(addresses, port)
        if refused:
            raise LabError(
                "the lab was not built, no finding about ours: port %d cannot be bound on %s: %s (tests/_dualstack_lab.py, WindowsLab._free_http_port); stopped before: %s; "
                "not stopped: %s; http.sys request queues with a URL on port %d: none; sockets%s; "
                "to fix: stop the program or the service that holds port %d on the runner (netsh http show servicestate view=requestq verbose=yes names the process of each registration; "
                "the System process listening on the wildcard is http.sys itself); "
                "the rule: the lab owns port %d on its own addresses, because the portal host of the connectivity check is asked there, so the holder is stopped, never the portal moved to another port"
                % (port, ", ".join(addresses), "; ".join(refused), "; ".join(self.freed) or "nothing", "; ".join(self.kept) or "nothing", port, who_holds(port), port, port))

    def _wait_for_adapter(self, seconds: float = 120.0) -> None:
        script = ("$a = Get-NetAdapter | Where-Object { $_.InterfaceDescription -like '%s*' } | Select-Object -First 1; "
                  "if ($a) { Rename-NetAdapter -Name $a.Name -NewName '%s' -ErrorAction SilentlyContinue; "
                  "Get-NetAdapter -Name '%s' | ForEach-Object { [string]$_.Status } }" % (ADAPTER_DESCRIPTION, ADAPTER_ALIAS, ADAPTER_ALIAS))
        seen: List[str] = []

        def up() -> bool:
            seen.append(powershell(script, check=False).stdout.strip())
            return seen[-1] == "Up"

        if not wait_until(up, seconds, lambda: time.sleep(1.0)):
            raise LabError("the adapter %r did not come up in %.0f s (last: %r)" % (ADAPTER_DESCRIPTION, seconds, seen[-1] if seen else ""))

    def _addresses(self, seconds: float = 120.0) -> None:
        wanted = windows_addresses()
        lines = ["Set-NetIPInterface -InterfaceAlias '%s' -AddressFamily IPv4 -Dhcp Disabled -DadTransmits 0" % ADAPTER_ALIAS,
                 "Set-NetIPInterface -InterfaceAlias '%s' -AddressFamily IPv6 -DadTransmits 0 -RouterDiscovery Disabled" % ADAPTER_ALIAS]
        for address, prefix in wanted:
            lines.append("New-NetIPAddress -InterfaceAlias '%s' -IPAddress '%s' -PrefixLength %d | Out-Null" % (ADAPTER_ALIAS, address, prefix))
        powershell("; ".join(lines))
        state: List[str] = []

        def preferred() -> bool:
            state.append(powershell("Get-NetIPAddress -InterfaceAlias '%s' | ForEach-Object { '{0} {1}' -f $_.IPAddress, [string]$_.AddressState }" % ADAPTER_ALIAS, check=False).stdout)
            held = set()
            for row in state[-1].splitlines():
                parts = row.split()
                if len(parts) == 2 and parts[1] == "Preferred":
                    held.add(str(ipaddress.ip_address(parts[0].split("%", 1)[0])))
            return all(str(ipaddress.ip_address(a)) in held for a, _ in wanted)

        if not wait_until(preferred, seconds, lambda: time.sleep(1.0)):
            raise LabError("the addresses of the adapter were not all preferred in %.0f s (last: %s)" % (seconds, state[-1] if state else ""))

    def _nrpt(self) -> None:
        # The rule sends the names of the zone (.test), the hosts the core asks where it leaves from and the names of the connectivity service of Firefox (example.org, cloudflare-dns.com, firefox-portal-detection.com,
        # ipv4only.arpa) to the lab's DNS (IPv4 address): without a name in it the runner would ask the internet for that name. The DNS client cache is cleared so nothing answered before the rule is served after it.
        namespaces = ",".join("'%s'" % n for n in [ZONE_SUFFIX] + echo_host_names() + connectivity_host_names())
        out = powershell("(Add-DnsClientNrptRule -Namespace %s -NameServers '%s' -PassThru).Name" % (namespaces, DNS4)).stdout.strip()
        if not out:
            raise LabError("Add-DnsClientNrptRule returned no rule name")
        self.nrpt_rule = out.splitlines()[-1].strip()
        powershell("Clear-DnsClientCache")

    def diagnose(self, names: Sequence[str]) -> Dict[str, Any]:
        """Resolve-DnsName of each name (A and AAAA) as Windows answers it, and the adapter as Windows lists it. Reported, never judged."""
        out: Dict[str, Any] = {}
        for name in names:
            for kind in ("A", "AAAA"):
                done = powershell("Resolve-DnsName -Name '%s' -Type %s -DnsOnly | Select-Object Name, Type, IPAddress | ConvertTo-Json -Compress" % (name, kind), check=False)
                out["%s %s" % (name, kind)] = (done.stdout.strip() or done.stderr.strip())[:400]
        out["adapter"] = powershell("Get-NetAdapter -Name '%s' | Format-List Name, InterfaceDescription, Status, InterfaceType | Out-String" % ADAPTER_ALIAS, check=False).stdout
        out["addresses"] = powershell("Get-NetIPAddress -InterfaceAlias '%s' | Format-Table IPAddress, PrefixLength, AddressState -AutoSize | Out-String" % ADAPTER_ALIAS, check=False).stdout
        return out

    def dns_proof(self, name: str = NAMES["dual"]) -> str:
        """What this Windows says about ``name`` once the rule of ``_nrpt`` is in and the lab's DNS answers: the rule as the system lists it, then Resolve-DnsName of ``name`` for A and for AAAA. The text is printed by the
        job, never judged: a reading that fails puts its error in the text and the next one goes on. These are questions of the diagnosis, not of a run: the caller marks the log of the lab's DNS after them, and the
        cache of the DNS client is cleared again at the end, so no browser finds ``name`` in it because of them."""
        rule = self.nrpt_rule
        readings = [("NRPT rule %s" % rule, "Get-DnsClientNrptRule -Name '%s' | Format-List Name, Namespace, NameServers | Out-String" % rule if rule else "throw 'no rule was added'")]
        readings += [("%s %s" % (name, kind), "Resolve-DnsName -Name '%s' -Type %s -DnsOnly | Select-Object Name, Type, IPAddress | ConvertTo-Json -Compress" % (name, kind)) for kind in ("A", "AAAA")]
        parts: List[str] = []
        try:
            for title, script in readings:
                try:
                    done = powershell(script, check=False)
                    text = done.stdout.strip() or "(no output) " + done.stderr.strip()
                except Exception as failure:      # noqa: BLE001  a reading that cannot be made is said, never a stop
                    text = "error: %s: %s" % (type(failure).__name__, failure)
                parts.append("%s: %s" % (title, text[:600]))
        finally:
            try:
                powershell("Clear-DnsClientCache", check=False)
            except Exception as failure:      # noqa: BLE001
                parts.append("Clear-DnsClientCache: error: %s: %s" % (type(failure).__name__, failure))
        return "\n".join(parts)

    def state(self) -> Dict[str, Any]:
        return {"nrpt_rule": self.nrpt_rule, "adapter_made": self.adapter_made, "freed": list(self.freed), "kept": list(self.kept)}

    @classmethod
    def teardown(cls, nrpt_rule: Optional[str] = None) -> None:
        """The policy rule (the named one, and any rule for the zone), then the adapter, removed; safe to call twice."""
        if sys.platform != "win32":
            return
        if nrpt_rule:
            powershell("Remove-DnsClientNrptRule -Name '%s' -Force -ErrorAction SilentlyContinue" % nrpt_rule, check=False)
        powershell("Get-DnsClientNrptRule | Where-Object { $_.Namespace -contains '%s' } | ForEach-Object { Remove-DnsClientNrptRule -Name $_.Name -Force }; Clear-DnsClientCache" % ZONE_SUFFIX, check=False)
        devcon = find_devcon()
        if devcon is not None:
            run([devcon, "remove", LOOPBACK_HARDWARE_ID], check=False, timeout=300)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


class JsonLog:
    """One JSON object per line, written and flushed under a lock (the record of a server read by the probe after the server is closed)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(path, "w", encoding="utf-8")
        self._lock = threading.Lock()

    def __call__(self, record: Dict[str, object]) -> None:
        with self._lock:
            self._file.write(json.dumps(record, sort_keys=True) + "\n")
            self._file.flush()


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    """The records of a server's log (one JSON object per line); no file is no record."""
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


#: The field the DNS trap writes (true) in the record of a question of Firefox's connectivity service, which the trap answers: a question the browser asks of the system's resolver at any road, which a retail
#: Firefox behind a proxy asks of the resolver of its home too. Every other record of the trap is a leak.
TRAP_CONNECTIVITY_FIELD = "connectivity"


def trap_queries(records: Sequence[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """``(the leaks, the questions of the connectivity service)`` of the records of the DNS trap: the second are the ones it answered and marked ``TRAP_CONNECTIVITY_FIELD``."""
    service = [r for r in records if r.get(TRAP_CONNECTIVITY_FIELD) is True]
    return [r for r in records if r.get(TRAP_CONNECTIVITY_FIELD) is not True], service


def resolve_families(name: str, port: int) -> Dict[str, Any]:
    """What the system resolver gives for ``name`` as Firefox asks it (the flags of nsHostResolver: stream sockets, no canonical name, only the families the host has): the families, or the error."""
    try:
        rows = socket.getaddrinfo(name, port, socket.AF_UNSPEC, socket.SOCK_STREAM, 0, socket.AI_ADDRCONFIG)
    except OSError as failure:
        return {"families": [], "error": "%s: %s" % (type(failure).__name__, failure)}
    return {"families": sorted({6 if row[0] == socket.AF_INET6 else 4 for row in rows}), "error": None}
