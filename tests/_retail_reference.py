"""The retail reference of the chrome-scope twins: RETAIL Firefox 159, driven by Marionette alone (no Playwright), headed on a display of its own (the wrapper's mechanism); and one driver for it and for ours.

Playwright's own Firefox is not a reference for the popups the browser chrome opens (a select dropdown, a tooltip): nothing says its build takes ``-marionette``, and it is not the
browser a user runs. The reference of these twins is the official retail build, the one the capture rounds of RetailCaptures measured. The chrome-scope relations (the popup against its
element, the tooltip against the pointer) are read in the same way on both sides, from chrome scope through Marionette; the page and its input are driven by one small interface (``Driver``):
``goto``, ``eval`` (a JavaScript expression of the top document, as JSON), ``move``, ``click`` (the point of the top document, CSS pixels), ``wait_for_timeout`` and ``chrome``.

WHERE THE RETAIL BINARY COMES FROM. The file named by the environment variable ``INVPW_RETAIL_FIREFOX`` (the path of ``firefox.exe`` on Windows, of ``firefox`` on Linux, where the reference is Mozilla's own Linux 159 build, fetched and verified the same way
and extracted to ``<work>/extracted/firefox/firefox``): a missing variable or file is RED ("MISSING REFERENCE, reference unavailable"), never a skip. The launcher is the same on both: no ``.exe``, the display is one of its own, made as the wrapper makes ours (``_stock_twin.OwnDisplay``: ``make_virtual_display()``, an Xvfb on Linux, the desktop of the job on Windows), not the job's: the rows run pytest without xvfb-run.
The legs of the rows ``wrapper.e2e.stock_twin.select`` and ``wrapper.e2e.stock_twin.tooltip`` put it there with the mechanism the retail captures already use, in the repository oss-invisible/core: ``scripts/retail/firefox_build.py fetch
--version 159.0 --work DIR`` (it downloads ``Firefox Setup 159.0.exe`` and SHA256SUMS and SHA256SUMS.asc from archive.mozilla.org, checks the signature against the release key committed in
``captures/runner/``, checks the installer's sha256 against SHA256SUMS, extracts it with 7z and writes DIR/build.json with the path of firefox.exe).

HOW IT IS LAUNCHED (what ``scripts/retail/window_geometry/run_scale.py`` does for the captures): ``firefox -no-remote -profile <empty directory> -marionette``, with ``-remote-allow-system-access`` for the
chrome scope; the profile holds only ``user.js`` with ``marionette.port`` 0 (a free port, written to ``MarionetteActivePort``) and ``layout.css.devPixelsPerPx`` (the display scale of the case, the pref
ours and stock are launched with), and the prefs that stop the first-run pages. No policy file. The browser is closed with its whole tree when the block ends.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from _stock_twin import MARIONETTE_ARGS, SCALES_JS, BrokenControl, Chrome, OwnDisplay
from _waits import wait_until
from _window_origin import CASES, DEADLINE_S, launch_case

ENV_VARIABLE = "INVPW_RETAIL_FIREFOX"

#: What the profile of the retail browser holds besides the two prefs of the case: the first-run pages and the updater are off, nothing else.
PROFILE_PREFS = {
    "marionette.port": 0,
    "browser.shell.checkDefaultBrowser": False,
    "browser.aboutwelcome.enabled": False,
    "browser.startup.page": 0,
    "browser.startup.homepage": "about:blank",
    "startup.homepage_welcome_url": "",
    "startup.homepage_override_url": "",
    "browser.startup.homepage_override.mstone": "ignore",
    "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
    "app.update.auto": False,
    "app.update.checkInstallTime": False,
    "browser.tabs.warnOnClose": False,
}

PAGE_SCALES_EXPR = "({devicePixelRatio: window.devicePixelRatio, inner: [innerWidth, innerHeight], screen: [screen.width, screen.height]})"


class MissingReference(AssertionError):
    """No retail binary to compare with: red, and no finding about ours."""


def retail_executable() -> str:
    path = os.environ.get(ENV_VARIABLE, "")
    if not path or not Path(path).is_file():
        raise MissingReference("MISSING REFERENCE, no finding about ours: %s names no retail Firefox 159 (%r). The leg of the rows wrapper.e2e.stock_twin.select, wrapper.e2e.stock_twin.tooltip and wrapper.e2e.stock_twin.bodies installs it with "
                               "oss-invisible/core scripts/retail/firefox_build.py fetch --version 159.0 and sets the variable to the path of firefox.exe" % (ENV_VARIABLE, path))
    return path


def _user_js(prefs: Dict[str, Any]) -> str:
    return "".join("user_pref(%s, %s);\n" % (json.dumps(name), json.dumps(value)) for name, value in sorted(prefs.items()))


class Driver:
    """What a twin does with a page, on any browser. ``chrome.script(js, args)`` is chrome scope through Marionette."""

    chrome: Any
    #: Which browser this is, in the names of a record and of its evidence file.
    kind = "driver"
    #: The last ``click``, as the driver sent it: ``{"point": [x, y], "unit": ..., "device": [x, y]}`` (None before the first click).
    last_click: Optional[Dict[str, Any]] = None

    def goto(self, url: str) -> None:
        raise NotImplementedError

    def eval(self, expression: str) -> Any:
        """The value of a JavaScript expression in the top document (a JSON-able value)."""
        raise NotImplementedError

    def eval_in_frame(self, expression: str) -> Any:
        """The value of a JavaScript expression in the document of the first frame of the top document (a JSON-able value)."""
        raise NotImplementedError

    def move(self, x: float, y: float, steps: int = 1) -> None:
        raise NotImplementedError

    def click(self, x: float, y: float) -> None:
        raise NotImplementedError

    def wait_for_timeout(self, ms: int) -> None:
        raise NotImplementedError

    def scales(self) -> Dict[str, Any]:
        """The record of the scales: the page's (declared) and the chrome's, with the real ones of the screen."""
        out = {"page": self.eval(PAGE_SCALES_EXPR)}
        out.update(self.chrome.script(SCALES_JS))
        return out


class PlaywrightDriver(Driver):
    """Ours: a page of the wrapper's client, and the chrome of the engine through Marionette."""

    kind = "ours"

    def __init__(self, page, chrome: Chrome) -> None:
        self.page, self.chrome = page, chrome

    def goto(self, url: str) -> None:
        self.page.goto(url, wait_until="load", timeout=30000)

    def eval(self, expression: str) -> Any:
        return self.page.evaluate("() => (%s)" % expression)

    def eval_in_frame(self, expression: str) -> Any:
        frames = [frame for frame in self.page.frames if frame != self.page.main_frame]
        return frames[0].evaluate("() => (%s)" % expression)

    def move(self, x: float, y: float, steps: int = 1) -> None:
        self.page.mouse.move(x, y, steps=steps)

    def click(self, x: float, y: float) -> None:
        # the client sends the point in CSS pixels of the page; the device point is that times the page's (declared) scale
        try:
            scale = self.page.evaluate("() => window.devicePixelRatio")
            device: Optional[list] = [x * scale, y * scale]
        except Exception:       # noqa: BLE001  a record of the click never stops the click
            device = None
        self.last_click = {"point": [x, y], "unit": "CSS pixels of the page, as page.mouse.click sends them", "device": device}
        self.page.mouse.click(x, y)

    def wait_for_timeout(self, ms: int) -> None:
        self.page.wait_for_timeout(ms)


