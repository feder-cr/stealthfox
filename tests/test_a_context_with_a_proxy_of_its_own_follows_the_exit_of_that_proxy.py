"""A context given a proxy of its own follows the exit of THAT proxy: its IPv6, its zone, its language and its position (no browser).

THE KNOWN-BAD INPUT. A context given a proxy of its own (``new_context(proxy=...)``) went out by the address of that proxy and kept the IPv6, the
zone, the language and the position of the LAUNCH: the wrapper merged the declared defaults of the session into every context before the core saw
it, so the zone and the language of the launch were "written by the caller" for a context behind another exit, and ``Browser.setContextProxy``
carried no ``v6``, which the engine reads as an exit without IPv6. Two truths about one network, which a site compares.

The rule now (core 74, ``invisible_core._udp_exit.own_proxy_context``, called by ``BrowserDispatcher._apply_context_options``):

* ``Browser.setContextProxy`` always carries ``v6``: true when the exit of THAT proxy has IPv6, false when it has none;
* the zone, the language and the position of the context come from that exit when the caller wrote none, and the launch's are never borrowed:
  the declared defaults of the launch (``locale``, ``timezoneId``, ``geolocation``) are not merged into a context that has a proxy
  (``context_defaults_for``, the in-process launchers and the remote server alike); what the caller wrote for the context wins;
* the position is drawn from the seed of the session, humanising or not (``geo_seed`` of the served browser, written to the server by ``build_prefs``).

The measurement of the exit is the seam (``_geo.measure_exit``) and the geoip database is the lab's: nothing here asks a network. Every name this
module needs from the code of the change is imported INSIDE its tests, so that the file is collected on the code before it.
"""
from __future__ import annotations

import ipaddress

import pytest

from invisible_core import _geo
from invisible_core.juggler.connection import EventListeners
from _browser_census import closes_with_the_test
from _ipv6_documentation import V6_EXIT
import _lab_egress

pytestmark = pytest.mark.unit

#: Two addresses of the lab database (``scripts/ci_lab_geoip.py``): Japan and Germany, each the .5 of the /24 that ``NETWORKS`` gives for its country
#: (found by country, not copied by hand). The launch of these tests is in New York.
JAPAN, GERMANY = (str(ipaddress.ip_network(cidr)[5]) for country in ("JP", "DE")
                  for cidr, (code, *_rest) in _lab_egress.lab_geoip().NETWORKS.items() if code == country)
SEED = 20261210
HTTP_JAPAN = {"server": "http://192.0.2.1:8080"}
SOCKS_JAPAN = {"server": "socks5://192.0.2.3:1080"}
HTTP_GERMANY = {"server": "http://192.0.2.2:8080"}
#: The declared defaults of the launch: what ``InvisiblePlaywright._default_context_kwargs()`` gives every context of a session in New York.
LAUNCH = {"locale": "en-US", "timezone_id": "America/New_York",
          "geolocation": {"latitude": 40.71, "longitude": -74.0, "accuracy": 50.0}}


class _Connection(EventListeners):
    """The pipe of a served browser: records every command, and answers a context id."""

    def __init__(self):
        super().__init__()
        closes_with_the_test(self)
        self.sent = []

    def startup_send(self, method, params=None):
        return self.send(method, params, timeout=None)

    def send(self, method, params=None, session=None, timeout=30):
        self.sent.append((method, params))
        return {"browserContextId": "CTX"}

    def of(self, command):
        return [p for m, p in self.sent if m == command]


@pytest.fixture(autouse=True)
def _lab_database(monkeypatch, tmp_path):
    _lab_egress.use_the_lab_database(monkeypatch, tmp_path)


def _exits(monkeypatch, by_server):
    """``_geo.measure_exit`` answers the exit of the proxy by its server; the calls are recorded."""
    calls = []

    def fake(proxy=None, stun_servers=(), **kw):
        calls.append(proxy["server"])
        return by_server[proxy["server"]]

    monkeypatch.setattr(_geo, "measure_exit", fake)
    return calls


def _browser():
    from invisible_playwright._juggler.server import BrowserDispatcher, Server
    conn = _Connection()
    browser = BrowserDispatcher(Server(), None, conn, "151.0")
    browser.geo_seed = SEED        # what the launch's prefs hand the served browser (`GEO_SEED_PREF`)
    return conn, browser


def _protocol(kwargs):
    """The keywords of a context in the protocol's spelling, as the Playwright client sends them."""
    return {("timezoneId" if k == "timezone_id" else k): v for k, v in kwargs.items()}


