#!/usr/bin/env python3
"""The footprint of an official RETAIL Firefox with a real window, and the declared rows of the host oracle that it explains.

    python scripts/ci_ab_host.py retail <firefox.exe> --leg windows-x86_64 --out footprint-retail.json [--build build.json] [--launches 3]
    python scripts/ci_ab_retail.py derive --diff diff.json --retail footprint-retail.json --capture <path of the capture> [--expected ci/ab-host-expected.json] [--write]
    python scripts/ci_ab_retail.py host-only --diff diff.json --run-id <id of the candidate run> [--expected ci/ab-host-expected.json] [--write]

`retail` (Windows) is the host oracle's own recorder (`ci_ab_host`: the same process-creation audit and the same Kernel-File trace, the same staged folder, the same classification of
the paths and the same footprint document) run on a browser nobody drives: a retail Firefox, started with a fresh profile and one page of the oracle's lab, windowed (no `-headless`,
no Juggler), closed the way a user closes it (WM_CLOSE to its window). A discarded warm-up launch first, then `--launches` measured ones. Retail has no seed: the launches are
numbered from 0.

`derive` (`--hidden-desktop` for the capture made on the core's hidden desktop, whose rows carry the reason "hidden desktop") reads the A/B verdict of a candidate run (`diff.json`) and that capture, and writes one declared row for each difference that retail windowed ALSO shows, the sides the other
way round included: a difference is explained when the candidate has the path (or the kind of process) exactly when retail windowed has it. A difference that retail windowed
does not show stays undeclared and is listed. Each row carries its source: the path of the capture, the run that made it and the sha256 of the xul.dll of the retail build.

`host-only` writes the rows of the differences of a Linux A/B (`diff.json` of a candidate run) that nothing in a page can read: the host's own files that the published engine opens and the candidate does not, or the
other way round. Each row has the reason "host only" and a `note` naming the cause; the cause comes from the rule table HOST_ONLY_RULES (a pattern of the normalised leaf, the direction it is
declared in, the note), never from a hand-typed row. A leaf that no rule names, or that a rule names in the other direction, or that is not the same in every seed of the run, refuses the whole run: no row is
written and the leaves are listed. The source of a row is the candidate run and the sha256 of the diff.json it was derived from.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "tests"))
import ci_ab_host as host  # noqa: E402

REASON = "real window, decided 01/12"
#: The reason of a row whose source is the retail capture made on the HIDDEN DESKTOP the core creates (`--hidden-desktop`): the difference is the desktop's, not the window's.
REASON_HIDDEN = "hidden desktop"
#: The capture of retail on the core's hidden desktop says so in its `mode` (the recorder of RetailCaptures); a capture made without it is the real window's.
HIDDEN_MODE = "hidden desktop"
RETAIL_LABEL = "retail"
#: What a fresh profile of a retail Firefox does that a user's does not repeat and that is no trace of a window: the welcome page and the default-browser question. They are written in the
#: profile's user.js, and the footprint carries them (`prefs`).
RETAIL_PREFS = {
    "browser.aboutwelcome.enabled": False,
    "browser.shell.checkDefaultBrowser": False,
    "browser.startup.homepage_override.mstone": "ignore",
    "datareporting.policy.firstRunURL": "",
}
#: Seconds a launch may take to show its browser parent, to load the last stage of the lab page, and to end after the close; the hold after the page has loaded.
PARENT_LIMIT_S = 60
PAGE_LIMIT_S = 60
CLOSE_LIMIT_S = 60
HOLD_AFTER_PAGE_S = 5
LAST_STAGE = "kind=css&id=ld3"


def user_js(prefs=None) -> str:
    return "".join("user_pref(%s, %s);\n" % (json.dumps(k), json.dumps(v)) for k, v in sorted((RETAIL_PREFS if prefs is None else prefs).items()))


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# -
# The launch.

def browser_parents_of(profile: Path, processes=None) -> list:
    """The pids, oldest first, of the browser parents that were started with `-profile <profile>`: a `firefox.exe` without `-contentproc` whose command line names the profile. On
    Windows there are two: the launcher process the command started, and the browser it starts and waits for (run 46880238752: the oldest one has no window). Empty when none (yet)."""
    if processes is None:
        import psutil

        processes = psutil.process_iter()
    found = []
    for p in processes:
        try:
            if p.name().lower() != "firefox.exe":
                continue
            cmd = [str(a) for a in p.cmdline()]
            if "-contentproc" not in cmd and str(profile) in cmd:
                found.append((p.create_time(), p.pid))
        except Exception:  # noqa: BLE001 - a process that is gone
            continue
    return [pid for _born, pid in sorted(found)]


def browser_parent_of(profile: Path, processes=None) -> int | None:
    """The oldest of `browser_parents_of`, None when there is none (yet)."""
    found = browser_parents_of(profile, processes)
    return found[0] if found else None


def close_windows_of(pid: int) -> int:
    """WM_CLOSE to every visible top-level window of the process `pid`, the close of a user's click on the X; returns how many were asked (Windows only)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    asked = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            user32.PostMessageW(hwnd, 0x0010, 0, 0)
            asked.append(hwnd)
        return True

    user32.EnumWindows(proc_type(each), 0)
    return len(asked)


