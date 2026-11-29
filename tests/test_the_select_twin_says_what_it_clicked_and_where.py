"""The select twin says, for each select it clicks, where the click went and what the geometry was, and leaves the same numbers for a run that passes. No browser: a fake driver.

``tests/test_a_select_dropdown_opens_at_its_element_e2e.py`` asserted "the dropdown did not open after a click on the select of the frame document" and recorded nothing about the click, so a red
run at one display scale could not be told from a wrong point, a wrong scale or a window that moved. Now every failure of the steps carries, for that select: the click point (CSS, and the point the
driver sent with its unit and its device point), the scales record, the select's box in its own document and, for the frame, the frame element's box in the top document, ``mozInnerScreenX/Y`` of the top
and the frame, and the popup's state after the click, at the deadline and at a second look; the verdict of the twin prints both browsers' records whole; and the record is written, red or green, to
``$RUNNER_TEMP/invpw-evidence/popup-diagnostics/<case>-<browser>.json``.

Known-bad input: the old steps (a message with the popup state and nothing else, no record, no file) and the old drivers (no ``last_click``, no frame read): every test below reads a field that they do not have.
Green: the fields, their values from the fake browser, the file of a run that passed, a read that fails (recorded, and the finding stays the dropdown's), and the drivers' own records of a click.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest

import _popup_evidence
import _retail_reference
import test_a_select_dropdown_opens_at_its_element_e2e as select_twin
from _waits import wait_until

pytestmark = pytest.mark.unit

CASE = "1920x1080-dpr1.5"
SCALE = 1.5
SELECT_BOX = {"x": 30.0, "y": 20.0, "w": 160.0, "h": 28.0}
FRAME_SELECT_BOX = {"x": 40.0, "y": 20.0, "w": 160.0, "h": 28.0}
IFRAME_BOX = {"x": 30.0, "y": 120.0, "w": 420.0, "h": 200.0}
TOP_INNER = [8.0, 72.5]
FRAME_INNER = [38.0, 192.5]


class FakeChrome:
    def __init__(self, driver: "FakeDriver") -> None:
        self.driver = driver

    def script(self, script: str, args: Tuple[Any, ...] = ()) -> Dict[str, Any]:
        d = self.driver
        if script == select_twin.CLOSE_JS:
            d.popup = "closed"
            return {"state": "closed"}
        if script == _popup_evidence.ACTIVATION_JS:
            if d.activation_fails:
                raise RuntimeError("chrome is gone")
            return {"active_window": d.active, "window_has_focus": d.active, "browsing_context_is_active": d.active}
        if script == select_twin.POPUP_STATE_JS:
            return {"state": d.popup}
        if script == select_twin.MEASURE_JS:
            rect = args[0]
            left, bottom = rect["x"] + 5.0, rect["y"] + rect["h"]
            return {"state": d.popup, "element": {"left": left, "top": rect["y"], "right": left + rect["w"], "bottom": bottom},
                    "popup": {"left": left + d.shift, "top": bottom, "right": left + 100, "bottom": bottom + 80}, "dpr": SCALE}
        raise AssertionError("a chrome script the fake does not know: %r" % script[:60])


class FakeDriver:
    """A browser that opens the dropdown of the selects named in ``opens`` and answers the reads of the twin with fixed numbers."""

    def __init__(self, kind: str = "ours", opens=("top", "frame"), shift: float = 0.0, frame_fails: bool = False, active: bool = True, activation_fails: bool = False) -> None:
        self.kind, self.opens, self.shift, self.frame_fails = kind, set(opens), shift, frame_fails
        self.active, self.activation_fails = active, activation_fails
        self.events: list = []        # what the driver was asked, in order: "activation" and "click"
        self.now = 0.0
        self.popup = "closed"
        self.last_click = None
        self.chrome = FakeChrome(self)

    def goto(self, url: str) -> None:
        pass

    def scales(self) -> Dict[str, Any]:
        return {"page": {"devicePixelRatio": SCALE, "inner": [1280, 720], "screen": [1280, 720]}, "chrome_devicePixelRatio": SCALE,
                "real_screen_contentsScaleFactor": 1.0, "real_screen_defaultCSSScaleFactor": SCALE, "real_displayDPI": 144.0}

    def eval(self, expression: str) -> Any:
        if expression == _popup_evidence.CONTENT_ACTIVATION_JS:
            self.events.append("activation")
            if self.activation_fails:
                raise RuntimeError("the page is gone")
            return {"hasFocus": self.active, "visibilityState": "visible" if self.active else "hidden"}
        return {"select": SELECT_BOX, "iframe": IFRAME_BOX, "mozInnerScreen": TOP_INNER, "scroll": [0, 0]}

    def eval_in_frame(self, expression: str) -> Any:
        if self.frame_fails:
            raise RuntimeError("the frame is gone")
        return {"select": FRAME_SELECT_BOX, "mozInnerScreen": FRAME_INNER, "scroll": [0, 0]}

    def click(self, x: float, y: float) -> None:
        self.events.append("click")
        self.last_click = {"point": [x, y], "unit": "CSS pixels of the page, as page.mouse.click sends them", "device": [x * SCALE, y * SCALE]}
        name = "top" if y < 100 else "frame"
        if name in self.opens:
            self.popup = "open"

    def wait_for_timeout(self, ms: int) -> None:
        self.now += ms / 1000.0


class NoSites:
    def url(self, site: str, path: str = "") -> str:
        return "http://%s%s" % (site, path)


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch):
    """The deadline of the twin runs on the fake driver's own clock: the time it waits is the time the driver was told to pass."""
    monkeypatch.setattr(select_twin, "wait_for", lambda driver, condition, seconds=select_twin.DEADLINE_S: wait_until(condition, seconds, lambda: driver.wait_for_timeout(100), lambda: driver.now))