def _new_context(browser, conn, **user):
    """What a caller's ``new_context(**user)`` becomes: the launch's declared defaults merged (the one function the launchers call), then the options
    the served browser applies."""
    from invisible_playwright._session import merged_context_kwargs
    conn.sent.clear()
    browser._apply_context_options("CTX", _protocol(merged_context_kwargs(LAUNCH, user)))


# (a) v6 is the exit's ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("proxy", [HTTP_JAPAN, SOCKS_JAPAN], ids=["http", "socks5"])
@pytest.mark.parametrize("exit_v6", [V6_EXIT, None], ids=["exit-with-ipv6", "exit-without-ipv6"])
def test_a_context_declares_whether_the_exit_of_its_proxy_has_ipv6(monkeypatch, proxy, exit_v6):
    _exits(monkeypatch, {proxy["server"]: _lab_egress.an_exit(v4=JAPAN, v6=exit_v6, verdict="coherent" if proxy is SOCKS_JAPAN else None)})
    conn, browser = _browser()
    # The zone and the language are written: with an IPv6 address a site sees, the lab database has no record to read them from.
    _new_context(browser, conn, proxy=proxy, timezone_id="Asia/Tokyo", locale="ja-JP")
    (command,) = conn.of("Browser.setContextProxy")
    assert command.get("v6") is (exit_v6 is not None), "v6 of the context is not the exit of its proxy's: %r" % (command,)


def test_two_contexts_behind_two_exits_declare_each_its_own_ipv6(monkeypatch):
    _exits(monkeypatch, {HTTP_JAPAN["server"]: _lab_egress.an_exit(v4=JAPAN, v6=V6_EXIT),
                         HTTP_GERMANY["server"]: _lab_egress.an_exit(v4=GERMANY)})
    conn, browser = _browser()
    _new_context(browser, conn, proxy=HTTP_JAPAN, timezone_id="Asia/Tokyo", locale="ja-JP")
    assert conn.of("Browser.setContextProxy")[0]["v6"] is True
    _new_context(browser, conn, proxy=HTTP_GERMANY)
    assert conn.of("Browser.setContextProxy")[0]["v6"] is False


# (b) the zone, the language and the position are the exit's -----------------------------------------------------------
def _facts_of(conn):
    from invisible_core import SessionLocale
    zone, = [p["timezoneId"] for p in conn.of("Browser.setTimezoneOverride")]
    language, = [p["locale"] for p in conn.of("Browser.setLocaleOverride")]
    position = [p["geolocation"] for p in conn.of("Browser.setGeolocationOverride")]
    return zone, language, position, SessionLocale


def test_the_zone_language_and_position_of_a_context_are_those_of_the_exit_of_its_proxy_and_not_the_launchs(monkeypatch):
    exit = _lab_egress.an_exit(v4=JAPAN)
    _exits(monkeypatch, {HTTP_JAPAN["server"]: exit})
    conn, browser = _browser()
    _new_context(browser, conn, proxy=HTTP_JAPAN)       # nothing about the zone, the language or the position is written for this context
    zone, language, position, _locale = _facts_of(conn)
    assert zone == "Asia/Tokyo", "the zone of the context is %r: the launch's, not the exit's" % zone
    assert language.startswith("ja"), "the language of the context is %r: the launch's, not the exit's" % language
    assert len(position) == 1, "the position of the context is %r: the launch's, not the exit's" % position
    assert abs(position[0]["latitude"] - 35.7) < 2 and abs(position[0]["longitude"] - 139.7) < 2, position
    # and they are what the launch decides for the same exit (`session_geo_of`, the function it decides them with), not another reading of it
    from invisible_core._geo import session_geo_of
    decided = session_geo_of(exit, "auto", HTTP_JAPAN, "auto", seed=SEED)
    assert language == decided.locale.accept_languages and position == [decided.geolocation_override()]


def test_a_context_without_a_proxy_of_its_own_keeps_the_declared_defaults_of_the_launch(monkeypatch):
    _exits(monkeypatch, {})
    conn, browser = _browser()
    _new_context(browser, conn)
    zone, language, position, _locale = _facts_of(conn)
    assert zone == "America/New_York" and language.startswith("en-US") and position == [LAUNCH["geolocation"]]


def test_what_the_caller_wrote_for_the_context_wins_over_the_exit_of_its_proxy(monkeypatch):
    _exits(monkeypatch, {HTTP_JAPAN["server"]: _lab_egress.an_exit(v4=JAPAN)})
    conn, browser = _browser()
    mine = {"latitude": 41.9, "longitude": 12.5, "accuracy": 20.0}
    _new_context(browser, conn, proxy=HTTP_JAPAN, timezone_id="Europe/Rome", locale="it-IT", geolocation=mine)
    zone, language, position, SessionLocale = _facts_of(conn)
    assert zone == "Europe/Rome" and language == SessionLocale.of("it-IT").accept_languages and position == [mine]


