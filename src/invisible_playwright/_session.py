"""Session logic shared by the sync and async entry points.

WHY THIS FILE EXISTS. There are two `InvisiblePlaywright` classes, and the only
thing keeping them equal was somebody remembering. Measured 2026-07-27: 203 of
252 normalised lines of `async_api.py` also appear in `launcher.py` - 80.6% -
and `__init__`, `_teardown`, `_build_env` and `_default_context_kwargs` are 100%
identical once the word `await` is deleted. So the duplication is not the price
of async; async was the excuse for it.

That is a defect GENERATOR, and it has already produced three:

  * the 0.4.0 process-leak fix reached the sync class only, and shipped to the
    other half of the users under a release note saying it was fixed;
  * `INVPW_TRUE_HEADLESS`, a documented env var, worked on the async API alone (it is retired now: see below);
  * `_build_prefs` was a method on one side and twenty inline lines on the other.

Anything here must stay free of Playwright imports: it is the part that has
nothing to do with which API a caller picked. What legitimately differs between
the two classes is `await`, and nothing else belongs in this file.
"""
from __future__ import annotations

import asyncio
import json
import os
from ._cursor import (ENGINE_PYTHON,
                      enable_for as _enable_cursor_engine,
                      max_seconds_for as _cursor_max_seconds)
from ._engine import resolve_executable
from ._juggler.server import (COMPOSED_PREF, GEO_SEED_PREF, MOTION_BUDGET_PREF, POINTER_PREF, SESSION_SEED_PREF, EXIT_PREF, UDP_STUN_PREF,
                              declared_viewport, merged_context_kwargs)
from typing import Any, Dict, Optional

from invisible_core import Exit, compose_session_prefs, context_geometry, make_virtual_display
from invisible_core.launch import (FontManifestMismatch,
                                   build_launch_env,
                                   cached_font_manifest_path,
                                   verify_font_manifest)

__all__ = ["build_prefs", "refuse_retired_true_headless", "TRUE_HEADLESS_ENV",
           "ProxyEgressDrifted", "egress_ancora_valido", "apply_session_geo", "exit_changes", "exit_gaps"]

#: The name of a retired variable. This product runs ONE path, the tested one: a real browser window on a hidden display. The
#: variable used to opt into a different rendering path (Firefox `-headless`, no window at all); that path is gone, and a variable
#: that is set and no longer does anything is a setting that does nothing while the caller believes it does something, so it is
#: refused at launch (`refuse_retired_true_headless`), never ignored. Read HERE rather than in one of the two classes: reading it
#: in one of them is exactly how it once came to work on the async API only.
TRUE_HEADLESS_ENV = "INVPW_TRUE_HEADLESS"


def udp_stun_list(servers: Optional[Any]) -> Optional[list]:
    """The `udp_stun_servers=` of a launch, validated by the core ("ip:port" for an IPv4 literal, "[ipv6]:port" for an IPv6 one; a name or a bad port
    raises ValueError naming the parameter) and normalised to "ip:port" or "[ipv6]:port" strings; None for the defaults of the core (DEFAULT_STUN_SERVERS)."""
    if servers is None:
        return None
    from invisible_core._udp_exit import server_text, stun_servers
    return [server_text(server) for server in stun_servers(servers)]


def session_geo(timezone: str, proxy: Optional[Dict[str, str]], locale: Any,
                seed: Optional[int] = None):
    """`invisible_core.prepare_session_geo`, the one network step of composing a
    session (the egress IP). One name, so a hermetic test replaces it alone.
    The seed places the session on the map (the declared position)."""
    from invisible_core import prepare_session_geo
    return prepare_session_geo(timezone, proxy, locale, seed=seed)


def apply_session_geo(session: Any, geo: Any) -> None:
    """Apply a `SessionGeo` (the core's decision on ONE measured exit) to a session: the zone, the language, the exit and the
    position it declares. The one place that copies the fields, for the sync launcher, the async launcher, the served browser
    and `default_session`: four copies of five assignments is how a field gets added to three of them.

    The exit travels as the core's `Exit`, whole (`session._exit`), never as the pieces of it: the declared network
    (`declared_network`), the UDP verdict of the proxy (`SessionGeo.exit.udp_verdict`, `_build_prefs`) and the check that the exit
    holds (`egress_ancora_valido`) all read it from there."""
    session._timezone = geo.timezone
    session._locale = geo.locale
    session._exit = geo.exit
    session._geolocation = geo.geolocation_override()


