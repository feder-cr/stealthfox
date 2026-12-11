"""input-74: a diagnostic of the hunt/input-74 hunt, a copy of the fetched engine whose Juggler traces the geometry of the browser chrome.

usage: python scripts/hunt_input74_diag_engine.py <path of firefox.exe>

Only for the hunt branch hunt/input-74, never shipped. omni.ja is the one next to firefox.exe; it is rewritten in place, with two files of Juggler changed:
  * modules/juggler/StealthCursor.js: per chrome window, observers that trace the geometry of the chrome (toolbox, the selected <browser>, sizemode and the
    attributes of the root, every toolbar's collapsed/hidden) at each change (also at each paint where the <browser> or the toolbox moved), and the chrome's
    own mouse boundary events;
  * modules/juggler/protocol/PageHandler.js: every mouse event Juggler hands to the widget, with its chrome point and the <browser> origin used.
The diagnostic only reads, and writes only to the trace of Juggler (INVISIBLE_JUGGLER_TRACE_DIR).

The jar of Mozilla (optimized) is not readable by zipfile: it is extracted with unzip, or with 7-Zip, into a temporary folder, the two files are changed, and the
folder is written back as a stored (not deflated) archive, first to omni.ja.new, checked, then moved over omni.ja.
"""
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

CURSOR = "modules/juggler/StealthCursor.js"
HANDLER = "modules/juggler/protocol/PageHandler.js"
SEALED = {CURSOR: "input-74 DIAGNOSTIC", HANDLER: "diag-juggler"}

DIAG = r"""
    // ---- input-74 DIAGNOSTIC (hunt branch only, never shipped) ----
    try {
      const {trace} = ChromeUtils.importESModule('resource://gre/modules/juggler/Trace.js');
      const w = win;
      const r = el => { if (!el) return null; const b = el.getBoundingClientRect(); return [Math.round(b.x * 100) / 100, Math.round(b.y * 100) / 100, Math.round(b.width * 100) / 100, Math.round(b.height * 100) / 100]; };
      const snap = why => {
        try {
          const d = w.document;
          const tb = d.getElementById('navigator-toolbox');
          const kids = tb ? Array.from(tb.children).map(c => [c.id || c.localName, r(c), c.getAttribute('collapsed'), c.hidden]) : null;
          const sel = w.gBrowser && w.gBrowser.selectedBrowser;
          const root = d.documentElement;
          const attrs = {};
          for (const a of root.getAttributeNames()) attrs[a] = root.getAttribute(a).slice(0, 80);
          const boxes = Array.from(d.querySelectorAll('notification-message, .notificationbox-stack, #global-notificationbox, #tab-notification-deck')).map(n => [n.localName + (n.id ? '#' + n.id : ''), r(n)]);
          trace('diag-chrome', why, {toolbox: r(tb), kids, browser: r(sel), stack: r(sel && sel.closest('.browserStack')),
              stackScroll: sel && sel.closest('.browserStack') ? [sel.closest('.browserStack').scrollLeft, sel.closest('.browserStack').scrollTop] : null,
              inner: [w.innerWidth, w.innerHeight], dpr: w.devicePixelRatio, sizemode: w.windowState, attrs, boxes, url: sel && sel.currentURI && sel.currentURI.spec});
        } catch (e) { trace('diag-chrome', 'snap error', {e: String(e)}); }
      };
      snap('cursor-created');
      const ro = new w.ResizeObserver(() => snap('resize-observer'));
      const watch = () => {
        const d = w.document;
        for (const id of ['navigator-toolbox', 'browser', 'tabbrowser-tabbox', 'TabsToolbar', 'nav-bar', 'PersonalToolbar', 'toolbar-menubar', 'titlebar'])
          { const el = d.getElementById(id); if (el) ro.observe(el); }
        const sel = w.gBrowser && w.gBrowser.selectedBrowser;
        if (sel) { ro.observe(sel); const st = sel.closest('.browserStack'); if (st) ro.observe(st); }
      };
      watch();
      w.setTimeout(watch, 0);
      const mo = new w.MutationObserver(list => snap('mutation ' + list.map(m => (m.target.id || m.target.localName) + '.' + (m.attributeName || m.type)).slice(0, 8).join(',')));
      mo.observe(w.document.documentElement, {attributes: true});
      const tbx = w.document.getElementById('navigator-toolbox');
      if (tbx) mo.observe(tbx, {attributes: true, attributeFilter: ['collapsed', 'hidden', 'style'], subtree: true, childList: true});
      const brw = w.document.getElementById('browser');
      if (brw) mo.observe(brw, {childList: true, subtree: true, attributes: true, attributeFilter: ['hidden', 'collapsed']});
      for (const t of ['sizemodechange', 'resize', 'activate', 'deactivate', 'fullscreen'])
        w.addEventListener(t, () => snap('event ' + t), true);
      for (const t of ['mouseover', 'mouseout', 'mousedown', 'mouseup'])
        w.addEventListener(t, e => trace('diag-chrome-mouse', t, {x: e.clientX, y: e.clientY, target: e.target && (e.target.id || e.target.localName), trusted: e.isTrusted}), true);
      let lastRects = null;
      w.addEventListener('MozAfterPaint', () => {
        if (w.__diagPaints === undefined) w.__diagPaints = 0;
        if (++w.__diagPaints > 400) return;
        trace('diag-chrome', 'paint', {n: w.__diagPaints});
        try {
          const sel = w.gBrowser && w.gBrowser.selectedBrowser;
          const now = JSON.stringify([r(sel), r(w.document.getElementById('navigator-toolbox'))]);
          if (lastRects !== null && now !== lastRects) snap('paint-moved');
          lastRects = now;
        } catch (e) { /* the diagnostic never throws */ }
      }, true);
    } catch (e) { /* the diagnostic never throws */ }
    // ---- end of the diagnostic ----
"""
MARKER = "    Services.prefs.addObserver(PREF_ENABLED, this._onPrefChanged);\n"