def test_a_value_the_caller_wrote_does_not_stop_the_others_following_the_exit(monkeypatch):
    _exits(monkeypatch, {HTTP_JAPAN["server"]: _lab_egress.an_exit(v4=JAPAN)})
    conn, browser = _browser()
    _new_context(browser, conn, proxy=HTTP_JAPAN, timezone_id="Europe/Rome")
    zone, language, position, _locale = _facts_of(conn)
    assert zone == "Europe/Rome" and language.startswith("ja"), (zone, language)
    assert abs(position[0]["latitude"] - 35.7) < 2, "the position stayed the launch's: %r" % position


def test_the_position_of_the_exit_is_drawn_from_the_seed_of_the_session_even_when_it_does_not_humanise():
    """The server draws the walk of the pointer only when it has the seed of the typing (`SESSION_SEED_PREF`, written when the session humanises);
    the position of a context's exit is drawn from the seed of the session, which travels whether or not it humanises (`GEO_SEED_PREF`)."""
    from invisible_core import decide_session_locale
    from invisible_playwright import InvisiblePlaywright
    from invisible_playwright._juggler.server import GEO_SEED_PREF, SESSION_SEED_PREF, session_geo_seed, take_session_motion
    for humanize in (False, True):
        session = InvisiblePlaywright(seed=SEED, humanize=humanize, binary_path="firefox")
        session._timezone, session._locale = "America/New_York", decide_session_locale("en-US")
        prefs = session._build_prefs()
        assert session_geo_seed(prefs) == SEED
        assert (SESSION_SEED_PREF in prefs) is bool(humanize)
        assert GEO_SEED_PREF not in take_session_motion(prefs)[0], "the seed of the position must not be written into the profile"


# the declared defaults of the launch are not the context's when it has a proxy -------------------------------------------
@pytest.mark.parametrize("zone", ["timezone_id", "timezoneId"])
def test_the_defaults_of_the_launch_that_follow_its_exit_are_not_merged_into_a_context_with_a_proxy(zone):
    from invisible_playwright._juggler.server import merged_context_kwargs
    defaults = {"locale": "en-US", zone: "America/New_York", "geolocation": {"latitude": 1.0, "longitude": 2.0},
                "viewport": {"width": 1920, "height": 1080}, "color_scheme": "light"}
    assert set(merged_context_kwargs(defaults, {})) == set(defaults), "a context with no proxy keeps every default of the launch"
    behind_a_proxy = merged_context_kwargs(defaults, {"proxy": HTTP_JAPAN})
    assert set(behind_a_proxy) == {"proxy", "viewport", "color_scheme"},         "the launch's exit facts were merged into a context behind another exit: %r" % behind_a_proxy
    assert set(merged_context_kwargs(defaults, {"proxy": HTTP_JAPAN, "no_viewport": True})) == {"proxy", "no_viewport", "color_scheme"}
    mine = merged_context_kwargs(defaults, {"proxy": HTTP_JAPAN, "locale": "ja-JP"})
    assert mine["locale"] == "ja-JP" and mine["proxy"] == HTTP_JAPAN, "what the caller wrote for the context is lost"


@pytest.mark.parametrize("override", [False, True])
def test_a_remote_clients_context_with_a_proxy_gets_no_exit_facts_of_the_launch(override):
    from invisible_playwright._juggler import remote

    class _Browser:
        guid = "browser"

    endpoint = remote.RemoteEndpoint.__new__(remote.RemoteEndpoint)
    endpoint.context_defaults = _protocol(LAUNCH)
    endpoint.context_options_override = override
    endpoint.browser = _Browser()
    endpoint._pages = iter(range(10))
    plain = endpoint._prepared({"guid": "browser", "method": "newContext", "params": {}})["params"]
    assert plain["timezoneId"] == "America/New_York" and plain["locale"] == "en-US" and plain["geolocation"] == LAUNCH["geolocation"]
    own = endpoint._prepared({"guid": "browser", "method": "newContext", "params": {"proxy": dict(HTTP_JAPAN), "locale": "ja-JP"}})["params"]
    assert "timezoneId" not in own and "geolocation" not in own, own
    assert own["locale"] == "ja-JP", "what the client wrote for the context is lost"
    page = endpoint._prepared({"guid": "browser", "method": "newPage", "params": {"proxy": dict(HTTP_JAPAN)}})["params"]
    assert "timezoneId" not in page and "locale" not in page and "geolocation" not in page, page