def default_session(executable: Optional[str] = None,
                    proxy: Optional[Dict[str, str]] = None) -> "tuple[Dict[str, Any], Dict[str, str]]":
    """The session `InvisiblePlaywright()` composes with the server's defaults (a new
    seed, the launch's proxy, locale "auto", humanize off: the default of `launch_server`, the
    other entry that is a server), as (prefs, the variables of its environment).

    The variables are what `build_env` adds to an environment, composed onto an
    empty one: the font manifest, the WebRTC declaration, the display backend.
    What `server.session_for_launch` gives a launch that names no session."""
    from .launcher import InvisiblePlaywright
    session = InvisiblePlaywright(binary_path=executable, humanize=False, proxy=proxy or None)
    geo = session_geo(session._timezone, session._proxy, session._locale_requested,
                      seed=session.seed)
    apply_session_geo(session, geo)
    prefs = session._build_prefs()
    env = build_env(network_declared=declared_network(session), profile=session._profile,
                    executable=executable, base_env={})
    return prefs, env


def declared_network(session: Any) -> str:
    """The host network this session declares to the engine (the value of
    STEALTHFOX_WEBRTC_NETWORK): drawn from its seed, and following the exit the session measured
    (`session._exit`: IPv6 is declared when the exit has it, with the /64 of the address a site sees).

    It is composed AFTER the geo step, never before it, and a session with no measured exit has no declaration to make: it
    raises, instead of declaring a Firefox with no IPv6 in silence."""
    from invisible_core import network_to_declare
    if session._exit is None:
        raise RuntimeError(
            "invisible_playwright: the network this session declares follows the exit it leaves from, and the exit has not been "
            "measured yet (the geo step, `apply_session_geo`, comes first)")
    return network_to_declare(session.seed, session._exit)


def refuse_retired_true_headless(env: Optional[Dict[str, str]] = None) -> None:
    """Raise ValueError when the retired `INVPW_TRUE_HEADLESS` is set to anything but empty.

    Called first by every entry point (sync, async, the server's launch), before the network, a display or a process is
    started, so the refusal costs nothing and leaves nothing behind."""
    if (env if env is not None else os.environ).get(TRUE_HEADLESS_ENV):
        raise ValueError(
            "invisible_playwright: %s is set, but it was retired in this version. This product always runs a real "
            "browser window on a hidden display; there is no other mode to choose. Unset %s."
            % (TRUE_HEADLESS_ENV, TRUE_HEADLESS_ENV))


