"""The fontconfig rules of the host do not change a pixel of the text a page reads (e2e, Linux, a gate test that asserts the principle: same seed, same bytes).

Why Linux only: fontconfig exists only there. On Windows DirectWrite draws the text, with no rule of a user in between, so this test has no
Windows form (the row of ``ci/required-suites.json`` says so: ``linux_only``).

The question. The engine draws a face with the parameters of its fontconfig pattern: ``rgba``, ``lcdfilter``, ``autohint``, ``embeddedbitmap``,
``hintstyle`` and ``antialias``. On a machine, those are rules of a user (``~/.config/fontconfig``) or of the system (``/etc/fonts``), and the page
reads their effect (``getImageData`` of a canvas with text). A value a page reads must not depend on the machine. The engine runs fontconfig on its
own empty configuration: it reads no ``fonts.conf``, no rule, no cache folder and no GTK or Xft option, so every rule below must change nothing.

How a rule enters. As the rule of a host does, system-wide: ``/etc/fonts/local.conf``, the file the system ``fonts.conf`` includes for the rules of the
administrator, written with ``sudo`` (the runner has it without a password) just before the launch and put back as it was (or removed, if there was
none) when the launch ends, whatever its outcome. Not through the environment: the core owns ``XDG_CONFIG_HOME`` and ``XDG_CONFIG_DIRS`` and points
both at empty folders of its own, and removes ``FONTCONFIG_*`` and ``FC_*``, so no variable the test sets can carry a rule to the engine, and a test
built on one would be green for the wrong reason. The files of the system are where a host can still put a rule, and where the engine must not read it.

What is drawn. One local page (http://127.0.0.1, a secure context, so ``crypto.subtle`` answers) draws ``fillText`` with the same seed in every launch:

  * on two canvases per row: (a) OPAQUE, ``getContext('2d', {alpha: false})``, white fill first (Skia turns subpixel anti-aliasing on only for an
    opaque canvas: ``SetPermitSubpixelAA(IsOpaque)``, which is where ``rgba`` and ``lcdfilter`` show); (b) the DEFAULT one, white fill first too,
    so that the only difference between the two is the opacity of the canvas;
  * with fonts of the engine's bundle (the manifest of the core: ``tests/_font_names.py``): Arial (Latin), SimSun and MS Gothic (CJK). The two CJK
    faces are the ones of the bundle that ship embedded bitmaps on a retail Windows (SimSun at 12 to 16 px, MS Gothic at its small sizes), so they
    are where ``embeddedbitmap`` can show; Arial and its outlines are the control that has none;
  * at 9, 11, 12, 13 and 16 px, one row per (font, size) and canvas.

Each row returns the sha256 of the ``getImageData`` bytes, the number of pixels with R != G or G != B (subpixel anti-aliasing: grayscale text has
none), the number of pixels that are not white (the text is there) and the width ``measureText`` gives.

Seven launches, one engine, one seed, each with its own ``/etc/fonts/local.conf``:

  1. nothing: a ``local.conf`` with no rule (the rules of the machine, whatever they are);
  2. ``rgba=none`` and ``lcdfilter=lcdnone`` (the runner's own rules say rgba=rgb: this is the other side of it);
  3. ``rgba=bgr``;
  4. ``embeddedbitmap=false``;
  5. ``autohint=true``;
  6. ``hintstyle=hintfull`` and ``antialias=false`` (the two the engine declares: a rule of a user must not move them either);
  7. a rule that really moves ``system-ui`` inside fontconfig: ``<match target="pattern">`` on the family ``system-ui``, ``<edit name="family"
     mode="prepend_first" binding="strong">`` of a face every runner has (the engine builds exactly such a pattern for a generic family:
     FC_FAMILY = "system-ui", FC_SCALABLE, FC_LANG, then ``FcConfigSubstitute`` and ``FcFontSort``).

Each is a separate configuration. The positive control: before each engine starts, ``fc-match`` runs on the HOST, in the environment of the test process
(less ``FONTCONFIG_*`` and ``FC_*``), and says whether the rule is in force; a launch whose rule is not in force measures nothing and the test says so,
and fails: a launch that measures nothing is not a pass (the raw lines are in ``result.json``). Why the system-ui rule did not take in the measurement of the old engine (run 45078210028): ``fc-match
system-ui`` PARSES its argument as a fontconfig name, in which ``-`` starts the size (``family-size``), so fontconfig matched the family ``system``
and the rule on ``system-ui`` never fired. The test asks ``fc-match`` for ``system\\-ui`` (the hyphen escaped), which is the family the engine builds.

The assertions:
  * every launch has its rule in force in fontconfig itself (the host control above), and every row drew text (a blank canvas would equal any other);
  * every launch gives the same pixel hashes as launch 1, row by row, for the opaque canvas and for the default one;
  * with the rule on ``system-ui``, a page reads the same computed ``font-family`` and the same widths (canvas and layout, Latin and CJK) as in launch 1.

Red on the old engine (run 45078210028: ``rgba=none`` with ``lcdfilter=none`` changed 11 of 15 opaque rows, and ``embeddedbitmap=false`` changed 8 of 15
rows on both canvases): the rules reach the face through the host's configuration. Green on the engine that runs fontconfig on its own empty one.

Evidence, whatever the verdict: when ``RUNNER_TEMP`` is set the test writes ``result.json`` under ``$RUNNER_TEMP/invpw-evidence/fontconfig-rules/``: per
launch, the configuration, the hashes and subpixel counts by row, the reads of ``system-ui``, what ``fc-match`` says and the ``FONTCONFIG_*`` / ``FC_*``
variables seen in the engine's processes. A table is printed (launch by canvas: same or different from launch 1, subpixel pixels in total). A failure to
write it never changes the outcome.

Run: pytest tests/test_the_host_fontconfig_rules_do_not_reach_the_text_pixels_linux_e2e.py -m e2e -v -s
"""
from __future__ import annotations

import contextlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from test_a_screenshot_draws_the_text_of_the_bundled_fonts_as_the_content_does_e2e import EVIDENCE_FOLDER

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="fontconfig is the Linux font system"),
]

SEED = 21

#: (font, text, why). The text of each is in the writing the face draws.
FONTS = [
    ("Arial", "Hamburgefonstiv 0123456789 éèàü", "Latin outlines: the control, no embedded bitmaps"),
    ("SimSun", "中文汉字测试 ABC abc 0123", "CJK, embedded bitmaps at 12-16 px on a retail Windows"),
    ("MS Gothic", "日本語のテキスト ABC abc ｱｲｳｴｵ", "CJK, embedded bitmaps at its small sizes"),
]
SIZES = [9, 11, 12, 13, 16]
CANVASES = ["opaque", "default"]

#: A face a runner has, whose family differs from the one fontconfig answers to ``system-ui`` by default (a sans): the rule of the last launch
#: puts it first.
HOST_FACE_CANDIDATES = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "DejaVu Serif"),
    ("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf", "Liberation Serif"),
]

#: The system-wide file of the rules of a host; the system ``fonts.conf`` includes it.
LOCAL_CONF = Path("/etc/fonts/local.conf")

#: name of the launch -> the rules, ``(property, kind, value)``. The ``local.conf`` of a launch holds them and nothing else.
LAUNCHES = [
    ("1_nothing", []),
    ("2_rgba_none_lcdnone", [("rgba", "const", "none"), ("lcdfilter", "const", "lcdnone")]),
    ("3_rgba_bgr", [("rgba", "const", "bgr")]),
    ("4_embeddedbitmap_off", [("embeddedbitmap", "bool", "false")]),
    ("5_autohint", [("autohint", "bool", "true")]),
    ("6_hintfull_antialias_off", [("hintstyle", "const", "hintfull"), ("antialias", "bool", "false")]),
    ("7_system_ui_prepend", []),
]
SYSTEM_UI_LAUNCH = "7_system_ui_prepend"
BASE_LAUNCH = "1_nothing"
#: The pattern the engine builds for a generic family (``gfxFcPlatformFontList::FindGenericFamilies``: FC_FAMILY = the generic name, FC_SCALABLE true,
#: FC_LANG = the sample language), written as ``fc-match`` reads a name: the hyphen of ``system-ui`` is escaped, or it starts the size.
ENGINE_PATTERN = "system\\-ui:scalable=true:lang=en"
PROPERTIES = ("rgba", "lcdfilter", "autohint", "embeddedbitmap", "hintstyle", "antialias")
#: What ``fc-match -f '%{property}'`` prints for the configuration of each launch: the integers are fontconfig's own constants (FC_RGBA_BGR 2,
#: FC_RGBA_NONE 5, FC_LCD_NONE 0, FC_HINT_FULL 3), a boolean prints True or False. The raw ``fc-match -v`` lines of every launch are in result.json
#: beside them. A value that is not the one written here still counts as the rule in force when it is DIFFERENT from what launch 1 prints for the
#: same property (the form is uncertain, the move is not); both are recorded.
EXPECTED_FC = {
    "2_rgba_none_lcdnone": {"rgba": "5", "lcdfilter": "0"},
    "3_rgba_bgr": {"rgba": "2"},
    "4_embeddedbitmap_off": {"embeddedbitmap": "False"},
    "5_autohint": {"autohint": "True"},
    "6_hintfull_antialias_off": {"hintstyle": "3", "antialias": "False"},
}

