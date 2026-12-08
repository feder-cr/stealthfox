"""An add-on that redirects a request to a resource it bundles: the page loads, the browser stays up.

Playwright issue #644: with uBO Lite installed, the parent process exited with SIGSEGV (since firefox-69) when the add-on's declarativeNetRequest rule
redirected an image (`/img/ads/spinner.png`) to the stub it bundles. The channel the redirect arrives on is a moz-extension:// channel whose listener
in the parent is nsBaseParentChannel: its OnStartRequest answers NS_BINDING_ABORTED (the child loads the resource itself) and its OnDataAvailable is
a MOZ_CRASH. Juggler forwarded that channel's notifications to the listener and swallowed the refusal, so the data reached the MOZ_CRASH. The series
fixes it where it is born (automation/juggler NetworkObserver.js, `_forwardToOriginalListener`).

The add-on is the signed uBO Lite of ci/addon-redirect.pin.json: the engine loads only signed add-ons, as retail does, so the test cannot make its
own. The lab places it before the tests (scripts/ci_lab_addon.py fetch, INVPW_LAB_ADDON_XPI); a test reaches no site, and without the variable this
test is red. The add-on goes into the test's own profile (`extensions/<id>.xpi`, the profile scope enabled), never into the engine's folder.

What the page reads: `naturalWidth` of the image. The server answers `/img/ads/spinner.png` with 8 bytes that are no image (0 without the add-on);
uBO Lite's stub is a 1x1 image (1 with the add-on): the redirect happened, the page loaded it, and the browser answers after it.
"""
from __future__ import annotations

import json
import os
import threading
import zipfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from _servers import LocalServer

pytestmark = pytest.mark.e2e

ENV = "INVPW_LAB_ADDON_XPI"
#: The profile scope (1) among the scopes an add-on may be installed from, and none of them disabled at startup: a signed add-on in the profile's
#: extensions folder is enabled at the first launch.
PREFS = {"extensions.autoDisableScopes": 0, "extensions.enabledScopes": 15}
PAGE = b'<!doctype html><html><body><img id="ad" src="/img/ads/spinner.png"></body></html>'
NOT_AN_IMAGE = b"\x89PNG\r\n\x1a\n"


class _Site(BaseHTTPRequestHandler):
    def do_GET(self):
        body, kind = (PAGE, "text/html") if self.path == "/" else (NOT_AN_IMAGE, "image/png")
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    server = LocalServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield "http://127.0.0.1:%d/" % server.server_port
    finally:
        server.shutdown()
        server.server_close()


def _addon() -> Path:
    path = os.environ.get(ENV)
    if not path or not Path(path).is_file():
        pytest.fail("%s names no file (%r): the lab step `python scripts/ci_lab_addon.py fetch` did not run before the tests" % (ENV, path))
    return Path(path)


def _addon_id(xpi: Path) -> str:
    with zipfile.ZipFile(xpi) as z:
        manifest = json.loads(z.read("manifest.json"))
    return (manifest.get("browser_specific_settings") or manifest.get("applications"))["gecko"]["id"]


def _image_width(firefox_binary, site, profile, xpi=None):
    from invisible_playwright import InvisiblePlaywright

    if xpi is not None:
        (profile / "extensions").mkdir(parents=True)
        (profile / "extensions" / (_addon_id(xpi) + ".xpi")).write_bytes(xpi.read_bytes())
    with InvisiblePlaywright(binary_path=firefox_binary, headless=True, seed=1, profile_dir=profile, extra_prefs=PREFS) as browser:
        page = browser.new_page()
        page.goto(site, wait_until="load")
        width = page.evaluate("document.getElementById('ad').naturalWidth")
        assert page.evaluate("1 + 1") == 2, "the browser answers after the load"
        return width


def test_an_add_on_redirect_of_an_image_to_its_bundled_resource_loads_the_page(firefox_binary, site, tmp_path):
    xpi = _addon()
    assert _image_width(firefox_binary, site, tmp_path / "with-the-add-on", xpi) == 1, (
        "the add-on's stub (1x1) is what the page shows: the redirect happened and the page loaded")


def test_without_the_add_on_the_same_page_shows_what_the_server_answers(firefox_binary, site, tmp_path):
    """The control: the same page with no add-on gets the server's 8 bytes, which are no image (0)."""
    assert _image_width(firefox_binary, site, tmp_path / "without") == 0
