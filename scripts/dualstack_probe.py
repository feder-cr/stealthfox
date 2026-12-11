"""The dual-stack probe: retail Firefox 159 in the dual-stack lab reaches the sites over IPv6 where it must and over IPv4 where it must.

    python scripts/dualstack_probe.py run [--out result/dualstack]    # build the lab, run the cases, write the record and the summary, tear the lab down
    python scripts/dualstack_probe.py cleanup [--prefix P | --all]    # tear the lab of the prefix down (default: DUALSTACK_NS_PREFIX, ds) and close what it left, or every lab of the machine (a step with ``if: always()``)
    python scripts/dualstack_probe.py retail-env --work DIR           # print ``INVPW_RETAIL_FIREFOX=<path>`` for a build that firefox_build.py fetched into DIR
    python scripts/dualstack_probe.py retail-case --client LABEL --out DIR --port N   # (internal) the cases of one client, run inside its namespace
    python scripts/dualstack_probe.py udp-listen --log FILE --ports-file FILE            # (internal) the UDP listener of the server namespace
    python scripts/dualstack_probe.py udp-send --client LABEL --port N --token T         # (internal) one datagram per family of the client, to the sites
    python scripts/dualstack_probe.py peer-listen --ports-file FILE                      # (internal) a TCP server that answers with the address it sees the client at
    python scripts/dualstack_probe.py peer-ask --host ADDRESS --port N                   # (internal) prints what a peer-listen server saw of this namespace

Exit code of ``run``: 0 when every expected case reads as expected, 1 when a measured case differs, 2 when the probe could not measure (the lab was not built, the retail build or
devcon is missing, a case produced no reading). A case that could not be read is never a pass.

THE CASES. In each client (Linux: ``cli4``, ``cli6``, ``cli46``, ``cli46u`` and ``clipx`` of tests/_dualstack_lab.py, each in its namespace; Windows: the one adapter, the dual-stack client) the retail browser
(tests/_retail_reference.py: Firefox 159 through Marionette on a display of its own) visits ``http://<destination>:<port>/family`` for the five destinations of the plan (the three names of the
zone, the IPv6 literal and the IPv4 literal of the site) and reads the family the echo server saw in the body of the page, or ``error:<code>`` when the document is an error page
(``about:neterror``, with Firefox's own code). What is expected is a function of the families over which the client reaches the sites (``_dualstack_lab.expected``), not a table: ``cli46u``
reads as ``cli46``, and ``clipx`` (the browser behind a proxy, started WITHOUT one) has no direct road, so every destination must be an error.

THE CHECKS BESIDE THE CASES (Linux; each one is a row of the table, judged). ``clipx``: the DNS trap on the proxies' side saw at least one query (the leak of the system resolver is measured,
so the trap works as an instrument), and no request reached the server namespace during the case (the road is closed). ``cli46u``'s router drops UDP: a datagram from ``cli46u`` to a UDP port of
the lab does not arrive, and the same datagram from ``cli46`` does (the control, which also fences the first: the listener reads in arrival order); the names of the zone resolve from ``cli46u``
(UDP to port 53 of the lab's DNS passes). The proxies of context A (``ds-pxa``, reachable from the dual-stack home over its extended LAN, with a public exit of their own): from ``cli46`` their
listener is reached at the address ``lab.context_proxy_host`` names and sees ``cli46``'s own address (no translation); a connection ``ds-pxa`` opens to the sites is seen at ``ds-pxa``'s exit,
and the same connection from ``cli46`` at the exit of the home (the control), and the two differ, which is what makes a leak past the proxy measurable.

THE DIAGNOSIS (reported, never judged): ``socket.getaddrinfo`` with ``AI_ADDRCONFIG`` for the three names, run in the client before Firefox starts; the log of Firefox's network link service
(``MOZ_LOG=nsNotifyAddr:5,NetlinkService:5,nsHostResolver:5,sync``, one file per case) and its ``has IPv6`` lines; the queries the DNS server saw, by client, name and type; the requests the
echo server saw, by family and path; on Linux the routes, neighbours and forwarding of each namespace; on Windows the connectivity of the runner after each step of the build.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
sys.path.insert(0, str(TESTS))

import _dualstack_lab as lab  # noqa: E402
from _waits import wait_until  # noqa: E402

EXIT_PASS, EXIT_DIFFERS, EXIT_UNMEASURED = 0, 1, 2
ENV_VARIABLE = "INVPW_RETAIL_FIREFOX"
DEFAULT_OUT = Path("result") / "dualstack"
#: What the browser's network link service logs (the modules of netwerk/system/netlink and netwerk/system/win32) and the resolver that asks the questions.
MOZ_LOG = "nsNotifyAddr:5,NetlinkService:5,nsHostResolver:5,sync"
#: The deadline of the wait for the link service's own line (the event the browser says once it has read the network), and of one case.
LINK_SERVICE_DEADLINE_S = 30.0
CASE_DEADLINE_S = 900.0
#: A process whose command line holds one of these is the lab's (a server, or the retail browser of a case: its profile folder is ``invpw-retail-*``).
ECHO_PORTS = "echo-port.json"
UDP_PORTS = "udp-port.json"
LEFTOVER_MARKERS = ("_dualstack_dns.py", "_dualstack_echo.py", "_dualstack_trap.py", "udp-listen", "peer-listen", "invpw-retail-")
#: The deadline of the wait for the control datagrams of the UDP check to be read by the listener.
UDP_DEADLINE_S = 15.0
#: The deadline of one connection of the exit check (a connect and the answer; a healthy one takes milliseconds).
PEER_DEADLINE_S = 30.0
PEER_PORTS = "peer-ports.json"
NOT_MEASURED = "not measured"
#: The runner is still on the network when any answer comes from this server (an error status is an answer); a failure to connect is not.
ONLINE_URL = "https://api.github.com/"


# ---------------------------------------------------------------------------------------------------------------------------------------------- one client

def error_code(text: str) -> Optional[str]:
    """The code of Firefox's error page in an ``about:neterror?e=<code>&...`` address (or in a message that holds one), None when there is none."""
    at = text.find("about:neterror")
    if at < 0:
        return None
    query = urllib.parse.urlsplit(text[at:].split()[0].split('"')[0]).query
    found = urllib.parse.parse_qs(query).get("e")
    return found[0] if found else "unknown"


