"""The dual-stack network lab of the wrapper's network tests: the plan of its addresses, and the building and tearing down of the network (Linux and Windows).

One plan, here. The DNS server (``_dualstack_dns.py``), the echo server (``_dualstack_echo.py``) and the probe (``scripts/dualstack_probe.py``) read the addresses, the names, the
ports and the clients from this module and keep no copy. No address is written out as text in this repository: the plan builds its addresses from numbers (``v4``, ``v6``), as
``scripts/ci_lab_geoip.py`` does. The addresses are in the documentation ranges, so nothing of the lab is routable.

WHAT THE LAB IS. A browser reads three facts about the network before it asks for an IPv6 address (netwerk/dns/GetAddrInfo.cpp: ``SkipIPv6DNSLookup`` asks
``nsINetworkLinkService::HasNonLocalIPv6Address``):

* Linux (netwerk/system/netlink/NetlinkService.cpp, ``CalculateIDForFamily``): a default route of the family whose gateway has its MAC in the neighbour table. An address on
  ``lo`` is not enough. So every client has a veth to the server namespace, a default route per family it has, and a PERMANENT neighbour entry for each gateway (the browser sees
  the route at start-up, whatever the neighbour discovery has done by then).
* Windows (netwerk/system/win32/nsNotifyAddrListener.cpp): an adapter that is up, is not the software loopback, and has an IPv6 address that is neither link-local nor loopback. An
  address added to the runner's own adapter took the runner off the network (wrapper ci/required-suites.json, runs 43314251547 and 43334169682), and the software loopback takes no
  address, so the lab is one Microsoft KM-TEST Loopback adapter made with devcon.

THE NAMESPACES (Linux). ``ds-srv`` holds the sites and the DNS on a dummy interface and forwards nothing; ``ds-cli4`` (IPv4 only), ``ds-cli6`` (IPv6 only) and ``ds-cli46`` (both)
each have a veth to it. ``/etc/netns/<ns>/resolv.conf`` and ``nsswitch.conf`` (``hosts: files dns``) are read by ``ip netns exec``, so the resolver of the host never answers in place of the lab.

Everything here that starts a process closes it with its whole tree (``kill_tree``).
"""
from __future__ import annotations

import glob
import ipaddress
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from _waits import wait_until

HERE = Path(__file__).resolve().parent
DNS_SCRIPT = HERE / "_dualstack_dns.py"
ECHO_SCRIPT = HERE / "_dualstack_echo.py"

#: What a server prints, alone on a line, once its sockets are bound and it is listening: the probe waits for this line, never for a time.
READY_LINE = "READY"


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

SERVER_NS = "ds-srv"
NS_PREFIX = "ds-"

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


@dataclass(frozen=True)
class Leg:
    """One family of one client: its own address, its gateway (the address of the server's end of the veth) and the prefix length."""
    client: str
    gateway: str
    prefix: int


@dataclass(frozen=True)
class Client:
    label: str
    v4: Optional[Leg]
    v6: Optional[Leg]

    @property
    def ns(self) -> str:
        return NS_PREFIX + self.label

    @property
    def families(self) -> Tuple[int, ...]:
        return tuple(f for f, leg in ((4, self.v4), (6, self.v6)) if leg is not None)

    @property
    def nameservers(self) -> Tuple[str, ...]:
        """What the namespace's resolv.conf names, the lab's DNS of each family the client has (IPv4 first)."""
        return tuple(a for a, leg in ((DNS4, self.v4), (DNS6, self.v6)) if leg is not None)


#: THE table of the clients (the one place their addresses are written; a later piece changes them here).
CLIENTS: Tuple[Client, ...] = (
    Client("cli4", Leg(v4(198, 51, 100, 2), v4(198, 51, 100, 1), 30), None),
    Client("cli6", None, Leg(v6(0x2001, 0xDB8, 0x651, 6, 0, 0, 0, 2), v6(0x2001, 0xDB8, 0x651, 6, 0, 0, 0, 1), 64)),
    Client("cli46", Leg(v4(198, 51, 100, 6), v4(198, 51, 100, 5), 30), Leg(v6(0x2001, 0xDB8, 0x651, 0x46, 0, 0, 0, 2), v6(0x2001, 0xDB8, 0x651, 0x46, 0, 0, 0, 1), 64)),
)
DUAL_STACK = "cli46"
LABEL_ON_WINDOWS = "windows"


def client(label: str) -> Client:
    for c in CLIENTS:
        if c.label == label:
            return c
    raise KeyError("no client %r in the plan (%s)" % (label, ", ".join(c.label for c in CLIENTS)))