class RetailChrome:
    def __init__(self, session: "RetailSession") -> None:
        self._session = session

    def script(self, script: str, args: Tuple[Any, ...] = ()) -> Dict[str, Any]:
        return json.loads(self._session.call("chrome", "WebDriver:ExecuteScript", {"script": script, "args": list(args)})["value"])


#: Moves and presses at a point of the browser's content, from chrome, through the widget: a point of the top document (CSS pixels) plus the content area's own place in the window. Firefox 159's chrome
#: input is ``Window.synthesizeMouseEvent`` (offsets in CSS pixels of that window, a dictionary of Mozilla's fields for the event and one for the options); ``nsIDOMWindowUtils`` has no ``sendMouseEvent``
#: in 159 (tests/test_the_chrome_calls_of_the_tests_exist_in_firefox.py reads the names from Mozilla's sources). ``inputSource: 1`` is a mouse, as a user's.
#: ``isAsyncEnabled: true`` is the field of Mozilla's SynthesizeMouseEventOptions that Mozilla's own EventUtils.js sets when a test asks for ``asyncEnabled`` (EventUtils.js, synthesizeMouse, around
#: lines 784-851, passes it as ``isAsyncEnabled``). Without it (the webidl default is false) nsContentUtils::SendMouseEvent dispatches through ``widget->DispatchEvent`` and never through APZ
#: (nsContentUtils.cpp 10552-10560 at FIREFOX_159_0_RELEASE), the event has no valid layers id, and EventStateManager::DispatchCrossProcessEvent falls back to the TOP process
#: (EventStateManager.cpp 2199): a frame in another process never gets the move or the click, and the tooltip and the select of that frame fail on retail for a reason that is the driver's.
SEND_JS = """
const [type, x, y, button, clicks] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const b = win.gBrowser.selectedBrowser.getBoundingClientRect();
win.focus();
win.synthesizeMouseEvent(type, b.left + x, b.top + y, {button, clickCount: clicks, modifiers: 0, inputSource: 1}, {ignoreRootScrollFrame: false, isDOMEventSynthesized: true, isAsyncEnabled: true});
return JSON.stringify({ok: true, at: [b.left + x, b.top + y], dpr: win.devicePixelRatio});
"""


