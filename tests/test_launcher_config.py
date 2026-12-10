"""Launcher helpers that don't require launching the actual browser."""
import pytest

from invisible_core import generate_profile

# ⛔ FROM THE CORE, not through `launcher`. Until 2026-08-29 these three
# arrived here because the launcher IMPORTED them, not because they were its
# own: an accidental re-export, which only became visible when those imports
# turned unused in there and were removed. An import is not unused merely
# because the file holding it does not use it - another module can be reaching
# a name THROUGH it, and no single-file analysis can see that.
from invisible_core import constants as _constants
from invisible_core.constants import (TASKBAR_PX as _TASKBAR_H,
                                      WINDOW_FRAME_BY_DPR as _FRAMES)
from invisible_playwright.launcher import InvisiblePlaywright


def test_chrome_offsets_are_positive_ints():
    """These pad the spoofed viewport to fit inside the spoofed screen.

    The assertion used to be `> 0` on all three, with a docstring reasoning
    that "any zero/negative value would let viewport bleed past screen
    bounds". The reasoning is wrong and it froze a fabricated number: a
    viewport exactly as wide as the screen is exactly in bounds, not past
    them, and a real Firefox has no horizontal chrome at all. Measured
    against stock 151 on 2026-08-09, `outerWidth - innerWidth` is 0 there
    while we answered 14.

    So the invariant is the one the docstring was reaching for - the derived
    viewport fits inside the screen - and the offsets are merely
    non-negative.
    """
    assert _TASKBAR_H > 0
    for frame in _FRAMES.values():
        # the bar: from the panel via declared_maximized_ui (core with ui_normal/ui_compact), the frame's field on the older pinned core
        bar = (_constants.declared_maximized_ui(frame, 1000) if hasattr(_constants, "declared_maximized_ui")
               else frame.maximized_ui)
        assert frame.border >= 0 and bar > 0 and frame.popup_ui > 0

    for seed in range(40):
        p = generate_profile(seed)
        width, height = p.screen.viewport
        assert 0 < width <= p.screen.css_width
        assert 0 < height <= p.screen.css_height - p.screen.taskbar_px


def test_invisible_playwright_constructs_without_launching():
    """The class should be instantiable for inspection without entering
    the context manager (which would try to download the binary)."""
    obj = InvisiblePlaywright(seed=42)
    assert obj is not None
    obj2 = InvisiblePlaywright(seed=42, headless=True)
    assert obj2 is not None


# ─── profile_dir kwarg - persistent context support ─────────────────────── #

from pathlib import Path


@pytest.mark.unit
def test_profile_dir_none_by_default():
    """No persistent profile unless explicitly opted in. Prevents accidental
    state-leak between scripts that share the same seed."""
    obj = InvisiblePlaywright(seed=42)
    assert obj._profile_dir is None
    assert obj._persistent_context is None


@pytest.mark.unit
def test_profile_dir_string_is_coerced_to_path(tmp_path):
    """Accept str or Path. Always store as Path internally."""
    obj = InvisiblePlaywright(seed=42, profile_dir=str(tmp_path))
    assert isinstance(obj._profile_dir, Path)
    assert obj._profile_dir == tmp_path


@pytest.mark.unit
def test_profile_dir_path_is_stored_as_is(tmp_path):
    obj = InvisiblePlaywright(seed=42, profile_dir=tmp_path)
    assert obj._profile_dir == tmp_path


@pytest.mark.unit
def test_profile_dir_does_not_create_dir_until_enter(tmp_path):
    """Construction must not touch the filesystem. Directory creation only
    happens when the user actually enters the context manager - otherwise
    a typo at instantiation would silently spawn dirs."""
    target = tmp_path / "nonexistent"
    assert not target.exists()
    InvisiblePlaywright(seed=42, profile_dir=target)
    assert not target.exists()


@pytest.mark.unit
def test_persistent_context_kwargs_match_default_exactly():
    """Persistent kwargs must be IDENTICAL to non-persistent default
    kwargs. From firefox-5 (C7 closure) the docShell.overrideTimezone
    method is present in the patched binary, so the per-realm overrides
    Playwright applies for `locale=`/`timezone_id=` land successfully and
    no longer hang the persistent context launch handshake.

    Before firefox-5 we had to filter these out (180s timeout otherwise).
    A future refactor that re-introduces that filter would silently lose
    timezone/locale isolation in persistent sessions - this test is the
    sentinel that catches the regression at the unit level."""
    obj = InvisiblePlaywright(seed=42, locale="en-GB", timezone="Europe/London",
                              profile_dir="/tmp/x")
    persistent = obj._persistent_context_kwargs()
    default = obj._default_context_kwargs()
    assert persistent == default, (
        "persistent_context kwargs must match default_context kwargs since "
        f"firefox-5.\n  persistent: {persistent!r}\n  default:    {default!r}"
    )


