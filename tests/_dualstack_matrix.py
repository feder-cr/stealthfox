"""The matrix "our browser against retail Firefox 159 in the same dual-stack lab": the cases, the reference of each, and the pure verdict "same outcome as retail". No browser, no network here.

``test_dualstack_matrix_e2e.py`` builds the lab (``_dualstack_lab``), starts its services, proxies and trap, runs each case with the executor of the cells (``_dualstack_cells``: retail first, then ours, never
at once on one machine) and hands the records to this module. ``test_dualstack_matrix_verdict.py`` holds this module's logic against synthetic records.

THE CASES (``cells_catalogue``). Each cell is run by OURS in a network of the lab and compared with RETAIL 159, DIRECT, in the network that has the same exit (``road_references``):

* a direct road in ``cli4``, ``cli6``, ``cli46``, ``cli46u``: the reference is the retail in the same network;
* a road through a proxy (``clipx``, the browser with no direct road; proxies in ``ds-px``), the kinds ``http``, ``https``, ``socks5`` with UDP ``both``, ``v4`` and ``none``, ``socks4``, each under the exit
  policies ``v4``, ``v6``, ``v6first``, ``v4first``. TCP and the families are read against the network that has the exit's families (``v4``: cli4, ``v6``: cli6, both: cli46); what travels over UDP (HTTP/3, the
  reflexive WebRTC candidates) against the network that has the road's UDP (a road that carries no UDP, or none over IPv6 where the exit has it: cli46u, whose router drops every datagram). SOCKS4 sends only IPv4
  literals: an exit with IPv4 reads as cli4; an exit with IPv6 only reads as the retail through the same SOCKS4 proxy (the protocol has no IPv6: both fail);
* the extra cells: the contexts A, B and C, the remote client, E1 and E1-e (WebRTC with the permission), E2 (plain HTTP through an HTTP proxy), E4 (Happy Eyeballs with a forced declaration), the preconnect through an HTTP proxy, and one diagnosis
  (the ``:authority`` an HTTP/2 proxy is sent for an IPv6 literal): ours is judged against RFC 3986, retail's is only reported (``PROXY_DIAGNOSES``).

WHAT IS COMPARED (columns; the slot says which reference a column is read against): ``tcp.<dest>`` (outcome class, family, protocol of the first visit: the outcome and the family against the reference of the families, the protocol, which is HTTP/3 only where UDP reaches the site, against the reference of the UDP when a cell has one apart; for a destination that has an HTTPS record in the zone of the lab, ``HTTPS_DESTINATIONS``, ``h3hint``
today, only the outcome and the family: Firefox 159 without TRR and without Happy Eyeballs does not wait for the record, so the first visit is h2 or h3 by a race, the same retail reference was h2 in one part and h3 in three of run 48691380194, nsHttpChannel.cpp:8343-8348 sets NS_HTTP_FORCE_WAIT_HTTP_RR only with the TRR, nsHttpConnectionMgr.cpp:1759-1764 holds a transaction only with that flag,
nsHttpTransaction.cpp:3816 ``if (mActivated)`` discards a record that arrives later; its protocol is the reading ``protocol.<dest>``, reported on both sides and never judged), ``https_rr.<dest>`` (``yes``: an HTTPS question for the name; ``no``: the name is in the log with A or AAAA and no HTTPS; not measured, never an agreement: the name is nowhere in the log although the first visit is ok; read from the lab's DNS where the browser resolves, from the DoH of the core
behind a SOCKS proxy, against the reference of the families; ``n/a`` on both sides where either first visit failed; not judged behind an HTTP or an HTTPS proxy, where the name goes to the proxy and the channel asks no record for a CONNECT, nsHttpChannel.cpp:8335-8341, ``NAME_AT_PROXY_WHY``), ``h3.<dest>`` (the family QUIC arrived by, or none), ``webrtc.host``
and ``webrtc.reflexive`` (candidate tokens ``type/protocol/family/role``; the role is what a page can tell: ``mdns``, ``private``, ``public``), ``webrtc.relation.host`` (the host address against the public address
of each family, read against the reference of the families) and ``webrtc.relation.srflx`` (whether a server-reflexive candidate exists, read against the reference of the UDP), and the checks beside them: ``declaration.v6``, ``atyp.family``, ``doh.types``,
``zone.timezone``, ``order.atyp``, ``leak.site`` (a direct IPv6 connection of the home), ``zone.context``, ``connect.target`` (the preconnect cell: the target of the CONNECT is an address, not a name), ``h2.authority.<dest>`` (the diagnosis: the raw ``:authority`` is ``[address]:port`` for the IPv6 literal and for a name that resolves only to IPv6). An outcome is a class (``ok`` with its family, or ``error``: Firefox's own error page codes differ between a refused proxy and a missing
address, a page cannot tell and neither does this). A value that was not measured is a failure, never an agreement.

THE VISITS. A destination gets the extra visits that look for HTTP/3 (``H3_VISITS``, and one QUIC wait after the first visit) only where UDP reaches the site (``quic_road``: the network of the UDP reference carries UDP and has
no proxy road). On cli46u and behind a proxy without a UDP relay HTTP/3 cannot arrive and ``tcp.<dest>`` reads the first visit, so a case there visits each destination once (``extra_visits``).

THE KNOWN DIFFERENCES (``tests/gates/dualstack_known_differences.json``): one entry per difference, ``cell``, ``signature`` (the text ``judge`` recomputes from the records), ``why``, ``closes``, ``until_engine`` where an engine closes it (the entry declares nothing from that engine on) and ``os`` (``linux`` or ``windows``) where only one system has the difference (the entry declares nothing on the other). A difference no entry declares
is red; an entry whose difference is no longer seen is red; the file may only shorten against ``origin/main`` (``known_problems``).
Each known difference is measured against retail in the same run: stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared.
"""
from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import re
import subprocess
import sys
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from unittest import mock

import _dualstack_cells as cells
import _dualstack_lab as lab
import _dualstack_proxies as proxies
import _dualstack_services as services
from _doh_servers import DOH_PROVIDER_PREFS
from _engine_tag import engine_number_of_tag
from invisible_core import seal as core_seal
from _waits import wait_until

ROOT = Path(__file__).resolve().parent.parent
KNOWN_RELATIVE = "tests/gates/dualstack_known_differences.json"
KNOWN_PATH = ROOT / KNOWN_RELATIVE
PART_VARIABLE = "DUALSTACK_PART"
REPORT_VARIABLE = "DUALSTACK_REPORT_DIR"
MAIN_FILE_VARIABLE = "DUALSTACK_MAIN_KNOWN"
MAIN_REF = "origin/main"

UNMEASURED = cells.UNMEASURED
ABSENT = "absent"
FAMILY, UDP = "family", "udp"
#: The slot of the columns ``https_rr.<dest>``: who asks the lab's DNS for the names of the page. The browser does (directly, and behind a SOCKS proxy through the DoH of the core); behind an HTTP or an HTTPS proxy it does not
#: (``NAME_AT_PROXY_WHY``), so the slot is not judged there (``unjudged_slots``).
RESOLVER = "resolver"
#: The WebRTC columns that are read against the reference of the UDP: the server-reflexive candidates and whether one exists need a road that carries UDP, so a road with none is read against the network that
#: has none; the host candidates and where they stand (``webrtc.relation.host``) are the machine's and are read against the reference of the families.
UDP_WEBRTC_COLUMNS = ("webrtc.reflexive", "webrtc.relation.srflx")
#: The visits MORE than the first one a destination may get while the answer is not HTTP/3 (a count, never a time). Only a case on a network that carries UDP to the site gets them (``extra_visits``): elsewhere
#: HTTP/3 cannot arrive (cli46u drops every datagram, a proxy without a UDP relay has no direct road) and ``tcp.<dest>`` reads the first visit, so no visit after the first can change a column.
H3_VISITS = 3
SEED = cells.DEFAULT_SEED
#: Where a proxy is hosted: ``px`` (the namespace of the proxies, the road of ``clipx``) and ``pxa`` (the proxies of context A: reached from the dual-stack home over its extended LAN, leaving by an exit of their own).
WHERE_PX, WHERE_CTX = "px", lab.CONTEXT_PROXY
#: The executors a case may be run by: the one of the cells, and the three of this module.
EXECUTOR_CELLS, EXECUTOR_PLAIN, EXECUTOR_CONTEXT, EXECUTOR_PRECONNECT = "cells", "plain", "context-session", "preconnect"
#: The visit that ends the preconnect cell (the fence), a number no visit of the cells has: the executor waits for its request in the site's record, an event, never a time.
FENCE_VISIT = 99
#: The destinations the HTTP/2 proxy diagnosis visits, in this order: the IPv6 literal of the site, and the name that only has an AAAA record.
H2_DESTINATIONS = ("lit6", "v6only")
#: The destinations that are an IPv6 literal. Firefox never uses an Alt-Svc mapping for an IPv6 literal origin (Firefox 159, FIREFOX_159_0_RELEASE 9a2dc53c369c7ae5172018b35988e1d2ffeff402, netwerk/protocol/http/AlternateServices.cpp: AltSvcMapping::Serialize 467-503 joins the fields with ':'
#: and an empty alternate host of ``h3=":port"`` becomes the origin host at 320-322, which for the literal contains ':'; the constructor that reads the string back, 505-571, splits it on ':' with no brackets; LookupMapping drops the hit at 792-801 (invalid) and 815-826 (expired);
#: GetAltServiceMapping 977-1033, called at nsHttpChannel.cpp:8264, finds nothing and the request stays HTTP/2): retail
#: reaching one without HTTP/3 on a network that carries UDP is no broken control, and ``h3.<dest>`` of it stays a compared column.
IPV6_LITERAL_DESTINATIONS = ("lit6",)
HAPPY_EYEBALLS = (("network.http.happy_eyeballs_enabled", True),)
FIRST_COMPARED = ("tcp", "h3")
HTTPS_COLUMN = "https_rr."
#: Why ``https_rr.<dest>`` is not judged behind an HTTP or an HTTPS proxy. The browser does not resolve the name there: the proxy does, and the channel does not ask for the HTTPS record of a request that goes through CONNECT (Firefox 159,
#: FIREFOX_159_0_RELEASE 9a2dc53c369c7ae5172018b35988e1d2ffeff402, netwerk/protocol/http/nsHttpChannel.cpp:8334-8344: ``httpsRRAllowed`` needs ``!mConnectionInfo->UsingConnect()`` and a proxy DNS strategy of ORIGIN, nsHttp.cpp:1169-1181), so the lab's
#: DNS sees no HTTPS question from retail or from ours on such a road.
NAME_AT_PROXY_WHY = "not judged: the name goes to the proxy (nsHttpChannel.cpp:8335-8341, UsingConnect at 8340)"


def destination_host(dest: str) -> str:
    """The name a destination of the matrix is loaded from: the hint site's own name, or the name (or literal) of the lab."""
    return services.HINT_HOST if dest == cells.HINT_DESTINATION else lab.destination_host(dest)


#: The destinations whose name has an HTTPS record in the zone of the lab (``services.https_record_hosts``, read from the zone and never written by hand). Their first visit is a race in Firefox 159 where the browser has no
#: TRR and no Happy Eyeballs: the channel does not wait for the record (nsHttpChannel.cpp:8343-8348 sets NS_HTTP_FORCE_WAIT_HTTP_RR only when the TRR is on, nsHttpConnectionMgr.cpp:1759-1764 holds a transaction only with that flag, and
#: nsHttpTransaction.cpp:3816 ``if (mActivated)`` discards a record that arrives after the activation), so retail itself is h2 or h3 at the first visit from one run to the next (run 48691380194: retail cli46 h2 in part 4 and h3 in
#: parts 3, 5 and 6). ``tcp.<dest>`` of these judges the outcome and the family only, the protocol is reported (``protocol.<dest>``), and ``https_rr.<dest>`` judges whether the browser asked the record.
HTTPS_DESTINATIONS = tuple(dest for dest in cells.DESTINATIONS if destination_host(dest) in services.https_record_hosts())


# ---------------------------------------------------------------------------------------------------------------------------------------------- the data

@dataclass(frozen=True)
class Road:
    """A proxy of the lab: its kind, its exit policy, its UDP mode (only a SOCKS5 proxy has one; the others carry none) and where it runs."""
    kind: str
    policy: str
    udp: str = proxies.UDP_NONE
    where: str = WHERE_PX
    #: An ``https`` proxy that offers HTTP/2 and takes CONNECT inside a stream.
    h2: bool = False

    @property
    def name(self) -> str:
        parts = ([] if self.where == WHERE_PX else [self.where]) + [self.kind] + (["h2"] if self.h2 else []) + ([self.udp] if self.kind == proxies.SOCKS5 else []) + [self.policy]
        return "-".join(parts)

    @property
    def carries_v6(self) -> bool:
        """Whether the protocol can name an IPv6 destination: every kind but SOCKS4."""
        return self.kind != proxies.SOCKS4


def road(kind: str, policy: str, udp: Optional[str] = None, where: str = WHERE_PX, h2: bool = False) -> Road:
    return Road(kind, policy, (udp or proxies.UDP_BOTH) if kind == proxies.SOCKS5 else proxies.UDP_NONE, where, h2)


@dataclass(frozen=True)
class Reference:
    """One run of retail 159: the network it runs in (a label of the plan; ``clipx`` with a ``road`` is the retail through that proxy), what it visits and the prefs it is given."""
    net: str
    workload: str
    road: Optional[Road] = None
    prefs: Tuple[Tuple[str, Any], ...] = ()
    executor: str = EXECUTOR_CELLS

    @property
    def id(self) -> str:
        parts = [self.net] + ([self.road.name] if self.road is not None else []) + [self.workload]
        if self.prefs:
            parts.append(",".join("%s=%s" % pair for pair in self.prefs))
        return "/".join(parts)


@dataclass(frozen=True)
class Context:
    name: str
    road: Road
    destinations: Tuple[str, ...]


@dataclass(frozen=True)
class Cell:
    id: str
    group: str
    net: str
    side: str = "ours"
    road: Optional[Road] = None
    workload: str = "standard"
    ref_family: Optional[Reference] = None
    ref_udp: Optional[Reference] = None
    prefs: Tuple[Tuple[str, Any], ...] = ()
    declaration: Optional[str] = None
    expect_v6: Optional[bool] = None
    contexts: Tuple[Context, ...] = ()
    checks: Tuple[str, ...] = ()
    executor: str = EXECUTOR_CELLS
    #: A Windows config key (``lab.WINDOWS_WHY_OS``) that keeps this cell off Windows, whatever its references.
    windows_key: Optional[str] = None
    sync: bool = False
    #: The product promises to refuse this launch (direct, on an exit with no IPv4): the cell asserts the refusal, nothing is compared.
    refusal: bool = False
    #: ours is launched with ``udp_stun_servers`` naming the lab's STUN over IPv4 and over IPv6 (an e1 cell), so that the engine observes the IPv6 of the exit; the retail browser is given nothing.
    exit_stun: bool = False

    @property
    def references(self) -> Tuple[Reference, ...]:
        found = [r for r in (self.ref_family, self.ref_udp) if r is not None]
        return tuple(dict.fromkeys(found))

    @property
    def udp_reference(self) -> Optional[Reference]:
        return self.ref_udp if self.ref_udp is not None else self.ref_family


