r"""With the core's fix (interactive DACL and a Low label on the hidden desktop, no sandbox pref), what does the hidden Windows desktop do to the GPU process, the compositor, WebGL and c:\windows\fonts? (a measurement on a branch of its own, not a gate)

    python scripts/hunt_d72_sandbox_fix.py --binary PATH_TO_FIREFOX_EXE --out evidence

The workflow installs the core with the fix (scripts/hunt_d72_core_fix.patch on oss-invisible/core 20e5d50) over the wrapper's own install, so the core makes
its hidden desktop with the interactive desktop's DACL and a Low mandatory label and writes no security.sandbox.* pref: Firefox's own levels apply (content 9,
GPU 2). One variant, "fix": InvisiblePlaywright(seed=1, headless=True), no extra_prefs.

evidence/fix.json records: about:support (the page's whole text), the prefs the browser reads from its profile (user.js and prefs.js; user.js must hold no
security.sandbox.* line), what a page on 127.0.0.1 reads from WebGL and WebGL2, three cross-origin navigations, every firefox.exe (and crashreporter.exe) process
with its command line, its type and the integrity level of its token (taken while the browser is open, with ctypes; the GPU process alive at the END is evidence),
any sign of a crash, the security descriptor of every desktop of the window station (the label and the DACL, read with GetSecurityInfo through ctypes while the
browser runs; the hidden desktop is the one that holds the windows of the browser), and a trace of the whole run for c:\windows\fonts.

The fonts trace is the recorder of the host oracle (scripts/ci_ab_host.py WindowsTrace: the process-creation audit, event 4688, and an ETW session on
Microsoft-Windows-Kernel-File Create, started BEFORE the launch and stopped after the close), the method of the retail footprint on the hidden desktop
(oss-invisible/RetailCaptures, branch hunt/abhost-retail-hidden-desktop, scripts/abhost_retail/hidden_desktop.py). Here the tree is read from the browser
parents found after the launch; each Create event of a path under \windows\fonts is given the process type of its pid (parent, gpu, tab, rdd, socket, utility...).
It sees opens by file name (a read through a file the process already holds, or a memory mapping a driver makes in the kernel, is not a Create event).

evidence/summary.json has the answer in one place ("result") and the assertions ("assertions"). The variant runs in a child process of its own, so a hang is cut
by a timeout and the processes it left are recorded and killed. Only Windows is meaningful; nothing here fails the run on one query that errors, the error is
the record. The exit code is 1 only when user.js holds a security.sandbox.* line (the core wrote a pref it must not write).
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))

SEED = 1
VARIANTS = {
    "fix": None,   # no extra_prefs: the levels are Firefox's own
}
CHILD_TIMEOUT_S = 660
NAV_SETTLE_S = 3
LATE_CHECK_S = 12   # the content process of the wrapper's issue #18 died about 10 s after the load

INTEGRITY_NAMES = {0x0000: "Untrusted", 0x1000: "Low", 0x2000: "Medium", 0x2100: "MediumPlus", 0x3000: "High", 0x4000: "System", 0x5000: "Protected"}

# ---------------------------------------------------------------------------------------------------------------------------------------
#  The pages
# ---------------------------------------------------------------------------------------------------------------------------------------

NAV_PAGE = (b"<!doctype html><meta charset=utf-8><title>start</title><body><span id=h></span>"
            b"<script>window.__ran=true;document.title='ran:'+location.host;document.getElementById('h').textContent=location.host;</script></body>")

WEBGL_PAGE = b"""<!doctype html><meta charset=utf-8><title>webgl</title><body><script>
function probe(kind) {
  var out = {context: false, renderer: null, vendor: null, error: null};
  var gl = null;
  try { gl = document.createElement('canvas').getContext(kind); } catch (e) { out.error = String(e); }
  if (!gl) return out;
  out.context = true;
  try {
    var ext = gl.getExtension('WEBGL_debug_renderer_info');
    out.debug_info_extension = !!ext;
    if (ext) {
      out.renderer = gl.getParameter(ext.UNMASKED_RENDERER_WEBGL);
      out.vendor = gl.getParameter(ext.UNMASKED_VENDOR_WEBGL);
    }
  } catch (e) { out.error = String(e); }
  try {
    out.masked_renderer = gl.getParameter(gl.RENDERER);
    out.masked_vendor = gl.getParameter(gl.VENDOR);
    out.version = gl.getParameter(gl.VERSION);
    out.context_lost = gl.isContextLost();
  } catch (e) { out.error2 = String(e); }
  return out;
}
window.__webgl = {webgl: probe('webgl'), webgl2: probe('webgl2')};
window.__webgl_done = true;
</script></body>"""


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = WEBGL_PAGE if self.path.startswith("/webgl") else NAV_PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _serve(host: str) -> "_Server":
    server = _Server((host, 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------------------------------------------------------------------------------------------------------------------------------------
#  The processes: command line, type, integrity level of the token
# ---------------------------------------------------------------------------------------------------------------------------------------

_win = {}


def _winapi():
    """The few Win32 calls, with their types declared (a 64-bit handle through the default int type is a wrong answer, not an error)."""
    if _win:
        return _win
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    adv.OpenProcessToken.restype = wintypes.BOOL
    adv.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    adv.GetTokenInformation.restype = wintypes.BOOL
    adv.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    adv.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    adv.GetSidSubAuthorityCount.argtypes = (ctypes.c_void_p,)
    adv.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    adv.GetSidSubAuthority.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    _win.update(ctypes=ctypes, wintypes=wintypes, k32=k32, adv=adv)
    return _win


def integrity_of(pid: int) -> dict:
    """The integrity level of a process's token, or the error: OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) + OpenProcessToken + GetTokenInformation."""
    try:
        w = _winapi()
        ctypes, wintypes, k32, adv = w["ctypes"], w["wintypes"], w["k32"], w["adv"]
        PROCESS_QUERY_LIMITED_INFORMATION, TOKEN_QUERY = 0x1000, 0x0008
        TOKEN_INTEGRITY_LEVEL, TOKEN_IS_RESTRICTED = 25, 40
        proc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not proc:
            return {"error": "OpenProcess failed, WinError %d" % ctypes.get_last_error()}
        try:
            token = wintypes.HANDLE()
            if not adv.OpenProcessToken(proc, TOKEN_QUERY, ctypes.byref(token)):
                return {"error": "OpenProcessToken failed, WinError %d" % ctypes.get_last_error()}
            try:
                out = {}
                buf = ctypes.create_string_buffer(512)
                need = wintypes.DWORD(0)
                if not adv.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buf, len(buf), ctypes.byref(need)):
                    return {"error": "GetTokenInformation(TokenIntegrityLevel) failed, WinError %d" % ctypes.get_last_error()}
                sid = ctypes.c_void_p.from_buffer(buf).value   # TOKEN_MANDATORY_LABEL starts with the SID pointer
                count = adv.GetSidSubAuthorityCount(sid)[0]
                rid = int(adv.GetSidSubAuthority(sid, count - 1)[0])
                out["rid"] = rid
                out["rid_hex"] = "0x%04X" % rid
                out["level"] = INTEGRITY_NAMES.get(rid, "Other(0x%04X)" % rid)
                restricted = wintypes.DWORD(0)
                if adv.GetTokenInformation(token, TOKEN_IS_RESTRICTED, ctypes.byref(restricted), ctypes.sizeof(restricted), ctypes.byref(need)):
                    out["token_is_restricted"] = bool(restricted.value)
                return out
            finally:
                k32.CloseHandle(token)
        finally:
            k32.CloseHandle(proc)
    except Exception as exc:  # noqa: BLE001 - the error is the record
        return {"error": repr(exc)}