#: The IANA -> POSIX conversion comes from the core, which is where the table
#: lives. It was duplicated here byte-for-byte - ten entries, including the
def build_env(
    *,
    #: The host network the engine reads (STEALTHFOX_WEBRTC_NETWORK), drawn from
    #: the session seed (`declared_network`); None declares nothing.
    network_declared: Optional[str],
    profile: Any = None,
    executable: Optional[str] = None,
    base_env: Optional[Dict[str, str]] = None,
    #: What the session's hidden surface wants in the browser's environment
    #: (`make_virtual_display().launch_env()`), or nothing. A value of `None`
    #: names a variable the browser must NOT carry (the Wayland ones an Xvfb
    #: session drops). ⛔ Applied LAST and over a cleared slot: the surface is
    #: a fact of THIS session, and a headed session opened while a hidden one
    #: is still alive in the same process must not inherit the hidden one's
    #: desktop or display through `os.environ`. `INVPW_DESKTOP` is removed
    #: unconditionally first for the same reason.
    display_env: Optional[Dict[str, Optional[str]]] = None,
) -> Dict[str, str]:
    """The environment the Firefox subprocess is launched with, minus the token.

    The session token is stamped by the caller, because it is the one part that
    is genuinely per-session; everything here was written twice, identically,
    in `launcher._build_env` and `async_api._build_env`.

    Fonts DO need an env, and only an env will do. The engine builds its font
    list during app startup, inside InitSharedFontListForPlatform, and on this
    path the prefs never reach the profile at all - Playwright sends them over
    the wire and JS applies them once the browser is already running. Measured
    2026-08-08: the pref of the same name always read empty there, so the
    engine's packaged copy won and the manifest this package declares was
    inert. An environment variable is set at process creation and inherited by
    every content process.

    `profile=None` sets nothing, which leaves the engine on its own copy - the
    floor that keeps a browser launched without this package rendering.

    What is composed here is only what needs the EXECUTABLE: the manifest is
    verified against the engine's own fonts before its path is handed over.
    The environment itself is composed by the core's `build_launch_env`, the
    one place that knows the WebRTC declaration, the manifest variable and
    the hidden surface's `launch_env()`; until 0.25.2 this function was a twin
    of that body, and the hidden-surface half of the contract lived only here.
    """
    manifest_path = None
    manifest = getattr(getattr(profile, "font", None), "manifest", "")
    if manifest:
        # Refuse rather than hand the engine metrics for faces it does not
        # carry. That failure is not an error at runtime - it is a page laid
        # out a few pixels wrong, which nothing observes. A browser that will
        # not start is at least loud, and the engine still has its own copy to
        # fall back to if this variable is simply absent.
        if executable:
            missing = verify_font_manifest(manifest, executable)
            # `None` means the engine has no fonts/ beside it, so there was
            # nothing to check against - not that the check passed. Proceeding
            # is right anyway: an engine with no bundled fonts cannot be made
            # worse by a manifest naming files it does not have either way, and
            # refusing would reject every layout that is not ours.
            if missing:
                raise FontManifestMismatch(
                    f"the font manifest this package declares names "
                    f"{len(missing)} face file(s) the engine does not carry "
                    f"(e.g. {missing[:3]}). Engine: {executable}. The metrics "
                    f"would describe fonts that are not there.")
        manifest_path = cached_font_manifest_path(manifest)
    return build_launch_env({}, network_declared=network_declared,
                            manifest_path=manifest_path, base_env=base_env,
                            display_env=display_env)