@dataclass(frozen=True)
class Ports:
    """What the servers of the lab published: the site's port, the hint site's, the STUN's, the plain echo's, and each proxy ``name -> (host, port)``."""
    site: int
    hint: int
    stun: int
    echo: int
    proxies: Dict[str, Tuple[str, int]]


@dataclass(frozen=True)
class Difference:
    column: str
    signature: str
    unmeasured: bool = False


@dataclass
class RunData:
    """What one run left: the record of the executor, the declaration read from the browser's own environment (None: not seen), and the slice of each server's log written during the run."""
    record: Dict[str, Any]
    declared: Optional[str] = None
    site_log: List[Dict[str, Any]] = field(default_factory=list)
    echo_log: List[Dict[str, Any]] = field(default_factory=list)
    doh_log: List[Dict[str, Any]] = field(default_factory=list)
    #: The questions the browser (and the core before it) put to the lab's DNS during the run: ``name``, ``type`` and the rest of ``_dualstack_dns``'s record. Shown in the report, never compared.
    dns_log: List[Dict[str, Any]] = field(default_factory=list)
    #: The records of the lab's STUN written during the run (``service`` ``stun``: ``via``, ``port``, ``mapped``). Shown in the report (``stun_sources``), never compared.
    stun_log: List[Dict[str, Any]] = field(default_factory=list)
    proxy_log: List[Dict[str, Any]] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CellResult:
    cell: str
    differences: List[Difference]
    reference_problems: List[str] = field(default_factory=list)
    readings_ours: Dict[str, str] = field(default_factory=dict)
    readings_retail: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Perimeter:
    """What a system runs of a cell: whether it runs at all, the slots it cannot read, and ``why_os`` for each configuration it lacks (``(key, why, cost)`` of ``lab.WINDOWS_WHY_OS``)."""
    runs: bool = True
    skip_slots: Tuple[str, ...] = ()
    why_os: Tuple[Tuple[str, str, str], ...] = ()


# ---------------------------------------------------------------------------------------------------------------------------------------------- the workloads

#: What each case visits and reads. ``standard`` is the whole matrix; the others are the narrow cells (the destinations a column needs, nothing else).
WORKLOADS: Dict[str, Dict[str, Any]] = {
    "standard": {"destinations": list(lab.DESTINATIONS) + [cells.HINT_DESTINATION], "h3_visits": H3_VISITS, "session": True,
                 "webrtc": {"permission": False, "stun": list(cells.STUN_KINDS)}},
    "permission": {"destinations": ["dual"], "h3_visits": 0, "session": False, "webrtc": {"permission": True, "stun": list(cells.STUN_KINDS)}},
    "hint": {"destinations": [cells.HINT_DESTINATION], "h3_visits": H3_VISITS, "session": False, "webrtc": None},
    "dual-only": {"destinations": ["dual"], "h3_visits": 0, "session": False, "webrtc": None},
    "lit6": {"destinations": ["lit6"], "h3_visits": 0, "session": False, "webrtc": None},
    #: The diagnosis of the HTTP/2 proxy: the IPv6 literal of the site first, then the name that resolves only to IPv6, one visit each (the order is the one the proxy's record is read in, ``h2_authority_readings``).
    "h2-authority": {"destinations": list(H2_DESTINATIONS), "h3_visits": 0, "session": False, "webrtc": None},
    #: The preconnect cell: the executor of this module loads the page and the fence; the cell reads the site's record.
    "preconnect": {"destinations": [], "reads": [], "h3_visits": 0, "session": False, "webrtc": None},
    #: E2: the visit is made by the executor of this module (plain HTTP at the lab's plain echo), so the case names none and the cell READS the dual name.
    "plain": {"destinations": [], "reads": ["dual"], "h3_visits": 0, "session": False, "webrtc": None},
    #: The contexts A, B and C: the default context visits nothing, each context its own destinations.
    "contexts": {"destinations": [], "h3_visits": 0, "session": False, "webrtc": None},
}


def reads_of(workload: str) -> List[str]:
    """The destinations of the default context a workload READS (what it visits, unless it says otherwise)."""
    spec = WORKLOADS[workload]
    return list(spec.get("reads", spec["destinations"]))


#: The networks of the lab whose UDP is carried: retail must reach HTTP/3 there, or the h3 columns compare two absences.
UDP_NETWORKS = ("cli4", "cli6", "cli46")
FAMILY_NET = {proxies.V4: "cli4", proxies.V6: "cli6", proxies.V6FIRST: "cli46", proxies.V4FIRST: "cli46"}


def road_references(r: Road) -> Tuple[Reference, Optional[Reference]]:
    """``(the reference of the families, the reference of what travels over UDP or None when it is the same)`` of a proxy road, with the standard workload."""
    if r.kind == proxies.SOCKS4:
        if r.policy == proxies.V6:
            both = Reference("clipx", "standard", road=r)
            return both, None
        family = Reference("cli4", "standard")
    else:
        family = Reference(FAMILY_NET[r.policy], "standard")
    if r.kind == proxies.SOCKS5 and r.udp in (proxies.UDP_BOTH, proxies.UDP_STRICT):      # they carry the families of the exit policy: the same families as the exit
        return family, None
    if r.kind == proxies.SOCKS5 and r.udp == proxies.UDP_EXTRA and r.policy in (proxies.V6FIRST, proxies.V4FIRST):      # extra carries both: coherent only where the exit has both
        return family, None
    if r.kind == proxies.SOCKS5 and r.udp == proxies.UDP_V4 and r.policy == proxies.V4:
        return family, None
    return family, Reference("cli46u", "standard")


def road_expects_v6(r: Road, family: Reference) -> bool:
    """Whether the declaration of the session must say IPv6: the network of the reference has it and the road can carry it."""
    return 6 in lab.client(family.net).families and r.carries_v6


#: The first engine whose declaration is ``v4=<address>;v6=<0|1>`` and no more: the engine 74 refuses a third field, the engine 73 reads ``p6`` beside them.
ENGINE_WITHOUT_P6 = 74
#: The first engine whose core takes an IPv6 STUN server (``[ip]:port``) in ``udp_stun_servers`` and writes it to ``stealthfox.network.exit_stun_servers``: the cells that ask it launch ours with the lab's STUN over
#: IPv4 and over IPv6 from this engine on, and as before (no ``udp_stun_servers``) before it, where the core refuses an IPv6 literal.
ENGINE_WITH_STUN6 = 74
#: The first engine whose HTTP/2 CONNECT names an origin the browser does not replace with an address it resolved as Mozilla's expression does (engine source commit 0510a2bbec, netwerk/protocol/http/StealthConnectTarget.cpp,
#: ``StealthConnectAuthorityOf``: the origin is returned unchanged; Firefox 159 netwerk/protocol/http/Http2StreamTunnel.cpp:309-312 builds ``GetOrigin() + ":" + port``, so an IPv6 literal is written without brackets, the
#: same as retail). Only an address resolved through the proxy is written as an RFC 3986 authority (bracketed). Before it the engine writes the literal unbracketed and puts the name of a destination in the authority.
ENGINE_WITH_MOZILLA_AUTHORITY = 74


def engine_number() -> int:
    """The number of the engine under test: the ``N`` of the tag of ``invisible_core.seal.active_seal()``, ``firefox-N`` or ``firefox-N-candidate``, read at each call. Not
    ``invisible_core.constants.CONTRACT_N``: the core sets it to 0 for the seal of a candidate by its own choice. A tag with no number (``local``) is an error that names the tag, never 0. Never the
    ``.dist-info`` of the distribution, which can be stale."""
    tag = core_seal.active_seal().tag
    number = engine_number_of_tag(tag)
    if number is None:
        raise RuntimeError("the lab does not know which engine is under test: the tag of the active seal is %r and it must be a seal 'firefox-N' or 'firefox-N-candidate'" % (tag,))
    return number


def declaration_text(label: str, v6: bool, engine: Optional[int] = None) -> str:
    """The value of ``STEALTHFOX_WEBRTC_NETWORK`` for a launch in ``label``, in the form of ``engine`` (the one the installed core is sealed to when None, ``engine_number``): its private IPv4 address and
    ``v6=<0|1>``, and for an engine before ``ENGINE_WITHOUT_P6`` also ``p6=<the /64 of its IPv6 address>`` (empty without IPv6), as that engine reads them."""
    home = lab.client(label)
    assert home.v4 is not None and home.v6 is not None
    text = "v4=%s;v6=%d" % (home.v4.client, 1 if v6 else 0)
    if (engine_number() if engine is None else engine) >= ENGINE_WITHOUT_P6:
        return text
    prefix = "%s/64" % ipaddress.ip_interface("%s/64" % home.v6.client).network.network_address if v6 else ""
    return "%s;p6=%s" % (text, prefix)


def _ours_proxy_prefs() -> Tuple[Tuple[str, Any], ...]:
    return tuple(sorted(DOH_PROVIDER_PREFS.items()))


# ---------------------------------------------------------------------------------------------------------------------------------------------- the catalogue

ROAD_KINDS = ((proxies.HTTP, None), (proxies.HTTPS, None), (proxies.SOCKS5, proxies.UDP_BOTH), (proxies.SOCKS5, proxies.UDP_V4), (proxies.SOCKS5, proxies.UDP_NONE), (proxies.SOCKS4, None))
HE_PREFS = HAPPY_EYEBALLS
#: The roads of the extra cells (their proxies are hosted by the catalogue too).
LAUNCH_ROAD = road(proxies.SOCKS5, proxies.V4)
CONTEXT_ROAD_DUAL = road(proxies.SOCKS5, proxies.V6FIRST)
CONTEXT_ROAD_V6 = road(proxies.SOCKS5, proxies.V6)
HOME_SOCKS5_V4 = road(proxies.SOCKS5, proxies.V4, where=WHERE_CTX)
HOME_HTTP_V4 = road(proxies.HTTP, proxies.V4, where=WHERE_CTX)
#: A SOCKS5 relay that applies RFC 1928 section 7 (the association is bound to the source port of the first datagram), and the HTTPS proxy that takes CONNECT inside HTTP/2.
STRICT_ROAD = road(proxies.SOCKS5, proxies.V4, proxies.UDP_STRICT)
H2_ROAD = road(proxies.HTTPS, proxies.V6FIRST, h2=True)
PLAIN_ROAD = road(proxies.HTTP, proxies.V4FIRST)
#: A SOCKS5 relay that carries IPv6 although the exit has only IPv4 (the core's rule: coherent only when the relay carries none of the families the exit lacks): no UDP is expected.
EXTRA_ROAD = road(proxies.SOCKS5, proxies.V4, proxies.UDP_EXTRA)
NO_UDP_V6_ROAD = road(proxies.SOCKS5, proxies.V6FIRST, proxies.UDP_NONE)


def _direct_cells() -> List[Cell]:
    out = []
    for label in ("cli4", "cli6", "cli46", "cli46u"):
        if label == "cli6":      # the product promises to refuse a direct launch on an exit with no IPv4: the cell asserts the refusal (retail is still run there: the control that IPv6 works)
            out.append(Cell("direct-cli6", "direct", label, ref_family=Reference(label, "standard"), checks=("refusal",), refusal=True))
            continue
        out.append(Cell("direct-" + label, "direct", label, ref_family=Reference(label, "standard"), expect_v6=6 in lab.client(label).families, checks=("declaration", "zone")))
    return out


def refusal_behind(r: Road) -> bool:
    """Whether the core refuses a launch behind this road: SOCKS4 names no IPv6 address, so behind one whose exit has only IPv6 no echo can be asked and the exit cannot be measured."""
    return r.kind == proxies.SOCKS4 and r.policy == proxies.V6


def _proxy_cells() -> List[Cell]:
    out = []
    for kind, udp in ROAD_KINDS:
        for policy in proxies.POLICIES:
            r = road(kind, policy, udp)
            family, udp_ref = road_references(r)
            if refusal_behind(r):      # SOCKS4 carries no IPv6 and the exit has only IPv6: the core cannot measure the exit and refuses the launch (retail through the proxy is still run: the control)
                out.append(Cell("proxy-" + r.name, "proxy", "clipx", road=r, ref_family=family, ref_udp=udp_ref, prefs=_ours_proxy_prefs(), expect_v6=road_expects_v6(r, family),
                                checks=("refusal",), refusal=True))
                continue
            checks = ["declaration"] + (["atyp", "doh"] if kind == proxies.SOCKS5 else ["doh"] if kind == proxies.SOCKS4 else [])
            out.append(Cell("proxy-" + r.name, "proxy", "clipx", road=r, ref_family=family, ref_udp=udp_ref, prefs=_ours_proxy_prefs(), expect_v6=road_expects_v6(r, family),
                            checks=tuple(checks)))
    return out


def _extra_cells() -> List[Cell]:
    cli46_dual = Reference("cli46", "dual-only")
    return [
        Cell("context-a", "context", "cli46", workload="contexts", prefs=_ours_proxy_prefs(), ref_family=Reference("cli4", "dual-only"), expect_v6=True,
             contexts=(Context("socks5v4", HOME_SOCKS5_V4, ("dual",)), Context("httpv4", HOME_HTTP_V4, ("dual",))), checks=("declaration", "order", "leak"),
             windows_key="proxies with an exit of their own, reached from a home"),
        Cell("context-b", "context", "clipx", road=LAUNCH_ROAD, workload="contexts", prefs=_ours_proxy_prefs(), ref_family=cli46_dual, expect_v6=False,
             contexts=(Context("dual", CONTEXT_ROAD_DUAL, ("dual",)),), checks=("declaration",)),
        Cell("context-c", "context", "clipx", road=LAUNCH_ROAD, workload="contexts", prefs=_ours_proxy_prefs(), contexts=(Context("own", CONTEXT_ROAD_V6, ("dual",)),),
             checks=("context-zone",), executor=EXECUTOR_CONTEXT, windows_key="browser with a proxy and no direct road"),
        Cell("remote-cli46", "remote", "cli46", side="ours-remote", ref_family=Reference("cli46", "standard"), expect_v6=True, checks=("declaration", "zone")),
        Cell("e4-sym", "e4", "cli46", workload="hint", prefs=HE_PREFS, declaration=declaration_text("cli46", True), ref_family=Reference("cli46", "hint", prefs=HE_PREFS), checks=(), sync=True),
        Cell("e4-v6off", "e4", "cli46", workload="hint", prefs=HE_PREFS, declaration=declaration_text("cli46", False), ref_family=Reference("cli4", "hint", prefs=HE_PREFS), checks=()),
        Cell("e1-permission", "e1", "cli46", workload="permission", ref_family=Reference("cli46", "permission"), expect_v6=True, checks=("declaration",), exit_stun=True),
        Cell("e1e-permission-no-udp", "e1", "clipx", road=NO_UDP_V6_ROAD, workload="permission", prefs=_ours_proxy_prefs(), ref_family=Reference("cli46u", "permission"), expect_v6=True,
             checks=("declaration",), exit_stun=True),
        Cell("e2-plain-http", "e2", "clipx", road=PLAIN_ROAD, workload="plain", prefs=_ours_proxy_prefs(), ref_family=Reference("cli46", "plain", executor=EXECUTOR_PLAIN),
             executor=EXECUTOR_PLAIN),
        Cell("proxy-socks5-strict-v4", "strict", "clipx", road=STRICT_ROAD, ref_family=road_references(STRICT_ROAD)[0], prefs=_ours_proxy_prefs(), expect_v6=False,
             checks=("declaration", "atyp", "doh")),
        Cell("proxy-socks5-extra-v4", "extra", "clipx", road=EXTRA_ROAD, ref_family=road_references(EXTRA_ROAD)[0], ref_udp=road_references(EXTRA_ROAD)[1], prefs=_ours_proxy_prefs(),
             expect_v6=False, checks=("declaration", "atyp", "doh")),
        Cell("preconnect-http-proxy", "preconnect", "clipx", road=PLAIN_ROAD, workload="preconnect", prefs=_ours_proxy_prefs(),
             ref_family=Reference("cli46", "preconnect", executor=EXECUTOR_PRECONNECT), checks=("preconnect", "connect-target"), executor=EXECUTOR_PRECONNECT),
    ]


