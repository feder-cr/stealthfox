# wrapper-12: the pointer is visible in the window, never in the page

**Rule.** The visible pointer is for a person who watches a session. It is never a surface of the page.
- `DEFAULT_SHOW_CURSOR` in the core `prefs.py` is the only default. The wrapper does not import it: it passes `show_cursor=None` to the core (`build_prefs` in `_session.py`), and the core turns `None` into `DEFAULT_SHOW_CURSOR`. The sync and the async entry point have `None` in their signature.
- The value is always written as `stealthfox.showcursor`, false included.
- The node lives in the chrome document, with `pointer-events: none` and passive listeners. Off means the node is absent. The handlers only record data and ask for a frame, and the style is written once per frame.
- The pointer does not show in a screenshot or in the DOM of the page.
- The pointer draws the standard Windows arrow: a white body with a dark outline, with the hotspot on the tip. It has one halo colour, green. A click changes the size of the halo, not its colour, because two colours would read as two states of the tool.
- The arrow is a `data:image/svg+xml` in which `#` is written as `%23`. An unescaped `#` in the data URI cuts the SVG in silence.

**Enforced by.** `tests/test_cursor_wiring.py::test_the_show_cursor_kwarg_reaches_the_prefs` fails when `show_cursor` does not reach the prefs, or `None` becomes false on the way. `::test_neither_entry_point_decides_the_cursor_default` fails when a signature of the wrapper gets a default of its own. `::test_the_core_we_resolve_against_decides_the_cursor_default` fails when the core in use does not own `DEFAULT_SHOW_CURSOR` or does not give the pref the value it names. `::test_the_dot_and_the_motion_are_two_switches` fails when the pointer and the humanisation depend on each other.

**Why.** One default decided in one place keeps the sync and the async API from drifting apart. The pointer exists to watch a session while it runs, so it is drawn where the page cannot see it. The data URI is escaped by hand because a raw `#` makes the pointer invisible with no error.

**Files.** `src/invisible_playwright/_session.py`, `src/invisible_playwright/launcher.py`, `src/invisible_playwright/async_api.py`, `invisible_core: src/invisible_core/prefs.py`, `firefox_antidetect_patch: automation/juggler/src/juggler/StealthCursor.js`.

**Don't.**
- Copy the default into another place of the wrapper, or turn `None` into a value in the wrapper.
- Write synchronously in the path of the input.
- Write a bare `#` in the data URI of the arrow.
- Give the halo a second colour for the click.
