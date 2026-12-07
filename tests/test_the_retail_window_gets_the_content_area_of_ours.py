"""The retail window of a twin gets the CONTENT area of ours, not its outer size: the select and tooltip twins no longer end BROKEN CONTROL for a frame that differs.

Ours is launched as a real window with the frame of a Windows window that the engine declares; the retail window has the frame of its own system and display. The twin used to ask the retail window
the OUTER size of ours, which gives the same content area only when the two frames are equal (candidate run 46711902888, legs ``wrapper.e2e.stock_twin.select`` and ``.tooltip``, both systems):

* Linux, case 1920x1080-dpr1.0: "the retail window was asked the outer size of ours [1936, 1040] and answers outer [1936, 1040] and inner [1936, 1040]; ours has inner [1920, 1032]" (Xvfb has
  no window manager, so the retail frame is 0 and ours is 16x8);
* Windows, case 1600x1200-dpr2.0: asked outer [813, 565], retail answers inner [805, 561]; ours has inner [800, 558.5] (retail's frame is 8x4 CSS pixels at 96 DPI with only the scale pref raised, the
  one ours declares is 13x6.5).

``run_retail_twin`` now sizes the retail window by the content area of ours plus the frame the retail window shows, and compares the inner sizes as before. No browser: a fake retail window with a frame
of its own answers the sizes it is asked, and the chrome of ours is a fake with the sizes of the two cases above.

Known-bad input: the old code (the retail window asked ours' outer size) with each of the two frames; green: the same window asked the content area plus its own frame. The control is as strict as it
was: a window that cannot get the content area of ours (a minimum size, the screen) is still BROKEN CONTROL, and so is one that does not take the size it was asked.

The frame is read in exact device pixels (candidate run 46792115974): ``outerWidth`` and ``outerHeight`` are whole CSS pixels (nsGlobalWindowOuter::GetOuterSize rounds,
nsGlobalWindowOuter.cpp:3573) and ``innerWidth`` and ``innerHeight`` are fractional, so the frame as outer less inner is wrong by up to half a CSS pixel, and a content area of an odd number of
device pixels at a scale of 2 (558.5 CSS = 1117 device) has no outer size that reads back as asked (Linux dpr2.0: asked outer [800, 558.5], answers outer [800, 559] and inner [800, 558.5] = ours).
``size_by_content`` now sets the retail window to ours' inner size plus its frame in device pixels (``RetailSession.set_inner_size``); the hard control is the equality of the inner sizes, and the outer
size the window reads back is not a condition. An inner size that differs is still BROKEN CONTROL (Linux dpr1.25 and dpr1.5: the frame from the whole outer less the fractional inner made the
retail inner 0.4 and 0.33 CSS pixels smaller than ours).
"""
from __future__ import annotations

import contextlib
import json
import math

import pytest

import _retail_reference
from _stock_twin import BrokenControl

pytestmark = pytest.mark.unit

#: Cases: scale, outer and inner size of ours (CSS pixels of the chrome), the frame of the retail window in DEVICE pixels.
CASES = {
    "linux 1920x1080-dpr1.0": ("1920x1080-dpr1.0", 1.0, [1936, 1040], [1920, 1032], [0, 0]),
    "windows 1600x1200-dpr2.0": ("1600x1200-dpr2.0", 2.0, [813, 565], [800, 558.5], [16, 8]),
    "equal frames": ("1920x1080-dpr1.0", 1.0, [1936, 1040], [1920, 1032], [16, 8]),
    "linux dpr2.0 odd device height": ("1600x1200-dpr2.0", 2.0, [800, 559], [800, 558.5], [0, 0]),
    "windows dpr1.25 fractional inner": ("1920x1080-dpr1.25", 1.25, [1549, 830], [1548.8, 828.8], [16, 8]),
}


def _round(value):
    return int(math.floor(value + 0.5))


class FakeRetailWindow:
    """What the retail window answers: its frame is in device pixels, it takes the outer size it is asked in device pixels (down to ``minimum`` device pixels), reads the outer size back in WHOLE CSS
    pixels (as ``outerWidth`` does) and the inner size in CSS pixels as the device pixels over the scale (as ``innerWidth`` does)."""

    def __init__(self, scale, frame, minimum=(0, 0)):
        self.scale, self.frame, self.minimum, self.asked = scale, frame, minimum, []

    def set_inner_size(self, inner):
        asked = [_round(inner[i] * self.scale) + self.frame[i] for i in range(2)]
        self.asked.append(asked)
        device = [max(asked[i], self.minimum[i]) for i in range(2)]
        return {"outer": [_round(device[i] / self.scale) for i in range(2)], "inner": [(device[i] - self.frame[i]) / self.scale for i in range(2)],
                "frame_device": self.frame, "asked_outer_device": asked, "asked_outer": [asked[i] / self.scale for i in range(2)]}


