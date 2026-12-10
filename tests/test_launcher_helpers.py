"""Unit tests for pure helpers in ``launcher.py``.

These cover code paths that are not exercised by the E2E launcher tests
(`test_e2e.py`) because they live in private helpers below the Playwright
boundary. The tests instantiate ``InvisiblePlaywright`` for the methods
that read ``self._profile`` but never enter ``__enter__``, so no Firefox
binary or virtual display is required.
"""
from __future__ import annotations

import pytest

from invisible_core import get_default_stealth_prefs
from _lab_egress import an_exit
from invisible_playwright import InvisiblePlaywright, _cursor
# ⛔ FROM THE CORE, not through `launcher`. Until 2026-08-29 these three
# arrived here because the launcher IMPORTED them, not because they were its
# own: an accidental re-export, which only became visible when those imports
# turned unused in there and were removed. An import is not unused merely
# because the file holding it does not use it - another module can be reaching
# a name THROUGH it, and no single-file analysis can see that.
from invisible_core.constants import TASKBAR_PX as _TASKBAR_H


# ── InvisiblePlaywright._humanize_max_seconds ─────────────────────────


# These pinned `InvisiblePlaywright._humanize_max_seconds()` until 2026-07-27.
# That method had had no caller in `src/` since the cursor engine moved into
# this package - `_arm_cursor_engine` calls `_cursor.max_seconds_for` directly -
# so four tests were holding a dead one-line wrapper in place while the live
# path was uncovered, and would have stayed green whatever the real contract
# did. The method is deleted; these assert the function itself, and the fifth
# test below is the one that ties it to the path that runs.


@pytest.mark.unit
def test_humanize_true_defaults_to_one_and_a_half_seconds():
    assert _cursor.max_seconds_for(True) == 1.5


@pytest.mark.unit
def test_humanize_float_passes_through_as_seconds():
    assert _cursor.max_seconds_for(2.5) == 2.5


@pytest.mark.unit
def test_humanize_int_coerced_to_float():
    """``humanize=3`` is valid (truthy, not ``True``) → float coercion."""
    out = _cursor.max_seconds_for(3)
    assert out == 3.0
    assert isinstance(out, float)


@pytest.mark.unit
def test_humanize_small_float_passes_through():
    """Below the default cap - the user's value wins."""
    assert _cursor.max_seconds_for(0.4) == 0.4


@pytest.mark.unit
def test_the_cap_reaches_the_live_cursor_arming_path():
    """The claim the four above cannot make alone: that this value is what the
    session actually arms the generator with. Without it they are back to
    pinning a function nothing calls."""
    import inspect

    from invisible_playwright import launcher

    src = inspect.getsource(launcher.InvisiblePlaywright._arm_cursor_engine)
    assert "_cursor_max_seconds(self._humanize)" in src, (
        "the arming path no longer passes the cap through max_seconds_for")


# ── InvisiblePlaywright._default_context_kwargs ───────────────────────


@pytest.mark.unit
def test_default_context_viewport_subtracts_window_chrome():
    """Viewport must fit inside the spoofed screen with the headed
    window chrome subtracted. Otherwise Playwright complains about the
    viewport being larger than the screen."""
    ip = InvisiblePlaywright(seed=42)
    kw = ip._default_context_kwargs()
    p = ip._profile
    # The core derives it, from the panel, the taskbar and the window frame
    # at the persona's scale; the wrapper only hands it over.
    assert (kw["viewport"]["width"], kw["viewport"]["height"]) == p.screen.viewport
    assert kw["viewport"]["width"] <= p.screen.css_width
    assert kw["viewport"]["height"] < p.screen.css_height - p.screen.taskbar_px
    # and the profile is the ONE source: the wrapper carried its own 40 while
    # the core declared 48 and the engine floor was 48, so the viewport and
    # screen.availHeight disagreed about the same taskbar. Asserting against
    # _TASKBAR_H alone could not see that - it passed with either number.
    assert p.screen.taskbar_px == _TASKBAR_H


@pytest.mark.unit
def test_default_context_viewport_follows_a_pinned_taskbar():
    """A pinned taskbar has to move the viewport, or the wrapper is still
    deriving it from a constant of its own."""
    ip = InvisiblePlaywright(seed=42, pin={"screen.taskbar_px": 72})
    kw = ip._default_context_kwargs()
    p = ip._profile
    assert p.screen.taskbar_px == 72
    unpinned = InvisiblePlaywright(seed=42)._default_context_kwargs()
    assert kw["viewport"]["height"] < unpinned["viewport"]["height"]
    assert (kw["viewport"]["width"], kw["viewport"]["height"]) == p.screen.viewport


@pytest.mark.unit
def test_default_context_screen_matches_profile(lab_exit):
    ip = InvisiblePlaywright(seed=42)
    kw = ip._default_context_kwargs()
    p = ip._profile
    assert kw["screen"] == {"width": p.screen.width, "height": p.screen.height}
    # ⛔ The pixel ratio is NO LONGER passed to Playwright, and this line is the
    # half that matters in the test. Passing it made Gecko set overrideDPPX on
    # the BrowsingContext, which WINS over layout.css.devPixelsPerPx: the
    # invisible_core declaration was dead code, and measured (2026-08-24)
    # setting the pref to "2.0" the browser kept answering 1.
    # One source only, and this test pins it from both sides.
    assert "device_scale_factor" not in kw
    prefs = get_default_stealth_prefs(seed=42)
    assert float(prefs["layout.css.devPixelsPerPx"]) == float(p.screen.dpr)


