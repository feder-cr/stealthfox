"""Constructor-parity tests for the async ``InvisiblePlaywright``.

The async API mirrors the sync launcher (same prefs pipeline, same
profile generation, same proxy handling). The only async-specific
surface is ``__aenter__`` / ``__aexit__`` and an awaitable ``new_page``
patch - both require a real Firefox binary to exercise meaningfully and
are covered by the sync E2E tests via parity arguments.

What we test here without launching a browser: the constructor builds
the same eager Profile, clamps the seed identically, and surfaces pin
validation errors at construction time. These guards keep the async
class from silently drifting away from the sync class as features land.
"""
from __future__ import annotations

import pytest

from invisible_playwright.async_api import InvisiblePlaywright as AsyncIP
from invisible_playwright.launcher import InvisiblePlaywright as SyncIP


@pytest.mark.unit
def test_async_explicit_seed_is_stored():
    ip = AsyncIP(seed=42)
    assert ip.seed == 42


@pytest.mark.unit
def test_async_random_seed_is_positive_int31():
    """Same int31 contract as sync: the C++ side rejects ``seed <= 0`` and
    a 32-bit value risks the high bit looking negative."""
    ip = AsyncIP()
    assert isinstance(ip.seed, int)
    assert 0 < ip.seed < 2**31


@pytest.mark.unit
def test_async_random_seed_varies_across_instances():
    seeds = {AsyncIP().seed for _ in range(5)}
    assert len(seeds) > 1


@pytest.mark.unit
def test_async_profile_built_eagerly_in_constructor():
    """Pin validation must fire before ``__aenter__`` - otherwise a user
    only learns their pin is wrong when the browser launch starts."""
    ip = AsyncIP(seed=42)
    assert ip._profile is not None
    assert ip._profile.seed == 42


@pytest.mark.unit
def test_async_invalid_pin_raises_in_constructor():
    with pytest.raises(ValueError):
        AsyncIP(seed=42, pin={"not_a_real_field": 1})


@pytest.mark.unit
def test_async_and_sync_share_seed_for_same_input():
    """Same seed → identical Profile across the two APIs. Both lean on
    ``generate_profile(seed)``; if they diverge it means one of them
    started doing extra sampling."""
    seed = 12345
    a = AsyncIP(seed=seed)
    s = SyncIP(seed=seed)
    assert a._profile == s._profile


@pytest.mark.unit
def test_async_seed_coerced_from_float():
    """``int(seed)`` truncation - matches sync clamping behaviour."""
    ip = AsyncIP(seed=42.9)
    assert ip.seed == 42


@pytest.mark.unit
def test_async_default_context_kwargs_match_sync():
    """The two ``_default_context_kwargs`` implementations must produce
    the same dict for the same inputs. Guards against the async copy
    drifting away when sync adds new keys."""
    a = AsyncIP(seed=42, timezone="America/New_York", locale="de-DE")
    s = SyncIP(seed=42, timezone="America/New_York", locale="de-DE")
    assert a._default_context_kwargs() == s._default_context_kwargs()


# ── parity with the sync launcher, driven rather than declared ───────────────

def test_the_async_api_stamps_the_session_token_into_the_browser_env(declared_engine):
    """The gap that shipped a "fixed" leak to half the users.

    The Windows process-leak fix went into 0.4.0 and was described as fixed. It
    reached the sync launcher only: this module did not import _reaper at all,
    so the browser tree was never marked, could never be found, and a killed
    runner left eight to twelve browsers behind for every async user. Nothing
    was red - no test enters this context manager, and the file's own docstring
    claimed parity while testing the constructor.

    Asserted on the env the browser would actually receive, because that is the
    only thing the guard can key on.
    """
    from invisible_core import process as core_process
    from invisible_playwright.async_api import InvisiblePlaywright as Async

    from _lab_egress import an_exit

    session = Async(seed=42)
    session._exit = an_exit()
    session._session_token = core_process.SessionToken.mint()
    env = session._build_env({})
    assert env.get(core_process.TOKEN_VAR) == session._session_token.value, (
        "the async API does not stamp INVPW_SESSION_TOKEN, so the reaper can "
        "never identify its browser tree")