def build_prefs(
    *,
    profile: Any,
    locale: Any,
    timezone: Optional[str],
    extra_prefs: Optional[Dict[str, Any]],
    virtual_display: bool,
    cursor_engine: str,
    humanize: Any,
    show_cursor: Optional[bool] = None,
    session_seed: Optional[int] = None,
    udp_stun_servers: Optional[Any] = None,
    exit: Optional[Exit] = None,
    preload_newtab: Optional[bool] = None,
) -> Dict[str, Any]:
    """Fingerprint prefs plus the humanize toggle, which is always set explicitly.

    Takes values rather than a session object so it stays callable from a test
    without constructing either class - and so that adding a field to one class
    cannot silently change what the other one builds.
    """
    # The core composes it. This was the third of
    # three places that stacked layers on top of translate_profile_to_prefs in
    # its own order, and nothing compared the results: the one in
    # get_default_stealth_prefs never called configure_proxy at all, so a caller
    # driving Playwright themselves with a SOCKS endpoint got no network.proxy.*
    # pref and went out on the host's own address.
    #
    # What stays here is this path's DELIVERY and its two decisions:
    #
    #   humanize   Always false: the wrapper draws the path, and a true value
    #              would make the browser expand every waypoint we send into a
    #              path of its own.
    #   show_cursor  Passed through UNTRANSLATED, and that is the difference
    #              from the line above: `humanize` needs a decision here
    #              because two engines compete for it, while the visible dot
    #              has exactly one meaning and the core owns it. Anything this
    #              function computed about it would be a second place that
    #              knows, which is the defect the paragraph above is about.
    #
    # The namespace MUST be stealthfox.* - that is what the binary's Juggler
    # reads. An earlier `invisible_playwright.*` spelling was a dead no-op, so
    # humanize never fired and every click teleported the cursor.
    prefs = compose_session_prefs(
        profile,
        locale=locale,
        timezone=timezone,
        extra_prefs=extra_prefs,
        # The REAL value, not a guess: B172, 2026-08-24. The caller passes
        # whether `make_virtual_display()` actually created something - an
        # Xvfb on Linux, a Win32 desktop on Windows - and the sandbox
        # workarounds meant for that desktop apply only then. Nothing here
        # reads the platform: the fact travels, not a prediction of it.
        virtual_display=virtual_display,
        humanize=False,
        show_cursor=show_cursor,
        # None (the caller did not say) writes nothing in the core; False / True are declarations.
        preload_newtab=preload_newtab,
        # ⛔ THE LIST THE SESSION MEASURES WITH IS THE LIST THE ENGINE OBSERVES THE IPv6 OF THE EXIT FROM: the core writes it as
        # `stealthfox.network.exit_stun_servers` from the very list it is given, so the Python measurement and the engine's
        # observation never ask different servers. None is "the defaults of the core", the same ones the measurement takes.
        udp_stun_servers=udp_stun_servers or None,
    ).prefs
    # ⛔ THE TYPING SEED RIDES IN THE PREFS AND NEVER REACHES THE PROFILE.
    #
    # The engine client has no seed of its own - it is constructed by a
    # transport that knows nothing about a session - and this dict is the one
    # thing the launcher composes in full that already arrives there. The
    # server pops the key in `op_launch` before writing `user.js`, so no
    # session identifier is written to disk; the alternatives were a module
    # global (wrong the moment a process holds two sessions) and a walk through
    # four private attributes of the vendored client.
    #
    # It follows `humanize`, like the cursor: a caller who turned human motion
    # off asked for a machine, and giving them a hand on the keyboard anyway
    # would be a second answer to a question they already answered.
    # ⛔ AND THE MOTION BUDGET RIDES WITH IT, under exactly the same condition:
    # it caps the walk the server draws before every pointer action
    # (`_juggler/pointer.py`) and the travel of a drag, which happens with the
    # button already down and whose far end is only resolved after the press.
    # Both are generated inside the server, so the caller's `humanize=<n>` caps
    # every click and every drag, whichever client sent them.
    #
    # The condition is shared and not merely similar: the server draws a path
    # only when it has the seed, so a budget without one would cap a movement
    # nobody is making.
    #
    # ⛔ AND WHO DRAWS THE WALK TRAVELS TOO (`POINTER_PREF`): with the seed
    # alone the server could not tell the Python generator from
    # `INVPW_CURSOR_ENGINE=off`, and would draw a walk nobody asked for.
    #
    # Milliseconds, and an int: Gecko has no float pref type, and `1.0` written
    # as a number arrives with the right value and the wrong type - the defect
    # `ui.textScaleFactor` had.
    # The persona's keyboards are in the prefs already: the core declares them
    # with the language and country (invisible_core.prefs._apply_locale).
    prefs[COMPOSED_PREF] = True
    # ⛔ THE STUN SERVERS OF THE UDP-EXIT MEASUREMENT ride here for the server only (`UDP_STUN_PREF`): `op_launch`
    # takes the key out before the profile is written, as it does the seed. Not written when the launch named none.
    if udp_stun_servers:
        prefs[UDP_STUN_PREF] = ",".join(udp_stun_servers)
    # ⛔ AND THE EXIT OF THE LAUNCH (`SessionGeo.exit`) rides with it, whole, as the JSON of `Exit.to_wire()` (`EXIT_PREF`): the ONE place
    # that writes it (the server reads it in `session_exit`, and derives from it the verdict of the proxy of the launch and what its
    # browser keeps for a context given the same proxy). `op_launch` takes the key out as it does the list. Not written when nothing
    # was measured.
    prefs.pop(EXIT_PREF, None)            # never what a caller wrote among its own prefs: only the measurement
    if exit is not None:
        prefs[EXIT_PREF] = json.dumps(exit.to_wire())
    # ⛔ AND THE SEED THE POSITION IS DRAWN FROM (`GEO_SEED_PREF`), humanising or not: the position of a context behind a proxy of its own
    # is drawn from the exit of that proxy by this same seed, as the launch drew its own.
    prefs.pop(GEO_SEED_PREF, None)
    if session_seed is not None:
        prefs[GEO_SEED_PREF] = int(session_seed)
    if session_seed is not None and humanize:
        prefs[SESSION_SEED_PREF] = int(session_seed)
        prefs[POINTER_PREF] = cursor_engine == ENGINE_PYTHON
        prefs[MOTION_BUDGET_PREF] = int(round(
            _cursor_max_seconds(humanize) * 1000.0))
    return prefs