def process_type(cmdline: "str | None") -> str:
    """parent for the browser process; for a child, the last word of its command line (tab, gpu, rdd, socket, utility, ...)."""
    if not cmdline:
        return "unknown"
    if "-contentproc" not in cmdline:
        return "parent"
    words = cmdline.replace('"', " ").split()
    return words[-1] if words else "unknown"


def profile_of(cmdline: "str | None") -> "str | None":
    m = re.search(r'-profile\s+(?:"([^"]+)"|(\S+))', cmdline or "")
    return (m.group(1) or m.group(2)) if m else None


def snapshot(label: str) -> dict:
    """Every firefox.exe and crashreporter.exe process now: pid, parent pid, command line (WMI), type, integrity. Never raises."""
    snap = {"label": label, "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "processes": [], "crashreporters": [], "error": None}
    script = ("Get-CimInstance Win32_Process -Filter \"Name='firefox.exe' OR Name='crashreporter.exe'\" | "
              "Select-Object Name,ProcessId,ParentProcessId,CommandLine,ExecutablePath | ConvertTo-Json -Compress")
    rows = None
    for shell in ("powershell", "pwsh"):
        try:
            r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.SubprocessError) as exc:
            snap["error"] = "%s: %r" % (shell, exc)
            continue
        if r.returncode != 0:
            snap["error"] = "%s exit %d: %s" % (shell, r.returncode, (r.stderr or "")[-400:])
            continue
        text = (r.stdout or "").strip()
        try:
            rows = json.loads(text) if text else []
            snap["error"] = None
        except ValueError as exc:
            snap["error"] = "%s output not JSON: %r %r" % (shell, exc, text[:200])
            continue
        break
    if rows is None:
        return snap
    if isinstance(rows, dict):
        rows = [rows]
    for row in rows:
        pid = row.get("ProcessId")
        cmd = row.get("CommandLine")
        if (row.get("Name") or "").lower() == "crashreporter.exe":
            snap["crashreporters"].append({"pid": pid, "parent_pid": row.get("ParentProcessId"), "command_line": cmd})
            continue
        snap["processes"].append({
            "pid": pid, "parent_pid": row.get("ParentProcessId"), "command_line": cmd, "executable": row.get("ExecutablePath"),
            "type": process_type(cmd), "integrity": integrity_of(pid) if pid else {"error": "no pid"},
        })
    snap["processes"].sort(key=lambda p: (p["type"] != "parent", p["type"], p["pid"] or 0))
    snap["gpu_process_exists"] = any(p["type"] == "gpu" for p in snap["processes"])
    return snap