def classify(state: Optional[Dict[str, Any]], note: Optional[str]) -> str:
    """The reading of a visit: ``4`` or ``6`` from the page's body, ``error:<code>`` from an error page, ``unreadable`` otherwise."""
    uri = str((state or {}).get("uri") or "")
    code = error_code(uri) or error_code(note or "")
    if code is not None:
        return "error:" + code
    try:
        family = json.loads(str((state or {}).get("text") or "")).get("family")
    except (ValueError, AttributeError):
        return "unreadable"
    return str(family) if family in (4, 6) else "unreadable"


def visit(driver: Any, key: str, port: int) -> Dict[str, Any]:
    url = lab.destination_url(key, port)
    note: Optional[str] = None
    try:
        driver.goto(url)
    except (RuntimeError, OSError) as failure:      # Marionette answers a navigation that ended on an error page with an error that names it
        note = str(failure)
    state: Optional[Dict[str, Any]] = None
    try:
        state = driver.eval("({uri: document.documentURI, text: document.body ? document.body.innerText : ''})")
    except (RuntimeError, OSError) as failure:
        note = note or str(failure)
    return {"url": url, "read": classify(state, note), "uri": (state or {}).get("uri"), "note": note}


def log_lines(folder: Path, label: str) -> Tuple[List[str], List[str]]:
    """(the files of the browser's log of this case, their ``has IPv6`` lines)."""
    files = sorted(folder.glob("moz-%s.log*" % label))
    lines: List[str] = []
    for path in files:
        lines += [line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if "has IPv6" in line]
    return [p.name for p in files], lines