class ProxyEgressDrifted(RuntimeError):
    """The exit of the session changed MID-SESSION (its IPv4 exit, the /64 of its IPv6 exit, or the address a site sees).

    This is not a condition the product can recover from, and it is deliberate
    that it is an error instead of a silent update.

    The timezone and the locale are decided ONCE, at launch, from the egress
    country. If the egress moves afterwards, the page exits from one place
    while the timezone and the language still describe another: a mismatch no
    real connection produces.

    Updating them on the fly would be just as unnatural (the site would see
    them change mid-session). If the egress does not hold for the duration of
    the session, that proxy is not sticky and is not usable for this purpose.

    Measured on 2026-08-25: the two providers tried both declare sessions
    sticky by TIME (60 minutes at most for one, a sliding timeout for the
    other, which decays even earlier if the residential peer disconnects), so
    on a long enough session the drift is not a risk: it is a certainty.
    """


class ProxyEgressNonVerificabile(RuntimeError):
    """The egress could not be MEASURED, repeatedly.

    This is not drift and it is not parity: it is absence of measurement. A
    proxy that does not answer the probe for several checks in a row is not a
    proxy that holds, it is a proxy we are flying blind on while the timezone
    and the locale, decided from the egress at launch, go on being declared
    to every page with nobody confirming the egress they came from any more.
    """


#: The three outcomes of the check. There are THREE and not two on purpose:
#: see why in the docstring of `egress_ancora_valido`.
USCITA_REGGE = "regge"
USCITA_DERIVATA = "derivata"
USCITA_NON_MISURABILE = "non_misurabile"


def exit_changes(atteso: Exit, attuale: Exit) -> "list[str]":
    """What was MEASURED different between the exit of the launch and the exit measured now, one line per field that changed (empty
    when nothing measured differs): the IPv4 exit, the /64 of the IPv6 exit, the identity of the address a site sees
    (`Exit.seen_identity`, the rule of the core). A difference is two values that are both there and are not the same, or a family
    that the exit did not have at launch and has now. A family that the launch measured and this measurement did not see is not a
    difference: it is a gap (`exit_gaps`)."""
    changes = []
    if attuale.v4 is not None and attuale.v4 != atteso.v4:
        changes.append("the IPv4 exit was %s at launch and is now %s" % (atteso.v4 or "absent", attuale.v4))
    if attuale.prefix6 and attuale.prefix6 != atteso.prefix6:
        changes.append("the IPv6 prefix of the exit was %s at launch and is now %s" % (atteso.prefix6 or "absent", attuale.prefix6))
    if attuale.seen_identity is not None and attuale.seen_identity != atteso.seen_identity:
        changes.append("the address a site sees was %s at launch and is now %s" % (atteso.seen, attuale.seen))
    return changes


def exit_gaps(atteso: Exit, attuale: Exit) -> "list[str]":
    """The families the exit of the launch had and this measurement did not see (empty when it saw all of them): the IPv4 exit and
    the IPv6 prefix. An echo that stays silent once is the network, not a different exit, so a gap is not a drift
    (`egress_ancora_valido` makes it `USCITA_NON_MISURABILE`)."""
    gaps = []
    if atteso.v4 is not None and attuale.v4 is None:
        gaps.append("the IPv4 exit was %s at launch and was not measured now" % atteso.v4)
    if atteso.prefix6 and not attuale.prefix6:
        gaps.append("the IPv6 prefix of the exit was %s at launch and was not measured now" % atteso.prefix6)
    return gaps