@pytest.mark.unit
def test_persistent_context_kwargs_INCLUDES_locale_and_timezone():
    """Sentinel for the C7 closure: firefox-5 ships the C++ overrideTimezone
    IDL method, so locale + timezone_id MUST be passed through to
    launch_persistent_context. If they're not, the wrapper is silently
    dropping per-context isolation - two sessions with different
    `timezone=` would end up sharing whatever TZ the env var set.

    Regression-defense: do NOT re-add the firefox-4-era filter."""
    from invisible_core import decide_session_locale
    obj = InvisiblePlaywright(seed=42, locale="en-GB", timezone="Europe/London",
                              profile_dir="/tmp/x")
    obj._locale = decide_session_locale("en-GB")  # what __enter__ decides
    kw = obj._persistent_context_kwargs()
    assert kw.get("locale") == "en-GB", (
        f"locale must be in persistent kwargs (firefox-5+ supports it via "
        f"docShell.languageOverride). Got: {kw.get('locale')!r}"
    )
    assert kw.get("timezone_id") == "Europe/London", (
        f"timezone_id must be in persistent kwargs (firefox-5+ supports it "
        f"via docShell.overrideTimezone IDL method, patch.md section 19). "
        f"Got: {kw.get('timezone_id')!r}"
    )


@pytest.mark.unit
def test_persistent_context_kwargs_omits_timezone_when_empty_string():
    """Empty timezone='' is the 'use host TZ' sentinel - must NOT pass
    timezone_id to Playwright in that case (would pin to literal '' and
    break Intl)."""
    obj = InvisiblePlaywright(seed=42, timezone="", profile_dir="/tmp/x")
    kw = obj._persistent_context_kwargs()
    assert "timezone_id" not in kw


# ─── Mocked __enter__ flow - confirms the right Playwright call is made ── #


@pytest.fixture
def no_geo_lookup(monkeypatch):
    """`__enter__` resolves the timezone from the EGRESS, over the network.

    The four tests below drive `__enter__` with Playwright mocked to assert which
    call it makes, and they were marked `unit` while making a real HTTP request
    each: slow on a good day, red on a runner without egress, and a different
    answer depending on where the runner sits. What they assert has nothing to do
    with geo.

    Deliberately NOT autouse: a test that means to exercise the geo path should
    have to say so.
    """
    from invisible_core import SessionGeo, decide_session_locale
    from _lab_egress import an_exit

    # ONE lookup since invisible-core 36.32.0: the language is decided inside
    # the same call (`SessionGeo.locale`), so there is no second name to stub.
    # Before, `resolve_session_locale` was a separate network call imported
    # inside __enter__, and stubbing only the geo left these tests at 34 s.
    monkeypatch.setattr("invisible_playwright.launcher.prepare_session_geo",
                        lambda tz, proxy, locale, **_kw: SessionGeo(
                            "America/New_York", an_exit(v4="198.51.100.4"),
                            locale=decide_session_locale("en-US")))