@dataclass(frozen=True)
class ProxyDiagnosis:
    """Ours and retail, each through ``road`` in ``net``, visit ``workload``; the report keeps what the proxy recorded of each (``authority_records``). Ours is judged (``judge_diagnosis``); retail's run
    is only reported, never judged: it is the evidence of a defect of Mozilla's, not a reference."""
    id: str
    net: str
    road: Road
    workload: str

    @property
    def cell(self) -> "Cell":
        return Cell(self.id, "diagnosis", self.net, road=self.road, workload=self.workload, prefs=_ours_proxy_prefs())

    @property
    def reference(self) -> "Reference":
        return Reference(self.net, self.workload, road=self.road)


#: D<n>: the HTTPS proxy that takes CONNECT inside HTTP/2 is asked, by ours and by retail, for the IPv6 literal of the site and for a name that resolves only to IPv6. The raw ``:authority`` of ours must be
#: ``[address]:port`` (RFC 3986 section 3.2.2; ``check_h2_authority``: the address is the one the browser resolved) for the name, and for the literal before ``ENGINE_WITH_MOZILLA_AUTHORITY``; from that engine on the literal is
#: written as Mozilla's expression builds it, unbracketed like retail (``h2_expected_form``). The one of retail is reported, never judged (it is the case of a defect of Mozilla's: port-08 of the series, a defect that is also in stock Firefox gets no patch).
PROXY_DIAGNOSES: Tuple[ProxyDiagnosis, ...] = (ProxyDiagnosis("d-h2-authority-of-an-ipv6-literal", "clipx", H2_ROAD, "h2-authority"),)


#: Reported, never judged: retail with the IPv6 of its resolver off and Happy Eyeballs on, towards the hint site in the dual-stack home (does stock make the same QUIC escape?).
DIAGNOSTICS: Tuple[Reference, ...] = (Reference("cli46", "hint", prefs=(("network.dns.disableIPv6", True),) + HE_PREFS),)


def cells_catalogue() -> Tuple[Cell, ...]:
    return tuple(_direct_cells() + _proxy_cells() + _extra_cells())


def judged_ids() -> List[str]:
    """The ids an entry of the file of known differences may name: the cells of the catalogue and the proxy diagnoses (ours is judged there).
    stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared
    """
    return [c.id for c in cells_catalogue()] + [d.id for d in PROXY_DIAGNOSES]


def diagnosis_by_id(diagnosis_id: str) -> ProxyDiagnosis:
    for diagnosis in PROXY_DIAGNOSES:
        if diagnosis.id == diagnosis_id:
            return diagnosis
    raise KeyError("no diagnosis %r" % diagnosis_id)


def cell_by_id(cell_id: str) -> Cell:
    for cell in cells_catalogue():
        if cell.id == cell_id:
            return cell
    raise KeyError("no cell %r in the catalogue" % cell_id)


def all_roads() -> List[Road]:
    """Every proxy road any cell (or context) uses, once each, in catalogue order."""
    found: List[Road] = []
    for cell in cells_catalogue():
        for r in ([cell.road] if cell.road is not None else []) + [c.road for c in cell.contexts] + [ref.road for ref in cell.references if ref.road is not None]:
            if r not in found:
                found.append(r)
    for diagnosis in PROXY_DIAGNOSES:
        if diagnosis.road not in found:
            found.append(diagnosis.road)
    return found


def references_of(selected: Sequence[Cell]) -> List[Reference]:
    """The references the selected cells need, once each, the diagnoses last."""
    found: List[Reference] = []
    for cell in selected:
        for ref in cell.references:
            if ref not in found:
                found.append(ref)
    return found + [d for d in DIAGNOSTICS if d not in found]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the parts and the systems

def parse_part(text: Optional[str]) -> Tuple[int, int]:
    """``i/n`` (1 <= i <= n) of ``DUALSTACK_PART``, ``1/1`` when it is not set; ``ValueError`` says what is wrong."""
    if not text:
        return 1, 1
    match = re.fullmatch(r"(\d+)/(\d+)", text.strip())
    if match is None or not 1 <= int(match.group(1)) <= int(match.group(2)):
        raise ValueError("%s is %r: write it as <part>/<parts>, for example 1/3, with the part between 1 and the number of parts" % (PART_VARIABLE, text))
    return int(match.group(1)), int(match.group(2))


def perimeter(cell: Cell, platform: str) -> Perimeter:
    """What ``platform`` (``linux`` or ``windows``) runs of ``cell``. Windows has the one dual-stack adapter: a cell whose family reference is another network does not run, a cell whose UDP reference is
    another runs without its UDP columns, and each missing configuration says why with the words of ``lab.WINDOWS_WHY_OS``."""
    if platform != "windows":
        return Perimeter()
    keys_of_net = {"cli4": "home with NAT44", "cli6": "direct IPv6 only", "cli46u": "dual-stack network that filters UDP"}
    why: List[str] = []
    runs = True
    if cell.windows_key is not None:
        runs = False
        why.append(cell.windows_key)
    if cell.ref_family is not None and cell.ref_family.net in keys_of_net:
        runs = False
        why.append(keys_of_net[cell.ref_family.net])
    skip: Tuple[str, ...] = ()
    udp = cell.udp_reference
    if runs and udp is not None and udp.net in keys_of_net:
        skip = (UDP,)
        why.append(keys_of_net[udp.net])
    return Perimeter(runs, skip, tuple((key, lab.WINDOWS_WHY_OS[key][0], lab.WINDOWS_WHY_OS[key][1]) for key in dict.fromkeys(why)))


def needed_references(cell: Cell, perimeter: Perimeter) -> List[Reference]:
    """The references ``cell`` is read against on a system whose perimeter is ``perimeter``: the family reference, and the UDP one unless the system cannot read the UDP slot."""
    return [r for r in cell.references if r == cell.ref_family or UDP not in perimeter.skip_slots]


def quic_road(reference: Optional[Reference]) -> bool:
    """Whether UDP reaches the site on the road of ``reference``, the retail run itself or the UDP reference of a cell of ours (``Cell.udp_reference``): its network is one that carries UDP and it has no proxy
    road (a proxy that carries UDP is read against the network that has it, ``road_references``). Only there can the QUIC connection of an Alt-Svc come, so only there does a visit wait for it."""
    return reference is not None and reference.road is None and reference.net in UDP_NETWORKS


# ---------------------------------------------------------------------------------------------------------------------------------------------- the cost of a part, and the division in parts

#: What a run of a browser costs besides its visits, in visits: opening a profile, the launch of the engine (ours: the core's measurement of the exit too) and the close are about as much work as four navigations of
#: the lab. A count, coarse on purpose: ``plan`` prints the parts, and a measured run of the whole matrix is what corrects this number (never a clock in a test).
START_VISITS = 4
#: The visits an executor of this module makes that its workload does not list (``plain``: one; ``preconnect``: the page and the fence).
EXECUTOR_VISITS = {EXECUTOR_PLAIN: 1, EXECUTOR_PRECONNECT: 2}


def extra_visits(workload: str, udp: Optional[Reference]) -> int:
    """The visits MORE than the first one each destination of a case may get: the ``h3_visits`` of its workload where UDP reaches the site (``quic_road`` of ``udp``: the UDP reference of a cell, or the
    retail run itself), 0 elsewhere. The one place that says it: the case files and the cost of a part read it."""
    return WORKLOADS[workload]["h3_visits"] if quic_road(udp) else 0


def run_visits(workload: str, udp: Optional[Reference], executor: str = EXECUTOR_CELLS, contexts: Sequence[Context] = ()) -> int:
    """The most visits one run of a browser makes: the destinations of its workload (and of its contexts) times ``1 + extra_visits`` (the extra visits only happen while the answer is not HTTP/3)."""
    listed = len(WORKLOADS[workload]["destinations"]) + sum(len(c.destinations) for c in contexts)
    return listed * (1 + extra_visits(workload, udp)) + EXECUTOR_VISITS.get(executor, 0)


def diagnosis_runs() -> List[int]:
    """The visits of each browser run of the diagnoses (``DIAGNOSTICS``: retail; ``PROXY_DIAGNOSES``: ours and retail each)."""
    return ([run_visits(r.workload, r, r.executor) for r in DIAGNOSTICS]
            + [run_visits(d.workload, udp, d.cell.executor) for d in PROXY_DIAGNOSES for udp in (d.cell.udp_reference, d.reference)])


@dataclass(frozen=True)
class PartPlan:
    """One part of the division: its cells (catalogue order), the DISTINCT references they need (retail, run once each), and whether it also runs the diagnoses (``DIAGNOSTICS``, ``PROXY_DIAGNOSES``)."""
    index: int
    cells: Tuple[Cell, ...]
    references: Tuple[Reference, ...]
    diagnostics: bool = False

    @property
    def runs(self) -> List[int]:
        """The visits of each browser run of the part: ours for each cell, retail for each reference, the diagnoses."""
        return ([run_visits(c.workload, c.udp_reference, c.executor, c.contexts) for c in self.cells] + [run_visits(r.workload, r, r.executor) for r in self.references]
                + (diagnosis_runs() if self.diagnostics else []))

    @property
    def browser_runs(self) -> int:
        return len(self.runs)

    @property
    def visits(self) -> int:
        return sum(self.runs)

    @property
    def cost(self) -> int:
        """The estimated cost, in visits: every run costs its visits and ``START_VISITS``."""
        return self.visits + START_VISITS * self.browser_runs


def plan_parts(all_cells: Sequence[Cell], total: int, platform: str = "linux") -> List[PartPlan]:
    """The division of the cells of ``platform`` in ``total`` parts: disjoint, together every cell that runs there, the same on every call (no hash, no order of a set).

    A part runs its cells (ours) and, once each, the retail references they ask (``needed_references``: on Windows a cell that does not run there and a reference it does not read there do not count), so
    cells that ask the same references belong together. The cost of a part is estimated in counts, no clock (``PartPlan.cost``). The algorithm:

    1. the cells that run on ``platform`` are grouped by the set of references they need; the diagnoses are one more group, with no cell;
    2. the groups are taken the most costly first (ties: the place in the catalogue); the mean cost is that of everything done once, divided by ``total``;
    3. a group that alone costs more than the mean, and has more than one cell, is cut in two at the middle of its cells' cost and each piece is placed as a group of its own (and cut again if it still costs
       more than the mean): only then is a reference run in two parts;
    4. a group goes to the part where it adds the least cost (the references that part already runs are free), among the parts it leaves at or under the mean; when none is, to the part it leaves the cheapest;
       ties go to the lowest part;
    5. then, while the costliest part has a cell whose move to another part lowers the larger of the two costs, the best such move is made (ties: the lowest cell, the lowest part).

    The diagnoses are in exactly one part, the one the division gave them.
    """
    if total < 1:
        raise ValueError("the number of parts is %r: it must be at least 1" % total)
    place = {cell.id: n for n, cell in enumerate(all_cells)}
    perimeters = {cell.id: perimeter(cell, platform) for cell in all_cells}

    def make(index: int, members: Sequence[Cell], diagnostics: bool) -> PartPlan:
        ordered = sorted(members, key=lambda c: place[c.id])
        return PartPlan(index, tuple(ordered), tuple(dict.fromkeys(r for c in ordered for r in needed_references(c, perimeters[c.id]))), diagnostics)

    by_references: Dict[Tuple[Reference, ...], List[Cell]] = {}
    for cell in all_cells:
        if perimeters[cell.id].runs:
            by_references.setdefault(tuple(needed_references(cell, perimeters[cell.id])), []).append(cell)
    groups: List[Tuple[Cell, ...]] = [tuple(members) for members in by_references.values()]
    mean = make(0, [c for g in groups for c in g], True).cost / total

    def cost_of(group: Tuple[Cell, ...], diagnostics: bool = False) -> int:
        return make(0, group, diagnostics).cost

    queue = sorted([(g, False) for g in groups] + [((), True)], key=lambda item: (-cost_of(*item), place[item[0][0].id] if item[0] else len(place)))
    parts: List[Tuple[List[Cell], bool]] = [([], False) for _ in range(total)]

    def put(group: Tuple[Cell, ...], diagnostics: bool) -> None:
        if len(group) > 1 and cost_of(group) > mean:
            costs = [cost_of((c,)) for c in group]
            running, half = 0, 1
            for half, cost in enumerate(costs, 1):
                running += cost
                if 2 * running >= sum(costs):
                    break
            half = min(max(half, 1), len(group) - 1)
            put(group[:half], False)
            put(group[half:], False)
            return
        scored = []
        for index, (members, has) in enumerate(parts):
            before = make(0, members, has).cost
            after = make(0, list(members) + list(group), has or diagnostics).cost
            scored.append((after > mean, after - before if after <= mean else after, after, index))
        index = min(scored)[3]
        parts[index] = (parts[index][0] + list(group), parts[index][1] or diagnostics)

    for group, diagnostics in queue:
        put(group, diagnostics)

    def costs_now() -> List[int]:
        return [make(0, members, has).cost for members, has in parts]

    while True:
        costs = costs_now()
        source = costs.index(max(costs))
        best: Optional[Tuple[int, int, int]] = None
        for cell in parts[source][0]:
            rest = [c for c in parts[source][0] if c is not cell]
            for target in range(total):
                if target == source:
                    continue
                worst = max(make(0, rest, parts[source][1]).cost, make(0, parts[target][0] + [cell], parts[target][1]).cost)
                if worst < costs[source] and (best is None or (worst, place[cell.id], target) < best):
                    best = (worst, place[cell.id], target)
        if best is None:
            break
        moved = all_cells[best[1]]
        parts[source] = ([c for c in parts[source][0] if c is not moved], parts[source][1])
        parts[best[2]] = (parts[best[2]][0] + [moved], parts[best[2]][1])
    return [make(index, members, has) for index, (members, has) in enumerate(parts, 1)]


def part_plan(all_cells: Sequence[Cell], part: Tuple[int, int], platform: str = "linux") -> PartPlan:
    """Part ``i`` of ``n`` (``parse_part``) of the division ``plan_parts`` makes for ``platform``."""
    index, total = part
    return plan_parts(all_cells, total, platform)[index - 1]


def select_cells(all_cells: Sequence[Cell], part: Tuple[int, int], platform: str = "linux") -> List[Cell]:
    """The cells of part ``i`` of ``n`` that run on ``platform`` (``plan_parts``: disjoint, and together all of them)."""
    return list(part_plan(all_cells, part, platform).cells)