def kill_firefox() -> dict:
    """Close every firefox.exe with its whole tree and count again."""
    for _ in range(3):
        try:
            subprocess.run(["taskkill", "/F", "/T", "/IM", "firefox.exe"], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(1)
        if not snapshot("recount")["processes"]:
            return {"left": 0}
    return {"left": len(snapshot("recount")["processes"])}


# ---------------------------------------------------------------------------------------------------------------------------------------
#  The desktops: the label and the DACL of every desktop of the window station (GetSecurityInfo, through ctypes)
# ---------------------------------------------------------------------------------------------------------------------------------------

_LABEL_RE = re.compile(r"\(ML;[^;]*;[^;]*;[^;]*;[^;]*;([A-Z0-9]+)\)")
LABEL_NAMES = {"LW": "Low", "ME": "Medium", "MP": "MediumPlus", "HI": "High", "SI": "System"}
READ_CONTROL, DESKTOP_READOBJECTS, DESKTOP_ENUMERATE = 0x20000, 0x0001, 0x0040
SE_WINDOW_OBJECT, SDDL_REVISION_1 = 7, 1
DACL_SECURITY_INFORMATION, LABEL_SECURITY_INFORMATION = 0x4, 0x10


def desktops_security(firefox_pids) -> dict:
    """The desktops of this process's window station, each with the mandatory label and the DACL as SDDL (GetSecurityInfo with LABEL_SECURITY_INFORMATION and
    DACL_SECURITY_INFORMATION, access READ_CONTROL) and the top-level windows on it, those owned by a firefox.exe in `firefox_pids` counted apart. The hidden desktop is
    the one that holds windows of the browser (`hosting_firefox`). A desktop that cannot be opened or read says why; nothing raises."""
    out = {"at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "window_station": None, "desktops": [], "hosting_firefox": [], "error": None}
    if sys.platform != "win32":
        out["error"] = "not Windows"
        return out
    pids = {int(p) for p in firefox_pids or [] if p}
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        enum_desktops = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.LPWSTR, wintypes.LPARAM)
        enum_windows = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.GetProcessWindowStation.restype = wintypes.HANDLE
        user32.GetProcessWindowStation.argtypes = ()
        user32.GetUserObjectInformationW.restype = wintypes.BOOL
        user32.GetUserObjectInformationW.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        user32.EnumDesktopsW.restype = wintypes.BOOL
        user32.EnumDesktopsW.argtypes = (wintypes.HANDLE, enum_desktops, wintypes.LPARAM)
        user32.OpenDesktopW.restype = wintypes.HANDLE
        user32.OpenDesktopW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        user32.CloseDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
        user32.EnumDesktopWindows.restype = wintypes.BOOL
        user32.EnumDesktopWindows.argtypes = (wintypes.HANDLE, enum_windows, wintypes.LPARAM)
        user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        user32.IsWindowVisible.argtypes = (wintypes.HWND,)
        adv.GetSecurityInfo.restype = wintypes.DWORD
        adv.GetSecurityInfo.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.POINTER(ctypes.c_void_p))
        adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
        adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                                                              ctypes.c_void_p)
        k32.LocalFree.restype = ctypes.c_void_p
        k32.LocalFree.argtypes = (ctypes.c_void_p,)

        def sddl_of(handle, info):
            sd = ctypes.c_void_p()
            err = adv.GetSecurityInfo(handle, SE_WINDOW_OBJECT, info, None, None, None, None, ctypes.byref(sd))
            if err:
                return None, "GetSecurityInfo failed, error %d" % err
            try:
                text = ctypes.c_void_p()
                if not adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, SDDL_REVISION_1, info, ctypes.byref(text), None):
                    return None, "ConvertSecurityDescriptorToStringSecurityDescriptorW failed, WinError %d" % ctypes.get_last_error()
                try:
                    return ctypes.wstring_at(text.value), None
                finally:
                    k32.LocalFree(text)
            finally:
                k32.LocalFree(sd)

        winsta = user32.GetProcessWindowStation()
        name_buf = ctypes.create_unicode_buffer(256)
        need = wintypes.DWORD(0)
        if winsta and user32.GetUserObjectInformationW(winsta, 2, name_buf, ctypes.sizeof(name_buf), ctypes.byref(need)):   # UOI_NAME
            out["window_station"] = name_buf.value
        names: list = []

        def each_desktop(name, _lparam):
            names.append(name)
            return True

        if not user32.EnumDesktopsW(winsta, enum_desktops(each_desktop), 0):
            out["error"] = "EnumDesktopsW failed, WinError %d" % ctypes.get_last_error()
        for name in names:
            d = {"name": name, "label_sddl": None, "label_level": None, "label_is_low": None, "dacl_sddl": None, "windows_total": None,
                 "windows_owned_by_firefox": None, "errors": []}
            out["desktops"].append(d)
            handle = user32.OpenDesktopW(name, 0, False, READ_CONTROL | DESKTOP_READOBJECTS | DESKTOP_ENUMERATE)
            can_enum = bool(handle)
            if not handle:
                d["errors"].append("OpenDesktopW(READ_CONTROL|ENUMERATE) failed, WinError %d" % ctypes.get_last_error())
                handle = user32.OpenDesktopW(name, 0, False, READ_CONTROL)
            if not handle:
                d["errors"].append("OpenDesktopW(READ_CONTROL) failed, WinError %d" % ctypes.get_last_error())
                continue
            try:
                d["label_sddl"], err = sddl_of(handle, LABEL_SECURITY_INFORMATION)
                if err:
                    d["errors"].append("label: " + err)
                elif d["label_sddl"] is not None:
                    m = _LABEL_RE.search(d["label_sddl"])
                    d["label_level"] = LABEL_NAMES.get(m.group(1), m.group(1)) if m else "none (no mandatory label: counts as Medium)"
                    d["label_is_low"] = bool(m) and m.group(1) == "LW"
                d["dacl_sddl"], err = sddl_of(handle, DACL_SECURITY_INFORMATION)
                if err:
                    d["errors"].append("dacl: " + err)
                if can_enum:
                    owners: list = []

                    def each_window(hwnd, _lparam):
                        owner = wintypes.DWORD()
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                        owners.append(int(owner.value))
                        return True

                    if user32.EnumDesktopWindows(handle, enum_windows(each_window), 0):
                        d["windows_total"] = len(owners)
                        d["windows_owned_by_firefox"] = sum(1 for o in owners if o in pids)
                    else:
                        d["errors"].append("EnumDesktopWindows failed, WinError %d" % ctypes.get_last_error())
            finally:
                user32.CloseDesktop(handle)
        out["hosting_firefox"] = [d["name"] for d in out["desktops"] if d.get("windows_owned_by_firefox")]
    except Exception as exc:  # noqa: BLE001 - the error is the record
        out["error"] = "%r\n%s" % (exc, traceback.format_exc()[-1200:])
    return out