def client_of_source(address: str) -> str:
    """The label of the client whose own address is ``address`` (a source address seen by a server), ``unknown`` for any other. A zone id and an IPv4-mapped form are read through."""
    text = address.split("%", 1)[0]
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return "unknown"
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    for c in CLIENTS:
        for leg in (c.v4, c.v6):
            if leg is not None and ipaddress.ip_address(leg.client) == parsed:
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

class LabError(RuntimeError):
    """The lab could not be built, or a step of it failed: the probe could not measure."""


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
    """The process and everything below it, killed; nothing if it is gone already."""
    import psutil

    try:
        root = psutil.Process(pid)
    except psutil.Error:
        return
    victims = root.children(recursive=True) + [root]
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
        self._stderr = open(self.folder / ("%s.stderr.txt" % self.name), "w", encoding="utf-8")
        self.process = subprocess.Popen(self.argv, stdout=subprocess.PIPE, stderr=self._stderr, text=True)
        if not wait_for_line(self.process, READY_LINE, seconds):
            code = self.process.poll()
            self.stop()
            raise LabError("the %s server did not report %s (exit %r): %s" % (self.name, READY_LINE, code, (self.folder / ("%s.stderr.txt" % self.name)).read_text(encoding="utf-8")[-600:]))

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


def read_echo_port(ports_file: Path) -> int:
    """The port the echo server got, from the file it wrote before it printed ``READY``."""
    try:
        return int(json.loads(ports_file.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError) as failure:
        raise LabError("the echo server published no port in %s: %s" % (ports_file, failure)) from failure


# ---------------------------------------------------------------------------------------------------------------------------------------------- Linux

class LinuxLab:
    """The namespaces, veths, routes, neighbours and resolver files of the plan. Needs root and iproute2. ``teardown`` removes everything with the prefix ``ds-``, whatever state a failed build left."""

    ETC = Path("/etc/netns")

    def __init__(self) -> None:
        self.forwarding: Dict[str, str] = {}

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

    def build(self) -> None:
        if not sys.platform.startswith("linux") or os.geteuid() != 0:
            raise LabError("the Linux lab needs root on Linux (ip netns): running as uid %s on %s" % (getattr(os, "geteuid", lambda: "?")(), sys.platform))
        if shutil.which("ip") is None:
            raise LabError("iproute2 (the ip command) is not installed")
        self.teardown()
        namespaces = [SERVER_NS] + [c.ns for c in CLIENTS]
        for ns in namespaces:
            self.ip("netns", "add", ns)
            self.ip("link", "set", "lo", "up", ns=ns)
            self.sysctl(ns, "net.ipv6.conf.default.accept_ra=0")
        # The server: the sites and the DNS on a dummy interface; nothing is forwarded.
        self.sysctl(SERVER_NS, "net.ipv4.ip_forward=0")
        self.sysctl(SERVER_NS, "net.ipv6.conf.all.forwarding=0")
        self.ip("link", "add", "lab0", "type", "dummy", ns=SERVER_NS)
        self.ip("link", "set", "lab0", "up", ns=SERVER_NS)
        for address in (SITE4, DNS4):
            self.ip("addr", "add", address + "/32", "dev", "lab0", ns=SERVER_NS)
        for address in (SITE6, DNS6):
            self.ip("addr", "add", address + "/128", "dev", "lab0", "nodad", ns=SERVER_NS)
        for c in CLIENTS:
            self._client(c)
        self.forwarding = {"ipv4": self.sysctl_read(SERVER_NS, "net.ipv4.ip_forward"), "ipv6": self.sysctl_read(SERVER_NS, "net.ipv6.conf.all.forwarding")}
        if self.forwarding != {"ipv4": "0", "ipv6": "0"}:
            raise LabError("the server namespace forwards (%r): the lab must not route between its clients and anything else" % self.forwarding)

    def _client(self, c: Client) -> None:
        server_end, client_end = "veth-" + c.label, "eth0"
        temporary = "vc-" + c.label
        self.ip("link", "add", server_end, "type", "veth", "peer", "name", temporary)
        self.ip("link", "set", server_end, "netns", SERVER_NS)
        self.ip("link", "set", temporary, "netns", c.ns)
        self.ip("link", "set", temporary, "name", client_end, ns=c.ns)
        self.sysctl(SERVER_NS, "net.ipv6.conf.%s.accept_ra=0" % server_end)
        self.sysctl(c.ns, "net.ipv6.conf.%s.accept_ra=0" % client_end)
        for ns, device in ((SERVER_NS, server_end), (c.ns, client_end)):
            self.ip("link", "set", device, "up", ns=ns)
        server_mac = self.mac(SERVER_NS, server_end)
        for leg in (c.v4, c.v6):
            if leg is None:
                continue
            extra = ["nodad"] if ":" in leg.client else []
            self.ip("addr", "add", "%s/%d" % (leg.gateway, leg.prefix), "dev", server_end, *extra, ns=SERVER_NS)
            self.ip("addr", "add", "%s/%d" % (leg.client, leg.prefix), "dev", client_end, *extra, ns=c.ns)
            self.ip("route", "add", "default", "via", leg.gateway, "dev", client_end, ns=c.ns)
            self.ip("neigh", "replace", leg.gateway, "lladdr", server_mac, "dev", client_end, "nud", "permanent", ns=c.ns)
        self._resolver_files(c)

    def _resolver_files(self, c: Client) -> None:
        folder = self.ETC / c.ns
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "resolv.conf").write_text("".join("nameserver %s\n" % a for a in c.nameservers), encoding="utf-8")
        # The host's own nsswitch.conf with its hosts line replaced: the other databases (passwd, group) stay as the host has them.
        host = Path("/etc/nsswitch.conf")
        lines = host.read_text(encoding="utf-8").splitlines() if host.is_file() else []
        kept = [line for line in lines if not line.lstrip().startswith("hosts:")]
        (folder / "nsswitch.conf").write_text("\n".join(kept + ["hosts: files dns", ""]), encoding="utf-8")

    def describe(self) -> Dict[str, Any]:
        """What the network looks like from each client, for the record: routes, neighbours and addresses as ``ip`` prints them."""
        out: Dict[str, Any] = {"forwarding": self.forwarding}
        for c in CLIENTS:
            out[c.label] = {
                "addr": run(["ip", "-n", c.ns, "addr", "show", "dev", "eth0"], check=False).stdout,
                "route4": run(["ip", "-n", c.ns, "route", "show"], check=False).stdout,
                "route6": run(["ip", "-n", c.ns, "-6", "route", "show"], check=False).stdout,
                "neigh": run(["ip", "-n", c.ns, "neigh", "show"], check=False).stdout,
                "resolv.conf": (self.ETC / c.ns / "resolv.conf").read_text(encoding="utf-8") if (self.ETC / c.ns / "resolv.conf").is_file() else "",
            }
        return out

    @classmethod
    def teardown(cls) -> None:
        """Every namespace with the lab's prefix deleted (and the processes in it), and its resolver folder; safe to call twice."""
        names = [line.split()[0] for line in run(["ip", "netns", "list"], check=False).stdout.splitlines() if line.strip()]
        for name in names:
            if name.startswith(NS_PREFIX):
                for pid in run(["ip", "netns", "pids", name], check=False).stdout.split():
                    if pid.isdigit():
                        kill_tree(int(pid))
                run(["ip", "netns", "delete", name], check=False)
        if cls.ETC.is_dir():
            for folder in cls.ETC.glob(NS_PREFIX + "*"):
                shutil.rmtree(folder, ignore_errors=True)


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