@pytest.mark.unit
def test_enter_with_profile_dir_calls_launch_persistent_context(tmp_path, monkeypatch, no_geo_lookup, declared_engine):
    """When profile_dir is set, __enter__ must call
    `firefox.launch_persistent_context(user_data_dir=...)` and NOT
    `firefox.launch(...)`. This is the structural test that the persistent
    branch is wired correctly - without it, profile_dir would be silently
    accepted but ignored."""
    from unittest.mock import MagicMock
    # Mock the engine resolver (download + seal check) so we don't hit the network
    monkeypatch.setattr("invisible_playwright.launcher.resolve_executable",
                       lambda binary_path=None: tmp_path / "firefox")

    # Mock sync_playwright().start() → fake playwright with our recording firefox
    fake_ctx = MagicMock(name="persistent_context")
    fake_firefox = MagicMock()
    fake_firefox.launch_persistent_context.return_value = fake_ctx
    fake_playwright = MagicMock()
    fake_playwright.firefox = fake_firefox
    fake_pw = MagicMock()
    fake_pw.start.return_value = fake_playwright

    monkeypatch.setattr("invisible_playwright.launcher.sync_playwright",
                       lambda: fake_pw)

    profile = tmp_path / "myprofile"
    obj = InvisiblePlaywright(seed=42, profile_dir=profile)
    returned = obj.__enter__()

    # The persistent branch was taken
    fake_firefox.launch_persistent_context.assert_called_once()
    fake_firefox.launch.assert_not_called()

    # The user_data_dir was passed verbatim
    call_kwargs = fake_firefox.launch_persistent_context.call_args.kwargs
    assert call_kwargs["user_data_dir"] == str(profile)

    # The directory was created on disk (Playwright fails otherwise)
    assert profile.exists() and profile.is_dir()

    # __enter__ returned the BrowserContext, not a Browser
    assert returned is fake_ctx


@pytest.mark.unit
def test_enter_without_profile_dir_calls_launch_not_persistent(tmp_path, monkeypatch, no_geo_lookup, declared_engine):
    """Default path: profile_dir=None → firefox.launch, not
    launch_persistent_context. Sentinel that the non-persistent flow
    isn't accidentally rerouted."""
    from unittest.mock import MagicMock
    monkeypatch.setattr("invisible_playwright.launcher.resolve_executable",
                       lambda binary_path=None: tmp_path / "firefox")

    fake_browser = MagicMock(name="browser")
    fake_browser.new_context = MagicMock()
    fake_firefox = MagicMock()
    fake_firefox.launch.return_value = fake_browser
    fake_playwright = MagicMock()
    fake_playwright.firefox = fake_firefox
    fake_pw = MagicMock()
    fake_pw.start.return_value = fake_playwright

    monkeypatch.setattr("invisible_playwright.launcher.sync_playwright",
                       lambda: fake_pw)

    obj = InvisiblePlaywright(seed=42)
    returned = obj.__enter__()

    fake_firefox.launch.assert_called_once()
    fake_firefox.launch_persistent_context.assert_not_called()
    assert returned is fake_browser


@pytest.mark.unit
def test_persistent_context_user_data_dir_is_created_if_missing(tmp_path, monkeypatch, no_geo_lookup, declared_engine):
    """First-run scenario: the directory the user names doesn't exist yet.
    __enter__ must mkdir -p it (Playwright won't, and would crash with
    'user_data_dir does not exist')."""
    from unittest.mock import MagicMock
    monkeypatch.setattr("invisible_playwright.launcher.resolve_executable",
                       lambda binary_path=None: tmp_path / "firefox")
    fake_pw = MagicMock()
    fake_pw.start.return_value = MagicMock()
    fake_pw.start.return_value.firefox.launch_persistent_context = MagicMock(
        return_value=MagicMock()
    )
    monkeypatch.setattr("invisible_playwright.launcher.sync_playwright",
                       lambda: fake_pw)

    nested = tmp_path / "a" / "b" / "c" / "profile"
    assert not nested.parent.exists()  # parent doesn't exist either
    obj = InvisiblePlaywright(seed=42, profile_dir=nested)
    obj.__enter__()
    assert nested.is_dir()


@pytest.mark.unit
def test_teardown_closes_persistent_context(tmp_path, monkeypatch, no_geo_lookup, declared_engine):
    """The teardown must close the persistent context. Forgetting this
    leaves Firefox + Playwright running until the parent process exits,
    which on long-running tools (job orchestrators, MCP servers) leaks
    handles indefinitely."""
    from unittest.mock import MagicMock
    monkeypatch.setattr("invisible_playwright.launcher.resolve_executable",
                       lambda binary_path=None: tmp_path / "firefox")
    fake_ctx = MagicMock(name="persistent_context")
    fake_pw = MagicMock()
    fake_pw.start.return_value.firefox.launch_persistent_context.return_value = fake_ctx
    monkeypatch.setattr("invisible_playwright.launcher.sync_playwright",
                       lambda: fake_pw)

    obj = InvisiblePlaywright(seed=42, profile_dir=tmp_path / "p")
    obj.__enter__()
    obj.__exit__(None, None, None)
    fake_ctx.close.assert_called_once()