# ---------------------------------------------------------------------------------------------------------------------------------------
#  c:\windows\fonts: which process type opened a path under it (the Kernel-File trace of the host oracle's recorder)
# ---------------------------------------------------------------------------------------------------------------------------------------

_FONTS_RE = re.compile(r"(?:^|\\)windows\\fonts(?:\\|$)", re.I)
_USER_FONTS_RE = re.compile(r"\\microsoft\\windows\\fonts(?:\\|$)", re.I)
SAMPLE = 25


def _image_name(image: str) -> str:
    return (image or "").replace("/", "\\").rsplit("\\", 1)[-1].lower()


def pid_types(tree: list) -> dict:
    """{pid: (image name, type)} of the 4688 events of the tree: for firefox.exe the type is the last word of a -contentproc command line (gpu, tab, rdd, socket, utility...)
    or parent; for another image the type is its name. A pid born again is the later process."""
    types = {}
    for e in tree:
        image = _image_name(e.get("image"))
        types[e["pid"]] = (image, process_type(e.get("cmd")) if image == "firefox.exe" else image)
    return types


def fonts_report(files, tree: list) -> dict:
    """What the trace says about c:\\windows\\fonts: every (pid, path) of a process of the tree whose path is the folder or under it, with the process's image and type;
    the Create events of every type are counted too, so a type with 0 hits is a type that was seen recording."""
    types = pid_types(tree)
    per_type: dict = {}
    created: dict = {}
    for pid, name in files:
        image, kind = types.get(pid, ("unknown pid", "unknown"))
        key = "%s:%s" % (image, kind) if image != "firefox.exe" else kind
        created[key] = created.get(key, 0) + 1
        low = name.replace("/", "\\")
        for prefix in ("\\??\\", "\\\\?\\"):
            if low.lower().startswith(prefix):
                low = low[len(prefix):]
        if _FONTS_RE.search(low) and not _USER_FONTS_RE.search(low):
            row = per_type.setdefault(key, {"image": image, "folder_opens": 0, "file_opens": 0, "pids": set(), "paths": set()})
            row["folder_opens" if low.rstrip("\\").lower().endswith("\\windows\\fonts") else "file_opens"] += 1
            row["pids"].add(pid)
            row["paths"].add(low)
    by_type = {k: {"image": v["image"], "folder_opens": v["folder_opens"], "file_opens": v["file_opens"], "pids": sorted(v["pids"]),
                   "paths_sample": sorted(v["paths"])[:SAMPLE], "paths_distinct": len(v["paths"])} for k, v in sorted(per_type.items())}
    firefox_types = sorted(k for k, v in by_type.items() if v["image"] == "firefox.exe")
    return {"measured": True, "fonts_read": bool(firefox_types), "fonts_read_by_process_type": firefox_types,
            "hits_by_type": by_type, "create_events_by_type": dict(sorted(created.items())),
            "folder_opened_by_type": sorted(k for k, v in by_type.items() if v["image"] == "firefox.exe" and v["folder_opens"]),
            "files_opened_by_type": sorted(k for k, v in by_type.items() if v["image"] == "firefox.exe" and v["file_opens"]),
            "path_pattern": "a path under (or equal to) \\windows\\fonts, the per-user \\microsoft\\windows\\fonts left out"}


# ---------------------------------------------------------------------------------------------------------------------------------------
#  One variant, in a child process
# ---------------------------------------------------------------------------------------------------------------------------------------

def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _step(rec: dict, name: str, fn):
    t0 = time.time()
    try:
        value = fn()
        rec["steps"][name] = {"ok": True, "seconds": round(time.time() - t0, 2)}
        return value
    except Exception as exc:  # noqa: BLE001 - one failed step never stops the others
        rec["steps"][name] = {"ok": False, "seconds": round(time.time() - t0, 2), "error": repr(exc), "trace": traceback.format_exc()[-1800:]}
        return None


_PREF_RE = re.compile(r"sandbox|gfx\.|webgl|layers\.|webrender|compositor|d3d11|angle|gpu|widget\.|dom\.ipc|fission", re.I)


def _read_profile(rec: dict, out: Path, variant: str, snaps: list) -> None:
    """The prefs the browser actually reads: user.js and prefs.js of the profile directory on the browser process's command line."""
    path = None
    for snap in reversed(snaps):
        for p in snap.get("processes", []):
            path = profile_of(p.get("command_line"))
            if path:
                break
        if path:
            break
    prof = {"directory": path, "files": {}}
    rec["profile"] = prof
    if not path:
        prof["note"] = "no firefox.exe command line carried -profile, so the profile directory is unknown"
        return
    for name in ("user.js", "prefs.js"):
        f = Path(path) / name
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            prof["files"][name] = {"error": repr(exc)}
            continue
        (out / ("%s.%s" % (variant, name))).write_text(text, encoding="utf-8", newline="\n")
        lines = text.splitlines()
        prof["files"][name] = {"lines": len(lines), "bytes": len(text.encode("utf-8")),
                               "sandbox_lines": [ln for ln in lines if "security.sandbox" in ln],
                               "graphics_lines": [ln for ln in lines if _PREF_RE.search(ln)][:200]}


