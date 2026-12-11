"""The executor of one cell of the network matrix "our browser against retail Firefox 159" in the dual-stack lab: it opens a browser, visits the destinations of the lab, reads what a page reads and writes a JSON. It judges nothing.

    python tests/_dualstack_cells.py run --side retail|ours|ours-remote --case FILE --out FILE

It runs INSIDE the network of a case: on Linux as ``ip netns exec <namespace> python tests/_dualstack_cells.py run ...`` (the namespaces of ``_dualstack_lab``), on Windows directly. The file that
judges reads the output; nothing here compares a side with the other, and a value that could not be read is the word ``unmeasured``, never a value.

THE SIDES. ``retail``: Firefox 159 through Marionette on a display of its own (``_retail_reference``: ``RetailSession`` with the capability ``acceptInsecureCerts`` and the prefs of the case in its
profile). ``ours``: the wrapper in process (``InvisiblePlaywright``, ``ignore_https_errors=True``; with a ``ca_bundle`` it starts on a profile whose database of roots the retail browser prepared with the same ``trust_roots``, ``open_ours``). ``ours-remote``: ``launch_server`` of the wrapper and a stock Playwright client that connects to it over
the WebSocket, the road of the clients in production. The same JavaScript runs in the loaded document of each side; the retail side reaches the page's own world through a script element (a Marionette
script runs in a sandbox, where what a page keeps in ``window`` is not kept).

THE CASE (a JSON object; ``parse_case`` is the one place that reads it and refuses what it does not know):

* ``name``; ``road``: ``{"kind": "direct"}`` or ``{"kind": "http"|"https"|"socks5"|"socks4", "host", "port", "user"?, "password"?}``;
* ``destinations``: some of ``dual``, ``v6only``, ``v4only``, ``lit6``, ``lit4`` (``https://<host>:<site_port>/family``) and ``h3hint`` (``https://h3hint.test/family`` at ``hint_port``, no port in the address
  when it is 443); ``h3_visits``: how many visits MORE than the first one a destination may get while the answer is not HTTP/3 (a count, never a time); the visit n asks ``?v=n``, and the log of the sites records that query of each request: it binds a request over QUIC to its visit;
  ``quic_road``: whether the network of the case carries UDP to the site (the matrix computes it, ``_dualstack_matrix.quic_road``); only then (and with ``h3_visits`` > 0) are the visits of a destination repeated until the log of the sites records a request of the page over QUIC, with one more visit to confirm, whatever the number of visits (``visit_until_quic``);
* ``udp_stun`` (ours only): the ``udp_stun_servers`` of the launch of ours, ``"ip:port"`` for IPv4 and ``"[ip]:port"`` for IPv6 (``exit_stun_servers``), where the core writes the STUN servers the engine observes the exit from; the retail browser is given nothing;
* ``webrtc``: null or ``{"permission": bool, "stun": ["name", "lit4", "lit6"], "stun_port": N}``; ``session``: read the zone and the language; ``prefs``: prefs set in BOTH browsers (the retail's profile,
  the ``extra_prefs`` of ours) and recorded in the output; ``declaration``: a value of ``STEALTHFOX_WEBRTC_NETWORK`` for the launch of ours; ``contexts``: more contexts of ours, each with a road of
  its own and its destinations; ``ca_bundle`` and ``geoip_mmdb``: put in the environment of the process of the core (``REQUESTS_CA_BUNDLE``, ``STEALTHFOX_GEOIP_MMDB``); ``seed``: the seed of ours.

THE OUTPUT (fixed keys, ``new_record``): ``side``, ``case``, ``prefs_that_differ``, ``tls``, ``launch`` (``ok`` and, when it failed, the class and message of the error: no visit is made), ``visits`` (context, destination,
n, outcome ``ok`` | ``error:<code of the error page>`` | ``unmeasured``, family, protocol, next hop), ``webrtc``, ``session``, ``errors``; and ``road``, ``declaration`` (what the case asked for). A candidate of
WebRTC is written as type, protocol, family, port, related port and the CLASS of its address: ``mdns`` (a ``.local`` name), ``<client>.lan4`` / ``<client>.lan6`` and ``<router>.wan4`` / ``<router>.wan6`` (the
addresses of the plan of ``_dualstack_lab``), ``private`` (any other private address), ``other``. The address itself is never written, in the record or in an error (``redact``).

No address is written as text here: the classes are built from the plan of the lab, the STUN servers from ``_dualstack_services``.
"""
from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from unittest import mock

import _dualstack_lab as lab
import _dualstack_services as services
import _retail_reference as retail
from _stock_twin import MARIONETTE_ARGS, OwnDisplay
from _waits import wait_until
from invisible_core import environment as core_environment

SIDES = ("retail", "ours", "ours-remote")
ROAD_DIRECT = "direct"
PROXY_KINDS = ("http", "https", "socks5", "socks4")
#: The destinations of a case: the five of the lab and the site that carries an HTTPS record.
DESTINATIONS = tuple(lab.DESTINATIONS) + ("h3hint",)
SITE_DESTINATIONS = tuple(lab.DESTINATIONS)
HINT_DESTINATION = "h3hint"
STUN_KINDS = ("name", "lit4", "lit6")
DEFAULT_CONTEXT = "default"
DEFAULT_SEED = 42

#: What the output says where a value could not be read.
UNMEASURED = "unmeasured"
OUTCOME_OK = "ok"
H3 = "h3"
TLS_RETAIL = "acceptInsecureCerts"
#: What the output says of the retail browser when the CA of the lab was also imported into its profile as a trusted root (a user who installed a root).
TLS_RETAIL_CA = "acceptInsecureCerts+trusted_ca"
TLS_OURS = "ignore_https_errors"
#: What the output says of ours when the CA of the lab is also a trusted root of its profile, as it is of the retail one (``TLS_RETAIL_CA``): the browser's own requests (the DoH ones, of the default context) trust it too, not only the pages.
TLS_OURS_CA = "ignore_https_errors+trusted_ca"
#: The files of a profile where Firefox keeps the roots a user trusts and the keys beside them (NSS, the ``sql:`` format). ``pkcs11.txt`` is left out on purpose: NSS writes it itself, and the retail one names the directory of the profile it was made in.
TRUST_DATABASE_FILES = ("cert9.db", "key4.db")
#: The capability of the retail session that accepts the certificates of the lab's authority.
RETAIL_CAPABILITIES = {TLS_RETAIL: True}

#: What a page of the lab is asked to say, and the deadlines of the waits: a navigation, and the end of the ICE gathering (the event ``icegatheringstatechange`` to ``complete``; the deadline only ends a hang).
GOTO_MS = 60000
WEBRTC_DEADLINE_S = 90.0
SETTLE_DEADLINE_S = 30.0
#: The deadline of the repeated visits that look for the use of QUIC after an Alt-Svc: the event is a request over QUIC in the log of the lab, the deadline only ends a hang.
QUIC_DEADLINE_S = 30.0
PAUSE_MS = 200
#: The query of the document the WebRTC read runs on: the visit number 0, never a visit of the output.
WEBRTC_VISIT = 0

#: The prefs that give a page the microphone without a prompt and make the devices fake ones: the same in both browsers when the case asks for the permission. Firefox 159 hides the host addresses
#: behind mDNS names unless the window is actively capturing or has a persistent permission (``PeerConnectionImpl::GetPrefObfuscateHostAddresses``, PeerConnectionImpl.cpp:4607-4620, through
#: ``MediaManager::IsActivelyCapturingOrHasAPermission``, MediaManager.cpp:4339-4363); a fake device counts as capturing only with ``media.navigator.permission.fake``
#: (``DeviceListener::CapturingAudio``, MediaManager.cpp:4952-4957), so without it the stream is granted and every host stays an mDNS name. The page keeps the stream alive (``window.__cellStream``)
#: from before the connection is made until the gathering ends.
MEDIA_PREFS = {"media.navigator.permission.disabled": True, "media.navigator.permission.fake": True, "media.navigator.streams.fake": True}
#: The prefs both browsers always get. Firefox 159 turns HTTP/3 off, and closes the QUIC connection, when the certificate chain of a connection does not end on a built-in root
#: (``Http3Session::Authenticated``, netwerk/protocol/http/Http3Session.cpp:2791-2808, with ``network.http.http3.disable_when_third_party_roots_found`` true, its default): the root of the lab cannot be a
#: built-in one, so with the default no browser would ever reach HTTP/3 here and the server would never see a QUIC handshake. A user whose site has a certificate of a built-in root has HTTP/3.
HTTP3_PREFS = {"network.http.http3.disable_when_third_party_roots_found": False}

