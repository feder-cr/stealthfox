"""The network a session declares to the engine follows the exit the core measured, and the wrapper keeps that exit as ONE fact (no browser).

The core measures where a session leaves from once (``invisible_core.measure_exit``, an ``Exit``) and says in the declared network whether that exit has
IPv6 (``v6``; the declaration has two fields, the address itself is observed by the engine). The wrapper used to copy the pieces of the measurement into the session field by field in four places, and drew the
declaration in ``__init__`` before any measurement existed: every session declared no IPv6, and a site saw a Firefox with only IPv4 on a network that has
both. Now:

* ONE helper, ``_session.apply_session_geo``, applies a ``SessionGeo`` to a session, and the four places that compose a session call it (the sync
  launcher, the async launcher, the served browser, ``default_session``); none copies a field of the geo;
* the session keeps the ``Exit`` (``_exit``) and nothing derived from it: no ``_webrtc_egress_ip``, no ``_udp_exit``, no ``_network_declared`` drawn in
  ``__init__``;
* the declaration is composed with the environment, after the geo step (``_session.declared_network``), from the exit, and a session with no exit has no
  declaration: it fails, it does not declare a Firefox without IPv6 in silence;
* the UDP verdict that travels to the server in the prefs is the one the exit derives (``Exit.udp_verdict``).

Addresses are of the documentation ranges (IPv4 203.0.113.0/24 and 198.51.100.0/24, IPv6 3fff::/20); nothing leaves the machine.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from _ipv6_documentation import V6_EXIT
from _lab_egress import an_exit
from invisible_core import SessionGeo, decide_session_locale
from invisible_playwright import _session
from invisible_playwright._juggler import remote
from invisible_playwright.async_api import InvisiblePlaywright as AsyncInvisiblePlaywright
from invisible_playwright.launcher import InvisiblePlaywright

pytestmark = pytest.mark.unit

NETWORK = "STEALTHFOX_WEBRTC_NETWORK"
SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "invisible_playwright"
SESSIONS = [InvisiblePlaywright, AsyncInvisiblePlaywright]


def _exit_in(prefs):
    """The exit that travels to the server in the prefs (the one carrier, `EXIT_PREF`), as the server reads it. The names of the change are imported here, where
    they are used."""
    from invisible_playwright._juggler.server import session_exit
    return session_exit(prefs)


def _geo(**exit_kwargs):
    return SessionGeo("America/New_York", an_exit(**exit_kwargs), locale=decide_session_locale("en-US"))


# -- (a) the helper takes the exit of the geo into the declaration, on the roads that compose a session --------------------------------------------

@pytest.mark.parametrize("exit_kwargs, tail", [
    ({"v6": V6_EXIT}, ";v6=1"),
    ({}, ";v6=0"),
], ids=["with-ipv6", "without-ipv6"])
def test_default_session_declares_the_ipv6_of_the_exit(monkeypatch, exit_kwargs, tail):
    """The server's default session (what a launch naming no session gets): the geo seam of the wrapper answers an exit, and the environment it
    composes declares IPv6 exactly when that exit has it."""
    geo = _geo(**exit_kwargs)
    monkeypatch.setattr(_session, "session_geo", lambda *_a, **_k: geo)
    _prefs, env = _session.default_session(None, None)
    assert env[NETWORK].endswith(tail), env[NETWORK]
    assert env[NETWORK].startswith("v4=")


@pytest.mark.parametrize("exit_kwargs, tail", [
    ({"v6": V6_EXIT}, ";v6=1"),
    ({}, ";v6=0"),
], ids=["with-ipv6", "without-ipv6"])
def test_the_served_browser_declares_the_ipv6_of_the_exit(monkeypatch, declared_engine, exit_kwargs, tail):
    """``launch_server``'s road (``remote._launch_params``): the core's ``prepare_session_geo`` answers an exit, and the environment of the engine
    that the params carry declares IPv6 exactly when that exit has it."""
    geo = _geo(**exit_kwargs)
    monkeypatch.setattr("invisible_core.prepare_session_geo", lambda *_a, **_k: geo)
    session = InvisiblePlaywright(seed=7)
    params = remote._launch_params(session, virtual_display=False, headless=False, timeout_ms=None, notes=[])
    env = {item["name"]: item["value"] for item in params["env"]}
    assert env[NETWORK].endswith(tail), env[NETWORK]
    assert session._exit is geo.exit


@pytest.mark.parametrize("cls", SESSIONS)
def test_applying_a_geo_keeps_the_zone_the_language_the_position_and_the_exit_whole(cls):
    geo = SessionGeo("Europe/Rome", an_exit(v6=V6_EXIT, verdict="coherent"), 45.0, 9.0, decide_session_locale("it-IT"), 50.0)
    session = cls(seed=7, timezone="auto")
    _session.apply_session_geo(session, geo)
    assert session._timezone == "Europe/Rome"
    assert session._locale is geo.locale
    assert session._exit is geo.exit, "the exit is kept whole, never as the pieces of it"
    assert session._geolocation == geo.geolocation_override() == {"latitude": 45.0, "longitude": 9.0, "accuracy": 50.0}
    assert _session.declared_network(session).endswith(";v6=1")


def test_the_four_places_that_compose_a_session_apply_the_geo_with_the_one_helper():
    """No place copies a field of the geo: the zone, the language, the exit and the position are assigned in `apply_session_geo` and nowhere else."""
    sites = {"launcher.py": 0, "async_api.py": 0, "_juggler/remote.py": 0, "_session.py": 0}
    for name in sites:
        tree = ast.parse((SRC / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "apply_session_geo":
                sites[name] += 1
    assert all(count >= 1 for count in sites.values()), sites
    copies = []
    for path in SRC.rglob("*.py"):
        if path.name == "_session.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            # `x.timezone`, `x.locale`, `x.exit`, `x.geolocation_override` read from a geo, outside the helper
            if isinstance(node, ast.Attribute) and node.attr in ("geolocation_override",):
                copies.append((path.name, node.lineno, node.attr))
            if (isinstance(node, ast.Attribute) and node.attr in ("timezone", "locale", "exit")
                    and getattr(node.value, "id", "") in ("_geo", "geo")):
                copies.append((path.name, node.lineno, node.attr))
    assert copies == [], "a place copies a field of the geo by hand: %s" % copies


# -- the declaration is composed after the geo step, from the exit -------------------------------------------------------------------------------

@pytest.mark.parametrize("cls", SESSIONS)
def test_a_session_has_no_exit_before_the_geo_step_and_then_declares_nothing(cls, declared_engine):
    session = cls(seed=7)
    assert session._exit is None
    with pytest.raises(RuntimeError, match="exit"):
        _session.declared_network(session)
    with pytest.raises(RuntimeError, match="exit"):
        session._build_env({})


@pytest.mark.parametrize("cls", SESSIONS)
def test_the_environment_is_composed_from_the_exit_of_the_moment(cls, declared_engine):
    """The declaration is not drawn once in `__init__`: an exit set after it (the geo step) is what the environment declares."""
    session = cls(seed=7)
    session._exit = an_exit()
    assert session._build_env({})[NETWORK].endswith(";v6=0")
    session._exit = an_exit(v6=V6_EXIT)
    assert session._build_env({})[NETWORK].endswith(";v6=1")


# -- (b) the UDP verdict that goes to the server is the one the exit derives ---------------------------------------------------------------------

@pytest.mark.parametrize("cls", SESSIONS)
@pytest.mark.parametrize("v6", [None, V6_EXIT], ids=["ipv4-exit", "dual-stack-exit"])
@pytest.mark.parametrize("verdict", ["coherent", "no", "unmeasured"])
def test_the_udp_verdict_in_the_prefs_is_the_one_the_exit_derives(cls, verdict, v6):
    session = cls(seed=7)
    _session.apply_session_geo(session, _geo(verdict=verdict, v6=v6))
    assert session._exit.udp_verdict == verdict
    carried = _exit_in(session._build_prefs())
    assert carried.udp_verdict == session._exit.udp_verdict and carried == session._exit, "the exit that travels is not the exit of the session"


@pytest.mark.parametrize("cls", SESSIONS)
def test_a_relay_that_carries_one_family_of_a_dual_stack_exit_is_not_coherent_and_the_prefs_say_no(cls):
    """An IPv6 exit with a relay that carries only IPv4 has no server-reflexive candidate: the core judges it per family, and the verdict that
    travels is the core's, never a copy made here."""
    from invisible_core._exit import Exit, UdpProbe

    session = cls(seed=7)
    exit_ = Exit(V6_EXIT, "203.0.113.7", V6_EXIT, UdpProbe("mapped", "203.0.113.7", None), None)
    _session.apply_session_geo(session, SessionGeo("America/New_York", exit_, locale=decide_session_locale("en-US")))
    assert session._exit.udp_verdict == "no"
    assert _exit_in(session._build_prefs()).udp_verdict == "no"