#: Draws every row. ``args`` = [fonts, sizes]. Returns [{canvas, font, size, sha256, subpixel, ink, width, fallback_width}].
ROWS_JS = """async (args) => {
  const [fonts, sizes] = args;
  const hex = (buf) => Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join('');
  const fnv = (bytes) => { let h = 0x811c9dc5; for (let i = 0; i < bytes.length; i++) { h ^= bytes[i]; h = Math.imul(h, 0x01000193) >>> 0; } return 'fnv:' + h.toString(16); };
  const out = [];
  for (const kind of ['opaque', 'default']) {
    for (const [family, text] of fonts) {
      for (const size of sizes) {
        const c = document.createElement('canvas'); c.width = 400; c.height = size * 2 + 12;
        const x = kind === 'opaque' ? c.getContext('2d', {alpha: false}) : c.getContext('2d');
        x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height);
        x.fillStyle = '#000'; x.textBaseline = 'alphabetic';
        x.font = size + 'px "' + family + '"';
        x.fillText(text, 4, size + 4);
        const width = x.measureText(text).width;
        x.font = size + 'px "NoSuchFamilyForTheFallback"';
        const fallback_width = x.measureText(text).width;
        const data = x.getImageData(0, 0, c.width, c.height).data;
        let subpixel = 0, ink = 0;
        for (let i = 0; i < data.length; i += 4) {
          if (data[i] !== data[i + 1] || data[i + 1] !== data[i + 2]) subpixel++;
          if (data[i] !== 255 || data[i + 1] !== 255 || data[i + 2] !== 255) ink++;
        }
        const sha256 = (window.crypto && crypto.subtle) ? hex(await crypto.subtle.digest('SHA-256', data)) : fnv(data);
        out.push({canvas: kind, font: family, size, sha256, subpixel, ink, width, fallback_width});
      }
    }
  }
  return out;
}"""

#: What a page reads of ``system-ui``.
SYSTEM_UI_JS = """() => {
  const latin = 'Hamburgefonstiv 0123456789', cjk = '\\u4e2d';
  const span = (text) => { const s = document.createElement('span'); s.style.cssText = 'position:absolute;left:-9999px;white-space:pre;font:16px system-ui'; s.textContent = text; document.body.appendChild(s); return s; };
  const a = span(latin), b = span(cjk);
  const x = document.createElement('canvas').getContext('2d');
  x.font = '16px system-ui';
  const out = {
    computed_font_family: getComputedStyle(a).fontFamily,
    canvas_font: x.font,
    canvas_width_latin: x.measureText(latin).width,
    canvas_width_cjk: x.measureText(cjk).width,
    dom_width_latin: a.getBoundingClientRect().width,
    dom_width_cjk: b.getBoundingClientRect().width,
  };
  a.remove(); b.remove();
  return out;
}"""

_PAGE = b"<!doctype html><meta charset=utf-8><title>fcrules</title><body style='margin:0;background:#fff'>"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(_PAGE)))
        self.end_headers()
        self.wfile.write(_PAGE)

    def log_message(self, *args, **kwargs):
        pass


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _evidence_dir():
    base = os.environ.get("RUNNER_TEMP")
    return Path(base) / EVIDENCE_FOLDER / "fontconfig-rules" if base else None


def _config_text(name: str, rules, host_family: str) -> str:
    """The ``/etc/fonts/local.conf`` of a launch: its rules and nothing else (the system ``fonts.conf`` includes it)."""
    parts = ['<?xml version="1.0"?>', '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">', "<fontconfig>"]
    if name == SYSTEM_UI_LAUNCH:
        # STRONG, and first: the face comes before ``system-ui`` and before every family the rules of the system add behind it.
        parts.append('  <match target="pattern">')
        parts.append('    <test qual="any" name="family"><string>system-ui</string></test>')
        parts.append('    <edit name="family" mode="prepend_first" binding="strong"><string>%s</string></edit>' % host_family)
        parts.append("  </match>")
    for target in ("pattern", "font"):
        if rules:
            parts.append('  <match target="%s">' % target)
            for prop, kind, value in rules:
                parts.append('    <edit name="%s" mode="assign"><%s>%s</%s></edit>' % (prop, kind, value, kind))
            parts.append("  </match>")
    parts.append("</fontconfig>")
    return "\n".join(parts) + "\n"


