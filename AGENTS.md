# invisible_playwright

This repository is the Playwright-compatible wrapper of the engine: the Playwright API (a vendored client in
`src/invisible_playwright/_pw/`) served in process by our own server (`src/invisible_playwright/_juggler/`), which
drives the engine over Juggler through [invisible_core](https://github.com/oss-invisible/core). The engine itself is
the patch series in [firefox_antidetect_patch](https://github.com/oss-invisible/firefox_antidetect_patch).

`docs/` is the source of the published wiki. The rules of the code are in `docs/decisions/`, one file per rule, each
naming the test that fails when the code breaks it; the list is `docs/decisions/README.md`.

## Commands

```
python -m pytest -q                        # the default suite: no browser (excludes `slow` and `e2e`)
python scripts/run_e2e.py <firefox-binary> # the browser suite (or set INVPW_BINARY_PATH)
invisible-playwright fetch                 # check the engine the core's seal names, download it if needed, print where it is
invisible-playwright version               # the wrapper, core and engine versions
git config core.hooksPath .githooks        # the pre-push hook (policy in invisible_core)
```

## Every change

1. A branch, the change and its test. A defect is closed by a test that fails on the old code and passes on the fix.
2. `python -m pytest -q`, then a pull request: the `gate` job of `.github/workflows/tests.yml` decides, and the browser
   suites run in `.github/workflows/e2e.yml`. The suites a candidate engine must pass are listed in
   `ci/required-suites.json`.
3. A behaviour that belongs to the core (the fingerprint, the prefs, the launch, the protocol client) changes in
   invisible_core, not here.
