# wrapper-14: no timed wait, the tab waits for the event

**Rule.** The creation of a tab waits for an event of the engine and never for a time.
- The race of a new tab is closed in the engine. The code that wraps the creation of a page, `_patch_new_context_defaults` in `launcher.py` and in `async_api.py`, contains no sleep. The wrapper waits for the event.
- `op_goto` answers with the navigation response of the last hop. A redirect chain produces several responses with the same `navigationId`, and the answer is the last one. The list of requests is emptied on `requestFinished`, so `goto` returns when the document is finished, not at the first hop.
- A navigation that created no document answers with no response. `goto` never returns `None` in place of a navigation response that exists.
- The pre-seed (`prep_recaptcha`) is an option of the wrapper, not of Playwright. It is applied by `_patch_new_context_defaults` in `launcher.py`, above the public API, and only without `profile_dir`.

**Enforced by.** `tests/test_new_page_defaults.py::test_no_api_sleeps_after_creating_a_tab` fails when the code that wraps the creation of a tab, in either client, calls `sleep`. `::test_new_page_gets_the_same_defaults_as_new_context` and `::test_the_async_api_wraps_new_page_too` fail when the defaults are not applied to a new page in either client. `tests/test_navigation_response.py::test_op_goto_ANSWERS_WITH_THE_CHANNEL_and_not_with_None`, `::test_a_redirect_chain_answers_with_the_LAST_hop` and `::test_the_answer_SURVIVES_requestFinished_emptying_the_in_flight_map` fail when `goto` answers with `None`, with the first hop, or loses the response when the request finishes. `::test_op_goto_answers_None_when_the_navigation_created_no_document` fails when a navigation with no document answers with a response.

**Why.** A timed wait hides a race and does not close it. The cause of the race of the new tab was in the engine, and it is fixed there. A second remedy for one cause is a second truth.

**Files.** `src/invisible_playwright/launcher.py`, `src/invisible_playwright/async_api.py`, `src/invisible_playwright/_juggler/server.py`.

**Don't.**
- Add a sleep or a pause after the creation of a tab.
- Return `None` in place of the navigation response of `goto`.
- Apply the pre-seed to a persistent profile: the profile owns its own state.