def test_both_apis_declare_the_same_lifetime_machinery():
    """Structural parity, so the next feature cannot land on one side only.

    This is deliberately about NAMES, not behaviour: the behaviour is covered
    by test_reaper.py, and what failed here was that one module simply never
    grew the attributes. A test comparing outputs would have passed on two
    objects that share nothing.
    """
    from invisible_playwright import async_api, launcher

    # DERIVED from the sync class, not from a list written here. The version
    # that let the leak through looped over a hardcoded three-name tuple, so it
    # could only ever catch the bug that had already happened and was blind by
    # construction to the fourth feature landing on one side. Three real
    # divergences existed: the process-leak fix (sync only, shipped as fixed),
    # a documented env var (async only, since retired), and _build_prefs
    # (a method on one side, twenty inline lines on the other).
    #
    # Sync-only members, each with its reason. Anything not listed must exist
    # on both - that is the whole mechanism.
    sync_only = {
        # A pass-through returning self._default_context_kwargs(), kept because
        # three tests pin the persistent-context surface through it. The async
        # class calls _default_context_kwargs directly, i.e. the same values.
        "_persistent_context_kwargs",
    }
    sync = {n for n in dir(launcher.InvisiblePlaywright(seed=1))
            if not n.startswith("__")}
    asyn = {n for n in dir(async_api.InvisiblePlaywright(seed=1))
            if not n.startswith("__")}

    missing = sorted(sync - asyn - sync_only)
    assert not missing, (
        f"the async API is missing {missing}, which the sync API has. Whichever "
        f"entry point a user picked would decide whether they get it - add it "
        f"there, or add it to sync_only with the reason")

    stray = sorted(asyn - sync)
    assert not stray, (
        f"the async API has {stray} and the sync one does not. Drift is drift "
        f"in both directions")


def test_both_entry_points_refuse_the_retired_variable():
    """The retired `INVPW_TRUE_HEADLESS` is refused the same way on both entry points.

    It was honoured by the async class alone, so the same variable worked or
    did not depending on whether the caller wrote `with` or `async with`. It is
    retired now and refused at launch (the behaviour is run in
    `test_the_retired_true_headless_variable_is_refused.py`). This test pins
    where the refusal lives: both classes call the one function in `_session`
    and read no environment variable themselves, so the two cannot drift again.
    Reading the source is deliberate: it catches the omission where it is made.
    """
    import inspect
    import pathlib
    import re

    from invisible_playwright import _session, async_api, launcher

    pattern = re.compile(r'"(INVPW_[A-Z_]+|STEALTHFOX_[A-Z_]+)"')

    def env_names(module):
        src = pathlib.Path(module.__file__).read_text(encoding="utf-8")
        return set(pattern.findall(src))

    # The rule is stronger than "the two sets match", and deliberately so. The
    # first version of this test compared launcher's set against async_api's,
    # crediting anything found in `_session` to BOTH - which meant a variable
    # read directly in one class was masked by the shared module also naming
    # it, and the mutation that puts INVPW_TRUE_HEADLESS back into async_api
    # alone SURVIVED. Neither class may name one at all.
    for module, entry in ((launcher, "__enter__"), (async_api, "__aenter__")):
        body = inspect.getsource(getattr(module.InvisiblePlaywright, entry))
        assert "_session.refuse_retired_true_headless()" in body, (
            f"{module.__name__}.{entry} does not refuse the retired variable")
    stray = {m.__name__.rsplit(".", 1)[-1]: sorted(env_names(m))
             for m in (launcher, async_api) if env_names(m)}
    assert not stray, (
        f"environment variables are read inside the entry-point classes: "
        f"{stray}. Every one belongs in `_session`, which is what makes it "
        f"impossible for a documented knob to work on one API and not the "
        f"other - the retired `INVPW_TRUE_HEADLESS` did exactly that for weeks")
    assert env_names(_session), "_session names no environment variable at all"