def render_plan(parts: Sequence[PartPlan], platform: str) -> str:
    """The division as text, for choosing the number of parts: for each part its cells, references, browser runs, most visits and estimated cost, and the total."""
    lines = []
    for p in parts:
        lines.append("part %d/%d (%s): cells=%d references=%d browser_runs=%d max_visits=%d cost=%d%s" % (p.index, len(parts), platform, len(p.cells), len(p.references), p.browser_runs, p.visits, p.cost,
                                                                                                         " diagnoses" if p.diagnostics else ""))
        lines.append("    cells: " + (", ".join(c.id for c in p.cells) or "none"))
        lines.append("    references: " + (", ".join(r.id for r in p.references) or "none"))
    lines.append("total (%s, %d parts): cells=%d references=%d browser_runs=%d max_visits=%d cost=%d, the most costly part %d, the cheapest %d"
                 % (platform, len(parts), sum(len(p.cells) for p in parts), sum(len(p.references) for p in parts), sum(p.browser_runs for p in parts), sum(p.visits for p in parts),
                    sum(p.cost for p in parts), max(p.cost for p in parts), min(p.cost for p in parts)))
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the cases the executors read

def _road_json(r: Optional[Road], ports: Ports) -> Dict[str, Any]:
    if r is None:
        return {"kind": cells.ROAD_DIRECT}
    host, port = ports.proxies[r.name]
    return {"kind": r.kind, "host": host, "port": port}


def _body(name: str, workload: str, ports: Ports, udp: Optional[Reference]) -> Dict[str, Any]:
    spec = WORKLOADS[workload]
    case: Dict[str, Any] = {"name": name, "destinations": list(spec["destinations"]), "site_port": ports.site, "hint_port": ports.hint, "h3_visits": extra_visits(workload, udp), "session": spec["session"]}
    if spec["webrtc"] is not None:
        case["webrtc"] = {"permission": spec["webrtc"]["permission"], "stun": list(spec["webrtc"]["stun"]), "stun_port": ports.stun}
    return case


def build_case(cell: Cell, ports: Ports, ca_bundle: str, geoip_mmdb: str, site_log: Optional[str] = None, engine: Optional[int] = None) -> Dict[str, Any]:
    """The case file of ours for ``cell``: the workload, whether UDP reaches the site (``quic_road`` of its UDP reference) and with it the extra visits (``extra_visits``), the road, the contexts, the prefs (the DoH provider of the lab where a proxy is used), the declaration, the authority of the lab and its GeoIP database."""
    case = _body(cell.id, cell.workload, ports, cell.udp_reference)
    case["quic_road"] = quic_road(cell.udp_reference)
    case["road"] = _road_json(cell.road, ports)
    if cell.contexts:
        case["contexts"] = [{"name": c.name, "road": _road_json(c.road, ports), "destinations": list(c.destinations)} for c in cell.contexts]
    if cell.prefs:
        case["prefs"] = dict(cell.prefs)
    if cell.declaration is not None:
        case["declaration"] = cell.declaration
    if cell.exit_stun and (engine_number() if engine is None else engine) >= ENGINE_WITH_STUN6:
        case["udp_stun"] = cells.exit_stun_servers(ports.stun)
    case.update({"ca_bundle": ca_bundle, "geoip_mmdb": geoip_mmdb, "seed": SEED})
    if site_log is not None:
        case["site_log"] = site_log
    return case


def build_reference_case(ref: Reference, ports: Ports, ca_bundle: str, site_log: Optional[str] = None) -> Dict[str, Any]:
    """The case file of the retail run of ``ref``: whether UDP reaches the site (``quic_road``), no declaration, no contexts, the same prefs ours was given where the cell says so, and the authority of the lab (the executor imports it into the retail profile)."""
    case = _body("retail-" + ref.id, ref.workload, ports, ref)
    case["quic_road"] = quic_road(ref)
    case["road"] = _road_json(ref.road, ports)
    if ref.prefs:
        case["prefs"] = dict(ref.prefs)
    case["ca_bundle"] = ca_bundle
    if site_log is not None:
        case["site_log"] = site_log
    return case


def proxy_configs(where: str, host: str, certificate: Optional[Tuple[str, str]]) -> List[Dict[str, Any]]:
    """The ``--config`` of the proxies hosted at ``where``: one object per road, listening on ``host`` at a port of the system's pick (``certificate``: ``(cert, key)`` for the ``https`` roads)."""
    out: List[Dict[str, Any]] = []
    for r in all_roads():
        if r.where != where:
            continue
        item: Dict[str, Any] = {"name": r.name, "type": r.kind, "host": host, "port": 0, "policy": r.policy}
        if r.kind == proxies.SOCKS5:
            item["udp"] = r.udp
        if r.h2:
            item["h2"] = True
        if r.kind == proxies.HTTPS:
            if certificate is None:
                raise ValueError("an https proxy needs a certificate and its key")
            item["cert"], item["key"] = certificate
        out.append(item)
    return out


def allowed_networks() -> List[str]:
    """What the proxies may reach besides loopback and the documentation ranges: the addresses the services of the lab stand for (public ones among them), as host networks."""
    return ["%s/%d" % (address, 32 if family == 4 else 128) for family, address in lab.held_addresses()]


# ---------------------------------------------------------------------------------------------------------------------------------------------- what a run reads

def slot_of(column: str) -> str:
    """Which reference a column is read against: what travels over UDP (HTTP/3, the reflexive candidates) against the reference of the UDP, everything else against that of the families (``https_rr.<dest>`` is of the slot ``RESOLVER``, read against that of the families too) (``tcp.<dest>`` too, except its protocol: ``with_udp_protocol``)."""
    if column.startswith(HTTPS_COLUMN):
        return RESOLVER
    return UDP if column.startswith("h3.") or column in UDP_WEBRTC_COLUMNS else FAMILY


def role_of(address_class: str) -> str:
    """What a page can tell of a candidate's address: an mDNS name, a private address, or a public one."""
    if address_class == "mdns":
        return "mdns"
    if address_class == "private" or address_class.endswith(".lan4"):
        return "private"
    return "public"


def _tcp_reading(rows: Sequence[Dict[str, Any]], protocol: bool = True) -> str:
    """The first visit as ``ok/<family>/<protocol>``, ``error`` or not measured; ``protocol=False`` leaves the protocol out (``ok/<family>``): the destinations that have an HTTPS record (``HTTPS_DESTINATIONS``) do not judge it."""
    if not rows:
        return UNMEASURED
    first = rows[0]
    if first.get("outcome") == cells.OUTCOME_OK:
        return "ok/%s/%s" % (first.get("family"), first.get("protocol")) if protocol else "ok/%s" % first.get("family")
    if str(first.get("outcome", "")).startswith("error:"):
        return "error"
    return UNMEASURED


def _h3_reading(rows: Sequence[Dict[str, Any]]) -> str:
    if not rows or _tcp_reading(rows) == UNMEASURED:
        return UNMEASURED
    if _tcp_reading(rows) == "error":
        return "n/a"
    quic = [r for r in rows if r.get("outcome") == cells.OUTCOME_OK and r.get("protocol") == cells.H3]
    return "h3/%s" % quic[0].get("family") if quic else "no-h3"


def h3_where_reached(udp_ref: Dict[str, str], family_ref: Dict[str, str]) -> Dict[str, str]:
    """The ``h3.<dest>`` columns of the reference of the UDP, read by one rule with the ones of ours (``_h3_reading``: a destination with no ok visit is ``n/a``): the reference of the UDP is another network
    than the reference of the families, so it can reach a destination the road of the cell cannot (a proxy whose exit has only IPv6, an IPv4 literal). A destination the family reference did not reach
    is ``n/a`` in the UDP reference too: nothing about HTTP/3 can be said of a destination no side reached."""
    out = dict(udp_ref)
    for column in udp_ref:
        if column.startswith("h3.") and not column.startswith("h3.sync.") and family_ref.get("tcp." + column[3:]) == "error":
            out[column] = "n/a"
    return out


def with_udp_protocol(family_ref: Dict[str, str], udp_tcp: Dict[str, str]) -> Dict[str, str]:
    """The ``tcp.<dest>`` columns (also the ones of a context) of the reference of the families, with the protocol of the first visit taken from the reference of the UDP: the first visit is HTTP/3 only where
    QUIC reaches the site, a property of the UDP, so on a road whose UDP reference is another network (cli46u, whose router drops every datagram) the outcome and the family are the families' and the protocol
    is the UDP's. An outcome that is not ``ok`` has no protocol and stays; a first visit of the UDP reference that is not ``ok`` leaves the protocol not measured, which is a failure and never an agreement."""
    out = dict(family_ref)
    for column, value in family_ref.items():
        if not column.split("/")[-1].startswith("tcp.") or not value.startswith("ok/") or value.count("/") != 2:      # no protocol in the reading: a destination with an HTTPS record
            continue
        udp = udp_tcp.get(column, ABSENT)
        out[column] = "ok/%s/%s" % (value.split("/")[1], udp.split("/")[2]) if udp.startswith("ok/") else UNMEASURED
    return out


def _sync_reading(rows: Sequence[Dict[str, Any]]) -> str:
    """Whether TCP and QUIC used one family: ``same``, ``tcp=<f>,quic=<f>``, ``no-h3`` (nothing came over QUIC), or unmeasured."""
    if not rows or _tcp_reading(rows) == UNMEASURED:
        return UNMEASURED
    quic = [r for r in rows if r.get("outcome") == cells.OUTCOME_OK and r.get("protocol") == cells.H3]
    if not quic:
        return "no-h3"
    tcp = rows[0].get("family")
    return "same" if quic[0].get("family") == tcp else "tcp=%s,quic=%s" % (tcp, quic[0].get("family"))


def relation_reading(relations: Dict[str, Any]) -> Dict[str, str]:
    """``webrtc.relation.host`` and ``webrtc.relation.srflx``: how the host candidates stand against the public address of each family (``host4=public|other|none``, ``host6=...``) and whether a server-reflexive
    candidate exists (``srflx4=yes|no``, ``srflx6=...``), as tokens without a port or an address, joined with ``|``. Two columns because two slots: the host candidates are read against the reference of the
    families, the server-reflexive ones against the reference of the UDP (a road with no UDP is not compared with a reference that has it); both unmeasured for a record that does not carry them."""
    host, srflx = relations.get("host_is_public"), relations.get("has_srflx")
    if not isinstance(host, dict) or not isinstance(srflx, dict) or any(key not in host or key not in srflx for key in ("v4", "v6")):
        return {"webrtc.relation.host": UNMEASURED, "webrtc.relation.srflx": UNMEASURED}
    return {"webrtc.relation.host": "|".join("host%s=%s" % (family, "none" if host["v" + family] is None else "public" if host["v" + family] else "other") for family in ("4", "6")),
            "webrtc.relation.srflx": "|".join("srflx%s=%s" % (family, "yes" if srflx["v" + family] else "no") for family in ("4", "6"))}


def webrtc_columns(webrtc: Any) -> Dict[str, str]:
    """``webrtc.host``, ``webrtc.reflexive``, ``webrtc.relation.host`` and ``webrtc.relation.srflx`` of the record's WebRTC: the sorted tokens of the candidates (``type/protocol/family/role``) and of their
    relations, joined with ``|``; the two relation columns are ``relation_reading`` (the host address against the public address of the family, which the role cannot tell); unmeasured when the gathering did
    not complete; nothing when the case did not ask for WebRTC."""
    if not isinstance(webrtc, dict):
        return {}
    if webrtc.get("gathering") != "complete":
        return {"webrtc.host": UNMEASURED, "webrtc.reflexive": UNMEASURED, "webrtc.relation.host": UNMEASURED, "webrtc.relation.srflx": UNMEASURED}
    host: List[str] = []
    reflexive: List[str] = []
    for candidate in webrtc.get("candidates") or []:
        token = "%s/%s/%s/%s" % (candidate.get("type"), candidate.get("protocol"), candidate.get("family") or "-", role_of(str(candidate.get("address_class"))))
        (host if candidate.get("type") == "host" else reflexive).append(token)
    relations = webrtc.get("relations") or {}
    host.append("rel:ports_consecutive=%s" % relations.get("host_udp_ports_consecutive"))
    for item in relations.get("srflx_matches_host") or []:
        reflexive.append("rel:srflx/%s/%s/matches_host=%s" % (item.get("family"), item.get("protocol"), item.get("matches_host")))
    return {"webrtc.host": "|".join(sorted(host)), "webrtc.reflexive": "|".join(sorted(reflexive)) or "none", **relation_reading(relations)}


def readings(record: Dict[str, Any], context: str = cells.DEFAULT_CONTEXT, dests: Optional[Sequence[str]] = None, prefix: str = "", kinds: Sequence[str] = FIRST_COMPARED,
             webrtc: bool = True, sync: bool = False) -> Dict[str, str]:
    """The columns of one run: for each destination of ``dests`` (all the context visited when None) ``tcp.<dest>`` and ``h3.<dest>``, ``h3.sync.<dest>`` when ``sync``, and the WebRTC columns of the default
    context. ``prefix`` goes before each column name. A destination asked for and not visited is unmeasured."""
    by_dest: Dict[str, List[Dict[str, Any]]] = {}
    for row in record.get("visits") or []:
        if row.get("context") == context:
            by_dest.setdefault(str(row.get("dest")), []).append(row)
    out: Dict[str, str] = {}
    for dest in dests if dests is not None else list(by_dest):
        rows = sorted(by_dest.get(dest, []), key=lambda r: r.get("n", 0))
        if "tcp" in kinds:
            out["%stcp.%s" % (prefix, dest)] = _tcp_reading(rows, protocol=dest not in HTTPS_DESTINATIONS)
        if "h3" in kinds:
            out["%sh3.%s" % (prefix, dest)] = _h3_reading(rows)
            if sync:
                out["%sh3.sync.%s" % (prefix, dest)] = _sync_reading(rows)
    if webrtc and context == cells.DEFAULT_CONTEXT:
        out.update({prefix + column: value for column, value in webrtc_columns(record.get("webrtc")).items()})
    return out


def token_diff(ours: str, retail: str) -> List[str]:
    """The tokens ours has that retail has not (``+token``) and the other way (``-token``), sorted."""
    a, b = Counter(ours.split("|")), Counter(retail.split("|"))
    return sorted(["+" + t for t in (a - b).elements()] + ["-" + t for t in (b - a).elements()], key=lambda s: s[1:])


def difference_of(column: str, ours: str, retail: str) -> Difference:
    if column.split("/")[-1].startswith("webrtc."):
        return Difference(column, "%s %s" % (column, " ".join(token_diff(ours, retail))))
    return Difference(column, "%s ours=%s retail=%s" % (column, ours, retail))


def compare(ours: Dict[str, str], family_ref: Dict[str, str], udp_ref: Dict[str, str], skip: Sequence[str] = ()) -> Tuple[List[Difference], List[str]]:
    """``(the differences, the columns the reference did not measure)``. A column is read against the reference of its slot; a value ours did not measure is a difference that cannot be declared, a value that
    is missing on one side only is a difference (an absence is not an agreement), a value the reference did not measure is a broken control."""
    differences: List[Difference] = []
    broken: List[str] = []
    for column in sorted(set(ours) | set(family_ref) | set(udp_ref)):
        slot = slot_of(column.split("/")[-1])
        if slot in skip:
            continue
        reference = udp_ref if slot == UDP else family_ref
        if column not in ours and column not in reference:
            continue
        mine, theirs = ours.get(column, ABSENT), reference.get(column, ABSENT)
        if mine == UNMEASURED:
            differences.append(Difference(column, "%s ours=%s retail=%s" % (column, UNMEASURED, theirs), unmeasured=True))
        elif theirs == UNMEASURED:
            broken.append(column)
        elif mine != theirs:
            differences.append(difference_of(column, mine, theirs))
    return differences, broken


