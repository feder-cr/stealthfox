# wrapper-03: every engine goes through the seal check, before and after the launch

**Rule.** No binary starts without being checked against the seal, and a running engine is checked again from outside the process.
- Every launch of the wrapper resolves its engine with `_engine.resolve_executable()`. It is called by `launcher.py` (sync), `async_api.py` (async), `CommonLaunch` in `_session.py` and `_juggler/remote.py`. `invisible-playwright fetch` launches nothing: it calls `ensure_binary`, which verifies what it downloads.
- Without `binary_path=` it calls `ensure_binary(seal=)`. With `binary_path=` it skips the download but still calls `verify_engine`. The caller then needs an `INVISIBLE_SEAL_FILE` made for that binary; without it the wrapper refuses.
- After the launch `assert_wire_version(browser)` compares the version the engine reports over the protocol with the seal. It reads `browser.version`, cached from the initializer, so it costs no round trip. A different version raises `EngineMismatch` and names `python -m invisible_playwright fetch`. A missing or empty version is no evidence and is never read as a match.
- The check runs on the `launch()` path and in the remote server. It does not run on the persistent context, which has no `Browser`.
- The wrapper downloads the engine at the first launch. `invisible-playwright fetch` does the download in advance, for Docker images and CI caches.
- Launching `invisible_core` directly with `binary_path=` does not verify. Whoever does that calls `verify_engine`.

**Enforced by.** `tests/test_seal_binary_path.py::test_unpatched_engine_via_binary_path_is_refused`, `::test_old_engine_via_binary_path_is_refused` and `::test_foreign_build_of_the_same_version_via_binary_path_is_refused` fail when a binary the seal does not describe is accepted through `binary_path=`. `::test_refusal_names_the_remedy` fails when the refusal stops naming the core's own remedy (`invisible_core doctor --fix`) or `INVISIBLE_SEAL_FILE`, or names a command of this package. `::test_no_binary_path_goes_through_ensure_binary` fails when the path-less call stops passing the resolved seal to `ensure_binary`. `tests/test_a_bundled_stock_firefox_is_refused_by_binary_path.py::test_real_stock_firefox_via_binary_path_is_refused` fails when a stock Firefox passes the check. `tests/test_seal_wire_version.py::test_an_engine_reporting_another_version_is_refused_after_launch` fails when a running engine of another version is accepted. `::test_an_empty_version_is_not_treated_as_a_match` and `::test_no_browser_is_not_an_error` fail when an empty version counts as agreement or a missing `Browser` raises.

**Why.** A path straight to a binary must not skip version, build id and provenance. A binary that is not verified can claim an identity different from the real one. The version the running engine reports comes from the engine itself, so no pref can forge it, and it is the only check made from outside the process. One place that resolves the executable makes sync and async choose the same binary.

**Files.** `src/invisible_playwright/_engine.py`, `src/invisible_playwright/launcher.py`, `src/invisible_playwright/async_api.py`, `src/invisible_playwright/_session.py`, `src/invisible_playwright/_juggler/remote.py`, `src/invisible_playwright/cli.py`, `invisible_core: src/invisible_core/seal.py`.

**Don't.**
- Resolve an executable anywhere but `_engine.resolve_executable()`.
- Add a background prefetch of the engine to the wrapper.
- Pass `binary_path=` to `invisible_core` without `verify_engine`, or use `binary_path` to skip the seal.
- Replace the check after the launch with a read from the prefs or from JavaScript.