#: The prefs of the RETAIL profile only, put back to the value a user's Firefox has. Marionette sets its recommended prefs on the default branch (remote/shared/RecommendedPreferences.sys.mjs), among them
#: ``network.captive-portal-service.enabled`` false (:372) and ``network.connectivity-service.enabled`` false (:375): a Firefox that is not driven by Marionette has both ON, so the retail side would not ask what
#: a user's Firefox asks, and with ``DNS_HTTPS`` of the connectivity service never checked it would not decide the way a user's Firefox decides (netwerk/protocol/http/nsHttpChannel.cpp:1062-1069,
#: ``canUseHTTPSRRonNetwork``: with that check NOT_AVAILABLE and Happy Eyeballs off the browser does not ask the HTTPS record of a site, and with it OK it asks it; the first visit to ``h3hint.test`` is HTTP/3 or HTTP/2 by it). The
#: values are the defaults of Firefox 159: connectivity service true (modules/libpref/init/all.js:3261), captive portal service true for the desktop browser (browser/app/profile/firefox.js:1492; all.js:3259 says false for
#: the apps that have no such line). A pref of the user branch (``user.js``) shadows the one Marionette sets on the default branch. Ours is not driven by Marionette and keeps its own defaults.
RETAIL_RESTORED_PREFS = {"network.captive-portal-service.enabled": True, "network.connectivity-service.enabled": True}

#: The environment variables of the core's process that a case puts in (names from the core, ``REQUESTS_CA_BUNDLE`` is the one of ``requests``).
CA_BUNDLE_VARIABLE = "REQUESTS_CA_BUNDLE"

CASE_KEYS = ("name", "road", "destinations", "site_port", "hint_port", "h3_visits", "quic_road", "webrtc", "session", "prefs", "declaration", "contexts", "udp_stun", "ca_bundle", "geoip_mmdb", "seed", "site_log")
WEBRTC_KEYS = ("permission", "stun", "stun_port")
CONTEXT_KEYS = ("name", "road", "destinations")
ROAD_KEYS = ("kind", "host", "port", "user", "password")


class CaseError(ValueError):
    """The case file says something the executor cannot run: where, what, and how to correct it are in the message."""


class CellScriptError(RuntimeError):
    """A script of the cell did not run in the page (refused, or it threw)."""


class RoadUnsupported(RuntimeError):
    """The retail browser cannot be given this road by its prefs."""


# ---------------------------------------------------------------------------------------------------------------------------------------------- the case

def _refuse(where: str, what: str, how: str) -> CaseError:
    return CaseError("case %s: %s. %s" % (where, what, how))


def _keys(where: str, value: Any, allowed: Sequence[str]) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise _refuse(where, "is not an object", "write a JSON object")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise _refuse(where, "has the keys %s that the executor does not read" % unknown, "use only %s (a misspelt key would be ignored)" % list(allowed))
    return value