def wait_for(condition, limit_s: float, period: float = 0.25, sleep=time.sleep, now=time.monotonic):
    """The value of `condition()` as soon as it is truthy, else None after `limit_s`."""
    deadline = now() + limit_s
    while True:
        value = condition()
        if value:
            return value
        if now() >= deadline:
            return None
        sleep(period)


def last_stage_served(state) -> bool:
    """Whether the lab site has answered the request of the last stage of its page (the stylesheet ld3): what a window has when its page is done."""
    return any(r.get("ev") == "request" and LAST_STAGE in r.get("path", "") for r in list(state.records))


def run_retail_seed(binary: str, index: int, work: Path, name: str, audit_dir=None) -> dict:
    """One launch of the retail Firefox at `binary`, windowed: a fresh profile, the lab's home page, the close of a user. Returns the footprint of the launch (`ci_ab_host._seed_result`),
    its `seed` being the number of the launch; a launch that did not start, did not show its page or did not end by itself has it in its `problems`."""
    import psutil
    from fakeweb import journey_site

    seed_work = work / name
    profile = seed_work / "profile"
    profile.mkdir(parents=True)
    (profile / "user.js").write_text(user_js(), encoding="utf-8")
    trace = host.WindowsTrace(seed_work)
    try:
        trace.start()
    except host.TraceError as e:
        trace.cleanup()
        return {"seed": index, "steps": [], "kinds": {}, "files": [], "ours": {}, "trace": {"source": "etw+audit", "exited": False}, "problems": [host.trace_not_started(e)]}
    origin_a, _origin_o, stop_site = journey_site.start((0, 0))
    problems, process, parent, close = [], None, None, None
    try:
        print(host.crash.launch_line(index, name, RETAIL_LABEL))
        sys.stdout.flush()
        process = subprocess.Popen([binary, "-no-remote", "-profile", str(profile), origin_a + "/"], cwd=str(seed_work), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        parent = wait_for(lambda: browser_parent_of(profile), PARENT_LIMIT_S)
        if parent is None:
            problems.append("no browser parent (firefox.exe without -contentproc, -profile %s) in %d s of the start" % (profile, PARENT_LIMIT_S))
        elif not wait_for(lambda: last_stage_served(journey_site.STATE), PAGE_LIMIT_S):
            problems.append("the lab page's last stage (%s) was not requested in %d s: the window did not show the page" % (LAST_STAGE, PAGE_LIMIT_S))
        else:
            time.sleep(HOLD_AFTER_PAGE_S)
        started = time.monotonic()
        parents = browser_parents_of(profile)
        asked = sum(close_windows_of(pid) for pid in parents)
        if parent is not None and not asked:
            problems.append("no browser parent of %s (%s) had a visible window to close" % (profile, ", ".join(str(p) for p in parents) or "none"))
        ended = wait_for(lambda: not any(psutil.pid_exists(pid) for pid in parents), CLOSE_LIMIT_S) if parent is not None else True
        if not ended:
            problems.append("the browser did not end %d s after WM_CLOSE: it was ended by the oracle" % CLOSE_LIMIT_S)
        close = {"windows_asked": asked, "close_s": round(time.monotonic() - started, 2), "ended_by_itself": bool(ended)}
        for pid in (parent, process.pid):
            if pid is not None:
                kill_tree(pid)
        result = host._seed_result(binary, index, seed_work, [], seed_work / "none.log", trace, process.pid, True, close,
                                   lambda audit: host.save_audit(audit_dir, name, index, audit))
    except host.TraceError as e:
        result = {"seed": index, "steps": [], "kinds": {}, "files": [], "ours": {}, "trace": {"exited": False}, "problems": ["the trace of the run could not be taken: %s" % e]}
    finally:
        stop_site()
        for pid in (parent, process.pid if process is not None else None):
            if pid is not None:
                kill_tree(pid)
        trace.cleanup()
    result["problems"] = result.get("problems", []) + problems
    return result


def kill_tree(pid: int) -> None:
    """The process `pid` and what is left of its descendants ended (nothing is left of a browser that closed by itself)."""
    import psutil

    try:
        parent = psutil.Process(pid)
        victims = parent.children(recursive=True) + [parent]
    except psutil.Error:
        return
    for p in victims:
        try:
            p.kill()
        except psutil.Error:
            pass


def run_retail(binary: str, leg: str, launches: int, label: str, audit_dir=None) -> dict:
    """The footprint document of the retail browser at `binary` (a staged copy: `host.staged_engine`): a warm-up and `launches` measured launches, one browser at a time."""
    work = Path(tempfile.mkdtemp(prefix="ab-host-"))
    problems, seeds = [], []
    try:
        warm = run_retail_seed(binary, 0, work, "warmup", audit_dir)
        problems += ["warm-up: %s" % p for p in warm.get("problems", [])]
        print("warm-up (discarded): %s; %d host paths" % (json.dumps(warm["kinds"], sort_keys=True), len(warm["files"])))
        sys.stdout.flush()
        for index in range(launches):
            fp = run_retail_seed(binary, index, work, "measured%d" % index, audit_dir)
            seeds.append(fp)
            problems += ["launch %d: %s" % (index, p) for p in fp.get("problems", [])]
            print("launch %d: %s; %d host paths" % (index, json.dumps(fp["kinds"], sort_keys=True), len(fp["files"])))
            sys.stdout.flush()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"format": host.FORMAT, "engine": label, "leg": leg, "platform": sys.platform, "seeds": seeds, "warmup": warm, "problems": problems,
            "binary": os.path.basename(os.path.dirname(os.path.realpath(binary))), "prefs": RETAIL_PREFS,
            "user_root": host.profile_root_of_this_machine()}


