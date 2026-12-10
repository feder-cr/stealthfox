"""The Python side of the Playwright protocol, backed by Juggler.

⛔ EVERY SHAPE IN THIS FILE WAS MEASURED, NOT DEDUCED. `scripts/capture_protocol.py`
records a real session against the Node driver, and the initializers, the object
parentage, the event names and the ordering below come from that recording. The
difference matters: reading `_impl` tells you which initializer fields are
CONSUMED today, and the fields a future code path will want are exactly the ones
that reading cannot show you.

**WHAT THE RECORDING SAID, and some of it is not what you would guess:**

- `goto`, `click`, `fill`, `title`, `content` and `querySelector` are sent to
  the **Frame**, not the Page. The Page owns almost nothing.
- `mouseMove` IS sent to the Page. It used to arrive nineteen times for one
  click in a humanised session, because the in-process client's cursor
  travelled; the walk is the server's now (`pointer.py`), so a click arrives
  once, from every client, and the page still sees the walk.
- `BrowserContext` is created with three children already alive - `Debugger`,
  `Tracing`, `APIRequestContext` - and each is announced BEFORE the context that
  names it, then re-parented with `__adopt__`.
- A `Frame` is created before its `Page` and adopted afterwards, so the Page
  initializer can point at a `mainFrame` that already exists.

**THE ORDER IS THE PROTOCOL.** `Connection.dispatch` looks a guid up in a plain
dict and raises `Cannot find object` when it is missing, so a `__create__` that
arrives after the message naming it is not a race that usually works: it is a
hard failure. Everything here creates first and returns the channel second.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import pathlib
import queue
import sys
import tempfile
import secrets
import threading
import collections
import time
import warnings
from typing import Tuple, Any, Callable, Dict, List, Optional

from invisible_core.juggler import PageActs, popup_number
from invisible_core.juggler import connection as juggler
from invisible_core.juggler.actions import Actions
from invisible_core.juggler.deadline import Deadline
from . import _bindings, dialogs, perimeter
from ._reaped import SessionRemoval
from ._threads import ThreadStarterLease
from .pointer import Pointer
from .dispatcher import (Dispatcher, ExpectNotMet, ProtocolException,
                         Server, current_call)
from invisible_core.juggler.injected import (ContextDestroyed, EvaluationError,
                                             InjectedScript, js_truthy)
from invisible_core.juggler.keyboard import MODIFIER_MASK
from invisible_core.juggler.keyboard import layouts_for as keyboard_layouts_for
from invisible_core.juggler.keyboard import profiles_pref
from invisible_core.juggler.lifecycle import Lifecycle

# ⛔ RE-EXPORTED ON PURPOSE, not merely imported. These leaf helpers moved out
# of this file so that the classes below read as one story instead of being
# interleaved with functions - but the transport tests import `_serialize`
# from HERE, and a move that breaks its callers to tidy a file is not a
# tidy-up. One definition, two names to reach it. (The profile helpers and the
# `user.js` writer are the core's since 0.30.0, and their tests are there.)
from ._arguments import Argument, refuse_handles
from ._marshal import (_js_number, _as_script, _button, _caller_timeout,
                       _console_text,
                       _deserialize, _guid_of,
                       _headers_array, _js_string, _location,
                       _resource_type, _serialize)
# ⛔ THE PARSER IS THE CORE'S, and briefly it was not: a copy of it lived
# here for the length of one fix. Two readings of what a proxy is would be
# the same duplication that produced the defect, one layer down.
from invisible_core import GeoTimezoneError, SessionLocale, parse_proxy
from invisible_core._exit import Exit
from invisible_core._udp_exit import ExitCache, launch_proxy_command, own_proxy_context, server_text, stun_servers

from invisible_core import write_user_js
from invisible_core.juggler import (SessionFiles, domain_matches, host_of,
                                    only_set, read_version, remove_profile)












# ── the leaves we do not implement, and say so ──────────────────────────────
class DisposableDispatcher(Dispatcher):
    """The handle `add_init_script` gives back so a caller can remove it.

    ⛔ IT IS PART OF THE CONTRACT, NOT AN EXTRA. `_page.py` and
    `_browser_context.py` both wrap the reply in `from_channel(...)`, so a
    server that answers `None` does not merely lose the handle - it raises
    `AttributeError: 'NoneType' object has no attribute '_object'` inside the
    client, on a call that otherwise worked. The first implementation here
    returned None and that is exactly what happened.
    """

    TYPE = "Disposable"
    METHODS = {"dispose": "op_dispose"}

    def __init__(self, server, parent, undo) -> None:
        self._undo = undo
        super().__init__(server, parent, {})

    def op_dispose(self, params: Dict) -> Any:
        try:
            self._undo()
        except Exception:
            # ⛔ A caller tidying up must not be handed an error because the
            # page it belonged to is already gone.
            pass
        self.dispose()
        return None


class RefusingDispatcher(Dispatcher):
    """An object that exists so the tree is well formed, and refuses the rest.

    ⛔ IT EXISTS BECAUSE THE PROTOCOL REQUIRES IT, NOT BECAUSE WE SUPPORT IT.
    `BrowserContext`'s initializer names a `tracing`, a `debugger` and a
    `requestContext`, and `_browser_context.py` reads all three with
    `from_channel` at construction time. Leaving them out does not disable
    tracing: it raises a KeyError before any page exists.

    So they are created, and every method on them refuses with a reason. That is
    the whole of section 5.4: out of perimeter must FAIL LOUDLY, never no-op and
    never AttributeError.
    """

    REASON = "not implemented"

    def call(self, method: str, params: Dict) -> Any:
        if method in self.METHODS:
            return super().call(method, params)
        raise ProtocolException(
            "%s.%s is outside what invisible_playwright implements: %s. This "
            "is a deliberate refusal, not a gap - see "
            "32-stacco-da-playwright.md section 5.4."
            % (self.TYPE, method, self.REASON))


class TracingDispatcher(RefusingDispatcher):
    TYPE = "Tracing"
    REASON = ("tracing is outside the automation core; it records a session "
              "for the trace viewer and drives none of it")
    METHODS = {"tracingStop": "stop_noop", "tracingStopChunk": "stop_noop"}

    def stop_noop(self, params: Dict) -> Any:
        # ⛔ These two answer instead of refusing because `close()` calls them
        # on the way out: refusing here would turn every clean shutdown into an
        # error about a feature the caller never asked for.
        return {"artifact": None}


class DebuggerDispatcher(RefusingDispatcher):
    TYPE = "Debugger"
    REASON = "the inspector and its paused state are not part of this fork"


class APIRequestContextDispatcher(RefusingDispatcher):
    TYPE = "APIRequestContext"
    REASON = ("APIRequestContext performs HTTP outside the page, which is not "
              "browser automation and carries none of the browser fingerprint")
    METHODS = {"dispose": "dispose_self"}

    def dispose_self(self, params: Dict) -> Any:
        self.dispose()
        return None


# ── handles ─────────────────────────────────────────────────────────────────
#: What `_retry` prints when an action on a handle times out. The loop takes a
#: selector for its message and never queries it once an element is given, so
#: this is a label rather than a lookup - and `None not actionable in 30s` is
#: what the alternative reads like.
_HANDLE = "<element handle>"

#: ⛔ ABSENT, NOT "FINISHED WITH NO ERROR". `BrowserDispatcher._finished_early` keeps the error of a download the
#: engine finished before it announced it, and a download that SUCCEEDED has `None` for an error: popping with a
#: `None` default and testing `is not None` read a success as "nothing was recorded", so the artifact was never
#: marked finished and `save_as`, `path` and `failure` waited forever on a download that was complete. This
#: marker is what a pop returns when nothing was recorded, so the two are told apart.
_NOT_FINISHED_EARLY = object()
#: How many finishes of downloads not announced yet a browser keeps (see `BrowserDispatcher._on_download_finished`).
_EARLY_FINISHES_KEPT = 64


def _key_delay(params: Dict) -> Optional[float]:
    """The caller's `delay` for a key operation, in milliseconds, or None.

    ⛔ ONE PLACE READS IT, for the same reason `_act_opts` and `_pointer` exist:
    six key operations take it, and the copies that each read it on their own
    were how `page.type(sel, text, delay=100)`, `locator.type`,
    `press_sequentially` and `locator.press(delay=...)` came to accept it and
    drop it, while `keyboard.type` and the element-handle `type` honoured it.

    It means two things and the callers say which: for `type` it is the gap
    between two keys, for `press` the time the key stays down, as Playwright
    documents both. Either way it overrides the session's hand rather than
    replacing a rhythm that is otherwise missing.
    """
    delay = params.get("delay")
    return None if delay is None else float(delay)

#: How the session's SEED reaches this server, which otherwise knows no seed at
#: all. The launcher composes the pref dict in full and `op_launch` already
#: receives it, so this adds no plumbing; `op_launch` takes the key back out
#: before writing `user.js`, so it never reaches a profile.
#:
#: ⛔ THE SEED CROSSES, NOT A PERSONA, and the second consumer is what settled
#: it. This carried a ready-made `TypingPersona` while the keyboard was the
#: only thing that wanted a rhythm. Then the click wanted one too, from a
#: DIFFERENT persona drawn from the same seed, and a transport carrying one
#: built object would have had to grow a second field - then a third. What is
#: actually session-scoped is the seed; a persona is something you build where
#: you use it.
#:
#: ⛔ NOT under `stealthfox.*`. That prefix means "the patched binary reads
#: this", and a reader who found this key there would go looking in C++ for
#: something answered in Python.
SESSION_SEED_PREF = "invisible.server.session_seed"

#: The motion-duration cap `humanize=<seconds>` implies, in MILLISECONDS.
#:
#: ⛔ IT TRAVELS RATHER THAN BEING RE-DERIVED HERE, and in milliseconds because
#: Gecko has no float pref type - `1.0` written as a number arrives with the
#: right value and the wrong type. The cap is decided once, by
#: `_cursor.max_seconds_for`, from the caller's `humanize=`; the server applying
#: a cap of its own would be a second answer to a question the caller answered,
#: and would show up as a drag that ignores a budget every click obeys.
MOTION_BUDGET_PREF = "invisible.server.motion_budget_ms"

#: WHETHER THIS SERVER DRAWS THE POINTER'S WALK (`pointer.py`): true when the
#: launcher chose the Python generator (`_cursor.resolve_cursor_engine`). It
#: travels like the seed, for the same reason: the choice is made once, by the
#: caller's `humanize=` and the environment, and this server answering it by
#: itself would be a second answer. False with a seed present is a session whose
#: pointer is the engine's own (`binary`) or nobody's (`off`): drawing a path
#: here as well would humanise twice.
POINTER_PREF = "invisible.server.pointer"

#: Set by the launcher's `build_prefs` on every pref dict it composes, and taken
#: out here like the three above: the profile a launch writes is a composed
#: session, or the server composes one (`session_for_launch`).
COMPOSED_PREF = "invisible.server.composed"
#: WHERE THE SESSION MEASURES A SOCKS5 PROXY'S UDP EXIT FROM (`udp_stun_servers=` of the launch, "ip:port" or "[ipv6]:port" joined by
#: commas). Like the seed it rides in the prefs the launcher composes, because that dict is the one thing that
#: reaches this server from the session, and it is taken out in `op_launch` before the profile is written: it is
#: a parameter of the Python launch, never a browser declaration. The server keeps it on the browser, so the launch
#: and every later `new_context(proxy=...)` measure with the SAME list. The engine is given the same list by the core, as the pref
#: `stealthfox.network.exit_stun_servers` it observes the IPv6 address of the exit from (`build_prefs` hands the core this list): that
#: one stays in the profile, this key does not.
UDP_STUN_PREF = "invisible.server.udp_stun_servers"
#: THE EXIT OF THE LAUNCH (`SessionGeo.exit`, the core's `Exit`: the address a site sees, the IPv4 and IPv6 exits, what the UDP relay
#: carried), made by the launcher's geo step and handed to this server the same way as the list above: in the prefs, as the JSON of
#: `Exit.to_wire()`, taken out in `op_launch` before the profile is written. ONE fact, written in `build_prefs` and read in
#: `session_exit`: the verdict `launch_proxy_command` declares is `exit.udp_verdict` (`unmeasured` when there is no exit), and the
#: served browser keeps the whole exit as the exit of the launch's proxy (`ExitCache.remember`), so a context given the same proxy
#: shows the same exit without measuring it again.
EXIT_PREF = "invisible.server.exit"
#: THE SEED OF THE SESSION, as the position it declares is drawn from it (`position_to_declare(seed, ...)`): the same seed the launch
#: drew its own position with, so a context with a proxy of its own draws the position of ITS exit from the same hand. It travels
#: whether or not the session humanises. It is NOT `SESSION_SEED_PREF`, which is the same number: `session_seed is None` is how the server
#: reads "the caller turned humanising off" in three places that have no signal of their own (the typing rhythm of `Actions`, built from
#: `self.session_seed` at `BrowserDispatcher` (the `session_seed=self.session_seed` of the page's acts); the reader's pause of a dialog,
#: `dialogs.plan_answer_ms(self.browser.session_seed, ...)`, where None is "no pause"; and the walk of the pointer, which also has `draws`
#: and the budget), and a seed that always travelled would humanise typing and dialogs of a session that asked for a machine
#: (`test_session_transport.py` and `test_cursor_wiring.py` pin that `SESSION_SEED_PREF` is absent with humanising off). Like every key of this
#: block it is taken out in `op_launch` before the profile is written.
GEO_SEED_PREF = "invisible.server.geo_seed"
#: The persona's keyboards, as Windows writes its input profiles (LANGID:KLID
#: joined by semicolons, the language's first), decided by the core from the
#: session's language AND country (`keyboard.profiles_for`). Server-only, like
#: the seed: taken out of the prefs before the profile is written.
from invisible_core.juggler.keyboard import KEYBOARD_LAYOUT_PREF  # noqa: E402


def take_session_motion(prefs: Dict) -> tuple:
    """Split the launch prefs into what the BROWSER gets and what the SESSION
    keeps: the seed of its rhythms, and the budget one movement may spend.

    ⛔ A FUNCTION RATHER THAN THREE LINES INSIDE `op_launch`, because the thing
    worth testing is that the keys come OUT: a version that read them and forgot
    to remove them would behave identically in every observable way except for
    writing a session identifier into the profile, which no test that drives a
    browser would notice.

    ⛔ A MALFORMED VALUE RAISES rather than falling back to no rhythm. Emitting
    input at pipe speed is precisely the failure these personae exist to
    remove, and a fallback would make it the quiet default whenever the
    launcher sent something unexpected.
    """
    rest = dict(prefs)
    seed = rest.pop(SESSION_SEED_PREF, None)
    budget_ms = rest.pop(MOTION_BUDGET_PREF, None)
    rest.pop(POINTER_PREF, None)
    rest.pop(COMPOSED_PREF, None)
    rest.pop(UDP_STUN_PREF, None)
    rest.pop(EXIT_PREF, None)
    rest.pop(GEO_SEED_PREF, None)
    return (rest,
            (None if seed is None else int(seed)),
            (None if budget_ms is None else int(budget_ms) / 1000.0))


def session_udp_stun_servers(prefs: Dict) -> Optional[list]:
    """The STUN servers the launcher named (`UDP_STUN_PREF`), validated again, or None for the defaults. Read
    BEFORE `take_session_motion` takes the key out."""
    value = prefs.get(UDP_STUN_PREF)
    if not value:
        return None
    return [server_text(server) for server in stun_servers(str(value).split(","))]


def session_geo_seed(prefs: Dict) -> Optional[int]:
    """The seed of the session the launcher named for the position of a context's exit (`GEO_SEED_PREF`), or None when it named none.
    Read BEFORE `take_session_motion` takes the key out."""
    value = prefs.get(GEO_SEED_PREF)
    return None if value is None else int(value)


def session_exit(prefs: Dict) -> Optional[Exit]:
    """The exit the launcher measured (`EXIT_PREF`, the JSON of `Exit.to_wire()`), or None when it named none or a form the core does
    not read (`Exit.from_wire` refuses any other): such a proxy is declared `unmeasured`, never `coherent`. Read BEFORE
    `take_session_motion` takes the key out."""
    value = prefs.get(EXIT_PREF)
    if not isinstance(value, str):
        return None
    try:
        return Exit.from_wire(json.loads(value))
    except ValueError:
        return None


def session_for_launch(prefs: Dict, executable: str, proxy: Optional[Dict] = None) -> tuple:
    """What a launch writes into its profile and adds to its environment: always a
    composed session. Returns (prefs, session_env).

    ⛔ A LAUNCH THAT NAMES NO SESSION IS FIREFOX READING THE HOST. The launcher
    (`InvisiblePlaywright`, `launch_server`) composes the session, marks its prefs
    (COMPOSED_PREF) and sends the environment it composed; a bare
    `BrowserType.launch` from any other client of this server named only the
    prefs it chose, usually none, and `user.js` held nothing of the core's. That
    browser was the engine with Mozilla's defaults: no persona, every value a page
    reads taken from the machine, and on Linux the first-run policy tab of
    TelemetryReportingPolicy (the Terms of Use not accepted), a second tab in the
    first window that `Browser.newPage` refuses with "Unexpected number of tabs in
    the new window: 2". Measured 2026-11-11 on firefox-61 and on the firefox-62
    candidate, 15 of 15 bare launches.

    And the PREFS ARE HALF OF IT. The engine reads its font list at startup from
    the manifest an environment variable names (`build_env`); without it the
    engine lists the fonts of the machine. So an unmarked launch gets the session
    `InvisiblePlaywright()` composes with the server's defaults (a new seed,
    humanize off as in `launch_server`): its prefs, with the caller's on top, and
    the variables of its environment, which `op_launch` adds wherever the caller
    named none of the same name. A marked launch comes with both already.

    `proxy` is the launch's own (`launch(proxy=...)`): the session is composed
    through it as `InvisiblePlaywright(proxy=...)` composes, so the egress it
    measures there (timezone, locale) and the network it declares are the proxy's,
    not this machine's. The engine is told the proxy by `op_launch`, as before.
    """
    if COMPOSED_PREF in prefs:
        return dict(prefs), {}
    from invisible_playwright._session import default_session
    session_prefs, session_env = default_session(executable, proxy)
    # The exit is the one `default_session` measured, never one the caller wrote.
    return dict(session_prefs, **{k: v for k, v in prefs.items() if k != EXIT_PREF}), dict(session_env)


def session_draws_pointer(prefs: Dict) -> bool:
    """Did the launcher ask this server to draw the pointer's walk? Read from
    the prefs BEFORE `take_session_motion` takes the key out."""
    return bool(prefs.get(POINTER_PREF))


def _launch_environment(named) -> Dict[str, str]:
    """The environment a launched browser gets, from what the caller named.

    `named` is the protocol's `env`: a list of ``{"name", "value"}`` pairs,
    or nothing. Naming nothing (no list, or an empty one) means "inherit this
    process's environment"; naming anything means "this, and only this" - so
    a variable the caller left out is a variable the browser does not get.
    The `None` half of a hidden surface's `launch_env()` depends on the
    second sentence, and the network of a bare launch on the first.
    """
    if not named:
        return dict(os.environ)
    return {e["name"]: e["value"] for e in named}


def _upload_paths(server: "JugglerServer", params: Dict, context: Optional["BrowserContextDispatcher"] = None) -> list:
    """The local paths a `setInputFiles` request stands for.

    ⛔ ONE READER, because there are two senders. The same request arrives at
    the Frame (a selector) and at the ElementHandle (a chooser already holding
    the input), and the wire shape is the same for both. Two dispatchers each
    unpacking that by hand is two places that know one fact, and the second
    one is always the one that falls behind.

    ⛔ THREE SHAPES, AND ONLY ONE WAS READ. The client sends `localPaths` for
    files, `localDirectory` for a folder (`<input webkitdirectory>`), and
    `payloads` - name, MIME type and base64 bytes - when the caller hands
    over content instead of a path. Only `localPaths` was read, so the other
    two became an EMPTY upload: the input was cleared, `change` fired with
    no files, and the call returned as if it had worked. Measured on 0.25.7:
    a payload `note.txt` arrived as `files.length == 0`.

    A payload is written to a file this session owns and goes through the
    same engine command as a path, so the page receives it the way it
    receives a file a user picked - and, as for a user's pick, Firefox derives
    the file's type from its name; the payload's `mimeType` is not carried.
    `streams` are what a client on a REMOTE connection (`connect`) sends for a
    path: it copied each file into a `WritableStream` made by
    `createTempFiles` (`BrowserContextDispatcher.op_create_temp_files`) and
    names those streams here. Each one is a file of this session, already
    closed, and goes through the engine like any other path.

    ⛔ A STREAM IS USABLE ONLY BY THE CONTEXT THAT MADE IT. `context` is the
    one of the frame or the handle doing the `setInputFiles`; a stream that is
    not its child is answered as the stock server answers a guid outside the
    connection (`streams[i]: no object with guid <g>`), whether it belongs to
    another context of the same client or to another client's. Without a
    context no stream is usable.

    ⛔ A FOLDER IS REFUSED, BY NAME. The engine's `Page.setFileInputFiles`
    takes files: handed the folder's path it took the TAB down (the next call
    answered "cannot find session"), measured on firefox-34 and on the engine
    after it. Read as an empty list, as before, the engine answered with an
    exception naming neither the folder nor the reason. Both are worse than
    saying it. A folder over `connect` is `directoryStream` (and
    `createTempFiles` with a `rootDirName`): the same sentence.
    """
    directory = params.get("localDirectory")
    if directory:
        raise _folder_refused(directory)
    if params.get("directoryStream"):
        raise _folder_refused("a folder streamed by the client")
    streams = params.get("streams")
    if streams:
        return [_streamed_file(server, channel, context, "streams[%d]" % n) for n, channel in enumerate(streams)]
    raw = params.get("localPaths") or params.get("files")
    if raw:
        return [entry.get("name") if isinstance(entry, dict) else entry
                for entry in raw]
    return [server.stage_upload(payload)
            for payload in params.get("payloads") or []]


def _folder_refused(what: str) -> ProtocolException:
    """The refusal of an upload of a folder, in the one sentence every door of it says."""
    return ProtocolException(
        "set_input_files with a folder (%s) is not supported: the engine "
        "takes files, so pass the files inside it instead" % what)


def _streamed_file(server: "JugglerServer", channel: Any, context: Any, where: str) -> str:
    """The path of the file a `streams` entry of `setInputFiles` names: a `WritableStream` of `context` that the client closed.

    The sentences are the stock server's (`_tChannelImplFromWire`, playwright 1.61.0 coreBundle.js:18308-18318): `<where>: no object with guid <g>`,
    `<where>: object with guid <g> has type <t>, expected WritableStream`. A stream of another context is "no object": it is not in the scope the
    request came from.
    """
    guid = channel.get("guid") if isinstance(channel, dict) else None
    if not isinstance(guid, str):
        raise ProtocolException("%s: expected guid for WritableStream" % where)
    stream = server._objects.get(guid)
    if stream is None or (isinstance(stream, WritableStreamDispatcher) and (context is None or stream.parent is not context)):
        raise ProtocolException("%s: no object with guid %s" % (where, guid))
    if not isinstance(stream, WritableStreamDispatcher):
        raise ProtocolException("%s: object with guid %s has type %s, expected WritableStream" % (where, guid, stream.TYPE))
    if not stream.closed:
        raise ProtocolException(
            "the stream %s is not closed: the client has not finished copying the file, and the page would read half of it" % guid)
    return stream.path


#: Names a Windows file system opens as a DEVICE, not a file (`CON`, `NUL`, `COM1`...), with or without an extension.
_WINDOWS_DEVICES = frozenset(["CON", "PRN", "AUX", "NUL"] + ["COM%d" % n for n in range(1, 10)] + ["LPT%d" % n for n in range(1, 10)])
_BACKSLASH, _NUL = chr(92), chr(0)


def _upload_file_name(name: Any) -> str:
    """The name a client gave a file it streams, if and only if it is ONE file name.

    ⛔ THE NAME IS WHAT A CLIENT CHOSE, and it is joined to a folder of this machine. `stage_upload` reduces a payload's name to its last component
    and writes it; here the name is REFUSED when it is anything else, because a path that is not a bare name is a client that means something
    other than "a file called this" (a folder, a way out of the call's folder), and writing it somewhere is the wrong answer to that.
    """
    if not isinstance(name, str) or not name:
        raise ProtocolException("a streamed file needs a name: the page reads it as File.name")
    bad = (name in (".", "..") or "/" in name or _BACKSLASH in name or _NUL in name
           or os.path.isabs(name) or os.path.splitdrive(name)[0] != "")
    if os.name == "nt":
        bad = (bad or ":" in name or name[-1] in ". "
               or name.split(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES)
    if bad:
        raise ProtocolException(
            "the name %r of a streamed file is not a file name: it must be one name, with no folder, no drive and no '..' in it" % name)
    return name


#: The four numbers JSON cannot carry, as the engine names them in a
#: RemoteObject's `unserializableValue` (`juggler/content/Runtime.js`).
_UNSERIALIZABLE = {"NaN": float("nan"), "-0": -0.0,
                   "Infinity": float("inf"), "-Infinity": float("-inf")}


def _remote_value(remote: Dict) -> Any:
    """The value of a RemoteObject that carries no objectId: a primitive."""
    if "unserializableValue" in remote:
        return _UNSERIALIZABLE[remote["unserializableValue"]]
    return remote.get("value")


#: Calls what the caller's script produced with the receivers, then the
#: argument: Playwright's utility script calls `result(...args)` on what
#: `eval` produced.

# The names a page and a caller use for a permission (`grant_permissions(["geolocation"])`, the ones of
# `navigator.permissions`) are not the names the engine keeps them under (`geo`, `desktop-notification`): the
# engine's permission manager knows a grant only by its own name, and a name it does not know is stored as
# nothing, so the page is still asked, or refused, as if nothing had been granted. This is the table of the
# Playwright client for this browser (playwright-core `ffBrowser.js`, `doGrantPermissions`), and a name outside
# it is an error there as it is here: a grant that does nothing, in silence, is worse than a refusal.
_WEB_PERMISSION_TO_ENGINE = {
    "geolocation": "geo",
    "persistent-storage": "persistent-storage",
    "push": "push",
    "notifications": "desktop-notification",
    "screen-wake-lock": "screen-wake-lock",
}


def _engine_permissions(permissions) -> List[str]:
    engine_names = []
    for permission in permissions:
        if permission not in _WEB_PERMISSION_TO_ENGINE:
            raise ProtocolException("Unknown permission: %s" % (permission,))
        engine_names.append(_WEB_PERMISSION_TO_ENGINE[permission])
    return engine_names

_CALL = "(f, ...a) => f(...a)"
#: Reads a caller's object by value, from the reference that holds it.
_READ = "o => o"
#: The receivers of `eval_on_selector_all`: one array, in the caller's world.
_ARRAY = "(...a) => a"
#: The queries of a selector with an ELEMENT as root, which the core's `InjectedScript.query_selector` and `query_selector_all` cannot be asked (they pass `document`):
#: the injected script's own `querySelector(parsed, root, strict)` and `querySelectorAll(parsed, root)`, the ones stock runs with `scope || document`
#: (`FrameSelectors.query`, `queryAll`). The list of a `querySelectorAll` is read once (`FrameDispatcher._all`) and released there.
_QUERY_IN = ("(injected, root, selector, strict) => injected.querySelector("
             "injected.parseSelector(selector), root, strict) || null")
_QUERY_ALL_IN = ("(injected, root, selector) => injected.querySelectorAll("
                 "injected.parseSelector(selector), root)")
#: Playwright's own sentence for a node that is no longer in the document (`throwElementIsNotAttached`).
_NOT_ATTACHED = "Element is not attached to the DOM"
#: The waits between the turns of an action that retries, in seconds (`ElementHandle._retryAction`: 0, 20, 100, 100, then 500 ms for every turn after).
_RETRY_WAITS = (0.0, 0.02, 0.1, 0.1, 0.5)


def _object_lookup(dispatcher):
    """The server's registry as a function of a guid, for the handles an argument names; None where there is no server to ask."""
    return getattr(getattr(dispatcher, "server", None), "object", None)


def _call_callers_function(injected: InjectedScript, context: str, function: str,
                           receivers, argument: Argument, *, by_value: bool) -> Dict:
    """`function(...receivers, arg)` in the caller's world: the argument goes
    as a protocol value (or as the object the decoder made of it, see
    `_arguments`), never into a text. `_CALL` is the same text whatever the
    argument is: it is what the caller's code sees in `new Error().stack`."""
    return injected.call_raw(
        context, _CALL,
        [{"objectId": function}] + [{"objectId": r} for r in receivers]
        + [argument.call_argument()],
        by_value=by_value)


class _Predicate:
    """The caller's `wait_for_function` predicate, turn by turn, as
    Playwright's poll runs it ([B340]): the script is evaluated once in a
    world, and when it produced a function, that function is called again on
    every turn after, with the argument (Playwright keeps it as
    `evaledExpression`); a script that is not a function is evaluated again on
    each turn. A world that goes takes the function with it, and the next turn
    evaluates the script in the new one."""

    def __init__(self, injected: InjectedScript, frame_id: str, params: Dict, *,
                 objects=None) -> None:
        self.injected = injected
        self.frame_id = frame_id
        self.params = params
        self.objects = objects
        #: (context, objectId) of the function, in the world that made it.
        self.function: Optional[tuple] = None
        #: The argument, decoded ONCE for the world the function lives in and
        #: kept across the turns (stock parses its arguments once, too); a new
        #: world has new objects, so a new one.
        self.argument: Optional[Argument] = None

    def turn(self) -> Optional[Dict]:
        """The value as a RemoteObject when JavaScript judges it truthy, None
        when not; a falsy object is released here. `ContextDestroyed` passes
        through, and any other failure releases the function first."""
        injected = self.injected
        context = injected.caller_context(self.frame_id)
        try:
            if self.function is None or self.function[0] != context:
                self.function = None
                self._drop_argument()
                remote = injected.evaluate_raw(
                    context, _as_script(self.params["expression"]))
                if remote.get("type") != "function":
                    return self._judged(context, remote)
                self.function = (context, remote["objectId"])
            if self.argument is None:
                self.argument = Argument(injected, context, self.frame_id,
                                         self.params.get("arg"), self.objects)
            return self._judged(context, _call_callers_function(
                injected, context, self.function[1], (), self.argument,
                by_value=False))
        except ContextDestroyed:
            self.function = None
            raise
        except BaseException:
            self.release()
            raise

    def _judged(self, context: str, remote: Dict) -> Optional[Dict]:
        if js_truthy(remote):
            return remote
        if "objectId" in remote:
            self.injected.release(context, remote["objectId"])
        return None

    def _drop_argument(self) -> None:
        argument, self.argument = self.argument, None
        if argument is not None:
            argument.release()

    def release(self) -> None:
        self._drop_argument()
        if self.function is not None:
            context, object_id = self.function
            self.function = None
            self.injected.release(context, object_id)


def _run_callers_code(injected: InjectedScript, frame_id: str, params: Dict,
                      receivers=(), *, by_value: bool, objects=None) -> Dict:
    """THE ONE PLACE the caller's code runs ([B340]), the way Playwright's
    utility script runs it: the caller's text is evaluated as a script in the
    caller's world (`_as_script`), and when what it produced is a function,
    that function is called with the receivers and the argument. The engine's
    RemoteObject comes back, by value or by reference.

    ⛔ THE PAGE SEES THE CALLER'S TEXT AND NOTHING ELSE. Until [B340] it was
    put inside `(() => { const r = (TEXT); return typeof r === 'function' ?
    r(ARG) : r; })()`, which refused every statement ("missing ) in
    parenthetical" on `setTimeout(...);`, which Playwright runs) and was this
    package's own code around the caller's, in a place a page can look at. The
    call that follows is a protocol call like every other this server makes.

    Sent once ([B285]): a world that goes under it is `ContextDestroyed`. The
    function's reference is released after its call, and an object read by
    value after the read, so a call leaves nothing behind in the page.

    THE ARGUMENT IS READ BEFORE THE CODE RUNS, as Playwright's node side reads
    it (`_arguments.Argument`): a handle that cannot be used is refused with
    Playwright's own text and the caller's code never starts. `objects` is the
    registry the handles are looked up in.
    """
    context = injected.caller_context(frame_id)
    argument = Argument(injected, context, frame_id, params.get("arg"), objects)
    try:
        remote = injected.evaluate_raw(context, _as_script(params["expression"]))
        if remote.get("type") == "function":
            try:
                return _call_callers_function(injected, context, remote["objectId"],
                                              receivers, argument, by_value=by_value)
            finally:
                injected.release(context, remote["objectId"])
        if by_value and "objectId" in remote:
            try:
                return injected.call_raw(context, _READ,
                                         [{"objectId": remote["objectId"]}],
                                         by_value=True)
            finally:
                injected.release(context, remote["objectId"])
        return remote
    finally:
        argument.release()


def _refuse_parameter(operation: str, parameter: str):
    """Refuse one parameter of a served operation with the sentence `perimeter.REFUSED_PARAMETERS` holds for it.

    ⛔ THE ONLY WAY A PARAMETER IS REFUSED, so that the inventory and the code cannot drift: the test of the refusals reads
    every call of this function in the file and holds it to that table, both ways."""
    raise ProtocolException(perimeter.parameter_refusal(operation, parameter))


def _refuse_unserved_screenshot_parameters(params: Dict) -> None:
    """⛔ WHAT STOCK DOES BY MODIFYING THE PAGE IS REFUSED, NOT IGNORED, AND BEFORE THE PAGE IS TOUCHED. `mask`, `style` and
    `animations="disabled"` change the page before the picture in Playwright; this server took them without reading them, and the
    picture came back as if they had not been written. `caret="initial"` asks for the text caret to be drawn, which the engine never
    does. `omitBackground` with png is Firefox's own `Not implemented` (stock reaches it only for png). The sentences are
    `perimeter.REFUSED_PARAMETERS`'.

    ⛔ THE ONE CHECK, CALLED FIRST BY THE PAGE'S SCREENSHOT AND BY THE ELEMENT'S (a locator's is the element's): the element's call
    scrolls the element into view and measures it, and a call that is going to be refused must not have done either. It reads
    `params` and nothing else, so calling it again with the same parameters, as the element's call does through the page's, answers
    the same."""
    if params.get("mask"):
        _refuse_parameter("screenshot", "mask")
    if params.get("style"):
        _refuse_parameter("screenshot", "style")
    if params.get("animations") == "disabled":
        _refuse_parameter("screenshot", "animations")
    if params.get("caret") == "initial":
        _refuse_parameter("screenshot", "caret")
    if params.get("omitBackground") and params.get("type") != "jpeg":
        _refuse_parameter("screenshot", "omitBackground")


def _round_px(value: float) -> int:
    """To the nearest whole pixel, halves up (Python's `round` goes to even: 0.5 -> 0, 1.5 -> 2)."""
    import math
    return int(math.floor(value + 0.5))


class ElementHandleDispatcher(Dispatcher):
    TYPE = "ElementHandle"
    METHODS = {
        "dispose": "op_dispose",
        "boundingBox": "op_bounding_box",
        "checkHitTarget": "op_check_hit_target",
        "evaluateExpression": "op_evaluate",
        "textContent": "op_text_content",
        "innerText": "op_inner_text",
        "innerHTML": "op_inner_html",
        "inputValue": "op_input_value",
        "getAttribute": "op_get_attribute",
        "scrollIntoViewIfNeeded": "op_scroll_into_view",
        "screenshot": "op_screenshot",
        "ownerFrame": "op_owner_frame",
        "contentFrame": "op_content_frame",
        "getProperty": "op_get_property",
        "getPropertyList": "op_get_property_list",
        "jsonValue": "op_json_value",
        # Actions. The wire names are the client's, read from `_element_handle`
        # rather than guessed: `selectOption` is camelCase and the other eight
        # are not, which is exactly the kind of asymmetry a guess gets wrong.
        "click": "op_click",
        "hover": "op_hover",
        "fill": "op_fill",
        "type": "op_type",
        "press": "op_press",
        "focus": "op_focus",
        "check": "op_check",
        "uncheck": "op_uncheck",
        "selectOption": "op_select_option",
        "setInputFiles": "op_set_input_files",
        # What the client sends a handle and this table lacked, each through the
        # path its sibling has: the Frame's queries with this element as root,
        # the injected script's state of THIS node, the actions of THIS node,
        # the caller's code with this element as its receiver.
        "querySelector": "op_query_selector",
        "querySelectorAll": "op_query_selector_all",
        "evalOnSelector": "op_eval_on_selector",
        "evalOnSelectorAll": "op_eval_on_selector_all",
        "evaluateExpressionHandle": "op_evaluate_handle",
        "isVisible": "op_is_visible",
        "isHidden": "op_is_hidden",
        "isEnabled": "op_is_enabled",
        "isDisabled": "op_is_disabled",
        "isChecked": "op_is_checked",
        "isEditable": "op_is_editable",
        "waitForElementState": "op_wait_for_element_state",
        "dblclick": "op_dblclick",
        "tap": "op_tap",
        "selectText": "op_select_text",
        "dispatchEvent": "op_dispatch_event",
    }

    def __init__(self, server, frame: "FrameDispatcher", object_id: str,
                 preview: str = "", *, world: str = "utility",
                 remote: Optional[Dict] = None, node: bool = True,
                 context: Optional[str] = None) -> None:
        self.frame = frame
        self.object_id = object_id
        # ⛔ WHETHER THE UTILITY-WORLD OBJECT IS A NODE, and what a handle can
        # be handed to the caller's code as. A node crosses worlds (`Page.
        # adoptNode`); any other object of the utility world cannot, and the
        # properties `get_property` and `get_property_list` make are of it.
        # `context` is the caller's world a "caller" handle was born in: a
        # handle of a world that has gone is not the caller's to use any more.
        self.node = node
        self.context = context
        # A caller-world PRIMITIVE has no objectId: its value is the engine's
        # RemoteObject, kept here so `json_value` can answer it [B324].
        self.remote = remote or {}
        # ⛔ WHICH WORLD THE objectId BELONGS TO, and every operation below
        # runs there. Almost every handle is born in the utility world, where
        # the rest of this server lives. A value the CALLER'S code produced in
        # its own world is made into a handle by
        # `FrameDispatcher._handle_from_caller`: a node is adopted into
        # utility, anything else stays "caller". An objectId is not portable between
        # worlds, and until 0.36.0 only `json_value` read this field: every
        # other operation on an `evaluate_handle` or `wait_for_function` result
        # asked the utility world about an objectId it had never seen and
        # failed with "Cannot find object" [B324].
        self.world = world
        # ⛔ THE PARENT IS THE FRAME, NOT THE PAGE, and the parent is not
        # bookkeeping: `_element_handle.py` does `self._frame = cast("Frame",
        # parent)` - the client learns which frame a handle belongs to from the
        # guid tree and from nothing else. With the Page as parent, every call
        # that reads a timeout off that frame died with
        # `'Page' object has no attribute '_timeout'`, an error that names
        # neither the handle nor the parentage.
        #
        # ⛔ Measured against the driver on the same session: it creates
        # ElementHandle as a child of Frame, and this server created it as a
        # child of Page. The protocol diff did not catch it because it compared
        # types, initializer fields and events - not PARENTAGE, which is now a
        # fourth dimension it checks.
        super().__init__(server, frame,
                         {"preview": preview or "JSHandle@node"})

    # ⛔ Same reason as `page` just above, one level further: an element handle
    # reaches the injected script through the frame and the page, and thirteen
    # call sites used to spell that path out.
    @property
    def injected(self) -> "InjectedScript":
        return self.page.injected


    @property
    def page(self) -> "PageDispatcher":
        return self.frame.page

    def _in_caller(self, declaration: str, *args: Dict, by_value: bool) -> Dict:
        """`declaration` called in the caller's world, where this handle
        lives, with `null` where the utility world passes the injected script:
        the same declarations serve both worlds, so there is one of each."""
        return self.injected.call_raw(
            self.injected.caller_context(self.frame.frame_id), declaration,
            [{"value": None}, {"objectId": self.object_id}] + list(args),
            by_value=by_value)

    def op_dispose(self, params: Dict) -> Any:
        if self.world == "caller":
            if self.object_id:
                self.injected.release(
                    self.injected.caller_context(self.frame.frame_id), self.object_id)
            self.dispose()
            return None
        try:
            self.injected.dispose(self.frame.frame_id, self.object_id)
        except Exception:
            # ⛔ A handle whose context is already gone is not an error worth
            # raising: the caller is tidying up, and the node it pointed at
            # stopped existing on its own.
            pass
        self.dispose()
        return None

    def op_bounding_box(self, params: Dict) -> Any:
        return {"value": self.injected.bounding_box(
            self.frame.frame_id, self.object_id)}

    def op_check_hit_target(self, params: Dict) -> Any:
        """Would an event at this MAIN-FRAME point land on this element?

        ⛔ NOT A PLAYWRIGHT METHOD, and the product no longer calls it: the
        server's own pointer (`pointer.py`) asks `Actions.hit_target` directly
        about the off-centre point it is about to aim at. It stays for whoever
        wants to ask the same question of a handle, and for the tests that pin
        the answer. The point is in the space `boundingBox` answers in, and the answer
        is the one the action's own check gives (`Actions.hit_target`): the
        same frame shift, the same shadow-aware test. A second hit test here
        would be a second definition of where a click lands.
        """
        point = params["point"]
        return {"value": self.page.actions.hit_target(
            self.frame.frame_id, self.object_id,
            (float(point["x"]), float(point["y"]))) == "done"}

    def op_evaluate(self, params: Dict) -> Any:
        """`handle.evaluate(fn, arg)` - and the SECOND argument is the point.

        ⛔ IT USED TO CALL `r(el)` AND DROP `arg` ON THE FLOOR, and that was
        not a corner: Playwright's contract is `fn(element, arg)`, so every
        caller passing data got `undefined` where their value should be. The
        expression then threw inside the page, the client turned it into an
        evaluation error, and callers that treat a failed probe as "no" - which
        is the sane way to write a probe - simply took the wrong branch in
        silence.

        ⛔ THE COST, MEASURED. The humanised cursor (then the client's, asking
        through `_hits`; the server's pointer asks the action's own hit test
        now) asked the element whether an off-centre point actually lands on
        it, passing `{x, y}` as exactly this argument. With `arg` dropped the check threw
        every single time, was caught, and answered False - so the landing
        override was never applied and EVERY click fell on the exact geometric
        centre of its element. That is the tell `_landing_override`'s own
        docstring describes: one exact number, identical in every install,
        readable from a single event. The whole landing feature was inert on
        this transport and nothing failed.

        It was found by diffing the protocol against the Node driver: the
        driver's `click` carried a `position` and ours did not.
        """
        if self.world == "caller":
            return {"value": _serialize(_remote_value(_run_callers_code(
                self.injected, self.frame.frame_id, params, [self.object_id],
                by_value=True, objects=_object_lookup(self))))}
        return {"value": _serialize(self.frame._call_on_elements(
            self.frame.frame_id, [self.object_id], params))}

    def op_evaluate_handle(self, params: Dict) -> Any:
        """`handle.evaluate_handle(fn, arg)`: `fn(element, arg)` in the
        caller's world, as `op_evaluate`, and a HANDLE of what it returned
        (`_handle_from_caller`, as the frame's `evaluate_handle`)."""
        if self.world == "caller":
            remote = _run_callers_code(
                self.injected, self.frame.frame_id, params, [self.object_id],
                by_value=False, objects=_object_lookup(self))
        else:
            remote = self.frame._call_on_elements(
                self.frame.frame_id, [self.object_id], params, by_value=False)
        return {"handle": self.frame._handle_from_caller(remote).channel}

    # ── the queries and the state of THIS element ───────────────────────────
    #
    # ⛔ THE FRAME'S, WITH THE ELEMENT AS ROOT. A selector asked of a handle is
    # looked for inside it (stock: `selectors.query(selector, options, this)`),
    # which is the Frame's own query with a root: one definition of how a
    # selector is resolved, entering frames included.
    def op_query_selector(self, params: Dict) -> Any:
        return self.frame._query_selector(params, root=self.object_id)

    def op_query_selector_all(self, params: Dict) -> Any:
        return self.frame._query_selector_all(params, root=self.object_id)

    def op_eval_on_selector(self, params: Dict) -> Any:
        return self.frame._eval_on_selector(params, root=self.object_id)

    def op_eval_on_selector_all(self, params: Dict) -> Any:
        return self.frame._eval_on_selector_all(params, root=self.object_id)

    def _state(self, state: str, *, if_detached: Optional[bool] = None) -> bool:
        """The state of THIS node, read once and not waited for (stock's
        `Frame._elementState` with `:scope`). A node that is not in the
        document has none: Playwright's own error, or `if_detached` for the
        state that is only a "no" (`isVisible`)."""
        try:
            return self.injected.element_state(
                self.frame.frame_id, self.object_id, state)
        except EvaluationError as failure:
            if "error:notconnected" not in str(failure):
                raise
            if if_detached is None:
                raise ProtocolException(_NOT_ATTACHED) from failure
            return if_detached

    def op_is_visible(self, params: Dict) -> Any:
        return {"value": self._state("visible", if_detached=False)}

    def op_is_hidden(self, params: Dict) -> Any:
        return {"value": not self._state("visible", if_detached=False)}

    def op_is_enabled(self, params: Dict) -> Any:
        return {"value": self._state("enabled")}

    def op_is_disabled(self, params: Dict) -> Any:
        return {"value": self._state("disabled")}

    def op_is_checked(self, params: Dict) -> Any:
        return {"value": self._state("checked")}

    def op_is_editable(self, params: Dict) -> Any:
        return {"value": self._state("editable")}

    def op_wait_for_element_state(self, params: Dict) -> Any:
        """Wait until THIS node is in `state`: the injected script's own
        actionability check, asked again after 0, 20, 100, 100 and then 500 ms
        (stock's `ElementHandle.waitForElementState` through `_retryAction`).
        A node that left the document is not waited for: it never will be, and
        stock says so at once."""
        state = params["state"]
        deadline = Deadline(self.frame._timeout(params))
        turn = 0
        while True:
            verdict = self.injected.element_states(
                self.frame.frame_id, self.object_id, [state])
            if verdict.get("ok"):
                return None
            if verdict.get("missing") == "error:notconnected":
                raise ProtocolException(_NOT_ATTACHED)
            if deadline.passed():
                raise TimeoutError(
                    "Timeout %dms exceeded waiting for the element to be %s"
                    % (round(deadline.seconds * 1000), state))
            time.sleep(deadline.slice(_RETRY_WAITS[min(turn, len(_RETRY_WAITS) - 1)]))
            turn += 1

    def op_text_content(self, params: Dict) -> Any:
        return {"value": self.injected.text_content(
            self.frame.frame_id, self.object_id)}

    def op_inner_text(self, params: Dict) -> Any:
        return {"value": self.injected.inner_text(
            self.frame.frame_id, self.object_id)}

    def op_inner_html(self, params: Dict) -> Any:
        return {"value": self.injected.inner_html(
            self.frame.frame_id, self.object_id)}

    def op_input_value(self, params: Dict) -> Any:
        return {"value": self.injected.input_value(
            self.frame.frame_id, self.object_id)}

    def op_get_attribute(self, params: Dict) -> Any:
        return {"value": self.injected.get_attribute(
            self.frame.frame_id, self.object_id, params["name"])}

    def op_get_property(self, params: Dict) -> Any:
        if self.world == "caller":
            remote = self._in_caller("(injected, o, n) => o[n]",
                                   {"value": params["name"]}, by_value=False)
            return {"handle": self.frame._handle_from_caller(remote).channel}
        object_id = self.injected.call(
            self.frame.frame_id,
            "(injected, o, n) => o[n]",
            {"objectId": self.object_id}, params["name"], by_value=False)
        handle = ElementHandleDispatcher(self.server, self.frame, object_id,
                                         node=False)
        return {"handle": handle.channel}

    def op_get_property_list(self, params: Dict) -> Any:
        """⛔ ONE HANDLE PER PROPERTY, and each one holds its value alive. On a
        large object this is the most expensive call in the file, which is why
        `json_value` exists and should be preferred when the values are
        serialisable."""
        if self.world == "caller":
            names = self._in_caller(
                "(injected, o) => o === Object(o) ? Object.keys(o) : []",
                by_value=True).get("value") or []
            return {"properties": [
                {"name": name, "value": self.frame._handle_from_caller(self._in_caller(
                    "(injected, o, n) => o[n]", {"value": name},
                    by_value=False)).channel}
                for name in names]}
        names = self.injected.call(
            self.frame.frame_id,
            "(injected, o) => o === Object(o) ? Object.keys(o) : []",
            {"objectId": self.object_id}) or []
        out = []
        for name in names:
            object_id = self.injected.call(
                self.frame.frame_id, "(injected, o, n) => o[n]",
                {"objectId": self.object_id}, name, by_value=False)
            handle = ElementHandleDispatcher(self.server, self.frame, object_id,
                                             node=False)
            out.append({"name": name, "value": handle.channel})
        return {"properties": out}

    def op_json_value(self, params: Dict) -> Any:
        """The handle's value, read IN THE WORLD THE HANDLE LIVES IN.

        ⛔ Almost every handle here is a utility-world one and takes the first
        branch. The exception is what `waitForFunction` hands back: the
        caller's expression ran in the page's own world, so its result exists
        only there. Reading it through the utility world asks Juggler about an
        objectId that context has never seen, and the answer is not an error a
        caller can act on - it is an evaluation failure on a handle they were
        just given.
        """
        if self.world == "caller":
            if not self.object_id:
                return {"value": _serialize(_remote_value(self.remote))}
            return {"value": _serialize(self.injected.json_value_in(
                self.frame.frame_id, "caller", self.object_id))}
        return {"value": _serialize(self.injected.call(
            self.frame.frame_id, "(injected, o) => o",
            {"objectId": self.object_id}))}

    def op_scroll_into_view(self, params: Dict) -> Any:
        """Bring the element into view, through the core's
        `InjectedScript.scroll_into_view`, the one the click path uses too.

        The core sends the engine's `Page.scrollIntoViewIfNeeded` (firefox-58):
        the page's own `scrollIntoView` through the Xray, only when the element
        is not in full view, centred. Until firefox-58 that command failed on
        every node [B184] and the core scrolled with a script in the page.
        A `rect` in the call is handed on; the public method sends none.
        """
        self.injected.scroll_into_view(self.frame.frame_id, self.object_id,
                                       params.get("rect"))
        return None

    def op_screenshot(self, params: Dict) -> Any:
        """A picture of this element: scroll it into view, take its box, and
        ask the page's own screenshot for exactly that rectangle.

        ⛔ THE BOX IS IN THE MAIN FRAME'S VIEWPORT, AND THE ENGINE'S CLIP IS IN
        DOCUMENT COORDINATES. `Page.getContentQuads` answers in the main frame's
        space whatever frame the element is in (it carries a node up every
        `<iframe>`, across processes), so the same box is right for an element
        of the page, of a frame of another site and of a frame nested in it.
        What is missing to reach the document is the main frame's scroll, read
        after the element has been scrolled in. The screenshot itself is the
        page's (`PageDispatcher.op_screenshot`): a second path would be a second
        place for the type, the quality and the scale to disagree.

        The rectangle is rounded to whole pixels outward-stable, the way
        Playwright's screenshotter does: the left and top edges to the nearest
        pixel, the size from the rounded right and bottom edges.
        """
        # ⛔ THE REFUSAL COMES BEFORE THE SCROLL AND THE MEASURE: a call that is refused must not have moved the page.
        _refuse_unserved_screenshot_parameters(params)
        # An element with no layout object (display: none, detached) cannot be scrolled to: the engine says so
        # with an exception of its own. For the caller that is the same answer as an empty box.
        try:
            self.injected.scroll_into_view(self.frame.frame_id, self.object_id, None)
            box = self.injected.bounding_box(self.frame.frame_id, self.object_id)
        except Exception:
            box = None
        if not box or box["width"] <= 0 or box["height"] <= 0:
            raise ValueError("Element is not visible")
        page = self.page
        scroll = page.injected.evaluate(
            page.frame.frame_id, "({x: window.scrollX, y: window.scrollY})") or {"x": 0, "y": 0}
        left = _round_px(box["x"] + scroll["x"])
        top = _round_px(box["y"] + scroll["y"])
        right = _round_px(box["x"] + scroll["x"] + box["width"])
        bottom = _round_px(box["y"] + scroll["y"] + box["height"])
        clip = {"x": left, "y": top,
                "width": max(right - left, 1), "height": max(bottom - top, 1)}
        return page.op_screenshot(dict(params, clip=clip))

    def op_owner_frame(self, params: Dict) -> Any:
        return {"frame": self.frame.channel}

    def op_content_frame(self, params: Dict) -> Any:
        """The frame this element CONTAINS, for an iframe.

        ⛔ Answers null rather than raising when the element is not a frame
        owner: that is what the client expects, and raising would turn an
        ordinary "this div is not an iframe" into a failed script.
        """
        result = self.page.send("Page.describeNode",
                                {"frameId": self.frame.frame_id,
                                 "objectId": self.object_id}) or {}
        content_frame_id = result.get("contentFrameId")
        if not content_frame_id:
            return {"frame": None}
        frame = self.page.frame_for(content_frame_id)
        return {"frame": frame.channel}




# ── frame ───────────────────────────────────────────────────────────────────
    # ── acting on THIS element ──────────────────────────────────────────────
    #
    # Nine, and the number is a decision. The client offers fifty-five methods on
    # a handle and this driver served fourteen, all of them reads: every action
    # answered "no method 'click'", which is honest and useless. These are the
    # ones a person migrating from Playwright hits in the first hour -
    # `page.query_selector(...).click()` is ordinary code - and the rest keep
    # reporting themselves as missing rather than being filled in for symmetry.
    #
    # ⛔ THEY GO THROUGH THE SAME `actions` AND THE SAME HAND AS THE SELECTOR
    # VERSIONS, and that is the whole design. The pointer actions (click,
    # dblclick, hover, tap, check, uncheck) are drawn by `FrameDispatcher._by_hand`
    # (`Pointer.act`): a path onto the element, a landing point of the session's
    # own, and then the core's action with the hit-target check and the
    # actionability retry. They used to call `actions` directly, and the core's
    # approach with no client cursor is ONE `mousemove` onto the exact centre of the
    # element's box and a press there: a handle click was a jump to the centre where
    # the selector's was a walk, two click behaviours with two fingerprints, which
    # is the one thing this package exists not to have.
    #
    # What differs from a selector click is exactly what SHOULD differ: the node
    # is not looked up again, because a handle names one node and re-querying
    # would find a different element with the same description (the hand aims at
    # the handle's own object, `element=`); and the node is not disposed
    # afterwards, because the caller still holds it. The keyboard and text
    # actions (fill, type, press, focus, selectText, setInputFiles) have no hand to
    # draw: their rhythm lives in the core's action, which both doors call.
    #
    # The parameter helpers are the frame's. `self.frame._timeout` rather than a
    # copy: the rules for reading a timeout, a position and the pointer flags out
    # of a request are one thing, and two readers of one wire format drift.

    def _act_args(self, params: Dict) -> Dict:
        """⛔ THE PER-ACTION OPTIONS COME THROUGH HERE TOO, and that is why
        every operation on this class uses this helper rather than spelling the
        three arguments out. `strict` is inert on a handle - the node is given,
        not looked up - but `trial` and `force` are not, and an operation that
        built its own argument set would be the one written without them.
        """
        return {"timeout": self.frame._timeout(params),
                "frame_id": self.frame.frame_id,
                "element_id": self.object_id,
                **self.frame._act_opts(params)}

    def _by_hand(self, params: Dict, run: Callable[[Any, Any], Any]) -> Any:
        """A pointer action of THIS node with the session's hand in front of it: the Frame's own (`FrameDispatcher._by_hand`, the one
        walk), aimed at the handle's object and not at a selector. `run(position, timeout)` is the plain action; it takes the position
        and the timeout the hand chose, and everything else from `_act_args`."""
        return self.frame._by_hand(params, self.frame.frame_id, _HANDLE, run, element=self.object_id)

    def op_click(self, params: Dict) -> Any:
        pointer = self.frame._pointer(params)
        self.frame._waiting_after(params, lambda: self._by_hand(
            params, lambda position, timeout: self.frame.actions.click(
                _HANDLE, **{**self._act_args(params), "timeout": timeout},
                position=position, **pointer)))
        return None

    def op_hover(self, params: Dict) -> Any:
        self._by_hand(params, lambda position, timeout: self.frame.actions.hover(
            _HANDLE, **{**self._act_args(params), "timeout": timeout}, position=position))
        return None

    def op_dblclick(self, params: Dict) -> Any:
        pointer = self.frame._pointer(params)
        # dblclick sets its own clickCount; the caller's is not a second one.
        pointer.pop("clicks", None)
        self._by_hand(params, lambda position, timeout: self.frame.actions.dblclick(
            _HANDLE, **{**self._act_args(params), "timeout": timeout},
            position=position, **pointer))
        return None

    def op_tap(self, params: Dict) -> Any:
        self._by_hand(params, lambda position, timeout: self.frame.actions.tap(
            _HANDLE, **{**self._act_args(params), "timeout": timeout}, position=position))
        return None

    def op_select_text(self, params: Dict) -> Any:
        self.frame.actions.select_text(_HANDLE, **self._act_args(params))
        return None

    def op_dispatch_event(self, params: Dict) -> Any:
        self.frame.actions.dispatch_event(
            _HANDLE, params["type"], self.frame._event_init(params),
            **self._act_args(params))
        return None

    def op_check(self, params: Dict) -> Any:
        self._by_hand(params, lambda position, timeout: self.frame.actions.check(
            _HANDLE, **{**self._act_args(params), "timeout": timeout}, position=position))
        return None

    def op_uncheck(self, params: Dict) -> Any:
        self._by_hand(params, lambda position, timeout: self.frame.actions.uncheck(
            _HANDLE, **{**self._act_args(params), "timeout": timeout}, position=position))
        return None

    def op_fill(self, params: Dict) -> Any:
        self.frame.actions.fill(_HANDLE, params["value"], **self._act_args(params))
        return None

    def op_type(self, params: Dict) -> Any:
        """One key per character, and it does NOT clear first.

        The same distinction the selector version carries: `fill` replaces,
        `type` appends. Swapping them is how a field meant to hold `bar` ends up
        holding `foobar`.
        """
        self.frame.actions.type_text(_HANDLE, params["text"],
                                     delay=_key_delay(params) or 0.0,
                                     **self._act_args(params))
        return None

    def op_press(self, params: Dict) -> Any:
        self.frame._waiting_after(params, lambda: self.frame.actions.press(
            _HANDLE, params["key"], dwell_ms=_key_delay(params),
            **self._act_args(params)))
        return None

    def op_focus(self, params: Dict) -> Any:
        self.frame.actions.focus(_HANDLE, **self._act_args(params))
        return None

    def op_select_option(self, params: Dict) -> Any:
        chosen = self.frame.actions.select_option(
            None, params.get("options") or [], **self._act_args(params))
        return {"values": chosen or []}

    def op_set_input_files(self, params: Dict) -> Any:
        """⛔ THE DOOR `FileChooser.set_files()` COMES THROUGH, and it was shut.

        A chooser already holds the input element, so the client never sends a
        selector: it asks this dispatcher for `setInputFiles`, and until now
        there was no such method here. The refusal was honest - the dispatcher
        said the operation is inside the perimeter and therefore a gap - but a
        gap it was, and the whole listening half of the file-chooser feature
        led to it.

        Same action as the Frame's, same helper reading the request: one
        upload, not two.
        """
        self.frame.actions.set_input_files(
            _HANDLE, _upload_paths(self.server, params, self.frame.page.context),
            **self._act_args(params))
        return None

class FrameDispatcher(Dispatcher):
    TYPE = "Frame"
    METHODS = {
        "goto": "op_goto",
        "querySelector": "op_query_selector",
        "click": "op_click",
        "fill": "op_fill",
        "title": "op_title",
        "content": "op_content",
        "textContent": "op_text_content",
        "innerText": "op_inner_text",
        "innerHTML": "op_inner_html",
        "inputValue": "op_input_value",
        "getAttribute": "op_get_attribute",
        "isVisible": "op_is_visible",
        "isHidden": "op_is_hidden",
        "isEnabled": "op_is_enabled",
        "isDisabled": "op_is_disabled",
        "isChecked": "op_is_checked",
        "isEditable": "op_is_editable",
        "hover": "op_hover",
        "dblclick": "op_dblclick",
        "check": "op_check",
        "uncheck": "op_uncheck",
        "focus": "op_focus",
        "blur": "op_blur",
        "selectText": "op_select_text",
        "press": "op_press",
        "type": "op_type",
        "evaluateExpression": "op_evaluate",
        "evaluateExpressionHandle": "op_evaluate_handle",
        "querySelectorAll": "op_query_selector_all",
        "queryCount": "op_query_count",
        "waitForSelector": "op_wait_for_selector",
        "waitForFunction": "op_wait_for_function",
        "waitForTimeout": "op_wait_for_timeout",
        "setContent": "op_set_content",
        "evalOnSelector": "op_eval_on_selector",
        "evalOnSelectorAll": "op_eval_on_selector_all",
        "readAll": "op_read_all",
        "selectOption": "op_select_option",
        "setInputFiles": "op_set_input_files",
        "tap": "op_tap",
        "dispatchEvent": "op_dispatch_event",
        "dragAndDrop": "op_drag_and_drop",
        "frameElement": "op_frame_element",
        "expect": "op_expect",
        "resolveSelector": "op_resolve_selector",
        "ariaSnapshot": "op_aria_snapshot",
        "drop": "op_drop",
        "registerSelectorEngine": "op_register_selector_engine",
        "waitForElementState": "op_wait_for_element_state",
        "setTestIdAttributeName": "op_set_test_id",
        "addScriptTag": "op_add_script_tag",
        "addStyleTag": "op_add_style_tag",
    }

    #: ⛔ A FRAME THAT LEFT THE PAGE STAYS HERE, and answers every call with Playwright's own error. The driver never
    #: disposes a Frame when it detaches (it disposes the Page, the contexts, the handles; the frames go with the page,
    #: or are collected when their bucket is full): a call on a detached frame reaches its dispatcher and is refused
    #: "Frame was detached". Disposing it on detach, as this class did, made the same call a call on a guid that no
    #: longer exists, and the client read it as `Target page, context or browser has been closed`: the page is not
    #: closed, and a script that handles "detached" (an iframe a framework removed) never saw it.
    detached = False

    def emit(self, method: str, params: Optional[Dict] = None) -> None:
        if method == "loadstate" and params:
            # ⛔ A LOAD STATE IS TOLD ONCE. The hand-over reconciles the frame with the lifecycle and the page's own listener then hears the
            # same `DOMContentLoaded`/`load`: whichever comes second finds the state already told and says nothing (a `page.on("load")`
            # that fired twice). A commit removes the states first, so the next document's are told again.
            state = params.get("add")
            told = bool(state) and not params.get("remove") and state in self.told_states
            if state in ("domcontentloaded", "load"):
                page = self.page
                with page._announce_lock:
                    # ⛔ KEPT FOR THE REPLAY EVEN WHEN THE CLIENT KNOWS IT ALREADY (from the snapshot of the initializer, or from the
                    # reconciliation): the replay after the announcement is what makes `page.on("load")` run for a popup that loaded
                    # before the client heard of it, once per frame and state.
                    if not page._announced and not any(
                            f is self and p.get("add") == state for f, p in page._said_before_announcement):
                        page._said_before_announcement.append((self, dict(params)))
                    if not told:
                        self._track_states(params)
                        super().emit(method, params)
                return
            if told:
                return
            self._track_states(params)
        super().emit(method, params)

    def _track_states(self, params: Dict) -> None:
        if params.get("add"):
            self.told_states.add(params["add"])
        if params.get("remove"):
            self.told_states.discard(params["remove"])

    def detach(self) -> None:
        """The frame left the page: its handles go (their frame is no more), the frame itself stays and refuses."""
        self.detached = True
        self.server.dispose_many(self.server.descendants_of(self), None)

    def call(self, method: str, params: Dict) -> Any:
        if self.detached:
            raise ProtocolException("Frame was detached")
        return super().call(method, params)

    def gc_bucket(self) -> str:
        """Playwright counts the main frame and the others apart (`frameDispatcher.ts`)."""
        return "MainFrame" if getattr(self, "parent_frame", None) is None else "Frame"

    def __init__(self, server, page: "PageDispatcher", frame_id: str,
                 url: str = "about:blank", name: str = "",
                 load_states: Optional[List[str]] = None,
                 parent_frame: Optional["FrameDispatcher"] = None,
                 told_commit: Any = None) -> None:
        self.page = page
        self.frame_id = frame_id
        #: Which commit of the lifecycle the client was last told (its place in the engine's stream): two documents at the same address
        #: and with the same name differ only by this (`PageDispatcher._reconcile_frame`).
        self.told_commit = told_commit
        self.parent_frame = parent_frame
        #: ⛔ Kept here because the INITIALIZER is a snapshot: the client reads
        #: the url from it once, at creation, and afterwards only from
        #: `navigated` events. A frame created before it navigates keeps an
        #: empty url forever unless something updates this.
        self.url = url
        #: The load states the client has been told this frame has (the initializer's, then each `loadstate`): what the hand-over of the
        #: page from its buffer to its dispatcher compares the lifecycle's states with (`PageDispatcher._reconcile_frame`).
        self.told_states = set(load_states or ["commit"])
        #: The address the client has been TOLD (the initializer's, then each `navigated` once it has gone up). `url`
        #: is set a moment before the event is sent; a BindingCall waits for this one (`_announce_binding`).
        self.committed_url = url
        #: Same reason, and both navigation events report it: a same-document
        #: navigation carries no name, so it has to repeat the one the frame
        #: already has rather than blank it.
        self.name = name
        super().__init__(server, page if parent_frame else page.context,
                         {"url": url, "name": name,
                          "parentFrame": parent_frame.channel if parent_frame else None,
                          "loadStates": load_states or ["commit"]})

    # ── the engines, which belong to the page ───────────────────────────────
    #
    # ⛔ PROPERTIES, AND THE POINT IS HOW MANY PLACES KNOW. A frame does its
    # work through three engines it does not own - the actionability loop, the
    # injected script and the lifecycle - and each one used to be reached by
    # climbing: `self.page.actions`, thirty-eight times across this class.
    # Thirty-eight places knew that the actions engine lives on the page. Now
    # one does, and thirty-eight read as what they mean.
    @property
    def actions(self) -> "Actions":
        return self.page.actions

    @property
    def injected(self) -> "InjectedScript":
        return self.page.injected

    @property
    def lifecycle(self) -> "Lifecycle":
        return self.page.lifecycle


    # ── navigation ──────────────────────────────────────────────────────────
    def _navigation_url(self, url: str) -> str:
        """The address `goto` navigates to: `url` resolved against the
        context's `baseURL`, as Playwright's server does in `goto`
        (`new URL(given, base).toString()`, and the given text as it is when
        that throws). Until [B342] `baseURL` was read nowhere in this server,
        so `goto("/empty.html")` with a base failed with "Invalid url".

        ⛔ RESOLVED BY THE ENGINE'S OWN URL PARSER, in the utility world, not
        with `urllib.parse.urljoin`: the URL standard and Python's RFC 3986
        join disagree at the edges (dot segments, special schemes,
        percent-encoding, hosts), and the address resolved here is the one the
        engine then navigates to, so one parser does both. It costs one
        evaluation, and only when the context has a base."""
        base = self.page.context.options.get("baseURL")
        if not base:
            return url
        return self.injected.call(
            self.frame_id,
            "(injected, given, base) => { try { return new URL(given, base).toString(); }"
            " catch (e) { return given; } }",
            url, base)

    def op_goto(self, params: Dict) -> Any:
        result = self.lifecycle.goto(
            self._navigation_url(params["url"]), frame_id=self.frame_id,
            until=params.get("waitUntil") or "load",
            timeout=self._timeout(params))
        # Navigation events come from the engine, not a snapshot taken when
        # goto's lifecycle wait finished: another navigation may follow it.
        # ⛔ `goto` answers with a Response CHANNEL or null, never with a URL.
        # `_frame.py` calls `from_nullable_channel` on it.
        #
        # ⛔ AND IT WAS HARDCODED TO null UNTIL 2026-09-08, WHICH WAS THE WHOLE
        # OF [B200]: the network layer was already right - the events, the
        # statuses and `expect_response` all worked - and only the RETURN VALUE
        # was missing, so nothing in this project saw it for a month because
        # nothing in this project reads what `goto` answers. Crawlee does, and
        # treats a None as a failed load, so every request it made failed.
        return {"response": self.page.navigation_response(
            result["navigationId"])}

    # ── reading ─────────────────────────────────────────────────────────────
    def op_title(self, params: Dict) -> Any:
        return {"value": self.injected.title(self.frame_id)}

    def op_content(self, params: Dict) -> Any:
        return {"value": self.injected.content(self.frame_id)}

    def op_query_selector(self, params: Dict) -> Any:
        return self._query_selector(params)

    def _query_selector(self, params: Dict, root: Optional[str] = None) -> Any:
        """`querySelector`, of the frame (`root` None: the document) or of an
        element handle (`root`: its objectId, so the match is looked for
        inside it, as stock's `FrameSelectors.query` with `scope`)."""
        frame_id, selector = self._enter(params["selector"], root)
        object_id = self._first(frame_id, selector, self._scope(frame_id, root),
                                self._act_opts(params)["strict"])
        if not object_id:
            return {"element": None}
        handle = ElementHandleDispatcher(
            self.server, self.page.frame_for(frame_id), object_id)
        return {"element": handle.channel}

    def _enter(self, selector: str, root: Optional[str]):
        """`enter_frames`, with `root` the element the selector is looked for
        in (None: the document, and the call is the one a frame has always made)."""
        if root is None:
            return self.enter_frames(selector)
        return self.enter_frames(selector, root=root)

    def _scope(self, frame_id: str, root: Optional[str]) -> Optional[str]:
        """The root a selector's last chunk runs in: the element when the
        selector stayed in the element's frame, none once it entered another
        (stock's `resolveFrameForSelector`: `if (frame !== this.frame) scope =
        undefined`)."""
        return root if frame_id == self.frame_id else None

    def _first(self, frame_id: str, selector: str, root: Optional[str] = None,
               strict: bool = False) -> Optional[str]:
        """The objectId of the first match of `selector` in `frame_id`'s world
        (a node the caller must dispose), inside `root` when there is one and
        in the document when there is not. THE ONE PLACE a selector is
        resolved with an element as root."""
        if root is None:
            return self.injected.query_selector(frame_id, selector)
        return self.injected.call(frame_id, _QUERY_IN, {"objectId": root},
                                  selector, strict, by_value=False)

    def _all(self, frame_id: str, selector: str,
             root: Optional[str] = None) -> List[str]:
        """Every match of `selector`, as objectIds the caller must dispose;
        inside `root` when there is one. The list that held them is released
        here."""
        if root is None:
            return self.injected.query_selector_all(frame_id, selector)
        found = self.injected.call(frame_id, _QUERY_ALL_IN, {"objectId": root},
                                   selector, by_value=False)
        try:
            # ⛔ THE ARRAY IS READ ONCE, whatever its length: the core's own
            # `query_selector_all` asks for the length and then for each place
            # (N + 2 commands for N matches), and `properties` is the engine's
            # `Runtime.getObjectProperties`, which lists the places of the array
            # with the object of each node. The places are named "0", "1", ...
            # and are put in numeric order here, so "10" never comes before "2".
            places = self.injected.properties(
                self.injected.context_id(frame_id), found)
            indexed = sorted((int(place["name"]), place["value"].get("objectId"))
                             for place in places if place["name"].isdigit())
            return [object_id for _, object_id in indexed if object_id]
        finally:
            self.injected.dispose(frame_id, found)

    def _read(self, params: Dict, what: str, *args) -> Any:
        """A read of the element `params["selector"]` names, as Playwright's
        `_callOnElementOnceMatches` makes it: wait, within the caller's
        timeout, for an element to match, and read it.

        ⛔ UNTIL 0.34.1 IT DID NOT WAIT, AND IT READ THROUGH A HANDLE. It
        resolved once and failed with "no element matches" at once, where
        Playwright waits: `inner_text` on an element added 700 ms later failed
        immediately. And it was two commands, find then read, with a
        navigation able to fall between them: right after `goto` on a page
        that replaces itself the read was refused with the engine's raw
        `Failed to find execution context`, 5 times in 5 (2026-10-12,
        invisible_dots and here). `read_match` finds and reads in ONE command
        of values, which the core makes again in the frame's current world if
        the one it was aimed at has gone; this loop only waits for a match.
        """
        frame_id, selector = self.enter_frames(params["selector"])
        strict = self._act_opts(params)["strict"]
        deadline = Deadline(self._timeout(params))

        def expired() -> TimeoutError:
            return TimeoutError(
                "Timeout %dms exceeded waiting for %r to match an element"
                % (round(deadline.seconds * 1000), selector))

        while True:
            try:
                found, value = self.injected.read_match(
                    frame_id, selector, what, *args, strict=strict,
                    timeout=deadline.left())
            except juggler.ReplyTimeout as exc:
                # The probe's bound is what was left of the caller's time, so
                # its running out IS the caller's time running out: this
                # read's timeout, not the probe's. Not asked of the clock
                # again: on Windows a wait can end before it says so. With no
                # limit the probe had no bound, and this is something else.
                if deadline.seconds is not None:
                    raise expired() from exc
                raise
            if found:
                return {"value": value}
            if deadline.passed():
                raise expired()
            time.sleep(deadline.slice(0.05))

    def op_text_content(self, params: Dict) -> Any:
        return self._read(params, "textContent")

    def op_inner_text(self, params: Dict) -> Any:
        return self._read(params, "innerText")

    def op_inner_html(self, params: Dict) -> Any:
        return self._read(params, "innerHTML")

    def op_input_value(self, params: Dict) -> Any:
        return self._read(params, "inputValue")

    def op_get_attribute(self, params: Dict) -> Any:
        return self._read(params, "attribute", params["name"])

    def _visibility(self, params: Dict, state: str) -> Any:
        """`is_visible` / `is_hidden` answer NOW, as in Playwright: they do not
        wait, and an element that is not there is not visible, and is hidden.
        Until 0.34.1 a missing element raised "no element matches"."""
        frame_id, selector = self.enter_frames(params["selector"])
        found, value = self.injected.read_match(
            frame_id, selector, "state", state,
            strict=self._act_opts(params)["strict"])
        return {"value": value if found else state == "hidden"}

    def op_is_visible(self, params: Dict) -> Any:
        return self._visibility(params, "visible")

    def op_is_hidden(self, params: Dict) -> Any:
        return self._visibility(params, "hidden")

    def op_is_enabled(self, params: Dict) -> Any:
        return self._read(params, "state", "enabled")

    def op_is_disabled(self, params: Dict) -> Any:
        return self._read(params, "state", "disabled")

    def op_is_checked(self, params: Dict) -> Any:
        return self._read(params, "state", "checked")

    def op_is_editable(self, params: Dict) -> Any:
        return self._read(params, "state", "editable")

    def op_evaluate(self, params: Dict) -> Any:
        """⛔ THE CALLER'S WORLD, not the utility one, and the distinction is
        the semantics of the API rather than a preference.

        `page.evaluate()` is the user's code, and it must see what the page
        added: its globals, its functions, the expandos a framework puts on
        nodes. The utility world sees the same DOM through a plain Xray, so
        those are exactly what it does NOT see. The caller's world (invisible-
        core's `evaluate_in_caller`, [B322]) sees them, and resolves every
        name the standard defines to the native definition: a site that
        wrapped `querySelector` to count its callers does not see this code's
        calls. Until firefox-49 this ran in the page's own realm, and a
        Cloudflare challenge refused the clearance of a session whose evaluate
        had looked up its token field.

        The first draft ran it in utility and it was caught by the opposite
        assertion to the one you would expect: a test checking that the PAGE
        cannot see a closed shadow root found that it could - because the code
        asking was not running as the page at all.

        Everything else in this file stays in utility on purpose. The
        caller's code leaves it, because the caller asked for the page's
        additions.
        """
        # ⛔ `repeatable` comes only from the fork's `evaluate_read`, a read
        # its caller declares free of effects: made again on the page that
        # replaced the one it went to. Everything else is the caller's code,
        # sent once ([B285]).
        def attempt(deadline=None):
            return _remote_value(_run_callers_code(
                self.injected, self.frame_id, params, by_value=True,
                objects=_object_lookup(self)))
        if params.get("repeatable") is True:
            return {"value": _serialize(self.injected.in_current_world(
                attempt, timeout=30.0))}
        return {"value": _serialize(attempt())}

    # ── acting ──────────────────────────────────────────────────────────────
    # ⛔ frame-crossing selectors
    ENTER_FRAME = " >> internal:control=enter-frame >> "

    def enter_frames(self, selector: str, root: Optional[str] = None):
        """`(frame_id, tail)` for a selector that crosses into an iframe.

        `root` is the element an element handle looks inside: the owner of the
        FIRST frame is looked for in it, and nothing after (stock's
        `scope: i === 0 ? scope : undefined`).

        ⛔ THE HOP IS SERVER-SIDE, and that is not an implementation detail:
        the injected script lives in ONE document and cannot reach inside an
        iframe's - that is the same-origin boundary, not a missing feature. So
        `#outer >> internal:control=enter-frame >> #inner` is resolved here by
        finding `#outer`, asking the engine which frame it CONTAINS, and
        starting again in that frame.

        ⛔ AND IT RECURSES, because frames nest. Handling one level looks
        right on every page that has a single iframe and is wrong on the ones
        that matter - the geometry test in this suite uses two.

        The judge found this as three failures out of seven: they were the only
        ones left after child frames started being announced, and they are all
        the same missing hop.
        """
        frame = self
        while True:
            head, _, tail = selector.partition(self.ENTER_FRAME)
            if not tail:
                return frame.frame_id, head
            owner = frame._first(frame.frame_id, head, root)
            root = None
            if not owner:
                raise ProtocolException(
                    "the frame owner %r matched nothing, so there is nothing "
                    "to enter" % head)
            try:
                described = frame.page.send(
                    "Page.describeNode",
                    {"frameId": frame.frame_id, "objectId": owner}) or {}
            finally:
                frame.page.injected.dispose(frame.frame_id, owner)
            inner = described.get("contentFrameId")
            if not inner:
                raise ProtocolException(
                    "%r is not a frame owner: it has no content frame to "
                    "enter" % head)
            frame = frame.page.frame_for(inner)
            selector = tail

    def _timeout(self, params: Dict) -> Optional[float]:
        return _caller_timeout(params)

    def _pointer(self, params: Dict) -> Dict:
        """`button`, `modifiers` and `clickCount`, read in ONE place.

        ⛔ THEY WERE NEVER READ AT ALL, and the operations looked complete
        because the click happened. `page.click(button="right")` produced a
        LEFT click - no `contextmenu` event, no error - and
        `modifiers=["Shift"]` produced a click whose `event.shiftKey` was
        false. Both are documented options of the API this package promises to
        answer, and both were dropped between the wire and the engine.

        ⛔ AND THE FIELD-COVERAGE GATE COULD NOT SEE IT, which is worth
        writing down rather than hiding: that gate compares what a CAPTURED
        session sent against what the code reads, and the captured session
        clicks once, with the left button and no modifier. A field nobody
        exercised is a field it cannot report. It was the e2e - the slowest and
        least clever instrument here - that caught this.

        ⛔ The masks are Firefox's, not Gecko's, and right and middle are
        swapped in the `buttons` encoding: both tables live in `keyboard.py`
        and are read from there rather than re-derived.
        """
        names = params.get("modifiers") or []
        mask = 0
        for name in names:
            mask |= MODIFIER_MASK.get(name, 0)
        return {
            "button": _button(params.get("button")),
            # ⛔ A modifier the CALLER named is added to whatever the keyboard
            # is actually holding, never substituted for it: a click made
            # inside `keyboard.down("Shift")` and one made with
            # `modifiers=["Shift"]` must reach the page identically.
            "modifiers": mask,
            "clicks": int(params.get("clickCount") or 1),
            # ⛔ The wait between `mousedown` and `mouseup`, in milliseconds,
            # which is what Playwright documents `delay` to be for a click. It
            # was dropped here with the other three, so a press had no duration
            # at all and the caller had no way to give it one. It reads as an
            # override of the session's hand, not as the only rhythm available.
            "delay_ms": params.get("delay"),
        }

    def _act_opts(self, params: Dict) -> Dict:
        """Every per-action option the wire carries, read in ONE place.

        ⛔ ONE PLACE KNOWS THE NAMES OF THESE PARAMETERS, and that is the point
        of a helper this small. `trial` reaches seven operations, and seven
        copies of `params.get("trial")` is how the eighth gets written without
        one - which is exactly how it came to be accepted on 31 public
        signatures and read by nobody, so `click(trial=True)` clicked.

        ⛔ AND THAT SHAPE IS WHY THIS READS THREE OPTIONS RATHER THAN ONE.
        The helper used to answer only `trial`, so `strict` and `force` had to
        be wired option by option, action by action - and they never were: both
        were accepted by the public API and read by nobody. `strict` is the
        expensive one. Every Locator method sends `strict=True` (28 call sites
        in `_locator.py`), so `page.locator("button").click()` on a page with
        two buttons clicked the FIRST one instead of refusing - the automation
        acting on an element nobody chose, with nothing said. Reading them
        together means the ninth action cannot be written with one and without
        the others.

        What they MEAN lives in `Actions._retry`, the only thing that knows
        what actionable is. This just carries them across the wire.
        """
        return {"trial": bool(params.get("trial")),
                "strict": bool(params.get("strict")),
                "force": bool(params.get("force"))}

    def _position(self, params: Dict):
        """The caller's offset inside the element, or None.

        ⛔ ONE PLACE READS IT. Six pointer operations take it, and six copies
        of `params.get("position")` is exactly the shape that lets the seventh
        be written without it - which is how this option came to be dropped by
        all of them at once.
        """
        position = params.get("position")
        if isinstance(position, dict) and "x" in position and "y" in position:
            return position
        return None

    def _waiting_after(self, params: Dict, act: Callable[[], Any]) -> Any:
        """Run `act`, then wait for the navigations it set off, unless the
        caller passed `noWaitAfter`: Playwright's `waitForSignalsCreatedBy`,
        which its click and press run (dblclick, tap, hover and check do not).
        The page's main frame is the one waited on, as there.

        ⛔ WITHOUT IT A FORM SUBMITTED BY A CLICK WAS NOT THERE WHEN THE CLICK
        RETURNED. From Firefox 157 the submission is a planned navigation that
        starts after the click (the retail's dom.forms.submit_async_navigation):
        `page.click("input[type=submit]")` came back 7 ms before the POST was
        announced, so the requests read right after it were none, where 151 and
        Microsoft's client both had it (Playwright's own suite,
        test_should_parse_the_data_if_content_type_is_form_urlencoded, failed
        3/3). The engine reports the plan as Page.linkClicked, and
        `Lifecycle.wait_for_action_signals` waits it out.
        """
        if params.get("noWaitAfter"):
            return act()
        lifecycle, main = self.page.lifecycle, self.page.main_frame_id
        since = lifecycle.mark(main)
        deadline = Deadline(self._timeout(params))
        result = act()
        lifecycle.wait_for_action_signals(main, since, deadline.left(floor=0.05))
        return result

    def _by_hand(self, params: Dict, frame_id: str, selector: str,
                 run: Callable[[Any, Any], Any], *, element: Optional[str] = None) -> Any:
        """Run a pointer action with the hand of the session in front of it.

        ⛔ THE WALK ONTO THE ELEMENT IS DRAWN HERE, once, for every client: it
        used to be the in-process client's, so a client that was not ours sent
        one `Frame.click` and the page saw one `mousemove` (`pointer.py`).
        `run(position, timeout)` is the plain action; with no hand (humanising
        off, the engine's own expansion) it is all that happens, with the
        caller's own arguments.

        ⛔ ONE WALK FOR EVERY DOOR. An ElementHandle's pointer actions come through
        here too, with `element` the object id of the node they name: the hand then
        aims at THAT node (`selector` is not looked up) and leaves it undisposed.
        """
        hand = self.page.pointer
        if hand is None or not hand.active:
            return run(self._position(params), self._timeout(params))
        return hand.act(frame_id, selector, self._position(params),
                        self._timeout(params), run,
                        trial=self._act_opts(params)["trial"], element=element)

    def op_click(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self._waiting_after(params, lambda: self._by_hand(
            params, frame_id, selector,
            lambda position, timeout: self.actions.click(
                selector, timeout=timeout, frame_id=frame_id,
                **self._act_opts(params), position=position,
                **self._pointer(params))))
        return None

    def op_dblclick(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        pointer = self._pointer(params)
        # dblclick sets its own clickCount; the caller's is not a second one.
        pointer.pop("clicks", None)
        self._by_hand(params, frame_id, selector,
                      lambda position, timeout: self.actions.dblclick(
                          selector, timeout=timeout, frame_id=frame_id,
                          **self._act_opts(params), position=position,
                          **pointer))
        return None

    def op_hover(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self._by_hand(params, frame_id, selector,
                      lambda position, timeout: self.actions.hover(
                          selector, timeout=timeout, frame_id=frame_id,
                          **self._act_opts(params), position=position))
        return None

    def op_fill(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.fill(selector, params["value"],
                               timeout=self._timeout(params), frame_id=frame_id,
                               **self._act_opts(params))
        return None

    def op_check(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self._by_hand(params, frame_id, selector,
                      lambda position, timeout: self.actions.check(
                          selector, timeout=timeout, frame_id=frame_id,
                          **self._act_opts(params), position=position))
        return None

    def op_uncheck(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self._by_hand(params, frame_id, selector,
                      lambda position, timeout: self.actions.uncheck(
                          selector, timeout=timeout, frame_id=frame_id,
                          **self._act_opts(params), position=position))
        return None

    def op_focus(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.focus(selector,
                                timeout=self._timeout(params), frame_id=frame_id,
                                **self._act_opts(params))
        return None

    def op_blur(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.blur(selector,
                               timeout=self._timeout(params), frame_id=frame_id,
                               **self._act_opts(params))
        return None

    def op_select_text(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.select_text(selector,
                                      timeout=self._timeout(params), frame_id=frame_id,
                                      **self._act_opts(params))
        return None

    def op_press(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self._waiting_after(params, lambda: self.actions.press(
            selector, params["key"], timeout=self._timeout(params),
            frame_id=frame_id, dwell_ms=_key_delay(params),
            **self._act_opts(params)))
        return None

    def op_type(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.type_text(selector, params["text"],
                                    timeout=self._timeout(params), frame_id=frame_id,
                                    delay=_key_delay(params) or 0.0,
                                    **self._act_opts(params))
        return None

    def op_select_option(self, params: Dict) -> Any:
        # ⛔ A bare string never reaches the option filter: it starts from
        # `matches = true` and narrows only on valueOrLabel / value / label /
        # index, so a plain string matches everything and picks the FIRST
        # option. Measured: ["b"] answered ['a'].
        frame_id, selector = self.enter_frames(params["selector"])
        chosen = self.actions.select_option(
            selector, params.get("options") or [], frame_id=frame_id,
            timeout=self._timeout(params), **self._act_opts(params))
        return {"values": chosen or []}

    def op_set_input_files(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.set_input_files(selector,
                                     _upload_paths(self.server, params, self.page.context),
                                     timeout=self._timeout(params),
                                     frame_id=frame_id,
                                     **self._act_opts(params))
        return None

    def op_tap(self, params: Dict) -> Any:
        # Stock's `Frame.tap` opens with this refusal (the handle's `tap` has none): without touch the page has no `ontouchstart` to hear it, so a tap that went on would answer success and do nothing.
        if not self.page.context.options.get("hasTouch"):
            raise ProtocolException(
                "The page does not support tap. Use hasTouch context option to enable touch support.")
        frame_id, selector = self.enter_frames(params["selector"])
        self._by_hand(params, frame_id, selector,
                      lambda position, timeout: self.actions.tap(
                          selector, timeout=timeout, frame_id=frame_id,
                          **self._act_opts(params), position=position))
        return None

    def op_dispatch_event(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.dispatch_event(
            selector, params["type"], self._event_init(params),
            timeout=self._timeout(params), frame_id=frame_id,
            **self._act_opts(params))
        return None

    @staticmethod
    def _event_init(params: Dict) -> Dict:
        """The `eventInit` of a `dispatchEvent`, as the plain dictionary the
        core builds the event from. THE ONE PLACE it is read, for a frame's
        selector and for an element handle.

        ⛔ THE ARGUMENT ARRIVES IN PLAYWRIGHT'S SERIALISED ENVELOPE, not as a
        plain value: `{"value": {...}, "handles": []}`. Passing it through is
        rejected by Juggler's closed-world schema with `Found property
        "<root>.args[3].handles" - [] which is not described in this scheme`,
        and the message names a field the caller never wrote. Nothing to do
        with frames: it failed on the main frame too, and only an iframe test
        happened to exercise it.

        ⛔ A HANDLE IN THE INIT IS REFUSED, NOT SENT AS null: the event is built
        in the utility world by the core, where the handle's object does not
        exist (stock takes it to the page's own world)."""
        refuse_handles(params.get("eventInit"), "dispatch_event's eventInit",
                       "the utility world, through the core")
        return _deserialize(params.get("eventInit")) or {}

    def op_drag_and_drop(self, params: Dict) -> Any:
        self.actions.drag_and_drop(params["source"], params["target"],
                                        timeout=self._timeout(params),
                                        **self._act_opts(params))
        return None

    def op_set_content(self, params: Dict) -> Any:
        """⛔ Goes through `document.open/write/close` in the CALLER'S world.

        The utility world has an EXTENDED principal, and Gecko requires
        `document.open()` to run under a principal EQUAL to the document's, so
        from there it answers `The operation is insecure` every single time -
        the same defect the fork already fixed inside the driver. The caller's
        world has the page's principal.
        """
        self.injected.evaluate_in_caller(
            self.frame_id,
            "(() => { document.open(); document.write(%s); document.close(); })()"
            % _js_string(params["html"]), by_value=True)
        # ⛔ The load states of the OLD document do not count for the new one,
        # and `document.open()` starts a new one without a navigation event to
        # reset them. Waiting here would wait on states that are already set.
        self.lifecycle.wait_for_state(
            self.frame_id, params.get("waitUntil") or "load",
            timeout=self._timeout(params))
        return None

    def op_wait_for_timeout(self, params: Dict) -> Any:
        # `waitTimeout`, not `timeout`, because that is what the client sends.
        # Playwright's protocol.yml declares this one parameter under its own
        # name precisely BECAUSE `timeout` is reserved on this channel: every
        # other call carries a per-call action timeout under that key, and
        # `_connection.py` rewrites it on the way out.
        #
        # Reading the wrong key made this a no-op that reported success. A
        # request for 2000ms returned in 1ms, in both the sync and the async
        # API, and in every caller of either, for as long as this server has
        # existed. Nothing failed, so nothing showed.
        #
        # ⛔ THE CLIENT IS NOT THE PLACE TO FIX THIS. `_pw/_impl/_frame.py` is
        # vendored upstream Playwright and its line is correct; patching it
        # there would leave this defect in the code this project owns, and the
        # next re-vendor would silently undo the repair.
        time.sleep((params.get("waitTimeout") or 0) / 1000.0)
        return None

    def op_wait_for_load_state(self, params: Dict) -> Any:
        self.lifecycle.wait_for_state(
            self.frame_id, params.get("state") or "load",
            timeout=self._timeout(params))
        return None

    def op_wait_for_selector(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        state = params.get("state") or "visible"
        object_id = self.actions.wait_for_selector(
            selector, state=state, timeout=self._timeout(params),
            frame_id=frame_id, strict=self._act_opts(params)["strict"])
        if object_id is None:
            return {"element": None}
        handle = ElementHandleDispatcher(
            self.server, self.page.frame_for(frame_id), object_id)
        return {"element": handle.channel}

    def _call_on_elements(self, frame_id: str, elements: List[str],
                          params: Dict, *, as_array: bool = False,
                          by_value: bool = True) -> Any:
        """The caller's code on elements this server holds in the utility
        world, run in the caller's world by `_run_callers_code` with the
        elements as its receivers, or as ONE array of them (`as_array`, for
        `eval_on_selector_all`). THE ONE PLACE element-scoped caller code
        runs [B322].

        `handle.evaluate`, `eval_on_selector` and `eval_on_selector_all` run
        the caller's code as much as `evaluate` does, so they run where it
        runs. Until firefox-49 they ran in the utility world, behind a plain
        Xray, where what the page added to a node (`el.__vue__`, the methods
        of a custom element's class) does not exist, while Playwright runs
        them as the page. The elements cross with `Page.adoptNode` (the same
        node, in the other world) and the copies are released after the call.
        The caller's code is sent once ([B285]); finding the elements is this
        package's read, made before it. The caller's code never sees this
        package's script.

        `by_value=False` answers the engine's RemoteObject of what the code
        returned instead of its value, for `_handle_from_caller`
        (`evaluate_handle` of an element handle)."""
        context = self.injected.caller_context(frame_id)
        adopted: List[str] = []
        array: Optional[str] = None
        try:
            for element in elements:
                copy = self.injected.node_to_caller(frame_id, element)
                if not copy:
                    raise ProtocolException(_NOT_ATTACHED)
                adopted.append(copy)
            receivers = adopted
            if as_array:
                array = self.injected.call_raw(
                    context, _ARRAY, [{"objectId": a} for a in adopted],
                    by_value=False)["objectId"]
                receivers = [array]
            remote = _run_callers_code(
                self.injected, frame_id, params, receivers, by_value=by_value,
                objects=_object_lookup(self))
            return _remote_value(remote) if by_value else remote
        finally:
            if array:
                self.injected.release(context, array)
            for copy in adopted:
                self.injected.release(context, copy)

    def _handle_from_caller(self, remote: Dict) -> "ElementHandleDispatcher":
        """A handle for a value the CALLER'S code produced in its world.
        THE ONE PLACE such a handle is made [B324].

        A node is adopted into the utility world, where every element read and
        action of this server runs - the same node, as `add_script_tag` and
        `fileChooserOpened` hand theirs back - and its caller-world objectId is
        released. Any other object, and a primitive, stays in the caller's
        world, and its handle's operations run there. Until 0.36.0
        `evaluate_handle` made every result a utility handle, and
        `wait_for_function` one of the page's world that only `json_value`
        honoured."""
        object_id = remote.get("objectId")
        if object_id and remote.get("subtype") == "node":
            adopted = self.injected.adopt(self.frame_id, object_id)
            if not adopted:
                raise ProtocolException(
                    "the node the expression returned could not be handed back")
            self.injected.release(self.injected.caller_context(self.frame_id), object_id)
            return ElementHandleDispatcher(self.server, self, adopted)
        return ElementHandleDispatcher(
            self.server, self, object_id or "", world="caller", remote=remote,
            context=self.injected.caller_context(self.frame_id) if object_id else None)

    def op_wait_for_function(self, params: Dict) -> Any:
        """Poll the CALLER'S expression until it is truthy.

        ⛔ IN THE CALLER'S WORLD, and it used to poll in the utility one.
        `wait_for_function` has exactly the semantics of `evaluate`: it is the
        caller asking to run THEIR code against the page. From behind a plain
        Xray a page global does not exist, so an expression like
        `() => !!window.Fingerprint` is false forever and the call dies on its
        own timeout naming an expression that was true in the page all along.

        ⛔ Measured: five e2e tests - every one that waits for a real detector
        library to finish - failed on this transport and passed on the driver.
        Nothing else in the suite waits on a page global, which is why 181 of
        186 were green and the gap looked like a detector problem.

        ⛔ AND IT LEAVES THE UTILITY WORLD for the same reason as
        `op_evaluate`, into the same caller's world, where the standard APIs
        the predicate calls are the native ones ([B322]). What the predicate
        reads of the page's own additions is still the page's, so the interval
        stays coarse.
        """
        deadline = Deadline(self._timeout(params))
        expression = params["expression"]
        predicate = _Predicate(self.injected, self.frame_id, params,
                               objects=_object_lookup(self))
        while True:
            # ⛔ A NAVIGATION DOES NOT END THE POLL. Each turn is one command
            # (the caller's code is never sent twice, [B285]), and a world that
            # went under it means the next turn evaluates the script in the new
            # document, as Playwright's polling survives a navigation.
            # ⛔ TRUTHY AS JAVASCRIPT JUDGES IT, from ONE run by reference
            # (`_Predicate.turn`, [B323]). This used to run the predicate by value
            # and let Python judge the serialized result, so a predicate that
            # returns a node - `() => document.querySelector('#x')`, the most
            # common wait there is - never ended: a node serializes to nothing
            # truthy. A truthy value now IS the handle, and the caller's code
            # no longer runs a second time to get one.
            try:
                remote = predicate.turn()
            except ContextDestroyed:
                remote = None
            if remote is not None:
                predicate.release()
                # ⛔ A HANDLE, NEVER None. `_frame.py` wraps this reply in
                # `from_channel(...)`, so answering None is not "no handle" -
                # it is `AttributeError: 'NoneType' object has no attribute
                # '_object'` raised inside the client on a call that had just
                # succeeded. It stayed hidden while the poll timed out first.
                return {"handle": self._handle_from_caller(remote).channel}
            if deadline.passed():
                predicate.release()
                # A TimeoutError, which the client receives as Playwright's,
                # as upstream raises for this wait (until 0.34.0 a plain Error).
                raise TimeoutError(
                    "the expression never became truthy in %.0fs: %s"
                    % (self._timeout(params), expression[:120]))
            time.sleep(0.05)

    def op_expect(self, params: Dict) -> Any:
        """`expect(...)`: the condition polled until it holds, within the
        caller's timeout, as Playwright's server does.

        ⛔ UNTIL 0.34.1 NO `expect` ON A LOCATOR COULD PASS. This answered ONE
        probe with `{matches, received}`, on the belief that the client
        retries; the client of this fork does not (`_frame.py` `_expect`): it
        sends once, takes a reply as success and an error carrying
        `errorDetails` as failure, and its channel unwraps a one-key result,
        so a two-key answer failed with an empty AssertionError. Every
        `to_be_*` and `to_have_count` failed, whatever the page held
        (2026-10-12). Polling is the server's, and so is the verdict:
        `isNot` inverts it, and a condition that never held is
        `ExpectNotMet` with the last value seen.

        ⛔ AND WHAT IS POLLED IS PLAYWRIGHT'S OWN READING ([B328]). Until 0.38
        this file re-wrote the conditions one by one, in Python, and had
        written two families: `to.have.count` and the `to.be.*` states.
        Everything else - `to_have_text`, `to_have_value`, `to_have_attribute`,
        `to_have_class`, `to_be_in_viewport`, `to_have_title`, `to_have_url`,
        `to_be_focused`, `to_be_empty`, `to_have_js_property`, `to_have_values`
        and the rest - answered "is not implemented yet", and Playwright's own
        suite was red on every one of them. The injected script this package
        already ships carries Playwright's `expect`, every condition of it, so
        the reading is that one function, called the way Playwright's server
        calls it (`_expectInternal` in `frames.ts`), and there is no second
        definition to fall behind. What stays here is what is the server's
        there too: the polling, the strict check, and the verdict.

        A JavaScript error in the reading - a strict-mode violation, a
        `to_have_values` on something that is not a multiple select - ends the
        wait at once and travels as the message, as upstream: it is not a
        condition that a later page could make hold.
        """
        expression = params.get("expression") or ""
        selector = params.get("selector")
        is_not = bool(params.get("isNot"))
        deadline = Deadline(self._timeout(params))
        last: Optional[Dict] = None
        # ⛔ THE CALL LOG, line for line where Playwright writes it ([B341]):
        # the title and the timeout (its dispatcher), what is waited for
        # (`frames.ts` `expect`), and each reading (`_expectInternal`). Until
        # [B341] a failed expect said what was expected and what was seen, and
        # nothing of the wait in between.
        call = current_call()
        call.log("%s%s" % (call.title, " with timeout %sms" % _js_number(params["timeout"])
                           if params.get("timeout") else ""))
        if selector:
            call.log("waiting for " + self.injected.call(
                self.frame_id,
                "(injected, sel) => injected.utils.asLocator(injected._sdkLanguage, sel)",
                selector))
        while True:
            try:
                reading = self._expect_probe(expression, selector, params)
            except ContextDestroyed:
                # A navigation under the reading: the next turn asks the new
                # document, as Playwright's polling survives one.
                reading = None
            except EvaluationError as e:
                message = str(e).split("\n", 1)[0]
                if message.startswith("Error: "):
                    message = message[len("Error: "):]
                raise ExpectNotMet(message, {"customErrorMessage": message},
                                   call.lines)
            if reading is not None:
                for line in (reading.get("log"), reading.get("unexpected")):
                    if line:
                        call.log(line)
                if reading["matches"] != is_not:
                    return None
                last = reading
            if deadline.passed():
                details: Dict[str, Any] = {"timedOut": True}
                if last is not None:
                    received: Dict[str, Any] = {}
                    if "received" in last:
                        received["value"] = _serialize(last["received"])
                    if last.get("ariaSnapshot") is not None:
                        received["ariaSnapshot"] = last["ariaSnapshot"]
                    if received:
                        details["received"] = received
                    if last.get("missingReceived"):
                        details["customErrorMessage"] = "element(s) not found"
                raise ExpectNotMet(
                    "expect(%s%s) did not hold within %dms"
                    % ("not " if is_not else "", expression,
                       round(deadline.seconds * 1000)),
                    details, call.lines)
            time.sleep(deadline.slice(0.1))

    #: What Playwright's server hands the injected `expect` of the caller's
    #: options. `expectedValue` is added parsed, as its dispatcher does.
    _EXPECT_OPTIONS = ("expression", "expressionArg", "expectedText",
                       "expectedNumber", "useInnerText", "isNot", "selector")

    #: One reading, as `_expectInternal` makes it: every element the selector
    #: matches, refused when a single-element condition matches more than one,
    #: and the first match handed to the injected script's `expect`.
    #: ⛔ `to.have.property` reads THE PAGE'S property: upstream sends that one
    #: condition to the main world, where the page's own expandos live. From
    #: this world the same object is `wrappedJSObject`, the page's view of the
    #: node, and every other condition stays on the native one.
    _EXPECT = (
        "async (injected, sel, options) => {"
        "  let elements = [];"
        "  let log = '';"
        "  if (sel !== null) {"
        "    const parsed = injected.parseSelector(sel);"
        "    elements = injected.querySelectorAll(parsed, document);"
        "    const isArray = options.expression === 'to.have.count'"
        "        || options.expression.endsWith('.array');"
        "    if (isArray)"
        "      log = `  locator resolved to ${elements.length} element${elements.length === 1 ? '' : 's'}`;"
        "    else if (elements.length > 1)"
        "      throw injected.strictModeViolationError(parsed, elements);"
        "    else if (elements.length)"
        "      log = `  locator resolved to ${injected.previewNode(elements[0])}`;"
        "  }"
        "  let element = elements[0];"
        "  if (options.expression === 'to.have.property' && element"
        "      && element.wrappedJSObject)"
        "    element = element.wrappedJSObject;"
        "  const r = await injected.expect(element, options, elements);"
        "  const out = { matches: !!r.matches,"
        "                missingReceived: !!r.missingReceived, log };"
        "  const value = r.received ? r.received.value : undefined;"
        "  if (!!r.matches === !!options.isNot && !r.missingReceived"
        "      && !Array.isArray(value))"
        "    out.unexpected = `  unexpected value \"${value}\"`;"
        "  if (r.received) {"
        "    out.received = r.received.value === undefined ? null : r.received.value;"
        "    if (r.received.ariaSnapshot !== undefined)"
        "      out.ariaSnapshot = r.received.ariaSnapshot;"
        "  }"
        "  return out; }")

    @staticmethod
    def _structured(argument: Any) -> bool:
        """Whether Playwright's serialized argument is an object, an array, a
        date, a regular expression, a URL, an error, a typed array or a handle:
        anything that is not a primitive."""
        value = argument.get("value") if isinstance(argument, dict) else None
        return isinstance(value, dict) and any(
            tag in value for tag in ("o", "a", "d", "r", "u", "e", "ta", "h"))

    def _expect_probe(self, expression: str, selector: Optional[str],
                      params: Dict) -> Dict:
        """One reading of an expect condition, on the page as it is NOW:
        `{matches, received?, ariaSnapshot?, missingReceived}`.

        ⛔ `to.match.aria` IS REFUSED BY NAME: its template is YAML that
        Playwright's server parses into a tree before the injected script sees
        it, and this server has no parser for it. Saying so is the honest
        answer; matching an unparsed string would be a verdict on nothing."""
        if expression == "to.match.aria":
            raise ProtocolException(
                "expect('to.match.aria') is not implemented yet: the template is "
                "YAML that Playwright's server parses, and this one has no parser "
                "for it")
        if expression == "to.have.property" and self._structured(params.get("expectedValue")):
            # ⛔ A FALSE "DIFFERENT" IS WORSE THAN A REFUSAL. Upstream compares in
            # the page's own realm; here the page's value is read from the
            # utility world, and Playwright's `deepEquals` refuses two objects
            # whose constructors are not the same one, which across realms they
            # never are. A primitive compares by value and is answered.
            raise ProtocolException(
                "expect('to.have.property') with an object, an array or a date "
                "as the expected value is not implemented yet: the page's value "
                "lives in another realm, and comparing it would always say it "
                "differs. A primitive value is compared.")
        if selector:
            frame_id, sel = self.enter_frames(selector)
        else:
            frame_id, sel = self.frame_id, None
        options = {k: params[k] for k in self._EXPECT_OPTIONS if k in params}
        if params.get("expectedValue") is not None:
            refuse_handles(params["expectedValue"], "expect's expectedValue",
                           "the utility world, through the core")
            options["expectedValue"] = _deserialize(params["expectedValue"])
        return self.injected.call(frame_id, self._EXPECT, sel, options) or {
            "matches": False, "missingReceived": True}

    def op_aria_snapshot(self, params: Dict) -> Any:
        """The accessibility tree, as the injected script builds it.

        ⛔ It runs in the UTILITY world like every other read, which matters
        more here than elsewhere: an aria snapshot walks the WHOLE document and
        reads a role, a name and a description off every node. Done in the
        page's world that is thousands of accessor calls a site could count -
        the most expensive read in the API turned into the loudest one.
        """
        selector = params.get("selector")
        if selector:
            return self._read(params, "ariaSnapshot",
                              {"mode": params.get("mode") or "raw"})
        return {"snapshot": self.injected.call(
            self.frame_id,
            "(injected, o) => injected.ariaSnapshot(document.documentElement, o)",
            {"mode": params.get("mode") or "raw"})}

    def op_drop(self, params: Dict) -> Any:
        """⛔ REFUSED, and the reason is the protocol rather than the effort.

        `drop` carries an explicit DataTransfer payload - mime types and their
        values - and Juggler declares no command that can inject one:
        `dispatchDragEvent` exists INSIDE the content agent, reachable only
        from `Page.dispatchMouseEvent`, which synthesises the drag from real
        pointer movement and builds its own data.

        `drop()` with a payload therefore cannot be expressed. Faking it by
        dispatching an untrusted `drop` event from the injected script would
        produce `isTrusted: false` on a form that saw trusted events for
        everything else - which is the mixture [B175] exists about.

        ⛔ AND THIS USED TO SAY "so `drag_and_drop()` works, because that is a
        pointer gesture". It does not, and nothing checked: measured 2026-09-16,
        a drag onto a target that accepts the drop delivers no `dragenter`, no
        `dragover` and no `drop`, so the payload never arrives. The gesture
        moves the pointer correctly and transfers nothing. [B212] holds the
        measurement and where the cause is; the sentence is gone because a
        claim no gate can fail is how it survived.
        """
        raise ProtocolException(
            "drop() with an explicit data payload has no engine command: "
            "Juggler builds the DataTransfer from a real pointer drag, so "
            "there is nothing to inject one into. Use drag_and_drop(), which "
            "is a pointer gesture and works")

    def op_register_selector_engine(self, params: Dict) -> Any:
        """⛔ REFUSED for the same reason as `set_test_id_attribute`: the
        engines are handed to the injected script AT CONSTRUCTION, in
        `customEngines`, and the script is built once per frame. Registering
        one afterwards would need every live InjectedScript rebuilt, and a
        rebuild throws away every handle the caller is holding."""
        raise ProtocolException(
            "register_selector_engine() cannot be honoured after a page "
            "exists: custom engines are baked into the injected script when it "
            "is built, and rebuilding it would invalidate every handle the "
            "caller holds")

    def op_resolve_selector(self, params: Dict) -> Any:
        """The frame and selector a locator finally points at."""
        frame_id, selector = self.enter_frames(params.get("selector") or "")
        return {"frame": self.page.frame_for(frame_id).channel, "selector": selector}

    def op_wait_for_element_state(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        self.actions.wait_for_selector(
            selector, state=params["state"],
            timeout=self._timeout(params), frame_id=frame_id)
        return None

    def op_set_test_id(self, params: Dict) -> Any:
        raise ProtocolException(
            "set_test_id_attribute() cannot be honoured after the injected "
            "script is built: the attribute name is baked into it at "
            "construction. Pass it when the page is created instead of "
            "changing it mid-session")

    # ── tags the page runs ──────────────────────────────────────────────────
    def _add_tag(self, params: Dict, tag: str) -> Any:
        """`add_script_tag` / `add_style_tag`.

        ⛔ THE MAIN WORLD, and that is the whole correctness of this method. A
        tag appended from the utility world would execute BEHIND THE XRAY: it
        would define nothing the page can see, which is the exact opposite of
        what these two functions promise. The utility world is right for
        everything we read and wrong for the one thing the caller wants the
        page itself to run.

        ⛔ AND A `url` HAS TO BE AWAITED. Appending a `<script src=...>` and
        returning immediately hands back a handle to a tag whose code has not
        run yet, so the very next `evaluate` does not see what it defines. The
        load is awaited here, and a failure to load RAISES rather than
        answering an element that does nothing.

        ⛔ IT LIVES ON THE FRAME BECAUSE THAT IS WHERE THE CLIENT SENDS IT.
        `page.add_script_tag` is `page.main_frame.add_script_tag`, so the call
        arrives on the Frame channel. Registered on the Page alone, every
        `add_script_tag` and `add_style_tag` - page or child frame - answered
        `Frame has no method 'addScriptTag'`.
        """
        url = params.get("url")
        content = params.get("content")
        path = params.get("path")
        if path:
            content = pathlib.Path(path).read_text(encoding="utf-8")
        if url is None and content is None:
            raise ProtocolException(
                "add_%s_tag needs one of url, path or content" % tag)

        if tag == "script":
            # `type` is the caller's: "module" makes the tag an ES module,
            # which a hardcoded text/javascript would quietly undo.
            build = ("const el = document.createElement('script');"
                     " el.type = %s;"
                     % _js_string(params.get("type") or "text/javascript"))
            attribute = "src"
        else:
            build = ("const el = document.createElement('style');"
                          " el.type = 'text/css';")
            attribute = "href"
            if url is not None:
                build = ("const el = document.createElement('link');"
                              " el.rel = 'stylesheet';")

        if url is not None:
            body = (
                "(async () => { %s"
                "  el.%s = %s;"
                "  const done = new Promise((ok, no) => {"
                "    el.onload = ok;"
                "    el.onerror = () => no(new Error('failed to load ' + %s));"
                "  });"
                "  (document.head || document.documentElement).appendChild(el);"
                "  await done; return el; })()"
                % (build, attribute, _js_string(url), _js_string(url)))
        else:
            body = (
                "(() => { %s el.textContent = %s;"
                "  (document.head || document.documentElement).appendChild(el);"
                "  return el; })()" % (build, _js_string(content)))

        object_id = self.injected.evaluate_in_caller(
            self.frame_id, body, by_value=False)
        # ⛔ THE TAG IS BORN IN THE CALLER'S WORLD AND THE HANDLE LIVES IN
        # UTILITY. Every ElementHandle call goes through the utility world,
        # where a caller-world objectId answers `Cannot find object with id`. Adopted,
        # as `fileChooserOpened` adopts its input, it is the same node.
        adopted = self.injected.adopt(self.frame_id, object_id)
        if not adopted:
            raise ProtocolException(
                "add_%s_tag appended the tag but could not hand it back" % tag)
        handle = ElementHandleDispatcher(self.server, self, adopted)
        return {"element": handle.channel}

    def op_add_script_tag(self, params: Dict) -> Any:
        return self._add_tag(params, "script")

    def op_add_style_tag(self, params: Dict) -> Any:
        return self._add_tag(params, "style")

    # ── frames as objects ───────────────────────────────────────────────────
    def op_frame_element(self, params: Dict) -> Any:
        parent = self.parent_frame
        if parent is None:
            raise ProtocolException("Frame has been detached or has no parent")
        object_id = self.injected.adopt(self.frame_id, into=parent.frame_id)
        if not object_id:
            raise ProtocolException("Frame has been detached")
        handle = ElementHandleDispatcher(self.server, parent, object_id)
        return {"element": handle.channel}

    # ── selectors that answer many ──────────────────────────────────────────
    def op_query_count(self, params: Dict) -> Any:
        frame_id, selector = self.enter_frames(params["selector"])
        return {"value": self.injected.count(frame_id, selector)}

    def op_query_selector_all(self, params: Dict) -> Any:
        return self._query_selector_all(params)

    def _query_selector_all(self, params: Dict, root: Optional[str] = None) -> Any:
        frame_id, selector = self._enter(params["selector"], root)
        target = self.page.frame_for(frame_id)
        ids = self._all(frame_id, selector, self._scope(frame_id, root))
        handles = [ElementHandleDispatcher(self.server, target, oid)
                   for oid in ids]
        return {"elements": [h.channel for h in handles]}

    def op_eval_on_selector(self, params: Dict) -> Any:
        return self._eval_on_selector(params)

    def _eval_on_selector(self, params: Dict, root: Optional[str] = None) -> Any:
        """`page.eval_on_selector`: ONE attempt, as Playwright's `$eval`. It
        does not wait, and an element that is not there is an error; a frame
        that navigates between the query and the call is `ContextDestroyed`,
        which says so in Playwright's words. With `root` (an element handle's
        `eval_on_selector`) the match is looked for inside that element."""
        frame_id, selector = self._enter(params["selector"], root)
        object_id = self._first(frame_id, selector, self._scope(frame_id, root),
                                self._act_opts(params)["strict"])
        if not object_id:
            raise ProtocolException(
                'Failed to find element matching selector "%s"' % params["selector"])
        try:
            return {"value": _serialize(self._call_on_elements(
                frame_id, [object_id], params))}
        finally:
            self.injected.dispose(frame_id, object_id)

    def op_read_all(self, params: Dict) -> Any:
        """`locator.all_inner_texts()` and `all_text_contents()`: a read of
        every match, in one command of values, made again on the page that
        replaced the one it went to ([B282]). The fork's client asks for them
        here and not through `evalOnSelectorAll`, which carries the caller's
        code and sends it once ([B285]); upstream's client sends a fixed
        function through that door, and nothing on this side can tell it from
        a caller's."""
        what = params.get("what")
        if what not in ("innerText", "textContent"):
            raise ProtocolException(
                "readAll reads innerText or textContent, not %r" % what)
        frame_id, selector = self.enter_frames(params["selector"])
        return {"value": self.injected.read_all(frame_id, selector, what)}

    def op_eval_on_selector_all(self, params: Dict) -> Any:
        return self._eval_on_selector_all(params)

    def _eval_on_selector_all(self, params: Dict, root: Optional[str] = None) -> Any:
        """`page.eval_on_selector_all`: the caller's function, sent ONCE. A
        frame that navigates under it is `ContextDestroyed`, as Playwright
        raises; sending it again ran it twice ([B285]). With `root` the
        matches are looked for inside that element."""
        frame_id, selector = self._enter(params["selector"], root)
        ids = self._all(frame_id, selector, self._scope(frame_id, root))
        try:
            return {"value": _serialize(self._call_on_elements(
                frame_id, ids, params, as_array=True))}
        finally:
            for object_id in ids:
                self.injected.dispose(frame_id, object_id)

    def op_evaluate_handle(self, params: Dict) -> Any:
        remote = _run_callers_code(self.injected, self.frame_id, params,
                                   by_value=False, objects=_object_lookup(self))
        return {"handle": self._handle_from_caller(remote).channel}


class DialogDispatcher(Dispatcher):
    """One open dialog, waiting for the caller to answer it.

    ⛔ A DIALOG THAT IS NEVER ANSWERED HANGS THE PAGE, and silently: the content
    process sits inside `window.alert` and the next command times out naming
    something unrelated (measured as `Runtime.callFunction: no response in
    30s`). The client answers on its own when nobody listens (see
    `BrowserContext._on_dialog`), which only works if this object reaches it:
    it is announced with `__create__` and then carried by the `dialog` event
    of the context, in that order, from `PageDispatcher._on_juggler_event`.

    ⛔ THE PAUSE IS HERE, in the worker that answers: `Page.answer_dialog`
    waits what the reader of the seed still needs, then sends. A call runs on
    the transport's worker pool, so the sleep holds up neither the loop nor
    the reader thread."""

    TYPE = "Dialog"
    METHODS = {"accept": "op_accept", "dismiss": "op_dismiss"}

    def __init__(self, server, page: "PageDispatcher", dialog_id: str,
                 kind: str, message: str, default_value: str) -> None:
        self.page = page
        self.dialog_id = dialog_id
        super().__init__(server, page, {
            "type": kind,
            "message": message,
            "defaultValue": default_value,
            "page": page.channel,
        })

    def op_accept(self, params: Dict) -> Any:
        answer = {"dialogId": self.dialog_id, "accept": True}
        if params.get("promptText") is not None:
            answer["promptText"] = params["promptText"]
        self.page.answer_dialog("Page.handleDialog", answer)
        return None

    def op_dismiss(self, params: Dict) -> Any:
        self.page.answer_dialog(
            "Page.handleDialog", {"dialogId": self.dialog_id, "accept": False})
        return None


def _pack_headers(entries: List[Dict[str, str]]) -> tuple:
    """Headers kept as a tuple of (name, value) pairs, names and short values interned.

    ⛔ A LIST OF DICTS PER MESSAGE WAS 3.6 KB PER REQUEST AND 4.9 KB PER RESPONSE (measured
    on a real browser, ten headers each): a dict costs more than the two strings it holds,
    and every response of a site repeats the same names and most of the same values. The
    registry keeps a request and its response for as long as the context lives, so a
    session of a hundred navigations held them by the thousand. The list of dicts the
    protocol wants is rebuilt when it is asked for (`_unpack_headers`)."""
    out = []
    for entry in entries:
        name, value = entry["name"], entry["value"]
        out.append((sys.intern(name),
                    sys.intern(value) if len(value) <= 256 else value))
    return tuple(out)


def _unpack_headers(pairs: tuple) -> List[Dict[str, str]]:
    return [{"name": name, "value": value} for name, value in pairs]


#: Certificates as the engine reports them, one object per distinct certificate: every
#: response of a host carries the same chain, a few KB, and each kept its own copy.
_DETAILS: Dict[str, Any] = {}


def _shared_details(details: Any) -> Any:
    if not details:
        return None
    try:
        key = json.dumps(details, sort_keys=True)
    except (TypeError, ValueError):
        return details
    shared = _DETAILS.get(key)
    if shared is None:
        if len(_DETAILS) >= 256:
            _DETAILS.pop(next(iter(_DETAILS)))
        shared = _DETAILS[key] = details
    return shared


class RequestDispatcher(Dispatcher):
    TYPE = "Request"
    METHODS = {
        "response": "op_response",
        "rawRequestHeaders": "op_raw_request_headers",
        "failure": "op_failure",
    }

    def __init__(self, server, page: "PageDispatcher", params: Dict) -> None:
        self.page = page
        self.request_id = params.get("requestId")
        #: The navigation this request BELONGS to, or None when it is not a
        #: document load. ⛔ `NetworkObserver.js` sets it only on the main
        #: document channel, and hands the SAME id to every hop of a redirect
        #: chain, so it identifies a navigation exactly rather than by
        #: heuristic - which is what makes `PageDispatcher.navigation_response`
        #: able to answer `goto` with the response of the document it loaded.
        self.navigation_id = params.get("navigationId")
        #: Where the request went: the URL it was sent with, until a route
        #: sends it on somewhere else (`continued_at`). Its response is that
        #: URL's, as Playwright's server has it.
        self.url = params.get("url") or ""
        self._headers = _pack_headers(_headers_array(params.get("headers")))
        self.response: Optional["ResponseDispatcher"] = None
        #: Filled by `Network.requestFailed`. ⛔ None until it fails: an
        #: empty string would say "failed for no reason", which is a different
        #: answer from "did not fail".
        self.failure: Optional[str] = None
        frame_id = params.get("frameId") or page.frame.frame_id
        super().__init__(server, page, {
            "url": self.url,
            "method": params.get("method") or "GET",
            "headers": _unpack_headers(self._headers),
            # ⛔ OMITTED WHEN ABSENT, never sent as null. The client reads
            # `initializer.get("postData")` and base64-decodes anything that is
            # not None, so a null is harmless today and a raw string would be
            # corruption tomorrow; the driver omits the key entirely and this
            # matches it.
            #
            # ⛔ WHICH ENGINE SENDS IT. A stealth patch dated 2026-08-24
            # stopped reading the body of every POST; through firefox-35 that
            # left `request.post_data` None for every POST, inside a route
            # guard too (oss-invisible/core#90). From firefox-36 to
            # firefox-48 the engine read it only while interception was on, so
            # without a route it was None, like a form sent empty. From
            # firefox-49 it reads every body up to 10 MB, as upstream's does.
            # It is recorded here because this is where somebody will come
            # looking.
            **({"postData": params["postData"]}
               if params.get("postData") is not None else {}),
            "isNavigationRequest": bool(self.navigation_id),
            "resourceType": _resource_type(params),
            "frame": page.frame_for(frame_id).channel,
        })

    @property
    def raw_headers(self) -> List[Dict[str, str]]:
        return _unpack_headers(self._headers)

    def announced(self) -> None:
        """⛔ THE ANNOUNCEMENT CARRIED THEM AND NOTHING READS THEM AGAIN: the client takes
        a request's headers and POST body (up to 10 MB) from the `__create__`, and the
        server answers `rawRequestHeaders` from `_headers`. A NEW dict, not a pop: the
        message that went up may still be waiting in a queue, and it holds the old one."""
        self.initializer = {k: v for k, v in self.initializer.items()
                            if k not in ("headers", "postData")}

    def released(self) -> None:
        self._headers = ()
        self.response = None

    def continued_at(self, url: str) -> None:
        """A route sent this request on to `url`.

        ⛔ THE ENGINE SAYS NOTHING OF IT: it applies a route's URL as an
        internal redirect, as upstream's does, so this is the one place that
        knows. Two things follow from it, and both are told here: the
        response is `url`'s (Playwright's server answers `response.url` with
        the overridden URL), and a navigation's document went to `url`, which
        is where the lifecycle judges its commit. Until this, a
        `route.fallback(url=...)` on a navigation made `goto` refuse the page
        the route had sent it to (B326)."""
        self.url = url
        if self.navigation_id:
            self.page.lifecycle.went_to(self.navigation_id, url)

    def op_response(self, params: Dict) -> Any:
        return {"response": self.response.channel if self.response else None}

    def op_raw_request_headers(self, params: Dict) -> Any:
        return {"headers": self.raw_headers}

    def op_failure(self, params: Dict) -> Any:
        """⛔ NULL means "it did not fail", and that is a different answer from
        an empty string. `_network.py` reads `errorText` and hands back None
        when there is none, so an empty string here would make every successful
        request look like it failed with a blank reason."""
        return {"error": {"errorText": self.failure} if self.failure else None}


class ResponseDispatcher(Dispatcher):
    TYPE = "Response"
    METHODS = {
        "body": "op_body",
        "rawResponseHeaders": "op_raw_response_headers",
        "securityDetails": "op_security_details",
        "serverAddr": "op_server_addr",
        "sizes": "op_sizes",
        "httpVersion": "op_http_version",
    }

    def __init__(self, server, request: RequestDispatcher,
                 params: Dict) -> None:
        self.request = request
        self._headers = _pack_headers(_headers_array(params.get("headers")))
        self.protocol_version = params.get("protocolVersion") or ""
        self._remote = (sys.intern(params.get("remoteIPAddress") or ""),
                        params.get("remotePort") or 0)
        # The certificate the engine read off the channel, or None for a
        # response that did not come over TLS.
        self.security_details = _shared_details(params.get("securityDetails"))
        # ⛔ The parent is the REQUEST, which is where the driver puts it.
        # Unlike the ElementHandle case this one is not load-bearing today -
        # `_network.py` reads its request from the INITIALIZER, not from the
        # tree - but the parentage also decides what a disposal takes with it,
        # and a response outliving its request is not a shape anybody has
        # thought about. Matching the driver costs one word.
        super().__init__(server, request, {
            "url": request.url,
            "status": params.get("status") or 0,
            "statusText": params.get("statusText") or "",
            "headers": _unpack_headers(self._headers),
            "request": request.channel,
            "fromServiceWorker": bool(params.get("fromServiceWorker")),
            # ⛔ EVERY timing field is mandatory and -1 means "did not happen".
            # Leaving one out is a KeyError in `_network.py`; leaving it at 0
            # claims the phase took no time, which is a different lie.
            "timing": {"startTime": 0, "domainLookupStart": -1,
                       "domainLookupEnd": -1, "connectStart": -1,
                       "secureConnectionStart": -1, "connectEnd": -1,
                       "requestStart": -1, "responseStart": -1},
        })

    @property
    def raw_headers(self) -> List[Dict[str, str]]:
        return _unpack_headers(self._headers)

    @property
    def remote(self) -> Dict[str, Any]:
        return {"ipAddress": self._remote[0], "port": self._remote[1]}

    def announced(self) -> None:
        """The client took the headers and the timing from the `__create__` (a new dict,
        not a pop: see `RequestDispatcher.announced`)."""
        self.initializer = {k: v for k, v in self.initializer.items()
                            if k not in ("headers", "timing")}

    def released(self) -> None:
        self._headers = ()
        self.security_details = None

    def op_body(self, params: Dict) -> Any:
        """The response body, base64, straight from the engine.

        This raised unconditionally between 2026-08-24 and 2026-08-30, because
        `Network.getResponseBody` had been removed from Juggler while trimming
        it. The command is back, and so is this. Reported from outside by
        someone identifying protection vendors from three signals - URL,
        headers, and the body of the scripts - who was left with two.

        ⛔ ONE KEY, and it has to be one. `_connection.py` asserts
        `len(result) == 1` and returns that value unwrapped, so the engine's
        second field cannot be forwarded even though it is the more
        interesting of the two.
        """
        page = self.request.page

        # ⛔ THE ENGINE ONLY HAS THE BODY ONCE THE REQUEST HAS FINISHED, and
        # `response.body()` upstream does not wait, so calling it from a
        # `page.on("response")` handler is a race that the caller cannot see
        # and cannot fix. It bites the MAIN DOCUMENT almost every time and
        # subresources almost never, because the document is still streaming
        # when its response event fires: measured on a three-request page,
        # the JSON and the script came back and the document answered
        # `Request "17" is not found`.
        #
        # `_requests` holds exactly the requests still in flight - the page's
        # own handler pops them on `requestFinished` and on `requestFailed` -
        # so waiting on it asks the question this method actually means. The
        # deadline is short and its expiry is not fatal: the send below runs
        # anyway, and a genuine absence still surfaces as the engine's error
        # rather than as a hang.
        deadline = time.monotonic() + 10.0
        rid = self.request.request_id
        while rid in getattr(page, "_requests", {}) and time.monotonic() < deadline:
            time.sleep(0.02)

        # ⛔ `page.send`, NOT `page.conn.send`: the command lives on
        # PageHandler, so it is scoped to a SESSION. Sent without one the
        # engine answers `Handler for does not implement method
        # "Network.getResponseBody"` - with a blank where the session should
        # be, which reads like a missing handler and is really a missing
        # address. The route commands next door live on PageHandler too, and
        # `RouteDispatcher._send` uses `page.send` for the same reason.
        answer = page.send(
            "Network.getResponseBody", {"requestId": rid}) or {}
        if answer.get("evicted"):
            # ⛔ The reason the old refusal existed, kept for the one case
            # where it is still true: this body really is gone. The engine
            # caps storage at 100 MB per tab and a tenth of that per response,
            # and evicts oldest-first past the cap. Handing back an empty
            # string would read as an empty page rather than a dropped body,
            # which is the same lie the removal note warned about.
            raise ProtocolException(
                "response.body() is not available: the engine evicted this "
                "body to stay under its response-storage cap (100 MB per tab, "
                "10 MB per response). Read the body sooner, or fetch the URL "
                "again if it is still there")
        return {"binary": answer.get("base64body") or ""}

    def op_raw_response_headers(self, params: Dict) -> Any:
        return {"headers": self.raw_headers}

    def op_http_version(self, params: Dict) -> Any:
        """⛔ Juggler sends it on `requestFinished`, not on `responseReceived`,
        so a response asked before the request finished does not know yet. It
        answers what it has - the alternative is blocking a property read on a
        network event that may never come."""
        return {"value": self.protocol_version or "unknown"}

    def op_security_details(self, params: Dict) -> Any:
        """⛔ THIS ANSWERED None FOR EVERY RESPONSE, HTTPS INCLUDED, which a
        script reads as "not over TLS": a value, not a refusal. The engine sent
        `securityDetails: null` from 2026-08-24 through firefox-48, and this
        answer was written against that. The engine after firefox-48 reports
        the certificate as upstream does; this hands on whatever the engine
        sent, so an engine that still sends null answers None, as before."""
        return {"value": self.security_details}

    def op_server_addr(self, params: Dict) -> Any:
        return {"value": self.remote if self.remote["ipAddress"] else None}

    def op_sizes(self, params: Dict) -> Any:
        return {"sizes": {"requestBodySize": 0, "requestHeadersSize": 0,
                          "responseBodySize": 0, "responseHeadersSize": 0}}


class RouteDispatcher(Dispatcher):
    """One intercepted request, waiting for the caller to decide.

    ⛔ A ROUTE THAT IS NEVER ANSWERED HANGS THE PAGE, and it hangs it silently.
    The request sits held in the network layer; nothing errors, the page simply
    never finishes loading, and the failure surfaces as a timeout on whatever
    the caller does next. Playwright's client answers automatically when no
    handler matches - that safety net only works if this object reaches it,
    which is why the `route` event is emitted the instant the request is
    intercepted and never lazily.
    """

    TYPE = "Route"
    METHODS = {
        "abort": "op_abort",
        "continue": "op_continue",
        "fulfill": "op_fulfill",
        "redirectNavigationRequest": "op_redirect",
    }

    def __init__(self, server, request: "RequestDispatcher") -> None:
        self.request = request
        self.answered = False
        super().__init__(server, request.page, {"request": request.channel})

    def _send(self, command: str, params: Dict) -> Any:
        if self.answered:
            raise ProtocolException(
                "this route was already answered: a request can be aborted, "
                "continued or fulfilled exactly once")
        self.answered = True
        params = dict(params)
        params["requestId"] = self.request.request_id
        # ⛔ ON THE PAGE'S SESSION. The three interception commands are
        # `Network.*`, which Juggler serves per page; sent on the browser
        # session they came back "Handler for does not implement method", the
        # held request was never released and the page hung on its first
        # request. Every route that ever reached a handler failed this way.
        # ⛔ THE ANSWER TO A REQUEST THE BROWSER HAS ALREADY CLOSED IS NOT AN ERROR. The page cancels requests while a route is
        # deciding (a fetch aborted, an image replaced, an iframe removed, a beacon with its document): the engine takes
        # the request out of its held set at once, and the late `continue`/`abort`/`fulfill` meets "Cannot find request".
        # Stock Playwright sends these commands as may-fail and tells the client nothing (`sendMayFail`). Ours passed the
        # error up; the client kept it as the error of the whole connection and raised it on the NEXT route command,
        # which was never sent: its request stayed held in the engine, its handler failed too, and so on down the page
        # (measured on a real news page: six held requests in a row, one a beacon, networkidle never).
        # ⛔ EVERY protocol error of the three commands, not one wording of it. The engine says "Cannot find request" when
        # the request left its held set first, and "NS_BINDING_ABORTED [nsIInterceptedChannel.resetInterceptionWithURI]"
        # when the channel was cancelled while the answer was on its way: the same event, two messages. Stock's
        # `sendMayFail` swallows both, and a list of the wordings we have met would fail on the next one.
        try:
            result = self.request.page.send(command, params)
        except juggler.ProtocolError:
            result = None
        except juggler.TargetClosedError:
            result = None            # the page went away: nothing is held any more
        self.dispose()
        return result

    def op_abort(self, params: Dict) -> Any:
        """⛔ The error code travels: `NS_ERROR_ABORT` and `NS_ERROR_FAILURE`
        are not the same thing to a page that inspects the failure, and
        collapsing every reason into one is the sort of flattening a detector
        can read.

        ⛔ AND A `route.abort()` WITH NO CODE IS "failed", as Playwright's own
        server has it (`errorCode || "failed"`), which the engine turns into
        `NS_ERROR_FAILURE`. This defaulted to "aborted", so the navigation
        failed with `NS_ERROR_ABORT` where Playwright's Firefox says
        `NS_ERROR_FAILURE` (B325)."""
        return self._send("Network.abortInterceptedRequest",
                          {"errorCode": params.get("errorCode") or "failed"})

    def op_continue(self, params: Dict) -> Any:
        payload = only_set({
            "url": params.get("url"),
            "method": params.get("method"),
            "headers": _headers_array(params.get("headers"))
                       if params.get("headers") is not None else None,
            "postData": params.get("postData"),
        })
        # Before the command, not after: the document may commit before its
        # reply is read, and the lifecycle judges the commit by this.
        if params.get("url"):
            self.request.continued_at(params["url"])
        return self._send("Network.resumeInterceptedRequest", payload)

    def op_fulfill(self, params: Dict) -> Any:
        """⛔ THE BODY IS BASE64 ON THE WIRE, always. The client already
        encodes it and names the field `body` with `isBase64` beside it;
        Juggler wants `base64body`. Handing over the raw string produces a page
        whose bytes are the base64 TEXT, which renders as gibberish rather than
        failing."""
        body = params.get("body")
        if body is not None and not params.get("isBase64"):
            import base64 as _b64
            body = _b64.b64encode(str(body).encode("utf-8")).decode("ascii")
        return self._send("Network.fulfillInterceptedRequest", only_set({
            "status": params.get("status") or 200,
            "statusText": params.get("statusText") or "",
            "headers": _headers_array(params.get("headers")),
            "base64body": body,
        }))

    def op_redirect(self, params: Dict) -> Any:
        return self._send("Network.resumeInterceptedRequest",
                          {"url": params["url"]})




# ── page ────────────────────────────────────────────────────────────────────
class _Adoption:
    """ONE ENGINE TARGET ON ITS WAY TO THE CLIENT: the single record of where it is, and the only thing an event about it may change.

    attached  - the engine said `Browser.attachedToTarget`; nothing is built yet
    building  - the adoption thread is making the `PageDispatcher` (init scripts, replay, the main frame)
    waiting   - the page is built and waits for the engine's `Page.ready` (a popup: for as long as the engine takes)
    announced - the client was told of the page (`page` event); it lives in the registries

    and `gone`, set by the engine's `Browser.detachedFromTarget` AT ANY MOMENT, whatever the state.

    ⛔ THE INVARIANT, which `test_every_order_of_the_events_of_a_popup_gives_one_page_event` proves over EVERY order of attach, frame,
    commit, ready, detach and of the adoption's own steps: a target that was attached and is not a page a caller asked for gives the client
    EXACTLY ONE `page` event, at its ready or at its disappearance (and its close right after, if it disappeared), unless its context closed
    first. The adoption never decides alone that a target is lost: every wait it makes looks at `gone`, every command it sends that finds
    the session gone ends in the same place as a detach. This replaces four patches of the same race (a detach before the ready, during
    the build, between the build and the wait, and a command answered 'cannot find session').
    """

    __slots__ = ("target_id", "opener", "context_id", "requested", "state", "gone", "page", "session", "trace", "t0", "downloads")

    #: What the engine says about a target that the trace keeps (the events of its page's birth and of its disappearance).
    TRACED = ("Page.frameAttached", "Page.navigationStarted", "Page.navigationCommitted", "Page.navigationAborted",
              "Page.ready", "Page.frameDetached", "Browser.detachedFromTarget")

    def __init__(self, target_id: str, opener: Optional["PageDispatcher"], context_id: Optional[str] = None,
                 session: Optional[str] = None) -> None:
        self.target_id = target_id
        self.opener = opener
        self.context_id = context_id
        self.session = session
        #: ⛔ A SHORT TRACE OF THE TARGET, IN MEMORY: what the engine said and what the adoption did, with the milliseconds since the attach.
        #: It costs a list of at most 60 short strings per target in flight and nothing afterwards; it is written in the warning and in the
        #: error when a popup is not announced or is dropped, so that a red run on a machine nobody can look at explains itself (the order
        #: of the events is what decides the outcome of an adoption).
        self.t0 = time.monotonic()
        self.trace: List[str] = ["attached +0ms"]
        #: The `download` events for the opener of a tab not announced yet, in order: said right after the `page` event of the tab, as
        #: Playwright's server says them (the popup is reported, then the download of the opener).
        self.downloads: List = []
        self.requested: Optional[bool] = None
        self.state = "attached"
        self.gone = False
        self.page: Optional["PageDispatcher"] = None

    def note(self, what: str) -> None:
        if len(self.trace) < 60:
            self.trace.append("%s +%dms" % (what, int((time.monotonic() - self.t0) * 1000)))

    def trace_text(self) -> str:
        return "events of the target: " + ", ".join(self.trace)


def _with_trace(failure: BaseException, trace: str) -> BaseException:
    """The same failure, its message followed by the trace of the target (the class is kept when it can be built from a message)."""
    if trace in str(failure) or "events of the target" in str(failure):
        return failure
    try:
        return type(failure)("%s [%s]" % (failure, trace))
    except Exception:
        return RuntimeError("%s [%s]" % (failure, trace))


#: The key of a context's `viewport` that says the size is only the one the core declares for the main window (`context_geometry`), not one
#: the user chose. The session puts it on its default context options (`_default_context_kwargs`); a viewport the user passes has no such
#: key, so it replaces the declared one whole. It travels to the engine as `isDeclaredDefault` of `Browser.setDefaultViewport`, where a popup
#: that names no size is then left to its own window; it never reaches the client (`_viewport_as_told`).
DECLARED_VIEWPORT_KEY = "isDeclaredDefault"


def declared_viewport(viewport: Dict[str, Any]) -> Dict[str, Any]:
    """`viewport` (the core's `{"width", "height"}`) marked as the declared default of the session."""
    return dict(viewport, **{DECLARED_VIEWPORT_KEY: True})


def _viewport_is_declared(viewport: Optional[Dict[str, Any]]) -> bool:
    return bool(viewport and viewport.get(DECLARED_VIEWPORT_KEY))


#: The keys of a context's declared geometry that a context with NO viewport emulation does not get: in Playwright `no_viewport=True` means no pin, so the
#: window keeps its own size (the engine gives the real window the declared frame and maximizes it). The ONE list of the three paths that merge the
#: declared defaults into a context: the in-process launchers (`merged_context_kwargs`), the served browser (`remote.py`) and the engine commands
#: (`_apply_context_options`).
NO_VIEWPORT_DROPS = ("viewport", "screen")


#: The keys of the session's declared defaults that are the LAUNCH'S EXIT's facts, not the machine's: the language, the zone and the position
#: follow the exit the page leaves by. A context with a proxy of its own leaves by another exit, so these are not merged into it: they are
#: the exit of THAT proxy's (`own_proxy_context`), and what the caller wrote for the context is all that is left of them.
EXIT_DEFAULTS = ("locale", "timezoneId", "timezone_id", "geolocation")


def context_defaults_for(defaults: Dict[str, Any], no_viewport: Any, own_proxy: Any = None) -> Dict[str, Any]:
    """The session's declared context defaults for a context that asks for `no_viewport` (Playwright's `noViewport` / `noDefaultViewport`) or not,
    and for a context that has a proxy of its own (`own_proxy`: the `proxy` the caller wrote) or not: the language, the zone and the position of
    the launch's exit are not the defaults of a context behind another exit (`EXIT_DEFAULTS`)."""
    drops = (() if not no_viewport else NO_VIEWPORT_DROPS) + (EXIT_DEFAULTS if own_proxy else ())
    return {key: value for key, value in defaults.items() if key not in drops}


def merged_context_kwargs(defaults: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    """The keywords a `new_context` / `new_page` is made with: the declared defaults (none of the pinned geometry under `no_viewport=True`), then the user's."""
    merged = context_defaults_for(defaults, user.get("no_viewport"), user.get("proxy"))
    merged.update(user)
    return merged


def _context_has_no_viewport(options: Dict[str, Any]) -> bool:
    """Whether the context was made with `no_viewport=True` (the client says it as `noDefaultViewport`): its pages are not pinned."""
    return bool(options.get("noDefaultViewport"))


def _viewport_as_told(viewport: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The size the client is told: the width and the height, never the mark."""
    if not viewport:
        return None
    return {"width": viewport["width"], "height": viewport["height"]}


def _target_is_gone(error: BaseException) -> bool:
    """Whether a failed command failed because the target or its session no longer exists (the engine closed the tab under it)."""
    if isinstance(error, juggler.TargetClosedError):
        return True
    text = str(error).lower()
    return "cannot find session" in text or "target closed" in text or "session closed" in text
class BindingCallDispatcher(Dispatcher):
    """One call of an exposed function, waiting for the client's answer.

    The client runs the Python function and sends `resolve` or `reject`; the answer goes back into the promise the page is
    holding, in the context the call came from (`controller.deliver`, see `_bindings`)."""

    TYPE = "BindingCall"
    METHODS = {"resolve": "op_resolve", "reject": "op_reject"}

    def __init__(self, server, page: "PageDispatcher", frame: "FrameDispatcher", context_id: str, native: str,
                 name: str, seq: int, args: List[Any]) -> None:
        self.page = page
        self.context_id = context_id
        self.native = native
        self.seq = seq
        super().__init__(server, page, {
            "frame": frame.channel, "name": name,
            "args": [_serialize(a) for a in args]})

    @staticmethod
    def _deliver(page: "PageDispatcher", context_id: str, native: str, seq: int, ok: bool, value: Any) -> None:
        """`value` is a plain JSON value, or the `Argument` of an answer."""
        end = page._binding_ends.get((context_id, native))
        if end is None:
            return          # the document left (or never handed its end over): nobody is waiting
        try:
            answer = value.call_argument() if isinstance(value, Argument) else {"value": value}
            page.injected.call_raw(context_id, _bindings.DELIVER,
                                   [{"objectId": end}, {"value": seq}, {"value": ok}, answer],
                                   by_value=True, timeout=10.0)
        except Exception:
            pass            # the document left: nobody is waiting for the answer

    def op_resolve(self, params: Dict) -> Any:
        """The answer goes to the page the way Playwright's goes: through `parseEvaluationResultValue`, so a Date is a Date and a NaN is a NaN
        (`_arguments.Argument`), in the context the call came from.

        ⛔ AN ANSWER THIS CANNOT DELIVER REJECTS THE PAGE'S PROMISE WITH THE REASON, and does not leave it waiting for ever: a JSHandle (its
        object lives in the caller's world, the answer is read in the page's own) or a BigInt that is the whole answer."""
        argument = None
        try:
            argument = Argument(self.page.injected, self.context_id, None, params.get("result"),
                                what="result", handles_allowed=False)
            argument.call_argument()
        except Exception as failure:
            if argument is not None:
                argument.release()
            self._deliver(self.page, self.context_id, self.native, self.seq, False, str(failure) or "binding failed")
            self.dispose()
            return None
        try:
            self._deliver(self.page, self.context_id, self.native, self.seq, True, argument)
        finally:
            argument.release()
        self.dispose()
        return None

    def op_reject(self, params: Dict) -> Any:
        error = (params.get("error") or {}).get("error") or {}
        self._deliver(self.page, self.context_id, self.native, self.seq, False,
                      error.get("message") or error.get("name") or "binding failed")
        self.dispose()
        return None


class PageDispatcher(Dispatcher):
    TYPE = "Page"
    #: No hand until `_build` gives it one: a page without it acts as the
    #: caller wrote.
    pointer: Optional[Pointer] = None
    METHODS = {
        "screencastFrameAck": "op_noop",
        "mouseMove": "op_mouse_move",
        "mouseDown": "op_mouse_down",
        "mouseUp": "op_mouse_up",
        "mouseClick": "op_mouse_click",
        "mouseWheel": "op_mouse_wheel",
        "keyboardDown": "op_key_down",
        "keyboardUp": "op_key_up",
        "keyboardPress": "op_key_press",
        "keyboardType": "op_key_type",
        "keyboardInsertText": "op_key_insert",
        "close": "op_close",
        "goBack": "op_go_back",
        "goForward": "op_go_forward",
        "reload": "op_reload",
        "updateSubscription": "op_update_subscription",
        "setViewportSize": "op_set_viewport_size",
        "emulateMedia": "op_emulate_media",
        "screenshot": "op_screenshot",
        "screencastStart": "op_screencast_start",
        "screencastStop": "op_screencast_stop",
        "bringToFront": "op_bring_to_front",
        "exposeBinding": "op_expose_binding",
        "touchscreenTap": "op_touchscreen_tap",
        "requests": "op_requests",
        "__waitInfo__": "op_noop",
        "requestGC": "op_request_gc",
        "addScriptTag": "op_add_script_tag",
        "addStyleTag": "op_add_style_tag",
        "consoleMessages": "op_console_messages",
        "pageErrors": "op_page_errors",
        "clearConsoleMessages": "op_clear_console_messages",
        "clearPageErrors": "op_clear_page_errors",
        "webStorageItems": "op_storage_items",
        "webStorageGetItem": "op_storage_get",
        "webStorageSetItem": "op_storage_set",
        "webStorageRemoveItem": "op_storage_remove",
        "webStorageClear": "op_storage_clear",
        "runBeforeUnload": "op_run_before_unload",
        "addInitScript": "op_add_init_script",
        "setNetworkInterceptionPatterns": "op_set_interception",
    }

    def __init__(self, server, context: "BrowserContextDispatcher",
                 session: str, target_id: str, number: int,
                 opener: Optional["PageDispatcher"] = None, is_gone=None) -> None:
        self.context = context
        #: Whether the engine has taken the target away (the adoption's record says so): every wait of the build looks at it.
        self._is_gone = is_gone or (lambda: False)
        #: True while `page.route()` holds this page's requests. The context
        #: keeps its own flag: a request is offered to the page's handlers
        #: first, and the client falls through to the context's.
        self.intercepting = False
        self.session = session
        self.target_id = target_id
        #: ⛔ THIS PAGE'S NUMBER IN THE SESSION, GIVEN, NOT COUNTED: the one
        #: the client reserved at the `new_page()` call, or for a page the
        #: site opened the one `_behaviour.popup_number` derives from its
        #: opener (see `BrowserDispatcher._spawn_adoption`). Every act of the
        #: page draws under it, and it travels to the client in the
        #: initializer so the cursor draws under the same one.
        self.number = number
        #: How many pages the site has opened from this one, which is the
        #: rank of the next one among them. Moved only under the browser's
        #: `_targets_lock`, on the reader thread, in the engine's order.
        self.popups_opened = 0
        # ⛔ The once-guard for `announce_closed` lives under this lock, not
        # in a bare attribute: the close arrives on up to four threads
        # (`op_close`, the reader's detach, an adoption finishing early, a
        # context closing underfoot) and check-then-set without it emits
        # `close` twice when the two interleave between the test and the set.
        # Re-entrant: it is also the gate of this page's events (`_deliver`),
        # and an event whose handling ends the page closes it from inside.
        self._close_lock = threading.RLock()
        self._announced_closed = False
        #: Set when this page is over: announced closed (`announce_closed`), or its engine's detach arrived while the target was still
        #: being adopted (`BrowserDispatcher._handle_detach`), or the connection to the engine ended (`op_close`). `op_close` waits on it.
        self._ended = threading.Event()
        # The id Juggler gave the running screencast, or None. One per page,
        # because the engine holds one capture sink per window.
        self._screencast_id: Optional[str] = None
        # ⛔ THE THREE FIELDS BELOW ARE ONE STATE AND MOVE TOGETHER, under
        # `_screencast_lock`: the id, whether a start is still waiting for its
        # reply, and the frame that came in during that wait. The frames
        # arrive on the reader thread and the start/stop on a worker, and the
        # engine lets ONE frame be in flight until it is acknowledged, so a
        # frame the handler cannot acknowledge ends the stream for good (see
        # `_on_screencast_frame`).
        self._screencast_lock = threading.Lock()
        self._screencast_starting = False
        self._screencast_early: Optional[Dict] = None
        conn = context.browser.conn
        # ⛔ THIS PAGE'S OWN EVENTS ARE HELD FROM HERE, not dropped. A page the
        # SITE opened has usually sent its document request, and often had the
        # response, before this object exists: the replay below hands those to
        # the lifecycle and the injected script, which ignore the network, and
        # the ones arriving between the replay and `_install_events` went to
        # nobody. Measured 2026-10-04 on firefox-35: for a `window.open` and a
        # `target=_blank` popup `context.on("request")`/`("response")` saw the
        # stylesheet, the image and the favicon, and never the document itself
        # - the response a PDF opened in a new tab lives in. The subscriber is
        # registered BEFORE the replay, so the buffered events reach it too,
        # and it holds rather than handles until the channel exists. The idea
        # and its de-duplication are richardpowellus's, from #268.
        #
        # ⛔ AFTER THE LIFECYCLE AND THE INJECTED SCRIPT, NOT BEFORE THEM. The
        # connection calls its subscribers in the order they registered, and
        # this page's handler reads what those two already learned from the
        # same event: registered first, a child frame's `frameAttached` reached
        # the page before the lifecycle knew the frame, and the frame came out
        # with no parent (`test_nested_frame_actions`, two failures, measured
        # 2026-10-04). What matters for the hold is only that it precedes the
        # replay.
        self._held: Optional[List] = []
        self._held_lock = threading.Lock()
        self._frames_lock = threading.RLock()
        #: The events that did not fit in the hold (`HELD_CAP`): counted, and said once when the hold ends (`_install_events`).
        self._held_dropped = 0
        #: ⛔ THE `domcontentloaded` AND `load` OF A POPUP THAT ARE SAID BEFORE IT IS ANNOUNCED. The page is built at once and announced when
        #: the engine says Page.ready, which is also when its document commits, so the document may have loaded before the client hears
        #: of the page: a `page.on("load")` registered in the handler of the `page` event would never fire. Playwright's own page is
        #: reported after its ready and the listener hears the load. Those two states are said again right after the announcement, in
        #: their order (the first time they set the state the client reads, so `wait_for_load_state` returns at once).
        self._announce_lock = threading.RLock()
        self._announced = False
        self._said_before_announcement: List = []
        # ⛔ SUBSCRIBE AND BE HANDED THE MISSED EVENTS IN ONE STEP, with the events of the sessions held (`events_gate`): an event the
        # engine's reader delivers between the subscription and the replay would reach the lifecycle BEFORE the older ones the replay
        # brings, and the lifecycle would end at the older state (a popup at about:blank after its destination committed). Nothing in the
        # step waits for an event or a reply: the readers are subscribed, the buffer is handed over, the gate opens.
        try:
            with context.browser.events_gate():
                self.lifecycle = Lifecycle(conn, session)
                self.injected = InjectedScript(conn, session)
                conn.add_listener(self._route_juggler_event)
                # ⛔ THE EVENTS THIS PAGE ALREADY MISSED, handed over now that the two things that need them exist. `Page.frameAttached` and
                # the `Runtime.executionContextCreated` pair are sent by the browser BEFORE the `Browser.newPage` reply that told us which
                # session to build this object for, so without the replay the lifecycle waits twenty seconds for a main frame that was
                # announced before it was born.
                #
                # ⛔ AND IT DELIBERATELY DOES NOT REACH `_on_juggler_event`, which is not wired yet and cannot be: that handler emits on
                # `self.channel`, and the channel does not exist until `super().__init__` has run, which needs the main frame this replay
                # is what delivers. The events that precede a page describe its birth, and the initializer built below carries that - the
                # main frame is in it by name. (The page's own listener holds them: `_held`.)
                self.replayed_events = context.browser.replay(session, conn.dispatch_event)
        except BaseException:
            conn.remove_listener(self._route_juggler_event)
            for part in ("lifecycle", "injected"):
                try:
                    getattr(self, part).detach()
                except Exception:
                    pass
            raise
        try:
            self._build(server, context, session, conn, opener)
        except BaseException:
            # A popup can be gone before its main frame is announced: the
            # three subscribers registered above must not outlive the attempt.
            conn.remove_listener(self._route_juggler_event)
            self.lifecycle.detach()
            self.injected.detach()
            raise

    def _main_frame_unless_gone(self) -> str:
        """The main frame id, waiting for the engine to announce it - for as long as the target exists. A tab that is closed before the
        engine announced its frame (a download's) never will: the wait ends at once and a frame of our own name keeps the object whole."""
        waited = 0.0
        while True:
            try:
                return self.lifecycle.wait_for_main_frame(timeout=0.1)
            except TimeoutError:
                waited += 0.1
                if self._is_gone():
                    self.gone_while_building = True
                    return "gone-" + str(self.target_id)
                if waited >= 20.0:
                    raise

    def _build(self, server, context: "BrowserContextDispatcher",
               session: str, conn, opener: Optional["PageDispatcher"]) -> None:
        """The rest of the construction, under `__init__`'s cleanup."""
        # ⛔ A TARGET THAT GOES AWAY WHILE ITS PAGE IS BEING INITIALIZED (a download's empty tab, closed by the engine within milliseconds)
        # makes the engine answer "cannot find session" to the command. That is the detach-before-ready case again, caught a step later:
        # the page is still built, flagged gone, and announced and closed as Playwright's is - not discarded with a warning.
        self.gone_while_building = False
        try:
            self.injected.install()
        except Exception as failure:
            if not _target_is_gone(failure):
                raise
            self.gone_while_building = True
        self.actions = context.browser.actions_for_page(
            session, self.lifecycle, self.injected, self.number)
        #: The viewport as the client was told it (the initializer's, then
        #: `setViewportSize`): the hand plans inside it, unless the page is not pinned (`planning_viewport`).
        self.viewport_size = _viewport_as_told(context.options.get("viewport")) or {
            "width": 1280, "height": 720}
        #: ⛔ A POPUP THE ENGINE DID NOT PIN has no viewport of its own: its size is its window's, which can still change after its first
        #: script, so the client is told none (`viewport_size` None, Playwright's meaning of a page whose viewport is not emulated) and
        #: the wrapper reads the size when it needs it (`planning_viewport`). True from birth for a popup under the declared default;
        #: `setViewportSize` pins the page and ends it.
        self.viewport_unpinned = self._is_unpinned(context, opener)
        self._last_window_size: Optional[Dict[str, int]] = None
        #: ⛔ THE HAND, built where the page's number and the session's seed
        #: meet: one stream per page, the seed the client's cursor drew from
        #: (`_cursor.page_motion_seed`). See `pointer.py`.
        self.pointer = Pointer(
            self.actions, self.injected, self.number,
            context.browser.session_seed, context.browser.motion_budget_s,
            self.planning_viewport,
            draws=context.browser.pointer_draws)
        self._frames: Dict[str, Any] = {}
        #: The child frames the client was told of (`frameAttached`), to tell it of the ones born before the hook was in.
        self._told_attached: set = set()
        self._requests: Dict[str, Any] = {}
        #: navigationId -> the document RequestDispatcher of that navigation.
        #: ⛔ AN INDEX, NOT A SECOND COPY: the response itself keeps living on
        #: the request, and this only answers "which request loaded navigation
        #: N". It cannot be replaced by a scan of `_request_log`, which is
        #: capped, nor of `_requests`, which is emptied on `requestFinished` -
        #: and by the time `goto` stops waiting for `load` the document request
        #: has finished. Capped like the logs, and a REDIRECT overwrites its
        #: own entry hop by hop, so the last writer is the final hop, which is
        #: the response Playwright answers with.
        self._navigation_requests: Dict[str, Any] = {}
        # ⛔ CAPPED, and that is not a detail: a page printing in a loop
        # would exhaust the memory of the process DRIVING it. Playwright keeps
        # the same logs and caps them for the same reason.
        self._console_log: List[Dict] = []
        self._error_log: List[Dict] = []
        #: ⛔ Capped like the others: a page that fetches in a loop
        #: must not exhaust the process driving it.
        self._request_log: List[Any] = []
        #: Dialogs still open, by id: when they opened (monotonic seconds),
        #: their rank on this page and their text. `answer_dialog` reads them
        #: to answer after a reader's pause, see `dialogs.plan_answer_ms`.
        self._dialogs_open: Dict[str, Any] = {}
        self._dialogs_seen = 0
        #: `page.expose_binding` names -> the script that makes the function (see `_bindings`).
        self._exposed: Dict[str, str] = {}
        #: The calls of exposed functions, announced in the order they were made, by one worker (see `_on_binding_called`).
        self._binding_jobs: "queue.Queue" = queue.Queue()
        self._binding_running = False
        self._binding_lock = threading.Lock()
        #: (execution context, native name) -> objectId of the function that answers the calls made there (see `_bindings`).
        self._binding_ends: Dict[tuple, str] = {}
        self.main_frame_id = self._main_frame_unless_gone()
        # ⛔ The Frame is created BEFORE the Page and adopted after: the Page
        # initializer has to name a mainFrame the client can already resolve.
        # ⛔ WITH WHAT THE LIFECYCLE ALREADY KNOWS OF IT, as every other frame is made (`frame_for`): the initializer is a snapshot, and
        # a popup commits and loads on its own time - what it did between its attach and this line was heard by the lifecycle and by
        # nobody that tells the client.
        known = self.lifecycle.frame(self.main_frame_id)
        self.frame = FrameDispatcher(
            server, self, self.main_frame_id,
            url=getattr(known, "url", "") or "",
            name=getattr(known, "name", "") or "",
            load_states=sorted(getattr(known, "states", []) or []) or None,
            told_commit=self._last_commit(known))
        viewport = self.told_viewport()
        # `pageNumber` is ours, not Playwright's: the number the page's
        # rhythms are drawn under (`pointer.py` and the actions' nonce read it
        # from `self.number`), told to the client so that it can name the page
        # the way the server does.
        initializer = {"mainFrame": self.frame.channel, "isClosed": False,
                       "pageNumber": self.number}
        if viewport is not None:
            initializer["viewportSize"] = viewport
        if opener is not None:
            # ⛔ THE OPENER TRAVELS IN THE INITIALIZER, and nowhere else. The
            # client resolves `page.opener()` from it and emits `popup` on the
            # opener when the context announces the page - so a page built
            # without it is tracked but orphaned: present in `context.pages`
            # while its opener never fires `popup` and `opener()` is None.
            initializer["opener"] = opener.channel
        super().__init__(server, context, initializer)
        self.emit("__adopt__", {"guid": self.frame.guid})
        self.frame.parent = self
        # ⛔ AFTER the Page exists: an event that fires during construction
        # would name a guid the client has not been told about yet.
        self._install_events()

    @property
    def browser(self) -> "BrowserDispatcher":
        return self.context.browser

    # ⛔ Six call sites used to reach `self.actions.keyboard`. The actions
    # engine owns the keyboard; a page pressing a key does not need to know
    # that, and now does not say it.
    @property
    def keyboard(self):
        return self.actions.keyboard


    # ⛔ THREE LEVELS, WRITTEN OUT EIGHT TIMES: `self.context.browser.conn`.
    # A page talks to the browser connection constantly, and every one of those
    # eight lines also asserted that a context has a browser and a browser has
    # a `conn`. One property, and the shape of the tree stops being everybody's
    # business.
    @property
    def conn(self) -> "juggler.Connection":
        return self.context.browser.conn



    def wait_until_ready(self, timeout: float = 20.0) -> None:
        """Return once the engine has said `Page.ready`; the caller announces the page to the client after it.

        ⛔ ANNOUNCED READY, BUT BUILT AT ONCE. Playwright's own page is reported as new on Page.ready (FFPage), and not before: the engine
        commits the page's initial about:blank after the frame is announced, and a `goto` sent before that commit is 'interrupted by
        another navigation to about:blank'. That is what the wait is for. It is NOT done inside the constructor, because the page has
        to exist while it waits: the first request of a popup opened by a link is held by a route (the context's, the served browser's)
        until the page's own routing answers it, and a popup whose commit waits for that answer never becomes ready if the page that
        would answer it is not built yet. Built, the page also follows the commit and the `load` that come with its own ready; built
        after them, the client would be told a frame of `about:blank` that is loaded already and never hears the `load`.
        """
        self.lifecycle.wait_for_page_ready(timeout=timeout)

    def announce(self, context: "BrowserContextDispatcher", replay: bool) -> None:
        """Tell the client of the page (the context's `page` event) and, for a popup, say again the load states it reached before:
        under one lock, so a state said live in between waits for the ones that came first."""
        # ⛔ NOT A PAGE THAT WAS CLOSED BEFORE ITS ANNOUNCEMENT (the context or the browser closed while it was being adopted): the close
        # has sent `close` and `__dispose__` for its guid, and a `page` event that names it makes the client throw. The close's lock first,
        # as in `_deliver`: the close is either over (nothing is announced) or waits for the announcement (and follows it).
        with self._close_lock, self._announce_lock:
            if self._announced_closed:
                self._announced = True
                self._said_before_announcement = []
                return
            context.emit("page", {"page": self.channel})
            earlier, self._said_before_announcement = self._said_before_announcement, []
            self._announced = True
            if replay:
                for frame, params in earlier:
                    if not frame.detached:
                        frame.told_states.discard(params["add"])      # said again on purpose: the emit would call it a duplicate
                        frame.emit("loadstate", params)

    def settle_events(self) -> None:
        """Return once every event the engine sent before this call has been handled: its reply comes after them, on one stream."""
        try:
            self.conn.send("Browser.getInfo", {}, timeout=5.0)
        except Exception:
            pass

    def _install_events(self) -> None:
        """Turn Juggler events into protocol events.

        ⛔ THE SUBSCRIPTION IS NOT OPTIONAL AND IT IS NOT FREE. Playwright asks
        the server to enable categories with `updateSubscription`, and this
        server ignores that and always sends: the events are cheap here because
        they are already crossing the pipe for the lifecycle, and a category
        that is off is a `page.on("console")` that silently never fires.

        ⛔ AND `console` AND `pageError` GO TO THE CONTEXT, not to the Page.
        `_browser_context.py` listens for them and re-emits on the page it
        finds in `params["page"]`. Emitting them on the Page instead produces
        no error at all: the handler simply never runs, and the user concludes
        their page prints nothing.
        """
        # ⛔ Registered on the connection's list, never chained, and already
        # in `__init__`: what is left here is to stop holding. EVERY event held
        # is delivered, of whatever kind, in the order it arrived: a `console`
        # message, a `pageError`, a `dialog` (an `alert()` blocks the page until
        # the client accepts it, and a client never told of it cannot), a
        # `crash`, a load state, a request. (Until 0.51.1 only the `Network.*`
        # ones were, and the rest were dropped.) The ones this handler does not
        # read - `Page.frameAttached` and the other events the lifecycle owns -
        # reach nothing here, and the lifecycle's own announcements are
        # reconciled below. A live event waits for the held ones and keeps
        # their order: a response handled before its request is dropped as
        # unknown.
        #
        # ⛔ AND EACH EVENT ONCE, AT ITS LAST PLACE. One that arrived after the
        # subscriber was registered but before the replay marked the session
        # live was both buffered by the browser and held here, so the replay
        # hands it over a second time, behind events older than it. It is the
        # same params object both times; keeping its last occurrence restores
        # the order the engine sent them in and announces each request once.
        #
        # ⛔ THE HOLD ENDS WHEN IT IS EMPTY, NOT WHEN IT IS TAKEN. The held events are delivered in rounds, outside the lock, and
        # `_held` is cleared only by a round that finds nothing: while a round is being delivered, a live event from the reader still
        # goes to the hold and waits for its turn. (Clearing it first, a live event went straight to its handler beside the round,
        # and a response could be handled before the request it answers.)
        delivered: Dict[int, Any] = {}      # the params objects already delivered, kept alive so their ids are not reused

        def give_back(held: List) -> None:
            last = {id(params): i for i, (_, params) in enumerate(held)}
            for i, (method, params) in enumerate(held):
                if last[id(params)] == i and id(params) not in delivered:
                    delivered[id(params)] = params
                    try:
                        self._deliver(method, params)
                    except Exception:
                        pass

        # A round ends when the reader is quiet. After FOUR rounds the rest is given back with the lock held (the old way): a page
        # that prints in a tight loop while it is born cannot keep the hold open for ever. The handlers do not wait for the reader, so
        # the lock is only a delay for it.
        for _ in range(4):
            with self._held_lock:
                held = self._held
                if not held:
                    self._held = None
                    break
                self._held = []
            give_back(held)
        else:
            with self._held_lock:
                while self._held:
                    held, self._held = self._held, []
                    give_back(held)
                self._held = None
        if self._held_dropped:
            warnings.warn(
                "invisible_playwright: %d event(s) of the page of target %s were lost while it was handed over to its dispatcher: more than "
                "%d were held (the cap that bounds the memory of a page that never finishes building)"
                % (self._held_dropped, self.target_id, self.HELD_CAP), RuntimeWarning, stacklevel=2)
        # ⛔ THE HAND-OVER IS ONE STEP, UNDER THE LIFECYCLE'S LOCK (`_hear_lifecycle`). What the client is told of a frame comes from two
        # places: the initializer, a snapshot of what the lifecycle knew when the frame dispatcher was made, and the lifecycle's own
        # announcements through a hook installed here. An event the lifecycle heard AFTER the snapshot and BEFORE the hook was told to
        # nobody - the commit of a popup's destination left its frame at `about:blank` for good - and the `DOMContentLoaded`/`load` held
        # at the same time were dropped with every held event that is not a `Network.*` one. Now the hook goes in and what the client was
        # not told is said in the same step, with the lock held: an event the lifecycle has heard is compared with what the client was
        # told, and the difference is said; one it has not heard yet waits for the lock and is announced by the hook.
        self._hear_lifecycle()

    def _hear_lifecycle(self) -> None:
        """Take what only the lifecycle can decide and send it up.

        ⛔ networkidle IS NOT AN ENGINE EVENT: it is born in
        `Lifecycle._settle` on a silence deadline, and until 2026-10-04 it went
        no further than the lifecycle's own waits. The client never got
        `loadstate {"add": "networkidle"}`, so `page.wait_for_load_state(
        "networkidle")`, `wait_for_url(..., wait_until="networkidle")` and
        `expect_navigation(wait_until="networkidle")` - which wait for exactly
        that event - timed out on a loaded, silent page. One definition, two
        consumers: `goto`'s wait and this event.

        The hook is installed and the frames are reconciled with what the client was told in the same step, with the lifecycle's lock held
        (not while the held events are delivered: their handlers may ask the engine, and the reader thread that answers needs the lock).
        """
        with self.lifecycle._cv:
            # ⛔ NOT ON A PAGE THAT CLOSED IN THE MEANTIME. The close detaches the lifecycle (no hook) and tells the client the page is gone
            # (`__dispose__`); the flag is set under the close's lock before it waits for this one. A hook put back now, and a frame
            # made under a page the client has dropped, is a `__create__` under a parent that no longer exists.
            if self._announced_closed:
                return
            self.lifecycle.announce = self._on_lifecycle
            self._reconcile_frames()

    @staticmethod
    def _last_commit(known: Any) -> Any:
        """The place in the engine's stream of the last document the lifecycle holds for this frame (None: none with an id)."""
        commits = getattr(known, "_commits", None)
        return commits[-1][0] if commits else None

    CANON_STATES = ("commit", "domcontentloaded", "load", "networkidle")

    def _forget_said_before_announcement(self, frame: "FrameDispatcher") -> None:
        """The load states a frame said before the page was announced belong to the document it had then: a commit drops them."""
        with self._announce_lock:
            if not self._announced:
                self._said_before_announcement = [e for e in self._said_before_announcement if e[0] is not frame]

    def _reconcile_frames(self) -> None:
        """Say to the client what the lifecycle heard between the snapshot of the initializer and the hook: the frames born or gone, the
        document a frame committed, the load states it reached. Under the lifecycle's lock."""
        lifecycle = self.lifecycle
        if self._announced_closed:
            return
        for frame_id in list(self._frames):
            if frame_id not in lifecycle.frames:
                child = self._frames.pop(frame_id, None)
                if frame_id in self._told_attached:
                    self._told_attached.discard(frame_id)
                    self.emit("frameDetached", {"frame": child.channel})
                child.detach()
        for frame_id in sorted(lifecycle.frames, key=lifecycle._depth):
            if frame_id == self.frame.frame_id:
                continue
            child = self.frame_for(frame_id)
            if frame_id not in self._told_attached:
                self._told_attached.add(frame_id)
                self.emit("frameAttached", {"frame": child.channel})
        for frame_id, known in list(lifecycle.frames.items()):
            frame = self.frame if frame_id == self.frame.frame_id else self._frames.get(frame_id)
            if frame is not None:
                self._reconcile_frame(frame, known)

    def _reconcile_frame(self, frame: "FrameDispatcher", known: Any) -> None:
        url, name = known.url or "", known.name or ""
        commit = self._last_commit(known)
        # A document the client was not told: a different address or name, or the same ones with another commit (a reload, a
        # navigation to the same address, between the snapshot and the hook).
        if url and ((url, name) != (frame.url, frame.name) or commit != frame.told_commit):     # no address yet: nothing committed
            # what a commit says (`_on_lifecycle`), once
            self._forget_said_before_announcement(frame)
            for state in self.CANON_STATES:
                frame.emit("loadstate", {"remove": state})
            frame.url, frame.name, frame.told_commit = url, name, commit
            navigation = known._commits[-1][1] if known._commits else None
            frame.emit("navigated", {"url": url, "name": name, "newDocument": self.navigation_document(navigation)})
            frame.committed_url = url
        for state in self.CANON_STATES:
            if state in known.states and state not in frame.told_states:
                frame.emit("loadstate", {"add": state})
            elif state not in known.states and state in frame.told_states and state != "commit":
                frame.emit("loadstate", {"remove": state})

    def _on_lifecycle(self, what: str, frame_id: str,
                      url: Optional[str] = None, *, name: str = "",
                      navigation: Optional[str] = None) -> None:
        # ⛔ THE CLIENT'S FRAMES COME FROM HERE ALONE. The lifecycle owns the
        # frame tree: it says a frame is born when its id is new, and gone when
        # it detaches or its parent's new document replaces it. Until 0.34.1
        # this page answered the engine's raw `frameAttached`/`frameDetached`
        # itself, so the main frame re-announced by every cross-process
        # navigation was announced to the client again, and an iframe whose
        # parent moved away was never retired: after six navigations
        # `page.frames` held eight entries for two frames (2026-10-12).
        if what == "frameDetached":
            child = self._frames.pop(frame_id, None)
            self._told_attached.discard(frame_id)
            if child is not None:
                self.emit("frameDetached", {"frame": child.channel})
                child.detach()
            return
        if what == "frameAttached":
            # Never the main frame: the lifecycle announces an id it sees for
            # the first time, and this page is built after its main frame was
            # seen (`wait_for_main_frame`); the initializer carries it.
            child = self.frame_for(frame_id)
            self._told_attached.add(frame_id)
            self.emit("frameAttached", {"frame": child.channel})
            return
        child = self.frame_for(frame_id)
        if what == "networkidle":
            child.emit("loadstate", {"add": "networkidle"})
        elif what == "sameDocument":
            # ⛔ THE CLIENT HAS TO HEAR THIS ONE TOO, and until 2026-09-20 it
            # did not. A pushState, a hash change, the route change of every
            # single-page application arrives as `Page.sameDocumentNavigation`
            # and not as a `navigationCommitted`; the lifecycle updated its own
            # record of the frame's URL and nothing went up, so `page.url` kept
            # the URL of the last full load and `wait_for_url` never resolved.
            # Measured against a page that routes in the client: the fetch
            # returned 200, the content changed, `location.href` changed, and
            # `page.url` still named the previous document thirty seconds
            # later - a click that worked, reported as a timeout.
            #
            # ⛔ AND IT IS SENT FROM HERE, NOT FROM `_on_juggler_event`, because
            # of ORDER: the lifecycle calls this under its lock before it wakes
            # a waiter, so a `goto` to a fragment answers after its `navigated`
            # (as upstream does). Sent from the page's own listener it raced
            # the answer, and `page.url` read one step behind (2026-10-04).
            #
            # No `newDocument`: that key is how the client tells a full load
            # from this, and `wait_for_navigation` reads `newDocument.request`
            # to answer with a Response. There is no document here, so there
            # is nothing to announce - the same shape upstream's
            # `_onSameDocumentNavigation` sends.
            child.url = url or ""
            child.emit("navigated", {"url": child.url, "name": child.name})
        elif what == "commit":
            # ⛔ FROM HERE, LIKE `sameDocument`, AND FOR THE SAME REASON. Sent
            # from `_on_juggler_event`, this page's own listener, it ran after
            # the lifecycle had woken the wait the commit ended, and raced its
            # answer: on a 157 engine `page.click("#next")` - which waits for
            # the commit of the navigation it planned - returned with
            # `page.url` still on the page it had left (2026-10-27). Not while
            # the page is closed: `_deliver` would not have delivered it.
            if self._announced_closed:
                return
            self._forget_said_before_announcement(child)
            for state in ("commit", "domcontentloaded", "load", "networkidle"):
                child.emit("loadstate", {"remove": state})
            child.told_commit = self._last_commit(self.lifecycle.frame(frame_id))
            child.url = url or ""
            child.name = name or ""
            child.emit("navigated", {
                "url": child.url,
                "name": child.name,
                "newDocument": self.navigation_document(navigation),
            })
            child.emit("loadstate", {"add": "commit"})
            child.committed_url = child.url

    #: Events held while the page is being built. The birth of a page is a
    #: burst of a few dozen; a page that never finishes building must not
    #: grow this without bound. The ones beyond the cap are lost, and not in
    #: silence: they are counted and said once, with the count, when the
    #: hold ends (`_install_events`).
    HELD_CAP = 512

    def _route_juggler_event(self, method: str, params: Dict,
                             session) -> None:
        if session != self.session:
            return
        if self._held is not None:
            with self._held_lock:
                if self._held is not None:
                    if len(self._held) < self.HELD_CAP:
                        self._held.append((method, params))
                    else:
                        self._held_dropped += 1
                    return
        self._deliver(method, params)

    def _deliver(self, method: str, params: Dict) -> None:
        """Hand one event of this page's session to its handler: the ONE way in,
        for the live events and for the ones held at birth.

        ⛔ UNDER THE CLOSE'S OWN LOCK, AND NOTHING ONCE THE PAGE IS CLOSED. The
        close (`announce_closed`) runs on the caller's thread or on the
        engine's detach, the events on the reader thread, and the two were not
        serialized: the reader could be inside this page's handler, or enter
        it, after the client had been sent `close` and `__dispose__`. A
        `Network.responseReceived` then created a Response under a request the
        client had dropped with its page, and the context's `response` event
        named an object the client never built, so the client threw
        `'dict' object has no attribute '_object'` (3 runs out of 4 of 150
        open-and-close cycles, measured 2026-10-15). Taken here, an event being
        handled finishes before the close is announced, and an event after it
        reaches nothing: for the client the page and everything under it are
        gone.
        """
        with self._close_lock:
            if self._announced_closed:
                return
            self._on_juggler_event(method, params)

    def _detach_listeners(self) -> None:
        """Unsubscribe this page and everything it owns.

        ⛔ ALL THREE, AND THIS IS THE HALF OF THE FIX THAT IS EASY TO FORGET.
        A page registers three subscribers - its Lifecycle, its InjectedScript
        and itself - and before the registry none of them was ever removed:
        that is how a browser reached 979 subscribers at page 325 and then
        stopped delivering events altogether. Adding a listener without a
        matching removal is the same defect written in a new shape.
        """
        conn = self.conn
        conn.remove_listener(self._route_juggler_event)
        self.lifecycle.detach()
        self.injected.detach()
        self._stop_screencast()

    def _stop_screencast(self) -> None:
        """Stop the screencast of this page, if one runs.

        A screencast owns a capture thread in the browser, reading a window
        that is about to go. The engine stops it when the page is disposed
        too; asking first means a page closed from here never leaves a
        frame in flight with nobody to acknowledge it. `op_close` calls it
        before `Page.close`, and `_detach_listeners` for every other way a
        page ends.
        """
        with self._screencast_lock:
            running = self._screencast_id
            self._screencast_id = None
            self._screencast_early = None
        if running:
            self.conn.post("Page.stopScreencast", {}, session=self.session)

    def _on_screencast_frame(self, params: Dict) -> None:
        """One `Page.screencastFrame`: up to the client, and acknowledged.

        ⛔ ON THE READER THREAD, and both halves have to respect that.
        The frame goes up to the client as the event `Screencast`
        listens for - base64 stays base64, the client decodes - under
        the names the vendored client reads (`viewportWidth`, not the
        engine's `deviceWidth`). The ack goes back with `post`: a `send`
        here would wait for a reply only this thread can deliver.

        ⛔ A FRAME THAT ARRIVES BEFORE `op_screencast_start` KNOWS THE ID IS
        HELD, NOT DROPPED. The engine keeps one frame in flight until it is
        acknowledged (`kMaxFramesInFlight` is 1, and its heartbeat only
        repeats a frame when none is in flight), so a frame this thread drops
        without an ack is the last frame of the stream: no error, no more
        frames, `start()` having returned. And it was not a theory: the reader
        wakes the caller on the start's reply and goes straight on to the next
        message, so a frame behind the reply is handled before the caller has
        stored the id - 84 of 200 start cycles stalled that way in
        `tests/test_screencast_ack_race.py` with the frame right behind the
        reply. The newest such frame is kept (a second cannot exist: the
        first is unacknowledged) and `op_screencast_start` hands it on once
        the id is in.
        """
        with self._screencast_lock:
            screencast_id = self._screencast_id
            if not screencast_id:
                if self._screencast_starting:
                    self._screencast_early = params
                return
        self._hand_up_screencast_frame(screencast_id, params)

    def _hand_up_screencast_frame(self, screencast_id: str, params: Dict) -> None:
        # The id is the one the frame was accepted under, read once: a stop
        # between the check and the ack must not turn the ack into one for
        # "None".
        self.emit("screencastFrame", {
            "data": params.get("data") or "",
            "timestamp": params.get("timestamp") or 0,
            "viewportWidth": params.get("deviceWidth") or 0,
            "viewportHeight": params.get("deviceHeight") or 0,
        })
        self.conn.post("Page.screencastFrameAck",
                       {"screencastId": screencast_id},
                       session=self.session)

    def _on_juggler_event(self, method: str, params: Dict) -> None:
        if method == "Page.screencastFrame":
            self._on_screencast_frame(params)
        elif method == "Runtime.console":
            # ⛔ THE LOG FILLS HERE, not inside `console_messages()`. A log
            # filled on request can only ever hold what arrived AFTER the
            # request, which is nothing: `page.console_messages()` would always
            # answer an empty list and look like a page that prints nothing.
            # ⛔ ONE DICT, TWO CONSUMERS, and it used to be two identical
            # literals. The log and the live listener have to agree by
            # CONSTRUCTION: with two copies, populating `args` for real in one
            # of them - the obvious next change to this line - silently makes
            # `page.console_messages()` disagree with `page.on("console")`,
            # and nothing would fail. Sharing the object is safe because
            # `_remember` only appends and the client-side transform
            # (`_replace_guids_with_channels`) builds a new dict rather than
            # mutating this one.
            entry = {
                "page": self.channel,
                "type": params.get("type") or "log",
                "text": _console_text(params.get("args") or []),
                "args": [],
                "location": _location(params.get("location")),
            }
            self._remember(self._console_log, entry)
            self.context.emit("console", entry)
        elif method == "Page.uncaughtError":
            # Same single-dict rule as the console branch above.
            failure = {
                "page": self.channel,
                "error": {"error": {
                    "name": "Error",
                    "message": params.get("message") or "",
                    "stack": params.get("stack") or "",
                }},
                "location": _location(params.get("location")),
            }
            self._remember(self._error_log, failure)
            self.context.emit("pageError", failure)
        elif method == "Page.dialogOpened":
            # Clocked at the event, on the reader thread, so the answer's pause
            # counts from when the dialog opened, not from when a handler
            # got round to it.
            self._dialogs_seen += 1
            self._dialogs_open[params["dialogId"]] = (
                time.monotonic(), self._dialogs_seen,
                params.get("message") or "")
            # ⛔ THE OBJECT IS ANNOUNCED BEFORE THE EVENT THAT CARRIES IT:
            # `__create__` happens in the constructor, `dialog` after it, from
            # this one thread.
            dialog = DialogDispatcher(self.server, self, params["dialogId"],
                                      params.get("type") or "alert",
                                      params.get("message") or "",
                                      params.get("defaultValue") or "")
            self.context.emit("dialog", {"dialog": dialog.channel})
        elif method == "Page.fileChooserOpened":
            # ⛔ OFF THIS THREAD, and it is a deadlock rather than a slowdown.
            # `_on_juggler_event` runs INSIDE the connection's read loop, and
            # everything this event needs - adopting the node into the utility
            # world, then asking the element whether it takes several files -
            # is a command whose answer only that same read loop can deliver.
            # Doing it here would block the reader waiting for a message the
            # reader is the one who has to receive.
            # ⛔ AND NOT STARTED HERE EITHER: `Thread.start` waits for the new thread to run, and this is the reader.
            # The browser's thread starter does it (`ThreadStarter`).
            self.context.browser.thread_starter.start(
                target=self._announce_file_chooser, args=(params,))
        elif method == "Page.bindingCalled":
            self._on_binding_called(params)
        elif method == "Page.crashed":
            self.emit("crash")
        # ⛔ `Page.frameAttached` / `Page.frameDetached` ARE NOT READ HERE: the
        # client hears a frame from `_on_lifecycle`, which the lifecycle calls
        # when a frame is really born or really gone. A child frame still has
        # to be announced, or `page.frames` holds only the main one and every
        # iframe locator finds nothing (the judge caught that once: seven
        # frame tests passed through the Node driver and failed through us).
        elif method == "Page.eventFired":
            state = {"load": "load",
                     "DOMContentLoaded": "domcontentloaded"}.get(
                         params.get("name") or "")
            if state:
                # ⛔ EVERY frame, not only the main one: a child that never
                # reaches `load` leaves a wait on it hanging forever.
                self.frame_for(params["frameId"]).emit(
                    "loadstate", {"add": state})
        elif (method.startswith("Network.")
              and self.lifecycle.favicons.is_favicon(params.get("requestId"))):
            # The browser's own favicon request, as Playwright treats it
            # (`invisible_core.juggler.favicon`): no event reaches the client
            # and no route handler sees it. Held by a route, it goes on to the
            # network instead of being aborted, as from any Firefox.
            # ⛔ ASKED, NOT KEPT: the lifecycle read this event first and holds
            # the session's one memory of it, so this page and the lifecycle
            # cannot disagree about a request, a redirect or a replay.
            if method == "Network.requestWillBeSent" and params.get("isIntercepted"):
                self._let_through(params.get("requestId"))
        elif (method == "Network.requestWillBeSent" and params.get("method") == "OPTIONS"
              and not params.get("isIntercepted")):
            # ⛔ AS PLAYWRIGHT'S OWN SERVER (ffNetworkManager `_onRequestWillBeSent`: `if (event.method === "OPTIONS" &&
            # !event.isIntercepted) return;`): an OPTIONS request that no route holds is a CORS preflight, which the browser
            # makes for the page and the page cannot see; a client never hears of it. Reported here, a page with a
            # preflighted fetch showed one request more than on stock Firefox (10 per page on cnbc.com, 18 on scmp.com),
            # in `page.on("request")`, in `route`, in a request counter. Its response and its end find no request and are
            # dropped with it.
            pass
        elif method == "Network.requestWillBeSent":
            request = RequestDispatcher(self.server, self, params)
            self._requests[params.get("requestId")] = request
            self._remember(self._request_log, request)
            if request.navigation_id:
                self._remember_navigation(request)
            self.context.emit("request", {"request": request.channel,
                                          "page": self.channel})
            if params.get("isIntercepted"):
                self._offer_route(request)
        elif method == "Network.responseReceived":
            request = self._requests.get(params.get("requestId"))
            # A request the registry already collected (`GC_LIMITS`) is not named again.
            if request is not None and not request.disposed:
                response = ResponseDispatcher(self.server, request, params)
                request.response = response
                self.context.emit("response", {"response": response.channel,
                                               "page": self.channel})
        elif method == "Network.requestFinished":
            request = self._requests.pop(params.get("requestId"), None)
            if request is not None and not request.disposed:
                if request.response is not None:
                    request.response.protocol_version = (
                        params.get("protocolVersion") or "")
                self.context.emit("requestFinished", {
                    "request": request.channel,
                    "response": request.response.channel
                               if request.response else None,
                    "responseEndTiming": params.get("responseEndTime") or 0,
                    "page": self.channel,
                })
        elif method == "Network.requestFailed":
            request = self._requests.pop(params.get("requestId"), None)
            if request is not None and not request.disposed:
                request.failure = params.get("errorCode") or "failed"
                self.context.emit("requestFailed", {
                    "request": request.channel,
                    # ⛔ NOT OPTIONAL. `_browser_context.py` reads it with
                    # `params["responseEndTiming"]`, square brackets, so its
                    # absence is a `KeyError` INSIDE the client's event
                    # handler - and that handler runs on the read loop, so the
                    # error surfaces attached to whatever command happened to
                    # be in flight. It was measured as
                    # `Browser.close: 'responseEndTiming'`, which names a
                    # command that has nothing to do with it. The sibling
                    # event `requestFinished` already carried it; this one was
                    # missed, and only a flow with a FAILING request reaches
                    # it, which is why five files of transport judging never
                    # did.
                    "responseEndTiming": params.get("responseEndTime") or 0,
                    "failureText": params.get("errorCode") or "failed",
                    "page": self.channel,
                })
        # `Page.navigationCommitted` and `Page.sameDocumentNavigation` are not
        # handled here: the lifecycle announces them (`_on_lifecycle`), so the
        # `navigated` they cause goes up BEFORE a wait they end answers.

    #: How many entries are kept. ⛔ A CAP, not a history: a page printing in
    #: a loop would exhaust the memory of the process DRIVING it, and a driver
    #: that dies because the page printed too much is a failure nobody will
    #: look for in the page.
    LOG_LIMIT = 500

    @staticmethod
    def _remember(log: list, entry: Dict) -> None:
        log.append(entry)
        if len(log) > PageDispatcher.LOG_LIMIT:
            del log[0]

    def _remember_navigation(self, request: "RequestDispatcher") -> None:
        """Index a document request by the navigation it belongs to.

        ⛔ THE KEY IS RE-INSERTED, not merely overwritten, so that a redirect
        chain keeps ONE entry and keeps it at the young end of the dict. A
        plain assignment would leave the entry at the position of the first
        hop, and the eviction below - which drops the oldest key - would then
        be able to throw away a navigation that is still in progress.
        """
        index = self._navigation_requests
        index.pop(request.navigation_id, None)
        index[request.navigation_id] = request
        while len(index) > PageDispatcher.LOG_LIMIT:
            del index[next(iter(index))]

    def navigation_document(self, navigation_id: Optional[str]) -> Dict:
        """The request field is optional, not nullable in Playwright's protocol."""
        request = self._navigation_requests.get(navigation_id)
        return {"request": request.channel} if request is not None else {}

    def navigation_response(self, navigation_id: Optional[str]) -> Any:
        """The Response CHANNEL for a finished navigation, or None.

        ⛔ None IS A REAL ANSWER, and Playwright gives it in exactly the cases
        that reach here with nothing to return: a same-document navigation or
        an anchor (no navigationId at all, so `goto` never even started a
        document load), and a navigation whose document request failed or was
        served without a response. Answering with an empty object instead
        would turn "there is no response" into "here is a response with no
        status", which is the shape of lie rule 12 is about.

        The three cases collapse into ONE lookup on purpose: a `None` id, an
        id nothing was indexed under, and an indexed request that has no
        response yet all mean the same thing here. An explicit guard on the
        id was written first and removed - it could not change the answer,
        since `get(None)` misses like any other miss, so it was a second
        place deciding a question this line already decides.
        """
        request = self._navigation_requests.get(navigation_id)
        if request is None or request.response is None:
            return None
        return request.response.channel

    def _announce_file_chooser(self, params: Dict) -> None:
        """Build the handle the client expects and emit `fileChooser`.

        ⛔ `isMultiple` IS NOT IN THE ENGINE EVENT. Juggler sends the element
        and the context it lives in, nothing else, while the client's
        `FileChooser` is constructed with it - so it has to be ASKED of the
        element. Defaulting it to false would be a value invented here to fill
        a field, which is the shape of thing that is right until the first
        `<input multiple>`.
        """
        def dropped(why: str) -> None:
            # ⛔ A CHOOSER THAT CANNOT BE ANNOUNCED LEAVES A TRACE, whatever the reason. The client waits for an event nobody will send and ends on
            # its own timeout, saying nothing of why; `handler_errors` is where this repository keeps a dropped event (the adoption of a
            # target does the same), and the four exits below were bare `return`s: the only ones of this function that left nothing.
            conn = self.conn
            if len(conn.handler_errors) < 32:
                conn.handler_errors.append("fileChooser: %s" % why)

        try:
            element = params.get("element") or {}
            object_id = element.get("objectId")
            context_id = params.get("executionContextId")
            if not object_id or not context_id:
                dropped("the engine's event names no %s: %r" % (
                    "element" if not object_id else "execution context", params))
                return
            frame_id = self.injected.frame_of_context(context_id)
            if not frame_id:
                # ⛔ Not a guess at the main frame: an element adopted into
                # the wrong frame's world answers about a different document.
                # Saying nothing loses the event; saying the wrong thing loses
                # the trust in every event.
                dropped("execution context %s belongs to no frame this page knows" % context_id)
                return
            adopted = self.injected.adopt(frame_id, object_id)
            if not adopted:
                dropped("the input %s could not be adopted into frame %s" % (object_id, frame_id))
                return
            frame = self.frame_for(frame_id)
            handle = ElementHandleDispatcher(self.server, frame, adopted,
                                             "JSHandle@node")
            multiple = bool(self.injected.call(
                frame_id, "(injected, el) => !!el.multiple",
                {"objectId": adopted}))
            self.emit("fileChooser", {"element": handle.channel,
                                      "isMultiple": multiple})
        except Exception as failure:
            dropped(str(failure))

    def frame_for(self, frame_id: str) -> "FrameDispatcher":
        """The dispatcher for a frame of this page, made on first sight.

        ⛔ ONE DISPATCHER PER FRAME ID, AND THE REGISTRY IS WHY. Building a
        new one each time would announce a second `__create__` for the same
        frame, and the client would hold two ChannelOwners that disagree about
        the load states - the second one starting empty while the first is the
        one events are delivered to.
        """
        if frame_id == self.frame.frame_id:
            return self.frame
        # ⛔ CHECK AND CREATE IN ONE STEP. The reader thread (a held `eventFired` of a child, a frame the lifecycle announces) and the
        # adoption thread (the reconciliation of the hand-over) both come here for a frame that is new: without the lock each saw
        # no dispatcher and made one, two `__create__` for one frame, and the load states went to one of them. Recursive: the parent
        # is made by the same call.
        with self._frames_lock:
            existing = self._frames.get(frame_id)
            if existing is not None and not existing.disposed:
                return existing
            frame = self.lifecycle.frame(frame_id)
            parent_id = getattr(frame, "parent", None)
            made = FrameDispatcher(
                self.server, self, frame_id,
                url=getattr(frame, "url", "") or "",
                parent_frame=self.frame_for(parent_id) if parent_id else None,
                load_states=sorted(getattr(frame, "states", []) or []) or ["commit"],
                told_commit=self._last_commit(frame))
            self._frames[frame_id] = made
            return made

    def op_set_interception(self, params: Dict) -> Any:
        """`page.route()`: hold this page's requests until a handler answers.

        It was missing, and the dispatcher refused it as a gap. Juggler's
        `Network.setRequestInterception` is per page and, like the context's,
        a boolean: the client filters by url and continues what it does not
        want.
        """
        wanted = bool(params.get("patterns"))
        if wanted:
            self.browser.require_interception("page.route()")
        self.send("Network.setRequestInterception", {"enabled": wanted})
        self.intercepting = wanted
        return None

    def _offer_route(self, request: "RequestDispatcher") -> None:
        """Hand a held request to whoever asked to hold it.

        ⛔ THE PAGE'S CHANNEL WHEN THE PAGE ASKED, the context's otherwise. The
        client's `Page._on_route` runs the page's handlers and then falls
        through to the context's, so a request emitted on the page reaches
        both; one emitted on the context never reaches a `page.route()`.

        ⛔ AND A HELD REQUEST NOBODY CLAIMS IS RELEASED HERE. Interception can
        be switched off while a request is already held; emitting nothing
        would leave it held for ever and hang the page silently.
        """
        if self.intercepting:
            owner = self
        elif self.context.intercepting:
            owner = self.context
        else:
            self._let_through(request.request_id)
            return
        route = RouteDispatcher(self.server, request)
        owner.emit("route", {"route": route.channel, "page": self.channel})

    def _let_through(self, request_id: str) -> None:
        """Release a held request to the network, unchanged.

        Two requests come here: one held while the context's interception was
        switched off (turning the CONTEXT's off releases nothing), and the
        favicon, which no handler may see.

        ⛔ POSTED, NOT SENT. This runs inside the handler of the request's own
        event, on the reader thread, and `send` waits for a reply only that
        thread can read: a deadlock (`Connection.post`). Measured 2026-10-17
        the moment the favicon came here: the page's next `evaluate` waited
        30 s for an answer behind it. The context branch had the same `send`
        from the same thread, unnoticed only because that path is rare. An
        error reply is dropped with the rest, which is what this wants: the
        engine may have released the request already (turning the PAGE's
        interception off resumes every request it holds) and say "Cannot find
        request".
        """
        self.conn.post("Network.resumeInterceptedRequest",
                       {"requestId": request_id}, session=self.session)

    def send(self, command: str, params: Dict,
             timeout: Optional[float] = None) -> Any:
        """A Juggler command on THIS page's session.

        ⛔ The session is not optional and it is not a detail: without it the
        command lands on whichever page the browser feels like, and with two
        pages open the events of one are indistinguishable from the other.

        ⛔ `timeout` IS THE CALLER'S, or none. Until 0.34.0 every command here
        had 30 s of its own, which is shorter than a `screenshot(timeout=)`
        the caller lengthened and is a bound Playwright does not have at all
        on the rest (viewport, media, bring_to_front, screencast, dialogs).
        Without one the reply still ends: the engine answers, or the pipe
        closes and the connection raises TargetClosedError at once.
        """
        return self.conn.send(command, params, session=self.session,
                              timeout=timeout)

    def answer_dialog(self, command: str, params: Dict) -> Any:
        """The pause, then the answer. ⛔ THE ANSWER ALWAYS GOES OUT: a dialog
        left open blocks the page's script for good (every evaluate on it
        times out), so whatever goes wrong in planning the pause is a warning,
        never a reason not to send. 0.46.0's first CI run found exactly that:
        the seed was read from the transport instead of the browser, the
        AttributeError swallowed the answer, three e2e tests hung for 30 s."""
        opened = self._dialogs_open.pop(params.get("dialogId"), None)
        if opened is not None:
            try:
                opened_at, ordinal, message = opened
                planned = dialogs.plan_answer_ms(self.browser.session_seed,
                                                 self.number, ordinal, message)
                wait = dialogs.remaining_ms(planned, opened_at, time.monotonic())
            except Exception as exc:  # noqa: BLE001 - the answer must go out
                warnings.warn("dialog pause not planned (%s): answering at once" % exc,
                              RuntimeWarning, stacklevel=2)
                wait = 0.0
            if wait > 0:
                time.sleep(wait / 1000.0)
        return self.send(command, params)

    # ── history ─────────────────────────────────────────────────────────────
    def _history(self, command: str, params: Dict) -> Any:
        """⛔ goBack / goForward / reload are sent to the PAGE, not the Frame.

        The first draft put them on the Frame because everything else that
        navigates lives there, and it was wrong: `_page.py` sends them on the
        page channel. Guessing which object owns an operation is exactly what
        the recorded trace exists to stop.
        """
        frame_id = self.frame.frame_id
        # ⛔ THE MARK IS TAKEN FIRST. History gives back no navigationId, so
        # the only thing to anchor the wait on is that the frame has moved -
        # and reading it after the command would sometimes read the new one.
        # The mark holds the same-document count too: going to a hash or
        # `pushState` entry starts no navigation, and until 0.35.2 `go_back`
        # to one waited out its timeout and raised where Playwright answers
        # null at once ([B290]).
        since = self.lifecycle.mark(frame_id)
        result = self.send(command, {"frameId": frame_id}
                           if command != "Page.reload" else {}) or {}
        if command != "Page.reload" and not result.get("success"):
            # ⛔ NULL, not an error: `go_back` at the start of history is a
            # normal answer in Playwright, and raising would turn an ordinary
            # "there is nothing behind" into a failed script.
            return {"response": None}
        # ⛔ THE ANCHOR IS THE ANSWER. History gives back no navigationId, so
        # the wait is what discovers which navigation this was - and it is the
        # only thing that can, since reading the frame afterwards would race a
        # navigation the page started on its own. Returning it is what lets
        # `reload` answer with a Response like `goto` does: the same [B200],
        # which would otherwise be reopened here in a month.
        navigation = self.lifecycle.wait_for_new_navigation(
            frame_id, since, params.get("waitUntil") or "load",
            timeout=_caller_timeout(params))
        return {"response": self.navigation_response(navigation)}

    def op_go_back(self, params: Dict) -> Any:
        return self._history("Page.goBack", params)

    def op_go_forward(self, params: Dict) -> Any:
        return self._history("Page.goForward", params)

    def op_reload(self, params: Dict) -> Any:
        return self._history("Page.reload", params)

    # ── pointer and keyboard ──────────────────────────────────────────
    def op_mouse_move(self, params: Dict) -> Any:
        # ⛔ AN EXPLICIT MOVE IS THE CALLER'S: it is walked only when the
        # in-process client says so (`humanise`, see `_cursor._wrap_mouse_move`),
        # which is how it has always moved its own pointer. A client that does
        # not say so - a Go, Node or stock Python Playwright - gets exactly the
        # point it named, and the server adds nothing to it.
        steps = params.get("steps") or 1
        if params.get("humanise") is True and steps <= 1 and self.pointer:
            self.pointer.move(params["x"], params["y"])
        self.actions.move(params["x"], params["y"], steps=steps)
        return None

    def op_mouse_down(self, params: Dict) -> Any:
        self.actions.mouse_down(button=_button(params.get("button")),
                                clicks=params.get("clickCount") or 1)
        return None

    def op_mouse_up(self, params: Dict) -> Any:
        self.actions.mouse_up(button=_button(params.get("button")),
                              clicks=params.get("clickCount") or 1)
        return None

    def op_mouse_click(self, params: Dict) -> Any:
        # The stroke to the point, then the click: the walk is the hand's
        # (`Pointer.click_at`), as `Mouse._click` used to make it on the client.
        def click() -> Any:
            return self.actions.click_at(
                params["x"], params["y"],
                button=_button(params.get("button")),
                clicks=params.get("clickCount") or 1)

        if self.pointer is None:
            click()
        else:
            self.pointer.click_at(params["x"], params["y"], click)
        return None

    def op_mouse_wheel(self, params: Dict) -> Any:
        if self.pointer is not None and self.pointer.wheel(
                params["deltaX"], params["deltaY"]):
            return None
        self.actions.wheel(params["deltaX"], params["deltaY"])
        return None

    def op_key_down(self, params: Dict) -> Any:
        self.keyboard.down(params["key"])
        return None

    def op_key_up(self, params: Dict) -> Any:
        self.keyboard.up(params["key"])
        return None

    def op_key_press(self, params: Dict) -> Any:
        # ⛔ `delay` IS the dwell here, not a gap: Playwright documents it as
        # the wait between keydown and keyup. It used to be dropped, which is
        # why a press had no duration at all.
        self.keyboard.press(params["key"], dwell_ms=_key_delay(params))
        return None

    def op_key_type(self, params: Dict) -> Any:
        # ⛔ And here it IS a gap, and it was dropped too. Passing it now makes
        # it an override of the session's rhythm rather than the only thing
        # standing between the caller and pipe speed.
        self.keyboard.type(params["text"],
                           delay_ms=_key_delay(params) or 0.0)
        return None

    def op_key_insert(self, params: Dict) -> Any:
        self.keyboard.insert_text(params["text"])
        return None

    # ── viewport, media, capture ────────────────────────────────────────────
    @staticmethod
    def _is_unpinned(context: "BrowserContextDispatcher", opener: Optional["PageDispatcher"]) -> bool:
        """Whether the engine did not pin this page: any page of a context made with `no_viewport=True`, or a popup whose context viewport is only the
        declared default."""
        return _context_has_no_viewport(context.options) or (opener is not None and _viewport_is_declared(context.options.get("viewport")))

    def told_viewport(self) -> Optional[Dict[str, int]]:
        """The viewport the client is told (`page.viewport_size`): none for a popup the engine did not pin."""
        return None if self.viewport_unpinned else self.viewport_size

    def planning_viewport(self) -> Dict[str, int]:
        """The size the hand plans inside and the bounds checks use, at the time of use: the window's own for a popup the engine did not
        pin (the last one read when the window cannot be read now), else the viewport the client was told."""
        if not self.viewport_unpinned:
            return self.viewport_size
        size = self._window_size()
        if size is not None:
            self._last_window_size = size
        return self._last_window_size or self.viewport_size

    def _window_size(self) -> Optional[Dict[str, int]]:
        """The content size of this page's window, as the page reads it (`innerWidth`, `innerHeight`), or None when it cannot be read."""
        try:
            box = self.injected.evaluate(
                self.main_frame_id,
                "({width: window.innerWidth, height: window.innerHeight})")
        except Exception:
            return None
        if (isinstance(box, dict) and isinstance(box.get("width"), (int, float))
                and isinstance(box.get("height"), (int, float))
                and box["width"] > 0 and box["height"] > 0):
            return {"width": int(box["width"]), "height": int(box["height"])}
        return None

    def op_set_viewport_size(self, params: Dict) -> Any:
        self.send("Page.setViewportSize", only_set(
            {"viewportSize": params.get("viewportSize")}))
        if params.get("viewportSize"):
            self.viewport_size = params["viewportSize"]
            self.viewport_unpinned = False          # a size the client set pins the page
        return None

    def op_emulate_media(self, params: Dict) -> Any:
        """⛔ ONLY WHAT WAS ASKED FOR TRAVELS. Our fork turned four hardwired
        values into "no-override" precisely because a BrowsingContext override
        SHORT-CIRCUITS the pref: Gecko reads the override first and only
        consults LookAndFeel when it is None, so an override nobody requested
        turns every declaration invisible_core makes into dead code without
        raising anything.
        """
        out: Dict[str, Any] = {}
        reset = False
        for ours, theirs in (("colorScheme", "colorScheme"),
                             ("reducedMotion", "reducedMotion"),
                             ("forcedColors", "forcedColors"),
                             ("contrast", "contrast"),
                             ("media", "type")):
            value = params.get(ours)
            if value is None:
                continue
            # ⛔ "no-override" IS THE CALLER TAKING A FEATURE BACK, NOT A VALUE.
            # Playwright's `emulateMedia({colorScheme: null})` arrives so, and
            # the engine's enum has no such member: it refuses it by name. What
            # it means is "nothing imposed", which for the engine is the field
            # left out (the call replaces the page's whole emulation) or, for
            # the medium, the empty type. The scheme then goes back to what the
            # persona declared, never to the host.
            if value == NO_OVERRIDE:
                reset = True
                if ours == "media":
                    out[theirs] = ""
                continue
            out[theirs] = value
        if not out and not reset:
            return None
        self.send("Page.setEmulatedMedia", out)
        return None

    def op_screenshot(self, params: Dict) -> Any:
        """⛔ The engine answers base64 and the client wants base64: it does
        NOT want bytes. Decoding here would send a str() of a bytes object."""
        # ⛔ `clip` IS MANDATORY, whatever it looks like. The declaration
        # does not wrap it in `Optional`, so leaving it out is rejected exactly
        # like sending it as null: `Object "<root>.clip" is undefined, but has
        # some scheme`. Reading the type declaration is what settled this -
        # both of the obvious readings of the error are wrong.
        #
        # ⛔ AND THE CLIP IS IN DOCUMENT COORDINATES, WHICH IS WHY THIS USED TO
        # PHOTOGRAPH THE WRONG THING. It was built as
        # `{x: 0, y: 0, width: innerWidth, height: innerHeight}`, which is not
        # the viewport - it is the top-left corner of the DOCUMENT, at viewport
        # size. Two promises broke on that one line, both silently:
        #
        #   * scrolling did nothing. `scrollTo(0, 3000)` then `screenshot()`
        #     returned the top of the page, and the caller has no way to see
        #     that: the image is a valid screenshot of somewhere else. For an
        #     agent that scrolls and looks, every look answered the same thing.
        #   * `full_page=True` was never read here at all, so it returned the
        #     viewport-sized top corner too. Measured on a 4000px document:
        #     800x600 where 800x4000 was asked for.
        #
        # Both are the same defect - the clip was computed from nothing - so
        # both are fixed by computing it from the page: where the viewport
        # actually is, or how big the document actually is.
        #
        # A clip the CALLER supplied is passed through untouched. Playwright
        # documents it in page coordinates, which is what the engine wants, so
        # there is nothing to translate.
        # ⛔ THE REFUSALS ARE `_refuse_unserved_screenshot_parameters`, THE FIRST THING HERE AND THE FIRST THING IN THE ELEMENT'S SCREENSHOT.
        # It is idempotent, so the element's call, which hands its rectangle and the caller's parameters to this one, passes it twice
        # and the second pass is the same answer.
        _refuse_unserved_screenshot_parameters(params)
        clip = params.get("clip")
        if not clip:
            box = self.injected.evaluate(
                self.frame.frame_id,
                "({x: window.scrollX, y: window.scrollY,"
                " width: window.innerWidth, height: window.innerHeight,"
                " fullWidth: Math.max(document.documentElement.scrollWidth,"
                "                     document.body ? document.body.scrollWidth : 0),"
                " fullHeight: Math.max(document.documentElement.scrollHeight,"
                "                      document.body ? document.body.scrollHeight : 0)})")
            # A page that cannot be measured still gets photographed, at the
            # size the caller most likely has. Failing here would turn an
            # unusual page into no screenshot at all.
            box = box or {"x": 0, "y": 0, "width": 1280, "height": 720,
                          "fullWidth": 1280, "fullHeight": 720}
            if params.get("fullPage"):
                clip = {"x": 0, "y": 0,
                        "width": box["fullWidth"], "height": box["fullHeight"]}
            else:
                clip = {"x": box["x"], "y": box["y"],
                        "width": box["width"], "height": box["height"]}
        result = self.send("Page.screenshot", only_set({
            "mimeType": "image/jpeg" if params.get("type") == "jpeg"
                        else "image/png",
            "clip": clip,
            "quality": params.get("quality"),
            # ⛔ THE SCALE IS THE CALLER'S, and it is the engine that applies it: `"css"` is a picture in CSS pixels
            # (1280x720 for a 1280x720 viewport at any ratio), `"device"` and no `scale` a picture in device pixels
            # (1600x900 at 1.25). Stock Playwright's Firefox sends `omitDeviceScaleFactor: scale === "css"`; this sent
            # False for everything and ignored `scale`, so `scale="css"` gave device pixels at any ratio but 1. The
            # element's screenshot ends here too (`ElementHandleDispatcher.op_screenshot` hands its rectangle to this
            # call with the caller's params), so the page, the full page, a clip and an element all agree.
            "omitDeviceScaleFactor": params.get("scale") == "css",
        }), timeout=self.frame._timeout(params)) or {}
        # ⛔ BASE64 IN, BASE64 OUT. The client decodes it; decoding here and
        # handing back bytes puts a str() of a bytes object in the answer.
        return {"binary": result.get("data")}

    # ── page-level odds and ends ────────────────────────────────────────────
    def op_request_gc(self, params: Dict) -> Any:
        """⛔ `Heap.collectGarbage` really does collect, and it is SLOW - it was
        once used as a "bare command" to measure transport latency and reported
        26,8 ms of browser work as if it were ours. It is the right command
        here, and the wrong one to benchmark with. Sent with this page's session
        (`self.send`): Juggler answers it from its PAGE handler, and the browser-level
        connection (`self.conn`) gets 'Handler for does not implement method'."""
        self.send("Heap.collectGarbage", {}, timeout=None)
        return None

    def op_add_script_tag(self, params: Dict) -> Any:
        return self.frame.op_add_script_tag(params)

    def op_add_style_tag(self, params: Dict) -> Any:
        return self.frame.op_add_style_tag(params)

    def op_console_messages(self, params: Dict) -> Any:
        return {"messages": list(self._console_log)}

    def op_page_errors(self, params: Dict) -> Any:
        return {"errors": list(self._error_log)}

    def op_clear_console_messages(self, params: Dict) -> Any:
        self._console_log.clear()
        return None

    def op_clear_page_errors(self, params: Dict) -> Any:
        self._error_log.clear()
        return None

    # ── web storage ───────────────────────────────────────────────
    def _storage(self, params: Dict, code: str, *args) -> Any:
        """localStorage or sessionStorage, in the PAGE's own world.

        ⛔ THE CALLER'S WORLD, and this one is not a style choice: web storage
        is keyed by ORIGIN and the utility world sandbox has an ExpandedPrincipal,
        while the caller's world has the page's principal.
        Reading it from there does not raise - it answers a DIFFERENT store,
        empty, and the caller concludes the site saved nothing.

        ⛔ AND THE KIND IS VALIDATED. `kind` arrives as a string from the
        client; interpolating it into the expression would let anything through
        and produce a JavaScript error the caller cannot read.
        """
        kind = params.get("kind")
        if kind not in ("localStorage", "sessionStorage"):
            raise ProtocolException(
                "unknown storage kind %r: the two are localStorage and "
                "sessionStorage" % kind)
        return self.injected.evaluate_in_caller(
            self.frame.frame_id, code % ((kind,) + args))

    def op_storage_items(self, params: Dict) -> Any:
        items = self._storage(params,
                              "(() => { const s = window.%s; const o = [];"
                              " for (let i = 0; i < s.length; i++) {"
                              "   const k = s.key(i);"
                              "   o.push({name: k, value: s.getItem(k)}); }"
                              " return o; })()")
        return {"items": items or []}

    def op_storage_get(self, params: Dict) -> Any:
        value = self._storage(params, "window.%s.getItem(%s)",
                              _js_string(params["name"]))
        return {"value": value}

    def op_storage_set(self, params: Dict) -> Any:
        self._storage(params, "window.%s.setItem(%s, %s)",
                      _js_string(params["name"]), _js_string(params["value"]))
        return None

    def op_storage_remove(self, params: Dict) -> Any:
        self._storage(params, "window.%s.removeItem(%s)",
                      _js_string(params["name"]))
        return None

    def op_storage_clear(self, params: Dict) -> Any:
        self._storage(params, "window.%s.clear()")
        return None

    def op_add_init_script(self, params: Dict) -> Any:
        """A script the caller wants run before anything on every document.

        ⛔ IT WAS MISSING, AND THE REFUSAL LAYER SAID SO CORRECTLY: the name
        is INSIDE the perimeter, so its absence was a gap and not a decision.
        Nothing in the transport judgement reached it - none of those five
        files calls it - and it turned up the first time a REALNESS gate ran on
        this path, which is the argument for running those on both transports
        rather than on the one they were written against.

        The list itself is owned by `InjectedScript`, because the engine's
        command REPLACES the whole set and the utility world lives in it.
        """
        source = params.get("source") or ""
        self.injected.add_init_script(source)
        handle = DisposableDispatcher(
            self.server, self,
            lambda: self.injected.remove_init_script(source))
        return {"disposable": handle.channel}

    def op_update_subscription(self, params: Dict) -> Any:
        """Turn a client-side event subscription into an engine-side one.

        ⛔ IT WAS A NO-OP, AND FOR MOST EVENTS THAT IS CORRECT: console,
        requests, dialogs and the rest are emitted unconditionally, so the
        client asking to hear them changes nothing here. `fileChooser` is the
        exception, and it is the exception that makes the no-op WRONG rather
        than merely incomplete: Juggler does not report a file picker unless it
        has been told to intercept it, so the subscription is the only thing
        that arms the engine. Without this, `page.expect_file_chooser()` waits
        for an event nobody will ever send and dies on its own timeout, with
        nothing in the log saying why.
        """
        if params.get("event") == "fileChooser":
            self.conn.send(
                "Page.setInterceptFileChooserDialog",
                {"enabled": bool(params.get("enabled"))},
                session=self.session, timeout=None)
        return None

    def op_run_before_unload(self, params: Dict) -> Any:
        """⛔ `close(run_before_unload=True)` means: let the page show its
        `beforeunload` dialog. Answering it is the CALLER's job through the
        dialog event, so this must not close the page itself - doing that
        would dismiss the very dialog the option exists to raise."""
        self.injected.evaluate_in_caller(self.frame.frame_id, "window.close()")
        return None

    def op_touchscreen_tap(self, params: Dict) -> Any:
        """⛔ It fires whether or not touch is enabled on the context, and that
        is worth knowing: with touch off the event goes out and the page has no
        `ontouchstart` to listen with, so the call SUCCEEDS and does nothing.
        Touch is turned on at context creation with `hasTouch`."""
        self.send("Page.dispatchTapEvent",
                  {"x": params["x"], "y": params["y"],
                   "modifiers": self.keyboard.modifier_mask()})
        return None

    def op_requests(self, params: Dict) -> Any:
        return {"requests": [r.channel for r in self._request_log]}

    # ── expose_binding / expose_function ────────────────────────────────────
    def op_expose_binding(self, params: Dict) -> Any:
        """`page.expose_binding` / `page.expose_function`: the function `name` on this page, in the page's own world
        (a site can see it, which is what the caller asked for, and nothing else: see `_bindings`). The engine installs it
        in every document of the page, present and future, in every process the frames live in."""
        name = params["name"]
        native = self.context.binding_native(name)
        self.context.require_binding_engine()
        self._exposed[name] = native
        self.send("Page.addBinding", {"name": native, "script": _bindings.install_script(native, name)})

        def undo() -> None:
            self._exposed.pop(name, None)
            self.send("Page.addBinding", {"name": native, "script": _bindings.remove_script(native, name)})
        handle = DisposableDispatcher(self.server, self, undo)
        return {"disposable": handle.channel}

    def _on_binding_called(self, params: Dict) -> None:
        """The page called an exposed function. Announced to the client from a worker, in order, and not here.

        OFF THE READER THREAD, because the announcement may need an answer from the engine (the address of the document
        that called, see `_announce_binding`), which only the reader can deliver. In order, because two calls made one
        after the other are announced one after the other: one worker per page, started by the first call and gone after
        thirty idle seconds."""
        payload = params.get("payload")
        if isinstance(payload, dict) and payload.get("bindingEnd"):
            # The page-side end of a binding, handed over by its script once, before any call: kept for the answers.
            self._binding_ends[(params.get("executionContextId"), params.get("name"))] = payload["bindingEnd"]
            return
        call = _bindings.read_call(payload)
        if call is None:
            return
        self._binding_jobs.put((params.get("executionContextId"), call))
        with self._binding_lock:
            if self._binding_running:
                return
            self._binding_running = True
        # ⛔ NOT `Thread.start` HERE: this is the reader, and the browser's thread starter does it (`ThreadStarter`).
        self.context.browser.thread_starter.start(target=self._binding_loop)

    def _binding_loop(self) -> None:
        while True:
            try:
                context_id, call = self._binding_jobs.get(timeout=30.0)
            except queue.Empty:
                with self._binding_lock:
                    if self._binding_jobs.empty():
                        self._binding_running = False
                        return
                continue
            try:
                self._announce_binding(context_id, *call)
            except Exception:
                pass

    def _announce_binding(self, context_id: str, name: str, seq: int, args: List[Any]) -> None:
        """A BindingCall to the client, or an error to the page when nobody exposed `name` here (left alone the
        page's promise would wait for ever).

        THE FRAME THE CLIENT IS TOLD OF HAS TO HAVE ITS ADDRESS. A script that calls the function in its first lines
        runs before the lifecycle has told the client the document committed, and the call would name a frame whose
        `url` is still the empty one. The address is asked of the document that called, and the call waits (a second
        at most) until the client has been told that same address."""
        injected = self.injected
        native = self._exposed.get(name) or self.context._exposed.get(name)
        if native is None:
            return          # nothing exposed under this name here: the page's promise cannot be answered, and was not offered
        frame = self.frame_for(injected.frame_of_context(context_id) or self.frame.frame_id)
        try:
            href = injected.call_raw(context_id, "() => location.href", [], by_value=True, timeout=5.0).get("value")
        except Exception:
            href = None
        end = time.monotonic() + 1.0
        while href and frame.committed_url != href and time.monotonic() < end:
            time.sleep(0.005)
        binding = BindingCallDispatcher(self.server, self, frame, context_id, native, name, seq, args)
        self.emit("bindingCall", {"binding": binding.channel})

    def op_bring_to_front(self, params: Dict) -> Any:
        self.send("Page.bringToFront", {})
        return None

    #: The bound a screencast frame is scaled to fit when the caller gives no
    #: `size`. The frame is the whole WINDOW, chrome included, so this is not
    #: a viewport size; it is a ceiling that keeps a JPEG of a 1920x1080 window
    #: around 100 KB. Frames are never scaled up.
    SCREENCAST_DEFAULT_SIZE = {"width": 1280, "height": 800}
    SCREENCAST_DEFAULT_QUALITY = 80

    #: Frames per second when the caller does not ask for a rate.
    #:
    #: ⛔ TEN AND NOT TWENTY-FIVE, and the caller can ask for either. Measured
    #: 2026-09-08 on the same page, interleaved arms: asking for 10 delivers
    #: 9.6-9.8 fps and 257 KB/s, asking for 25 delivers 23.8-24.0 and 629 KB/s.
    #: Raising the constant would impose two and a half times the bandwidth on
    #: every consumer to serve the one that is watching, and a batch job that
    #: never looks at a frame would pay it too. So the default stays where it
    #: is and somebody watching a window says so.
    #:
    #: The engine's own default is 25 (`fps || 25` in TargetRegistry.js); this
    #: number is the wrapper's opinion, not the engine's.
    SCREENCAST_FPS = 10

    def op_screencast_start(self, params: Dict) -> Any:
        """`page.screencast.start(on_frame=...)`: live JPEG frames of the
        browser WINDOW.

        ⛔ THE WINDOW, NOT THE PAGE, AND THAT IS THE POINT. `page.screenshot()`
        already gives the content viewport. What it can never give is the
        pointer, which is drawn in the chrome document precisely so that no
        page can see it - and a person watching an agent work wants the
        pointer, the tab strip and the address bar. So every screencast this
        server starts asks the engine for `fullWindow`, our own flag on
        `Page.startScreencast`, and the `viewportWidth`/`viewportHeight` the
        client reads on each frame are the captured window's size in device
        pixels.

        Nothing is injected into the page and no script runs in it: the engine
        captures the window through the operating system, in the parent
        process, and the content process is never told.

        ⛔ `record` (a video file) is REFUSED, not ignored. The engine has no
        encoder - the VP8/WebM half of Playwright's screencast was never
        rebuilt - and the refusal at context creation for `record_video_dir`
        is the same decision one level up.
        """
        with self._screencast_lock:
            if self._screencast_id or self._screencast_starting:
                raise ProtocolException(
                    "a screencast is already running on this page; stop it first")
        if params.get("record"):
            raise ProtocolException(
                "screencast to a video FILE is not available: the engine "
                "streams JPEG frames and has no video encoder. Pass "
                "on_frame= to receive the frames instead of path=")
        if not params.get("sendFrames"):
            raise ProtocolException(
                "screencast.start() was called with neither on_frame= nor "
                "path=, so there is nobody to deliver frames to")
        size = params.get("size") or self.SCREENCAST_DEFAULT_SIZE
        quality = params.get("quality")
        if quality is None:
            quality = self.SCREENCAST_DEFAULT_QUALITY
        # ⛔ THE CALLER'S RATE, WHERE THIS IGNORED IT. The engine takes an `fps`
        # and this passed the constant unconditionally, so `screencast.start()`
        # had no way to ask for more - a live view got ten frames a second
        # whatever it wanted, which is what made the pane feel slow after the
        # client's own pause was fixed. Same shape as `quality` and `size`
        # above: the caller decides, the constant is what happens when nobody
        # does.
        fps = params.get("fps")
        if fps is None:
            fps = self.SCREENCAST_FPS
        # ⛔ FROM HERE UNTIL THE ID IS STORED A FRAME CAN ARRIVE, and the
        # handler needs to know it is a start in progress and not a stopped
        # screencast (`_on_screencast_frame`). Claimed under the lock, so two
        # starts cannot both pass the check above either.
        with self._screencast_lock:
            if self._screencast_id or self._screencast_starting:
                raise ProtocolException(
                    "a screencast is already running on this page; stop it first")
            self._screencast_starting = True
            self._screencast_early = None
        try:
            result = self.send("Page.startScreencast", {
                "width": int(size["width"]),
                "height": int(size["height"]),
                "quality": int(quality),
                "fullWindow": True,
                "fps": int(fps),
            })
            screencast_id = result["screencastId"]
        except BaseException:
            with self._screencast_lock:
                self._screencast_starting = False
                self._screencast_early = None
            raise
        with self._screencast_lock:
            self._screencast_id = screencast_id
            self._screencast_starting = False
            early, self._screencast_early = self._screencast_early, None
        if early is not None:
            self._hand_up_screencast_frame(screencast_id, early)
        # The client's `start()` reads an optional `artifact` from the reply
        # for the video-file case, which does not exist here.
        return {}

    def op_screencast_stop(self, params: Dict) -> Any:
        with self._screencast_lock:
            running = self._screencast_id
            self._screencast_id = None
            self._screencast_early = None
        if not running:
            return None
        self.send("Page.stopScreencast", {})
        return None

    def op_noop(self, params: Dict) -> Any:
        return None

    def op_close(self, params: Dict) -> Any:
        """Close THIS page, and only this page.

        ⛔ `Page.close`, NOT `Browser.removeBrowserContext`. Removing the
        context is right for a page created by `browser.new_page()`, where the
        client made an implicit context that exists only for it - and wrong for
        every other page: a caller who opens three pages in one context and
        closes one would lose all three, plus its cookies and its storage. The
        earlier version did the second thing always, and it looked correct
        because the tests open one page per context.
        """
        self._stop_screencast()
        try:
            self.conn.send(
                "Page.close", {"runBeforeUnload": False},
                session=self.session, timeout=None)
        except Exception:
            # The target or the connection is already gone: nothing is left to wait for.
            self.announce_closed()
            return None
        # ⛔ THE CLOSE ENDS WHEN THE ENGINE DETACHES THE TARGET, not when it answers. The engine answers `Page.close` first and closes
        # the tab in a later task: the requests a route still holds fail (`Network.requestFailed`) and the target detaches
        # (`Browser.detachedFromTarget`) after the reply. The page is announced closed by that detach, on the reader thread in wire
        # order (`BrowserDispatcher._handle_detach`), so what the engine sent before it reaches the page's handlers and `close` and
        # `__dispose__` go to the client before the reply to the client's `close`, as the driver's `close()` does (it awaits the page's
        # `closedPromise`, resolved by the detach).
        #
        # ⛔ NO LOCK IS HELD HERE and no time is waited: the detach is handled on the reader thread, which takes the page's `_close_lock`
        # and the browser's lock, and this thread is never the reader (a command is served by a worker). Three things end the wait: the
        # page announced closed (the detach, its context closing, a failed adoption), the detach of its target while the target's adoption
        # record still exists, and the end of the connection (a browser that dies sends no detach): `add_close_listener` calls the
        # function at once when the connection has already ended.
        ended = self._ended.set
        self.conn.add_close_listener(ended)
        try:
            self._ended.wait()
        finally:
            self.conn.remove_close_listener(ended)
        # ⛔ The session, the context's list and the browser's target map are
        # all left inside `announce_closed` (`BrowserDispatcher._page_over`),
        # not here: the engine's detach for this same target ends the page
        # too, and two places doing the bookkeeping is how one of them forgets.
        # It has run already on the normal path; here it only makes sure (a
        # connection that ended, a detach seen by the adoption's record), and
        # when the announcing thread is still inside it this call waits for
        # its lock, so `close` and `__dispose__` are sent before this returns.
        self.announce_closed()
        return None

    def announce_closed(self) -> None:
        """Tell the client this page is closed, ONCE.

        ⛔ Once, because there are four ways in: the caller closes the page,
        the caller closes the CONTEXT, which tells its pages, the engine
        detaches the target (the site called `window.close()`), and a detach
        that arrived while the page was still being adopted. They can overlap
        - `page.close()` is followed by the engine's detach for the same
        target, and by `context.close()` - and they run on different threads,
        hence the lock rather than a bare flag. A second `close`
        is not obviously harmful on today's client, which resolves a future
        that is already resolved; it is a protocol event that never happens
        against the driver, and the whole point of this exercise is that the
        two answer the same.
        """
        with self._close_lock:
            if self._announced_closed:
                return
            self._announced_closed = True
            # `op_close` waits on this; it announces nothing before taking this lock again, so it returns after `close` and `__dispose__`.
            self._ended.set()
            # ⛔ THE UNSUBSCRIBE AND THE REGISTRIES HANG OFF THE SAME ONCE-GUARD
            # AS THE EVENT, on purpose. Every way a page can end funnels
            # through here, so this is the one place that knows a page is over;
            # putting the removal anywhere else would mean two places deciding
            # it, and the one that got missed would leak a subscriber, a target
            # entry or a buffered session per page exactly as before.
            try:
                self.browser._page_over(self)
            except Exception:
                pass
            self._detach_listeners()
            self.emit("close")
            # ⛔ `dispose` (the `__dispose__` message) rides the SAME lock as
            # the guard above, so two threads ending the page together cannot
            # both pass `dispose`'s own check and send `__dispose__` twice.
            self.dispose()
        # ⛔ `close` FIRST, THEN `__dispose__`, which is the order the driver
        # uses and not a preference: the client resolves the close on the
        # event, and an object disposed before it is announced is one the
        # client has already dropped from its registry when the event arrives.
        #
        # ⛔ AND IT IS A REAL MESSAGE, NOT BOOKKEEPING. Without it the server's
        # guid registry grew by one object per page for the life of the browser
        # - measured 9 at page 0 and 508 at page 499 - and the client's did
        # too, because `_connection.py` only drops an object when it is told
        # to. The driver disposes Page, BrowserContext, Browser, ElementHandle
        # and APIRequestContext; the only one we were missing was Page, which
        # is why the protocol comparison that used to exist needed a fifth
        # dimension to see it: the other four compared `__create__`, initializers,
        # events and parentage, and the event comparison skips every method
        # starting with `__`.




# ── context, browser, browser type ──────────────────────────────────────────
def _address(context_id: Optional[str], params: Dict) -> Dict:
    """The context a `Browser.*` command is about, in the form Juggler reads.

    ⛔ `None` IS THE DEFAULT CONTEXT, AND IT IS ADDRESSED BY ABSENCE. Juggler
    keeps every context in a Map keyed by its id and registers the default one
    under `undefined`, so an omitted field resolves to it and a `null` does not:
    `Map.get(null)` finds nothing, and the command fails naming no cause. Every
    command that names a context goes through here, so the rule lives once.
    """
    out = dict(params)
    if context_id is None:
        out.pop("browserContextId", None)
    else:
        out["browserContextId"] = context_id
    return out


class StreamDispatcher(Dispatcher):
    """A file handed to the client in chunks: what `Download.save_as` reads.

    The client asks `read` until it gets an empty answer; each chunk is base64.
    """

    TYPE = "Stream"
    METHODS = {"read": "op_read", "close": "op_close"}

    def __init__(self, server, parent, path: str) -> None:
        self._file = open(path, "rb")
        super().__init__(server, parent, {})

    def op_read(self, params: Dict) -> Any:
        size = int(params.get("size") or 1024 * 1024)
        return {"binary": base64.b64encode(self._file.read(size)).decode("ascii")}

    def op_close(self, params: Dict) -> Any:
        self._file.close()
        return None

    def released(self) -> None:
        """⛔ ALSO WHEN A PARENT'S DISPOSE FORGETS IT (`Dispatcher.dispose`
        does not call `dispose` on a descendant): the file stayed open."""
        try:
            self._file.close()
        except Exception:
            pass


class WritableStreamDispatcher(Dispatcher):
    """One file a remote client copies INTO this machine: what `set_input_files` with a path does over `connect`.

    A stock client on a remote connection cannot hand the server a path (it is a path of ITS disk): `createTempFiles` made one of these per
    file, the client sends the bytes in `write` chunks (base64) and ends with `close`, and the upload then names the stream
    (`_upload_paths`, `streams`). The file is in the call's folder (`BrowserContextDispatcher.op_create_temp_files`), under the name
    the client gave, and `close` sets its mtime to the client's `lastModifiedMs`, which is what the page reads as `File.lastModified`.

    ⛔ CLOSED IS FINAL. A `write` after `close`, or a second `close`, is refused by name: the file is what the page may already be reading, and
    an `open(..., "wb")` again would empty it. The folder is NOT this object's to remove (a stream that the registry lets go of, by its
    bucket's limit, must not take the file from an input that holds it): it closes the handle, and the context removes the folder.
    """

    TYPE = "WritableStream"
    METHODS = {"write": "op_write", "close": "op_close"}

    def __init__(self, server, parent, path: str, last_modified_ms: Any) -> None:
        self.path = path
        self._last_modified_ms = last_modified_ms
        self._io = threading.Lock()
        self._state = "open"
        self._file = open(path, "wb")
        super().__init__(server, parent, {})

    @property
    def closed(self) -> bool:
        return self._state == "closed"

    def op_write(self, params: Dict) -> Any:
        try:
            chunk = base64.b64decode(params.get("binary") or "", validate=True)
        except (ValueError, TypeError) as bad:
            raise ProtocolException("a chunk of a streamed file is base64, and this one is not: %s" % bad)
        with self._io:
            if self._state != "open":
                raise ProtocolException("the stream of %r is closed: a file is written once" % os.path.basename(self.path))
            self._file.write(chunk)
        return None

    def op_close(self, params: Dict) -> Any:
        with self._io:
            if self._state != "open":
                raise ProtocolException("the stream of %r is closed already" % os.path.basename(self.path))
            self._file.close()
            self._state = "closed"
        if self._last_modified_ms is not None:
            stamp = int(self._last_modified_ms) * 1_000_000
            os.utime(self.path, ns=(stamp, stamp))
        return None

    def release_file(self) -> None:
        """Let go of the open handle, and of nothing else: a Windows folder cannot be removed while a file of it is open."""
        with self._io:
            if self._state == "open":
                self._state = "abandoned"
                try:
                    self._file.close()
                except Exception:
                    pass

    def released(self) -> None:
        """⛔ ALSO WHEN A PARENT'S DISPOSE FORGETS IT (a client that drops in the middle of the copy: its context closes and the stream goes with it)."""
        self.release_file()


class ArtifactDispatcher(Dispatcher):
    """One download, as Playwright's server has it (`server/artifact.ts`).

    ⛔ CREATED WHEN THE ENGINE SAYS `Browser.downloadCreated`, finished when it
    says `Browser.downloadFinished`. Both arrive on the reader thread; the
    methods below run on a caller's thread and wait for the finish with an
    Event, so a `save_as` asked mid-transfer returns the complete file.
    """

    TYPE = "Artifact"
    METHODS = {
        "pathAfterFinished": "op_path_after_finished",
        "saveAs": "op_save_as",
        "saveAsStream": "op_save_as_stream",
        "failure": "op_failure",
        "stream": "op_stream",
        "cancel": "op_cancel",
        "delete": "op_delete",
    }

    def __init__(self, server, parent: "BrowserContextDispatcher", uuid: str,
                 path: str) -> None:
        self.uuid = uuid
        self.path = path
        self.finished = threading.Event()
        self.error: Optional[str] = None
        super().__init__(server, parent, {"absolutePath": path})

    def report_finished(self, error: Optional[str]) -> None:
        self.error = error
        self.finished.set()

    def released(self) -> None:
        """⛔ THE BROWSER'S INDEX BY UUID LET GO TOO: it kept every download of
        every context for the life of the browser, the path and the Event
        with it."""
        self.parent.browser._artifacts.pop(self.uuid, None)

    def _wait(self) -> None:
        while not self.finished.wait(0.2):
            if self.disposed:
                raise ProtocolException("Target page, context or browser has been closed")
        if self.error:
            raise ProtocolException(self.error)

    def op_path_after_finished(self, params: Dict) -> Any:
        self._wait()
        return {"value": self.path}

    def op_save_as(self, params: Dict) -> Any:
        self._wait()
        import shutil
        target = params["path"]
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        shutil.copyfile(self.path, target)
        return None

    def op_save_as_stream(self, params: Dict) -> Any:
        self._wait()
        return {"stream": StreamDispatcher(self.server, self, self.path).channel}

    def op_stream(self, params: Dict) -> Any:
        return self.op_save_as_stream(params)

    def op_failure(self, params: Dict) -> Any:
        self.finished.wait()
        return {"value": self.error}

    def op_cancel(self, params: Dict) -> Any:
        if not self.finished.is_set():
            self.parent.browser.conn.send("Browser.cancelDownload",
                                          {"uuid": self.uuid}, timeout=None)
        return None

    def op_delete(self, params: Dict) -> Any:
        self.op_cancel(params)
        self.finished.wait(10)
        try:
            os.remove(self.path)
        except OSError:
            pass
        return None


class BrowserContextDispatcher(Dispatcher):
    TYPE = "BrowserContext"
    METHODS = {
        "newPage": "op_new_page",
        "close": "op_close",
        "updateSubscription": "op_noop",
        "addInitScript": "op_context_init_script",
        "exposeBinding": "op_expose_binding",
        "addCookies": "op_add_cookies",
        "cookies": "op_cookies",
        "clearCookies": "op_clear_cookies",
        "grantPermissions": "op_grant_permissions",
        "clearPermissions": "op_clear_permissions",
        "setGeolocation": "op_set_geolocation",
        "setOffline": "op_set_offline",
        "setExtraHTTPHeaders": "op_set_extra_headers",
        "storageState": "op_storage_state",
        "setStorageState": "op_set_storage_state",
        "setNetworkInterceptionPatterns": "op_set_interception",
        "setWebSocketInterceptionPatterns": "op_set_ws_interception",
        "createTempFiles": "op_create_temp_files",
    }

    def __init__(self, server, browser: "BrowserDispatcher", options: Dict,
                 context_id: Optional[str]) -> None:
        self.browser = browser
        #: The folders of this context's `createTempFiles` calls, removed when it ends (`released`).
        self._upload_folders: List[str] = []
        self._upload_folders_lock = threading.Lock()
        self.options = options
        #: `None` is the DEFAULT context - userContextId 0, the one whose
        #: cookies and storage are the profile's. It is what a persistent
        #: launch hands back; every other context is a Juggler container.
        self.context_id = context_id
        # ⛔ THE THREE CHILDREN COME FIRST. `_browser_context.py` resolves all
        # of them with `from_channel` inside its constructor, so a context whose
        # initializer names one that does not exist yet raises before any page.
        debugger = DebuggerDispatcher(server, browser)
        debugger.emit("pausedStateChanged", {})
        tracing = TracingDispatcher(server, browser)
        request_context = APIRequestContextDispatcher(
            server, browser, {"tracing": tracing.channel})
        request_context.emit("__adopt__", {"guid": tracing.guid})
        super().__init__(server, browser, {
            "debugger": debugger.channel,
            "requestContext": request_context.channel,
            "tracing": tracing.channel,
            "options": options,
            # ⛔ `isChromium` was here and is gone: the vendored client never
            # reads it, and the Node driver does not send it either. An
            # initializer field nobody consumes is not free - it is a claim
            # about the protocol that the next reader has to check before
            # touching, and the protocol diff reports it forever.
        })
        for child in (debugger, request_context, tracing):
            self.emit("__adopt__", {"guid": child.guid})
            # ⛔ ADOPTED ON THE WIRE, AND ADOPTED HERE TOO. They were announced
            # under the browser (the client needs a parent it already knows) and
            # adopted by the context, and `dispose` forgets a subtree by walking
            # `parent`: left at the browser, the three outlived every context
            # that made them, three registry entries per context for the life of
            # the browser (measured at 500 contexts: 1,500). The page does the
            # same with its main frame. The wire does not change.
            child.parent = self
        self.pages: List[PageDispatcher] = []
        self.intercepting = False
        #: The caller's context-level init scripts, in order. The engine's
        #: command replaces the list, so the accumulation lives here.
        self._init_scripts: List[str] = []
        #: `context.expose_binding` names -> the engine's native name for each (see `binding_native`).
        self._exposed: Dict[str, str] = {}
        self._native_names: Dict[str, str] = {}
        self._transport_lock = threading.Lock()

    @property
    def conn(self) -> "juggler.Connection":
        return self.browser.conn

    def binding_native(self, name: str) -> str:
        """The name of the engine's native function for the exposed function `name`: unique to this context and this
        session, chosen here (the page never sees it: its script takes it off the window before any script of the page)."""
        with self._transport_lock:
            native = self._native_names.get(name)
            if native is None:
                native = "__%s_%d" % (self.browser.binding_token, len(self._native_names))
                self._native_names[name] = native
            return native

    def require_binding_engine(self) -> None:
        """Exposed functions need the engine that hands the page-side end of a binding over and has `Page.addBinding`.
        With an engine that does not, they REFUSE: the way around it is a global on the window that a page can list,
        and that is the tell this design exists to avoid."""
        if not _bindings.engine_supports(self.browser.engine_dir):
            raise ProtocolException(
                "expose_function() and expose_binding() need a newer engine than this one (the one with "
                "Page.addBinding and the binding that hands its end over): this engine would have to leave a "
                "name on the page's window to answer the calls, and a page can list its globals")

    def op_expose_binding(self, params: Dict) -> Any:
        """`context.expose_binding` / `context.expose_function`: the function `name` on every page of the context,
        present and future. The engine installs it in every document of every page, in every process (see
        `_bindings`); one registration, no init script, nothing run by this server in the documents."""
        name = params["name"]
        native = self.binding_native(name)
        self.require_binding_engine()
        self._exposed[name] = native
        self._browser_send("Browser.addBinding", {"name": native, "script": _bindings.install_script(native, name)})

        def undo() -> None:
            self._exposed.pop(name, None)
            self._browser_send("Browser.addBinding", {"name": native, "script": _bindings.remove_script(native, name)})
        handle = DisposableDispatcher(self.server, self, undo)
        return {"disposable": handle.channel}

    def released(self) -> None:
        """⛔ THE BROWSER'S LIST LET GO TOO. Every way a context ends passes
        here, and `browser.contexts` kept each one - with its options, its
        owner (the connection that made it, and through it the socket) and
        its init scripts - for the life of the browser."""
        try:
            self.browser.contexts.remove(self)
        except ValueError:
            pass
        forget = getattr(self.browser, "_forget_downloads_of", None)
        if forget is not None:
            forget(self.context_id)
        self._remove_upload_folders()

    def op_create_temp_files(self, params: Dict) -> Any:
        """The streams a client on a remote connection copies its files into (`set_input_files` with a path, over `connect`).

        The answer is the stock server's (`BrowserContext.createTempFiles`, playwright 1.61.0): `writableStreams`, one per item and in the item's order,
        and `rootDir` only when the client named a folder - which is refused here, as `set_input_files` refuses a folder everywhere.

        ⛔ ONE NEW FOLDER PER CALL, in the session's upload area (the one `stage_upload` uses), and one file per item in it, under the name the client
        gave (the page reads it as `File.name`; a second call with the same name must not overwrite the first, which an input may still hold).
        EVERY NAME IS CHECKED BEFORE ANYTHING IS MADE: a refused call leaves no folder.

        ⛔ THE FOLDER LIVES AS LONG AS THIS CONTEXT, not as long as the call: a page reads an uploaded file when it submits it, which can be minutes
        after `set_input_files` returned. It goes in `released`, which every end of a context passes - its own `close`, and the close that
        `RemoteEndpoint._client_gone` does for a client that dropped in the middle of a copy.
        """
        if params.get("rootDirName"):
            raise _folder_refused(params["rootDirName"])
        items = params.get("items") or []
        names = [_upload_file_name(item.get("name")) for item in items]
        for n, name in enumerate(names):
            if name in names[:n]:
                raise ProtocolException(
                    "two files of one upload have the same name (%r): the page would read one of them twice" % name)
        folder = tempfile.mkdtemp(dir=self.server.upload_root())
        with self._upload_folders_lock:
            self._upload_folders.append(folder)
        streams: List[WritableStreamDispatcher] = []
        try:
            for name, item in zip(names, items):
                streams.append(WritableStreamDispatcher(self.server, self, os.path.join(folder, name), item.get("lastModifiedMs")))
        except Exception:
            for stream in streams:
                stream.release_file()
            self._remove_upload_folders(folders=[folder])
            raise
        return {"writableStreams": [stream.channel for stream in streams]}

    def _remove_upload_folders(self, folders: Optional[List[str]] = None) -> None:
        """Remove the folders of `createTempFiles` calls - all of them, or the ones named - after closing the files still open in them.

        ⛔ THE HANDLES FIRST: this runs before the registry lets go of the streams (`Dispatcher.dispose` calls the parent's `released` first), and a
        Windows folder with an open file in it does not go. Closing all the context's streams is for the end of the context; a call that failed
        half way closes its own (`op_create_temp_files`).
        """
        with self._upload_folders_lock:
            ending = folders is None
            folders = list(self._upload_folders) if ending else folders
            self._upload_folders = [f for f in self._upload_folders if f not in folders]
        if ending:
            for stream in self.server.descendants_of(self):
                if isinstance(stream, WritableStreamDispatcher):
                    stream.release_file()
        for folder in folders:
            remove_profile(folder)

    def op_context_init_script(self, params: Dict) -> Any:
        """The same, for every page of this context - present and future.

        ⛔ IT WAS `op_noop`, which is the worst of the three possible
        answers. Refusing would have told the caller; doing it would have been
        right; accepting and discarding meant `context.add_init_script(...)`
        returned successfully and the page never saw the script - and a caller
        who adds a stub and then tests for it concludes the SITE removed it.

        ⛔ BOTH SIDES, and that is not belt and braces. `Browser.setInitScripts`
        covers pages this context opens LATER; the pages already open have
        their own list in the engine and do not re-read the context's, so they
        are told directly. A version that did only the first works in every
        test that adds the script before opening a page, which is most of them.
        """
        source = params.get("source") or ""
        self._init_scripts.append(source)
        self._browser_send("Browser.setInitScripts",
                           {"scripts": [{"script": s}
                                        for s in self._init_scripts]})
        handle = DisposableDispatcher(self.server, self,
                                      lambda: self._remove_init_script(source))
        return {"disposable": handle.channel}

    def _remove_init_script(self, source: str) -> None:
        """Undo one context-level init script, on both sides it was added to."""
        if source in self._init_scripts:
            self._init_scripts.remove(source)
        self._browser_send("Browser.setInitScripts",
                           {"scripts": [{"script": s}
                                        for s in self._init_scripts]})

    def op_set_storage_state(self, params: Dict) -> Any:
        """⛔ COOKIES ONLY, and it refuses the rest rather than dropping it.
        A storage state carries cookies AND per-origin localStorage; writing
        the cookies and silently ignoring the origins would restore half a
        session and look like it worked, which is worse than saying no - the
        caller would debug the site instead of the tool.
        """
        state = params.get("storageState") or {}
        if state.get("origins"):
            raise ProtocolException(
                "set_storage_state() with per-origin localStorage is not "
                "implemented: restoring only the cookies would look like it "
                "worked and leave half the session missing. Use "
                "page.evaluate on each origin, or open an issue")
        cookies = state.get("cookies") or []
        if cookies:
            self._browser_send("Browser.setCookies", {"cookies": cookies})
        return None

    def op_set_interception(self, params: Dict) -> Any:
        """Turn request interception on or off for this context.

        ⛔ THE PATTERNS ARE NOT SENT, and that is a real narrowing that has to
        be said out loud rather than discovered. Juggler's
        `Browser.setRequestInterception` is a BOOLEAN: it intercepts
        everything or nothing. Playwright's client filters by url on its side
        and calls `continue` on what it does not want, so behaviour is correct
        - but every request now makes a round trip through this process, which
        a narrow pattern would have avoided. It is a cost, not a defect, and it
        is the reason `route()` on a busy page is slower here than upstream.
        """
        wanted = bool(params.get("patterns"))
        if wanted:
            self.browser.require_interception("context.route()")
        self._browser_send("Browser.setRequestInterception",
                           {"enabled": wanted})
        # ⛔ THE CACHE STAYS ON UNDER A ROUTE. Upstream sends
        # `Browser.setCacheDisabled` with the same flag (`ffBrowser.ts`
        # `doUpdateRequestInterception`); this server does not, and that is
        # deliberate. With the cache off the engine loads every request of the
        # context's pages with LOAD_BYPASS_CACHE, and a server reads it:
        # `Pragma: no-cache` and `Cache-Control: no-cache` on the document and
        # on each of its resources, at every load. A Firefox sends those only
        # for a forced reload. A routed page asks the network what an
        # unrouted one asks, and keeps what it would keep.
        self.intercepting = wanted
        return None

    def op_set_ws_interception(self, params: Dict) -> Any:
        raise ProtocolException(
            "WebSocket routing is not implemented: Juggler reports websocket "
            "frames but has no command to hold or rewrite one, so a route that "
            "appeared to work would silently pass everything through")

    def op_noop(self, params: Dict) -> Any:
        return None

    def op_new_page(self, params: Dict) -> Any:
        """Ask the engine for a page, then wait for its adoption.

        ⛔ THIS DOES NOT BUILD THE PAGE ITSELF, and that is the whole fix for
        popups. The engine emits `Browser.attachedToTarget` for EVERY page
        target - requested or spontaneous - and a single adoption path builds
        the `PageDispatcher` for all of them, so a target can never be built
        twice (once by this call, once by the event) and a `window.open`
        target is a page like any other, with its opener recorded.

        ⛔ AND IT DOES NOT NUMBER THE PAGE EITHER: the number arrives with the
        request (`pageNumber`, reserved by the client at the call) and is
        handed to the adoption through `BrowserDispatcher._asking`. Required,
        not defaulted: a server-side default is the second counter [B237]
        removed.
        """
        number = params.get("pageNumber")
        if type(number) is not int or number < 0:
            raise ProtocolException(
                "newPage needs the page's number in the session "
                "(pageNumber), reserved by the client at the call; got %r"
                % (number,))
        browser = self.browser
        # ⛔ NO BOUND OF ITS OWN on the engine's reply (issue #321). Playwright's
        # newPage carries no timeout, so the only bound that means anything is
        # the caller's: a navigation that opens the page, an MCP tool call. A
        # constant here was shorter than those, and on a loaded host, the
        # first page after a slow launch failed at 31 s while the navigation
        # that asked for it still had time (5 such failures in 773 page calls
        # of a real audit, each one loading normally when repeated). The
        # reply still ends in one of two ways: the engine answers, or the pipe
        # closes and the connection raises TargetClosedError at once.
        with browser._asking(self.context_id) as answered:
            result = self.conn.send("Browser.newPage",
                                    _address(self.context_id, {}), timeout=None)
            answered(result["targetId"], number)
        page = browser._wait_for_page(result["targetId"], timeout=60.0)
        return {"page": page.channel}

    # ── cookies, permissions, geolocation ───────────────────────────────────
    def _browser_send(self, command: str, params: Dict) -> Any:
        """A `Browser.*` command about this context, for calls Playwright
        gives no timeout (cookies, permissions, geolocation, init scripts,
        routes): without a bound of its own, as `op_new_context` says."""
        return self.conn.send(command, _address(self.context_id, params),
                              timeout=None)

    def op_add_cookies(self, params: Dict) -> Any:
        """⛔ `expires` IS SECONDS AND -1 MEANS SESSION, not zero and not
        milliseconds. Playwright's client already speaks that convention, so
        the cookies pass through unchanged - but a translation added here
        "helpfully" would silently expire every session cookie in 1970."""
        self._browser_send("Browser.setCookies",
                           {"cookies": params.get("cookies") or []})
        return None

    def op_cookies(self, params: Dict) -> Any:
        result = self._browser_send("Browser.getCookies", {}) or {}
        cookies = result.get("cookies") or []
        urls = params.get("urls") or []
        if urls:
            wanted = [host_of(u) for u in urls]
            cookies = [c for c in cookies
                       if any(domain_matches(c.get("domain") or "", h)
                              for h in wanted)]
        return {"cookies": cookies}

    def op_clear_cookies(self, params: Dict) -> Any:
        # ⛔ Juggler clears the WHOLE context: it takes no filter. Playwright's
        # client can ask for a subset, and pretending to honour that by
        # clearing everything would be worse than refusing - so the filtered
        # form is refused and the unfiltered one works.
        if any(params.get(k) for k in ("name", "domain", "path")):
            raise ProtocolException(
                "clear_cookies() with a filter is not supported: the engine "
                "command clears the whole context, and quietly clearing more "
                "than asked is worse than refusing")
        self._browser_send("Browser.clearCookies", {})
        return None

    def op_grant_permissions(self, params: Dict) -> Any:
        self._browser_send("Browser.grantPermissions",
                           {"origin": params.get("origin") or "*",
                            "permissions": _engine_permissions(params.get("permissions") or [])})
        return None

    def op_clear_permissions(self, params: Dict) -> Any:
        self._browser_send("Browser.resetPermissions", {})
        return None

    def op_set_geolocation(self, params: Dict) -> Any:
        """⛔ NULL clears the override, and that is not the same as sending
        zeroes: latitude 0 longitude 0 is a real place in the Atlantic, and a
        page that reads it gets a fix instead of a refusal."""
        self._browser_send("Browser.setGeolocationOverride",
                           {"geolocation": params.get("geolocation")})
        return None

    def op_set_offline(self, params: Dict) -> Any:
        """Juggler's `Browser.setOnlineOverride`, the command
        `new_context(offline=True)` already sends; None clears it.

        ⛔ IT WAS REFUSED until the engine honoured it. The engine's HTTP
        channel answered a stub instead of the browsing context's ForceOffline
        (fixed in firefox_antidetect_patch 3087f02c56), so an offline context
        told the page `navigator.onLine === false` and still loaded every
        request. With the engine fixed, refusing it only breaks callers."""
        self._browser_send("Browser.setOnlineOverride",
                           {"override": "offline" if params.get("offline") else None})
        return None

    def op_set_extra_headers(self, params: Dict) -> Any:
        raise ProtocolException(
            "set_extra_http_headers() is not wired yet: it needs request "
            "interception, which is the network group")

    def op_storage_state(self, params: Dict) -> Any:
        """⛔ COOKIES ONLY, and it says so. Upstream also collects localStorage
        per origin by evaluating in every page; returning just the cookies with
        an empty origins list would look complete and silently lose half the
        state a caller is trying to save."""
        result = self._browser_send("Browser.getCookies", {}) or {}
        return {"cookies": result.get("cookies") or [], "origins": []}

    def op_close(self, params: Dict) -> Any:
        if self.context_id is None:
            # ⛔ THE DEFAULT CONTEXT IS NEVER REMOVED, and closing it closes
            # the browser: that is what upstream does for a persistent context,
            # whose only context it is. `Browser.removeBrowserContext` on it
            # would make Juggler's `destroy()` unregister the default from its
            # maps and leave a browser that no command can address.
            self.browser.end_waits_of(self)
            for page in list(self.pages):
                try:
                    page.announce_closed()
                except Exception:
                    pass
            self.emit("close")
            self.dispose()
            self.browser.op_close({})
            return None
        try:
            self.conn.send("Browser.removeBrowserContext",
                                   {"browserContextId": self.context_id},
                                   timeout=None)
        except Exception:
            pass
        # ⛔ THE PAGES ARE TOLD FIRST, and this was missing entirely.
        # Measured against the Node driver on the same session: the driver
        # emits `close` on the page, the context AND the browser; this server
        # emitted the last two. The consequence is not cosmetic - the client
        # sets `is_closed()` and fires `page.on("close")` from that event, so
        # a page belonging to a closed context stayed "open" forever, and any
        # code waiting for it to close waited for good.
        self.browser.end_waits_of(self)
        for page in list(self.pages):
            try:
                page.announce_closed()
            except Exception:
                pass
        self.emit("close")
        self.dispose()
        return None


# The value Playwright's client sends for "this option is not overridden".
NO_OVERRIDE = "no-override"
# The context options whose enum the engine does not extend with it.
NO_OVERRIDE_OPTIONS = ("colorScheme", "reducedMotion", "forcedColors")


class BrowserDispatcher(Dispatcher):
    TYPE = "Browser"
    METHODS = {"newContext": "op_new_context", "close": "op_close",
               "newPage": "op_new_page"}

    def answers_later(self, method: str, params: Dict) -> bool:
        """A context given a proxy of its own waits for the exit of that endpoint, whatever the kind of the proxy (the core measures the
        addresses a site sees through it and, for SOCKS5, the UDP exchange beside them, before the proxy is declared: ~11 s for a first
        SOCKS5 endpoint), so `newContext` and `newPage` with one are answered from a thread of their own (`Deferred`), never by the
        transport worker that took them. The context's guid reaches the client in the reply, so nothing can name it before its proxy is
        applied."""
        if method not in ("newContext", "newPage"):
            return False
        try:
            return ExitCache.key(params.get("proxy")) is not None
        except ValueError:
            return False              # a proxy that cannot be read is refused at once, by the command itself

    #: How long the engine's reader waits for the gate of the events before it delivers the event anyway (see `events_gate`).
    GATE_WAIT_S = 5.0
    #: How long a page that is being built waits for the gate before it is built without it.
    PAGE_GATE_WAIT_S = 30.0

    def __init__(self, server, browser_type: "BrowserTypeDispatcher",
                 conn: Any, version: str, session_seed: Any = None,
                 motion_budget_s: Any = None,
                 service_workers_enabled: bool = True,
                 layout: str = "us", pointer_draws: bool = False,
                 udp_stun_servers: Optional[list] = None,
                 geo_seed: Optional[int] = None) -> None:
        self.conn = conn
        # ⛔ THE EVENTS OF A SESSION GO THROUGH A GATE. A new page is handed the events it missed (`replay`) by the thread that builds it,
        # while the engine's reader goes on delivering the live ones to the same subscribers: a popup's destination committed (live) in the
        # middle of the replay of its first events, and the replay then went on with older ones (the initial about:blank, the
        # `navigationStarted` of the same navigation) - the lifecycle ended at about:blank, or with the navigation pending again. The
        # reader takes the gate for each event of a session; the page takes it for the whole of "subscribe, then replay" (`events_gate`).
        # The gate belongs to the CONNECTION (one wrapper, one gate, whoever builds a dispatcher over it).
        gate = getattr(conn, "_events_gate", None)
        if gate is None:
            gate = threading.RLock()
            try:
                conn._events_gate = gate
            except Exception:
                pass
        self._events_gate = gate
        self._gate_timeouts = 0
        if not getattr(conn, "_events_gate_installed", False):
            #: The delivery the reader would have made: an override on the instance if there is one, else the class's method looked up
            #: at each event (a patch of the class made after this dispatcher was built still applies).
            own = conn.__dict__.get("dispatch_event")
            stuck = {"until": 0.0}
            owner = self

            def raw_dispatch(method, params, session):
                if own is not None:
                    return own(method, params, session)
                return type(conn).dispatch_event(conn, method, params, session)

            def gated_dispatch(method, params, session):
                if not session:
                    return raw_dispatch(method, params, session)
                waiting = time.monotonic() >= stuck["until"]
                got = gate.acquire(timeout=owner.GATE_WAIT_S) if waiting else gate.acquire(blocking=False)
                if got:
                    try:
                        return raw_dispatch(method, params, session)
                    finally:
                        gate.release()
                # ⛔ WHOEVER HOLDS THE GATE DOES NOT LET GO: the event is delivered all the same (the old, unordered way), and the reader does
                # not wait again for a while (the bound is on the hold, not on each event). Said once per hold, where the connection records
                # what its handlers failed at.
                if waiting:
                    stuck["until"] = time.monotonic() + 30.0
                    owner._gate_timeouts += 1
                    errors = getattr(conn, "handler_errors", None)
                    if isinstance(errors, list) and len(errors) < 32:
                        errors.append("events gate: held more than %.1fs, events delivered ungated for 30s" % owner.GATE_WAIT_S)
                return raw_dispatch(method, params, session)
            conn.dispatch_event = gated_dispatch
            try:
                conn._events_gate_installed = True
            except Exception:
                pass
        #: Where this session measures a proxy's UDP exit from (the launch's `udp_stun_servers`, "ip:port" or "[ipv6]:port"
        #: strings; None = the defaults of the core, DEFAULT_STUN_SERVERS): the launch and every context proxy use the same list.
        self.udp_stun_servers = udp_stun_servers
        #: The seed of the session as the position of a context's exit is drawn from it (`GEO_SEED_PREF`); apart from `session_seed`,
        #: which is None when the session does not humanise.
        self.geo_seed = geo_seed
        #: The exits this served browser has measured, per proxy endpoint of any kind (the core's `ExitCache`, kept the way the
        #: core's own `Browser` keeps one): the first context given an endpoint waits for its measurement, the later ones reuse
        #: it, and every fact the context shows a page (IPv6, zone, language, position, UDP verdict) comes from that one exit.
        #: ONE per browser, never shared with another one, and it dies with it.
        self.exit_cache = ExitCache()
        #: Chosen for this browser: the prefix of the native names of its exposed functions (see `_bindings`), and the
        #: directory of its engine (set by `launch`), which says whether the engine has what they need.
        self.binding_token = secrets.token_hex(6)
        self.engine_dir = ""
        #: Whether this browser's pages walk the pointer onto their targets
        #: (`pointer.py`): the launcher chose the Python generator. Off for a
        #: browser built without saying so, which acts as the caller wrote.
        self.pointer_draws = pointer_draws
        #: The keyboards the persona types on, from the session's language
        #: (`keyboard.profiles_for`, LANGID:KLID joined by semicolons): one set per
        #: session, whatever a context later says its language is.
        self.layout = layout
        #: ⛔ WHETHER `route()` CAN WORK AT ALL. Firefox asks a channel's
        #: intercept controller - the hook Juggler holds requests through -
        #: only while `dom.serviceWorkers.enabled` is true; with it false the
        #: engine accepts `setRequestInterception`, holds nothing, and every
        #: request goes out. Measured 2026-10-02: a context route set as a
        #: guard saw zero requests while two POSTs and a beacon reached the
        #: server. See `require_interception`.
        self.service_workers_enabled = service_workers_enabled
        self.browser_type = browser_type
        #: ⛔ THE SESSION'S SEED, and the reason it lives on the BROWSER rather
        #: than on this module: a process can hold two sessions with two seeds,
        #: and a module-level value would give the second one the first's hand.
        #: That is the shape of defect the personae exist to remove, so it must
        #: not be reintroduced by where it is stored.
        #:
        #: `None` means the caller turned humanising off, and every rhythm
        #: downstream reads that as "no rhythm" rather than as a default one.
        self.session_seed = session_seed
        self.motion_budget_s = motion_budget_s
        self._sessions: Dict[str, str] = {}
        self._sessions_ready = threading.Condition()
        # ⛔ THE EVENTS OF A SESSION START BEFORE ANYBODY IS LISTENING, and
        # that is not a corner case: measured on 2026-08-28 at the raw
        # protocol level, `Page.frameAttached` and the two
        # `Runtime.executionContextCreated` arrive at 0.65 s while the
        # `Browser.newPage` REPLY comes at 0.70 s. The reply is what tells this
        # server which session to build a `PageDispatcher` for, so every
        # consumer that dispatcher wires - the lifecycle, which learns the main
        # frame only from `frameAttached`, and the injected script, which
        # learns the worlds only from `executionContextCreated` - is registered
        # after its own events have already gone past.
        #
        # ⛔ IT USUALLY WORKED, WHICH IS WHY IT SHIPPED. On a quiet machine
        # the reply and the events interleave the other way often enough that
        # nothing is lost, and `wait_for_main_frame`'s own docstring predicted
        # the failure exactly: "it fails under load, on somebody else's
        # machine, once in twenty runs". What made it deterministic was an
        # unrelated command - `Browser.setTimezoneOverride` on the context -
        # which shifts the timing just enough to lose the race EVERY time. The
        # engine was innocent: the same sequence by hand answers in 0.7 s with
        # the frame announced.
        #
        # So the fix is not to stop sending that command. It is to stop
        # dropping events that arrived before their reader existed.
        self._buffered: Dict[str, List] = {}
        self._buffer_lock = threading.Lock()
        #: Sessions that already have a reader. Buffering one of these would be
        #: a leak with no purpose, and replaying into it would deliver every
        #: event twice.
        self._live: set = set()
        #: A page that never gets a `PageDispatcher` would otherwise buffer for
        #: the life of the browser. Enough to hold the burst that precedes a
        #: `newPage` reply, far too little to be a leak.
        self.BUFFER_CAP = 256
        # ⛔ EVERY PAGE TARGET, REQUESTED OR NOT, AND THESE COME FIRST -
        # before the listener below and before `Browser.enable`. The reader
        # thread can deliver `attachedToTarget` while `Browser.enable` is
        # still blocking, so anything this listener touches must exist before
        # it is installed: with the map created after, the very first event
        # died in `AttributeError` inside the listener. Measured 2026-10-03:
        # this engine reports no pre-existing tab at enable, so the window
        # never fired here - but a target arriving between `enable` and the
        # end of this constructor is a target that PREDATES every context, and
        # adopting it would mint a phantom page (in a persistent launch the
        # default context would catch it). Those are recorded for their
        # session and never adopted: `_adopt_enabled` flips only once this
        # constructor has fully run.
        self._targets_lock = threading.Lock()
        self._page_targets: Dict[str, PageDispatcher] = {}
        #: Every target between its attach and its announcement, by id, ONE record each (`_Adoption`): where it is (attached, building,
        #: waiting for its ready, announced), whether the engine took it away, its page, its opener. `op_new_page` waits on these
        #: instead of building a second dispatcher; a download of a tab not announced yet is attributed through it.
        self._adoptions: Dict[str, _Adoption] = {}
        #: The last 16 targets that were NOT announced (dropped with their context, or failed), with their trace: for whoever looks.
        self._dropped: "collections.deque" = collections.deque(maxlen=16)
        #: The opener of the targets whose adoption ended WITHOUT announcing them while the engine still had the target (at most the last
        #: 16): a download that comes after the record is gone is still said on the opener (it is never lost, whichever step of the
        #: adoption it falls between). The entry lives until the engine detaches the target (`_handle_detach`), and none is made for a
        #: target already detached: no download can come from it any more.
        self._gone_openers: "collections.OrderedDict" = collections.OrderedDict()
        #: Adoption failures, by target. The `newPage` waiter re-raises (and
        #: pops) them; capped because a spontaneous popup nobody waits for
        #: must not grow this for the life of the browser.
        self._adopt_errors: Dict[str, Exception] = {}
        #: Ending the page - registries, session, listeners - is `announce_closed`'s job alone: see `_page_over`.
        #: ⛔ HOW A NEW TARGET LEARNS ITS PAGE NUMBER (see `_spawn_adoption`).
        #: `Browser.newPage` requests sent and not yet answered, by context;
        #: and the number each answered request named for its target, until
        #: that target's adoption takes it. Juggler emits `attachedToTarget`
        #: BEFORE it answers `newPage` (`TargetRegistry.newPage` waits for the
        #: target to exist), so an adoption cannot know its number at attach
        #: and waits for the answer - but only while an answer is pending.
        self._unanswered: Dict[Optional[str], int] = {}
        self._answered_numbers: Dict[str, int] = {}
        #: Pages the site opened whose opener is not a page we know (a
        #: `noopener` window has no opener in the engine either): the rank of
        #: the last one, in a space of their own (`_behaviour.popup_number`).
        self._strays = 0
        self._pages_ready = threading.Condition(self._targets_lock)
        self._adopt_enabled = False
        # ⛔ THIS ONE RUNS FIRST NOW, WHERE THE CHAIN RAN IT LAST, and the
        # change is deliberate rather than incidental. A chain calls the most
        # recently installed link first, so the browser's recorder - installed
        # before any page existed - was the last thing every event reached; a
        # list registered in order calls it first. Nothing depends on a page's
        # subscriber seeing an event before this one records the session, and
        # recording earlier can only shorten the window in which `session_for`
        # is waiting for something that has already arrived.
        # ⛔ NOT A STARTER OF ITS OWN: the connection's server owns the one (`Server.thread_starter`), and this is the browser's lease on
        # it, ended by the browser's connection.
        self._starter = ThreadStarterLease(lambda: server.thread_starter)
        conn.add_close_listener(self._starter.stop)
        conn.add_listener(self._route_browser_event)
        # The last step of starting the browser, under what is left of the
        # caller's `launch(timeout=)` (`Connection.startup_send`), not a
        # bound of its own: until 0.34.0 it had 30 s whatever the caller said.
        conn.startup_send("Browser.enable", {"attachToDefaultContext": True})
        super().__init__(server, browser_type,
                         {"version": version, "name": "firefox",
                          "browserName": "firefox"})
        self.contexts: List[BrowserContextDispatcher] = []
        self._artifacts: Dict[str, "ArtifactDispatcher"] = {}
        self._finished_early: Dict[str, Optional[str]] = {}
        # ⛔ EVERY DOWNLOAD THE ENGINE ANNOUNCED, WITH ITS CONTEXT, UNTIL IT FINISHES OR ITS CONTEXT ENDS. A finish whose
        # artifact is gone (its context was already closed when it was announced, or the client released the artifact)
        # is told apart from a finish that came before its announcement by this, and writes nothing: the early entry is
        # only for a download not announced yet. Emptied by the finish and by the end of the context, so it holds at
        # most the downloads in flight.
        self._download_contexts: Dict[str, Optional[str]] = {}
        self._downloads_root: Optional[str] = None
        # ⛔ Adoptions start HERE, not at `add_listener` above. Anything the
        # engine attached in between predates every context (see the note on
        # the target map): recorded for its session, never built into a page.
        self._adopt_enabled = True

    @property
    def thread_starter(self) -> "ThreadStarterLease":
        """What starts threads on behalf of the engine's reader: the connection's one starter (`Server.thread_starter`), while this browser lives."""
        return self._starter

    def require_interception(self, what: str) -> None:
        """Refuse a route this browser cannot honour, instead of ignoring it.

        ⛔ FAIL CLOSED. A route is often a guard - "abort every POST" - and a
        guard that is accepted and never runs is worse than none: the caller
        believes it is protected. The check is Firefox's own:
        `HttpBaseChannel::ShouldIntercept` returns false before asking any
        intercept controller while the pref is off.
        """
        if not self.service_workers_enabled:
            raise ProtocolException(
                "%s cannot intercept anything in this browser: it was launched "
                "with dom.serviceWorkers.enabled=false, and Firefox only offers "
                "a request to the interception hook while that pref is true, "
                "so every request would go out unseen. Drop the pref: routes "
                "work with service workers enabled" % what)

    def actions_for_page(self, session: str, lifecycle, injected,
                         number: int) -> Actions:
        """The hands of a new page: the session's seed and motion budget, and
        the page's number in the session, which goes into the nonce of every
        act it performs. The number is the page's own (`PageDispatcher.
        number`); nothing here counts pages."""
        return Actions(self.conn, session, lifecycle, injected,
                       acts=PageActs(number),
                       session_seed=self.session_seed,
                       motion_budget_s=self.motion_budget_s,
                       layout=self.layout)

    @contextlib.contextmanager
    def _asking(self, context_id: Optional[str]):
        """One `Browser.newPage` request in flight for `context_id`, for the
        span of the block. The block calls the yielded function with the
        target the engine answered and the number the client gave; leaving
        the block without it (the request failed) still ends the request, so
        an adoption waiting on it learns it was not this one."""
        with self._targets_lock:
            self._unanswered[context_id] = self._unanswered.get(context_id, 0) + 1
        answer: List = []
        try:
            yield lambda target_id, number: answer.append((target_id, number))
        finally:
            with self._targets_lock:
                left = self._unanswered.get(context_id, 1) - 1
                if left:
                    self._unanswered[context_id] = left
                else:
                    self._unanswered.pop(context_id, None)
                for target_id, number in answer:
                    self._answered_numbers[target_id] = number
                self._pages_ready.notify_all()

    def _number_of_requested(self, target_id: str,
                             browser_context_id: Optional[str],
                             timeout: float) -> int:
        """The number of a target that attached while a `newPage` of its
        context was unanswered: the number that request named for it, or -
        once every request of the context is answered and none named it - a
        page the site opened, numbered as a stray."""
        deadline = time.monotonic() + timeout
        with self._pages_ready:
            while True:
                number = self._answered_numbers.pop(target_id, None)
                if number is not None:
                    return number
                if not self._unanswered.get(browser_context_id):
                    self._strays += 1
                    return popup_number(None, self._strays)
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ProtocolException(
                        "target %s attached while a newPage was in flight, "
                        "and no answer named it in %.0fs" % (target_id, timeout))
                self._pages_ready.wait(left)

    def _route_browser_event(self, method: str, params: Dict, session) -> None:
        if session and method in _Adoption.TRACED:
            with self._targets_lock:
                for adoption in self._adoptions.values():
                    if adoption.session == session:
                        adoption.note(method.split(".", 1)[1])
                        break
        if method == "Browser.attachedToTarget":
            info = params.get("targetInfo") or {}
            with self._sessions_ready:
                self._sessions[info.get("targetId")] = params.get("sessionId")
                self._sessions_ready.notify_all()
            # ⛔ EVERY page target is adopted, not just requested ones. This
            # listener runs on the connection's reader thread, so it only
            # CLAIMS the target here; the building happens on a daemon thread
            # (`PageDispatcher` blocks waiting for its main frame, and the
            # reader must never block).
            # `type` is required by the protocol (`Protocol.js`: an enum of one,
            # "page"); a targetInfo without it is not a page to adopt.
            if info.get("type") == "page" and info.get("targetId"):
                self._spawn_adoption(info.get("targetId"),
                                     params.get("sessionId"),
                                     info.get("browserContextId"),
                                     info.get("openerId"))
        elif method == "Browser.downloadCreated":
            self._on_download_created(params)
        elif method == "Browser.downloadFinished":
            self._on_download_finished(params)
        elif method == "Browser.detachedFromTarget":
            self._handle_detach(params.get("targetId"),
                                params.get("sessionId"))
        if session:
            with self._buffer_lock:
                if session not in self._live:
                    held = self._buffered.setdefault(session, [])
                    if len(held) < self.BUFFER_CAP:
                        held.append((method, params))

    @contextlib.contextmanager
    def events_gate(self):
        """Hold the delivery of the events of every session: the engine's reader waits (at most `GATE_WAIT_S`) at its next event of a
        session. For a short step that waits for no event and no reply: a page subscribes its readers and is handed the events it missed."""
        got = self._events_gate.acquire(timeout=self.PAGE_GATE_WAIT_S)
        if not got:
            # the reader is stuck inside a handler: the page is built all the same (the old, unordered way), and it is said
            warnings.warn("invisible_playwright: the engine's events were held for more than %.0f s by a handler; a page is built without "
                          "the gate of the events (its replay may be overtaken by a live event)" % self.PAGE_GATE_WAIT_S,
                          RuntimeWarning, stacklevel=3)
        try:
            yield
        finally:
            if got:
                self._events_gate.release()

    def replay(self, session: str, deliver) -> int:
        """Hand a new consumer the events of its session that it missed.

        ⛔ DELIVERED IN ORDER AND EXACTLY ONCE. The buffer is dropped as it is
        replayed, under the same lock that fills it, so an event arriving
        during the replay is either in the list or goes to the live path -
        never both, which would announce a frame twice, and never neither,
        which is the bug this exists for.
        """
        with self._buffer_lock:
            self._live.add(session)
            held = self._buffered.pop(session, None) or []
        for method, params in held:
            deliver(method, params, session)
        return len(held)

    def forget(self, session: str) -> None:
        """Stop holding events for a session nobody is going to read."""
        with self._buffer_lock:
            self._buffered.pop(session, None)
            self._live.discard(session)

    def session_for(self, target_id: str, timeout: float) -> str:
        """⛔ The session arrives as an EVENT, not in the reply to `newPage`.
        Polling the dict without waiting on the condition is a race that passes
        on a fast machine and fails on a loaded one."""
        import time
        deadline = time.monotonic() + timeout
        with self._sessions_ready:
            while target_id not in self._sessions:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ProtocolException(
                        "no session was attached for target %s in %.0fs"
                        % (target_id, timeout))
                self._sessions_ready.wait(left)
            return self._sessions[target_id]

    # ── popup adoption: window.open / target=_blank become real Pages ─────────
    def _spawn_adoption(self, target_id: str, session_id: Optional[str],
                        browser_context_id: Optional[str],
                        opener_id: Optional[str]) -> None:
        """Claim a fresh engine target and build its page off the reader thread.

        ⛔ AND DECIDE HOW IT IS NUMBERED HERE, ON THE READER THREAD, because
        this is the only place that sees the targets in the engine's order;
        each adoption then builds on a thread of its own, in no order at all.
        A target with a known opener is that opener's next popup; one that
        some `newPage` answer named, or may still name, takes the number that
        request carried (`_number_of_requested`); anything else is a page the
        site opened with no opener we know, the session's next stray. The
        popups' numbers live in a space of their own (`_behaviour.
        popup_number`), so a popup landing between two `new_page()` calls
        does not shift the second one's number.
        """
        with self._targets_lock:
            if not self._adopt_enabled:
                return
            if target_id in self._page_targets or target_id in self._adoptions:
                return
            opener = self._page_targets.get(opener_id) if opener_id else None
            self._adoptions[target_id] = _Adoption(target_id, opener, browser_context_id, session_id)
            if opener is not None:
                opener.popups_opened += 1
                number: Optional[int] = popup_number(opener.number,
                                                     opener.popups_opened)
            elif (target_id in self._answered_numbers
                  or self._unanswered.get(browser_context_id)):
                number = None
            else:
                self._strays += 1
                number = popup_number(None, self._strays)
        self._starter.start(
            target=self._adopt_target,
            args=(target_id, session_id, browser_context_id, opener, number),
            name="invpw-adopt-%s" % target_id[:8])

    # ── the states of an adoption: the ONLY places a record changes state. Each is one method so that a test can stop the adoption thread
    #    between any two of them and deliver an event of the engine there.
    def _enter_building(self, adoption: "_Adoption", requested: bool) -> None:
        with self._targets_lock:
            adoption.requested = requested
            adoption.state = "building"
            adoption.note("building")

    def _enter_waiting(self, adoption: "_Adoption", page: "PageDispatcher") -> bool:
        """The page is built and is registered as waiting for its ready. Returns whether the engine took the target away meanwhile - the
        detach that came before this line found no page to tell, and a wait now would be for ever."""
        with self._targets_lock:
            adoption.page = page
            adoption.state = "waiting"
            adoption.note("waiting" + (" (gone while building)" if page.gone_while_building else ""))
            return adoption.gone or page.gone_while_building

    def _enter_announced(self, adoption: "_Adoption", page: "PageDispatcher", context: "BrowserContextDispatcher") -> Tuple[bool, List]:
        """The client is told of the page, and the page is registered. Returns whether the engine took the target away before this
        point (the close is announced right after the page, so the client always sees the page before its close) and the downloads that
        waited for the page to be announced."""
        page.announce(context, replay=not adoption.requested)
        with self._targets_lock:
            adoption.state = "announced"
            adoption.note("announced" + (" (gone)" if adoption.gone else ""))
            gone = adoption.gone
            self._adoptions.pop(adoption.target_id, None)
            pending = self._take_downloads(adoption)
            self._page_targets[adoption.target_id] = page
            context.pages.append(page)
            self._pages_ready.notify_all()
        return gone, pending

    def _remember_opener(self, adoption: Optional["_Adoption"]) -> None:
        """Under `_targets_lock`, in the step that removes the record of a target that is NOT announced."""
        if adoption is not None and adoption.opener is not None and not adoption.gone:
            self._gone_openers[adoption.target_id] = adoption.opener
            while len(self._gone_openers) > 16:
                self._gone_openers.popitem(last=False)

    @staticmethod
    def _take_downloads(adoption: Optional["_Adoption"]) -> List:
        """The downloads that waited for the tab to be announced, taken IN THE SAME STEP (under `_targets_lock`) as the removal of the record: a
        download that arrives after that step finds no record and is said at once, one that arrived before is in this list - none can fall
        between the two and be queued for nobody."""
        if adoption is None:
            return []
        pending, adoption.downloads = adoption.downloads, []
        return pending

    @staticmethod
    def _say_downloads(pending: List) -> None:
        """Say them on the opener, in order (never lost: also when the tab is dropped or its adoption fails)."""
        for origin, payload in pending:
            try:
                origin.emit("download", payload)
            except Exception:
                pass

    def _adopt_target(self, target_id: str, session_id: Optional[str],
                      browser_context_id: Optional[str],
                      opener: Optional[PageDispatcher],
                      number: Optional[int]) -> None:
        """Build the `PageDispatcher` for one engine target, then announce it, along the states of its `_Adoption`.

        A popup goes through EXACTLY the same construction as a `newPage`
        page - lifecycle, injected script, buffered-event replay, cursor acts -
        so it behaves like any other page and carries no observable marker of
        how it was opened. Stealth is preserved by doing nothing special.

        ⛔ A PAGE A CALLER ASKED FOR (`Browser.newPage`) WAITS AT MOST 20 s FOR ITS Page.ready, AND FAILS LOUDLY; A POPUP WAITS AS LONG AS
        THE ENGINE TAKES, AND SAYS NOTHING. That is Playwright's own: its popup is reported on Page.ready and not before, with no limit - a
        destination that answers 204 or never answers gives no `page` event at all (measured, stock Playwright 1.62 and its Firefox: none in
        30 s), one that answers after 25 s gives it at 25 s. The wait ends when the target goes away or its context closes.
        """
        with self._targets_lock:
            adoption = self._adoptions.get(target_id)
        page = None
        requested = number is None
        try:
            self._enter_building(adoption, requested)
            if number is None:
                number = self._number_of_requested(
                    target_id, browser_context_id, timeout=60.0)
            session = session_id or self.session_for(target_id, timeout=20.0)
            context = self._context_for_popup(browser_context_id)
            page = PageDispatcher(self.server, context, session, target_id,
                                  number, opener=opener, is_gone=lambda: adoption.gone)
            gone = self._enter_waiting(adoption, page)
            try:
                if not gone:
                    page.wait_until_ready(timeout=20.0 if requested else None)
            except TimeoutError as late:
                raise TimeoutError("%s [%s]" % (late, adoption.trace_text())) from None
            except juggler.TargetClosedError:
                # Gone before it was ready (a download's empty tab, a popup the site closed at once): announced and closed right
                # after, as Playwright's is.
                gone = True
            if gone and not requested and context.disposed:
                # Its context closed while it waited for a ready that never came: it was never announced and is not now.
                page.announce_closed()
                with self._targets_lock:
                    adoption.note("dropped: its context closed")
                    self._dropped.append((target_id, adoption.trace_text()))
                    self._adoptions.pop(target_id, None)
                    self._remember_opener(adoption)
                    pending = self._take_downloads(adoption)
                    self._pages_ready.notify_all()
                self._say_downloads(pending)
                return
            # ⛔ THE EVENTS THAT COME WITH THE READY ARE APPLIED FIRST. The engine says Page.ready and, in the same turn, the commit of
            # the document that made the page ready: announced between the two, the page tells its client `about:blank` (3 of 4 popups
            # to a slow destination, measured) where Playwright's says the destination. A round trip to the engine comes back after
            # everything it sent before it.
            page.settle_events()
            # ⛔ `page` BEFORE the registration, on purpose: the client always sees the page before its close, never a close for a page it
            # has not met.
            gone_at_announce, pending = self._enter_announced(adoption, page, context)
            self._say_downloads(pending)
            if gone_at_announce:
                page.announce_closed()
        except Exception as failure:
            if page is not None:
                # Built and never announced (not ready in time): its listeners and its object on the client go.
                try:
                    page.announce_closed()
                except Exception:
                    pass
            with self._targets_lock:
                trace = adoption.trace_text() if adoption is not None else "no record of the target"
                self._dropped.append((target_id, trace))
                self._adoptions.pop(target_id, None)
                self._remember_opener(adoption)
                pending = self._take_downloads(adoption)
                failure = _with_trace(failure, trace)
                self._adopt_errors[target_id] = failure
                while len(self._adopt_errors) > 64:
                    self._adopt_errors.pop(next(iter(self._adopt_errors)))
                # ⛔ LOUD, before the waiter is woken: a failed adoption that
                # only lives in `handler_errors` is found by nobody. The warn
                # precedes the notify so that whoever the waiter wakes (it
                # re-raises this failure) has necessarily already been told.
                try:
                    warnings.warn(
                        "invisible_playwright: adoption of target %s failed: %s"
                        % (target_id, failure), RuntimeWarning, stacklevel=2)
                except Exception:
                    pass
                self._pages_ready.notify_all()
            self._say_downloads(pending)
            try:
                if session_id:
                    self.forget(session_id)
            except Exception:
                pass
            try:
                if len(self.conn.handler_errors) < 32:
                    self.conn.handler_errors.append(
                        "Browser.attachedToTarget: adoption of target %s "
                        "failed: %s" % (target_id, failure))
            except Exception:
                pass

    def _context_for_popup(self, browser_context_id: Optional[str]
                           ) -> "BrowserContextDispatcher":
        """The context an engine target belongs to. The DEFAULT context (a
        persistent launch) is addressed by ABSENCE - `context_id None` - which
        is also what the event omits, so the two Nones meet here."""
        for context in list(self.contexts):
            # A closed context stays in `self.contexts`; a target that attaches
            # to it late must not become a page of an object already disposed.
            if context.context_id == browser_context_id and not context.disposed:
                return context
        raise ProtocolException(
            "popup arrived for unknown browserContextId %r: its context was "
            "closed or never existed here" % (browser_context_id,))

    def _wait_for_page(self, target_id: str, timeout: float) -> PageDispatcher:
        """The `newPage` half of the single creation path: the adoption thread
        owns the build, this only waits for it (or re-raises its failure)."""
        deadline = time.monotonic() + timeout
        with self._pages_ready:
            while True:
                page = self._page_targets.get(target_id)
                if page is not None:
                    return page
                failure = self._adopt_errors.pop(target_id, None)
                if failure is not None:
                    raise failure
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ProtocolException(
                        "no page was attached for target %s in %.0fs: the "
                        "engine answered Browser.newPage but never emitted "
                        "Browser.attachedToTarget for it" % (target_id, timeout))
                self._pages_ready.wait(left)

    def end_waits_of(self, context: "BrowserContextDispatcher") -> None:
        """A context is closing: every target of it still on its way to the client is taken away (`gone`, in whichever state it is) and
        the pages that already wait for a Page.ready that never came stop waiting."""
        with self._targets_lock:
            waiting = []
            for a in self._adoptions.values():
                if a.context_id == context.context_id:
                    a.gone = True
                    if a.state == "waiting" and a.page is not None:
                        waiting.append(a.page)
        for page in waiting:
            try:
                page.lifecycle.detach()
            except Exception:
                pass

    def _handle_detach(self, target_id: Optional[str],
                       session_id: Optional[str]) -> None:
        """The engine reports a target gone: an engine-side close (or a popup that died before it finished attaching). Never blocks the
        reader.

        A target still on its way to the client (attached, building or waiting for its ready) only gets `gone` set on its record, and a
        page that is already waiting is told: its wait ends. The adoption thread does the rest, in whichever state it is - there is no
        state in which this event is lost."""
        if not target_id:
            return
        waiting = None
        with self._targets_lock:
            # The target is gone: nothing comes from it any more, so the opener kept for its downloads goes too.
            self._gone_openers.pop(target_id, None)
            adoption = self._adoptions.get(target_id)
            if adoption is not None:
                adoption.gone = True
                adoption.note("detach seen in state " + adoption.state)
                if adoption.state == "waiting":
                    waiting = adoption.page
            page = self._page_targets.get(target_id)
        if adoption is not None:
            if adoption.page is not None:
                # A page the client may already hold (announced, its record not removed yet): a `close()` waiting for this detach is woken.
                adoption.page._ended.set()
            if waiting is not None:
                # Built and waiting for its Page.ready: the wait ends now (TargetClosedError) and the adoption announces the page closed.
                waiting.lifecycle.detach()
            return
        if page is None:
            # A target that never became a page: only its buffered events
            # and its session entry are left to drop.
            with self._sessions_ready:
                self._sessions.pop(target_id, None)
            if session_id:
                self.forget(session_id)
            return
        try:
            page.announce_closed()
        except Exception:
            pass

    def _page_over(self, page: PageDispatcher) -> None:
        """Forget a page everywhere this browser keeps it.

        ⛔ CALLED FROM ONE PLACE, `PageDispatcher.announce_closed`, and that
        is the point. A page ends four ways - `page.close()`, `context.close()`,
        the engine's detach, and a detach that beat its own adoption - and each
        of them used to repeat this bookkeeping next to its call to
        `announce_closed`, so a fifth way would have had to remember both. The
        once-guard there already knows when a page is over; the registries
        hang off it like the listeners do.
        """
        with self._targets_lock:
            if self._page_targets.get(page.target_id) is page:
                del self._page_targets[page.target_id]
            try:
                page.context.pages.remove(page)
            except ValueError:
                pass
        with self._sessions_ready:
            if self._sessions.get(page.target_id) == page.session:
                del self._sessions[page.target_id]
        self.forget(page.session)

    #: Context options that are ENGINE state, with the Juggler command and the
    #: field name each one travels in.
    #:
    #: ⛔ RECEIVING AN OPTION IS NOT APPLYING IT. These arrived in `params`,
    #: were stored on the dispatcher, and were handed back to the client in the
    #: initializer - so everything looked wired, and the client believed the
    #: context had them. Nothing ever reached the browser. The measurable
    #: consequence is a session that declares `timezone_id="America/New_York"`
    #: and whose pages report the host's zone, which is the
    #: `timezone_mismatch` signal this project exists to avoid, produced by the
    #: automation rather than by the proxy.
    #:
    #: ⛔ AND THE TIMEZONE IS NOT A DUPLICATE OF THE PREF. It looks like one -
    #: the profile already carries a zone - and the wrapper's own comment says
    #: why it is not: `juggler.timezone.override` goes through
    #: `JS::SetTimeZoneOverride`, which on Windows ICU silently falls back to
    #: the host zone for no-DST IANA names (America/Phoenix, Pacific/Honolulu).
    #: The per-realm path here works for every zone, which is why the wrapper
    #: passes it, and why dropping it would be a silent regression on exactly
    #: the zones nobody tests.
    ENGINE_OPTIONS = (
        ("locale", "Browser.setLocaleOverride", "locale"),
        # ⛔ KEPT, after being measured twice and nearly dropped once. Sending
        # it made every page creation time out, and the first reading was that
        # the command was the problem: the profile already carries the zone -
        # `build_launch_plan` writes `juggler.timezone.override` and calls it
        # the sole source - and a page with NO override reported
        # America/Phoenix and Pacific/Honolulu correctly, the two no-DST zones
        # whose breakage is the recorded reason the wrapper passes this option
        # at all. So the case for deleting it looked complete.
        #
        # ⛔ IT WAS THE WRONG CULPRIT. Driven by hand at the protocol level the
        # same command answers and the page announces its frame in 0.7 s. What
        # it actually did was shift the timing enough to lose a race this
        # server already had - see the event buffer in `BrowserDispatcher`.
        # Deleting it would have "fixed" the symptom, left the race for the
        # next unlucky machine, and quietly dropped a documented Playwright
        # option: a caller asking ONE context for a different zone would have
        # been ignored. That is not a smaller promise than the engine's, it is
        # a broken one.
        ("timezoneId", "Browser.setTimezoneOverride", "timezoneId"),
        ("colorScheme", "Browser.setColorScheme", "colorScheme"),
        ("reducedMotion", "Browser.setReducedMotion", "reducedMotion"),
        ("forcedColors", "Browser.setForcedColors", "forcedColors"),
        ("userAgent", "Browser.setUserAgentOverride", "userAgent"),
    )

    def op_new_context(self, params: Dict) -> Any:
        # ⛔ NO BOUND OF ITS OWN, on this or on any option below, for the
        # reason `op_new_page` gives (#321): Playwright's newContext carries no
        # timeout, and the first context of a session is created in the same
        # seconds after the launch when a loaded host answers slowest. Every
        # reply still ends: the engine answers, or the pipe closes and the
        # connection raises TargetClosedError at once.
        result = self.conn.send("Browser.createBrowserContext",
                                {"removeOnDetach": True}, timeout=None)
        context_id = result["browserContextId"]
        try:
            self._apply_context_options(context_id, params)
        except BaseException:
            self.conn.send("Browser.removeBrowserContext",
                           {"browserContextId": context_id}, timeout=None)
            raise
        context = BrowserContextDispatcher(self.server, self, params,
                                           context_id)
        self.contexts.append(context)
        self.emit("context", {"context": context.channel})
        return {"context": context.channel}

    def _apply_context_options(self, context_id: Optional[str], params: Dict) -> None:
        """Push the options the caller asked for into the engine.

        ⛔ BEFORE THE FIRST PAGE EXISTS, and that ordering is the whole point:
        these are defaults a new page INHERITS, so applying them after
        `newPage` would leave the first page - the only one most sessions ever
        open - without them.

        ⛔ AND `no-preference` IS SENT, NOT SKIPPED. It looks like an "unset"
        value and it is not: the client omits the field entirely when the
        caller said nothing, so the string only ever arrives because somebody
        asked for it by name. Treating it as absent would mean a context that
        explicitly asks to express no preference silently keeps whatever the
        profile declared - the one case where the caller was most explicit.
        """
        # ⛔ A CONTEXT WITH A PROXY OF ITS OWN IS A PAGE BEHIND ANOTHER EXIT, and its IPv6, zone, language, position and UDP verdict are that
        # exit's: the core decides them ONCE, here, before the first command about the context and so before its first page
        # (`own_proxy_context`: the exit of THAT proxy is measured once per endpoint in this browser, `Browser.setContextProxy` is
        # declared with it, and the zone, the language and the position the caller did not write are the exit's, decided by the
        # function the launch decides them with). What the caller wrote for the context wins; nothing is borrowed from the launch's
        # exit, and nothing is decided here a second time. The options below are the ones it hands back (a copy).
        own_proxy = None
        options = params
        if params.get("proxy"):
            try:
                own_proxy, options = own_proxy_context(params, self.udp_stun_servers, self.exit_cache, self.geo_seed)
            except (ValueError, GeoTimezoneError) as exc:
                raise ProtocolException(
                    "new_context(proxy=...) cannot be applied: %s" % exc)
        # `service_workers="block"` is the ENGINE's switch for this context
        # (`Browser.setServiceWorkersBlocked`, firefox-37). Playwright's own
        # server honours it with an init script that replaces
        # `navigator.serviceWorker.register` by a page function whose source
        # reads "blocked by Playwright", which any page can read back; the
        # engine-wide `dom.serviceWorkers.enabled=false` switches off request
        # interception with it. The engine blocks the worker's script load,
        # removes the context's saved registrations before replying, and keeps
        # every page request in front of `route()`.
        #
        # ⛔ NO PROBE OF THE ENGINE. The package pins one engine through the
        # core's seal, and that engine has the command; a build without it is
        # an engine mismatch, refused at launch, not a case to detect here by
        # reading the text of an error.
        if params.get("serviceWorkers") == "block":
            self._context_send("Browser.setServiceWorkersBlocked", {
                "browserContextId": context_id, "blocked": True})
        for name, command, field in self.ENGINE_OPTIONS:
            value = options.get(name)
            if value in (None, ""):
                continue
            # ⛔ "no-override" IS NOT A SCHEME, A MOTION OR A COLOUR MODE. The Go
            # client (and `new_context(color_scheme=None)` in the Python one)
            # sends it for a context that asks for nothing, and Playwright's own
            # server reads it as "no override". Passing it on made the engine
            # refuse the whole context (`Expected <root>.colorScheme to be one
            # of [dark, light, no-preference]`). Nothing is sent: the context
            # keeps the persona's declaration (`ui.systemUsesDarkTheme`), which
            # is what a context with no override is for. An explicit "dark",
            # "light" or "no-preference" still goes out, as before.
            if name in NO_OVERRIDE_OPTIONS and value == NO_OVERRIDE:
                continue
            if name == "locale":
                # ⛔ THE ENGINE TAKES A LANGUAGE LIST, NOT A TAG. The context's
                # locale becomes the BrowsingContext's LanguageOverride, which
                # is what navigator.languages is split from and what the
                # Accept-Language header is prepared from - the same field the
                # launch locale seeds with `juggler.locale.override`, the full
                # list invisible_core writes to `intl.accept_languages`. Sent
                # as the bare tag, a context asking for "de-DE" would report
                # navigator.languages == ["de-DE"], where a German Firefox
                # reports de-DE, de, en-US, en; and the default context, which
                # gets the launch locale through these same defaults, would
                # drop from the four-entry list the profile declared to one.
                # The list is the core's decision for that tag, and nothing
                # here derives it: `SessionLocale.of` applies the same table the
                # launch decision did, so the default context, which carries
                # that decision's primary, gets back the list the profile
                # declared. It refuses "auto": that is decided once, at launch,
                # from the egress, and this side does not know the proxy.
                value = SessionLocale.of(value).accept_languages
            self._context_send(command,
                           {"browserContextId": context_id, field: value})
        # ⛔ The rest of the option set, each one a lever that was arriving
        # and going nowhere. They are grouped here rather than spread through
        # the dispatcher because they share one property: the client sends them
        # ONCE, as context options, and never again - so a place that forgets
        # one is a feature that silently does not exist rather than one that
        # fails.
        # A context may carry its OWN proxy, and Playwright documents it as
        # overriding the browser-level one. Same refusal as the launch path:
        # a context whose proxy cannot be expressed must not come back usable.
        if own_proxy is not None:
            # ⛔ MEASURED BEFORE IT IS SENT (above, by the core). The exit of the proxy travels in this very command: `udp` (does its UDP
            # leave from the address of its TCP?) for a SOCKS5 proxy, without which the engine drops its UDP, and `v6` for every proxy
            # (whether its exit has IPv6), without which the engine reads an exit without IPv6. The STUN servers are the SESSION's, the
            # launch's own list. This is the ONE place a context's proxy is applied, for the sync and async clients and for a remote
            # one alike. A `udp` or `v6` key in what the caller wrote is not read.
            self._context_send("Browser.setContextProxy",
                           dict(own_proxy, browserContextId=context_id))
        headers = params.get("extraHTTPHeaders")
        if headers:
            self._context_send("Browser.setExtraHTTPHeaders",
                           {"browserContextId": context_id,
                            "headers": headers})
        if params.get("offline"):
            self._context_send("Browser.setOnlineOverride",
                           {"browserContextId": context_id,
                            "override": "offline"})
        geolocation = options.get("geolocation")
        if geolocation:
            self._context_send("Browser.setGeolocationOverride",
                           {"browserContextId": context_id,
                            "geolocation": geolocation})
        credentials = params.get("httpCredentials")
        if credentials:
            self._context_send("Browser.setHTTPCredentials",
                           {"browserContextId": context_id,
                            "credentials": credentials})
        if params.get("ignoreHTTPSErrors"):
            self._context_send("Browser.setIgnoreHTTPSErrors",
                           {"browserContextId": context_id,
                            "ignoreHTTPSErrors": True})
        if params.get("bypassCSP"):
            self._context_send("Browser.setBypassCSP",
                           {"browserContextId": context_id,
                            "bypassCSP": True})
        # ⛔ Inverted on purpose: Playwright says `javaScriptEnabled=False`,
        # Juggler says `javaScriptDisabled=True`. Passing one straight into the
        # other would turn scripting OFF for every default context, which is
        # the kind of inversion that looks like the site being broken.
        if params.get("javaScriptEnabled") is False:
            self._context_send("Browser.setJavaScriptDisabled",
                           {"browserContextId": context_id,
                            "javaScriptDisabled": True})
        if params.get("hasTouch"):
            self._context_send("Browser.setTouchOverride",
                           {"browserContextId": context_id,
                            "hasTouch": True})
        permissions = params.get("permissions")
        if permissions:
            # ⛔ `"*"` is the wildcard Juggler tests for by name
            # (`origin === '*' || page._url.startsWith(origin)` in
            # `TargetRegistry.js`). An empty string would ALSO match every url
            # through the `startsWith` half, which is exactly the kind of
            # accident that works until somebody tightens that condition.
            self._context_send("Browser.grantPermissions",
                           {"browserContextId": context_id, "origin": "*",
                            "permissions": _engine_permissions(permissions)})
        viewport = None if _context_has_no_viewport(params) else params.get("viewport")
        if viewport:
            # ⛔ `screen` is a SEPARATE option from `viewport` and rides in
            # the same command. Without it the page reports a screen the size
            # of its own window, which no real desktop has ever done and which
            # this project spends a pref on getting right.
            wanted: Dict[str, Any] = {"viewportSize": {
                "width": viewport["width"], "height": viewport["height"]}}
            # ⛔ ONE BIT: the size is the core's declaration for the main window, not the user's. The engine pins a tab to it either way;
            # a popup that names no size is pinned only to a size the user chose, as upstream does.
            if _viewport_is_declared(viewport):
                wanted["isDeclaredDefault"] = True
            screen = params.get("screen")
            if screen:
                wanted["screenSize"] = {"width": screen["width"],
                                        "height": screen["height"]}
            if params.get("deviceScaleFactor"):
                wanted["deviceScaleFactor"] = params["deviceScaleFactor"]
            if params.get("isMobile"):
                wanted["isMobile"] = True
            self._context_send("Browser.setDefaultViewport",
                           {"browserContextId": context_id,
                            "viewport": wanted})

        # ⛔ DOWNLOADS ARE OPT-IN IN THE ENGINE: Juggler intercepts one only
        # when the context has download options, so without this command a
        # click on a download link saved nothing, raised no `download` event
        # and left a `goto` to a file waiting for a navigation that never ends.
        # Upstream sets them at context creation (ffBrowser.ts): `accept` (the
        # default) saves to the browser's directory, `deny` cancels.
        self._context_send("Browser.setDownloadOptions", {
            "browserContextId": context_id,
            "downloadOptions": {
                "behavior": ("cancel" if params.get("acceptDownloads") == "deny"
                             else "saveToDisk"),
                "downloadsDir": self._downloads_dir(context_id)}})

    def _downloads_dir(self, context_id: Optional[str]) -> str:
        """The directory this context's downloads land in, under one root that
        is the session's own and goes with it (as the profile's temp does)."""
        root = self._downloads_root
        if root is None:
            import shutil
            root = self._downloads_root = tempfile.mkdtemp(prefix="invpw-downloads-")
            self.server.after_reapers(
                lambda: shutil.rmtree(root, ignore_errors=True))
        path = os.path.join(root, context_id or "default")
        os.makedirs(path, exist_ok=True)
        return path

    def _on_download_created(self, params: Dict) -> None:
        context = next((c for c in self.contexts
                        if c.context_id == params.get("browserContextId")), None)
        target = params.get("pageTargetId")
        with self._targets_lock:
            announced = self._page_targets.get(target)
            adoption = self._adoptions.get(target)
            # The page whose frame the download came from: announced, or built and waiting for its Page.ready.
            page = announced or (adoption.page if adoption is not None else None)
            # ⛔ THE PAGE THE DOWNLOAD IS REPORTED ON. A download that starts in a new tab (a `target=_blank` link or a `window.open` to a
            # `Content-Disposition: attachment`) comes from a tab the client has not been told of: the tab waits for a Page.ready that never
            # comes and is closed by the engine at once. Playwright reports it on the OPENER in that case (ffBrowser._onDownloadCreated:
            # "if it's a new window download, report it on the pop-up's opener"); looking only among the announced pages, as this did,
            # lost the download altogether.
            origin = announced or (adoption.opener if adoption is not None else self._gone_openers.get(target))
        # Popped BEFORE the context check: a download of a context that is gone leaves no artifact to finish, and its
        # early entry would stay in the dict for the life of the browser.
        early = self._finished_early.pop(params["uuid"], _NOT_FINISHED_EARLY)
        if early is _NOT_FINISHED_EARLY:
            self._download_contexts[params["uuid"]] = params.get("browserContextId")
        if context is None:
            return
        directory = self._downloads_dir(params.get("browserContextId"))
        artifact = ArtifactDispatcher(self.server, context, params["uuid"],
                                      os.path.join(directory, params["uuid"]))
        self._artifacts[params["uuid"]] = artifact
        if page is not None or origin is not None:
            # ⛔ THE ENGINE ENDS A NAVIGATION THAT BECAME A DOWNLOAD WITH NO
            # EVENT AT ALL (no navigationCommitted, no navigationAborted), so
            # a `goto` or a click waiting on it waited out its timeout.
            # Upstream's server ends it here, on the download announcement
            # (ffBrowser.ts: frameAbortedNavigation(frameId, 'Download is
            # starting')); the lifecycle is fed the same abort. A frame whose
            # current navigation already committed is left alone: the
            # download came from a click or a script, not from a load.
            frame = page.lifecycle.frame(params.get("frameId")) if page is not None else None
            if (frame is not None and frame.navigation
                    and frame.navigation not in frame.aborted
                    and not any(c[1] == frame.navigation
                                for c in frame._commits)):
                page.lifecycle._on_event("Page.navigationAborted", {
                    "frameId": frame.id, "navigationId": frame.navigation,
                    "errorText": "Download is starting"})
            if origin is not None:
                payload = {"url": params.get("url") or "",
                           "suggestedFilename": params.get("suggestedFileName") or "",
                           "artifact": artifact.channel}
                deferred = False
                with self._targets_lock:
                    # ⛔ AFTER THE `page` EVENT OF THE TAB, NOT BEFORE IT. The download of a tab that is not announced yet is said on its
                    # opener, and the tab is announced a few milliseconds after the engine says the download (the adoption thread announces
                    # it when the tab goes away): said at once, the client got the download first and the popup after, the order the
                    # other way round from Playwright's, and a client that reads the popup the moment the download arrives found none
                    # on a loaded machine.
                    if announced is None and adoption is not None and self._adoptions.get(target) is adoption:
                        adoption.downloads.append((origin, payload))
                        deferred = True
                if not deferred:
                    origin.emit("download", payload)
        if early is not _NOT_FINISHED_EARLY:
            artifact.report_finished(early)

    def _on_download_finished(self, params: Dict) -> None:
        uuid = params.get("uuid")
        error = params.get("error") or ("canceled" if params.get("canceled") else None)
        announced = uuid in self._download_contexts
        self._download_contexts.pop(uuid, None)
        artifact = self._artifacts.get(uuid)
        if artifact is not None:
            artifact.report_finished(error)
        elif not announced:
            # Not announced yet: kept for its announcement. ⛔ BOUNDED: the engine says a download's creation before its
            # end on one connection, so an entry can only wait for the handling of the event before it; one whose
            # announcement never comes (a uuid the engine never announced) is dropped once newer ones push it out,
            # instead of staying for the life of the browser.
            self._finished_early[uuid] = error
            while len(self._finished_early) > _EARLY_FINISHES_KEPT:
                self._finished_early.pop(next(iter(self._finished_early)))
        # else: announced, and its artifact is gone (its context was already closed, or the client released it):
        # nobody can read this finish, so nothing is kept.

    def _forget_downloads_of(self, context_id: Optional[str]) -> None:
        """The end of a context: the downloads it announced and that never finished are forgotten with it."""
        for uuid in [u for u, c in self._download_contexts.items() if c == context_id]:
            self._download_contexts.pop(uuid, None)

    def _context_send(self, command: str, params: Dict) -> Any:
        """A `Browser.*` command about one context. The literal dicts above
        carry `browserContextId` with the id, or with None for the default
        context; `_address` turns None into the absence Juggler reads.

        Without a bound of its own, as `op_new_context` says: until 0.34.0 each
        option had 10 s, shorter than anything the caller of newContext
        waits."""
        return self.conn.send(command,
                              _address(params.get("browserContextId"), params),
                              timeout=None)

    def op_default_context(self, params: Dict) -> Any:
        """The context whose state IS the profile's: userContextId 0, the one
        `launchPersistentContext` promises.

        ⛔ UNTIL 0.12.0 THE PERSISTENT PATH HANDED BACK `op_new_context`, AND A
        `profile_dir=` KEPT NOTHING. `Browser.createBrowserContext` makes a
        container, a fresh userContextId, and Juggler's `destroy()` calls
        `ContextualIdentityService.remove` on it, which deletes the container's
        cookies and storage together with the identity. Every cookie and every
        localStorage entry a session wrote lived in a container that died with
        the session: `cookies.sqlite` in the profile stayed at zero rows, and
        the second session of the same profile started logged out. Measured
        2026-09-05 against the published 0.12.0, cookies and localStorage both,
        while the docs promised "logging in once instead of every run".

        Upstream's persistent context is the DEFAULT one, addressed by omitting
        `browserContextId`. That is what this returns, with the same options
        applied the same way.
        """
        self._apply_context_options(None, params)
        context = BrowserContextDispatcher(self.server, self, params, None)
        self.contexts.append(context)
        self.emit("context", {"context": context.channel})
        return {"context": context.channel}

    def op_new_page(self, params: Dict) -> Any:
        params = dict(params)
        number = params.pop("pageNumber", None)
        context = self.op_new_context(params)
        guid = context["context"]["guid"]
        return self.server.object(guid).op_new_page({"pageNumber": number})

    def op_close(self, params: Dict) -> Any:
        try:
            self.conn.close()
        except Exception:
            pass
        self.emit("close")
        self.dispose()
        return None


class BrowserTypeDispatcher(Dispatcher):
    TYPE = "BrowserType"
    #: The class `launch` builds; None means `BrowserDispatcher`. A subclass
    #: names its own: `remote.py` serves ONE browser to many clients, and its
    #: `close` must not end the browser.
    browser_class: Any = None
    METHODS = {"launch": "op_launch",
        "launchPersistentContext": "op_launch_persistent",
               }

    def __init__(self, server, executable_path: str = "") -> None:
        super().__init__(server, None,
                         {"executablePath": executable_path,
                          "name": "firefox"})

    def op_launch_persistent(self, params: Dict) -> Any:
        """A browser whose profile SURVIVES the session, plus its context.

        ⛔ THE PROFILE IS THE CALLER'S AND IS NOT WIPED. `launch()` makes a
        throwaway directory; here the caller names one they intend to reuse, so
        writing `user.js` into it on every launch is correct - the prefs must be
        re-applied - but deleting anything in it is not.

        ⛔ BOTH COME BACK, AND THE LINE THAT USED TO BE HERE SAID OTHERWISE.
        It read "the CONTEXT comes back, NOT the browser ... `_browser_type.py`
        reads `context` from the answer". The client reads BOTH: `result
        ["browser"]` first, to attach it to the browser type, and then
        `result["context"]`. Returning only the context raised `KeyError:
        'browser'` on every `profile_dir=` session - measured 2026-08-30
        against the published 0.8.0, so it shipped.

        It is this project's most repeated defect, in its purest form: the
        assertion was written against the COMMENT rather than against the code
        it describes, and no test opened a persistent context to find out.
        """
        directory = params.get("userDataDir")
        if not directory:
            raise ProtocolException(
                "launch_persistent_context() needs a userDataDir: without one "
                "it is just launch(), and the profile it is supposed to keep "
                "would be a temporary directory")
        browser_channel = self.op_launch(dict(params, userDataDir=directory))
        browser = self.server.object(browser_channel["browser"]["guid"])
        try:
            context = browser.op_default_context(params)["context"]
        except BaseException:
            browser.op_close({})
            raise
        return {"browser": browser_channel["browser"],
                "context": context}

    def op_launch(self, params: Dict) -> Any:
        executable = params.get("executablePath")
        if not executable:
            raise ProtocolException(
                "launch needs an executablePath: invisible_playwright pins its "
                "own engine and never downloads one at launch time")
        # ⛔ A NAMED ENVIRONMENT IS THE WHOLE ENVIRONMENT; NAMING NOTHING MEANS
        # INHERIT. Two facts, one per half, and each was learned the hard way.
        #
        # Naming nothing: a bare `pw.firefox.launch()` names no variables (the
        # client sends no `env`, or an empty list). Taking that literally once
        # meant launching Firefox with an environment of exactly nothing: no
        # `SYSTEMROOT`, no `PATH`, no `TEMP`. The browser starts, the protocol
        # works, `about:blank` and `data:` URLs load - and every HTTP
        # navigation comes back `Page.navigationAborted` with
        # `NS_ERROR_OUT_OF_MEMORY`, an error that names neither the cause nor
        # the environment. Invisible to everything on the product path, which
        # always names a full environment; it surfaced the first time a gate
        # ran on this transport with a bare launch.
        #
        # Naming something: until 0.25.1 the named variables were ADDED onto
        # this process's environment, so a variable the caller had REMOVED
        # came back from `os.environ`. `_session.build_env` composes the full
        # environment and drops what the session's hidden surface names with
        # `None` (the Wayland variables an Xvfb session must not carry); with
        # the merge, the hidden Firefox was born with `WAYLAND_DISPLAY` anyway
        # (measured 2026-09-21, 0.25.0 from the index, `/proc/<pid>/environ`).
        # Only `GDK_BACKEND=x11` kept it off the real desktop. The driver's
        # semantics are the same as this: a given `env` is the environment the
        # browser gets, not a patch on top of the driver's own.
        # ⛔ WHO MAKES THE PROFILE TAKES IT AWAY - AND ONLY THAT ONE. The
        # caller's `userDataDir` is theirs and survives the session by
        # definition; a directory we invented is ours and must not. The
        # browser's temporary directory is always ours. Both are
        # `SessionFiles`, the core's one account of a session's directories,
        # whose `remove()` ends the browser's children first (B223, B267).
        #
        # ⛔ REGISTERED THE MOMENT THEY EXIST, and after the hooks, not as one:
        # a launch that fails, or a proxy the engine refuses, returns through a
        # raise, and until B223 the removal was registered only after both, so
        # those sessions kept their profile. `after_shutdown` runs once
        # `conn.close` has waited for the browser to exit.
        launch_prefs, session_env = session_for_launch(
            params.get("firefoxUserPrefs") or {}, executable, params.get("proxy"))
        # Read BEFORE `take_session_motion` takes it out: it never reaches the profile.
        udp_stun_servers = session_udp_stun_servers(launch_prefs)
        launch_exit = session_exit(launch_prefs)
        geo_seed = session_geo_seed(launch_prefs)
        environment = _launch_environment(params.get("env"))
        named = {e["name"] for e in params.get("env") or []}
        environment.update({k: v for k, v in session_env.items() if k not in named})
        files = SessionFiles(params.get("userDataDir"), environment)
        # ⛔ WITH A CORE THAT GIVES THE LAUNCH A REAPER the removal is handed to it once `conn.close` has returned (see
        # `_reaped`); without one it runs here, after the hooks, as before.
        session_token = getattr(getattr(files, "token", None), "value", "")
        removal = SessionRemoval(files.remove, session_token)
        self.server.note_session_token(session_token)
        self.server.after_shutdown(removal.after_shutdown)
        env, profile = files.env, files.profile
        # ⛔ THE TYPING SEED TRAVELS IN THE PREFS AND IS TAKEN OUT AGAIN HERE,
        # before a single byte reaches the profile.
        #
        # It rides here because the launcher already composes this dict in full
        # and this method already receives it, so nothing new has to be
        # plumbed. It comes back OUT because it is not a browser preference:
        # the engine never reads it, and leaving it in `user.js` would write a
        # session identifier onto disk for no reader at all.
        #
        # ⛔ And the namespace is deliberately NOT `stealthfox.*`. That prefix
        # means "the patched binary reads this", and a reader who found a
        # typing key under it would go looking in C++ for something that is
        # answered in Python.
        pointer_draws = session_draws_pointer(launch_prefs)
        prefs, session_seed, motion_budget_s = take_session_motion(launch_prefs)
        # The keyboard the session decided, out of the prefs before the
        # profile sees them; without it, the language alone decides.
        keyboard_layout = prefs.pop(KEYBOARD_LAYOUT_PREF, None) or profiles_pref(
            prefs.get("intl.accept_languages") or "")
        # The security state is placed in the profile by this one call, FOR THE ENGINE THIS LAUNCH RUNS: a generation is tied to its
        # build id, so the core is told which binary it is (`engine=`). `engine_argv` is NOT passed: the line this launch runs is
        # headed or headless, with `-juggler-pipe` and the caller's `args`, none of which a generation may use (it is its own
        # headless run on a work profile); the core's default line for the engine is the right one.
        write_user_js(profile, prefs, engine=executable)
        # ⛔ THE CALLER'S TIMEOUT, not ours. `launch(timeout=)` is a
        # documented option and this server ignored it, so a caller who
        # shortened it waited the full built-in 60 s anyway - and one who
        # LENGTHENED it, on a slow machine or a cold disk, was cut off at 60
        # regardless. Milliseconds on the wire, seconds here; `0` means "no
        # limit" in Playwright, which is the one value that must not become a
        # zero-second deadline: it is no deadline (until 0.34.0 it became the
        # built-in 60 s).
        #
        # ⛔ AND IT BOUNDS THE WHOLE STARTUP, readiness, proxy and
        # `Browser.enable` alike: the core's `launch` keeps the deadline and
        # `Connection.startup_send` spends what is left of it. Until 0.34.0
        # only the readiness wait had it, and the two commands after it had
        # 10 s and 30 s of their own: on the firefox-41 gate, Linux under
        # load, the proxy command went unanswered for 10 s and the launch
        # failed with "the engine refused the proxy" while the caller's 60 s
        # still had time. A startup past the deadline is a `ReplyTimeout`,
        # which is a TimeoutError and reaches the client as Playwright's.
        ready = _caller_timeout(params, default_ms=60000)
        # ⛔ PARSED BEFORE THE BROWSER STARTS, so a proxy we cannot express
        # refuses the launch instead of leaving a process running without one.
        proxy = None
        if params.get("proxy"):
            try:
                # The measure is the one the launch's geo step made for this proxy, handed here in the prefs (nothing is
                # asked of the network here, and nothing is remembered): `unmeasured` when there is none, never a claimed
                # `coherent`.
                proxy = launch_proxy_command(
                    params["proxy"], udp_exit=launch_exit.udp_verdict if launch_exit is not None else None)
            except ValueError as exc:
                raise ProtocolException("launch(proxy=...) cannot be applied: "
                                        "%s" % exc)
        # ⛔ THE PROXY IS SET BY THE CORE'S `launch`, before any page exists,
        # and a proxy the engine refuses closes the browser there: the driver
        # once accepted `proxy=` and dropped it, and a page went out on the
        # host address while the session's timezone and locale
        # had been resolved THROUGH the proxy (2026-08-30). Until
        # 0.34.0 this method sent the command itself, as Selenium's and
        # Puppeteer's launch did, each with the same fixed 10 s.
        conn = juggler.launch(executable, profile,
                              headless=bool(params.get("headless", True)),
                              env=env, argv_extra=params.get("args") or [],
                              ready_timeout=ready, proxy=proxy)
        self.server.on_shutdown(lambda: removal.close(conn))
        # ⛔ A LAUNCH THAT FAILS FROM HERE ON CLOSES THE BROWSER IT STARTED.
        # A browser that is running and was never handed to the caller is one
        # nobody will close before the server shuts down.
        try:
            version = read_version(executable)
            browser = (self.browser_class or BrowserDispatcher)(
                self.server, self, conn, version, session_seed=session_seed,
                motion_budget_s=motion_budget_s,
                service_workers_enabled=prefs.get(
                    "dom.serviceWorkers.enabled") is not False,
                # The persona's keyboard: the one a Windows install gives the
                # session's language in its country (German in Switzerland
                # types on the Swiss keyboard).
                layout=keyboard_layout, pointer_draws=pointer_draws,
                udp_stun_servers=udp_stun_servers, geo_seed=geo_seed)
        except BaseException:
            conn.close()
            raise
        # The exit the launch's geo step measured for the session's proxy is the browser's first one, as the core's `launch` keeps it
        # (`launch(exit=)`): a context given the same endpoint does not measure it again and shows the same exit.
        if params.get("proxy") and launch_exit is not None:
            browser.exit_cache.remember(params["proxy"], launch_exit)
        browser.engine_dir = os.path.dirname(str(executable))
        return {"browser": browser.channel}








# ── the root ────────────────────────────────────────────────────────────────
class PlaywrightDispatcher(Dispatcher):
    TYPE = "Playwright"
    METHODS = {}


class LocalUtilsDispatcher(Dispatcher):
    TYPE = "LocalUtils"
    METHODS = {"addStackToTracingNoReply": "op_noop",
               "traceDiscarded": "op_noop"}

    def __init__(self, server) -> None:
        super().__init__(server, None, {"deviceDescriptors": []},
                         guid="localUtils")

    def op_noop(self, params: Dict) -> Any:
        return None


class JugglerServer(Server):
    """The whole Playwright protocol, answered in this process."""

    def object(self, guid: str) -> Dispatcher:
        obj = self._objects.get(guid)
        if obj is None:
            raise ProtocolException("no object %r" % guid)
        return obj

    #: ⛔ DECLARED like every other table, so the inventory that reads this
    #: file can SEE it. `initialize` is the only method the root answers and it
    #: was implemented from the first day, but it lived in an `if` inside
    #: `handle_root` - so the tool that derives coverage from the METHODS
    #: tables reported it as missing, and the count was wrong by one in the
    #: direction that makes you write code twice.
    METHODS = {"initialize": "op_initialize"}

    def stage_upload(self, payload: Dict) -> str:
        """A `setInputFiles` payload written to a file, and that file's path.

        Each payload gets a folder of its own, so the file keeps exactly the
        name the caller gave it - that is the `File.name` the page reads -
        and two payloads with the same name do not overwrite each other. The
        name is reduced to its last component: a payload is content, and its
        name must not choose where on this machine the content is written.

        ⛔ THE FILES LIVE AS LONG AS THE SESSION, not as long as the call. A
        page reads an uploaded file when it SUBMITS it, which can be minutes
        after `set_input_files` returned; removing it at the end of the call
        would leave the input holding a file that no longer exists.
        """
        name = os.path.basename((payload.get("name") or "").replace("\\", "/"))
        if not name:
            raise ProtocolException(
                "a file payload needs a name: the page reads it as File.name")
        path = os.path.join(tempfile.mkdtemp(dir=self.upload_root()), name)
        with open(path, "wb") as out:
            out.write(base64.b64decode(payload.get("buffer") or ""))
        return path

    #: Guards the making of the upload area: two uploads that arrive together on a new session must find ONE folder.
    _upload_lock = threading.Lock()

    def upload_root(self) -> str:
        """The folder this session stages every uploaded file in (a payload, a stream of `createTempFiles`), made on first use and removed with the session.

        ONE AREA, ONE OWNER OF ITS END: `after_reapers` removes it when the session ends. What a context made inside it (the folder of a
        `createTempFiles` call) it removes itself, when it closes (`BrowserContextDispatcher.released`).
        """
        with self._upload_lock:
            root = getattr(self, "_upload_root", None)
            if root is None:
                root = tempfile.mkdtemp(prefix="invisible_upload_")
                self._upload_root = root
                self.after_reapers(lambda: self._remove_upload_root(root))
            return root

    def _remove_upload_root(self, root: str) -> None:
        """The end of the session: the files a client was still copying are closed first (a Windows folder with an open file in it does not go)."""
        with self._lock:
            streams = [o for o in self._objects.values() if isinstance(o, WritableStreamDispatcher)]
        for stream in streams:
            stream.release_file()
        remove_profile(root)

    def handle_root(self, method: str, params: Dict) -> Any:
        name = self.METHODS.get(method)
        if name is None:
            raise ProtocolException(
                "the root only answers %s, not %r"
                % (", ".join(sorted(self.METHODS)), method))
        return getattr(self, name)(params)

    def op_initialize(self, params: Dict) -> Any:
        # ⛔ The order below is the recorded one: BrowserType, then LocalUtils,
        # then Playwright naming both. Announcing Playwright first would name
        # two guids the client has never seen.
        browser_type = BrowserTypeDispatcher(self)
        utils = LocalUtilsDispatcher(self)
        playwright = PlaywrightDispatcher(
            self, None, {"firefox": browser_type.channel,
                         "utils": utils.channel},
            guid="Playwright")
        return {"playwright": playwright.channel}