def _number(where: str, value: Any, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise _refuse(where, "is %r, not a whole number of at least %d" % (value, minimum), "write a whole number")
    return value


def parse_road(where: str, raw: Any) -> Dict[str, Any]:
    road = _keys(where, raw, ROAD_KEYS)
    kind = road.get("kind")
    if kind != ROAD_DIRECT and kind not in PROXY_KINDS:
        raise _refuse(where + ".kind", "is %r" % (kind,), "use one of %s" % ([ROAD_DIRECT] + list(PROXY_KINDS)))
    if kind == ROAD_DIRECT:
        extra = sorted(set(road) - {"kind"})
        if extra:
            raise _refuse(where, "is direct and names %s" % extra, "a direct road has only its kind")
        return {"kind": kind}
    host = road.get("host")
    if not isinstance(host, str) or not host:
        raise _refuse(where + ".host", "is %r" % (host,), "name the host of the proxy")
    out: Dict[str, Any] = {"kind": kind, "host": host, "port": _number(where + ".port", road.get("port"))}
    if ("user" in road) != ("password" in road):
        raise _refuse(where, "has only one of user and password", "give both or neither")
    if "user" in road:
        for field in ("user", "password"):
            if not isinstance(road[field], str):
                raise _refuse("%s.%s" % (where, field), "is not a string", "write a string")
            out[field] = road[field]
    return out


def parse_destinations(where: str, raw: Any, allowed: Sequence[str] = DESTINATIONS) -> List[str]:
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise _refuse(where, "is not a list of names", "write a list of %s" % list(allowed))
    bad = [item for item in raw if item not in allowed]
    if bad or len(set(raw)) != len(raw):
        raise _refuse(where, "holds %s" % (bad or "a name twice"), "use each of %s at most once" % list(allowed))
    return list(raw)


def parse_contexts(raw: Any, side: str) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        raise _refuse("contexts", "is not a list", "write a list of objects")
    if raw and side == "retail":
        raise _refuse("contexts", "are for ours only (a retail browser has no context with a road of its own)", "leave them out of the retail case")
    out: List[Dict[str, Any]] = []
    names = {DEFAULT_CONTEXT}
    for index, item in enumerate(raw):
        where = "contexts[%d]" % index
        context = _keys(where, item, CONTEXT_KEYS)
        label = context.get("name")
        if not isinstance(label, str) or not label or label in names:
            raise _refuse(where + ".name", "is %r (empty, or already used, or 'default')" % (label,), "give each context a name of its own")
        names.add(label)
        out.append({"name": label, "road": parse_road(where + ".road", context.get("road")), "destinations": parse_destinations(where + ".destinations", context.get("destinations", []))})
    return out


def parse_case(raw: Any, side: str) -> Dict[str, Any]:
    """The case with its defaults, or a ``CaseError``. ``side`` is one of ``SIDES``: ``declaration`` and ``contexts`` are of ours only."""
    if side not in SIDES:
        raise _refuse("side", "is %r" % (side,), "use one of %s" % list(SIDES))
    case = _keys("file", raw, CASE_KEYS)
    name = case.get("name")
    if not isinstance(name, str) or not name:
        raise _refuse("name", "is %r" % (name,), "name the case: the name is in the output")
    destinations = parse_destinations("destinations", case.get("destinations", []))
    out: Dict[str, Any] = {"name": name, "road": parse_road("road", case.get("road", {"kind": ROAD_DIRECT})), "destinations": destinations,
                           "h3_visits": 0, "quic_road": False, "webrtc": None, "session": bool(case.get("session", False)), "prefs": {}, "declaration": None, "contexts": [],
                           "ca_bundle": None, "geoip_mmdb": None, "seed": DEFAULT_SEED, "site_log": None, "udp_stun": []}
    out["contexts"] = parse_contexts(case.get("contexts", []), side)
    used = set(destinations).union(*[set(c["destinations"]) for c in out["contexts"]])
    if used & set(SITE_DESTINATIONS):
        out["site_port"] = _number("site_port", case.get("site_port"))
    if HINT_DESTINATION in used:
        out["hint_port"] = _number("hint_port", case.get("hint_port"))
    if "h3_visits" in case:
        out["h3_visits"] = _number("h3_visits", case["h3_visits"], 0)
    if "quic_road" in case:
        if not isinstance(case["quic_road"], bool):
            raise _refuse("quic_road", "is %r" % (case["quic_road"],), "write true or false")
        out["quic_road"] = case["quic_road"]
    if case.get("webrtc") is not None:
        wanted = _keys("webrtc", case["webrtc"], WEBRTC_KEYS)
        stun = wanted.get("stun", [])
        if not isinstance(stun, list) or any(kind not in STUN_KINDS for kind in stun) or len(set(stun)) != len(stun):
            raise _refuse("webrtc.stun", "is %r" % (stun,), "use each of %s at most once" % list(STUN_KINDS))
        permission = wanted.get("permission", False)
        if not isinstance(permission, bool):
            raise _refuse("webrtc.permission", "is %r" % (permission,), "write true or false")
        out["webrtc"] = {"permission": permission, "stun": list(stun), "stun_port": _number("webrtc.stun_port", wanted.get("stun_port")) if stun else None}
    udp_stun = case.get("udp_stun", [])
    if not isinstance(udp_stun, list) or not all(isinstance(server, str) and server for server in udp_stun):
        raise _refuse("udp_stun", "is %r" % (udp_stun,), "write a list of \"ip:port\" or \"[ip]:port\" strings")
    out["udp_stun"] = list(udp_stun)
    prefs = case.get("prefs", {})
    if not isinstance(prefs, dict) or not all(isinstance(k, str) and isinstance(v, (bool, int, str)) for k, v in prefs.items()):
        raise _refuse("prefs", "is not an object of names and values", "use booleans, whole numbers and strings")
    out["prefs"] = dict(prefs)
    for key in ("ca_bundle", "geoip_mmdb", "declaration"):
        value = case.get(key)
        if value is not None and not isinstance(value, str):
            raise _refuse(key, "is %r" % (value,), "write a string or null")
        out[key] = value
    if "seed" in case:
        out["seed"] = _number("seed", case["seed"], 0)
    if case.get("site_log") is not None and not isinstance(case["site_log"], str):
        raise _refuse("site_log", "is %r" % (case["site_log"],), "write the path of the log of the lab's sites, or leave it out")
    out["site_log"] = case.get("site_log")
    if side == "retail" and out["declaration"] is not None:
        raise _refuse("declaration", "is for ours only (retail has no declaration)", "leave it out of the retail case")
    if side == "retail" and out["udp_stun"]:
        raise _refuse("udp_stun", "is for ours only (the retail browser is given nothing)", "leave it out of the retail case")
    return out


def effective_prefs(case: Dict[str, Any]) -> Dict[str, Any]:
    """The prefs both browsers get: the case's own, the HTTP/3 pref (the lab's root is a third-party root, ``HTTP3_PREFS``) and the media prefs when the case asks WebRTC with the permission (a pref of the case wins)."""
    prefs = dict(case["prefs"])
    for name, value in HTTP3_PREFS.items():
        prefs.setdefault(name, value)
    if case["webrtc"] is not None and case["webrtc"]["permission"]:
        for name, value in MEDIA_PREFS.items():
            prefs.setdefault(name, value)
    return dict(sorted(prefs.items()))


def side_prefs(side: str, case: Dict[str, Any]) -> Dict[str, Any]:
    """The prefs set on ``side`` beyond the defaults of the retail build: ``effective_prefs`` for both, and for the retail one also ``RETAIL_RESTORED_PREFS`` (what Marionette's recommended prefs changed, put back; a pref of the case wins)."""
    prefs = dict(effective_prefs(case))
    if side == "retail":
        for name, value in RETAIL_RESTORED_PREFS.items():
            prefs.setdefault(name, value)
    return dict(sorted(prefs.items()))


def cell_environment(case: Dict[str, Any], side: str, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The environment of the process of the core (ours): the variables of the case put in, and a declaration inherited from the caller taken out unless the case makes one."""
    env = {k: v for k, v in dict(os.environ if base is None else base).items() if k != core_environment.WEBRTC_NETWORK}
    if side == "retail":
        return env
    if case["ca_bundle"]:
        env[CA_BUNDLE_VARIABLE] = case["ca_bundle"]
    if case["geoip_mmdb"]:
        env[core_environment.GEOIP_MMDB] = case["geoip_mmdb"]
    if case["declaration"] is not None:
        env[core_environment.WEBRTC_NETWORK] = case["declaration"]
    return env


# ---------------------------------------------------------------------------------------------------------------------------------------------- the roads

def proxy_server(road: Dict[str, Any]) -> str:
    return "%s://%s:%d" % (road["kind"], road["host"], road["port"])


def ours_proxy(road: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The ``proxy`` argument of the wrapper (and of ``new_context``) for a road: None for a direct one."""
    if road["kind"] == ROAD_DIRECT:
        return None
    out = {"server": proxy_server(road)}
    if "user" in road:
        out.update({"username": road["user"], "password": road["password"]})
    return out


def retail_road_prefs(road: Dict[str, Any]) -> Dict[str, Any]:
    """The prefs that give the retail browser a road (diagnosis only): what a user's proxy settings write. A road with credentials has no such prefs: ``RoadUnsupported``."""
    kind = road["kind"]
    if kind == ROAD_DIRECT:
        return {"network.proxy.type": 0}
    if "user" in road:
        raise RoadUnsupported("the retail browser cannot be given the credentials of a proxy by its prefs (a proxy password is asked in a dialog)")
    if kind == "http":
        return {"network.proxy.type": 1, "network.proxy.http": road["host"], "network.proxy.http_port": road["port"], "network.proxy.ssl": road["host"], "network.proxy.ssl_port": road["port"]}
    if kind == "https":
        script = 'function FindProxyForURL(url, host) { return "HTTPS %s:%d"; }' % (road["host"], road["port"])
        return {"network.proxy.type": 2, "network.proxy.autoconfig_url": "data:text/javascript," + urllib.parse.quote(script)}
    return {"network.proxy.type": 1, "network.proxy.socks": road["host"], "network.proxy.socks_port": road["port"],
            "network.proxy.socks_version": 5 if kind == "socks5" else 4, "network.proxy.socks_remote_dns": True}


def road_record(road: Dict[str, Any]) -> Dict[str, Any]:
    """What the output says of a road: its kind, host and port; never the credentials."""
    return {k: v for k, v in road.items() if k in ("kind", "host", "port")}


# ---------------------------------------------------------------------------------------------------------------------------------------------- the addresses of a visit

def destination_netloc(case: Dict[str, Any], dest: str) -> str:
    if dest == HINT_DESTINATION:
        host, port = services.HINT_HOST, case["hint_port"]
    else:
        host, port = lab.destination_host(dest), case["site_port"]
    return host if port == services.HTTPS_PORT else "%s:%d" % (host, port)


def visit_url(case: Dict[str, Any], dest: str, n: int) -> str:
    """The address of the visit ``n`` of ``dest``: ``?v=n`` keeps it out of the cache of the browser."""
    return urllib.parse.urlunsplit(("https", destination_netloc(case, dest), services.FAMILY_PATH, "v=%d" % n, ""))


def stun_servers(webrtc: Dict[str, Any]) -> List[str]:
    """The ``urls`` of the ICE servers a case asks: the name of the lab's STUN, and its IPv4 and IPv6 literals, at the port of the case."""
    hosts = {"name": services.STUN_HOST, "lit4": services.STUN4, "lit6": "[%s]" % services.STUN6}
    return ["stun:%s:%d" % (hosts[kind], webrtc["stun_port"]) for kind in webrtc["stun"]]


def exit_stun_servers(port: int) -> List[str]:
    """The ``udp_stun_servers`` of the launch of ours in an e1 cell: the lab's STUN over IPv4 (``ip:port``) and over IPv6 (``[ip]:port``), at ``port``. The core writes them to
    ``stealthfox.network.exit_stun_servers``, from where the engine observes the IPv4 and the IPv6 address of the exit."""
    return ["%s:%d" % (services.STUN4, port), "[%s]:%d" % (services.STUN6, port)]


def error_code(text: Optional[str]) -> Optional[str]:
    """The code of Firefox's error page in an ``about:neterror`` or ``about:certerror`` address (or in a message that holds one), None when there is none."""
    match = re.search(r"about:(?:net|cert)error\S*", text or "")
    if match is None:
        return None
    found = urllib.parse.parse_qs(urllib.parse.urlsplit(match.group(0).rstrip('"\'.,;)')).query).get("e")
    return found[0] if found else "unknown"


def error_name(text: Optional[str]) -> Optional[str]:
    """The name Mozilla gives a failed navigation in a message with no error page (``NS_ERROR_UNKNOWN_HOST``, ``NS_ERROR_CONNECTION_REFUSED``), None when there is none."""
    match = re.search(r"\bNS_ERROR_[A-Z0-9_]+", text or "")
    return match.group(0) if match else None


_NUMBERS_AND_COLONS = re.compile(r"[0-9A-Fa-f:.]{3,}")


def _is_address(token: str) -> bool:
    for candidate in (token, token.rsplit(":", 1)[0] if token.count(":") == 1 and "." in token else token, token.strip(":.")):
        try:
            ipaddress.ip_address(candidate)
            return True
        except ValueError:
            continue
    return False


def redact(text: str, limit: int = 400) -> str:
    """``text`` without any IP address (each becomes ``<address>``) and cut to ``limit``: an error never carries an address into the output."""
    return _NUMBERS_AND_COLONS.sub(lambda m: "<address>" if _is_address(m.group(0)) else m.group(0), text)[:limit]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the script of the page

#: The attribute of the document where the script of the page leaves its answer for the retail side.
ANSWER_ATTRIBUTE = "data-cell-out"

def call_text(code: str) -> str:
    """The expression that runs ``code`` (a JavaScript expression) in the page and gives its value as the text of a JSON object ``{ok, value | error}``: the same text on every side."""
    return ("(function () { try { var value = (" + code + "); return JSON.stringify({ok: true, value: value === undefined ? null : value}); } "
            "catch (failure) { return JSON.stringify({ok: false, error: String(failure)}); } })()")


def injection_source(code: str) -> str:
    """The text of the script element that runs ``code`` in the page's own world and leaves its answer in an attribute of the document (the retail side reads it back from the sandbox)."""
    return "document.documentElement.setAttribute('%s', %s);" % (ANSWER_ATTRIBUTE, call_text(code))


#: The Marionette script of the retail side: a script element in the document runs the source in the page's world, and the sandbox reads the attribute it wrote (and removes it).
PAGE_WORLD_JS = """
const [source, attribute] = arguments;
const element = document.createElement('script');
element.textContent = source;
document.documentElement.appendChild(element);
element.remove();
const out = document.documentElement.getAttribute(attribute);
document.documentElement.removeAttribute(attribute);
return out;
"""

#: What a visit reads: the body of the document (the echo answers JSON as text/plain), the address of the document, and the protocol the browser says it used for the navigation.
READ_JS = ("({uri: document.documentURI, text: document.body ? document.body.innerText : '', "
           "hop: (function () { var entry = performance.getEntriesByType('navigation')[0]; return entry ? entry.nextHopProtocol : null; })()})")
SESSION_JS = "({timezone: Intl.DateTimeFormat().resolvedOptions().timeZone, language: navigator.language, languages: Array.from(navigator.languages)})"
WEBRTC_READ_JS = "window.__cellRtc || null"

_WEBRTC_START = """(function (cfg) {
  var state = {done: false, gathering: 'new', candidates: [], gum: null, error: null};
  window.__cellRtc = state;
  var gather = function () {
    var pc = new RTCPeerConnection({iceServers: cfg.servers.map(function (url) { return {urls: url}; })});
    window.__cellPc = pc;
    pc.createDataChannel('cell');
    pc.addEventListener('icecandidate', function (event) {
      if (event.candidate && event.candidate.candidate) { state.candidates.push(event.candidate.candidate); }
    });
    pc.addEventListener('icegatheringstatechange', function () {
      state.gathering = pc.iceGatheringState;
      if (pc.iceGatheringState === 'complete') { state.done = true; }
    });
    return pc.createOffer().then(function (offer) { return pc.setLocalDescription(offer); });
  };
  var begin = cfg.permission
    ? Promise.resolve().then(function () { return navigator.mediaDevices.getUserMedia({audio: true}); }).then(
        function (stream) { window.__cellStream = stream; state.gum = 'granted'; },
        function (failure) { state.gum = 'error:' + (failure && failure.name ? failure.name : 'unknown'); })
    : Promise.resolve();
  begin.then(gather).catch(function (failure) {
    state.error = String(failure && failure.name ? failure.name + ': ' + failure.message : failure);
    state.done = true;
  });
  return null;
})(%s)"""


def webrtc_start_js(servers: Sequence[str], permission: bool) -> str:
    """The script that starts the measurement: with ``permission``, ``getUserMedia({audio: true})`` first; then an ``RTCPeerConnection`` with the ICE servers, a data channel, an offer, and the gathering
    that ends at the event ``icegatheringstatechange`` to ``complete`` (no timer of the page). The state is kept in ``window.__cellRtc`` and read by ``WEBRTC_READ_JS``."""
    return _WEBRTC_START % json.dumps({"servers": list(servers), "permission": bool(permission)})


def unwrap(raw: Optional[str]) -> Any:
    """The value of an answer of ``call_text``; a ``CellScriptError`` when there is none or the script threw."""
    if raw is None:
        raise CellScriptError("the page gave no answer: the document refused the script")
    answer = json.loads(raw)
    if not answer.get("ok"):
        raise CellScriptError("the script threw in the page: %s" % answer.get("error"))
    return answer.get("value")


# ---------------------------------------------------------------------------------------------------------------------------------------------- the tabs

class Tab:
    """What the measurement needs of a page, on any side. ``goto`` returns None, or the text of the error the navigation ended with."""

    def goto(self, url: str) -> Optional[str]:
        raise NotImplementedError

    def current_url(self) -> Optional[str]:
        raise NotImplementedError

    def page_eval(self, code: str) -> Any:
        """The value of a JavaScript expression in the page's own world (a JSON-able value)."""
        raise NotImplementedError

    def pause(self) -> None:
        """The step between two looks of a wait with a deadline."""
        raise NotImplementedError


class OursTab(Tab):
    """A page of the wrapper's client (in process or remote)."""

    def __init__(self, page: Any) -> None:
        self.page = page

    def goto(self, url: str) -> Optional[str]:
        try:
            self.page.goto(url, wait_until="load", timeout=GOTO_MS)
        except Exception as failure:      # noqa: BLE001  a navigation that ended on an error page is an outcome of the visit, with its words
            return str(failure)
        return None

    def current_url(self) -> Optional[str]:
        try:
            return self.page.url
        except Exception:      # noqa: BLE001  the address of a page that could not be read is a missing reading
            return None

    def page_eval(self, code: str) -> Any:
        return unwrap(self.page.evaluate("() => " + call_text(code)))

    def pause(self) -> None:
        self.page.wait_for_timeout(PAUSE_MS)


#: The chrome script that imports a certificate as a root trusted for TLS sites (``nsIX509CertDB.addCertFromBase64``).
TRUST_ROOT_JS = """
const [base64] = arguments;
const database = Cc["@mozilla.org/security/x509certdb;1"].getService(Ci.nsIX509CertDB);
database.addCertFromBase64(base64, "C,,");
return JSON.stringify({ok: true});
"""


def pem_bodies(text: str) -> List[str]:
    """The base64 body of each certificate of a PEM text, on one line."""
    return ["".join(block.split()) for block in re.findall(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", text, re.S)]


class CellRetailSession(retail.RetailSession):
    """The retail session of the twins with two things more: the prefs of the case in its profile, and the capabilities of the Marionette session (``acceptInsecureCerts``). The launch is that of
    ``RetailSession.__enter__`` (the same command line, display and profile); the session is closed by its ``__exit__``, with the whole tree."""

    def __init__(self, executable: str, prefs: Dict[str, Any], capabilities: Dict[str, Any], trusted_ca: Optional[str] = None) -> None:
        super().__init__(executable, 1.0)
        self.prefs, self.capabilities, self.trusted_ca = dict(prefs), dict(capabilities), trusted_ca

    def __enter__(self) -> "CellRetailSession":
        import webfont_probe

        try:
            self._profile = tempfile.mkdtemp(prefix="invpw-retail-")
            prefs = dict(retail.PROFILE_PREFS)
            prefs["layout.css.devPixelsPerPx"] = str(self.dpr)
            prefs.update(self.prefs)
            Path(self._profile, "user.js").write_text("".join("user_pref(%s, %s);\n" % (json.dumps(k), json.dumps(v)) for k, v in sorted(prefs.items())), encoding="utf-8")
            self._display = OwnDisplay().__enter__()
            env = self._display.environ(dict(os.environ, MOZ_REMOTE_ALLOW_SYSTEM_ACCESS="1", MOZ_CRASHREPORTER_DISABLE="1"))
            self._process = subprocess.Popen([self.executable, "-no-remote", "-profile", self._profile] + MARIONETTE_ARGS + ["about:blank"], env=env,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            port = webfont_probe.marionette_active_port(Path(self._profile), timeout=120)
            self._marionette = webfont_probe._Marionette(port)
            self._marionette.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": self.capabilities}})
            if self.trusted_ca:
                self.trust_roots(self.trusted_ca)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self


    def trust_roots(self, bundle: str) -> None:
        """Imports each certificate of the PEM file ``bundle`` as a trusted root of the profile (trust ``C,,``), from chrome scope, before the first visit: the browser of a user who installed a root."""
        for body in pem_bodies(Path(bundle).read_text(encoding="ascii")):
            self.call("chrome", "WebDriver:ExecuteScript", {"script": TRUST_ROOT_JS, "args": [body]})

    @property
    def profile_directory(self) -> Path:
        """The profile directory of the session (it exists from ``__enter__`` to ``__exit__``)."""
        if self._profile is None:
            raise RuntimeError("the retail session has no profile: it is not open")
        return Path(self._profile)


def prepare_trust_model(executable: str, bundle: str, model: Path) -> Path:
    """The model of a profile that trusts the CA of the lab: a retail Firefox is started on a new profile, ``trust_roots`` imports the certificates of ``bundle`` (the function the retail cells use), the files of
    ``TRUST_DATABASE_FILES`` are copied into ``model`` and the browser is closed with its whole tree. Ours has no Marionette: it receives these files. A file the browser did not write is a ``RuntimeError``, never an empty model."""
    model.mkdir(parents=True, exist_ok=True)
    with CellRetailSession(executable, {}, {}, bundle) as session:
        for name in TRUST_DATABASE_FILES:
            source = session.profile_directory / name
            if not source.is_file():
                raise RuntimeError("the retail browser that imported the roots of %s wrote no %s in its profile: there is no database of roots to give ours" % (Path(bundle).name, name))
            shutil.copyfile(source, model / name)
    return model


def copy_trust_model(model: Path, profile: Path) -> Path:
    """A new profile directory of ours: the files of the model, and nothing else (the core writes the rest, and the seed of the case stays the one given: the directory has no record of another)."""
    profile.mkdir(parents=True, exist_ok=True)
    for name in TRUST_DATABASE_FILES:
        shutil.copyfile(model / name, profile / name)
    return profile


class RetailTab(Tab):
    """The retail page, through Marionette (``RetailDriver``)."""

    def __init__(self, session: retail.RetailSession) -> None:
        self.session = session
        self.driver = retail.RetailDriver(session)

    def goto(self, url: str) -> Optional[str]:
        try:
            self.driver.goto(url)
        except (RuntimeError, OSError) as failure:      # Marionette answers a navigation that ended on an error page with an error that names it
            return str(failure)
        return None

    def current_url(self) -> Optional[str]:
        try:
            return self.driver.eval("document.documentURI")
        except (RuntimeError, OSError):
            return None

    def page_eval(self, code: str) -> Any:
        raw = self.session.call("content", "WebDriver:ExecuteScript", {"script": PAGE_WORLD_JS, "args": [injection_source(code), ANSWER_ATTRIBUTE]})["value"]
        return unwrap(raw)

    def pause(self) -> None:
        self.driver.wait_for_timeout(PAUSE_MS)


# ---------------------------------------------------------------------------------------------------------------------------------------------- what a visit reads

def read_page(state: Any) -> Dict[str, Any]:
    """From what ``READ_JS`` answered: ``family`` (4 or 6), ``protocol`` (the echo's own word) and ``next_hop``; a field the page did not give is ``unmeasured``. Raises ``ValueError`` when the
    body of the document is not the echo's answer."""
    state = state if isinstance(state, dict) else {}
    body = json.loads(str(state.get("text") or ""))
    family = body.get("family") if isinstance(body, dict) else None
    if family not in (4, 6):
        raise ValueError("the body of the document has no family")
    protocol = body.get("protocol")
    hop = state.get("hop")
    return {"family": family, "protocol": protocol if isinstance(protocol, str) and protocol else UNMEASURED, "next_hop": hop if isinstance(hop, str) and hop else UNMEASURED}


def visit_row(context: str, dest: str, n: int, outcome: str, read: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A visit of the output. ``quic`` is None unless the visit was made by ``visit_until_quic``: then what the log of the sites says of it (``quic_reading``)."""
    read = read or {}
    return {"context": context, "dest": dest, "n": n, "outcome": outcome, "family": read.get("family"), "protocol": read.get("protocol"), "next_hop": read.get("next_hop"), "quic": None}


def settle(tab: Tab) -> None:
    """After a navigation that failed, until the browser has put the page of the error in the tab (the event the next navigation must not interrupt: it is "interrupted by another navigation" and ends
    in NS_BINDING_ABORTED), or the deadline. The page may also have none (a refused navigation that left the page where it was)."""
    wait_until(lambda: error_code(tab.current_url()) is not None, SETTLE_DEADLINE_S, tab.pause)


def read_visit(tab: Tab, context: str, dest: str, n: int, url: str, errors: List[str]) -> Dict[str, Any]:
    """One visit: the navigation, and then either the code of the error page or what the document says."""
    problem = tab.goto(url)
    code = error_code(tab.current_url()) or error_code(problem)
    if code is not None:
        settle(tab)
        return visit_row(context, dest, n, "error:" + code)
    name = error_name(problem)
    if name is not None:
        settle(tab)
        return visit_row(context, dest, n, "error:" + name)
    limit = navigation_timeout(problem)
    if limit is not None:
        errors.append("visit %s/%s/%d: the navigation did not end within its limit of %d ms" % (context, dest, n, limit))
        settle(tab)
        return visit_row(context, dest, n, "error:timeout")
    if problem is not None:
        settle(tab)
        errors.append("visit %s/%s/%d: the navigation failed with no error page and no NS_ERROR name to read: %s" % (context, dest, n, redact(problem)))
        return visit_row(context, dest, n, UNMEASURED)
    try:
        return visit_row(context, dest, n, OUTCOME_OK, read_page(tab.page_eval(READ_JS)))
    except (ValueError, CellScriptError, RuntimeError, OSError) as failure:
        errors.append("visit %s/%s/%d: the document could not be read: %s: %s" % (context, dest, n, type(failure).__name__, redact(str(failure))))
        return visit_row(context, dest, n, UNMEASURED)


def navigation_timeout(text: Optional[str]) -> Optional[int]:
    """The limit in milliseconds of a navigation that ended with ``Timeout <N>ms exceeded`` (Playwright's own words), None when it did not."""
    match = re.search(r"Timeout ([0-9]+)ms exceeded", text or "")
    return int(match.group(1)) if match else None


def another_visit(seen: Sequence[Tuple[str, Optional[str]]], budget: int) -> bool:
    """Whether a destination gets one more visit. ``seen`` is the (outcome, protocol) of its visits so far, ``budget`` the most visits it may have. It stops at an outcome that is not ``ok`` (a refusal
    does not change by itself), at the budget, and one visit after the first that read HTTP/3 (the confirmation)."""
    if len(seen) >= budget or seen[-1][0] != OUTCOME_OK:
        return False
    protocols = [protocol for _, protocol in seen]
    if H3 in protocols:
        return len(protocols) < protocols.index(H3) + 2
    return True


def log_mark(path: Path) -> int:
    """The number of the last event in the log of the lab's sites (``seq``; 0 for none): what happened after it happened after now."""
    return max([int(r.get("seq", 0)) for r in lab.read_jsonl(path)] or [0])


def quic_target(case: Dict[str, Any], dest: str) -> Tuple[Optional[str], int]:
    """``(the name the QUIC handshake of ``dest`` carries, the port of the site)``: the name is None for a literal (no server name is sent for an address)."""
    if dest == HINT_DESTINATION:
        return services.HINT_HOST, case["hint_port"]
    return (lab.NAMES.get(dest), case["site_port"])


def _quic_host(wanted: Optional[str], seen: Any) -> bool:
    """Whether the name a record carries is the one wanted: the server name of a handshake, or the ``:authority`` of a request (it has the port after the name when the port is not 443); any name for a literal."""
    return wanted is None or seen in (wanted, "") or str(seen).startswith(wanted + ":")


def quic_handshake(records: Sequence[Dict[str, Any]], mark: int, host: Optional[str], port: int) -> Optional[Dict[str, Any]]:
    """The first record of a site after ``mark`` that says a QUIC connection of the client reached the port (a handshake or a request over the transport ``quic``), for that name when there is one."""
    for r in records:
        if (int(r.get("seq", 0)) > mark and r.get("service") in ("site", "hint") and r.get("transport") == "quic" and r.get("event") in ("handshake", "request") and r.get("port") == port
                and _quic_host(host, r.get("host"))):
            return r
    return None


def quic_request(records: Sequence[Dict[str, Any]], mark: int, host: Optional[str], port: int, n: int) -> Optional[Dict[str, Any]]:
    """The record of the site that says the page of the visit ``n`` was served over QUIC: a ``request`` over the transport ``quic`` after ``mark``, at the port, for the path of the echo and the query
    ``?v=n`` the visit asked (the log of the sites records the query of each request, ``_dualstack_services`` ``_answer``), for that name when there is one (a literal has none: the port says which site)."""
    for r in records:
        if (int(r.get("seq", 0)) > mark and r.get("service") in ("site", "hint") and r.get("transport") == "quic" and r.get("event") == "request" and r.get("port") == port
                and r.get("path") == services.FAMILY_PATH and r.get("query") == "?v=%d" % n and _quic_host(host, r.get("host"))):
            return r
    return None


def quic_reading(records: Sequence[Dict[str, Any]], first_mark: int, mark: int, host: Optional[str], port: int, n: int) -> Dict[str, Any]:
    """What the log says of the visit ``n`` (made after ``mark``; ``first_mark`` is the mark before the first visit of the destination): ``request`` (the page was served over QUIC), ``family`` of that request,
    ``handshake`` (a QUIC connection of the client reached the port since the first visit), ``deadline`` (False here: ``visit_until_quic`` sets it on the visit the deadline ended)."""
    served = quic_request(records, mark, host, port, n)
    return {"request": served is not None, "family": served.get("family") if served else None, "handshake": quic_handshake(records, first_mark, host, port) is not None, "deadline": False}


def visit_until_quic(tab: Tab, case: Dict[str, Any], record: Dict[str, Any], context: str, dest: str, clock: Callable[[], float] = time.monotonic) -> None:
    """The visits of a destination on a network that carries UDP: after the first, one more visit, again and again, until the log of the sites records a REQUEST of the page of the visit over QUIC (the
    browser uses QUIC for a destination only once it has the Alt-Svc in its map and the background QUIC connection is up: the event is the use of QUIC, not the handshake of the connection), then one visit more to confirm.
    A visit is the stimulus, no pause between two visits, and the visits are not counted (``h3_visits`` only says that the workload looks for HTTP/3). ``QUIC_DEADLINE_S`` from the end of the first visit ends only a hang:
    the last visit then says ``deadline`` and the destination reads ``no-h3``. A visit that is not ``ok`` ends it at once (a refusal does not change by itself)."""
    host, port = quic_target(case, dest)
    path = Path(case["site_log"])
    first_mark = log_mark(path)
    rows: List[Dict[str, Any]] = []

    def visit() -> Dict[str, Any]:
        n = len(rows) + 1
        mark = log_mark(path)
        row = read_visit(tab, context, dest, n, visit_url(case, dest, n), record["errors"])
        row["quic"] = quic_reading(lab.read_jsonl(path), first_mark, mark, host, port, n) if row["outcome"] == OUTCOME_OK else None
        rows.append(row)
        record["visits"].append(row)
        return row

    def over() -> bool:
        row = visit()
        return row["quic"] is None or row["quic"]["request"]

    if not over():
        wait_until(over, QUIC_DEADLINE_S, lambda: None, clock)
    last = rows[-1]
    if last["quic"] is None:
        return
    if last["quic"]["request"]:
        visit()
    else:
        last["quic"]["deadline"] = True


def visit_destination(tab: Tab, case: Dict[str, Any], record: Dict[str, Any], context: str, dest: str, clock: Callable[[], float] = time.monotonic) -> None:
    """The visits of one destination. Where UDP reaches the site (``quic_road``), the log of the sites is there and the workload looks for HTTP/3 (``h3_visits`` > 0): ``visit_until_quic``, the event decides.
    Otherwise (a network that carries no UDP: the event cannot come) the visits of the budget ``1 + h3_visits``, the confirmation after the first h3 being ``another_visit``."""
    if case["site_log"] and case["quic_road"] and case["h3_visits"] > 0:
        visit_until_quic(tab, case, record, context, dest, clock)
        return
    seen: List[Tuple[str, Optional[str]]] = []
    budget = 1 + case["h3_visits"]
    while True:
        n = len(seen) + 1
        row = read_visit(tab, context, dest, n, visit_url(case, dest, n), record["errors"])
        seen.append((row["outcome"], row["protocol"]))
        record["visits"].append(row)
        if not another_visit(seen, budget):
            return


# ---------------------------------------------------------------------------------------------------------------------------------------------- what WebRTC reads

def _numbered(address: str, prefix: int) -> Any:
    return ipaddress.ip_network((address, prefix))


#: The addresses of the lab that are private: RFC 1918, the shared space of carriers, link-local and unique-local. Built from numbers, as the plan is.
PRIVATE_NETWORKS = (_numbered(lab.v4(10, 0, 0, 0), 8), _numbered(lab.v4(172, 16, 0, 0), 12), _numbered(lab.v4(192, 168, 0, 0), 16), _numbered(lab.v4(100, 64, 0, 0), 10),
                    _numbered(lab.v4(169, 254, 0, 0), 16), _numbered(lab.v6(0xFC00, 0, 0, 0, 0, 0, 0, 0), 7), _numbered(lab.v6(0xFE80, 0, 0, 0, 0, 0, 0, 0), 10))


def plan_names() -> Dict[Any, str]:
    """``{address: name}`` for the addresses of the lab's plan: the LAN addresses of each client (``<client>.lan4``, ``<client>.lan6``) and the WAN addresses of each router (``<router>.wan4``, ``<router>.wan6``)."""
    names: Dict[Any, str] = {}
    for c in lab.CLIENTS:
        for suffix, leg in (("lan4", c.v4), ("lan6", c.v6)):
            if leg is not None:
                names.setdefault(ipaddress.ip_address(leg.client), "%s.%s" % (c.label, suffix))
    for r in lab.ROUTERS:
        for suffix, leg in (("wan4", r.wan4), ("wan6", r.wan6)):
            if leg is not None:
                names.setdefault(ipaddress.ip_address(leg.client), "%s.%s" % (r.label, suffix))
    return names


def address_class(address: str, names: Optional[Dict[Any, str]] = None) -> str:
    """``mdns`` for a ``.local`` name, the name the plan gives the address, ``private`` for any other private address, ``other`` for the rest (public addresses outside the plan, loopback, unspecified)."""
    if address.lower().endswith(".local"):
        return "mdns"
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return "other"
    named = (plan_names() if names is None else names).get(parsed)
    if named is not None:
        return named
    return "private" if any(parsed.version == net.version and parsed in net for net in PRIVATE_NETWORKS) else "other"


def parse_candidate(line: str) -> Optional[Dict[str, Any]]:
    """The fields of an ICE candidate line (``candidate:<foundation> <component> <protocol> <priority> <address> <port> typ <type> [raddr <address> rport <port>] ...``), or None when it is not one.
    The address is kept for the relations and the class; it is never written to the output."""
    parts = line.strip().removeprefix("a=").removeprefix("candidate:").split()
    if len(parts) < 8 or parts[6] != "typ" or not parts[5].isdigit():
        return None
    out: Dict[str, Any] = {"type": parts[7], "protocol": parts[2].lower(), "address": parts[4], "port": int(parts[5]), "related_address": None, "related_port": None}
    for key, value in zip(parts[8:], parts[9:]):
        if key == "raddr":
            out["related_address"] = value
        elif key == "rport" and value.isdigit():
            out["related_port"] = int(value)
    return out


def _family(address: str) -> Optional[int]:
    try:
        return ipaddress.ip_address(address.split("%", 1)[0]).version
    except ValueError:
        return None      # a name (mDNS) has no family a page can read


def describe_candidate(parsed: Dict[str, Any], names: Optional[Dict[Any, str]] = None) -> Dict[str, Any]:
    return {"type": parsed["type"], "protocol": parsed["protocol"], "family": _family(parsed["address"]), "port": parsed["port"], "related_port": parsed["related_port"],
            "address_class": address_class(parsed["address"], names)}


def _same_address(a: str, b: str) -> bool:
    try:
        return ipaddress.ip_address(a) == ipaddress.ip_address(b)
    except ValueError:
        return False      # two names are not known to be one address


def public_addresses(clients: Optional[Sequence[Any]] = None) -> Dict[int, Any]:
    """``{family: {address}}``: the addresses a server of the lab sees of a client over each family (``Client.exit_address``: the router's WAN address for IPv4 behind NAT44, the client's own address for
    IPv6, which the lab routes without translation). It is the public address of the family that the lab knows, and the one a page can compare a host candidate with."""
    out: Dict[int, Any] = {4: set(), 6: set()}
    for c in lab.CLIENTS if clients is None else clients:
        for family in (4, 6):
            address = c.exit_address(family)
            if address is not None:
                out[family].add(ipaddress.ip_address(address))
    return out


def _is_public(address: str, public: Dict[int, Any]) -> bool:
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    return parsed in public[parsed.version]


def relations_of(parsed: Sequence[Dict[str, Any]], public: Optional[Dict[int, Any]] = None) -> Dict[str, Any]:
    """What the candidates say of each other, without an address: for each server-reflexive candidate, whether a host candidate has the same address and port; whether the UDP host candidates
    of the two families have consecutive ports (None when a family has none to compare); for each family (``v4``, ``v6``) whether the host candidates are at the public address of that family
    (``public_addresses``: True when all are, False when one is not, None when there is no host candidate with an address, a name having none) and whether there is a server-reflexive candidate."""
    public = public_addresses() if public is None else public
    hosts = [c for c in parsed if c["type"] == "host"]
    reflexive = [{"family": _family(c["address"]), "protocol": c["protocol"],
                  "matches_host": any(_same_address(c["address"], h["address"]) and c["port"] == h["port"] for h in hosts)} for c in parsed if c["type"] == "srflx"]
    ports = {family: [h["port"] for h in hosts if h["protocol"] == "udp" and _family(h["address"]) == family] for family in (4, 6)}
    consecutive: Optional[bool] = None
    if ports[4] and ports[6]:
        consecutive = any(abs(a - b) == 1 for a in ports[4] for b in ports[6])
    host_is_public: Dict[str, Optional[bool]] = {}
    for family in (4, 6):
        addresses = [h["address"] for h in hosts if _family(h["address"]) == family]
        host_is_public["v%d" % family] = all(_is_public(a, public) for a in addresses) if addresses else None
    return {"srflx_matches_host": reflexive, "host_udp_ports_consecutive": consecutive, "host_is_public": host_is_public,
            "has_srflx": {"v%d" % family: any(r["family"] == family for r in reflexive) for family in (4, 6)}}


def webrtc_unmeasured(permission: bool) -> Dict[str, Any]:
    return {"permission": permission, "gathering": UNMEASURED, "candidates": [], "relations": relations_of([]), "get_user_media": None}


def webrtc_result(state: Dict[str, Any], permission: bool, errors: List[str]) -> Dict[str, Any]:
    """The ``webrtc`` of the output from the state the page kept (``window.__cellRtc``)."""
    parsed: List[Dict[str, Any]] = []
    unreadable = 0
    for line in state.get("candidates") or []:
        found = parse_candidate(str(line))
        if found is None:
            unreadable += 1
        else:
            parsed.append(found)
    if unreadable:
        errors.append("webrtc: %d candidate lines are not ICE candidates" % unreadable)
    if state.get("error"):
        errors.append("webrtc: the page said %s" % redact(str(state["error"])))
    names = plan_names()
    return {"permission": permission, "gathering": state.get("gathering") or UNMEASURED, "candidates": [describe_candidate(c, names) for c in parsed],
            "relations": relations_of(parsed), "get_user_media": state.get("gum") if permission else None}


# ---------------------------------------------------------------------------------------------------------------------------------------------- the measurement

def new_record(side: str, name: str) -> Dict[str, Any]:
    return {"side": side, "case": name, "prefs_that_differ": {}, "tls": TLS_RETAIL if side == "retail" else TLS_OURS, "launch": {"ok": False, "error": None},
            "visits": [], "webrtc": None, "session": None, "errors": [], "road": None, "declaration": None}


def error_of(failure: BaseException) -> Dict[str, str]:
    return {"class": type(failure).__name__, "message": redact(str(failure))}


def safe_eval(tab: Tab, code: str) -> Tuple[Any, Optional[str]]:
    """``(value, None)``, or ``(None, the words of the failure)``: a script that did not run is a missing reading, never a value."""
    try:
        return tab.page_eval(code), None
    except Exception as failure:      # noqa: BLE001  the reading is recorded as missing, with the words
        return None, "%s: %s" % (type(failure).__name__, redact(str(failure)))


def measure_session(tab: Tab, record: Dict[str, Any]) -> None:
    value, problem = safe_eval(tab, SESSION_JS)
    if problem is not None or not isinstance(value, dict):
        record["session"] = {"timezone": UNMEASURED, "language": UNMEASURED, "languages": UNMEASURED}
        record["errors"].append("session: not read: %s" % (problem or "the page answered %s" % type(value).__name__))
        return
    record["session"] = {"timezone": value.get("timezone") or UNMEASURED, "language": value.get("language") or UNMEASURED, "languages": value.get("languages") or UNMEASURED}


def measure_webrtc(tab: Tab, case: Dict[str, Any], record: Dict[str, Any]) -> None:
    """WebRTC on the document of the first destination the default context reached (the visit 0 of it)."""
    wanted = case["webrtc"]
    result = record["webrtc"] = webrtc_unmeasured(wanted["permission"])
    reached = [row["dest"] for row in record["visits"] if row["context"] == DEFAULT_CONTEXT and row["outcome"] == OUTCOME_OK]
    if not reached:
        record["errors"].append("webrtc: no destination of the default context was reached, so no secure document to run on")
        return
    problem = tab.goto(visit_url(case, reached[0], WEBRTC_VISIT))
    if problem is not None:
        record["errors"].append("webrtc: the document did not load: %s" % redact(problem))
        return
    _, problem = safe_eval(tab, webrtc_start_js(stun_servers(wanted), wanted["permission"]))
    if problem is not None:
        record["errors"].append("webrtc: the measurement did not start: %s" % problem)
        return
    seen: Dict[str, Any] = {}

    def gathered() -> bool:
        state, failure = safe_eval(tab, WEBRTC_READ_JS)
        seen["state"], seen["failure"] = state, failure
        return isinstance(state, dict) and bool(state.get("done"))

    finished = wait_until(gathered, WEBRTC_DEADLINE_S, tab.pause)
    state = seen.get("state")
    if not isinstance(state, dict):
        record["errors"].append("webrtc: the state of the gathering could not be read: %s" % (seen.get("failure") or "the page kept none"))
        return
    result.update(webrtc_result(state, wanted["permission"], record["errors"]))
    if not finished:
        record["errors"].append("webrtc: the gathering did not reach 'complete' before the deadline (last state: %s)" % result["gathering"])


def measure_tabs(opened: "Opened", case: Dict[str, Any], record: Dict[str, Any]) -> None:
    if case["session"]:
        measure_session(opened.default, record)
    for dest in case["destinations"]:
        visit_destination(opened.default, case, record, DEFAULT_CONTEXT, dest)
    for context in case["contexts"]:
        tab = opened.new_tab(context["road"])
        for dest in context["destinations"]:
            visit_destination(tab, case, record, context["name"], dest)
    if case["webrtc"] is not None:
        measure_webrtc(opened.default, case, record)


class Opened:
    """A launched browser: its default tab, and how to make a tab in a context with a road of its own (ours only)."""

    def __init__(self, default: Tab, new_tab: Optional[Callable[[Dict[str, Any]], Tab]] = None) -> None:
        self.default = default
        self._new_tab = new_tab

    def new_tab(self, road: Dict[str, Any]) -> Tab:
        if self._new_tab is None:
            raise CaseError("contexts: this side has no context with a road of its own")
        return self._new_tab(road)


def _extra_prefs_of(prefs: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return dict(prefs) if prefs else None


def context_tab(browser: Any, stack: contextlib.ExitStack, road: Dict[str, Any]) -> Tab:
    """A page of a new context of ``browser`` with ``ignore_https_errors`` and, for a road that is a proxy, the proxy of the context (a direct road leaves the context on the launch's own)."""
    options: Dict[str, Any] = {"ignore_https_errors": True}
    proxy = ours_proxy(road)
    if proxy is not None:
        options["proxy"] = proxy
    context = browser.new_context(**options)
    stack.callback(context.close)
    return OursTab(context.new_page())


def open_retail(stack: contextlib.ExitStack, case: Dict[str, Any]) -> Opened:
    executable = retail.retail_executable()
    prefs = side_prefs("retail", case)
    prefs.update(retail_road_prefs(case["road"]))
    session = stack.enter_context(CellRetailSession(executable, prefs, RETAIL_CAPABILITIES, case["ca_bundle"]))
    return Opened(RetailTab(session))


def trusting_profile(stack: contextlib.ExitStack, case: Dict[str, Any]) -> Optional[Path]:
    """The profile directory of ours for a case that has a CA to trust: the model is prepared by the retail browser (``prepare_trust_model``, the executable of ``retail_executable``) and copied into a directory of this
    session; both are removed when ``stack`` closes. None for a case with no ``ca_bundle``: ours then starts as it always did."""
    if not case["ca_bundle"]:
        return None
    model = Path(tempfile.mkdtemp(prefix="invpw-trust-model-"))
    stack.callback(shutil.rmtree, model, ignore_errors=True)
    profile = Path(tempfile.mkdtemp(prefix="invpw-ours-profile-"))
    stack.callback(shutil.rmtree, profile, ignore_errors=True)
    prepare_trust_model(retail.retail_executable(), case["ca_bundle"], model)
    return copy_trust_model(model, profile)


def open_ours(stack: contextlib.ExitStack, case: Dict[str, Any]) -> Opened:
    """The wrapper in process: ``InvisiblePlaywright``, a page of a new context with ``ignore_https_errors``, and a context for each road a case adds. With a ``ca_bundle`` the launch is persistent, on a profile that
    trusts the CA (``trusting_profile``): the root is the browser's, so its own requests trust it too; the pages stay in new contexts of the browser, as they are without a profile."""
    from invisible_playwright import InvisiblePlaywright

    profile = trusting_profile(stack, case)
    session = InvisiblePlaywright(case["seed"], headless=True, proxy=ours_proxy(case["road"]), humanize=False, show_cursor=False, extra_prefs=_extra_prefs_of(effective_prefs(case)),
                                  udp_stun_servers=case["udp_stun"] or None, binary_path=os.environ.get("INVPW_BINARY_PATH") or None, profile_dir=profile)
    browser = stack.enter_context(session)
    if profile is not None:
        # A persistent launch gives back its default context; the contexts of the cell are made by the browser that owns it, and ``new_context`` / ``new_page`` of that browser get the defaults of the profile (viewport, locale,
        # timezone) only when the session patches them, as it does for a launch that is not persistent.
        root = browser.browser
        if root is None:
            raise RuntimeError("the persistent session has no browser to make a context with")
        session._patch_new_context_defaults(root)
        browser = root

    return Opened(OursTab(browser.new_page(ignore_https_errors=True)), lambda road: context_tab(browser, stack, road))


def open_ours_remote(stack: contextlib.ExitStack, case: Dict[str, Any]) -> Opened:
    """The road of the clients in production: ``launch_server`` of the wrapper, and the stock Playwright client that connects to its WebSocket (as ``test_networkidle_through_a_served_browser_with_routes_e2e.py``)."""
    import importlib

    from invisible_playwright._juggler.remote import launch_server

    server = launch_server(headless=True, binary_path=os.environ.get("INVPW_BINARY_PATH") or None, seed=case["seed"], proxy=ours_proxy(case["road"]), humanize=False, show_cursor=False,
                           extra_prefs=_extra_prefs_of(effective_prefs(case)), udp_stun_servers=case["udp_stun"] or None)
    stack.callback(server.close)
    client = stack.enter_context(importlib.import_module("playwright.sync_api").sync_playwright())
    browser = client.firefox.connect(server.ws_endpoint)
    stack.callback(browser.close)

    return Opened(context_tab(browser, stack, {"kind": ROAD_DIRECT}), lambda road: context_tab(browser, stack, road))


OPENERS = {"retail": open_retail, "ours": open_ours, "ours-remote": open_ours_remote}


def run_side(side: str, case: Dict[str, Any], record: Dict[str, Any]) -> None:
    """Launches the browser of ``side`` and measures; everything it opened is closed when this returns. A launch that fails is ``launch.ok = false`` with the class and message, and no visit."""
    record["prefs_that_differ"] = side_prefs(side, case)
    record["road"] = road_record(case["road"])
    record["declaration"] = case["declaration"]
    if case["ca_bundle"]:
        record["tls"] = {"retail": TLS_RETAIL_CA, "ours": TLS_OURS_CA}.get(side, record["tls"])
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.dict(os.environ, cell_environment(case, side), clear=True))
        try:
            opened = OPENERS[side](stack, case)
        except Exception as failure:      # noqa: BLE001  a refusal of the core, a missing binary, a road the side cannot be given: the cell says so and measures nothing
            record["launch"] = {"ok": False, "error": error_of(failure)}
            return
        record["launch"] = {"ok": True, "error": None}
        measure_tabs(opened, case, record)


def write_record(path: Path, record: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Exit code: 0 when the record was written (a launch that failed is a record), 1 when the measurement crashed (the record has the crash in ``errors``), 2 when the case could not be read."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--side", choices=SIDES, required=True)
    run.add_argument("--case", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    raw = json.loads(args.case.read_text(encoding="utf-8"))
    record = new_record(args.side, str(raw.get("name")) if isinstance(raw, dict) else "unreadable")
    try:
        case = parse_case(raw, args.side)
    except CaseError as failure:
        record["errors"].append(str(failure))
        record["launch"]["error"] = error_of(failure)
        write_record(args.out, record)
        return 2
    code = 0
    try:
        run_side(args.side, case, record)
    except BaseException as failure:      # noqa: BLE001  the record is written whatever happened; the browser was closed by the stack
        record["errors"].append("the measurement crashed: %s: %s" % (type(failure).__name__, redact(str(failure))))
        code = 1
    write_record(args.out, record)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