def _fc_env() -> dict:
    """The environment ``fc-match`` runs in: the test's own, without the variables the core strips."""
    return {k: v for k, v in os.environ.items() if not k.startswith(("FONTCONFIG_", "FC_"))}


def _sudo(*argv: str, data: bytes | None = None) -> subprocess.CompletedProcess:
    """``sudo`` without a password prompt (``-n``): a runner without it fails here, loudly, and the test says so."""
    return subprocess.run(["sudo", "-n", *argv], input=data, capture_output=True, timeout=60)


@contextlib.contextmanager
def _system_rule(text: str):
    """``/etc/fonts/local.conf`` holds ``text`` inside the block; on the way out, whatever happened, the file is what it was before (or is removed, if there
    was none). A host that cannot be written to is a failure of the test, never a launch without its rule."""
    original = LOCAL_CONF.read_bytes() if LOCAL_CONF.is_file() else None
    try:
        done = _sudo("tee", str(LOCAL_CONF), data=text.encode("utf-8"))
        assert done.returncode == 0, "cannot write %s with sudo: %s" % (LOCAL_CONF, done.stderr.decode("utf-8", "replace").strip())
        yield
    finally:
        if original is None:
            done = _sudo("rm", "-f", str(LOCAL_CONF))
        else:
            done = _sudo("tee", str(LOCAL_CONF), data=original)
        assert done.returncode == 0, "cannot put %s back with sudo: %s" % (LOCAL_CONF, done.stderr.decode("utf-8", "replace").strip())


def _fc_match(env: dict, pattern: str, fmt: str) -> str:
    done = subprocess.run(["fc-match", "-f", fmt, pattern], env=env, capture_output=True, text=True, timeout=60)
    return done.stdout.strip()


def _what_fontconfig_says() -> dict:
    """What fontconfig itself says on the host with the rule of this launch in place (the host tool, not the browser): the value of each property, the raw
    ``fc-match -v`` lines of them, and the family it answers to ``system-ui`` (the pattern the engine builds)."""
    out = {}
    env = _fc_env()
    try:
        for key in PROPERTIES:
            out[key] = _fc_match(env, "sans", "%%{%s}" % key)
        verbose = subprocess.run(["fc-match", "-v", "sans"], env=env, capture_output=True, text=True, timeout=60).stdout
        out["raw"] = [line.strip() for line in verbose.splitlines() if line.strip().split(":", 1)[0] in PROPERTIES + ("hinting",)]
        out["system-ui_engine_pattern_family"] = _fc_match(env, ENGINE_PATTERN, "%{family}")
        out["system-ui_engine_pattern_asked"] = _fc_match(env, ENGINE_PATTERN, "%{pattern}")[:300]
        out["sans_family"] = _fc_match(env, "sans", "%{family}")
    except Exception as exc:  # recorded; the precondition below then names it
        out["error"] = repr(exc)
    return out


def _rule_in_force(name: str, said: dict, base_said: dict, host_family: str) -> dict:
    """The precondition of a launch, decided BEFORE its engine starts: does fontconfig on the host apply the rule? A launch whose
    rule is not in force measures nothing (it would equal launch 1 whatever the engine does)."""
    problems, notes = [], []
    if "error" in said:
        problems.append("fc-match could not be run: %s" % said["error"])
    for prop, want in EXPECTED_FC.get(name, {}).items():
        got = said.get(prop)
        if got == want:
            continue
        if got and got != base_said.get(prop):
            notes.append("%s prints %r, not %r, and it is not what launch 1 prints (%r): the form is uncertain, the move is not"
                         % (prop, got, want, base_said.get(prop)))
        else:
            problems.append("%s: fc-match prints %r (launch 1 prints %r), the rule wants %r" % (prop, got, base_said.get(prop), want))
    if name == SYSTEM_UI_LAUNCH:
        got = said.get("system-ui_engine_pattern_family", "")
        if not got.startswith(host_family):
            problems.append("fc-match %s answers %r (launch 1: %r), the rule wants %r"
                            % (ENGINE_PATTERN, got, base_said.get("system-ui_engine_pattern_family"), host_family))
        if got and got == base_said.get("system-ui_engine_pattern_family"):
            problems.append("fc-match %s answers %r, the same as with no rule: the rule moved nothing" % (ENGINE_PATTERN, got))
    return {"ok": not problems, "problems": problems, "notes": notes}