class WindowsLab:
    """One KM-TEST loopback adapter with the lab's addresses, and a name-resolution policy rule for the zone. ``online`` (optional) is the probe's check that the runner is still on the
    network, returning ``(reachable, detail)``; ``checks`` is the record of it after each step (empty without one)."""

    def __init__(self, online: Optional[Callable[[], Tuple[bool, str]]] = None) -> None:
        self.online = online
        self.checks: List[Dict[str, Any]] = []
        self.nrpt_rule: Optional[str] = None
        self.adapter_made = False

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
        self._nrpt()
        self.check_online("the name-resolution rule was added")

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
        site = client(DUAL_STACK)
        wanted = [(SITE4, 24), (DNS4, 24), (SITE6, 64), (DNS6, 64)]
        if site.v6 is not None:
            wanted.append((site.v6.client, site.v6.prefix))
        if site.v4 is not None:
            wanted.append((site.v4.client, 24))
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
        # The rule sends the zone's names to the lab's DNS (IPv4 address); the DNS client cache is cleared so nothing answered before the rule is served after it.
        out = powershell("(Add-DnsClientNrptRule -Namespace '%s' -NameServers '%s' -PassThru).Name" % (ZONE_SUFFIX, DNS4)).stdout.strip()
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

    def state(self) -> Dict[str, Any]:
        return {"nrpt_rule": self.nrpt_rule, "adapter_made": self.adapter_made}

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


def resolve_families(name: str, port: int) -> Dict[str, Any]:
    """What the system resolver gives for ``name`` as Firefox asks it (the flags of nsHostResolver: stream sockets, no canonical name, only the families the host has): the families, or the error."""
    try:
        rows = socket.getaddrinfo(name, port, socket.AF_UNSPEC, socket.SOCK_STREAM, 0, socket.AI_ADDRCONFIG)
    except OSError as failure:
        return {"families": [], "error": "%s: %s" % (type(failure).__name__, failure)}
    return {"families": sorted({6 if row[0] == socket.AF_INET6 else 4 for row in rows}), "error": None}