SIZE_JS = """
const win = Services.wm.getMostRecentWindow("navigator:browser");
return JSON.stringify({outer: [win.outerWidth, win.outerHeight], inner: [win.innerWidth, win.innerHeight]});
"""


#: Sets the outer size of the window in DEVICE pixels, from chrome scope: ``WebDriver:SetWindowRect`` takes whole CSS pixels only, and at a display scale of 2 the content area that ours declares
#: (``innerHeight`` 558.5 at 2.0) is an odd number of device pixels, which no whole CSS size of the outer window gives. ``resizeTo`` is this call after the conversion of CSS pixels to device pixels
#: (nsGlobalWindowOuter::SetOuterSize -> nsIBaseWindow.setSize), so the window is the same one.
RESIZE_JS = """
const [width, height] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const scale = win.devicePixelRatio;
win.docShell.treeOwner.QueryInterface(Ci.nsIBaseWindow).setSize(Math.round(width * scale), Math.round(height * scale), true);
return JSON.stringify({ok: true});
"""


#: Sizes the window so that its content area (``innerWidth`` x ``innerHeight`` of the chrome window, fractional CSS pixels) is the one asked, and reads the window's own frame in DEVICE pixels in the same
#: chrome read: frame = ``nsIBaseWindow.getSize`` (the whole window, device pixels) less the content area in device pixels (``inner * devicePixelRatio``, whole device pixels as the widget gives them).
#: The window is then set to the asked content area plus that frame, all in device pixels, so an odd number of device pixels (558.5 CSS = 1117 device at a scale of 2) is reachable, which no whole CSS
#: ``outerHeight`` is: ``outerWidth`` and ``outerHeight`` are whole CSS pixels (nsGlobalWindowOuter::GetOuterSize rounds, nsGlobalWindowOuter.cpp:3573), ``innerWidth`` and ``innerHeight`` are not.
CONTENT_JS = """
const [width, height] = arguments;
const win = Services.wm.getMostRecentWindow("navigator:browser");
const scale = win.devicePixelRatio;
const base = win.docShell.treeOwner.QueryInterface(Ci.nsIBaseWindow);
const w = {}, h = {};
base.getSize(w, h);
const frame = [w.value - Math.round(win.innerWidth * scale), h.value - Math.round(win.innerHeight * scale)];
const asked = [Math.round(width * scale) + frame[0], Math.round(height * scale) + frame[1]];
base.setSize(asked[0], asked[1], true);
return JSON.stringify({frame, asked, scale});
"""