def retail_case(label: str, out: Path, port: int) -> Dict[str, Any]:
    """The five visits of one client, run inside its namespace, and the diagnosis before and after; written to ``case-<label>.json`` and returned."""
    from _retail_reference import RetailDriver, RetailSession, retail_executable

    out.mkdir(parents=True, exist_ok=True)
    plan = lab.client(lab.DUAL_STACK if label == lab.LABEL_ON_WINDOWS else label)
    record: Dict[str, Any] = {"client": label, "families": list(plan.reach),
                              "getaddrinfo": {name: lab.resolve_families(name, port) for name in lab.NAMES.values()}, "results": {}}
    os.environ["MOZ_LOG"] = MOZ_LOG
    os.environ["MOZ_LOG_FILE"] = str(out / ("moz-%s.log" % label))
    with RetailSession(retail_executable(), 1.0) as session:
        driver = RetailDriver(session)
        # The browser says "has IPv6: <0|1>" once its link service has read the network; the visits start after that line (or after the deadline, which is recorded).
        record["link_service_line_seen"] = wait_until(lambda: bool(log_lines(out, label)[1]), LINK_SERVICE_DEADLINE_S, lambda: driver.wait_for_timeout(200))
        for key in lab.DESTINATIONS:
            record["results"][key] = visit(driver, key, port)
    record["log_files"], record["has_ipv6_lines"] = log_lines(out, label)
    lab.write_json(out / ("case-%s.json" % label), record)
    return record


def run_case(label: str, prefix: Sequence[str], out: Path, port: int) -> Dict[str, Any]:
    """``retail-case`` as a child process (in a namespace on Linux, with ``prefix``), closed with its tree at the deadline; its record, or ``{"error": ...}``."""
    argv = list(prefix) + [sys.executable, str(Path(__file__).resolve()), "retail-case", "--client", label, "--out", str(out), "--port", str(port)]
    (out / ("case-%s.json" % label)).unlink(missing_ok=True)
    with open(out / ("case-%s.stderr.txt" % label), "w", encoding="utf-8") as stderr:
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=stderr, text=True)
        try:
            process.communicate(timeout=CASE_DEADLINE_S)
        except subprocess.TimeoutExpired:
            lab.kill_tree(process.pid)
            process.communicate()
            return {"client": label, "error": "the case did not end in %.0f s" % CASE_DEADLINE_S}
    path = out / ("case-%s.json" % label)
    if process.returncode != 0 or not path.is_file():
        tail = (out / ("case-%s.stderr.txt" % label)).read_text(encoding="utf-8", errors="replace")[-800:]
        return {"client": label, "error": "the case exited %s and wrote no record: %s" % (process.returncode, tail)}
    return json.loads(path.read_text(encoding="utf-8"))


def online() -> Tuple[bool, str]:
    """Whether the runner still reaches the internet (the probe's check, not the lab's): any answer of the HTTPS server counts, a failure to connect does not."""
    try:
        with urllib.request.urlopen(ONLINE_URL, timeout=30) as reply:
            return True, "HTTP %d" % reply.status
    except urllib.error.HTTPError as failure:
        return True, "HTTP %d" % failure.code
    except Exception as failure:      # noqa: BLE001  any other failure is "not online", with its words
        return False, "%s: %s" % (type(failure).__name__, failure)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the verdict