def _crash_files(profile: "str | None", since: float) -> dict:
    found = {}
    roots = []
    if profile:
        roots += [("profile/minidumps", Path(profile) / "minidumps"), ("profile/crashes", Path(profile) / "crashes")]
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots += [("appdata/Crash Reports", Path(appdata) / "Mozilla" / "Firefox" / "Crash Reports")]
    for label, root in roots:
        items = []
        try:
            for f in root.rglob("*"):
                try:
                    if f.is_file() and f.stat().st_mtime >= since - 5:
                        # InstallTime<build id> and the like are written at every start; only a dump, its .extra and LastCrash are a crash
                        items.append({"path": str(f.relative_to(root)), "bytes": f.stat().st_size,
                                      "crash_artifact": f.suffix.lower() in (".dmp", ".extra") or f.name == "LastCrash"})
                except OSError:
                    pass
        except OSError as exc:
            items.append({"error": repr(exc)})
        found[label] = items
    return found


def run_variant(variant: str, binary: str, out: Path) -> int:
    extra = VARIANTS[variant]
    started = time.time()
    rec = {"variant": variant, "seed": SEED, "extra_prefs": extra, "binary": binary, "binary_sha256": None,
           "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)), "steps": {}, "snapshots": [], "events": [],
           "about_support": None, "profile": None, "webgl": None, "navigations": [], "late_check": None, "servers": {}, "crash": {}, "launch": {},
           "desktops": {}, "trace": {}, "fonts": None, "crashreporter_births": []}
    out.mkdir(parents=True, exist_ok=True)
    rec["binary_sha256"] = _step(rec, "sha256", lambda: _sha256(binary))

    s1 = _serve("127.0.0.1")
    s2 = _serve("127.0.0.1")
    third_host, third_note = "127.0.0.2", None
    try:
        s3 = _serve("127.0.0.2")
    except OSError as exc:
        s3 = _serve("127.0.0.1")
        third_host, third_note = "localhost", "binding 127.0.0.2 failed (%r): the third navigation is another port on localhost" % (exc,)
    p1, p2, p3 = (s.server_address[1] for s in (s1, s2, s3))
    base = {"webgl": "http://127.0.0.1:%d/webgl" % p1,
            "navs": ["http://127.0.0.1:%d/" % p1, "http://localhost:%d/" % p2, "http://%s:%d/" % (third_host, p3)]}
    rec["servers"] = {"urls": base, "third_note": third_note, "localhost_server_binds": "127.0.0.1"}

    seen_parents: set = set()      # every browser parent pid seen: the roots of the tree the trace reads
    closing = {"v": False}         # set just before the browser is closed: a "disconnected" after that is the close, not a crash
    trace = {"obj": None, "dir": None, "started": False}

    def snap(label):
        s = snapshot(label)
        rec["snapshots"].append(s)
        seen_parents.update(p["pid"] for p in s.get("processes", []) if p["type"] == "parent" and p.get("pid"))
        return s

    def desktops(label):
        pids = [p["pid"] for p in (rec["snapshots"][-1].get("processes", []) if rec["snapshots"] else []) if p.get("pid")]
        rec["desktops"][label] = desktops_security(pids)

    def save():
        (out / ("%s.json" % variant)).write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")

    def event(name):
        rec["events"].append({"event": name, "t": round(time.time() - started, 2), "during_run": not closing["v"]})

    def trace_start():
        if sys.platform != "win32":
            raise RuntimeError("the trace is for Windows")
        import ci_ab_host as host   # the recorder of the host oracle: scripts/ci_ab_host.py

        trace["dir"] = Path(tempfile.mkdtemp(prefix="d72-fonts-"))
        trace["obj"] = host.WindowsTrace(trace["dir"])
        trace["obj"].start()        # the audit on, the ETW session open, the canaries: BEFORE the launch
        trace["started"] = True

    def trace_finish():
        roots = sorted(seen_parents)
        if not roots:
            raise RuntimeError("no browser parent (firefox.exe without -contentproc) was seen, so the tree has no root")
        result = trace["obj"].finish(roots)
        tree = result["tree"]
        rec["trace"] = {"roots": roots, "problems": result["problems"], "events": result["events"], "exited": result["exited"], "exits_available": result["exits_available"],
                        "outside_processes": result["outside"], "tree_size": len(tree), "files_of_tree": len(result["files"]),
                        "tree": [{"pid": e["pid"], "ppid": e["ppid"], "image": e["image"], "type": pid_types([e])[e["pid"]][1], "time": e["time"], "cmd": (e["cmd"] or "")[:300]}
                                 for e in tree]}
        rec["fonts"] = fonts_report(result["files"], tree)
        events = trace["obj"].audit_raw[0]
        rec["crashreporter_births"] = [{"pid": e["pid"], "ppid": e["ppid"], "image": e["image"], "time": e["time"], "cmd": (e["cmd"] or "")[:300]}
                                       for e in events if _image_name(e.get("image")) == "crashreporter.exe"]

    _step(rec, "trace_start", trace_start)

    try:
        from invisible_playwright import InvisiblePlaywright

        kwargs = {"seed": SEED, "binary_path": binary, "headless": True}
        if extra:
            kwargs["extra_prefs"] = dict(extra)
        try:
            ip = InvisiblePlaywright(**kwargs)
            browser = ip.__enter__()
        except Exception as exc:  # noqa: BLE001
            rec["launch"] = {"ok": False, "error": repr(exc), "trace": traceback.format_exc()[-2500:]}
            snap("after_launch_failure")
            return 0
        rec["launch"] = {"ok": True, "seconds": round(time.time() - started, 2)}
        try:
            browser.on("disconnected", lambda *_: event("browser disconnected"))
            ctx = browser.new_context()
            page = ctx.new_page()
            page.on("crash", lambda *_: event("page crash"))
            page.on("close", lambda *_: event("page closed"))
            snap("after_launch")
            _step(rec, "desktops_after_launch", lambda: desktops("after_launch"))

            # 1. about:support
            def about_support():
                a = {"ok": False, "error": None, "text": None}
                rec["about_support"] = a
                try:
                    page.goto("about:support", timeout=30_000)
                except Exception as exc:  # noqa: BLE001
                    a["error"] = "goto: %r" % (exc,)
                    return
                try:
                    page.wait_for_function("document.body && document.body.innerText.indexOf('Compositing') >= 0", timeout=30_000)
                except Exception as exc:  # noqa: BLE001
                    a["wait_error"] = repr(exc)
                time.sleep(2)   # the Graphics and Sandbox tables fill in from separate providers
                a["text"] = page.evaluate("document.body.innerText")
                a["ok"] = True
                (out / ("%s.about_support.txt" % variant)).write_text(a["text"] or "", encoding="utf-8", newline="\n")

            _step(rec, "about_support", about_support)
            snap("after_about_support")

            # 2. WebGL and WebGL2 on 127.0.0.1
            def webgl():
                page.goto(base["webgl"], timeout=30_000)
                page.wait_for_function("window.__webgl_done === true", timeout=30_000)
                rec["webgl"] = page.evaluate("window.__webgl")

            _step(rec, "webgl", webgl)
            snap("after_webgl")

            # 3. three cross-origin navigations
            for url in base["navs"]:
                n = {"url": url, "ok": False, "ran": None, "title": None, "href": None, "error": None}
                rec["navigations"].append(n)

                def nav(n=n, url=url):
                    page.goto(url, timeout=30_000, wait_until="load")
                    time.sleep(NAV_SETTLE_S)
                    n["ran"] = page.evaluate("window.__ran === true")
                    n["title"] = page.title()
                    n["href"] = page.url
                    n["ok"] = bool(n["ran"]) and n["href"] == url

                try:
                    nav()
                except Exception as exc:  # noqa: BLE001
                    n["error"] = repr(exc)
                n["page_closed"] = page.is_closed()

            # a delayed check: the content process of a cross-process navigation died about 10 s after the load
            time.sleep(LATE_CHECK_S)
            late = {"page_closed": page.is_closed(), "ran": None, "error": None}
            try:
                late["ran"] = page.evaluate("window.__ran === true")
            except Exception as exc:  # noqa: BLE001
                late["error"] = repr(exc)
            rec["late_check"] = late

            # 4. the processes and the desktops, while the browser is open: the GPU process alive at the END is the evidence
            snap("end")
            _step(rec, "desktops_end", lambda: desktops("end"))
            _step(rec, "profile", lambda: _read_profile(rec, out, variant, rec["snapshots"]))
            rec["crash"]["while_open"] = _crash_files((rec.get("profile") or {}).get("directory"), started)
        finally:
            closing["v"] = True
            try:
                ip.__exit__(None, None, None)
            except Exception as exc:  # noqa: BLE001
                rec["events"].append({"event": "close error", "error": repr(exc), "during_run": False})
        rec["crash"]["after_close"] = _crash_files((rec.get("profile") or {}).get("directory"), started)
    except Exception as exc:  # noqa: BLE001
        rec["fatal"] = {"error": repr(exc), "trace": traceback.format_exc()[-2500:]}
    finally:
        # the browser is closed (or never started): end whatever is left, then read the trace
        rec["left_after_close"] = kill_firefox()
        if trace["started"]:
            _step(rec, "trace_finish", trace_finish)
        if trace["obj"] is not None:
            try:
                trace["obj"].cleanup()      # the session closed and gone, the audit as it was
            except Exception as exc:  # noqa: BLE001
                rec["steps"]["trace_cleanup"] = {"ok": False, "error": repr(exc)}
        if trace["dir"] is not None:
            shutil.rmtree(trace["dir"], ignore_errors=True)
        rec["seconds"] = round(time.time() - started, 2)
        save()
        for s in (s1, s2, s3):
            try:
                s.shutdown()
            except Exception:  # noqa: BLE001
                pass
    return 0