def _diagnostics_of(message: str) -> Dict[str, Any]:
    head, _, line = message.partition("\n  diagnostics: ")
    assert line, "the message has no diagnostics line: %r" % message
    return json.loads(line.splitlines()[0])


def test_a_dropdown_that_does_not_open_in_the_frame_says_the_click_the_scales_the_boxes_and_the_popup(monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    driver = FakeDriver(opens=("top",))
    with pytest.raises(AssertionError) as red:
        select_twin._steps(NoSites(), driver, CASE)
    text = str(red.value)
    assert "the dropdown did not open after a click on the select of the frame document" in text
    record = _diagnostics_of(text)
    assert record["element"] == "frame" and record["case"] == CASE and record["browser"] == "ours"
    click = record["click"]
    assert click["css"] == [150.0, 154.0], "the click the twin asked, in CSS pixels of the top document: the middle of the frame's select"
    assert click["sent"] == {"point": [150.0, 154.0], "unit": "CSS pixels of the page, as page.mouse.click sends them", "device": [225.0, 231.0]}
    assert record["scales"]["page"]["devicePixelRatio"] == SCALE and record["scales"]["chrome_devicePixelRatio"] == SCALE
    assert record["scales"]["real_screen_contentsScaleFactor"] == 1.0 and record["scales"]["real_displayDPI"] == 144.0
    assert record["select_rect"] == FRAME_SELECT_BOX, "the select's box in the document of the frame"
    assert record["iframe_rect"] == IFRAME_BOX, "the frame element's box in the top document"
    assert record["mozInnerScreen"] == {"top": TOP_INNER, "frame": FRAME_INNER}
    popup = record["popup"]
    assert popup["after_click"] == {"state": "closed"} and popup["at_deadline"] == {"state": "closed"}
    assert popup["second_look"]["state"] == "closed" and popup["second_look"]["reached"] is False and popup["second_look"]["looks"] > 1
    assert popup["looks"] > 1, "the deadline was waited for, not one look"


def test_a_dropdown_that_does_not_open_in_the_top_document_says_the_same_for_the_top_select(monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    with pytest.raises(AssertionError) as red:
        select_twin._steps(NoSites(), FakeDriver(opens=()), CASE)
    record = _diagnostics_of(str(red.value))
    assert record["element"] == "top" and record["click"]["css"] == [110.0, 34.0]
    assert record["select_rect"] == SELECT_BOX and record["iframe_rect"] is None
    assert record["mozInnerScreen"] == {"top": TOP_INNER}
    assert record["popup"]["second_look"]["state"] == "closed"


def test_a_popup_that_opens_late_shows_in_the_second_look_and_the_verdict_stays_red(monkeypatch):
    """The second look is a diagnosis: a popup that is open by then says it opened after the deadline, and the steps are still red."""
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    driver = FakeDriver(opens=())
    late = driver.wait_for_timeout
    driver.wait_for_timeout = lambda ms: (late(ms), setattr(driver, "popup", "open") if driver.now > select_twin.DEADLINE_S + 0.05 else None)[0]
    with pytest.raises(AssertionError) as red:
        select_twin._steps(NoSites(), driver, CASE)
    popup = _diagnostics_of(str(red.value))["popup"]
    assert popup["at_deadline"] == {"state": "closed"} and popup["second_look"]["state"] == "open" and popup["second_look"]["reached"] is True


def test_a_run_that_passes_writes_the_same_record_to_the_evidence_folder_of_the_jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    result = select_twin._steps(NoSites(), FakeDriver(shift=2.0), CASE)
    path = tmp_path / "invpw-evidence" / "popup-diagnostics" / ("%s-ours.json" % CASE)
    assert path.is_file(), "the record is written whatever the result: %s" % sorted(str(p) for p in tmp_path.rglob("*"))
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["case"] == CASE and saved["browser"] == "ours" and saved["scales"]["page"]["devicePixelRatio"] == SCALE
    assert sorted(saved["elements"]) == ["frame", "top"]
    for name in ("top", "frame"):
        entry = saved["elements"][name]
        assert {"click", "select_rect", "iframe_rect", "mozInnerScreen", "popup", "relation"} <= set(entry), sorted(entry)
        assert entry["popup"]["after_click"] == {"state": "open"} and entry["popup"]["closed"] == {"state": "closed"}
        assert entry["relation"]["dx"] == 3.0, "the number to compare with a red run: 2 CSS pixels of the chrome at scale 1.5"
    assert saved["elements"]["frame"]["mozInnerScreen"]["frame"] == FRAME_INNER
    assert result["diagnostics"] == saved["elements"], "the twin's record carries the same entries the file does"


def test_a_failed_run_writes_the_file_too_with_what_was_known_when_it_stopped(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    with pytest.raises(AssertionError):
        select_twin._steps(NoSites(), FakeDriver(opens=("top",)), CASE)
    saved = json.loads((tmp_path / "invpw-evidence" / "popup-diagnostics" / ("%s-ours.json" % CASE)).read_text(encoding="utf-8"))
    assert "relation" in saved["elements"]["top"] and "relation" not in saved["elements"]["frame"]
    assert saved["elements"]["frame"]["popup"]["second_look"]["state"] == "closed"


def test_off_a_runner_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    diagnostics = _popup_evidence.Diagnostics(CASE, "ours")
    assert diagnostics.save() is None and diagnostics.save_error is None


def test_a_read_that_fails_is_recorded_and_the_finding_is_still_the_dropdown(monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    with pytest.raises(AssertionError) as red:
        select_twin._steps(NoSites(), FakeDriver(opens=("top",), frame_fails=True), CASE)
    text = str(red.value)
    assert text.startswith("the dropdown did not open after a click on the select of the frame document")
    record = _diagnostics_of(text)
    assert "frame_document" in record["errors"] and "the frame is gone" in record["errors"]["frame_document"]
    assert record["select_rect"] is None and record["iframe_rect"] == IFRAME_BOX and record["click"]["css"] == [150.0, 154.0]


def test_a_write_that_fails_does_not_replace_the_finding(tmp_path, monkeypatch):
    blocker = tmp_path / "blocked"
    blocker.write_text("a file where the folder should be", encoding="utf-8")
    monkeypatch.setenv("RUNNER_TEMP", str(blocker))
    with pytest.raises(AssertionError) as red:
        select_twin._steps(NoSites(), FakeDriver(opens=()), CASE)
    assert "the dropdown did not open" in str(red.value)


def test_the_verdict_of_a_twin_that_differs_prints_the_click_and_the_geometry_of_both_browsers(monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    retail = select_twin._steps(NoSites(), FakeDriver(kind="retail", shift=0.0), CASE)
    ours = select_twin._steps(NoSites(), FakeDriver(kind="ours", shift=10.0), CASE)
    message = select_twin._verdict(CASE, retail, ours)
    assert message.startswith(CASE) and "measured.top.dx" in message and "measured.frame.dx" in message
    for field in ("diagnostics", "click", "sent", "device", "select_rect", "iframe_rect", "mozInnerScreen", "after_click", "at_deadline", "scales", "real_screen_contentsScaleFactor"):
        assert message.count('"%s"' % field) >= 2, "%s is not in both records of the verdict" % field
    assert select_twin._verdict(CASE, retail, retail) == ""


# ---- the drivers' own record of a click ----------------------------------------------------------------------------------------------

class FakePage:
    def __init__(self) -> None:
        self.calls = []
        self.main_frame = "main"
        self.frames = ["main", _FakeFrame()]
        self.mouse = self

    def evaluate(self, script: str) -> Any:
        return SCALE

    def click(self, x: float, y: float) -> None:
        self.calls.append(("click", x, y))


class _FakeFrame:
    def evaluate(self, script: str) -> Any:
        return {"in": "the first frame", "script": script}

    def __eq__(self, other: Any) -> bool:
        return self is other


def test_our_driver_records_the_point_it_sends_and_the_device_point_it_makes():
    page = FakePage()
    driver = _retail_reference.PlaywrightDriver(page, chrome=None)
    driver.click(110.0, 34.0)
    assert page.calls == [("click", 110.0, 34.0)]
    assert driver.last_click == {"point": [110.0, 34.0], "unit": "CSS pixels of the page, as page.mouse.click sends them", "device": [165.0, 51.0]}
    assert driver.kind == "ours" and driver.eval_in_frame("1")["in"] == "the first frame"


class FakeSession:
    """The Marionette session of the retail driver, as a list of the calls it was given."""

    def __init__(self, fail_in_frame: bool = False) -> None:
        self.calls = []
        self.fail_in_frame = fail_in_frame
        self.in_frame = False

    def call(self, context: str, command: str, params: Dict[str, Any]) -> Any:
        self.calls.append(command)
        if command == "WebDriver:FindElement":
            return {"value": {"element-6066-11e4-a52e-4f735466cecf": "abc"}}
        if command == "WebDriver:SwitchToFrame":
            self.in_frame = True
            return {"value": None}
        if command == "WebDriver:SwitchToParentFrame":
            self.in_frame = False
            return {"value": None}
        if command == "WebDriver:ExecuteScript":
            if "synthesizeMouseEvent" in params["script"]:
                return {"value": json.dumps({"ok": True, "at": [110.0, 134.0], "dpr": SCALE})}
            if self.fail_in_frame:
                raise RuntimeError("the script failed")
            return {"value": json.dumps({"frame": self.in_frame})}
        return {"value": None}


def test_the_retail_driver_records_the_point_it_sent_to_the_widget_and_its_device_point():
    driver = _retail_reference.RetailDriver(FakeSession())
    driver.click(110.0, 34.0)
    assert driver.last_click == {"point": [110.0, 134.0], "unit": "CSS pixels of the chrome window, as Window.synthesizeMouseEvent takes them", "device": [165.0, 201.0]}
    assert driver.kind == "retail"


def test_the_retail_driver_reads_the_frame_and_is_back_in_the_top_document_even_when_the_read_fails():
    session = FakeSession()
    driver = _retail_reference.RetailDriver(session)
    assert driver.eval_in_frame("1") == {"frame": True}
    assert session.calls == ["WebDriver:FindElement", "WebDriver:SwitchToFrame", "WebDriver:ExecuteScript", "WebDriver:SwitchToParentFrame"] and not session.in_frame
    failing = FakeSession(fail_in_frame=True)
    with pytest.raises(RuntimeError):
        _retail_reference.RetailDriver(failing).eval_in_frame("1")
    assert not failing.in_frame, "a failed read left the session inside the frame: the next read of the top document would be the frame's"


def test_the_evidence_folder_is_the_one_every_job_uploads():
    import _watchdog_log

    assert _popup_evidence.EVIDENCE_FOLDER == _watchdog_log.EVIDENCE_FOLDER
    diagnostics = _popup_evidence.Diagnostics(CASE, "retail")
    assert diagnostics.path({"RUNNER_TEMP": "/runner/tmp"}) == Path("/runner/tmp") / "invpw-evidence" / "popup-diagnostics" / ("%s-retail.json" % CASE)


# ---- the window's activation and focus at the click --------------------------------------------------------------------------------------------------------------------------------------

ACTIVE = {"chrome": {"active_window": True, "window_has_focus": True, "browsing_context_is_active": True}, "content": {"hasFocus": True, "visibilityState": "visible"}, "click_ack": None}


def test_every_select_records_the_activation_and_focus_of_the_window_before_the_click_and_after_it(monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    driver = FakeDriver(opens=("top",))
    with pytest.raises(AssertionError) as red:
        select_twin._steps(NoSites(), driver, CASE)
    record = _diagnostics_of(str(red.value))
    assert record["element"] == "frame"
    assert record["activation_at_click"] == ACTIVE and record["activation_after_click"] == ACTIVE
    assert driver.events[:3] == ["activation", "click", "activation"], "the first look is taken before the click is sent: %r" % driver.events


def test_a_window_that_was_not_active_at_the_click_says_so_for_each_part_in_the_record_of_a_failed_select(monkeypatch):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    with pytest.raises(AssertionError) as red:
        select_twin._steps(NoSites(), FakeDriver(opens=(), active=False), CASE)
    record = _diagnostics_of(str(red.value))
    assert record["activation_at_click"]["chrome"] == {"active_window": False, "window_has_focus": False, "browsing_context_is_active": False}
    assert record["activation_at_click"]["content"] == {"hasFocus": False, "visibilityState": "hidden"}


def test_the_ack_of_the_click_is_recorded_when_the_driver_has_one_and_none_when_it_has_not():
    driver = FakeDriver()
    assert _popup_evidence.look_at_activation(driver)["click_ack"] is None
    driver.last_click_ack = {"id": 7, "ok": True}
    assert _popup_evidence.look_at_activation(driver)["click_ack"] == {"id": 7, "ok": True}


def test_a_read_of_the_activation_that_fails_is_recorded_and_never_raised():
    got = _popup_evidence.look_at_activation(FakeDriver(activation_fails=True))
    assert set(got["errors"]) == {"chrome", "content"} and "RuntimeError: chrome is gone" in got["errors"]["chrome"] and "the page is gone" in got["errors"]["content"], got
    assert "chrome" not in got and "content" not in got


def test_the_record_of_a_run_that_passes_has_the_activation_of_each_select(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    select_twin._steps(NoSites(), FakeDriver(), CASE)
    saved = json.loads(next(Path(tmp_path).rglob("*.json")).read_text(encoding="utf-8"))
    for name in ("top", "frame"):
        assert saved["elements"][name]["activation_at_click"] == ACTIVE and saved["elements"][name]["activation_after_click"] == ACTIVE, name


def test_the_chrome_script_reads_the_four_things_the_diagnosis_names():
    for needle in ("Services.focus.activeWindow === win", "win.document.hasFocus()", "win.gBrowser.selectedBrowser.browsingContext.isActive"):
        assert needle in _popup_evidence.ACTIVATION_JS, needle
    assert "document.hasFocus()" in _popup_evidence.CONTENT_ACTIVATION_JS and "document.visibilityState" in _popup_evidence.CONTENT_ACTIVATION_JS