def capture(args) -> int:
    """`retail`: stage the build, run it, write the document with what names the build (`build.json` of the fetch: the installer's sha256 and the BuildID; the sha256 of its xul.dll) and the
    run that made it (GITHUB_RUN_ID, GITHUB_SHA). 0 when the document was written and holds no problem, 1 when it holds one (it is written all the same), 2 when nothing could run."""
    if sys.platform != "win32":
        print("the retail capture is for Windows")
        return 3
    binary = Path(args.binary)
    if not binary.is_file():
        print("FAIL %s does not exist" % binary)
        return 2
    build = json.loads(Path(args.build).read_text(encoding="utf-8")) if args.build else {}
    xul = binary.parent / "xul.dll"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with host.staged_engine(str(binary)) as staged:
        document = run_retail(staged, args.leg, args.launches, args.label, args.out.parent / (args.out.stem + ".audit"))
    document.update({"build": build, "xul_sha256": sha256_file(xul) if xul.is_file() else None,
                     "run": {"id": os.environ.get("GITHUB_RUN_ID"), "sha": os.environ.get("GITHUB_SHA"), "repository": os.environ.get("GITHUB_REPOSITORY")}})
    host.write_json(args.out, document)
    for line in document["problems"]:
        print("FAIL " + line)
    print("RETAIL CAPTURE %s: %d measured launches, %d problems" % ("FAILED" if document["problems"] else "OK", len(document["seeds"]), len(document["problems"])))
    return 1 if document["problems"] else 0


# -
# The rows.