def _engine_environ(binary: str) -> dict:
    """Evidence only: the processes of the engine seen in ``/proc`` and any ``FONTCONFIG_*`` / ``FC_*`` in their environment (the core removes them)."""
    seen = {"processes": 0, "fontconfig_variables": []}
    try:
        real = os.path.realpath(binary)
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            try:
                argv0 = Path(entry.path, "cmdline").read_bytes().split(b"\0")[0].decode("utf-8", "replace")
                if os.path.realpath(argv0) != real:
                    continue
                env = dict(item.partition(b"=")[::2] for item in Path(entry.path, "environ").read_bytes().split(b"\0") if item)
            except OSError:
                continue
            seen["processes"] += 1
            seen["fontconfig_variables"] += sorted(k.decode("utf-8", "replace") for k in env if k.startswith((b"FONTCONFIG_", b"FC_")))
    except Exception as exc:
        seen["error"] = repr(exc)
    return seen


def _launch(binary: str, url: str) -> dict:
    from invisible_playwright import InvisiblePlaywright

    result = {}
    # A FONTCONFIG_FILE or FONTCONFIG_PATH of the runner is taken off: with one of them, the system ``fonts.conf`` would not be read, nor would the
    # ``local.conf`` it includes.
    with pytest.MonkeyPatch.context() as patch:
        for variable in ("FONTCONFIG_FILE", "FONTCONFIG_PATH"):
            patch.delenv(variable, raising=False)
        with InvisiblePlaywright(seed=SEED, binary_path=binary, headless=True) as browser:
            page = browser.new_context().new_page()
            page.goto(url, timeout=30_000)
            result["rows"] = page.evaluate(ROWS_JS, [[[f, t] for f, t, _w in FONTS], SIZES])
            result["system_ui"] = page.evaluate(SYSTEM_UI_JS)
            result["engine_environ"] = _engine_environ(binary)
    return result


def _by_row(rows) -> dict:
    return {(r["canvas"], r["font"], r["size"]): r for r in rows}


def _compare(results: dict, base: str) -> dict:
    """{launch: {canvas: [rows that differ from the base launch]}}."""
    ref = _by_row(results[base]["rows"])
    out = {}
    for name, res in results.items():
        mine = _by_row(res["rows"])
        out[name] = {canvas: sorted("%s %dpx" % (k[1], k[2]) for k, row in mine.items()
                                    if k[0] == canvas and row["sha256"] != ref[k]["sha256"]) for canvas in CANVASES}
    return out


def _table(results: dict, base: str) -> str:
    diff = _compare(results, base)
    lines = ["", "launch x canvas -> vs %s (rows that differ / rows), subpixel pixels in total" % base]
    for name, res in results.items():
        cells = []
        for canvas in CANVASES:
            total = sum(r["subpixel"] for r in res["rows"] if r["canvas"] == canvas)
            rows = sum(1 for r in res["rows"] if r["canvas"] == canvas)
            d = diff[name][canvas]
            cells.append("%s: %s (%d/%d), subpixel %d" % (canvas, "same" if not d else "DIFFERENT", len(d), rows, total))
        lines.append("  %-26s %s" % (name, " | ".join(cells)))
    for name in results:
        for canvas in CANVASES:
            if diff[name][canvas]:
                lines.append("  %s %s differs in: %s" % (name, canvas, ", ".join(diff[name][canvas])))
    lines.append("system-ui reads:")
    for name in (base, SYSTEM_UI_LAUNCH):
        if name in results:
            lines.append("  %-26s %s" % (name, json.dumps(results[name]["system_ui"], sort_keys=True)))
    return "\n".join(lines)