# ---------------------------------------------------------------------------------------------------------------------------------------
#  The summary
# ---------------------------------------------------------------------------------------------------------------------------------------

def _find_row(lines: list, pattern: str) -> "dict | None":
    """The about:support row whose label matches `pattern`: {"label", "value"}; the value is the rest of the line after a tab (or two spaces), else the next line."""
    rx = re.compile(pattern, re.I)
    for i, ln in enumerate(lines):
        parts = re.split(r"\t+| {2,}", ln.strip(), maxsplit=1)
        if rx.search(parts[0]):
            value = parts[1].strip() if len(parts) > 1 else next((n.strip() for n in lines[i + 1:i + 3] if n.strip()), None)
            return {"label": parts[0].strip(), "value": value}
    return None


_COMPOSITING_RE = re.compile(r"composit|webrender|d3d|direct3d|software|hardware|acceler|angle|gpuprocess|renderer|adapter|window protocol|basic", re.I)


def summarize_variant(rec: "dict | None") -> dict:
    if rec is None:
        return {"error": "no record"}
    s = {"extra_prefs": rec.get("extra_prefs"), "launch": rec.get("launch"), "fatal": rec.get("fatal"), "events": rec.get("events"),
         "child_timeout": rec.get("child_timeout", False)}
    a = rec.get("about_support") or {}
    text = a.get("text") or ""
    lines = text.splitlines()
    s["about_support"] = {"ok": a.get("ok"), "error": a.get("error"), "wait_error": a.get("wait_error")}
    s["sandbox_rows"] = {
        "effective_content_process_sandbox_level": _find_row(lines, r"^effective content process sandbox level"),
        "content_process_sandbox_level": _find_row(lines, r"^content process sandbox level"),
        "gpu_sandbox_level": _find_row(lines, r"gpu.*sandbox|sandbox.*gpu"),
        "win32k_lockdown": _find_row(lines, r"win32k"),
    }
    s["sandbox_lines"] = [ln for ln in lines if re.search(r"sandbox|win32k", ln, re.I)]
    s["compositing_exact"] = [ln for ln in lines if ln.strip().lower().startswith("compositing")]
    s["compositing_lines"] = [ln for ln in lines if _COMPOSITING_RE.search(ln)][:150]
    prof = (rec.get("profile") or {}).get("files", {})
    s["prefs_in_profile"] = {name: (info.get("sandbox_lines") if isinstance(info, dict) else None) for name, info in prof.items()}
    w = rec.get("webgl") or {}
    s["webgl"] = {"webgl": w.get("webgl"), "webgl2": w.get("webgl2"), "page_error": (rec.get("steps", {}).get("webgl") or {}).get("error")}
    snaps = rec.get("snapshots") or []
    end = next((x for x in reversed(snaps) if x.get("label") == "end"), None)
    s["gpu_process_by_snapshot"] = {x.get("label"): bool(x.get("gpu_process_exists")) for x in snaps}
    by_type = {}
    for p in (end or {}).get("processes", []):
        by_type.setdefault(p["type"], []).append({"pid": p["pid"], "integrity": p["integrity"].get("level") or p["integrity"].get("error"),
                                                  "restricted": p["integrity"].get("token_is_restricted")})
    s["processes_at_end"] = by_type
    s["snapshot_error"] = (end or {}).get("error")
    s["navigations"] = [{"url": n["url"], "ok": n["ok"], "ran": n["ran"], "href": n["href"], "error": n["error"], "page_closed": n.get("page_closed")}
                        for n in rec.get("navigations", [])]
    s["late_check"] = rec.get("late_check")
    s["steps_failed"] = {k: v.get("error") for k, v in rec.get("steps", {}).items() if not v.get("ok")}

    # crashes: any sign of one, in one place
    crash_files = {}
    for when, folders in (rec.get("crash") or {}).items():
        for label, items in (folders or {}).items():
            real = [i for i in items if i.get("crash_artifact")]
            if real:
                crash_files["%s %s" % (when, label)] = real
    reporters = sorted({c["pid"] for x in snaps for c in x.get("crashreporters", [])})
    births = rec.get("crashreporter_births") or []
    run_events = [e for e in rec.get("events", []) if e.get("during_run") and ("crash" in e.get("event", "") or "disconnected" in e.get("event", ""))]
    s["crash"] = {"events_during_run": run_events, "crashreporter_pids_in_snapshots": reporters, "crashreporter_births_in_audit": births,
                  "minidump_or_crash_files": crash_files, "fatal": rec.get("fatal"),
                  "seen": bool(run_events or reporters or births or crash_files or rec.get("fatal"))}

    # the desktops: the one that holds the windows of the browser, with its label
    hosting = None
    for label in ("end", "after_launch"):
        d = (rec.get("desktops") or {}).get(label) or {}
        for row in d.get("desktops", []):
            if row["name"] in d.get("hosting_firefox", []):
                hosting = dict(row, read_at=label, window_station=d.get("window_station"))
                break
        if hosting:
            break
    s["hidden_desktop"] = hosting
    s["desktops"] = {label: [{"name": r["name"], "label_sddl": r["label_sddl"], "label_level": r["label_level"], "windows_owned_by_firefox": r["windows_owned_by_firefox"],
                              "errors": r["errors"]} for r in (d or {}).get("desktops", [])] for label, d in (rec.get("desktops") or {}).items()}

    fonts = rec.get("fonts") or {}
    s["fonts"] = {k: fonts.get(k) for k in ("measured", "fonts_read", "fonts_read_by_process_type", "folder_opened_by_type", "files_opened_by_type", "hits_by_type",
                                            "create_events_by_type")} if fonts else {"measured": False, "error": (rec.get("steps", {}).get("trace_finish") or rec.get("steps", {}).get("trace_start") or {}).get("error")}
    s["trace"] = {k: (rec.get("trace") or {}).get(k) for k in ("roots", "problems", "events", "exited", "tree_size", "files_of_tree")}
    return s


