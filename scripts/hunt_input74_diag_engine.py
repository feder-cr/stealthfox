"""input-74: a diagnostic of the hunt/input-74 hunt, a copy of the fetched engine whose Juggler traces the geometry of the browser chrome.

usage: python scripts/hunt_input74_diag_engine.py <path of firefox.exe>

Only for the hunt branch hunt/input-74, never shipped. omni.ja is the one next to firefox.exe; it is rewritten in place, with two files of Juggler changed:
  * modules/juggler/StealthCursor.js: per chrome window, observers that trace the geometry of the chrome (toolbox, the selected <browser>, sizemode and the
    attributes of the root, every toolbar's collapsed/hidden) at each change (also at each paint where the <browser> or the toolbox moved), and the chrome's
    own mouse boundary events;
  * modules/juggler/protocol/PageHandler.js: every mouse event Juggler hands to the widget, with its chrome point and the <browser> origin used.
The diagnostic only reads, and writes only to the trace of Juggler (INVISIBLE_JUGGLER_TRACE_DIR).

The jar of Mozilla (optimized) is not readable by zipfile (the central directory is at the beginning, after a 4-byte preload size): it is read by a reader in
pure Python (no unzip, no 7-Zip) into a temporary folder, the two files are changed, and the folder is written back as a stored (not deflated) archive, first
to omni.ja.new, checked, then moved over omni.ja.
"""
import hashlib
import os
import pathlib
import shutil
import struct
import sys
import tempfile
import zipfile
import zlib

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
          const boxes = Array.from(d.querySelectorAll('notification-message, .notificationbox-stack, #global-notificationbox, #tab-notification-deck')).map(n => [n.localName + (n.id ? '#' + n.id : ''), r(n), n.getAttribute('value'), n.getAttribute('priority')]);
          trace('diag-chrome', why, {toolbox: r(tb), kids, browser: r(sel), stack: r(sel && sel.closest('.browserStack')),
              stackScroll: sel && sel.closest('.browserStack') ? [sel.closest('.browserStack').scrollLeft, sel.closest('.browserStack').scrollTop] : null,
              inner: [w.innerWidth, w.innerHeight], dpr: w.devicePixelRatio, sizemode: w.windowState, attrs, boxes, url: sel && sel.currentURI && sel.currentURI.spec});
        } catch (e) { trace('diag-chrome', 'snap error', {e: String(e)}); }
      };
      snap('cursor-created');
      try {
        const NB = w.MozElements && w.MozElements.NotificationBox;
        if (NB && NB.prototype && typeof NB.prototype.appendNotification === 'function' && !w.__diagNotifHooked) {
          w.__diagNotifHooked = true;
          const original = NB.prototype.appendNotification;
          NB.prototype.appendNotification = function() {
            try {
              const o = arguments[1];
              const lab = o && typeof o === 'object' ? o.label : undefined;
              let label;
              if (lab && typeof lab === 'object') label = lab['l10n-id'] !== undefined ? lab['l10n-id'] : (lab.value !== undefined ? lab.value : lab);
              else label = lab;
              let isGlobal = 'unknown';
              try {
                const dsc = Object.getOwnPropertyDescriptor(w, 'gNotificationBox');
                if (dsc && 'value' in dsc) isGlobal = this === dsc.value;
              } catch (e) { /* stays unknown */ }
              trace('diag-notification', 'append', {value: arguments[0], priority: o && typeof o === 'object' ? o.priority : undefined,
                  label: label === undefined ? undefined : String(label).slice(0, 160), global: isGlobal,
                  stack: String(new Error().stack).split('\n').slice(0, 15).join('\n')});
            } catch (e) { /* the diagnostic never throws */ }
            return original.apply(this, arguments);
          };
        }
      } catch (e) { /* the diagnostic never throws */ }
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
    """Read the optimized jar of Mozilla (mozpack/mozjar.py, JarWriter.finish) in pure Python and write its files under dest.

    Layout: 4 bytes (little endian) of preload size; from offset 4 the central directory entries (signature 0x02014b50, 46 fixed bytes + name + extra +
    comment) whose offsets, absolute in the file, point at the local headers; an end of central directory; then the local headers (0x04034b50, 30 fixed bytes
    + name + extra) each followed by its data; and a last end of central directory (0x06054b50), the one read here. A normal jar (central directory at
    its end) reads the same way. Compression 8 (deflate) or 0 (stored); crc32 and sizes are checked against the central directory."""
    data = omni.read_bytes()
    eocd = data.rfind(b"PK\x05\x06")
    if eocd < 0 or eocd + 22 > len(data):
        fail("%s: no end of central directory" % omni)
    entries = struct.unpack_from("<H", data, eocd + 10)[0]
    cdir_offset = struct.unpack_from("<I", data, eocd + 16)[0]
    pos = cdir_offset
    root = dest.resolve()
    files = 0
    for _ in range(entries):
        if data[pos:pos + 4] != b"PK\x01\x02":
            fail("%s: bad central directory entry at %d" % (omni, pos))
        (_, _, _, _, method, _, _, crc, csize, usize, nlen, elen, clen) = struct.unpack_from("<4sHHHHHHIIIHHH", data, pos)
        offset = struct.unpack_from("<I", data, pos + 42)[0]
        name = data[pos + 46:pos + 46 + nlen].decode("utf-8")
        pos += 46 + nlen + elen + clen
        if data[offset:offset + 4] != b"PK\x03\x04":
            fail("%s: bad local header of %s at %d" % (omni, name, offset))
        lnlen, lelen = struct.unpack_from("<HH", data, offset + 26)
        start = offset + 30 + lnlen + lelen
        raw = data[start:start + csize]
        if len(raw) != csize:
            fail("%s: %s is truncated" % (omni, name))
        if method == 8:
            d = zlib.decompressobj(-15)
            body = d.decompress(raw) + d.flush()
        elif method == 0:
            body = raw
        else:
            fail("%s: %s has the compression method %d" % (omni, name, method))
        if len(body) != usize or zlib.crc32(body) & 0xFFFFFFFF != crc:
            fail("%s: %s does not match the size or crc32 of the central directory" % (omni, name))
        if name.endswith("/"):
            continue
        if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/") or ":" in name.split("/")[0]:
            fail("%s: unsafe name %r" % (omni, name))
        out = (dest / name).resolve()
        if root not in out.parents:
            fail("%s: %r leaves the folder" % (omni, name))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(body)
        files += 1
    if not ((dest / CURSOR).is_file() and (dest / HANDLER).is_file()):
        fail("%s / %s are missing from omni.ja" % (CURSOR, HANDLER))
    print("extracted", files, "files in pure Python")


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