def retail_state(document: dict) -> dict:
    """{"files": {normalised path: n launches}, "kinds": {kind: n launches}, "launches": n}: how many of the measured launches of the retail capture have each host path (normalised
    as the rows' names, `host.normalise_leaf`) and each kind of process."""
    files: dict = {}
    kinds: dict = {}
    seeds = document.get("seeds", [])
    for seed in seeds:
        for path in {host.normalise_leaf(p, document.get("user_root")) for p in seed.get("files", [])}:
            files[path] = files.get(path, 0) + 1
        for kind in host.judged_kinds(seed):
            kinds[kind] = kinds.get(kind, 0) + 1
    return {"files": files, "kinds": kinds, "launches": len(seeds)}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def source_of(document: dict, capture_path: str) -> dict:
    build = document.get("build") or {}
    return {"capture": capture_path, "run_id": (document.get("run") or {}).get("id"), "xul_sha256": document.get("xul_sha256"),
            "installer_sha256": build.get("sha256") or build.get("installer_sha256"), "build_id": build.get("build_id") or build.get("buildid")}


def derive(diff: dict, document: dict, capture_path: str, os_name: str = "windows", user_root: str | None = None, hidden_desktop: bool = False) -> tuple:
    """`(rows, undeclared)`: one row for each leaf of `diff["differences"]` (the A/B verdict of a candidate) whose two sides are the same in every seed it differs in and that retail
    windowed explains (the candidate has the path or the kind exactly when retail has it in every measured launch); the others, with what retail does, are `undeclared`.
    `hidden_desktop` says the capture is retail on the core's hidden desktop: its rows carry REASON_HIDDEN, and a capture is refused when its `mode` and this flag disagree."""
    if hidden_desktop != str(document.get("mode") or "").startswith(HIDDEN_MODE):
        raise ValueError("the capture %s a hidden-desktop capture: the reason of its rows cannot be %r" % ("is not" if hidden_desktop else "is", REASON_HIDDEN if hidden_desktop else REASON))
    reason = REASON_HIDDEN if hidden_desktop else REASON
    retail = retail_state(document)
    full = retail["launches"]
    if not full:
        raise ValueError("the retail capture has no measured launch")
    grouped: dict = {}
    for d in diff["differences"]:
        grouped.setdefault(d["leaf"], []).append(d)
    rows, undeclared = [], []
    for leaf, items in sorted(grouped.items()):
        category = items[0]["category"]
        sides = {(host._state(d["a"]), host._state(d["b"])) for d in items}
        name = host.normalise_leaf(leaf[len("file."):], user_root or diff.get("user_root")) if category == "file" else leaf[len("proc."):]
        seen = retail["files" if category == "file" else "kinds"].get(name, 0)
        retail_has = seen == full
        entry = {"leaf": leaf, "name": name, "category": category, "seeds": sorted(d["seed"] for d in items), "sides": sorted(sides),
                 "retail_launches_with_it": "%d/%d" % (seen, full)}
        if category not in ("file", "proc") or len(sides) != 1:
            undeclared.append(dict(entry, why="the difference is not the same in every seed it shows in" if len(sides) != 1 else "not a path nor a process kind"))
            continue
        (published, candidate), = sides
        if (candidate == "present") != retail_has or (seen not in (0, full)):
            undeclared.append(dict(entry, why="retail windowed %s it, the candidate %s it" % ("has" if retail_has else "does not have", "has" if candidate == "present" else "does not have")
                                   if seen in (0, full) else "retail windowed has it in %d of %d launches" % (seen, full)))
            continue
        rows.append({"id": "%s-%s" % (category, _slug(name)), "os": os_name, "category": category, "name": name, "published": published, "candidate": candidate,
                     "reason": reason, "source": source_of(document, capture_path)})
    return rows, undeclared


def derive_command(args) -> int:
    diff = json.loads(args.diff.read_text(encoding="utf-8"))
    document = json.loads(args.retail.read_text(encoding="utf-8"))
    rows, undeclared = derive(diff, document, args.capture, user_root=args.user_root, hidden_desktop=args.hidden_desktop)
    print("%d rows derived, %d differences retail windowed does not show (left undeclared)" % (len(rows), len(undeclared)))
    for row in rows:
        print("ROW %s: published %s, candidate %s" % (row["id"], row["published"], row["candidate"]))
    for entry in undeclared:
        print("UNDECLARED %s (seeds %s): %s; retail launches with it %s" % (entry["leaf"], entry["seeds"], entry["why"], entry["retail_launches_with_it"]))
    if args.write:
        current = json.loads(args.expected.read_text(encoding="utf-8"))
        kept = [r for r in current["differences"] if r["id"] not in {x["id"] for x in rows}]
        current["differences"] = kept + rows
        args.expected.write_text(json.dumps(current, indent=2, sort_keys=False) + "\n", encoding="utf-8", newline="\n")
        print("wrote %d rows in %s" % (len(current["differences"]), args.expected))
    return 0