@pytest.fixture
def twin(monkeypatch):
    """``run_retail_twin`` with no browser behind it: ours is a fake window of the sizes given, the retail window the fake above; returns the function that runs a case."""
    state = {}

    class FakeChrome:
        def __init__(self, page):
            pass

        def close(self):
            pass

    class FakeBrowser:
        def new_page(self):
            return object()

    @contextlib.contextmanager
    def launch_case(binary, case, **kwargs):
        yield FakeBrowser()

    class FakeSession:
        def __init__(self, executable, dpr):
            pass

        def __enter__(self):
            return state["window"]

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(_retail_reference, "retail_executable", lambda: "retail")
    monkeypatch.setattr(_retail_reference, "launch_case", launch_case)
    monkeypatch.setattr(_retail_reference, "Chrome", FakeChrome)
    monkeypatch.setattr(_retail_reference, "PlaywrightDriver", lambda page, chrome: object())
    monkeypatch.setattr(_retail_reference, "RetailSession", FakeSession)
    monkeypatch.setattr(_retail_reference, "RetailDriver", lambda session: object())

    def run(case, outer, inner, window):
        state["window"] = window
        return _retail_reference.run_retail_twin(case, "not-launched", lambda driver: {"scales": {"chrome_outer": outer, "chrome_inner": inner}})

    return run


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_retail_window_gets_the_content_area_of_ours_whatever_its_frame(twin, name):
    case, scale, outer, inner, frame = CASES[name]
    window = FakeRetailWindow(scale, frame)
    retail, ours = twin(case, outer, inner, window)
    assert ours["scales"]["chrome_inner"] == inner
    last = window.asked[-1]
    assert [last[i] - frame[i] for i in range(2)] == [_round(inner[i] * scale) for i in range(2)], (
        "%s: the retail window was last asked %r device pixels, which with its frame %r is not the content area of ours %r (asks: %r)" % (name, last, frame, inner, window.asked))
    assert retail["scales"]["window_asked_outer"] == [last[0] / scale, last[1] / scale]


def test_equal_frames_ask_the_content_area_of_ours_once(twin):
    case, scale, outer, inner, frame = CASES["equal frames"]
    window = FakeRetailWindow(scale, frame)
    twin(case, outer, inner, window)
    assert len(window.asked) == 1


def test_an_odd_number_of_device_pixels_is_not_a_broken_control_for_the_outer_size_it_reads_back(twin):
    """Linux dpr2.0, candidate run 46792115974: ours has inner height 558.5 CSS = 1117 device pixels; the retail window answers outer 559 (whole CSS pixels) and inner 558.5 = ours. The outer
    size it reads back differs from the one asked (558.5) and that is not a finding or a broken control: the inner sizes are equal."""
    case, scale, outer, inner, frame = CASES["linux dpr2.0 odd device height"]
    window = FakeRetailWindow(scale, frame)
    answer = window.set_inner_size(inner)
    window.asked.clear()
    assert answer["outer"] == [800, 559] and answer["asked_outer"] == [800, 558.5] and answer["inner"] == inner
    retail, _ = twin(case, outer, inner, window)
    assert retail["scales"]["window_asked_outer"] == [800, 558.5]


@pytest.mark.parametrize("name", ["linux 1920x1080-dpr1.0", "windows 1600x1200-dpr2.0"])
def test_a_window_that_cannot_get_the_content_area_of_ours_is_still_a_broken_control(twin, name):
    """The window has a minimum size above what the content area needs: its inner size stays above the one of ours, as strict as before."""
    case, scale, outer, inner, frame = CASES[name]
    window = FakeRetailWindow(scale, frame, minimum=(_round(outer[0] * scale) + 40, _round(outer[1] * scale) + 40))
    with pytest.raises(BrokenControl) as raised:
        twin(case, outer, inner, window)
    assert "BROKEN CONTROL" in str(raised.value) and "ours has inner %r" % (inner,) in str(raised.value)


