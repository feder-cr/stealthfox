"""The pref the engine observes the IPv6 address of the exit from is the list the wrapper measures the exit with (no browser).

THE KNOWN-BAD INPUT. The session keeps one list of STUN servers (``udp_stun_servers=`` of ``InvisiblePlaywright``, ``AsyncInvisiblePlaywright`` and
``launch_server``; None is the defaults of the core), and the Python side measures the exit of the launch and of every context proxy with it. The
engine asks its own first observation of an exit, the IPv6 address a page sees in its candidates, from the servers of the pref
``stealthfox.network.exit_stun_servers``, and the wrapper composed the prefs without handing the core that list, so the pref was never written: the
engine had no server to ask, and a session given its own list measured from one set of servers and observed from none.

The prefs of a launch carry the list of the session, whatever the entry point composes them (``build_prefs``), and ONLY there: the environment, the
argv and the pipe never carry it (``test_a_context_proxy_carries_its_measured_udp_exit.py``). The name of the pref is the engine's.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit

#: The pref the engine reads (``prefs.py`` of the core: ``EXIT_STUN_SERVERS_PREF``): the engine's name, written here as the engine reads it.
EXIT_STUN_PREF = "stealthfox.network.exit_stun_servers"
LISTED = ["198.51.100.5:19302", "[3fff:0:2::1]:3478"]


def _prefs_of(cls, **kwargs):
    from invisible_core import decide_session_locale
    session = cls(seed=7, binary_path="firefox", **kwargs)
    session._timezone, session._locale = "Asia/Tokyo", decide_session_locale("en-US")
    return session, session._build_prefs()


@pytest.mark.parametrize("module", ["launcher", "async_api"])
def test_the_pref_of_the_engine_is_the_list_of_the_session(module):
    import importlib
    cls = importlib.import_module("invisible_playwright." + module).InvisiblePlaywright
    session, prefs = _prefs_of(cls, udp_stun_servers=LISTED)
    assert session._udp_stun_servers == LISTED
    assert prefs.get(EXIT_STUN_PREF) == ",".join(LISTED), "the engine observes the exit from %r, and the session measures with %r" % (prefs.get(EXIT_STUN_PREF), LISTED)


@pytest.mark.parametrize("module", ["launcher", "async_api"])
def test_a_session_that_names_no_list_gives_the_engine_the_defaults_it_measures_with(module):
    import importlib

    from invisible_core import _udp_exit
    cls = importlib.import_module("invisible_playwright." + module).InvisiblePlaywright
    session, prefs = _prefs_of(cls)
    assert session._udp_stun_servers is None
    defaults = ",".join(_udp_exit.server_text(server) for server in _udp_exit.stun_servers(None))
    assert prefs.get(EXIT_STUN_PREF) == defaults, "the engine observes the exit from %r and the session measures with %r" % (prefs.get(EXIT_STUN_PREF), defaults)


def test_the_list_of_the_session_is_the_pref_of_the_engine_and_the_key_of_the_server_both():
    """The server reads the list it measures contexts with from its own key (`UDP_STUN_PREF`), which is taken out before the profile; the pref of the
    engine stays, and the two say the same list."""
    from invisible_playwright import InvisiblePlaywright
    from invisible_playwright._juggler.server import UDP_STUN_PREF, session_udp_stun_servers, take_session_motion
    _session, prefs = _prefs_of(InvisiblePlaywright, udp_stun_servers=LISTED)
    assert session_udp_stun_servers(prefs) == LISTED
    rest, _seed, _budget = take_session_motion(prefs)
    assert UDP_STUN_PREF not in rest and rest[EXIT_STUN_PREF] == ",".join(LISTED)
