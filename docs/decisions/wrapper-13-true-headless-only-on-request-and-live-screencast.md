# wrapper-13: true headless only on request, and the screencast is live

**Rule.** The default of a hidden session is a headed browser on a surface nobody looks at. True headless is an explicit choice, and the screencast streams frames and does not write a file.
- `INVPW_TRUE_HEADLESS=1` switches a session that asked for `headless` from the hidden headed mode to true headless, in the sync and the async client. Without the variable the session stays headed and hidden. The variable is read in one file, `_session.py`.
- `screencastStart` with `record` raises `ProtocolException` (`op_screencast_start` in `server.py`). The engine has no video encoder, so it cannot write a video file.
- `screencastStart` and `screencastStop` are inside the perimeter. Live frames come from `page.screencast.start(on_frame=...)`, as JPEG, and show the window of the browser as it is.
- The perimeter leaves out only the overlays of a recording: `screencastChapter`, `screencastHideActions`, `screencastRemoveOverlay`, `screencastSetOverlayVisible`, `screencastShowActions` and `screencastShowOverlay` (`perimeter.py`).

**Enforced by.** `tests/test_async_api.py::test_both_apis_read_the_same_environment_variables` fails when an entry point reads an environment variable of its own, `INVPW_TRUE_HEADLESS` included. `tests/test_virtual_display_start_off_the_loop.py::test_sync_and_async_make_the_same_decision` fails when the two clients decide differently about the hidden display and true headless. `tests/test_screencast.py::test_a_video_file_is_refused_with_the_reason` fails when `record` stops being refused, or `start` without a frame handler is accepted. `::test_start_and_stop_left_the_perimeter_and_the_overlay_did_not` fails when `screencastStart` or `screencastStop` is declared outside the perimeter, or an overlay is served. `::test_start_asks_the_engine_for_the_whole_window` fails when the frames stop being those of the window.

**Why.** The hidden headed mode is the one that renders as a real browser does, and true headless is a different rendering path that a caller chooses on purpose. A video file cannot be honoured without an encoder, and a file that looks valid and shows nothing is worse than a refusal. Live frames show the window as a person would see it.

**Files.** `src/invisible_playwright/_session.py`, `src/invisible_playwright/_juggler/server.py`, `src/invisible_playwright/_juggler/perimeter.py`.

**Don't.**
- Make true headless the default.
- Read `INVPW_TRUE_HEADLESS` anywhere but `_session.py`.
- Implement video to a file without an encoder, or leave `screencastStart` and `screencastStop` out of the perimeter.