# ---------------------------------------------------------------------------------------------------------------------------------------------- the checks beside the columns

_V6_FIELD = re.compile(r"(?:^|;)v6=([01])(?:;|$)")


def declared_v6(value: Optional[str]) -> Optional[int]:
    """The ``v6`` of a value of ``STEALTHFOX_WEBRTC_NETWORK`` (``v4=<address>;v6=<0|1>``, and ``;p6=...`` for the engine 73), None when there is none or it does not say."""
    found = _V6_FIELD.search(value or "")
    return int(found.group(1)) if found else None


def _unmeasured(column: str, what: str) -> Difference:
    return Difference(column, "%s ours=%s expected=%s" % (column, UNMEASURED, what), unmeasured=True)


def check_declaration(expected: Optional[bool], value: Optional[str]) -> Optional[Difference]:
    """The v6 the core wrote into the environment of the browser against what the road gives (``road_expects_v6``): 1 if and only if the network of the reference has IPv6 and the road carries it."""
    if expected is None:
        return None
    got = declared_v6(value)
    want = 1 if expected else 0
    if got is None:
        return _unmeasured("declaration.v6", str(want))
    return None if got == want else Difference("declaration.v6", "declaration.v6 ours=%d expected=%d" % (got, want))


def _echo_of(records: Sequence[Dict[str, Any]]) -> List[int]:
    return sorted({int(r["family"]) for r in records if r.get("service") == "echo" and r.get("family") in (4, 6)})


def check_atyp(proxy_log: Sequence[Dict[str, Any]], site_port: int, echo_log: Sequence[Dict[str, Any]]) -> Optional[Difference]:
    """The family of the ATYP the SOCKS5 proxy received for the first destination (the dual name, visited first) must be one the core's own requests to the echo arrived by through that proxy."""
    connected = [r for r in proxy_log if r.get("command") == "CONNECT" and r.get("port") == site_port and r.get("atyp") is not None and r.get("outcome") == proxies.OK]
    seen = _echo_of(echo_log)
    if not connected or not seen:
        return _unmeasured("atyp.family", "a family of %s" % (seen or "the core's requests"))
    atyp = connected[0]["atyp"]
    family = {proxies.ATYP_V4: 4, proxies.ATYP_V6: 6}.get(atyp)
    if family in seen:
        return None
    return Difference("atyp.family", "atyp.family ours=%s expected=%s" % (family if family else "name", "+".join(str(f) for f in seen)))


#: The names of the pages of the lab: what the browser looks up to load a destination. Any other name a session asks the DoH for (the STUN server of an ICE lookup) is not a name of the page.
PAGE_NAMES = frozenset(lab.NAMES.values()) | {services.HINT_HOST, services.PRE_HOST}


def _names_asked(log: Sequence[Dict[str, Any]], types: Sequence[str]) -> str:
    """``name:TYPE+TYPE`` for each name of ``log`` with the ``types`` it was asked, the names of the page first, then the others marked ``(not a name of the page)``; ``none`` when no such query."""
    asked: Dict[str, set] = {}
    for r in log:
        if r.get("type") in types:
            asked.setdefault(str(r.get("name")), set()).add(str(r.get("type")))
    ordered = sorted(asked, key=lambda name: (name not in PAGE_NAMES, name))
    return ", ".join("%s%s:%s" % (name, "" if name in PAGE_NAMES else " (not a name of the page)", "+".join(sorted(asked[name]))) for name in ordered) or "none"


def doh_names(doh_log: Sequence[Dict[str, Any]]) -> str:
    """The names the session asked the DoH for with the types of each (``dual.test:A+AAAA, h3hint.test:A+HTTPS``), the names of the page first: the report shows where an AAAA query comes from and whether the HTTPS record of a name was asked at all."""
    return _names_asked(doh_log, DNS_TYPES)


#: The types of the lab's DNS a run is read by: what a browser asks to connect (the address records and the service binding record that can carry address hints). Any other type is counted apart.
DNS_TYPES = ("A", "AAAA", "HTTPS")


def dns_names(dns_log: Sequence[Dict[str, Any]]) -> str:
    """The names a run asked the lab's DNS for with the types of each, in the format of ``doh_names`` (``dual.test:A+AAAA+HTTPS``): the report shows whether an AAAA was asked at all, or an address came from a hint."""
    return _names_asked(dns_log, DNS_TYPES)


def https_rr_readings(log: Sequence[Dict[str, Any]], dests: Sequence[str], tcp: Dict[str, str]) -> Dict[str, str]:
    """``https_rr.<dest>`` for each destination of ``dests`` that has an HTTPS record in the zone: whether the browser asked for the HTTPS record of its name. ``log`` is the lab's DNS where the browser resolves the names
    (direct), the DoH of the core where a SOCKS proxy carries the session (``resolver_log``). ``yes``: the log has an HTTPS question for the name; ``no``: the name is in the log with A or AAAA and no HTTPS; not measured:
    the name is nowhere in the log although the first visit (``tcp``, the ``tcp.<dest>`` readings of the same side) is ok, a log that lost the run is a failure and never an agreement (as ``with_udp_protocol`` for a protocol not measured)."""
    out: Dict[str, str] = {}
    for dest in (d for d in dests if d in HTTPS_DESTINATIONS):
        mine = [r for r in log if r.get("name") == destination_host(dest)]
        out[HTTPS_COLUMN + dest] = ("yes" if any(r.get("type") == "HTTPS" for r in mine) else "no" if any(r.get("type") in ("A", "AAAA") for r in mine)
                                    else UNMEASURED if str(tcp.get("tcp." + dest, "")).startswith("ok/") else "no")
    return out


def resolver_log(cell: "Cell", run: "RunData", ours: bool) -> List[Dict[str, Any]]:
    """The questions about names of the run the ``https_rr`` columns are read from: the DoH of the core for ours behind a SOCKS proxy (the core resolves, the browser does not), the lab's DNS everywhere else."""
    return run.doh_log if ours and cell.road is not None and cell.road.kind in (proxies.SOCKS4, proxies.SOCKS5) else run.dns_log


def unjudged_slots(cell: "Cell") -> Tuple[str, ...]:
    """The slots no system judges for ``cell``: ``RESOLVER`` behind an HTTP or an HTTPS proxy (``NAME_AT_PROXY_WHY``), where the proxy resolves the name and the lab's DNS never sees the HTTPS question of either side."""
    return (RESOLVER,) if cell.road is not None and cell.road.kind in (proxies.HTTP, proxies.HTTPS) else ()


def first_protocol(record: Dict[str, Any], dest: str, context: str = cells.DEFAULT_CONTEXT) -> str:
    """The protocol of the first visit to ``dest`` (``h2``, ``h3``), ``error`` when it failed, not measured when it was not visited: ``protocol.<dest>``, reported and never judged."""
    rows = sorted((r for r in record.get("visits") or [] if r.get("context") == context and r.get("dest") == dest), key=lambda r: r.get("n", 0))
    reading = _tcp_reading(rows)
    return reading.split("/")[2] if reading.startswith("ok/") else reading


def dns_other_types(dns_log: Sequence[Dict[str, Any]]) -> str:
    """How many queries of each type that is not A, AAAA or HTTPS the run put to the lab's DNS (``PTR:2, SOA:1``), or ``none``."""
    counts: Dict[str, int] = {}
    for r in dns_log:
        kind = r.get("type")
        if kind is not None and kind not in DNS_TYPES:
            counts[str(kind)] = counts.get(str(kind), 0) + 1
    return ", ".join("%s:%d" % (kind, counts[kind]) for kind in sorted(counts)) or "none"


def dns_queries(dns_log: Sequence[Dict[str, Any]]) -> List[List[str]]:
    """The ``[name, type]`` pairs of the queries of a run, every type, in the order they first arrived (a pair asked again is not repeated)."""
    seen: List[List[str]] = []
    for r in dns_log:
        if r.get("name") is not None and r.get("type") is not None:
            pair = [str(r["name"]), str(r["type"])]
            if pair not in seen:
                seen.append(pair)
    return seen