@pytest.mark.parametrize("name,delta", [("windows dpr1.25 fractional inner", [0.4, 0]), ("linux dpr2.0 odd device height", [0, 0.33]), ("linux 1920x1080-dpr1.0", [1, 0])])
def test_a_window_whose_inner_size_differs_from_ours_is_a_broken_control(twin, name, delta):
    """Linux dpr1.25 and dpr1.5 of the candidate run: the retail inner was 0.4 and 0.33 CSS pixels smaller than ours. The inner size is the hard control, whatever the outer size reads back."""
    class Drifting(FakeRetailWindow):
        def set_inner_size(self, inner):
            got = super().set_inner_size(inner)
            got["inner"] = [got["inner"][i] - delta[i] for i in range(2)]
            return got

    case, scale, outer, inner, frame = CASES[name]
    with pytest.raises(BrokenControl) as raised:
        twin(case, outer, inner, Drifting(scale, frame))
    assert "ours has inner %r" % (inner,) in str(raised.value)


# ------------------------------------------------------------------------------------------------------------------ how the real session sets a size

class Recorder:
    """The Marionette calls of a ``RetailSession`` that is not started: what it sends for a size, and the sizes the chrome answers."""

    def __init__(self, session):
        self.calls = []
        session.call = self.call
        self.outer = None

    def call(self, context, command, params):
        self.calls.append((context, command, params))
        if command == "WebDriver:ExecuteScript" and "setSize" in params["script"]:
            self.outer = list(params["args"])
        elif command == "WebDriver:SetWindowRect":
            self.outer = [params["width"], params["height"]]
        elif command == "WebDriver:ExecuteScript":
            return {"value": json.dumps({"outer": self.outer, "inner": self.outer})}
        return {"value": None}


def test_a_whole_size_goes_through_marionette_and_a_fraction_through_the_chrome_in_device_pixels():
    session = _retail_reference.RetailSession("retail", 2.0)
    recorder = Recorder(session)
    session.set_window_size((808, 562))
    assert recorder.calls[0][1] == "WebDriver:SetWindowRect" and recorder.calls[0][2] == {"x": 0, "y": 0, "width": 808, "height": 562}
    session.set_window_size((808, 562.5))
    context, command, params = [c for c in recorder.calls if c[1] == "WebDriver:ExecuteScript" and "setSize" in c[2]["script"]][0]
    assert context == "chrome" and params["args"] == [808, 562.5]
    assert "Math.round(height * scale)" in params["script"] and "nsIBaseWindow" in params["script"]


class ContentRecorder:
    """The Marionette calls of a ``RetailSession`` that is not started, for ``set_inner_size``: the chrome script that sizes the window (``getSize``) and the one that reads it back."""

    def __init__(self, session, scale, frame):
        self.calls, self.scale, self.frame = [], scale, frame
        self.device = [0, 0]
        session.call = self.call

    def call(self, context, command, params):
        self.calls.append((context, command, params))
        if command == "WebDriver:ExecuteScript" and "getSize" in params["script"]:
            want = [_round(params["args"][i] * self.scale) for i in range(2)]
            self.device = [want[i] + self.frame[i] for i in range(2)]
            return {"value": json.dumps({"frame": self.frame, "asked": self.device, "scale": self.scale})}
        if command == "WebDriver:ExecuteScript":
            return {"value": json.dumps({"outer": [_round(self.device[i] / self.scale) for i in range(2)], "inner": [(self.device[i] - self.frame[i]) / self.scale for i in range(2)]})}
        return {"value": None}


def test_the_frame_is_read_and_the_size_set_in_device_pixels_in_one_chrome_script():
    session = _retail_reference.RetailSession("retail", 2.0)
    recorder = ContentRecorder(session, 2.0, [16, 8])
    got = session.set_inner_size((800, 558.5))
    scripts = [c for c in recorder.calls if c[1] == "WebDriver:ExecuteScript" and "getSize" in c[2]["script"]]
    assert len(scripts) == 1
    context, _, params = scripts[0]
    script = params["script"]
    assert context == "chrome" and params["args"] == [800, 558.5]
    assert "nsIBaseWindow" in script and "getSize(" in script and "setSize(" in script and "innerHeight * scale" in script and "frame[1]" in script
    assert got["inner"] == [800, 558.5] and got["outer"] == [808, 563]
    assert got["frame_device"] == [16, 8] and got["asked_outer_device"] == [1616, 1125] and got["asked_outer"] == [808, 562.5]