def egress_ancora_valido(proxy: Optional[Dict[str, str]],
                         atteso: Optional[Exit],
                         *, timeout: float = 20) -> "tuple[str, Optional[Exit]]":
    """(outcome, the exit measured now), with outcome among the three `USCITA_*`.

    ⛔ THERE ARE THREE OUTCOMES BECAUSE TWO LIE. Until 2026-08-25 this function
    returned `(True, None)` when the probe FAILED, with a comment that argued
    the right half of the thing well - "a failed discovery is not a drift",
    and that is true, a network problem is not turned into an accusation
    against the proxy. But the returned value said `regge` (holds), i.e. it
    **asserted parity on the basis of a measurement that had not taken
    place**.

    It is the same class of defect this project has already paid for twice
    and fixed twice:

    - `fppro_consistency.py` printed CONSISTENCY PASS when `visitor_id` was
      mute in BOTH runs, because two `None`s come out identical. It has had a
      third outcome since 2026-08-15, exit code 2 = NOT INTERPRETABLE.
    - `repair_core` set `verdict = None` under a handler that said "a broken
      probe is not a licence", above a test `verdict is not None` that then
      let the reinstall proceed.

    The caller now distinguishes: on `USCITA_DERIVATA` it refuses right away,
    on `USCITA_NON_MISURABILE` it counts and refuses only if it repeats,
    because a probe that fails once is the network and one that always fails
    is blindness.

    The case with no proxy or no expected value stays `USCITA_REGGE`, and it
    is different from the other two: there is nothing to betray there, no
    measurement was missed.

    WHAT IS COMPARED is the exit as the core measures it (`invisible_core.measure_exit`, the same function as the launch, on the
    same road), field by field against the `Exit` of the launch (`exit_changes`): the IPv4 exit, the /64 of the IPv6 exit
    and the stable identity of the address a site sees. A difference that was measured (`exit_changes`: two values that are there and
    are not the same, or a family the exit gained) is `USCITA_DERIVATA`, and it wins over a family that is missing. A family the
    launch had and this measurement did not see (`exit_gaps`), and a measurement with no `seen`, are `USCITA_NON_MISURABILE`
    whatever the other fields say: an echo that stayed silent is not a different exit."""

    if not proxy or atteso is None or not atteso.seen:
        return USCITA_REGGE, None
    from invisible_core import measure_exit
    try:
        # NO STUN SERVER, NO UDP EXCHANGE: the check compares addresses (`v4`, `prefix6`, `seen`) and nothing about the relay, which is measured
        # once, at launch. Asking again would open an ASSOCIATE of its own at the proxy of the user every 120 s, and wait up to the end of the schedule.
        attuale = measure_exit(proxy, (), timeout=timeout)
    except Exception:
        return USCITA_NON_MISURABILE, None
    if attuale.seen is None:
        return USCITA_NON_MISURABILE, attuale
    if exit_changes(atteso, attuale):
        return USCITA_DERIVATA, attuale
    return (USCITA_NON_MISURABILE if exit_gaps(atteso, attuale) else USCITA_REGGE), attuale