@pytest.mark.unit
def test_default_context_color_scheme_follows_dark_theme(lab_exit):
    """The theme follows ``dark_theme``, but through the DECLARATION.

    Previously the wrapper passed ``color_scheme`` to Playwright, which translated it
    into a BrowsingContext override. That override in Gecko short-circuits
    ``layout.css.prefers-color-scheme.content-override``: measured on
    2026-08-24, setting the pref to 0 (Dark) the browser kept answering
    light. Two sources for one fact, and the one that is not ours won.

    Now there is one path: invisible_core declares the pref, and Playwright no
    longer sends the command. 0 = Dark, 1 = Light.
    """
    for dark, expected in ((True, 0), (False, 1)):
        ip = InvisiblePlaywright(seed=42, pin={"dark_theme": dark})
        assert "color_scheme" not in ip._default_context_kwargs()
        prefs = get_default_stealth_prefs(seed=42, pin={"dark_theme": dark})
        assert prefs["layout.css.prefers-color-scheme.content-override"] == expected
        # and the other reader of the same fact stays in agreement
        assert prefs["ui.systemUsesDarkTheme"] == int(dark)


@pytest.mark.unit
def test_default_context_includes_timezone_when_set():
    ip = InvisiblePlaywright(seed=42, timezone="America/New_York")
    assert ip._default_context_kwargs()["timezone_id"] == "America/New_York"


@pytest.mark.unit
def test_default_context_omits_timezone_when_empty():
    """Default ``timezone=""`` means "let the host TZ leak through" -
    Playwright must not receive ``timezone_id`` at all in that case,
    otherwise it overrides to the literal empty string."""
    ip = InvisiblePlaywright(seed=42)
    assert "timezone_id" not in ip._default_context_kwargs()


@pytest.mark.unit
def test_default_context_includes_locale_when_set():
    """The context carries the DECISION's primary, set in __enter__."""
    from invisible_core import decide_session_locale
    ip = InvisiblePlaywright(seed=42, locale="de-DE")
    ip._locale = decide_session_locale("de-DE")
    assert ip._default_context_kwargs()["locale"] == "de-DE"


@pytest.mark.unit
def test_default_context_with_no_language_asked_is_en_us():
    """locale="" means nobody asked, which the core decides as en-US: the
    context says what the prefs say instead of leaving the option out."""
    from invisible_core import decide_session_locale
    ip = InvisiblePlaywright(seed=42, locale="")
    ip._locale = decide_session_locale("")
    assert ip._default_context_kwargs()["locale"] == "en-US"


# ── InvisiblePlaywright._build_env - the declared network ─────────────
# The session declares its host network (drawn from the seed) in one variable,
# with or without a proxy. Runs in tests.yml.


@pytest.mark.unit
def test_build_env_carries_the_declared_network(declared_engine):
    from invisible_core import network_to_declare
    ip = InvisiblePlaywright(seed=42)
    ip._exit = an_exit()        # what the geo step of __enter__ keeps
    env = ip._build_env({})
    assert env["STEALTHFOX_WEBRTC_NETWORK"] == network_to_declare(42, ip._exit)


@pytest.mark.unit
def test_build_env_caller_env_override_wins(monkeypatch, declared_engine):
    monkeypatch.setenv("STEALTHFOX_WEBRTC_NETWORK", "v4=198.51.100.5;v6=1")
    ip = InvisiblePlaywright(seed=42)
    ip._exit = an_exit()
    env = ip._build_env({})
    assert env["STEALTHFOX_WEBRTC_NETWORK"] == "v4=198.51.100.5;v6=1"  # caller wins


@pytest.mark.unit
def test_build_env_drops_the_variables_the_display_names_absent():
    """The hidden surface's ``launch_env()`` can name a variable with ``None``,
    and that means: the browser must NOT carry it. An Xvfb session names the
    five Wayland variables that way (inherited from WSLg they pull Firefox
    onto the real compositor); before 34.25.0 the core popped them from
    ``os.environ`` instead, which is B221. The known-bad input is a build_env
    that ``update()``s the dict as it used to: it would hand the subprocess a
    ``None`` value and, worse, keep ``WAYLAND_DISPLAY``."""
    from invisible_playwright._session import build_env
    base = {"PATH": "/usr/bin", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
    env = build_env(network_declared=None, base_env=base,
                    display_env={"DISPLAY": ":123", "GDK_BACKEND": "x11",
                                 "WAYLAND_DISPLAY": None, "PULSE_SERVER": None})
    assert env["DISPLAY"] == ":123"
    assert env["GDK_BACKEND"] == "x11"
    assert "WAYLAND_DISPLAY" not in env
    assert "PULSE_SERVER" not in env
    assert all(v is not None for v in env.values())
    assert base == {"PATH": "/usr/bin", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, \
        "the caller's mapping was written into"


@pytest.mark.unit
def test_build_env_never_injects_font_env(declared_engine):
    # The patched binary is self-contained for fonts (always bundle-only; the
    # exposed set IS the bundle, system-ui + generics baked in C++). The wrapper
    # must NOT inject any STEALTHFOX_FONTLIST/SYSTEMUI env - even if legacy font
    # prefs are passed - so there is no external font customization channel.
    ip = InvisiblePlaywright(seed=42)
    ip._exit = an_exit()
    env = ip._build_env({
        "zoom.stealth.font.fontlist": "arial,calibri,segoe ui",
        "zoom.stealth.font.system_ui": "Segoe UI",
    })
    assert "STEALTHFOX_FONTLIST" not in env
    assert "STEALTHFOX_SYSTEMUI" not in env


@pytest.mark.unit
def test_build_env_no_font_keys_when_absent(declared_engine):
    ip = InvisiblePlaywright(seed=42)
    ip._exit = an_exit()
    env = ip._build_env({})
    assert "STEALTHFOX_FONTLIST" not in env
    assert "STEALTHFOX_SYSTEMUI" not in env