@pytest.fixture(scope="module")
def launches(firefox_binary):
    """Every launch, once per module. -> {name: result}; the record is written before the assertions run."""
    for tool in ("fc-match", "sudo"):
        if shutil.which(tool) is None:
            pytest.fail("needs %s (fontconfig, sudo): without it no rule can be put on the host and shown to be in force" % tool, pytrace=False)
    if _sudo("true").returncode != 0:
        pytest.fail("needs sudo without a password: a rule of the host is written to %s" % LOCAL_CONF, pytrace=False)
    face, host_family = next(((p, f) for p, f in HOST_FACE_CANDIDATES if os.path.exists(p)), (None, None))
    assert face, "no host face to put first for the system-ui launch: none of %r exists on this runner" % [p for p, _f in HOST_FACE_CANDIDATES]

    server = _Server(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    results, fc = {}, {}
    try:
        for name, rules in LAUNCHES:
            config = _config_text(name, rules, host_family)
            with _system_rule(config):
                # Before the engine starts: fontconfig on the host with this rule in place. Its answer says whether the launch measures anything.
                fc[name] = _what_fontconfig_says()
                precondition = _rule_in_force(name, fc[name], fc.get(BASE_LAUNCH, fc[name]), host_family)
                results[name] = _launch(firefox_binary, url)
            results[name]["config"] = config
            results[name]["fc_match"] = fc[name]
            results[name]["precondition"] = precondition
    finally:
        server.shutdown()
        server.server_close()
        try:
            record = {
                "seed": SEED, "host_face": face, "host_family": host_family, "fonts": [f for f, _t, _w in FONTS], "sizes": SIZES,
                "launches": results, "differences_vs_1": _compare(results, BASE_LAUNCH) if BASE_LAUNCH in results else None,
            }
            where = _evidence_dir()
            if where is not None:
                where.mkdir(parents=True, exist_ok=True)
                (where / "result.json").write_text(json.dumps(record, indent=1, sort_keys=True), encoding="utf-8")
            if BASE_LAUNCH in results:
                print(_table(results, BASE_LAUNCH))
            print("FONTCONFIG_* / FC_* variables seen in the engine's processes:",
                  {n: (r.get("engine_environ") or {}).get("fontconfig_variables") for n, r in results.items()})
        except Exception as exc:  # a record never changes the outcome
            print("the record could not be written:", repr(exc))
    return results


def _every_launch_measures_something(launches):
    """The first assertion of every test: a launch whose rule fontconfig itself does not apply measures nothing, and the comparison would say "equal"."""
    assert set(launches) == {n for n, _r in LAUNCHES}, "not every launch ran: %s" % sorted(launches)
    for name, _rules in LAUNCHES:
        pre = launches[name]["precondition"]
        assert pre["ok"], "launch %s measures nothing: fontconfig does not apply its rule: %s (it said: %r)" % (
            name, "; ".join(pre["problems"]), launches[name]["fc_match"])


@pytest.mark.timeout(900, method="thread")
def test_every_launch_has_its_rule_in_force_in_fontconfig_itself_and_in_the_engine_s_environment(launches):
    """Without this the equalities below would say nothing: a configuration fontconfig ignores is equal to any other. The rule is in force when ``fc-match``
    on the host obeys it (the engine's environment is not the route: the core gives the engine empty folders of its own)."""
    _every_launch_measures_something(launches)


@pytest.mark.timeout(900, method="thread")
def test_the_fontconfig_rules_of_the_user_do_not_move_a_pixel_of_the_text_a_page_reads(launches):
    _every_launch_measures_something(launches)
    # The comparison is not empty: every row drew text.
    blank = [(n, k) for n, res in launches.items() for k, r in _by_row(res["rows"]).items() if r["ink"] == 0]
    assert not blank, "rows with no text drawn (a blank canvas equals any other): %r" % blank[:6]
    diff = _compare(launches, BASE_LAUNCH)
    moved = {n: d for n, d in diff.items() if n != BASE_LAUNCH and any(d.values())}
    assert not moved, (
        "the fontconfig rules of the user change the pixels of the text a page reads (rows that differ from launch 1, by launch and canvas): %s"
        % json.dumps(moved, sort_keys=True))


@pytest.mark.timeout(900, method="thread")
def test_a_rule_of_the_user_on_system_ui_does_not_choose_the_face_a_page_reads(launches):
    _every_launch_measures_something(launches)
    first, other = launches[BASE_LAUNCH]["system_ui"], launches[SYSTEM_UI_LAUNCH]["system_ui"]
    assert first == other, (
        "a fontconfig rule on system-ui reaches what a page reads of it: launch 1 read %s, launch %s read %s"
        % (json.dumps(first, sort_keys=True), SYSTEM_UI_LAUNCH, json.dumps(other, sort_keys=True)))
