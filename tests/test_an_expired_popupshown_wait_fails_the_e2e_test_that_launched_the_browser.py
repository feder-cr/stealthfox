"""A browser whose output says that a release went on without the popup its press opened failing the test that launched it, and a clean output not failing it.

The engine's Juggler writes ``WARNING: popup <id> did not say popupshown within 1000 ms of its press, the release goes on`` when the wait of a release for ``popupshown`` runs out (``juggler/protocol/PageHandler.js``,
``_waitForPopupOfPress``). ``tests/_browser_log.py`` puts a tee in front of the core's reader of the browser's output, and ``tests/conftest.py`` fails every e2e test whose browser wrote the line. This test runs the real
``ProcessOutput`` of the core over a pipe that holds a log: with the line the test fails and names it, with a clean log it passes, and the reader still gets every line (the tee takes nothing).
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import pytest

import _browser_log
from invisible_core.juggler.connection import ProcessOutput

#: The line as the engine writes it (PageHandler.js: ``WARNING: popup ${popup.id || popup.localName} did not say popupshown within ${POPUP_SHOWN_WAIT_MS} ms of its press, the release goes on``).
EXPIRED = "WARNING: popup ContentSelectDropdownPopup did not say popupshown within 1000 ms of its press, the release goes on"
CLEAN = ["console.warn: something else", "WARNING: 3 events wait for frame 7, Network.requestWillBeSent is dropped", "JavaScript warning: popupshown listener added", "popup shown"]


def _read(monkeypatch, lines):
    """The real reader of the core over ``lines``, with the tee installed: ``(sink, output)`` once the reader has reached the end."""
    sink = _browser_log.Sink()
    _browser_log.install(monkeypatch, sink)
    output = ProcessOutput(io.BytesIO(("\n".join(lines) + "\n").encode()))
    output._thread.join(5)
    assert not output._thread.is_alive(), "the reader of the output did not reach the end of the log"
    return sink, output


def test_a_log_with_the_expired_wait_fails_the_test_and_names_the_line(monkeypatch):
    sink, output = _read(monkeypatch, CLEAN[:2] + [EXPIRED] + CLEAN[2:])
    with pytest.raises(pytest.fail.Exception) as failed:
        sink.fail_if_any()
    message = str(failed.value)
    assert EXPIRED in message, message
    assert "popupshown" in message and "1 line(s)" in message, message
    # The reader got every line, in order: the tee took nothing.
    assert output.tail(20) == CLEAN[:2] + [EXPIRED] + CLEAN[2:]


def test_a_log_with_no_such_line_passes(monkeypatch):
    sink, output = _read(monkeypatch, CLEAN)
    sink.fail_if_any()
    assert sink.lines == []
    assert output.tail(20) == CLEAN


def test_every_expired_wait_of_a_log_is_named_with_its_popup(monkeypatch):
    other = EXPIRED.replace("ContentSelectDropdownPopup", "menupopup")
    sink, _output = _read(monkeypatch, [EXPIRED, other])
    with pytest.raises(pytest.fail.Exception) as failed:
        sink.fail_if_any()
    assert "ContentSelectDropdownPopup" in str(failed.value) and "menupopup" in str(failed.value)
    assert "2 line(s)" in str(failed.value)


def test_the_matcher_is_the_engines_line_and_nothing_wider():
    assert _browser_log.failing(EXPIRED)
    assert _browser_log.failing("  prefix " + EXPIRED + " suffix")
    # Another bound, another popup: the same line. A line that only mentions the words is not it.
    assert _browser_log.failing(EXPIRED.replace("1000", "250"))
    assert not _browser_log.failing("WARNING: popup x did not say popupshown")
    assert not _browser_log.failing("the popup said popupshown within 12 ms of its press")


def test_the_conftest_installs_the_check_for_every_e2e_test_only():
    text = (Path(__file__).parent / "conftest.py").read_text(encoding="utf-8")
    body = text[text.index("def _the_browser_log_holds_no_line_that_fails_the_test"):]
    body = body[:body.index("\n\n\n")]
    assert "@pytest.fixture(autouse=True)" in text[text.index("def _the_browser_log_holds_no_line_that_fails_the_test") - 80:text.index("def _the_browser_log_holds_no_line_that_fails_the_test")]
    assert re.search(r'get_closest_marker\("e2e"\) is None', body)
    assert "_browser_log.install(monkeypatch, sink)" in body and "sink.fail_if_any()" in body


#: The engine's line for a release whose press the page never handled (juggler/protocol/PageHandler.js, _holdReleaseForItsPress).
UNHANDLED_PRESS = "WARNING: the press of this release was not handled by the page within 5 s, the release goes on"


def test_an_expired_wait_for_the_press_of_a_release_fails_the_test_and_names_the_line(monkeypatch):
    sink, output = _read(monkeypatch, CLEAN[:1] + [UNHANDLED_PRESS] + CLEAN[1:])
    with pytest.raises(pytest.fail.Exception) as failed:
        sink.fail_if_any()
    assert UNHANDLED_PRESS in str(failed.value) and "handled by the page" in str(failed.value)
    assert output.tail(20) == CLEAN[:1] + [UNHANDLED_PRESS] + CLEAN[1:]
    assert not _browser_log.failing("the press of this release was handled by the page")
