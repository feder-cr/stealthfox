"""The signed add-on of a CI leg's e2e of an add-on redirect: downloaded once by the lab, checked against its pin, never by a test.

    python scripts/ci_lab_addon.py fetch [--pin ci/addon-redirect.pin.json] [--out DIR]   # downloads, checks, exports INVPW_LAB_ADDON_XPI

Why this exists: playwright issue #644 is a crash of the engine's parent when an add-on's declarativeNetRequest rule redirects a request to a resource the
add-on bundles. The e2e that closes it needs a real add-on with such a rule, and the engine loads only signed add-ons (as retail does), so the test cannot
build one. A test reaches no site; the lab does, before the tests, as it does for the GeoIP database (ci_lab_geoip.py) and the security state
(ci_lab_security_state.py). `fetch` downloads the URL of the pin (three tries), refuses a file whose size or sha256 is not the pin's, keeps it in DIR (the
runner's temporary folder by default) and writes ``INVPW_LAB_ADDON_XPI=<absolute file>`` to ``$GITHUB_ENV`` (every later step of the job sees it), or to
stdout when there is none. A file already in DIR with the pinned sha256 is used as it is.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ENV = "INVPW_LAB_ADDON_XPI"
ROOT = Path(__file__).resolve().parents[1]


class Refused(Exception):
    pass


def load_pin(path) -> dict:
    try:
        pin = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused("the pin %s cannot be read: %s" % (path, exc))
    if not isinstance(pin, dict):
        raise Refused("the pin %s is not an object" % path)
    sha = pin.get("sha256")
    if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise Refused("the pin %s has no sha256 that is a sha256" % path)
    if not isinstance(pin.get("url"), str) or not pin["url"].startswith("https://"):
        raise Refused("the pin %s has no https url" % path)
    if not isinstance(pin.get("bytes"), int) or pin["bytes"] <= 0:
        raise Refused("the pin %s has no size in bytes" % path)
    return pin


def check(data: bytes, pin: dict) -> None:
    if len(data) != pin["bytes"]:
        raise Refused("the add-on has %d bytes, the pin says %d" % (len(data), pin["bytes"]))
    got = hashlib.sha256(data).hexdigest()
    if got != pin["sha256"]:
        raise Refused("the add-on has sha256 %s, the pin says %s" % (got, pin["sha256"]))


def fetch(pin: dict, out: Path, opener=None, sleep=time.sleep, tries: int = 3) -> Path:
    """The checked file in `out` (named after its sha256): the one already there, or the download of the pin's url."""
    opener = opener or urllib.request.urlopen
    out.mkdir(parents=True, exist_ok=True)
    target = out / ("addon-%s.xpi" % pin["sha256"][:16])
    if target.is_file():
        check(target.read_bytes(), pin)
        return target.resolve()
    problem = None
    for attempt in range(tries):
        if attempt:
            sleep(5 * attempt)
        try:
            with opener(pin["url"], timeout=120) as response:
                data = response.read()
        except OSError as exc:
            problem = "%s: %s" % (type(exc).__name__, exc)
            continue
        check(data, pin)
        target.write_bytes(data)
        return target.resolve()
    raise Refused("the add-on could not be downloaded from %s after %d tries: %s" % (pin["url"], tries, problem))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--pin", default=str(ROOT / "ci" / "addon-redirect.pin.json"))
    f.add_argument("--out", default=os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    ns = ap.parse_args(argv)
    try:
        path = fetch(load_pin(ns.pin), Path(ns.out) / "lab-addon")
    except Refused as exc:
        print("ci_lab_addon: %s" % exc, file=sys.stderr)
        return 1
    line = "%s=%s" % (ENV, path)
    env_file = os.environ.get("GITHUB_ENV")
    if env_file:
        with open(env_file, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    else:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