# -
# The rows of the host only differences of a Linux A/B (`host-only`).

REASON_HOST_ONLY = "host only"
NOTE_GTK_SETTINGS = "a real window initialises GtkSettings; every page-visible key is the core's pref (nsXPLookAndFeel.cpp:1024/:1035/:1087)"
NOTE_FONTCONFIG = "the published engine reads the host's fontconfig tree and the candidate never does: cause commit bddc7de757 (engine, the empty fontconfig)"
NOTE_XDG = "cause core #384 (the GTK environment)"
NOTE_NOT_TRACED = "not traced"
#: (pattern of the normalised name of the leaf (`host.normalise_leaf`: a backslash for each `/`, `<profile>` for the home folder of the run), (published, candidate) the row is declared in, the note naming the cause).
#: The first rule that matches names the leaf; a leaf that none matches is refused.
HOST_ONLY_RULES = (
    (re.compile(r"^\\(etc|usr\\share)\\gtk-3\.0\\settings\.ini$"), ("absent", "present"), NOTE_GTK_SETTINGS),
    (re.compile(r"^\\etc\\fonts(\\.*)?$"), ("present", "absent"), NOTE_FONTCONFIG),
    (re.compile(r"^\\usr\\share\\fontconfig(\\.*)?$"), ("present", "absent"), NOTE_FONTCONFIG),
    (re.compile(r"^<profile>\\\.config\\fontconfig(\\.*)?$"), ("present", "absent"), NOTE_FONTCONFIG),
    (re.compile(r"^<profile>\\\.fonts\.conf\.d(\\.*)?$"), ("present", "absent"), NOTE_FONTCONFIG),
    (re.compile(r"^<profile>\\\.config$"), ("present", "absent"), NOTE_FONTCONFIG),
    (re.compile(r"^\\etc\\xdg$"), ("present", "absent"), NOTE_XDG),
    (re.compile(r"^<profile>\\\.config\\mozilla\\firefox\\(Crash Reports|Pending Pings)(\\.*)?$"), ("present", "absent"), NOTE_NOT_TRACED),
    (re.compile(r"^<profile>\\\.config\\mozilla\\firefox\\profiles\.ini$"), ("present", "absent"), NOTE_NOT_TRACED),
    (re.compile(r"^\\proc(\\(N|self))?$"), ("absent", "present"), NOTE_NOT_TRACED),
)


def host_only_rule_for(name: str, published: str, candidate: str) -> tuple:
    """`(note, why)`: the note of the first rule whose pattern matches `name` and whose direction is `(published, candidate)`; `note` is None, and `why` says it, for a leaf no rule names or one named in the other direction."""
    named = [(direction, note) for pattern, direction, note in HOST_ONLY_RULES if pattern.match(name)]
    if not named:
        return None, "no rule names it"
    for direction, note in named:
        if direction == (published, candidate):
            return note, ""
    return None, "a rule names it as published %s, candidate %s, not as published %s, candidate %s" % (*named[0][0], published, candidate)


