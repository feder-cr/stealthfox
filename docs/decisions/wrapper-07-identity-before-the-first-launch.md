# wrapper-07: the identity is applied before the first launch and at the creation of each context

**Rule.** The browser starts already configured, and every context gets its identity before its first page exists.
- The server writes `user.js` with `write_user_js` before it starts the browser, and launches with `-profile`. `Browser.enable` takes no pref. All prefs of the browser go through the profile.
- The session keys that are not prefs (the typing seed and the keyboard layout) are taken out of the prefs before `write_user_js` (`op_launch` in `server.py`). Nothing of them is written to the profile.
- `build_prefs` in `_session.py` composes the prefs of a session. The proxy does not go through it.
- The `Browser.set*Override` commands run when the context is created, in `_apply_context_options`, before the first page, so the first page already sees them. The timezone is one of them: `timezoneId` goes out as `Browser.setTimezoneOverride` with the other entries of `ENGINE_OPTIONS` in `server.py`.
- The persistent context has the same parameters as the default context, locale and timezone included. An empty timezone is left out.
- `Browser.setDefaultViewport` carries `viewportSize` and `screenSize`. The screen comes from the `screen` option, which the wrapper takes from the profile with `context_geometry`. `deviceScaleFactor` is sent when present and `isMobile` when true.
- `colorScheme`, `reducedMotion` and `forcedColors` of a context go to the engine with `Browser.setColorScheme`, `Browser.setReducedMotion` and `Browser.setForcedColors`. The value `no-override` is not sent, and the context keeps what the identity declares. `emulate_media` forwards only the fields that were asked for, `contrast` included.

**Enforced by.** `tests/test_session_transport.py::test_the_keys_come_back_out_before_the_profile_is_written` and `::test_without_the_keys_there_is_no_hand_and_nothing_is_lost` fail when a session key stays in the prefs that reach the profile, or a session that gave no keys gets a seed or a budget, or loses a pref. `::test_the_pref_namespace_is_not_the_binarys` fails when a session key is written under the namespace of the engine. `tests/test_launcher_config.py::test_persistent_context_kwargs_match_default_exactly`, `::test_persistent_context_kwargs_INCLUDES_locale_and_timezone` and `::test_persistent_context_kwargs_omits_timezone_when_empty_string` fail when the persistent context loses locale or timezone, or sends an empty timezone. `tests/test_a_launch_and_a_context_timezone_reach_the_page_e2e.py::test_a_launch_and_a_context_timezone_reach_the_page` fails when a timezone does not reach the first page. `tests/test_no_override_leaves_the_persona_scheme.py::test_no_override_is_not_an_engine_command`, `::test_the_go_clients_whole_option_set_sends_nothing_about_the_scheme`, `::test_an_explicit_scheme_is_still_sent` and `::test_emulate_media_with_nothing_asked_sends_nothing` fail when `no-override` reaches the engine, or an explicit value stops going out. `tests/test_service_worker_options.py::test_block_command_precedes_context_exposure_and_other_options` fails when the block of service workers is not the first command sent for the context, before the other context options and before any init script. It reads the order of the commands; it does not see the moment the context is exposed.

**Why.** A configuration applied at the second launch leaves the first launch wrong. A page that sees the defaults of the engine before the override is a page that saw a different machine. A persistent context with another identity would be another profile.

**Files.** `src/invisible_playwright/_juggler/server.py`, `src/invisible_playwright/_session.py`, `src/invisible_playwright/launcher.py`, `invisible_core: src/invisible_core/launch.py`.

**Don't.**
- Pass `firefoxUserPrefs` in `Browser.enable`, or discard the prefs.
- Apply an override after the first page of the context exists.
- Leave locale or timezone out of the persistent context.
- Send `no-override` to the engine.
- Write a session key to the profile.