def _level(value: "str | None") -> "str | None":
    m = re.search(r"-?\d+", value or "")
    return m.group(0) if m else value


def result_of(v: dict) -> dict:
    """The answer, in one place."""
    rows = v.get("sandbox_rows") or {}
    eff = rows.get("effective_content_process_sandbox_level") or rows.get("content_process_sandbox_level")
    comp = (v.get("compositing_exact") or [None])[0]
    w = v.get("webgl") or {}
    gl, gl2 = w.get("webgl") or {}, w.get("webgl2") or {}
    by_type = v.get("processes_at_end") or {}
    gpu = (by_type.get("gpu") or [None])[0]
    fonts = v.get("fonts") or {}
    files = v.get("prefs_in_profile") or {}
    user_js = files.get("user.js")
    hd = v.get("hidden_desktop") or {}
    snaps = v.get("gpu_process_by_snapshot") or {}
    alive_at_end = snaps.get("end") if "end" in snaps else None
    return {
        "effective_content_level": {"row": eff, "level": _level((eff or {}).get("value"))},
        "gpu_sandbox_level_row": rows.get("gpu_sandbox_level"),
        "compositing": re.sub(r"\t+", ": ", comp.strip()) if comp else None,
        "webgl_renderer": gl.get("renderer"),
        "webgl2_renderer": gl2.get("renderer"),
        "gpu_process_alive_at_end": alive_at_end,
        "gpu_process_integrity_at_end": (gpu or {}).get("integrity") if gpu else None,
        "gpu_process_by_snapshot": snaps,
        "fonts_read": fonts.get("fonts_read") if fonts.get("measured") else None,
        "fonts_read_by_process_type": fonts.get("fonts_read_by_process_type") if fonts.get("measured") else None,
        "fonts_measured": bool(fonts.get("measured")),
        "navigations": [{"url": n["url"], "ok": n["ok"], "error": n["error"]} for n in v.get("navigations", [])],
        "crashes_seen": (v.get("crash") or {}).get("seen"),
        "crash_detail": v.get("crash"),
        "hidden_desktop_name": hd.get("name"),
        "hidden_desktop_label": hd.get("label_sddl"),
        "hidden_desktop_label_level": hd.get("label_level"),
        "user_js_security_sandbox_lines": user_js,
    }


