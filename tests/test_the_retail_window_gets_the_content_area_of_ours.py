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
"""
from __future__ import annotations

import contextlib
import json

import pytest

import _retail_reference
from _stock_twin import BrokenControl

pytestmark = pytest.mark.unit

#: The two cases of the red run, as ours answers them: outer and inner size of the maximized window, CSS pixels of the chrome, and the frame of the retail window of that system.
CASES = {
    "linux 1920x1080-dpr1.0": ("1920x1080-dpr1.0", [1936, 1040], [1920, 1032], [0, 0]),
    "windows 1600x1200-dpr2.0": ("1600x1200-dpr2.0", [813, 565], [800, 558.5], [8, 4]),
    "equal frames": ("1920x1080-dpr1.0", [1936, 1040], [1920, 1032], [16, 8]),
}


class FakeRetailWindow:
    """What the retail window answers: it takes the outer size it is asked (down to ``minimum`` for its outer size) and its inner size is that less its own frame."""

    def __init__(self, frame, minimum=(0, 0)):
        self.frame, self.minimum, self.asked = frame, minimum, []

    def set_window_size(self, outer):
        self.asked.append([outer[0], outer[1]])
        got = [max(outer[0], self.minimum[0]), max(outer[1], self.minimum[1])]
        return {"outer": got, "inner": [got[0] - self.frame[0], got[1] - self.frame[1]]}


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
    case, outer, inner, frame = CASES[name]
    window = FakeRetailWindow(frame)
    retail, ours = twin(case, outer, inner, window)
    assert ours["scales"]["chrome_inner"] == inner
    last = window.asked[-1]
    assert [last[0] - frame[0], last[1] - frame[1]] == inner, (
        "%s: the retail window was last asked the outer size %r, which with its frame %r is not the content area of ours %r (asks: %r)" % (name, last, frame, inner, window.asked))
    assert retail["scales"]["window_asked_outer"] == last


def test_equal_frames_ask_the_outer_size_of_ours_once(twin):
    case, outer, inner, frame = CASES["equal frames"]
    window = FakeRetailWindow(frame)
    retail, _ = twin(case, outer, inner, window)
    assert window.asked == [outer] and retail["scales"]["window_asked_outer"] == outer


@pytest.mark.parametrize("name", ["linux 1920x1080-dpr1.0", "windows 1600x1200-dpr2.0"])
def test_a_window_that_cannot_get_the_content_area_of_ours_is_still_a_broken_control(twin, name):
    """The window has a minimum outer size above what the content area needs: its inner size stays above the one of ours after the second ask, as strict as before."""
    case, outer, inner, frame = CASES[name]
    window = FakeRetailWindow(frame, minimum=(outer[0] + 40, outer[1] + 40))
    with pytest.raises(BrokenControl) as raised:
        twin(case, outer, inner, window)
    assert "BROKEN CONTROL" in str(raised.value) and "ours has inner %r" % (inner,) in str(raised.value)


def test_a_window_that_answers_another_outer_size_than_asked_is_still_a_broken_control(twin):
    class Drifting(FakeRetailWindow):
        def set_window_size(self, outer):
            got = super().set_window_size(outer)
            return {"outer": [got["outer"][0] + 1, got["outer"][1]], "inner": [got["inner"][0] + 1, got["inner"][1]]}

    case, outer, inner, frame = CASES["windows 1600x1200-dpr2.0"]
    with pytest.raises(BrokenControl):
        twin(case, outer, inner, Drifting(frame))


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
