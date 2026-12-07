#!/usr/bin/env python3
"""The single entry of the fake web (ci-release-18): our engine and Playwright's own Firefox on the same offline pages,
same client, same job. Red when our engine does not idle where stock does, and red as a broken control when stock does not
do what tests/fakeweb/pages.json declares.

    python scripts/run_fakeweb.py --binary PATH [--profile p2|p4] [--patterns a,b] [--repetitions N] [--trace] [--out FILE]

Profile P2: one reused page loads hard pages (tests/fakeweb/sites.py, two origins on 127.0.0.1, every response finite);
red when our engine does not idle where stock does. Profile P4: a user journey of 17 steps over a small multi-page site
(tests/fakeweb/journey_site.py); stock Firefox runs first, then our engine, and the verdict compares every step field by
field (ok, url, title, marker, cookies, history length, open pages, idle, the step's own values). --repetitions is the
number of walks (P4: default 1). The stock client drives both.

The bound of a P2 wait: a P2 page is finite (MAX_DELAY_MS, 3000 ms, is its longest response) and networkidle needs 500 ms of quiet,
so the 10 s default is a cap with margin, never to be read as a cause. A stock cell that does not idle is a broken control or, by
pages.json `stock_firefox_may_lose` (a request the page itself aborts, which stock may never report the end of), stock unsettled:
not red, and ours is then judged against the outcome the page declares. The report keeps `stock_unsettled`, `platform` and the
`stock_unsettled_rate` per pattern, so the rate per platform can be followed across runs from the artifacts.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from fakeweb import journey_site, profile_p2, profile_p4, sites  # noqa: E402

# The patterns that took a routed, reused page to `networkidle` never: a request whose end the page never gets.
HARD = ["leaving_beacons_subframe", "leaving_beacons", "cancel_among_beacons"]


def step_evidence(keys, steps, client_log, site_records):
    """For each (round, step) of `keys`: the step's record with its moments (`m_*`, time.perf_counter() of this process) and what
    the client counted in flight, then what the client heard and what the site saw between the start of the step and the end of
    its idle wait. Kept for a step that differs or whose control broke, so the report says where an open request stopped: never sent,
    never answered, or answered and never heard. Never compared."""
    out = []
    for rec in steps:
        if (rec["round"], rec["n"]) not in keys or "m_step_start" not in rec or "m_idle_end" not in rec:
            continue
        lo, hi = rec["m_step_start"], rec["m_idle_end"]
        def within(e):
            return any(isinstance(v, (int, float)) and lo <= v <= hi for k, v in e.items() if k.startswith("m"))
        out.append({"round": rec["round"], "n": rec["n"], "step": {k: v for k, v in rec.items() if k.startswith(("m_", "t_", "in_flight"))},
                    "client": [e for e in client_log if within(e)], "site": [e for e in site_records if within(e)]})
    return out


def run_p4(args, sync_playwright, not_idle_steps):
    rounds = args.repetitions or 1
    kw = {"idle_timeout_ms": args.idle_timeout_ms or 15000, "trace": args.trace}
    logs = {"stock": ([], []), "candidate": ([], [])}       # (client_log, step_log) of each browser, for the evidence of a red
    # and the same engine input log for both legs (profile_p4.INPUT_LOG), side by side under --moz-log-dir
    origin_a, origin_o, stop = journey_site.start((0, 0))
    try:     # stock first, then ours: the same invocation, one browser at a time
        stock = [] if args.no_stock else profile_p4.run_on_stock(
            sync_playwright, origin_a, origin_o, rounds, client_log=logs["stock"][0], step_log=logs["stock"][1],
            moz_log_dir=args.moz_log_dir, **kw)
        candidate = profile_p4.run_on_candidate(
            sync_playwright, args.binary, origin_a, origin_o, rounds, client_log=logs["candidate"][0], step_log=logs["candidate"][1],
            moz_log_dir=args.moz_log_dir, **kw)
    finally:
        stop()
    if args.no_stock:       # stock is what pages.json says it is
        stock = profile_p4.synthesize_stock(candidate, not_idle_steps)
    fails, broken = profile_p4.verdict(candidate, stock, not_idle_steps)
    report = {"profile": "p4", "rounds": rounds, "candidate": candidate, "stock": stock,
              "fails": fails, "broken_control": broken}
    keys = {(r, n) for r, n, *_ in fails} | {(r, n) for r, n, *_ in broken}
    if keys:
        records = list(stop.state.records)
        report["evidence"] = {side: step_evidence(keys, logs[side][1], logs[side][0], records) for side in logs}
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("%-5s %-42s %-6s %-6s %s" % ("step", "name", "stock", "ours", "idle (stock/ours)"))
    stock_by = {(s["round"], s["n"]): s for s in stock}
    for c in candidate:
        s = stock_by.get((c["round"], c["n"]), {})
        diff = [f for r, n, f, _a, _b in fails if (r, n) == (c["round"], c["n"])]
        print("%-5s %-42s %-6s %-6s %s/%s%s" % (
            "%d.%d" % (c["round"], c["n"]), c["name"][:42], "ok" if s.get("ok") else "FAIL", "ok" if c["ok"] else "FAIL",
            "idle" if s.get("idle") else "busy", "idle" if c["idle"] else "busy",
            ("   DIFF: " + ",".join(diff)) if diff else ""))
    for r, n, field, want, got in fails:
        print("FAIL  round %d step %d %s: stock=%r candidate=%r" % (r, n, field, want, got))
    for r, n, field, err in broken:
        print("BROKEN CONTROL  stock step %d round %d (%s): %s" % (n, r, field, err))
    print("steps: %d, fails: %d, broken controls: %d" % (len(candidate), len(fails), len(broken)))
    return 1 if (fails or broken) else 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", required=True)
    ap.add_argument("--profile", default="p2", choices=["p2", "p4"])
    ap.add_argument("--patterns", default=",".join(HARD), help="comma separated; 'all' for every page")
    ap.add_argument("--repetitions", type=int, default=None, help="p2: loads per page (default 10); p4: walks (default 1)")
    ap.add_argument("--idle-timeout-ms", type=int, default=None, help="default 10000 (p2) / 15000 (p4)")
    ap.add_argument("--no-stock", action="store_true", help="candidate only (the verdict then reads pages.json alone)")
    ap.add_argument("--trace", action="store_true",
                    help="p4: keep per step the request events the client reported and the hits the server saw (report only)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--moz-log-dir", default=None,
                    help="p4: the engine's input log of BOTH legs (profile_p4.INPUT_LOG) into DIR/stock/ and DIR/candidate/, one file per process")
    args = ap.parse_args(argv)

    import importlib

    sync_playwright = importlib.import_module("playwright.sync_api").sync_playwright   # the stock client, by name

    pages = json.loads((ROOT / "tests" / "fakeweb" / "pages.json").read_text(encoding="utf-8"))
    declared = pages["stock_firefox"]
    if args.profile == "p4":
        return run_p4(args, sync_playwright, pages["journey_p4"]["not_idle_steps"])
    if args.repetitions is None:
        args.repetitions = 10
    if args.idle_timeout_ms is None:
        args.idle_timeout_ms = 10000
    patterns = [p for p in sites.PATTERNS if p != "quiet"] if args.patterns == "all" else args.patterns.split(",")
    unknown = [p for p in patterns if p not in sites.PATTERNS]
    if unknown:
        ap.error("unknown patterns: %s" % unknown)

    origin_a, _origin_o, stop = sites.start((0, 0))
    try:
        kw = {"idle_timeout_ms": args.idle_timeout_ms}
        # stock first, then ours: one browser at a time, the same invocation (ci-release-18)
        stock = [] if args.no_stock else profile_p2.run_on_stock(sync_playwright, origin_a, patterns, args.repetitions, **kw)
        candidate = profile_p2.run_on_candidate(sync_playwright, args.binary, origin_a, patterns, args.repetitions, **kw)
    finally:
        stop()

    if args.no_stock:       # stock is what pages.json says it is
        stock = [dict(c, idle=declared.get(c["pattern"], "idle") == "idle") for c in candidate]
    may_lose = pages.get("stock_firefox_may_lose", {})
    fails, broken, unsettled = profile_p2.verdict(candidate, stock, declared, may_lose)
    return finish_p2(args, patterns, candidate, stock, fails, broken, unsettled, may_lose)


def finish_p2(args, patterns, candidate, stock, fails, broken, unsettled, may_lose):
    """The report of a P2 run (written to --out), the lines printed, and the exit code: 1 on a fail or a broken control, never on unsettled alone."""
    by_key = {(c["round"], c["pattern"], c["canary"], c["after"]): c for c in stock}
    unsettled_cells = [{"round": key[0], "pattern": key[1], "in_flight": [r.get("url") for r in by_key[key].get("in_flight") or []]}
                       for key, _err in unsettled]
    rate = {pattern: {"unsettled": sum(1 for u in unsettled_cells if u["pattern"] == pattern),
                      "rounds": sum(1 for c in stock if c["pattern"] == pattern and not c["canary"])}
            for pattern in may_lose}
    report = {"profile": args.profile, "patterns": patterns, "repetitions": args.repetitions, "platform": sys.platform,
              "candidate": candidate, "stock": stock, "fails": fails, "broken_control": broken,
              "stock_unsettled": unsettled_cells, "stock_unsettled_rate": rate}
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    for key, err in fails:
        print("FAIL  round %d  %s%s: %s" % (key[0], key[1], " (canary after %s)" % key[3] if key[2] else "", err))
    for key, err in broken:
        print("BROKEN CONTROL  stock did not idle on %s round %d: %s" % (key[1], key[0], err))
    for cell in unsettled_cells:
        print("STOCK UNSETTLED  %s round %d: %s (pages.json stock_firefox_may_lose)" % (cell["pattern"], cell["round"], ", ".join(map(str, cell["in_flight"]))))
    print("cells: %d, fails: %d, broken controls: %d, stock unsettled: %d" % (len(candidate), len(fails), len(broken), len(unsettled_cells)))
    return 1 if (fails or broken) else 0


if __name__ == "__main__":
    sys.exit(main())
