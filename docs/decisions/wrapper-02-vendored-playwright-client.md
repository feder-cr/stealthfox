# wrapper-02: the Playwright client is vendored, pinned to the seal, and Firefox only

**Rule.** One Playwright client talks to the engine. It lives inside the package, it is checked against the seal, and it drives Firefox only.
- The Python client sits in `src/invisible_playwright/_pw/`, tracked in git, with its Apache-2.0 `LICENSE`. Playwright is not a dependency of the package. Internal code imports `invisible_playwright._pw`, never `playwright`.
- Every change made to the client carries the marker `MODIFIED by invisible_playwright`.
- The client reads the browser payload with the key `initializer["firefox"]`. The schema changes only after the protocol is captured again with `scripts/capture_protocol.py`.
- The range of clients the engine was tested with travels in the seal, as `playwright.min` and `playwright.max`, from `stealth_playwright_range.txt` in the series repo. `assert_playwright_range()` compares the version of the vendored client with that range. It never reads an installed Playwright. Outside the range it raises, unless `INVISIBLE_PLAYWRIGHT_SKEW=allow` is set, which only warns. The pinned client version is in `scripts/playwright_pin.txt`.
- `__init__.py` runs the core pin check, then the range check, before any other import of the package. `_pin.py` records which core modules were already imported before it loads the core. The message of the import filter carries the remedy (a forced reinstall) and no version number: the version is resolved from the requirement the package declares.
- The package drives Firefox only. Every browser type other than Firefox (`playwright[...]`) raises `ValueError`. The vendored client has no module for another browser engine and no object for another platform. The remote server answers every other browser type with a refusal that gives the reason.

**Enforced by.** `tests/test_fork.py::test_no_one_imports_the_installed_playwright` and `::test_the_vendored_client_is_the_one_imported` fail when code imports `playwright`, or the imported client is not the one inside the package. `::test_the_apache_licence_the_fork_still_owes_is_shipped` fails when the licence is not shipped. `tests/test_seal_playwright_range.py::test_client_above_the_range_is_refused`, `::test_client_below_the_range_is_refused` and `::test_skew_can_be_allowed_explicitly_and_still_warns` fail when the range check stops refusing outside the range or the skew switch stops warning. `::test_the_installed_client_satisfies_the_packaged_seal` fails when the vendored client is outside the range of the packaged seal. `tests/test_core_pin.py::test_the_prelude_is_the_first_thing_the_package_does` fails when another import runs before the pin check. `::test_that_refusal_carries_no_version_literal_and_no_git_install` and `::test_no_source_file_hardcodes_a_core_version_requirement` fail when a version number is written into a message or a source file. `tests/test_the_remote_server_serves_the_protocol.py` fails when the other browser types stop refusing with a reason.

**Why.** The engine speaks one captured version of the Juggler protocol, and that schema is closed: a client outside the tested range can fail at context creation or lose a feature without a clear error. A vendored client stays in step with the engine, and a Playwright installed next to it cannot enter by mistake. A fork that can be replaced by the stock package without any error is a dead folder.

**Files.** `src/invisible_playwright/_pw/`, `src/invisible_playwright/THIRD_PARTY_FORK.md`, `src/invisible_playwright/_pw/_impl/_playwright.py`, `src/invisible_playwright/_pw/_repo_version.py`, `src/invisible_playwright/__init__.py`, `src/invisible_playwright/_pin.py`, `src/invisible_playwright/_engine.py`, `scripts/capture_protocol.py`, `scripts/playwright_pin.txt`, `pyproject.toml`, `firefox_antidetect_patch: platform/release/src/browser/config/stealth_playwright_range.txt`.

**Don't.**
- Use the stock `playwright` package in place of `_pw/`, or take `_pw/` out of git.
- Widen the range of the client beyond what the tests exercise.
- Write a version number in the message of the import filter, or put an import before the two checks in `__init__.py`.
- Add another browser engine or another platform.
- Rename the `firefox` key of the initializer without capturing the protocol again.