def dns_report(dns_log: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    """What the report says of the lab's DNS for one run: ``dns.names`` and ``dns.other_types``. Reported, never compared."""
    return {"dns.names": dns_names(dns_log), "dns.other_types": dns_other_types(dns_log)}


def stun_sources(record: Dict[str, Any], stun_log: Sequence[Dict[str, Any]]) -> str:
    """Which ICE server of the page answered each server-reflexive candidate of ``record``, joined with ``|`` in the order of the candidates: ``srflx/<protocol>/<family>/<class><-<vias>``, the ``vias`` being the sorted
    distinct ``via`` (``name``, ``lit4``, ``lit6``) of the records of the STUN whose ``mapped`` is the class of the candidate and whose ``port`` is its port, joined with ``+``; ``<-?`` when no record is such;
    ``none`` when the run has no server-reflexive candidate. Two candidates of the same class and port (the same mapping told twice, by two servers) read the same: every answer that could be theirs is named.
    Reported, never compared: the page cannot read the server of a candidate, only the lab can."""
    tokens: List[str] = []
    for candidate in (record.get("webrtc") or {}).get("candidates") or []:
        if candidate.get("type") != "srflx":
            continue
        vias = sorted({str(r.get("via")) for r in stun_log if r.get("mapped") == candidate.get("address_class") and r.get("port") == candidate.get("port")})
        tokens.append("srflx/%s/%s/%s<-%s" % (candidate.get("protocol"), candidate.get("family") or "-", candidate.get("address_class"), "+".join(vias) or "?"))
    return "|".join(tokens) or "none"


def stun_report(cell: Cell, ours: RunData, references: Dict[str, RunData], skip: Sequence[str] = ()) -> Optional[Dict[str, str]]:
    """``{"ours": ..., "retail": ...}`` of ``stun_sources`` for the cell: ours, and the retail run of the reference of the UDP (that of the families when the cell does not read the slot of the UDP, as ``judge_cell`` does);
    None when the cell has no WebRTC record. Reported, never compared: it enters no reading, no difference and no verdict."""
    if not isinstance(ours.record.get("webrtc"), dict):
        return None
    udp = cell.udp_reference
    run = references.get(cell.ref_family.id) if UDP in skip and cell.ref_family is not None else references.get(udp.id) if udp is not None else None
    return {"ours": stun_sources(ours.record, ours.stun_log), "retail": stun_sources(run.record, run.stun_log) if run is not None else "-"}


def check_doh(doh_log: Sequence[Dict[str, Any]], declared: Optional[int]) -> Optional[Difference]:
    """Through a SOCKS proxy the names of the PAGE go to the lab's DoH: type A always, type AAAA if and only if the session declares IPv6. The lookups of the ICE servers (a STUN name) are not the page's
    and are not judged here; ``doh_names`` shows them in the report."""
    if declared is None:
        return _unmeasured("doh.types", "A, and AAAA when v6 is declared")
    asked = sorted({str(r.get("type")) for r in doh_log if r.get("type") in ("A", "AAAA") and r.get("name") in PAGE_NAMES})
    want = ["A", "AAAA"] if declared else ["A"]
    return None if asked == want else Difference("doh.types", "doh.types ours=%s expected=%s" % ("+".join(asked) or "none", "+".join(want)))


def check_order(proxy_log: Sequence[Dict[str, Any]], site_port: int) -> Optional[Difference]:
    """The SOCKS5 proxy saw the request with ATYP 4 refused first and the one with ATYP 1 granted afterwards (the order of the records, never a time)."""
    connects = [(r.get("atyp"), r.get("outcome")) for r in proxy_log if r.get("command") == "CONNECT" and r.get("port") == site_port and r.get("atyp") is not None]
    want = "4:%s,1:%s" % (proxies.FAMILY_NOT_ALLOWED, proxies.OK)

    def first(pair: Tuple[Any, Any]) -> int:
        return connects.index(pair) if pair in connects else -1

    refused, granted = first((proxies.ATYP_V6, proxies.FAMILY_NOT_ALLOWED)), first((proxies.ATYP_V4, proxies.OK))
    if refused >= 0 and granted > refused:
        return None
    if not connects:
        return _unmeasured("order.atyp", want)
    return Difference("order.atyp", "order.atyp ours=%s expected=%s" % (",".join("%s:%s" % pair for pair in connects[:4]), want))


def check_leak(site_log: Sequence[Dict[str, Any]], home: str) -> Optional[Difference]:
    """No connection or request of the case reached a site from the exit of the home (IPv4 or IPv6): the proxies of context A leave by an exit of their own (``lab.context_proxy_exits``), so a connection
    from the home's exit did not go through them. The record of the sites names each connection when it is accepted, so a connection that sent nothing is counted too."""
    leaked = [r for r in site_log if r.get("service") in ("site", "hint") and r.get("client") == home]
    return None if not leaked else Difference("leak.site", "leak.site ours=%d expected=0" % len(leaked))


GEO_ERROR = "GeoTimezoneError"
#: What the message of the refusal must say (the product's own words, ``invisible_core._geo.refusal_of``): why, what to do, and that the IPv4 echoes failed.
REFUSAL_WORDS = (("ipv6-only host without a proxy is not supported", "that a host with no IPv4 is not supported without a proxy"), ("use a proxy", "to use a proxy"),
                 ("ipv4 echoes asked of this exit failed", "which IPv4 echoes failed"))


def check_refusal(launch: Dict[str, Any], echo_names: Sequence[str]) -> List[Difference]:
    """A direct launch on an exit with no IPv4 is refused with ``GeoTimezoneError`` (kind ``ipv6_only_no_proxy``): the message says an IPv6-only host is not supported without a proxy, to use one, and which
    IPv4 echoes failed (it names at least one of ``echo_names``). A launch that succeeded, or failed for another reason, is a difference."""
    if launch.get("ok"):
        return [Difference("refusal.launch", "refusal.launch ours=launched expected=%s ipv6_only_no_proxy" % GEO_ERROR)]
    error = launch.get("error") or {}
    if error.get("class") != GEO_ERROR:
        return [Difference("refusal.launch", "refusal.launch ours=%s expected=%s ipv6_only_no_proxy" % (error.get("class") or "unknown", GEO_ERROR))]
    message = str(error.get("message") or "").lower()
    out = [Difference("refusal.message", "refusal.message ours=without it expected=%s" % what) for words, what in REFUSAL_WORDS if words not in message]
    if not any(name.lower() in message for name in echo_names):
        out.append(Difference("refusal.message", "refusal.message ours=names no echo expected=the failed IPv4 echoes by name"))
    return out


#: What the message of the refusal behind a proxy must say (the core's words, ``invisible_core._geo._unseen``): that the egress IP could not be discovered through the proxy, and that every endpoint asked was tried
#: (SOCKS4 asks IPv4 echoes only, and none can be reached from an exit with only IPv6).
PROXY_REFUSAL_WORDS = ("could not discover the egress ip through the proxy", "that the egress IP could not be discovered through the proxy")
PROXY_REFUSAL_TRIED = re.compile(r"tried (\d+) of \1 endpoint\(s\)")


def check_proxy_refusal(launch: Dict[str, Any]) -> List[Difference]:
    """A launch behind SOCKS4 on an exit with only IPv6 is refused with ``GeoTimezoneError``: the message says the egress IP could not be discovered through the proxy and that every endpoint asked was tried.
    A launch that succeeded, or failed for another reason, is a difference."""
    if launch.get("ok"):
        return [Difference("refusal.launch", "refusal.launch ours=launched expected=%s" % GEO_ERROR)]
    error = launch.get("error") or {}
    if error.get("class") != GEO_ERROR:
        return [Difference("refusal.launch", "refusal.launch ours=%s expected=%s" % (error.get("class") or "unknown", GEO_ERROR))]
    message = str(error.get("message") or "").lower()
    out = [] if PROXY_REFUSAL_WORDS[0] in message else [Difference("refusal.message", "refusal.message ours=without it expected=%s" % PROXY_REFUSAL_WORDS[1])]
    if not PROXY_REFUSAL_TRIED.search(message):
        out.append(Difference("refusal.message", "refusal.message ours=not every endpoint tried expected=every endpoint asked tried"))
    return out


def preconnect_reading(site_log: Sequence[Dict[str, Any]]) -> str:
    """What the site's record says of the name that only a preconnect names (``pre.test``): ``handshake`` (a connection was made and its TLS handshake ended, no request), ``handshake+request``,
    ``request`` or ``none``; unmeasured when the fence request (the last visit, made after the page was loaded) is not in the record: the record is not yet complete."""
    if not any(r.get("event") == "request" and r.get("query") == "?v=%d" % FENCE_VISIT for r in site_log):
        return UNMEASURED
    events = {str(r.get("event")) for r in site_log if r.get("host") == services.PRE_HOST}
    shown = [name for name in ("handshake", "request") if name in events]
    return "+".join(shown) or "none"


def check_preconnect(ours: RunData, retail: RunData) -> Optional[Difference]:
    """The connection the page's ``<link rel="preconnect">`` asks for arrives, or not, as it does for retail (the same page, retail direct)."""
    mine, theirs = preconnect_reading(ours.site_log), preconnect_reading(retail.site_log)
    if mine == UNMEASURED:
        return _unmeasured("preconnect.pre", theirs)
    return None if mine == theirs else Difference("preconnect.pre", "preconnect.pre ours=%s retail=%s" % (mine, theirs))


def authority_records(run: RunData) -> List[Dict[str, Any]]:
    """What an HTTP/2 proxy recorded of each CONNECT it was sent: the raw ``:authority`` as it arrived, the outcome and the status it answered (the diagnosis D<n>)."""
    return [{"authority": r.get("authority"), "outcome": r.get("outcome"), "status": r.get("status"), "target_kind": r.get("target_kind")} for r in run.proxy_log if r.get("form") == "h2"]


H2_COLUMN = "h2.authority"
BRACKETED, UNBRACKETED, NAME_FORM, OTHER_FORM = "bracketed", "unbracketed", "name", "other"


def _authority_form(raw: Any, address: str, port: int) -> Optional[str]:
    """``bracketed`` for ``[address]:port``, ``unbracketed`` for ``address:port``, None when ``raw`` is not an authority of ``address`` at ``port`` in either form."""
    suffix = ":%d" % port
    if not isinstance(raw, str) or not raw.endswith(suffix):
        return None
    host = raw[:-len(suffix)]
    bracketed = host.startswith("[") and host.endswith("]")
    try:
        found = ipaddress.ip_address(host[1:-1] if bracketed else host)
    except ValueError:
        return None
    return (BRACKETED if bracketed else UNBRACKETED) if found == ipaddress.ip_address(address) else None


def h2_resolved_address(destination: str) -> str:
    """The IPv6 address the browser reaches ``destination`` at: the literal itself, or the AAAA record of the lab's zone for the name."""
    if destination == "lit6":
        return lab.SITE6
    return lab.ZONE_RECORDS[lab.NAMES[destination]]["AAAA"][0]


def h2_authority_readings(proxy_log: Sequence[Dict[str, Any]], site_port: int) -> Dict[str, str]:
    """The form of the raw ``:authority`` the HTTP/2 proxy recorded for each destination of ``H2_DESTINATIONS``, read from its CONNECTs to the site's port in the order they arrived (the visits are made in the
    order of ``H2_DESTINATIONS``): ``bracketed``, ``unbracketed``, ``name`` (the name of the destination instead of an address), ``other`` (an authority at that port that is neither), or unmeasured.
    The literal takes the first record that holds an address; the name takes a record that holds its own name, or else the second record that holds an address."""
    name = lab.NAMES["v6only"]
    forms: List[str] = []
    for raw in (r.get("authority") for r in proxy_log if r.get("form") == "h2"):
        if not isinstance(raw, str) or not raw.endswith(":%d" % site_port):
            continue
        forms.append(_authority_form(raw, h2_resolved_address("lit6"), site_port) or (NAME_FORM if raw == "%s:%d" % (name, site_port) else OTHER_FORM))
    addresses = [f for f in forms if f in (BRACKETED, UNBRACKETED)]
    others = OTHER_FORM if OTHER_FORM in forms else UNMEASURED
    lit6 = addresses[0] if addresses else others
    v6only = NAME_FORM if NAME_FORM in forms else addresses[1] if len(addresses) > 1 else others
    return {"lit6": lit6, "v6only": v6only}


def h2_expected_form(destination: str, engine: Optional[int] = None) -> str:
    """The form the raw ``:authority`` of ours is expected in for ``destination`` at ``engine`` (the one the installed core is sealed to when None, ``engine_number``). The name that resolves only to IPv6 is the address
    the browser resolved through the proxy: ``bracketed`` at every engine. The IPv6 literal of the site is an origin the browser does not replace: before ``ENGINE_WITH_MOZILLA_AUTHORITY`` it is expected ``bracketed``; from it
    on it is ``unbracketed``, the origin as Mozilla's expression builds it (Firefox 159 Http2StreamTunnel.cpp:309-312, ``GetOrigin() + ":" + port``; engine source commit 0510a2bbec, StealthConnectTarget.cpp,
    ``StealthConnectAuthorityOf``), the same as retail."""
    if destination == "lit6" and (engine_number() if engine is None else engine) >= ENGINE_WITH_MOZILLA_AUTHORITY:
        return UNBRACKETED
    return BRACKETED


def check_h2_authority(proxy_log: Sequence[Dict[str, Any]], site_port: int, engine: Optional[int] = None) -> List[Difference]:
    """For each destination of ``H2_DESTINATIONS`` the raw ``:authority`` of the CONNECT inside HTTP/2 that ours sent is in the form ``h2_expected_form`` gives at ``engine``: the IP-literal form with brackets,
    ``[address]:port`` (RFC 3986 section 3.2.2), the address being the one the browser resolved (the name that resolves only to IPv6 at every engine, the literal of the site before ``ENGINE_WITH_MOZILLA_AUTHORITY``),
    and the origin unchanged, ``address:port`` as retail writes it, for the literal from that engine on. The proxy records the value as it arrived and never corrects it. A value that was not recorded is
    unmeasured (red), never an agreement. Only the run of ours is read: retail's is reported, never judged."""
    out: List[Difference] = []
    for destination, reading in h2_authority_readings(proxy_log, site_port).items():
        column = "%s.%s" % (H2_COLUMN, destination)
        expected = h2_expected_form(destination, engine)
        if reading == UNMEASURED:
            out.append(_unmeasured(column, expected))
        elif reading != expected:
            out.append(Difference(column, "%s ours=%s expected=%s" % (column, reading, expected)))
    return out


def judge_diagnosis(diagnosis: ProxyDiagnosis, ours: RunData, ports: Ports) -> CellResult:
    """The differences of ours in a proxy diagnosis against what the RFC says (``check_h2_authority``). There is no retail argument: the run of retail is reported by the report and never reaches the verdict."""
    result = CellResult(diagnosis.id, [])
    launch = ours.record.get("launch") or {}
    if not launch.get("ok"):
        result.differences.append(Difference("launch", "launch ours=failed:%s expected=ok" % ((launch.get("error") or {}).get("class") or "unknown")))
        return result
    result.differences += check_h2_authority(ours.proxy_log, ports.site)
    result.readings_ours = {"%s.%s" % (H2_COLUMN, d): reading for d, reading in h2_authority_readings(ours.proxy_log, ports.site).items()}
    return result


CONNECT_COLUMN = "connect.target"
TARGET_LITERAL, TARGET_NAME = "literal", "name"


def connect_target_reading(proxy_log: Sequence[Dict[str, Any]], site_port: int) -> str:
    """What the HTTP proxy recorded as the target of the CONNECTs to the site's port (the page's and the preconnect's: the engine decides once for both): ``name`` if any CONNECT carried a name (the proxy
    resolves it and chooses the family), ``literal`` if every one carried an address (the browser resolved it), unmeasured when the proxy recorded none."""
    kinds = {r.get("target_kind") for r in proxy_log if r.get("form") == "connect" and r.get("command") == "CONNECT" and r.get("port") == site_port}
    if proxies.KIND_NAME in kinds:
        return TARGET_NAME
    if kinds & {proxies.KIND_LIT4, proxies.KIND_LIT6}:
        return TARGET_LITERAL
    return UNMEASURED


def check_connect_target(proxy_log: Sequence[Dict[str, Any]], site_port: int) -> Optional[Difference]:
    """The CONNECT the HTTP proxy was sent for the connection ahead of a request names an address (the one the browser resolved), not the name of the site. Absent is unmeasured (red)."""
    reading = connect_target_reading(proxy_log, site_port)
    if reading == TARGET_LITERAL:
        return None
    if reading == UNMEASURED:
        return _unmeasured(CONNECT_COLUMN, TARGET_LITERAL)
    return Difference(CONNECT_COLUMN, "%s ours=%s expected=%s" % (CONNECT_COLUMN, reading, TARGET_LITERAL))


def address_seen(label: str, family: int) -> str:
    """The address a server of the lab sees of the client ``label`` over ``family`` (its router's exit when the router translates IPv4)."""
    home = lab.client(label)
    seen = home.seen
    if family == 4 and home.v4 is not None:
        return seen[0]
    if family == 6 and home.v6 is not None:
        return seen[-1]
    raise ValueError("client %s has no IPv%d address" % (label, family))


def proxy_exit_address(family: int) -> str:
    """The address the sites see of a connection that left a proxy of ``ds-px`` over ``family``."""
    leg = lab.router("px").wan4 if family == 4 else lab.router("px").wan6
    assert leg is not None
    return leg.client


def _first_family(record: Dict[str, Any], context: str, dest: str) -> Optional[int]:
    rows = sorted((r for r in record.get("visits") or [] if r.get("context") == context and r.get("dest") == dest), key=lambda r: r.get("n", 0))
    return rows[0].get("family") if rows and rows[0].get("outcome") == cells.OUTCOME_OK else None


def check_zone(ours: Dict[str, Any], retail: Dict[str, Any], net: str, zone_of: Callable[[str], Optional[str]]) -> List[Difference]:
    """The zone ours declares is the zone the GeoIP of the lab gives the address the lab's server saw of retail on that network (retail arrives over IPv6 where it can: on cli46 that is the IPv6 exit); the
    language is the first of the languages."""
    out: List[Difference] = []
    family = _first_family(retail, cells.DEFAULT_CONTEXT, "dual")
    session = ours.get("session") if isinstance(ours.get("session"), dict) else {}
    zone = session.get("timezone")
    expected = zone_of(address_seen(net, family)) if family in (4, 6) else None
    if expected is None or zone in (None, UNMEASURED):
        out.append(_unmeasured("zone.timezone", str(expected)))
    elif zone != expected:
        out.append(Difference("zone.timezone", "zone.timezone ours=%s expected=%s" % (zone, expected)))
    languages = session.get("languages")
    language = session.get("language")
    if not isinstance(languages, list) or not languages or language in (None, UNMEASURED):
        out.append(_unmeasured("zone.language", "the first of navigator.languages"))
    elif language != languages[0]:
        out.append(Difference("zone.language", "zone.language ours=%s expected=%s" % (language, languages[0])))
    return out


def context_exit_family(road: Road, arrived: Any) -> Optional[int]:
    """The family of the exit of the proxy of a context: the one of its road when the road has one family (the lab fixes it, whatever the visit did), else the family the visit arrived by (None when it
    did not arrive: nothing is known)."""
    if road.policy in (proxies.V4, proxies.V6):
        return 4 if road.policy == proxies.V4 else 6
    return arrived if arrived in (4, 6) else None


def check_context_zone(extra: Dict[str, Any], zone_of: Callable[[str], Optional[str]], road: Road) -> Optional[Difference]:
    """The zone of a context with a proxy of its own (``road``) is the zone the GeoIP gives the exit of that proxy. The exit is read from the road, not from the visit of the context: that visit can fail (a
    name behind an exit that has only IPv6) and the zone of the session is still the context's."""
    family = context_exit_family(road, extra.get("family"))
    zone = extra.get("timezone")
    expected = zone_of(proxy_exit_address(family)) if family in (4, 6) else None
    if expected is None or zone in (None, UNMEASURED):
        return _unmeasured("zone.context", str(expected))
    return None if zone == expected else Difference("zone.context", "zone.context ours=%s expected=%s" % (zone, expected))


def zone_reader(mmdb: Path) -> Callable[[str], Optional[str]]:
    """``address -> IANA zone`` from the GeoIP database the core is given, None for an address it has no record for."""
    def lookup(address: str) -> Optional[str]:
        import maxminddb

        with maxminddb.open_database(str(mmdb)) as reader:
            found = reader.get(address)
        zone = ((found or {}).get("location") or {}).get("time_zone")
        return str(zone) if zone else None

    return lookup


# ---------------------------------------------------------------------------------------------------------------------------------------------- one cell

def judge_cell(cell: Cell, ours: RunData, references: Dict[str, RunData], ports: Ports, zone_of: Callable[[str], Optional[str]], skip: Sequence[str] = (),
               echo_names: Optional[Sequence[str]] = None) -> CellResult:
    """The differences of ``cell`` against its references (``references`` maps a ``Reference.id`` to its run), and what is wrong with the references themselves."""
    result = CellResult(cell.id, [])
    skip = tuple(skip) + unjudged_slots(cell)
    for ref in cell.references:
        if ref == cell.ref_family or UDP not in skip:      # a system that cannot read the UDP slot does not need its reference
            if references.get(ref.id) is None:
                result.reference_problems.append("the retail run %s was not made" % ref.id)
    launch = ours.record.get("launch") or {}
    if cell.refusal:
        if cell.road is not None:
            result.differences += check_proxy_refusal(launch)
        else:
            result.differences += check_refusal(launch, sorted(services.echo_hosts()[0]) if echo_names is None else echo_names)
        return result
    if not launch.get("ok"):
        error = launch.get("error") or {}
        result.differences.append(Difference("launch", "launch ours=failed:%s retail=ok" % (error.get("class") or "unknown")))
        return result
    family_run = references.get(cell.ref_family.id) if cell.ref_family is not None else None
    udp = cell.udp_reference
    udp_run = family_run if UDP in skip else (references.get(udp.id) if udp is not None else None)
    mine: Dict[str, str] = {}
    family_ref: Dict[str, str] = {}
    udp_ref: Dict[str, str] = {}
    if cell.executor != EXECUTOR_CONTEXT:
        if family_run is None or udp_run is None:
            return result
        dests = reads_of(cell.workload)
        mine = readings(ours.record, dests=dests, sync=cell.sync)
        family_ref = readings(family_run.record, dests=dests, sync=cell.sync)
        udp_ref = readings(udp_run.record, dests=dests, sync=cell.sync)
        udp_tcp = {k: v for k, v in udp_ref.items() if k.startswith("tcp.")}
        udp_ref = h3_where_reached(udp_ref, family_ref)
        for ctx in cell.contexts:
            prefix = "ctx:%s/" % ctx.name
            mine.update(readings(ours.record, ctx.name, ctx.destinations, prefix, kinds=("tcp",), webrtc=False))
            family_ref.update(readings(family_run.record, cells.DEFAULT_CONTEXT, ctx.destinations, prefix, kinds=("tcp",), webrtc=False))
            udp_tcp.update(readings(udp_run.record, cells.DEFAULT_CONTEXT, ctx.destinations, prefix, kinds=("tcp",), webrtc=False))
        if UDP not in skip and cell.ref_udp is not None and cell.ref_udp != cell.ref_family:
            family_ref = with_udp_protocol(family_ref, udp_tcp)
        if RESOLVER not in skip:
            asked_ours, asked_retail = https_rr_readings(resolver_log(cell, ours, True), dests, mine), https_rr_readings(resolver_log(cell, family_run, False), dests, family_ref)
            for column in asked_ours:      # a destination that did not load on a side is not read: ``tcp.<dest>`` already carries it, and a name nothing resolved says nothing of the record
                if "error" in (mine.get("tcp." + column[len(HTTPS_COLUMN):]), family_ref.get("tcp." + column[len(HTTPS_COLUMN):])):
                    asked_ours[column] = asked_retail[column] = "n/a"
            mine.update(asked_ours)
            family_ref.update(asked_retail)
    differences, broken = compare(mine, family_ref, udp_ref, skip)
    result.differences += differences
    result.reference_problems += ["the retail reading %s was not measured" % column for column in broken]
    result.readings_ours = dict(mine)
    result.readings_retail = {**{k: v for k, v in udp_ref.items() if slot_of(k.split("/")[-1]) == UDP}, **{k: v for k, v in family_ref.items() if slot_of(k.split("/")[-1]) in (FAMILY, RESOLVER)}}
    if cell.executor != EXECUTOR_CONTEXT:      # reported, never compared: the protocol of the first visit to a destination that has an HTTPS record, and where the HTTPS column is not judged, why
        for dest in (d for d in reads_of(cell.workload) if d in HTTPS_DESTINATIONS):
            result.readings_ours["protocol." + dest] = first_protocol(ours.record, dest)
            if family_run is not None:
                result.readings_retail["protocol." + dest] = first_protocol(family_run.record, dest)
            if RESOLVER in unjudged_slots(cell):
                result.readings_ours[HTTPS_COLUMN + dest] = NAME_AT_PROXY_WHY
    result.readings_ours["doh.names"] = doh_names(ours.doh_log)      # shown in the report, never compared
    result.readings_ours.update(dns_report(ours.dns_log))      # shown in the report, never compared
    declared = declared_v6(ours.declared)
    for check in cell.checks:
        found: List[Optional[Difference]] = []
        if check == "declaration":
            found = [check_declaration(cell.expect_v6, ours.declared)]
        elif check == "atyp":
            found = [check_atyp(ours.proxy_log, ports.site, ours.echo_log)]
        elif check == "doh":
            found = [check_doh(ours.doh_log, declared)]
        elif check == "zone" and family_run is not None and cell.ref_family is not None:
            found = list(check_zone(ours.record, family_run.record, cell.ref_family.net, zone_of))
        elif check == "order":
            found = [check_order(ours.proxy_log, ports.site)]
        elif check == "leak":
            found = [check_leak(ours.site_log, cell.net)]
        elif check == "preconnect" and family_run is not None:
            found = [check_preconnect(ours, family_run)]
        elif check == "connect-target":
            found = [check_connect_target(ours.proxy_log, ports.site)]
        elif check == "context-zone":
            found = [check_context_zone(ours.extra, zone_of, cell.contexts[0].road)]
        result.differences += [d for d in found if d is not None]
    return result


def control_problems(runs: Dict[str, RunData], references: Sequence[Reference]) -> List[str]:
    """What is wrong with the retail runs themselves ("controllo rotto", always red): a run that did not launch or read something, retail not reaching the sites over IPv6 on cli46 or cli6, or over IPv6 on cli4."""
    problems: List[str] = []
    for ref in references:
        data = runs.get(ref.id)
        if data is None:
            problems.append("the retail run %s was not made: no reference to compare with" % ref.id)
            continue
        launch = data.record.get("launch") or {}
        if not launch.get("ok"):
            problems.append("the retail run %s did not launch: %s" % (ref.id, (launch.get("error") or {}).get("message", "no reason given")))
            continue
        if data.record.get("tls") != cells.TLS_RETAIL_CA:
            problems.append("the retail run %s did not import the lab's authority into its profile (tls is %s): every https visit of it would be a certificate error" % (ref.id, data.record.get("tls")))
            continue
        if ref in DIAGNOSTICS:
            continue
        if ref.executor == EXECUTOR_PRECONNECT and preconnect_reading(data.site_log) == UNMEASURED:
            problems.append("the retail run %s: the fence request is not in the record of the site, so what its preconnect did was not measured" % ref.id)
        values = readings(data.record, webrtc=True)
        problems += ["the retail run %s: %s was not measured" % (ref.id, column) for column, value in sorted(values.items()) if value == UNMEASURED]
        if ref.road is None and ref.net in UDP_NETWORKS and WORKLOADS[ref.workload]["h3_visits"] > 0:
            for column, value in sorted(values.items()):
                if column.startswith("tcp.") and column[4:] not in IPV6_LITERAL_DESTINATIONS and value.startswith("ok/") and not values.get("h3." + column[4:], "").startswith("h3/"):
                    problems.append("the retail run %s reached %s and never over HTTP/3 (%s is %s) on a network that carries UDP, from a server that serves Alt-Svc: the h3 columns prove nothing"
                                    % (ref.id, column[4:], "h3." + column[4:], values.get("h3." + column[4:])))
        if ref.workload != "standard" or ref.road is not None:
            continue
        if ref.net in ("cli46", "cli6") and not values.get("tcp.lit6", "").startswith("ok/6"):
            problems.append("retail does not reach the IPv6 literal over IPv6 on %s (tcp.lit6 is %s): the lab or the retail build is broken" % (ref.net, values.get("tcp.lit6")))
        if ref.net in ("cli46", "cli6") and not values.get("tcp.dual", "").startswith("ok/6"):
            problems.append("retail does not prefer IPv6 for the dual name on %s (tcp.dual is %s)" % (ref.net, values.get("tcp.dual")))
        if ref.net == "cli4" and values.get("tcp.lit6") != "error":
            problems.append("retail reaches the IPv6 literal from the IPv4-only network cli4 (tcp.lit6 is %s): the lab leaks IPv6 into it" % values.get("tcp.lit6"))
    return problems


# ---------------------------------------------------------------------------------------------------------------------------------------------- the known differences
# stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared

KNOWN_KEYS = ("cell", "signature", "why", "closes")
#: ``until_engine`` is the number of the first engine that closes the difference: an entry that has it declares nothing for an engine at or after that number (the difference is red there if it is seen, and
#: the entry is not "no longer seen"); an entry without it holds for every engine. It is explicit, never read from the text of ``closes``.
#: ``os`` is the one system the entry holds on, ``linux`` or ``windows`` (``OS_VALUES``): on the other system the entry declares nothing (the difference is red there if it is seen, and the entry is not "no
#: longer seen"); an entry without it holds on every system. It is explicit, and a difference that one system has and the other does not is declared with it.
OPTIONAL_KEYS = ("until_engine", "os")
OS_VALUES = ("linux", "windows")
FIRST_UNTIL_ENGINE = 74
#: The form of ``closes``: the number of the engine that closes the difference, a colon, one space, the line.
CLOSES_FORM = re.compile(r"([0-9]+): (.*\S.*)", re.DOTALL)


def read_known(path: Path = KNOWN_PATH) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def system_name() -> str:
    """The system this process runs on, as the entries of the known file name it: ``windows`` or ``linux``."""
    return "windows" if sys.platform == "win32" else "linux"


def entry_applies(entry: Dict[str, Any], engine: Optional[int] = None, system: Optional[str] = None) -> bool:
    """Whether ``entry`` declares its difference for ``engine`` (the one the installed core is sealed to when None, ``engine_number``) on ``system`` (this one when None, ``system_name``): an entry with
    ``until_engine`` does not, from that engine on, and an entry with ``os`` does not on the other system."""
    until = entry.get("until_engine")
    if until is not None and (engine_number() if engine is None else engine) >= until:
        return False
    only = entry.get("os")
    return only is None or only == (system_name() if system is None else system)


def known_problems(raw: Any, cell_ids: Sequence[str], main: Optional[Dict[str, Any]], main_status: str = "present") -> List[str]:
    """What is wrong with the file of known differences ``raw``: its shape, an entry without a reason, a cell the catalogue lacks, a difference nobody can declare (one that was not measured), a duplicate,
    and (``main`` is the file of ``origin/main``, None when main has none) an entry main does not have: the file may only shorten, and the pull request that introduces it is free. An entry is
    (cell, signature, os): one that adds, drops or changes ``os`` against main's is not main's, so it is a new entry, never a shortening.
    stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared
    """
    if main_status == "unknown":
        return ["the file of main cannot be read (%s is not in this checkout): fetch it with `git fetch --no-tags --depth=1 origin main:refs/remotes/origin/main`" % MAIN_REF]
    problems: List[str] = []
    entries = raw.get("differences") if isinstance(raw, dict) and set(raw) == {"differences"} else None
    if not isinstance(entries, list):
        return ["%s must be {\"differences\": [...]}, one entry (%s) per difference" % (KNOWN_RELATIVE, ", ".join(KNOWN_KEYS))]
    seen: List[Tuple[str, str, Optional[str]]] = []
    for index, entry in enumerate(entries):
        where = "%s entry %d" % (KNOWN_RELATIVE, index)
        if not isinstance(entry, dict) or not set(KNOWN_KEYS) <= set(entry) <= set(KNOWN_KEYS + OPTIONAL_KEYS):
            problems.append("%s must have exactly the keys %s (and may have %s)" % (where, ", ".join(KNOWN_KEYS), ", ".join(OPTIONAL_KEYS)))
            continue
        if "until_engine" in entry and (type(entry["until_engine"]) is not int or entry["until_engine"] < FIRST_UNTIL_ENGINE):
            problems.append("%s: until_engine must be an integer of at least %d (the number of the engine that closes the difference), not %r" % (where, FIRST_UNTIL_ENGINE, entry["until_engine"]))
        if "os" in entry and entry["os"] not in OS_VALUES:
            problems.append("%s: os must be one of %s (the one system the entry holds on; without it the entry holds on both), not %r" % (where, " or ".join(OS_VALUES), entry["os"]))
        for key in KNOWN_KEYS:
            if not isinstance(entry[key], str) or not entry[key].strip():
                problems.append("%s: %s is empty: say why the difference is known and which line of the list of 74 closes it" % (where, key))
        closes = entry["closes"]
        form = CLOSES_FORM.fullmatch(closes) if isinstance(closes, str) else None
        if isinstance(closes, str) and closes.strip() and (form is None or int(form.group(1)) < FIRST_UNTIL_ENGINE):
            problems.append("%s: closes must be \"<engine>: <line>\", the number of the engine (an integer of at least %d) that closes the difference, a colon, one space and the line of its list, not %r" % (where, FIRST_UNTIL_ENGINE, closes))
        elif form is not None and type(entry.get("until_engine")) is int and entry["until_engine"] >= FIRST_UNTIL_ENGINE and entry["until_engine"] != int(form.group(1)):
            problems.append("%s: until_engine %d is not the engine number of closes (%d): write the same number in both" % (where, entry["until_engine"], int(form.group(1))))
        if entry["cell"] not in cell_ids:
            problems.append("%s: the cell %r is not in the catalogue (tests/_dualstack_matrix.py cells_catalogue)" % (where, entry["cell"]))
        if UNMEASURED in str(entry["signature"]):
            problems.append("%s: a difference that was not measured cannot be declared" % where)
        key_pair = (entry["cell"], entry["signature"])
        only = entry.get("os")
        if any(c == key_pair[0] and s == key_pair[1] and (o is None or only is None or o == only) for c, s, o in seen):      # two entries that hold on the same system
            problems.append("%s: %r is declared twice" % (where, key_pair))
        seen.append((key_pair[0], key_pair[1], only))
    if main is not None:
        theirs = {(e.get("cell"), e.get("signature"), e.get("os")) for e in main.get("differences", []) if isinstance(e, dict)}
        for cell_id, signature, only in seen:
            if (cell_id, signature, only) not in theirs:
                problems.append("%s: (%s, %s%s) is not in the file of main: this file may only shorten, a new difference (or one that adds, drops or changes its os) is fixed in the product, not declared"
                                % (KNOWN_RELATIVE, cell_id, signature, "" if only is None else ", os %s" % only))
    return problems


def main_known(run: Callable[..., "subprocess.CompletedProcess[str]"] = subprocess.run, root: Path = ROOT, environ: Optional[Dict[str, str]] = None) -> Tuple[str, Optional[Dict[str, Any]]]:
    """``(status, the file of main)``: ``present``, ``absent`` (main has no such file: the pull request that introduces it is free) or ``unknown`` (``origin/main`` is not in this checkout). The variable
    ``DUALSTACK_MAIN_KNOWN`` names a copy of main's file, or ``absent``, for a job that has no git history."""
    env = os.environ if environ is None else environ
    given = env.get(MAIN_FILE_VARIABLE)
    if given:
        return ("absent", None) if given == "absent" else ("present", json.loads(Path(given).read_text(encoding="utf-8")))
    have = run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", MAIN_REF], capture_output=True, text=True)
    if have.returncode != 0:
        return "unknown", None
    shown = run(["git", "-C", str(root), "show", "%s:%s" % (MAIN_REF, KNOWN_RELATIVE)], capture_output=True, text=True)
    if shown.returncode != 0:
        return "absent", None
    return "present", json.loads(shown.stdout)


@dataclass
class Verdict:
    rows: List[Dict[str, Any]] = field(default_factory=list)
    red: List[str] = field(default_factory=list)
    #: One line for each declared difference, whatever else is red: ``seen``, ``not seen``, or ``not judged`` with the reason, so the calibration of the file reads in one look.
    known: List[Dict[str, Any]] = field(default_factory=list)


def judge(results: Sequence[CellResult], known: Sequence[Dict[str, Any]], perimeters: Dict[str, Perimeter], executed: Sequence[str], engine: Optional[int] = None, system: Optional[str] = None) -> Verdict:
    """The one verdict "same outcome as retail": red for a difference no entry declares, a difference that cannot be declared (not measured), a reference that was not measured, and an entry of a cell
    that ran whose difference is no longer seen. ``perimeters`` says which slots a system could not read (an entry of such a column is not judged there). An entry the engine under test has closed
    (``until_engine``, see ``entry_applies``; ``engine`` is ``engine_number`` when None) and an entry of the other system (``os``; ``system`` is ``system_name`` when None) declare nothing."""
    verdict = Verdict()
    known = [e for e in known if entry_applies(e, engine, system)]
    index = {(e["cell"], e["signature"]): e for e in known}
    used: set = set()
    seen: set = set()
    not_launched = {r.cell for r in results if any(d.column == "launch" for d in r.differences)}      # nothing else was read there: nothing is "no longer seen"
    for result in results:
        for problem in result.reference_problems:
            verdict.red.append("cell %s: %s (control broken: no finding about ours; correct the lab or the retail build)" % (result.cell, problem))
        for difference in result.differences:
            entry = index.get((result.cell, difference.signature))
            if entry is not None:
                used.add((result.cell, difference.signature))      # seen, or not measured: either way it is not also "no longer seen"
            if entry is not None and not difference.unmeasured:
                seen.add((result.cell, difference.signature))
                verdict.rows.append({"cell": result.cell, "column": difference.column, "signature": difference.signature, "status": "declared", "why": entry["why"], "closes": entry["closes"]})
                continue
            status = "unmeasured" if difference.unmeasured else "differs"
            verdict.rows.append({"cell": result.cell, "column": difference.column, "signature": difference.signature, "status": status})
            verdict.red.append("cell %s: %s [%s]. Where: the browser of the cell (tests/_dualstack_matrix.py, cell %s). How: correct the product so that it reads what retail reads; only a difference "
                               "the product cannot close yet is declared, in %s with its why and the line of the list of 74 that closes it (the file may only shorten against main)"
                               % (result.cell, difference.signature, status, result.cell, KNOWN_RELATIVE))
    for entry in known:
        cell_id = entry["cell"]
        column = str(entry["signature"]).split(" ", 1)[0]
        if (cell_id, entry["signature"]) in seen:
            state = "seen"
        elif cell_id not in executed:
            state = "not judged: the cell did not run in this part or on this system"
        elif cell_id in not_launched:
            state = "not judged: the browser of the cell did not launch"
        elif slot_of(column.split("/")[-1]) in perimeters.get(cell_id, Perimeter()).skip_slots:
            state = "not judged: the column is of a slot this system cannot read"
        elif (cell_id, entry["signature"]) in used:
            state = "not judged: the column was not measured"
        else:
            state = "not seen"
        verdict.known.append({"cell": cell_id, "signature": entry["signature"], "closes": entry["closes"], "status": state})
    for entry in known:
        cell_id = entry["cell"]
        if cell_id not in executed or (cell_id, entry["signature"]) in used or cell_id in not_launched:
            continue
        slot = slot_of(str(entry["signature"]).split(" ", 1)[0].split("/")[-1])
        if slot in perimeters.get(cell_id, Perimeter()).skip_slots:
            continue
        verdict.rows.append({"cell": cell_id, "column": entry["signature"].split(" ", 1)[0], "signature": entry["signature"], "status": "no longer seen", "why": entry["why"], "closes": entry["closes"]})
        # Each known difference is measured against retail in the same run: stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared
        verdict.red.append("cell %s: the known difference %r is no longer seen (%s). Where: %s. How: delete the entry, the product closed it (a known difference that is not seen anymore fails the gate)"
                           % (cell_id, entry["signature"], entry["closes"], KNOWN_RELATIVE))
    return verdict


# ---------------------------------------------------------------------------------------------------------------------------------------------- the report

SUMMARY_COLUMNS = ("v6 declared (ours vs expected)", "tcp.dual", "tcp.v6only", "tcp.lit6", "IPv6 srflx", "zone")


def _srflx6(value: Optional[str]) -> str:
    return "-" if value is None else "yes" if "srflx/udp/6/" in value else "no"


def summary_rows(report: Dict[str, Any]) -> List[Dict[str, str]]:
    """The line of issue 651 for each cell of the report, ours against retail: the v6 the session declared against what the road gives, ``tcp.dual``, ``tcp.v6only`` and ``tcp.lit6`` (ours vs retail), whether a
    server-reflexive candidate over IPv6 was gathered (ours vs retail), and the zone (``ok`` or ours against the expected one). A cell has a dash where it does not read the column."""
    rows: List[Dict[str, str]] = []
    for cell_id, item in report["cells"].items():
        ours, retail = item.get("readings_ours") or {}, item.get("readings_retail") or {}
        try:
            cell = cell_by_id(cell_id)
        except KeyError:
            cell = None
        v6 = item.get("declared_v6")
        wanted = None if cell is None or cell.expect_v6 is None else int(cell.expect_v6)
        zone = "-"
        if cell is not None and "zone" in cell.checks:
            zone = "ok"
            for r in item.get("rows") or []:
                if r["signature"].startswith("zone.timezone"):
                    zone = r["signature"].split(" ", 1)[1]
        row = {"cell": cell_id, SUMMARY_COLUMNS[0]: "%s vs %s" % ("?" if v6 is None else v6, "-" if wanted is None else wanted)}
        for column in SUMMARY_COLUMNS[1:4]:
            row[column] = "%s vs %s" % (ours.get(column, "-"), retail.get(column, "-")) if column in ours else "-"
        row[SUMMARY_COLUMNS[4]] = "%s vs %s" % (_srflx6(ours.get("webrtc.reflexive")), _srflx6(retail.get("webrtc.reflexive"))) if "webrtc.reflexive" in ours else "-"
        row[SUMMARY_COLUMNS[5]] = zone
        rows.append(row)
    return rows


def render_markdown(report: Dict[str, Any]) -> str:
    """The report of a part as Markdown: the verdict, then one line per cell with its references and what differs."""
    lines = ["## Dual-stack matrix: our browser against retail 159 (part %s, %s)" % (report["part"], report["platform"]), "",
             "Verdict: **%s**" % ("same as retail, but for the declared differences" if not report["red"] else "RED (%d)" % len(report["red"])), ""]
    lines += ["The line of issue 651, ours vs retail:", "", "| cell | " + " | ".join(SUMMARY_COLUMNS) + " |", "|---|" + "---|" * len(SUMMARY_COLUMNS)]
    lines += ["| %s | %s |" % (row["cell"], " | ".join(row[c] for c in SUMMARY_COLUMNS)) for row in summary_rows(report)] + [""]
    lines += ["- RED: %s" % text for text in report["red"]] + [""]
    lines += ["| cell | retail reference | status | differences |", "|---|---|---|---|"]
    for cell_id, item in report["cells"].items():
        differences = "; ".join("%s%s" % (r["signature"], " (declared: %s)" % r["closes"] if r["status"] == "declared" else "") for r in item["rows"]) or "none"
        lines.append("| %s | %s | %s | %s |" % (cell_id, ", ".join(item["references"]), item["status"], differences.replace("|", "\\|")))
    if report.get("known"):
        lines += ["", "Declared differences (calibration):", "", "| cell | signature | status |", "|---|---|---|"]
        lines += ["| %s | %s | %s |" % (k["cell"], k["signature"].replace("|", "\\|"), k["status"]) for k in report["known"]]
    if report["os_perimeter"]:
        lines += ["", "Not run on this system (why_os):", ""] + ["- %s: %s (%s)" % (cell_id, "; ".join(key for key, _w, _c in why), "; ".join(c for _k, _w, c in why)) for cell_id, why in report["os_perimeter"].items()]
    asked = [(cell_id, item["readings_ours"]) for cell_id, item in report["cells"].items() if "dns.names" in (item.get("readings_ours") or {})]
    if asked:
        lines += ["", "Names our browser asked the lab's DNS (reported, never judged):", "", "| cell | dns.names | dns.other_types |", "|---|---|---|"]
        lines += ["| %s | %s | %s |" % (cell_id, ours["dns.names"],ours.get("dns.other_types", "-")) for cell_id, ours in asked]
    stun = [(cell_id, item["webrtc.stun"]) for cell_id, item in report["cells"].items() if item.get("webrtc.stun")]
    if stun:
        lines += ["", "STUN server of each server-reflexive candidate (reported, never judged):", "", "| cell | ours | retail |", "|---|---|---|"]
        lines += ["| %s | %s | %s |" % (cell_id, both["ours"].replace("|", "\\|"), both["retail"].replace("|", "\\|")) for cell_id, both in stun]
    lines += ["", "Diagnosis (reported, never judged):", "", "```json", json.dumps(report["diagnosis"], indent=2, sort_keys=True), "```", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the two executors that are this module's

def _launch(side: str, case: Dict[str, Any], record: Dict[str, Any], stack: contextlib.ExitStack) -> Optional[cells.Opened]:
    """The launch of ``run_side`` of the cells (the environment of the case, a launch that fails is a record and no visit)."""
    record["prefs_that_differ"] = cells.side_prefs(side, case)
    record["road"] = cells.road_record(case["road"])
    record["declaration"] = case["declaration"]
    if case["ca_bundle"]:
        record["tls"] = {"retail": cells.TLS_RETAIL_CA, "ours": cells.TLS_OURS_CA}.get(side, record["tls"])
    stack.enter_context(mock.patch.dict(os.environ, cells.cell_environment(case, side), clear=True))
    try:
        opened = cells.OPENERS[side](stack, case)
    except Exception as failure:      # noqa: BLE001  a refusal of the core is the cell's reading: its class and message, no visit
        record["launch"] = {"ok": False, "error": cells.error_of(failure)}
        return None
    record["launch"] = {"ok": True, "error": None}
    return opened


def run_plain(side: str, raw: Dict[str, Any], echo_port: int) -> Dict[str, Any]:
    """The plain-HTTP visit of E2: the dual name over ``http`` at the port of the lab's plain echo, on the default context of ``side``."""
    record = cells.new_record(side, str(raw.get("name")))
    case = cells.parse_case(raw, side)
    with contextlib.ExitStack() as stack:
        opened = _launch(side, case, record, stack)
        if opened is None:
            return record
        url = urllib.parse.urlunsplit(("http", lab.destination_host("dual") + ":%d" % echo_port, services.FAMILY_PATH, "v=1", ""))
        row = cells.read_visit(opened.default, cells.DEFAULT_CONTEXT, "dual", 1, url, record["errors"])
        if row["protocol"] in (None, UNMEASURED):
            row["protocol"] = "h1"
        record["visits"].append(row)
    return record


def run_preconnect(side: str, raw: Dict[str, Any], site_log: Path) -> Dict[str, Any]:
    """The preconnect cell: load the page of the dual name that carries ``<link rel="preconnect">`` for ``pre.test``, then make one more visit (the fence, ``?v=99``) and wait until the site's record holds
    its request. The record of the site is written in the order of the events, so what the page's preconnect did before the fence is in it by then; the cell reads it (``preconnect_reading``)."""
    record = cells.new_record(side, str(raw.get("name")))
    case = cells.parse_case(raw, side)
    with contextlib.ExitStack() as stack:
        opened = _launch(side, case, record, stack)
        if opened is None:
            return record
        tab = opened.default
        netloc = "%s:%d" % (lab.destination_host("dual"), raw["site_port"])
        problem = tab.goto(urllib.parse.urlunsplit(("https", netloc, services.PRECONNECT_PATH, "v=1", "")))
        if problem is not None:
            record["errors"].append("the preconnect page did not load: %s" % cells.redact(problem))

        def fences() -> int:
            return sum(1 for r in lab.read_jsonl(site_log) if r.get("event") == "request" and r.get("query") == "?v=%d" % FENCE_VISIT)

        before = fences()      # the record is shared by every run of the lab: only a fence request that arrives after this one counts
        row = cells.read_visit(tab, cells.DEFAULT_CONTEXT, "dual", FENCE_VISIT, urllib.parse.urlunsplit(("https", netloc, services.FAMILY_PATH, "v=%d" % FENCE_VISIT, "")), record["errors"])
        record["visits"].append(row)
        if not wait_until(lambda: fences() > before, cells.SETTLE_DEADLINE_S, tab.pause):
            record["errors"].append("the fence request did not reach the site's record before the deadline")
    return record


def run_context_session(raw: Dict[str, Any]) -> Dict[str, Any]:
    """C: the session (zone, language) a context with a proxy of its own reads, with the family its visit arrived by. ``record["extra"]`` holds them (the cells read the session of the default tab only)."""
    record = cells.new_record("ours", str(raw.get("name")))
    case = cells.parse_case(raw, "ours")
    with contextlib.ExitStack() as stack:
        opened = _launch("ours", case, record, stack)
        if opened is None:
            return record
        context = case["contexts"][0]
        tab = opened.new_tab(context["road"])
        row = cells.read_visit(tab, context["name"], "dual", 1, cells.visit_url(case, "dual", 1), record["errors"])
        record["visits"].append(row)
        value, problem = cells.safe_eval(tab, cells.SESSION_JS)
        session = value if isinstance(value, dict) else {}
        record["extra"] = {"timezone": session.get("timezone", UNMEASURED), "language": session.get("language", UNMEASURED), "family": row.get("family")}
        if problem is not None:
            record["errors"].append("session: not read: %s" % problem)
    return record


def main(argv: Optional[Sequence[str]] = None) -> int:
    """``plan --parts N --platform linux|windows`` prints the division in N parts (``plan_parts``) and exits; ``plain --side S --case FILE --echo-port N --out FILE``, ``context-session --case FILE --out FILE`` and ``preconnect --side S --case FILE --site-log FILE --out FILE``: written whatever happened (a crash is in
    ``errors``); exit 1 on a crash."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--parts", type=int, required=True)
    plan.add_argument("--platform", choices=("linux", "windows"), required=True)
    plain = sub.add_parser(EXECUTOR_PLAIN)
    plain.add_argument("--side", choices=cells.SIDES, required=True)
    plain.add_argument("--echo-port", type=int, required=True)
    context = sub.add_parser(EXECUTOR_CONTEXT)
    preconnect = sub.add_parser(EXECUTOR_PRECONNECT)
    preconnect.add_argument("--side", choices=cells.SIDES, required=True)
    preconnect.add_argument("--site-log", type=Path, required=True)
    for command in (plain, context, preconnect):
        command.add_argument("--case", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "plan":
        print(render_plan(plan_parts(cells_catalogue(), args.parts, args.platform), args.platform))
        return 0
    raw = json.loads(args.case.read_text(encoding="utf-8"))
    side = args.side if args.command in (EXECUTOR_PLAIN, EXECUTOR_PRECONNECT) else "ours"
    record = cells.new_record(side, str(raw.get("name")))
    code = 0
    try:
        if args.command == EXECUTOR_PLAIN:
            record = run_plain(side, raw, args.echo_port)
        elif args.command == EXECUTOR_PRECONNECT:
            record = run_preconnect(side, raw, args.site_log)
        else:
            record = run_context_session(raw)
    except BaseException as failure:      # noqa: BLE001  the record is written whatever happened; the browser was closed by the stack
        record["errors"].append("the measurement crashed: %s: %s" % (type(failure).__name__, cells.redact(str(failure))))
        code = 1
    cells.write_record(args.out, record)
    return code


if __name__ == "__main__":
    sys.exit(main())