def derive_host_only(diff: dict, run_id: str, diff_sha256: str, os_name: str = "linux", diff_name: str = "diff.json") -> tuple:
    """`(rows, refused)`: one row for each leaf of `diff["differences"]` (the A/B verdict of the candidate run `run_id`) that a rule of HOST_ONLY_RULES names, in the direction the rule says, with the same two sides in
    every seed of the run; the others are `refused`, each with its leaf, seeds and why. The row is per normalised leaf (`host.normalise_leaf` with the `user_root` of the diff) and its `os` is `os_name`."""
    if diff.get("mode") != "a-b":
        raise ValueError("the diff is not an A/B verdict (mode %r): the host only rows are declared on an A/B" % diff.get("mode"))
    seeds = sorted({d["seed"] for d in diff["differences"]})
    grouped: dict = {}
    for d in diff["differences"]:
        grouped.setdefault(d["leaf"], []).append(d)
    rows, refused = [], []
    for leaf, items in sorted(grouped.items()):
        category = items[0]["category"]
        sides = {(host._state(d["a"]), host._state(d["b"])) for d in items}
        found = sorted(d["seed"] for d in items)
        entry = {"leaf": leaf, "seeds": found}
        if category != "file":
            refused.append(dict(entry, why="not a path: no rule names a %s" % category))
            continue
        if len(sides) != 1 or found != seeds:
            refused.append(dict(entry, why="the difference is not the same in every seed of the run (seeds of the run %s)" % seeds))
            continue
        name = host.normalise_leaf(leaf[len("file."):], diff.get("user_root"))
        (published, candidate), = sides
        note, why = host_only_rule_for(name, published, candidate)
        if note is None:
            refused.append(dict(entry, why=why, name=name))
            continue
        rows.append({"id": "%s-file-%s" % (os_name, _slug(name)), "os": os_name, "category": "file", "name": name, "published": published, "candidate": candidate,
                     "reason": REASON_HOST_ONLY, "note": note, "source": {"run_id": str(run_id), "diff": diff_name, "diff_sha256": diff_sha256}})
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("two leaves give the same row id: %s" % sorted({i for i in ids if ids.count(i) > 1}))
    return rows, refused


def host_only_command(args) -> int:
    raw = args.diff.read_bytes()
    rows, refused = derive_host_only(json.loads(raw.decode("utf-8")), args.run_id, hashlib.sha256(raw).hexdigest(), os_name=args.os)
    causes: dict = {}
    for row in rows:
        causes[row["note"]] = causes.get(row["note"], 0) + 1
    print("%d host only rows derived, %d leaves refused" % (len(rows), len(refused)))
    for note, n in sorted(causes.items()):
        print("CAUSE %d rows: %s" % (n, note))
    for entry in refused:
        print("REFUSED %s (seeds %s): %s" % (entry["leaf"], entry["seeds"], entry["why"]))
    if refused:
        print("nothing written: a leaf no rule of HOST_ONLY_RULES names is not declared")
        return 2
    if args.write:
        current = json.loads(args.expected.read_text(encoding="utf-8"))
        kept = [r for r in current["differences"] if r["id"] not in {x["id"] for x in rows}]
        current["differences"] = kept + rows
        args.expected.write_text(json.dumps(current, indent=2, sort_keys=False) + "\n", encoding="utf-8", newline="\n")
        print("wrote %d rows in %s" % (len(current["differences"]), args.expected))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("retail")
    r.add_argument("binary")
    r.add_argument("--leg", required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--build", type=Path, default=None, help="build.json of core's scripts/retail/firefox_build.py fetch")
    r.add_argument("--launches", type=int, default=3)
    r.add_argument("--label", default="retail windowed")
    d = sub.add_parser("derive")
    d.add_argument("--diff", type=Path, required=True)
    d.add_argument("--retail", type=Path, required=True)
    d.add_argument("--capture", required=True, help="the path of the capture in RetailCaptures")
    d.add_argument("--expected", type=Path, default=host.EXPECTED_FILE)
    d.add_argument("--user-root", default=None, help="the folder that holds the profile folders on the machine of the A/B run, when its diff.json does not say (user_root)")
    d.add_argument("--hidden-desktop", action="store_true", help="the capture is retail on the core's hidden desktop (its mode says so): the rows carry the reason %r" % REASON_HIDDEN)
    d.add_argument("--write", action="store_true")
    h = sub.add_parser("host-only")
    h.add_argument("--diff", type=Path, required=True, help="the diff.json of the A/B of a candidate run")
    h.add_argument("--run-id", required=True, help="the id of the candidate run that made the diff.json")
    h.add_argument("--expected", type=Path, default=host.EXPECTED_FILE)
    h.add_argument("--os", default="linux", help="the os of the rows: the platform of the A/B (the matcher applies a row to the A/B of its own os)")
    h.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "retail":
        return capture(args)
    return host_only_command(args) if args.cmd == "host-only" else derive_command(args)


if __name__ == "__main__":
    sys.exit(main())