def judge(cases: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per (case, destination): what is expected, what was read, and ``ok`` (True, False, or None when nothing was read)."""
    rows: List[Dict[str, Any]] = []
    for label, record in cases.items():
        # "families" is the record's own (an empty list is a client with no direct road, not a missing one)
        families = record["families"] if "families" in record else list(lab.client(lab.DUAL_STACK if label == lab.LABEL_ON_WINDOWS else label).reach)
        for key in lab.DESTINATIONS:
            want = lab.expected(families, key)
            read = ((record.get("results") or {}).get(key) or {}).get("read", NOT_MEASURED)
            if read in (NOT_MEASURED, "unreadable"):
                ok: Optional[bool] = None
            else:
                ok = read == want or (want == lab.ERROR and read.startswith(lab.ERROR + ":"))
            rows.append({"case": label, "destination": key, "expected": want, "read": read, "ok": ok})
    return rows


def row(case: str, destination: str, expected: str, read: str, ok: Optional[bool]) -> Dict[str, Any]:
    return {"case": case, "destination": destination, "expected": expected, "read": read, "ok": ok}


def proxy_rows(case: Dict[str, Any], trap_log: Path, before: int, after: int) -> List[Dict[str, Any]]:
    """The two checks of the browser behind a proxy that was started without one: the trap saw a query, and nothing reached the server namespace (``before`` and ``after`` count its logs)."""
    measured = not case.get("error")
    queries = len(lab.trap_queries(lab.read_jsonl(trap_log))[0])
    return [row(lab.PROXY_CLIENT, "dns-trap", ">= 1 query", "%d queries" % queries, (queries >= 1) if measured else None),
            row(lab.PROXY_CLIENT, "requests-at-ds-srv", "0", str(after - before), (after == before) if measured else None)]


def resolver_row(case: Dict[str, Any]) -> Dict[str, Any]:
    """The names of the zone resolve from the client behind the router that drops UDP: its queries to port 53 of the lab's DNS are let through."""
    got = case.get("getaddrinfo") or {}
    resolved = bool(got) and all(item.get("families") for item in got.values())
    return row(case.get("client", "cli46u"), "dns-over-udp-53", "the three names resolve", "resolved" if resolved else "did not resolve: %s" % json.dumps(got, sort_keys=True)[:300],
               resolved if got else None)


def udp_rows(prefix_of: Any, port: int, log: Path) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The UDP check: a datagram from the home that filters UDP does not arrive at a UDP port of the lab, the same datagram from the other dual-stack home does. The listener reads in arrival
    order, so the arrival of the control (sent after) proves the first had its chance: its absence is a measurement."""
    problems: List[str] = []
    for label, token in (("cli46u", "u"), ("cli46", "c")):
        sent = lab.run(prefix_of(label) + [sys.executable, str(Path(__file__).resolve()), "udp-send", "--client", label, "--port", str(port), "--token", token], check=False)
        if sent.returncode != 0:
            problems.append("udp-send from %s: %s" % (label, (sent.stderr or sent.stdout).strip()[-300:]))

    def tokens() -> List[str]:
        return sorted(str(r.get("token")) for r in lab.read_jsonl(log))

    control = ["c-%d" % f for f in lab.client("cli46").reach]
    arrived = not problems and wait_until(lambda: all(t in tokens() for t in control), UDP_DEADLINE_S, lambda: time.sleep(0.1))
    got = tokens()
    leaked = [t for t in got if t.startswith("u-")]
    return [row("cli46", "udp-to-a-lab-port", "delivered", "delivered" if arrived else "not delivered (%s)" % got, True if arrived else None),
            row("cli46u", "udp-to-a-lab-port", "dropped", ("arrived: %s" % leaked) if leaked else "dropped", (not leaked) if arrived else None)], problems


def peer_rows(prefix_of: Any, server_port: int, proxy_port: int) -> List[Dict[str, Any]]:
    """The checks of the proxies of context A. ``prefix_of(namespace)`` is the command prefix that runs a command there; ``server_port`` is the port of the ``peer-listen`` server of the server
    namespace (it answers with the address it sees) and ``proxy_port`` that of the one in ``ds-pxa``. For each family: the home reaches the proxy's listener at its extended-LAN address and
    the listener sees the home's own address (no translation); the proxy's connection to the sites is seen at the proxy's exit; the home's own connection (the control) at the exit of the home;
    and the two exits differ."""
    home, proxy = lab.client(lab.DUAL_STACK), lab.router(lab.CONTEXT_PROXY)
    rows: List[Dict[str, Any]] = []

    def ask(namespace: str, host: str, port: int) -> str:
        done = lab.run(prefix_of(namespace) + [sys.executable, str(Path(__file__).resolve()), "peer-ask", "--host", host, "--port", str(port)], check=False, timeout=PEER_DEADLINE_S + 30)
        text = done.stdout.strip()
        return text if done.returncode == 0 and text else "%s: %s" % (NOT_MEASURED, (done.stderr or done.stdout).strip()[-200:])

    def same(read: str, want: Optional[str]) -> Optional[bool]:
        if read.startswith(NOT_MEASURED) or want is None:
            return None
        try:
            return ipaddress.ip_address(read) == ipaddress.ip_address(want)
        except ValueError:
            return False

    for family in (4, 6):
        site = lab.SITE4 if family == 4 else lab.SITE6
        exit_of_proxy = (proxy.wan4 if family == 4 else proxy.wan6)
        proxy_exit = exit_of_proxy.client if exit_of_proxy is not None else None
        home_leg, home_exit = (home.v4 if family == 4 else home.v6), home.exit_address(family)
        reached = ask(home.ns, lab.context_proxy_host(family), proxy_port)
        rows.append(row(lab.DUAL_STACK, "reaches-pxa-v%d" % family, home_leg.client if home_leg else "-", reached, same(reached, home_leg.client if home_leg else None)))
        from_proxy = ask(proxy.ns, site, server_port)
        rows.append(row(proxy.label, "exit-v%d" % family, proxy_exit or "-", from_proxy, same(from_proxy, proxy_exit)))
        from_home = ask(home.ns, site, server_port)
        rows.append(row(lab.DUAL_STACK, "exit-v%d" % family, home_exit or "-", from_home, same(from_home, home_exit)))
        measured = not (from_proxy.startswith(NOT_MEASURED) or from_home.startswith(NOT_MEASURED))
        differ = measured and same(from_proxy, from_home) is False
        rows.append(row(proxy.label, "exit-v%d-differs-from-the-home" % family, "different", "different" if differ else ("same" if measured else NOT_MEASURED), differ if measured else None))
    return rows


def exit_code(rows: Sequence[Dict[str, Any]], failures: Sequence[str]) -> int:
    if any(row["ok"] is False for row in rows):
        return EXIT_DIFFERS
    if failures or any(row["ok"] is None for row in rows):
        return EXIT_UNMEASURED
    return EXIT_PASS


def render(rows: Sequence[Dict[str, Any]], diagnosis: Dict[str, Any], failures: Sequence[str], code: int) -> str:
    text = ["## Dual-stack probe: retail Firefox 159 in the lab", "",
            "Verdict: **%s** (exit %d)" % ({0: "as expected", 1: "a case differs", 2: "could not measure"}[code], code), ""]
    for failure in failures:
        text.append("- NOT MEASURED: %s" % failure)
    text += ["", "| case | destination | expected | read | |", "|---|---|---|---|---|"]
    for row in rows:
        text.append("| %s | %s | %s | %s | %s |" % (row["case"], row["destination"], row["expected"], row["read"], {True: "ok", False: "DIFFERS", None: "NOT MEASURED"}[row["ok"]]))
    text += ["", "<details><summary>Diagnosis (reported, not judged)</summary>", "", "```json", json.dumps(diagnosis, indent=2, sort_keys=True)[:60000], "```", "</details>", ""]
    return "\n".join(text)


def tally_records(records: Sequence[Dict[str, Any]], fields: Sequence[str]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for record in records:
        key = " ".join("%s=%s" % (f, record.get(f)) for f in fields)
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


# ---------------------------------------------------------------------------------------------------------------------------------------------- the run

def start_servers(prefix: Sequence[str], namespace: str, out: Path) -> List[lab.ServerProcess]:
    servers = [lab.ServerProcess("dns", list(prefix) + lab.dns_argv(namespace, out / "dns-log.jsonl"), out),
               lab.ServerProcess("echo", list(prefix) + lab.echo_argv(out / "echo-log.jsonl", out / ECHO_PORTS), out)]
    started: List[lab.ServerProcess] = []
    try:
        for server in servers:
            server.start()
            started.append(server)
    except BaseException:
        for server in started:
            server.stop()
        raise
    return servers


def build_and_measure(out: Path, diagnosis: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Builds the lab of this system, runs the cases, and always tears the lab down. Raises ``LabError`` when the lab could not be built or a server did not start."""
    cases: Dict[str, Dict[str, Any]] = {}
    servers: List[lab.ServerProcess] = []
    if sys.platform.startswith("linux"):
        linux = lab.LinuxLab()
        try:
            linux.build()
            diagnosis["linux"] = linux.describe()
            servers = start_servers(linux.exec_prefix(lab.server_ns()), lab.server_ns(), out)
            proxies = lab.router("px")
            extra: List[lab.ServerProcess] = [
                lab.ServerProcess("trap", linux.exec_prefix(proxies.ns) + lab.trap_argv(proxies.ns, out / "trap-log.jsonl"), out),
                lab.ServerProcess("udp", linux.exec_prefix(lab.server_ns()) + [sys.executable, str(Path(__file__).resolve()), "udp-listen", "--log", str(out / "udp-log.jsonl"),
                                                                              "--ports-file", str(out / UDP_PORTS)], out)]
            context = lab.router(lab.CONTEXT_PROXY)
            for ns, name in ((lab.server_ns(), "peer-srv"), (context.ns, "peer-pxa")):
                extra.append(lab.ServerProcess(name, linux.exec_prefix(ns) + [sys.executable, str(Path(__file__).resolve()), "peer-listen", "--ports-file", str(out / (name + "-" + PEER_PORTS))], out))
            for server in extra:
                servers.append(server)
                server.start()
            port = lab.read_echo_port(out / ECHO_PORTS)
            rows: List[Dict[str, Any]] = []
            for c in lab.CLIENTS:
                before = len(lab.read_jsonl(out / "dns-log.jsonl")) + len(lab.read_jsonl(out / "echo-log.jsonl"))
                cases[c.label] = run_case(c.label, linux.exec_prefix(c.ns), out, port)
                after = len(lab.read_jsonl(out / "dns-log.jsonl")) + len(lab.read_jsonl(out / "echo-log.jsonl"))
                if c.label == lab.PROXY_CLIENT:
                    rows += proxy_rows(cases[c.label], out / "trap-log.jsonl", before, after)
                if c.label == "cli46u":
                    rows.append(resolver_row(cases[c.label]))
            udp, problems = udp_rows(lambda label: linux.exec_prefix(lab.client(label).ns), lab.read_echo_port(out / UDP_PORTS), out / "udp-log.jsonl")
            rows += udp
            rows += peer_rows(lambda ns: linux.exec_prefix(ns), lab.read_echo_port(out / ("peer-srv-" + PEER_PORTS)), lab.read_echo_port(out / ("peer-pxa-" + PEER_PORTS)))
            diagnosis["extra_rows"] = rows
            diagnosis["udp_problems"] = problems
        finally:
            for server in servers:
                server.stop()
            linux.teardown()
    else:
        windows = lab.WindowsLab(online)
        try:
            windows.build()
            servers = start_servers([], lab.LABEL_ON_WINDOWS, out)
            windows.check_online("the servers were started")
            diagnosis["windows"] = windows.diagnose(list(lab.NAMES.values()))
            cases[lab.LABEL_ON_WINDOWS] = run_case(lab.LABEL_ON_WINDOWS, [], out, lab.read_echo_port(out / ECHO_PORTS))
        finally:
            for server in servers:
                server.stop()
            lab.WindowsLab.teardown(windows.nrpt_rule)
            try:
                windows.check_online("the lab was torn down")
            except lab.LabError as failure:
                diagnosis.setdefault("windows_teardown", str(failure))
            diagnosis["windows_connectivity"] = windows.checks
    return cases


def run_probe(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    diagnosis: Dict[str, Any] = {"platform": sys.platform}
    failures: List[str] = []
    cases: Dict[str, Dict[str, Any]] = {}
    path = os.environ.get(ENV_VARIABLE, "")
    if not path or not Path(path).is_file():
        failures.append("the retail Firefox 159 is missing: %s names %r" % (ENV_VARIABLE, path))
    else:
        try:
            cases = build_and_measure(out, diagnosis)
        except lab.LabError as failure:
            failures.append("the lab: %s" % failure)
    for label, record in cases.items():
        if record.get("error"):
            failures.append("case %s: %s" % (label, record["error"]))
    diagnosis["cases"] = {label: {k: v for k, v in record.items() if k != "results"} for label, record in cases.items()}
    diagnosis["results"] = {label: record.get("results") for label, record in cases.items()}
    diagnosis["dns_queries"] = tally_records(lab.read_jsonl(out / "dns-log.jsonl"), ("client", "name", "type", "family"))
    diagnosis["echo_requests"] = tally_records(lab.read_jsonl(out / "echo-log.jsonl"), ("family", "path"))
    rows = (judge(cases) + diagnosis.pop("extra_rows", [])) if cases else []
    failures += ["the UDP check: %s" % problem for problem in diagnosis.get("udp_problems", [])]
    code = exit_code(rows, failures)
    if not cases and code == EXIT_PASS:
        code = EXIT_UNMEASURED
    summary = render(rows, diagnosis, failures, code)
    lab.write_json(out / "dualstack-probe.json", {"exit": code, "rows": rows, "failures": failures, "diagnosis": diagnosis})
    (out / "summary.md").write_text(summary, encoding="utf-8")
    print(summary)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(summary + "\n")
    return code


# ---------------------------------------------------------------------------------------------------------------------------------------------- the rest

def cleanup(prefix: Optional[str] = None, everything: bool = False) -> int:
    """The lab torn down whatever state a failed run left. On Linux: the namespaces of the lab of ``prefix`` (``DUALSTACK_NS_PREFIX``, ``ds`` when it is not set) and the processes in them, and
    nothing of another lab on the machine; with ``everything``, the processes of the lab by their command lines first, then the namespaces of every prefix. On Windows (one lab per machine): the
    processes of the lab, the rule and the adapter."""
    if sys.platform.startswith("linux") and not everything:
        lab.LinuxLab.teardown(prefix)
        return EXIT_PASS
    import psutil

    me = os.getpid()
    for process in psutil.process_iter(["pid", "cmdline"]):
        if process.info["pid"] != me and any(marker in " ".join(process.info["cmdline"] or []) for marker in LEFTOVER_MARKERS):
            lab.kill_tree(process.info["pid"])
    if sys.platform.startswith("linux"):
        lab.LinuxLab.teardown(everything=True)
    else:
        lab.WindowsLab.teardown()
    return EXIT_PASS


def udp_listen(log: Path, ports_file: Path) -> int:
    """A UDP listener on the IPv6 wildcard with IPV6_V6ONLY off (it reads datagrams to every address of the namespace, of both families): the port is the system's, written to ``ports_file``
    before ``READY``; every datagram is a record (its payload as the token, and the family it came over; never the address)."""
    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind((lab.ANY6, 0))
    port = sock.getsockname()[1]
    ports_file.parent.mkdir(parents=True, exist_ok=True)
    ports_file.write_text(json.dumps({"port": port}) + os.linesep, encoding="utf-8")
    record = lab.JsonLog(log)
    print(lab.READY_LINE, flush=True)
    while True:
        payload, peer = sock.recvfrom(2048)
        mapped = peer[0].split("%", 1)[0].lower().startswith("::ffff:")
        record({"token": payload.decode("ascii", "replace"), "family": 4 if mapped or ":" not in peer[0] else 6})


def udp_send(label: str, port: int, token: str) -> int:
    """One datagram to the sites per family the client has: its payload is ``<token>-<family>``."""
    for family in lab.client(label).families:
        sock = socket.socket(socket.AF_INET if family == 4 else socket.AF_INET6, socket.SOCK_DGRAM)
        with sock:
            sock.sendto(("%s-%d" % (token, family)).encode("ascii"), (lab.SITE4 if family == 4 else lab.SITE6, port))
    return EXIT_PASS


def peer_listen(ports_file: Path) -> int:
    """A TCP server on the IPv6 wildcard (IPV6_V6ONLY off: every address of the namespace, of both families) that answers each connection with the address it sees the client at (an IPv4-mapped
    address as the IPv4 one), then closes. The port is the system's, written to ``ports_file`` before ``READY``."""
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind((lab.ANY6, 0))
    sock.listen(16)
    ports_file.parent.mkdir(parents=True, exist_ok=True)
    ports_file.write_text(json.dumps({"port": sock.getsockname()[1]}) + os.linesep, encoding="utf-8")
    print(lab.READY_LINE, flush=True)
    while True:
        connection, peer = sock.accept()
        with connection:
            text = peer[0].split("%", 1)[0]
            connection.sendall(((text[len("::ffff:"):] if text.lower().startswith("::ffff:") else text) + os.linesep).encode("ascii"))


def peer_ask(host: str, port: int) -> int:
    """Connects to a ``peer-listen`` server and prints the address it saw (a failure to connect is the exit code 1 with its words on stderr)."""
    try:
        with socket.create_connection((host, port), timeout=PEER_DEADLINE_S) as connection:
            data = b""
            while True:
                chunk = connection.recv(256)
                if not chunk:
                    break
                data += chunk
    except OSError as failure:
        print("%s: %s" % (type(failure).__name__, failure), file=sys.stderr)
        return EXIT_DIFFERS
    print(data.decode("ascii", "replace").strip())
    return EXIT_PASS


def retail_env(work: Path) -> int:
    info = json.loads((work / "build.json").read_text(encoding="utf-8"))
    print("%s=%s" % (ENV_VARIABLE, work / info["binary"]))
    return EXIT_PASS


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--out", type=Path, default=DEFAULT_OUT)
    clean = sub.add_parser("cleanup")
    clean.add_argument("--prefix", default=None, help="the prefix of the lab to remove (default: DUALSTACK_NS_PREFIX, then ds)")
    clean.add_argument("--all", action="store_true", help="every lab of the machine, whatever its prefix, and the leftover processes of the lab by their command lines")
    env = sub.add_parser("retail-env")
    env.add_argument("--work", type=Path, required=True)
    case = sub.add_parser("retail-case")
    case.add_argument("--client", required=True)
    case.add_argument("--out", type=Path, required=True)
    case.add_argument("--port", type=int, required=True, help="the port the echo server published")
    listen = sub.add_parser("udp-listen")
    listen.add_argument("--log", type=Path, required=True)
    listen.add_argument("--ports-file", type=Path, required=True)
    send = sub.add_parser("udp-send")
    send.add_argument("--client", required=True)
    send.add_argument("--port", type=int, required=True)
    send.add_argument("--token", required=True)
    peer = sub.add_parser("peer-listen")
    peer.add_argument("--ports-file", type=Path, required=True)
    ask = sub.add_parser("peer-ask")
    ask.add_argument("--host", required=True)
    ask.add_argument("--port", type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == "peer-listen":
        return peer_listen(args.ports_file)
    if args.command == "peer-ask":
        return peer_ask(args.host, args.port)
    if args.command == "udp-listen":
        return udp_listen(args.log, args.ports_file)
    if args.command == "udp-send":
        return udp_send(args.client, args.port, args.token)
    if args.command == "run":
        return run_probe(args.out)
    if args.command == "cleanup":
        return cleanup(args.prefix, args.all)
    if args.command == "retail-env":
        return retail_env(args.work)
    retail_case(args.client, args.out, args.port)
    return EXIT_PASS


if __name__ == "__main__":
    raise SystemExit(main())