class RetailSession:
    """Retail Firefox 159 with Marionette, headed, one profile; closed with its whole tree."""

    def __init__(self, executable: str, dpr: float) -> None:
        self.executable, self.dpr = executable, dpr
        self._context: Optional[str] = None
        self._process: Optional[subprocess.Popen] = None
        self._profile: Optional[str] = None
        self._marionette = None
        self._display: Optional[OwnDisplay] = None

    def __enter__(self) -> "RetailSession":
        import webfont_probe

        try:
            self._profile = tempfile.mkdtemp(prefix="invpw-retail-")
            prefs = dict(PROFILE_PREFS)
            prefs["layout.css.devPixelsPerPx"] = str(self.dpr)
            Path(self._profile, "user.js").write_text(_user_js(prefs), encoding="utf-8")
            self._display = OwnDisplay().__enter__()
            env = self._display.environ(dict(os.environ, MOZ_REMOTE_ALLOW_SYSTEM_ACCESS="1", MOZ_CRASHREPORTER_DISABLE="1"))
            self._process = subprocess.Popen([self.executable, "-no-remote", "-profile", self._profile] + MARIONETTE_ARGS + ["about:blank"], env=env,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            port = webfont_probe.marionette_active_port(Path(self._profile), timeout=120)
            self._marionette = webfont_probe._Marionette(port)
            self._marionette.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {}}})
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def call(self, context: str, command: str, params: Dict[str, Any]) -> Any:
        if self._context != context:
            self._marionette.call("Marionette:SetContext", {"value": context})
            self._context = context
        return self._marionette.call(command, params)

    def set_window_size(self, outer: Tuple[float, float]) -> Dict[str, Any]:
        """Sets the window's outer size to ``outer`` (CSS pixels of the chrome) and reads back the sizes the chrome window answers. The first call also puts it at the origin of the screen.

        Whole numbers go through Marionette (``WebDriver:SetWindowRect``, which takes only those); a size with a fraction (a content area of an odd number of device pixels at a scale of 2) is set
        from chrome scope in device pixels (``RESIZE_JS``)."""
        if all(float(v).is_integer() for v in outer):
            self.call("content", "WebDriver:SetWindowRect", {"x": 0, "y": 0, "width": int(outer[0]), "height": int(outer[1])})
        else:
            self.call("chrome", "WebDriver:ExecuteScript", {"script": RESIZE_JS, "args": [outer[0], outer[1]]})
        read = SIZE_JS
        out: Dict[str, Any] = {}
        for _ in range(int(DEADLINE_S * 10)):
            out = json.loads(self.call("chrome", "WebDriver:ExecuteScript", {"script": read, "args": []})["value"])
            if out["outer"] == [outer[0], outer[1]]:
                break
            time.sleep(0.1)
        return out

    def set_inner_size(self, inner: Tuple[float, float]) -> Dict[str, Any]:
        """Sets the window so that its content area is ``inner`` (CSS pixels of the chrome, fractions allowed) and reads back what the chrome window answers. The window is put at the origin of the screen.

        The frame is read in device pixels through the chrome (``CONTENT_JS``) and the window is set to ``inner`` plus that frame in device pixels. The answer has ``outer`` and ``inner`` (CSS pixels, as
        the window reads them: ``outer`` is whole), ``frame_device`` and ``asked_outer`` (device pixels, and the same in CSS pixels, the last fractional)."""
        self.call("content", "WebDriver:SetWindowRect", {"x": 0, "y": 0})
        asked = json.loads(self.call("chrome", "WebDriver:ExecuteScript", {"script": CONTENT_JS, "args": [inner[0], inner[1]]})["value"])
        out: Dict[str, Any] = {}
        for _ in range(int(DEADLINE_S * 10)):
            out = json.loads(self.call("chrome", "WebDriver:ExecuteScript", {"script": SIZE_JS, "args": []})["value"])
            if out["inner"] == [inner[0], inner[1]]:
                break
            time.sleep(0.1)
        out.update({"frame_device": asked["frame"], "asked_outer_device": asked["asked"], "asked_outer": [asked["asked"][i] / asked["scale"] for i in range(2)]})
        return out

    def __exit__(self, *exc) -> None:
        if self._marionette is not None:
            self._marionette.close()
        if self._process is not None:
            try:
                import psutil

                root = psutil.Process(self._process.pid)
                for child in root.children(recursive=True):
                    try:
                        child.kill()
                    except psutil.Error:
                        pass
                root.kill()
            except Exception:       # the process is gone already
                pass
            try:
                self._process.wait(30)
            except Exception:
                pass
        if self._display is not None:
            self._display.__exit__(None, None, None)
            self._display = None
        if self._profile is not None:
            shutil.rmtree(self._profile, ignore_errors=True)