def assertions_of(result: dict) -> dict:
    """True / False / None (not measured) for each thing the fix promises."""
    user_js = result.get("user_js_security_sandbox_lines")
    return {
        "user_js_has_no_security_sandbox_line": (len(user_js) == 0) if isinstance(user_js, list) else None,
        "hidden_desktop_label_is_low": (result.get("hidden_desktop_label_level") == "Low") if result.get("hidden_desktop_label") is not None else None,
        "gpu_process_alive_at_end": result.get("gpu_process_alive_at_end"),
        "three_navigations_ok": (len(result.get("navigations", [])) == 3 and all(n["ok"] for n in result["navigations"])) if result.get("navigations") else None,
        "no_crash_seen": (not result["crashes_seen"]) if result.get("crashes_seen") is not None else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--binary", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--child", choices=sorted(VARIANTS), help="internal: run one variant in this process")
    args = ap.parse_args()
    if args.child:
        return run_variant(args.child, args.binary, args.out)

    args.out.mkdir(parents=True, exist_ok=True)
    summary = {"seed": SEED, "binary": args.binary, "variants": {}}
    for variant in VARIANTS:
        print("== variant %s ==" % variant, flush=True)
        cmd = [sys.executable, "-u", str(Path(__file__).resolve()), "--child", variant, "--binary", args.binary, "--out", str(args.out)]
        child = subprocess.Popen(cmd)
        timed_out = False
        try:
            child.wait(timeout=CHILD_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            timed_out = True
            print("variant %s: child timed out after %d s" % (variant, CHILD_TIMEOUT_S), flush=True)
            stuck = snapshot("child_timeout")
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True, timeout=60)
        path = args.out / ("%s.json" % variant)
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = None
        if timed_out:
            rec = rec or {"variant": variant}
            rec["child_timeout"] = True
            rec.setdefault("snapshots", []).append(stuck)
            path.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        elif rec is None:
            rec = {"variant": variant, "child_exit": child.returncode, "snapshots": []}
            path.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        v = summarize_variant(rec)
        v["child_exit"] = child.returncode
        v["firefox_left_after"] = kill_firefox()
        summary["variants"][variant] = v
    only = summary["variants"][next(iter(VARIANTS))]
    summary["result"] = result_of(only)
    summary["assertions"] = assertions_of(summary["result"])
    r = summary["result"]
    print("content level: %s | gpu row: %s | compositing: %s | webgl: %s / %s | gpu alive at end: %s (%s) | fonts read: %s %s | navigations ok: %s | crashes: %s | desktop label: %s"
          % (r["effective_content_level"]["level"], (r["gpu_sandbox_level_row"] or {}).get("value"), r["compositing"], r["webgl_renderer"], r["webgl2_renderer"],
             r["gpu_process_alive_at_end"], r["gpu_process_integrity_at_end"], r["fonts_read"], r["fonts_read_by_process_type"], [n["ok"] for n in r["navigations"]],
             r["crashes_seen"], r["hidden_desktop_label"]), flush=True)
    print("assertions: %s" % json.dumps(summary["assertions"]), flush=True)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    # the one thing that fails the run: the core wrote a security.sandbox.* pref
    return 1 if summary["assertions"]["user_js_has_no_security_sandbox_line"] is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