def test_the_async_teardown_reaps():
    """`__aexit__` must reap, not merely close.

    Driven through the real `_teardown` with a recording guard: every close
    step is individually wrapped in `except: pass`, so a browser that refuses
    to close is swallowed - the reap is the only thing left that can act.
    """
    import asyncio

    from invisible_core import process as core_process
    from invisible_playwright.async_api import InvisiblePlaywright as Async

    reaped = []

    class Recording(core_process.NullGuard):
        def reap(self, token, *, timeout: float = 5.0) -> int:
            reaped.append(token.value)
            return 0

    session = Async(seed=7)
    session._session_token = core_process.SessionToken.mint()
    session._lifetime_guard = Recording()
    expected = session._session_token.value

    asyncio.run(session._teardown())
    assert reaped == [expected], (
        "async teardown did not reap the session's tree")


def test_a_cancelled_teardown_still_reaps_and_still_cancels():
    """A cancellation must not be able to leave a browser behind.

    ⛔ THE BUG THIS PINS IS A TYPE-HIERARCHY ONE, invisible by reading the
    happy path: `asyncio.CancelledError` inherits from `BaseException`, NOT
    from `Exception`, so the `except Exception` guarding each close step does
    not catch it. Cancel the task running `_teardown` and it escapes at the
    first `await` - every later step is skipped, including the reap, and what
    survives is a browser nobody closes. This project has measured that orphan
    twice already: 88 stray firefox processes in one session, and 7,308
    leftover profile directories accumulated over seven months.

    Reported from outside as #104 (DatGuy1) against the published `main`.

    Two assertions, because half the fix would pass with one: the teardown
    must FINISH (so the reap happens), and the cancellation must still
    PROPAGATE afterwards - swallowing it would be its own bug, leaving the
    caller believing a cancelled task completed normally.
    """
    import asyncio

    from invisible_core import process as core_process
    from invisible_playwright.async_api import InvisiblePlaywright as Async

    reaped = []

    class Recording(core_process.NullGuard):
        def reap(self, token, *, timeout: float = 5.0) -> int:
            reaped.append(token.value)
            return 0

    class CancellingContext:
        """Stands in for a browser whose close() is cancelled mid-flight."""

        async def close(self) -> None:
            raise asyncio.CancelledError()

    closed_after = []

    class LaterBrowser:
        """The step AFTER the cancelled one. It must still run."""

        async def close(self) -> None:
            closed_after.append(True)

    session = Async(seed=7)
    session._session_token = core_process.SessionToken.mint()
    session._lifetime_guard = Recording()
    session._persistent_context = CancellingContext()
    session._browser = LaterBrowser()
    expected = session._session_token.value

    async def run():
        await session._teardown()

    raised = None
    try:
        asyncio.run(run())
    except asyncio.CancelledError as stop:
        raised = stop

    assert closed_after == [True], (
        "the step after the cancelled one was skipped: a CancelledError "
        "escaped the close loop, which is exactly the leak #104 reported")
    assert reaped == [expected], (
        "the reap did not run on a cancelled teardown, so a browser that "
        "outlives the session has nothing left to kill it")
    assert raised is not None, (
        "the cancellation was swallowed: the caller would believe a cancelled "
        "task finished normally")


def test_the_async_teardown_leaves_the_final_reap_to_the_reaper_of_the_launch():
    """With a reaper (the core's) the last reap of `_teardown` runs after it, not at once: at once it ended the sender of the
    shutdown pings. Without one (every test above) it is immediate."""
    import asyncio

    from invisible_core import process as core_process
    from invisible_playwright._juggler import _reaped
    from invisible_playwright.async_api import InvisiblePlaywright as Async

    reaped = []

    class Recording(core_process.NullGuard):
        def reap(self, token, *, timeout: float = 5.0) -> int:
            reaped.append(token.value)
            return 0

    class Reaper:
        steps = []
        finished = False

        def then(self, step):
            self.steps.append(step)

    session = Async(seed=7)
    session._session_token = core_process.SessionToken.mint()
    session._lifetime_guard = Recording()
    expected = session._session_token.value
    reaper = Reaper()
    _reaped._reapers[expected] = [reaper]
    try:
        asyncio.run(session._teardown())
        assert reaped == [], "the teardown reaped at once and did not leave it to the reaper"
        for step in reaper.steps:
            step()
        assert reaped == [expected]
    finally:
        _reaped._reapers.pop(expected, None)
