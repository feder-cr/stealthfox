"""Which character does the engine mask a password field with, as a page reads it? (a measurement on a branch of its own, not a gate)

    python scripts/hunt_password_mask.py --binary PATH --out DIR [--seeds 21 4]

The launch is the product's: InvisiblePlaywright(seed=..., binary_path=..., headless=True), which on Linux is a real window on a
private virtual display (Xvfb). The page (scripts/hunt_password_mask_page.html, the same bytes as the retail capture's page) reads the
scrollWidth of a password field of 40 "a" and the widths of 40 of each candidate mask character in the same box styles, in Arial 16px
and in the default font of an input. Writes OUT/result.json: per seed the page's whole reading, plus the engine binary's sha256, the
fonts the host has and what fontconfig answers for the generic families.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import shutil
import socketserver
import subprocess
import tempfile
import threading
from pathlib import Path

PAGE = Path(__file__).resolve().parent / "hunt_password_mask_page.html"


class _Handler(http.server.SimpleHTTPRequestHandler):
    def do_POST(self):  # the page posts its result; the run reads window.__result, so the body is only drained
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _run(cmd: list) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return "error: %r" % (exc,)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--binary", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seeds", type=int, nargs="+", default=[21, 4])
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    from invisible_playwright import InvisiblePlaywright

    meta = {"binary": args.binary, "binary_sha256": _sha256(Path(args.binary)),
            "fc_list_families": sorted(set(_run(["fc-list", ":", "family"]).splitlines())),
            "fc_match": {name: _run(["fc-match", name]) for name in ("sans-serif", "serif", "monospace", "system-ui", "Arial")}}
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copyfile(PAGE, Path(tmp) / "index.html")
        handler = lambda *a, **k: _Handler(*a, directory=tmp, **k)  # noqa: E731
        with socketserver.TCPServer(("127.0.0.1", 0), handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = "http://127.0.0.1:%d/index.html?dpr1" % server.server_address[1]
            results = {}
            for seed in args.seeds:
                with InvisiblePlaywright(seed=seed, binary_path=args.binary, headless=True) as browser:
                    page = browser.new_context().new_page()
                    page.goto(url, timeout=30_000)
                    page.wait_for_function("window.__result !== undefined && document.title === 'done'", timeout=30_000)
                    results[str(seed)] = page.evaluate("window.__result")
            server.shutdown()
    record = {"meta": meta, "results": results}
    (args.out / "result.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for seed, res in results.items():
        if "error" in res:
            print("seed %s: ERROR %s" % (seed, res["error"]))
            continue
        for font, r in res["fonts"].items():
            print("seed %s %s: password(40a) scrollWidth=%s verdict(text_input)=%s verdict(span)=%s verdict(per_char)=%s"
                  % (seed, font, r["password"]["40"]["scrollWidth"], r["verdict"]["by_text_input_scrollWidth"],
                     r["verdict"]["by_span_width"], r["verdict"]["by_per_char"]))
    return 0 if all("error" not in r for r in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