OLD_SEND = "  _sendMouseEvent(win, ...args) {\n    return this._keepOwnEventId(win.windowUtils.jugglerSendMouseEvent(...args));\n  }\n"
NEW_SEND = ("  _sendMouseEvent(win, ...args) {\n"
            "    const __id = this._keepOwnEventId(win.windowUtils.jugglerSendMouseEvent(...args));\n"
            "    try { const {trace} = ChromeUtils.importESModule('resource://gre/modules/juggler/Trace.js'); const b = this._pageTarget._linkedBrowser.getBoundingClientRect();"
            " trace('diag-juggler', 'mouse ' + args[0], {x: args[1], y: args[2], id: __id, origin: this._browserOrigin(), browser: [b.x, b.y, b.width, b.height]}); } catch (e) {}\n"
            "    return __id;\n  }\n")


def fail(msg):
    print("ERROR:", msg, file=sys.stderr)
    sys.exit(2)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract(omni, dest):
    """unzip first, then 7-Zip. The optimized jar has extra bytes at its beginning: unzip warns and extracts anyway (rc 1, or rc 2 "compensating";
    measured on engine 73: all 2756 files extracted with rc 2), so rc 0-2 are accepted as long as the two files to change are there."""
    tries = []
    unzip = shutil.which("unzip")
    if unzip:
        tries.append(("unzip", [unzip, "-q", "-o", str(omni), "-d", str(dest)], (0, 1, 2)))
    seven = "C:/Program Files/7-Zip/7z.exe"
    if not os.path.exists(seven):
        seven = shutil.which("7z")
    if seven:
        tries.append(("7z", [seven, "x", "-y", "-o" + str(dest), str(omni)], (0,)))
    for name, cmd, ok in tries:
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode in ok and (dest / CURSOR).is_file() and (dest / HANDLER).is_file():
            print("extracted with", name, "rc", r.returncode)
            return
        print(name, "did not work: rc", r.returncode, (r.stderr or r.stdout)[-300:], file=sys.stderr)
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir()
    fail("omni.ja could not be extracted with unzip or 7z, or %s / %s are missing" % (CURSOR, HANDLER))


def patch(path, old, new, what):
    text = path.read_bytes().decode("utf-8")
    if text.count(old) != 1:
        fail("marker of %s not found once" % what)
    path.write_bytes(text.replace(old, new).encode("utf-8"))


def main():
    if len(sys.argv) != 2:
        fail("usage: hunt_input74_diag_engine.py <path of firefox.exe>")
    exe = pathlib.Path(sys.argv[1])
    omni = exe.parent / "omni.ja"
    if not omni.is_file():
        fail("omni.ja not found next to %s" % exe)
    print("omni.ja before:", omni.stat().st_size, "bytes sha256", sha256(omni))

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="input74-omni-"))
    try:
        src = tmp / "omni"
        src.mkdir()
        extract(omni, src)
        patch(src / CURSOR, MARKER, DIAG + MARKER, "StealthCursor")
        patch(src / HANDLER, OLD_SEND, NEW_SEND, "PageHandler")

        new = exe.parent / "omni.ja.new"
        with zipfile.ZipFile(new, "w", zipfile.ZIP_STORED) as z:
            for path in sorted((p for p in src.rglob("*") if p.is_file()), key=lambda p: p.relative_to(src).as_posix()):
                z.write(path, path.relative_to(src).as_posix(), compress_type=zipfile.ZIP_STORED)

        with zipfile.ZipFile(new) as z:
            bad = z.testzip()
            if bad is not None:
                fail("omni.ja.new: bad member %s" % bad)
            for name, sign in SEALED.items():
                if sign not in z.read(name).decode("utf-8"):
                    fail("omni.ja.new: %s lacks %r" % (name, sign))
        os.replace(new, omni)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("omni.ja after:", omni.stat().st_size, "bytes sha256", sha256(omni))


main()