@pytest.mark.parametrize("cls", SESSIONS)
def test_a_session_whose_road_has_no_relay_writes_no_verdict(cls):
    session = cls(seed=7)
    _session.apply_session_geo(session, _geo())
    assert session._exit.udp_verdict is None
    assert _exit_in(session._build_prefs()).udp_verdict is None


def test_default_session_carries_the_verdict_of_the_exit_to_the_server(monkeypatch):
    geo = _geo(verdict="coherent", v6=V6_EXIT)
    monkeypatch.setattr(_session, "session_geo", lambda *_a, **_k: geo)
    prefs, _env = _session.default_session(None, {"server": "socks5://127.0.0.1:1"})
    assert _exit_in(prefs) == geo.exit and _exit_in(prefs).udp_verdict == "coherent"


# -- (d) the names that are gone are gone, and nothing replaces them ----------------------------------------------------------------------------

GONE = ("_webrtc_egress_ip", "_udp_exit", "_network_declared")


@pytest.mark.parametrize("cls", SESSIONS)
def test_a_session_has_none_of_the_attributes_the_exit_replaced(cls):
    session = cls(seed=7)
    for name in GONE:
        assert not hasattr(session, name), "%s still has %s: the exit is `_exit`, and nothing derived from it is kept" % (cls.__module__, name)
    assert not [name for name in GONE if hasattr(_session.CommonLaunch, name)]


def test_no_source_file_reads_or_writes_an_attribute_the_exit_replaced():
    """An attribute read or assigned, on anything but a module (`invisible_core._udp_exit` is a module of the core and stays)."""
    hits = []
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr in GONE and getattr(node.value, "id", "") not in ("invisible_core", "core"):
                hits.append((path.name, node.lineno, node.attr))
    assert hits == [], hits


@pytest.mark.parametrize("module", ["launcher.py", "async_api.py"])
def test_the_declaration_is_not_computed_in_init(module):
    """`__init__` runs before the geo step: a declaration made there has no exit to follow. It is not assigned there, and `declared_network` is
    not called there."""
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    init = next(node for cls in ast.walk(tree) if isinstance(cls, ast.ClassDef) and cls.name == "InvisiblePlaywright"
                for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
    for node in ast.walk(init):
        if isinstance(node, ast.Attribute):
            assert node.attr not in GONE, (module, node.lineno, node.attr)
        if isinstance(node, ast.Call):
            assert getattr(node.func, "attr", getattr(node.func, "id", "")) != "declared_network", (module, node.lineno)