class CommonLaunch:
    """The six methods both entry points had, written once.

    ⛔ THE DUPLICATION THIS CLOSES IS THE ONE THIS FILE WAS CREATED FOR, and it
    survived the file's own creation. `_session` was written on 2026-07-27 to
    hold what the sync and async classes share, and it did extract the
    functions - `build_env`, `build_prefs`. What it
    left behind were the METHODS that call them: six of them, in both classes,
    with bodies that are identical byte for byte once the docstrings are
    removed. 222 lines saying the same thing twice.

    The measurement that says it is the same thing: the two classes use the
    SAME FOURTEEN attributes of `self` across those six methods, and the ASTs
    of the bodies compare equal. What made them look different - similarity
    ratios between 32% and 69% - was entirely comments worded differently.

    ⛔ AND THE COST OF THE SPLIT IS NOT HYPOTHETICAL. The three defects listed
    at the top of this file all have the same shape: a documented knob that
    worked or not depending on which entry point the caller had picked.

    ⛔ WHAT THIS CLASS EXPECTS, said out loud because a mixin's contract is
    otherwise invisible: both subclasses set `seed`, `_binary_path`,
    `_cursor_engine`, `_extra_prefs`, `_headless`, `_humanize`,
    `_lifetime_guard`, `_locale` (the core's SessionLocale, None until
    `__enter__` decides it), `_profile`, `_session_token`, `_show_cursor`,
    `_timezone` and `_virtual_display` in their own
    `__init__`; `_exit` (the core's `Exit`, None until `__enter__` measures it) and `_geolocation` (the position the session declares, the
    ``geolocation`` object of a context, None until `__enter__` decides it
    and when the exit has no point) is the class default below. They already did, identically, which is why this works at all.
    """

    #: The position this session declares to the engine
    #: (``SessionGeo.geolocation_override()``: latitude, longitude, accuracy),
    #: or None. Set by `__enter__` from the egress, like `_timezone`.
    _geolocation: Optional[Dict[str, float]] = None

    #: Where this session measures a SOCKS5 proxy's UDP exit from: the ``udp_stun_servers=`` of the launch, as
    #: "ip:port" or "[ipv6]:port" strings (validated by the core), or None for the defaults of the core (DEFAULT_STUN_SERVERS). Kept on the session so the
    #: launch geo step and the browser's later context proxies use the same list.
    _udp_stun_servers: Optional[list] = None

    #: The exit of the session as the core measured it ONCE at launch (`SessionGeo.exit`, an `invisible_core.Exit`: the address a
    #: site sees, the IPv4 and IPv6 exits, what the UDP relay of a SOCKS5 proxy carried), or None before the geo step. Set by
    #: `apply_session_geo`, and every fact the session derives from the exit reads it here: the declared network
    #: (`declared_network`, which has no answer without it), the UDP verdict that travels to the server in the prefs
    #: (`EXIT_PREF`, the whole `_exit`) and the check that the exit holds (`egress_ancora_valido`).
    _exit: Optional[Exit] = None

    def _resolve_headless(self) -> bool:
        """Translate the user's ``headless`` flag.

        When ``True``, Firefox stays in headed mode (real rendering pipeline →
        coherent fingerprint) and the window is hidden by drawing on a screen
        nobody looks at: on Linux a fresh Xvfb spawned here; on Windows a
        fresh Win32 desktop the spawner creates the browser on
        (``STARTUPINFO.lpDesktop``, read from ``INVPW_DESKTOP``). The engine
        is stock on this surface: no pref hides anything.

        ``self._virtual_display`` is the fact ``_build_prefs`` reads to decide
        whether the desktop workarounds apply (B172).
        """
        pw_headless, vd = self._plan_headless()
        if vd is not None:
            vd.start()
            self._virtual_display = vd
        return pw_headless

    def _plan_headless(self) -> "tuple[bool, Any]":
        """THE decision, made once for both APIs: ``(pw_headless, display)``.

        ``pw_headless`` is what Playwright is told; ``display`` is the hidden
        surface the caller must START (and then record in
        ``self._virtual_display``, which `_build_prefs` reads), or None when
        none is wanted: headless off, or a platform
        with no display to make. The two callers only decide WHERE the start
        runs - inline in the sync client, in a worker in the async one - so
        the decision cannot drift between them (B172 was one such drift).
        """
        if not self._headless:
            return False, None
        return False, make_virtual_display()

    async def _resolve_headless_async(self) -> bool:
        """`_resolve_headless` for the async API: the display starts in a worker.

        Starting the surface is a blocking call - on Linux it spawns an Xvfb
        and waits for it to report ready (~75 ms measured, seconds on a loaded
        host) - and `__aenter__` made it on the user's loop, so every other
        browser of the process stood still for that long, `headless=True`
        or not. The surface is the same and is still created before the prefs
        are composed; only the thread changes. The sync API keeps the direct
        call: nothing else runs on its thread.
        """
        pw_headless, vd = self._plan_headless()
        if vd is None:
            return pw_headless
        started = asyncio.ensure_future(asyncio.to_thread(vd.start))
        try:
            await asyncio.shield(started)
        except asyncio.CancelledError:
            # The worker cannot be interrupted and may yet create the surface
            # for a launch nobody is waiting for: release it when it ends.
            loop = asyncio.get_running_loop()

            def release(done: "asyncio.Future") -> None:
                if not done.cancelled() and done.exception() is None:
                    loop.run_in_executor(None, vd.stop)

            started.add_done_callback(release)
            raise
        self._virtual_display = vd
        return pw_headless

    def _take_display(self) -> Any:
        """THE release, made once for both APIs: the hidden surface this session started, taken out of it (None when there is none).

        The counterpart of `_plan_headless`: the two teardowns only decide WHERE the stop runs - inline in the sync client, off the
        loop in the async one. Stopping waits for the Xvfb to exit (`Popen.wait`, a loop of sleeps on POSIX), and on the user's loop
        that wait held every other browser of the process (e2e Linux, run 43701692047)."""
        display, self._virtual_display = self._virtual_display, None
        return display

    def _default_context_kwargs(self) -> Dict[str, Any]:
        # The screen and viewport in CSS pixels, derived once in the core:
        # the profile's screen is the PANEL, and until wrapper 0.28.0 the
        # panel's device pixels went out here as CSS (screen.width 1920 at
        # DPR 1.25).
        geometry = context_geometry(self._profile)
        kwargs: Dict[str, Any] = {
            **geometry,
            # ⛔ THE VIEWPORT IS MARKED AS THE CORE'S, not the user's: a viewport the user passes to `new_context` / `new_page` replaces
            # this one whole, mark included, so what reaches the server without the mark is a choice. A popup that names no size is
            # pinned to a chosen viewport as in Playwright and left to its own window under this one (`declared_viewport`).
            "viewport": declared_viewport(geometry["viewport"]),
            # ⛔ device_scale_factor and color_scheme are NO LONGER passed.
            # They were a second source for two facts invisible_core already
            # declares (layout.css.devPixelsPerPx and, since 2026-08-24,
            # layout.css.prefers-color-scheme.content-override), and this one
            # won: measured, setting the pref to a different value the
            # browser did not move. Now there is only one path.
        }
        # Pass timezone via Playwright's per-realm override (docShell.overrideTimezone
        # → JS::SetRealmTimezoneOverride). The juggler.timezone.override pref path
        # uses JS::SetTimeZoneOverride globally, which is broken on Windows ICU for
        # no-DST IANA names (America/Phoenix, Pacific/Honolulu, ...) - those silently
        # fall back to the host system TZ. The per-realm path works for every zone.
        if self._timezone:
            kwargs["timezone_id"] = self._timezone
        # Playwright's option is ONE tag, so the context gets the decision's
        # primary: what navigator.language reports for the launch prefs. The
        # server turns it back into the same list (SessionLocale.of), so
        # the default context declares exactly what the profile declared.
        # None before __enter__ has decided.
        if self._locale is not None:
            kwargs["locale"] = self._locale.primary
        # The position the core declares for this machine. It travels as the
        # standard `geolocation` context option, so the engine gets
        # `Browser.setGeolocationOverride` for EVERY context (the default one
        # and each `new_context`/`new_page`), a caller's own `geolocation=`
        # wins like any other default, and the PERMISSION is not granted here:
        # the page's grant (the caller's `grant_permissions`) is what makes the
        # engine answer. The override belongs to each context (Juggler keys it
        # by `browserContextId`), so a context that closes takes its own with it.
        if self._geolocation is not None:
            kwargs["geolocation"] = dict(self._geolocation)
        return kwargs

    def _build_env(self, prefs: Dict[str, Any]) -> Dict[str, str]:
        """Env for the Firefox subprocess, then stamped with this session's token.

        The body is `build_env`, shared with the async class - it was
        written twice, identically, and the WebRTC declaration is a contract with the
        binary, so two landing sites meant two chances to miss a change.

        The token stamp stays here because it is the only genuinely per-session
        part: children inherit the environment, so every process in the tree
        carries it and teardown can find its own tree and only its own.
        """
        vd = self._virtual_display
        return self._session_token.stamp(
            build_env(network_declared=declared_network(self),
                      profile=self._profile,
                      executable=resolve_executable(self._binary_path),
                      display_env=vd.launch_env() if vd is not None else None))

    def _build_prefs(self) -> Dict[str, Any]:
        """Fingerprint prefs plus humanize toggle (always set explicitly).

        The body lives in `build_prefs`, which the async class calls
        too. It used to be twenty lines here and the SAME twenty inlined into
        `async_api.__aenter__` - identical calls in identical order, differing
        only in their comments, which is how the two entry points drift.
        """
        return build_prefs(
            profile=self._profile,
            locale=self._locale,
            timezone=self._timezone,
            extra_prefs=self._extra_prefs,
            virtual_display=self._virtual_display is not None,
            cursor_engine=self._cursor_engine,
            humanize=self._humanize,
            show_cursor=self._show_cursor,
            session_seed=self.seed,
            udp_stun_servers=self._udp_stun_servers,
            exit=self._exit,
            preload_newtab=self._preload_newtab,
        )

    def _arm_cursor_engine(self, owner: Any) -> None:
        """Register this session so its pages move through the Python generator.

        Registered on the browser (or on the persistent context, which is all
        there is in that mode) rather than on each page: pages appear by
        several routes we do not control - ``browser.new_page()`` builds its
        context inside the driver, and a site can open a popup on its own - and
        every one of them can find its way back to this owner. The seed is the
        session seed, so a replayed seed replays the cursor exactly as it
        replays the fingerprint.
        """
        if self._cursor_engine != ENGINE_PYTHON:
            return
        _enable_cursor_engine(
            owner, seed=self.seed, max_seconds=_cursor_max_seconds(self._humanize)
        )