class RetailDriver(Driver):
    kind = "retail"

    def __init__(self, session: RetailSession) -> None:
        self.session = session
        self.chrome = RetailChrome(session)

    def goto(self, url: str) -> None:
        self.session.call("content", "WebDriver:Navigate", {"url": url})
        wait_until(lambda: self.eval("document.readyState") == "complete", DEADLINE_S, lambda: self.wait_for_timeout(100))

    def eval(self, expression: str) -> Any:
        value = self.session.call("content", "WebDriver:ExecuteScript", {"script": "return JSON.stringify(%s);" % expression, "args": []})["value"]
        return json.loads(value) if value is not None else None

    def eval_in_frame(self, expression: str) -> Any:
        """Through Marionette: the first frame element becomes the context of the script, and the top document is the context again when the read ends."""
        found = self.session.call("content", "WebDriver:FindElement", {"using": "css selector", "value": "iframe"})["value"]
        self.session.call("content", "WebDriver:SwitchToFrame", {"id": found})
        try:
            value = self.session.call("content", "WebDriver:ExecuteScript", {"script": "return JSON.stringify(%s);" % expression, "args": []})["value"]
        finally:
            self.session.call("content", "WebDriver:SwitchToParentFrame", {})
        return json.loads(value) if value is not None else None

    def _send(self, kind: str, x: float, y: float, button: int = 0, clicks: int = 0) -> Dict[str, Any]:
        return self.chrome.script(SEND_JS, (kind, x, y, button, clicks))

    def move(self, x: float, y: float, steps: int = 1) -> None:
        # the pointer comes to the point in ``steps`` moves from the last one it made (a move to the point it is on makes no event, as on every browser)
        last = getattr(self, "_at", (x - 1, y - 1))
        for i in range(1, steps + 1):
            self._send("mousemove", last[0] + (x - last[0]) * i / steps, last[1] + (y - last[1]) * i / steps)
        self._at = (x, y)

    def click(self, x: float, y: float) -> None:
        self.move(x, y)
        down = self._send("mousedown", x, y, 0, 1)
        self._send("mouseup", x, y, 0, 1)
        # the point goes to the window's widget in CSS pixels of the chrome (the content area's place added); the device point is that times the chrome's scale
        at, scale = down.get("at"), down.get("dpr")
        self.last_click = {"point": at, "unit": "CSS pixels of the chrome window, as Window.synthesizeMouseEvent takes them",
                           "device": [at[0] * scale, at[1] * scale] if at and scale else None}

    def wait_for_timeout(self, ms: int) -> None:
        time.sleep(ms / 1000.0)


def size_by_content(session: Any, ours_inner: Any) -> Tuple[list, Dict[str, Any]]:
    """``(asked, got)``: the retail window sized so that its content area (``inner``) is the one of ours, whatever its frame is.

    Ours declares a frame of its own (the one of a Windows window), and the retail window has the one of its system and display (none on Xvfb without a window manager, 8x4 CSS pixels at a scale of 2 on
    a Windows runner), so the same OUTER size is not the same content area. The frame is read in exact device pixels through the chrome (``RetailSession.set_inner_size``) and the window is asked
    ours' inner size plus that frame. ``asked`` is the outer size asked (CSS pixels, fractional when the device pixels are odd at the scale), ``got`` what the window answers to it. The outer size the
    window reads back is not compared with ``asked``: ``outerWidth`` and ``outerHeight`` are whole CSS pixels (nsGlobalWindowOuter::GetOuterSize rounds, nsGlobalWindowOuter.cpp:3573), ``innerWidth``
    and ``innerHeight`` are fractional, so a content area of an odd number of device pixels at a scale of 2 has no outer size that reads back as asked."""
    got = session.set_inner_size((ours_inner[0], ours_inner[1]))
    return list(got["asked_outer"]), got


def run_retail_twin(case: str, firefox_binary: str, measure: Callable[[Driver], Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(retail's record, ours): the same ``measure(driver)`` on our engine and on the retail reference, one browser at a time. Needs MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1 for ours.

    Ours goes first, for its window: the retail window is given the SAME content area as ours (the maximized window of the case's declared screen, as ``launch_case`` makes it, read from the chrome
    window's ``innerWidth`` and ``innerHeight``) by ``size_by_content``: ours' inner size plus the frame the retail window shows, read in device pixels. The inner sizes both chrome windows answer are
    compared before anything is measured: when they differ the verdict is BROKEN CONTROL, not a finding about ours. The outer size the retail window reads back is not a condition (it is whole CSS
    pixels). Both sizes are in each record (``scales.chrome_outer``, ``scales.chrome_inner``), with the outer size the retail window was asked (``scales.window_asked_outer``)."""
    executable = retail_executable()
    with launch_case(firefox_binary, case, extra_args=MARIONETTE_ARGS, extra_prefs={"marionette.port": 0}) as browser:
        page = browser.new_page()       # first: the window the session below waits for
        chrome = Chrome(page)
        try:
            ours = measure(PlaywrightDriver(page, chrome))
        finally:
            chrome.close()
    with RetailSession(executable, CASES[case][0]) as session:
        asked, got = size_by_content(session, ours["scales"]["chrome_inner"])
        if got.get("inner") != ours["scales"]["chrome_inner"]:
            raise BrokenControl("BROKEN CONTROL, no finding about ours: the retail window was asked the outer size %r (the content area of ours %r plus its own frame; the outer size of ours is %r) and answers outer %r and inner %r; "
                                "ours has inner %r (case %s)"
                                % (asked, ours["scales"]["chrome_inner"], ours["scales"]["chrome_outer"], got.get("outer"), got.get("inner"), ours["scales"]["chrome_inner"], case))
        retail = measure(RetailDriver(session))
    retail["scales"]["window_asked_outer"] = asked
    return retail, ours
