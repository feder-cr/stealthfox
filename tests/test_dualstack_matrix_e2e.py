"""E2E: our browser reads, in the same dual-stack lab, what retail Firefox 159 reads (the verdict is "the same outcome as retail"), or the difference is declared.

The lab is ``_dualstack_lab`` (Linux: network namespaces, root; Windows: one loopback adapter, administrator); its servers are ``_dualstack_dns``, ``_dualstack_services`` (sites over h2 and h3, DoH, STUN, the
echoes the core asks where it leaves from), ``_dualstack_echo`` (plain HTTP), the fake proxies ``_dualstack_proxies`` and the resolver trap ``_dualstack_trap``. ``_dualstack_matrix`` holds the cases and the
verdict, ``_dualstack_cells`` is the executor of one cell. This file builds the lab, runs the references (retail) first and ours after, one browser at a time on the machine, hands the records to the verdict and
writes a report (JSON and Markdown, one pair for each part) in the folder ``DUALSTACK_REPORT_DIR`` names.

* ``DUALSTACK_PART`` (``i/n``): the cells of part ``i`` of ``n`` (``matrix.plan_parts``: a fixed division that keeps together the cells that ask the same retail references; ``python tests/_dualstack_matrix.py plan
  --parts N --platform linux|windows`` prints it); each part runs the references its own cells need, and one part of the division also runs the diagnoses.
* ``INVPW_BINARY_PATH`` is the engine under test and ``INVPW_RETAIL_FIREFOX`` the retail 159; either one missing is red, never a skip.
* The v6 the core declares is read from the environment of the browser's own process (``STEALTHFOX_WEBRTC_NETWORK``) while the cell runs: what the core wrote, never a comment.
* The known differences are ``tests/gates/dualstack_known_differences.json``: a difference nobody declares is red, and a declared one that is no longer seen is red.
* Each known difference is measured against retail in the same run: stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared.

Windows runs the cells it can (the dual-stack adapter with the services' ``--declared-exits``) and says, with ``lab.WINDOWS_WHY_OS``, why each other one is not there; the report holds that perimeter.
"""
from __future__ import annotations

import contextlib
import gzip
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import psutil
import pytest

import _dualstack_cells as cells
import _dualstack_lab as lab
import _dualstack_matrix as matrix
import _dualstack_mozlog as mozlog
import _dualstack_services as services
import _lab_egress
import _retail_reference as retail
from _waits import wait_until

pytestmark = pytest.mark.e2e

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CELLS_SCRIPT = HERE / "_dualstack_cells.py"
MATRIX_SCRIPT = HERE / "_dualstack_matrix.py"
PROXIES_SCRIPT = HERE / "_dualstack_proxies.py"
SERVICES_SCRIPT = HERE / "_dualstack_services.py"
BINARY_VARIABLE = "INVPW_BINARY_PATH"
#: The end of a hang of one cell (a deadline, never an expectation: a healthy cell ends far before it) and the step of the look at the browser's environment.
CASE_DEADLINE_S = 1500.0
WATCH_STEP_S = 0.05
LINUX, WINDOWS = "linux", "windows"


# ---------------------------------------------------------------------------------------------------------------------------------------------- the lab

@dataclass
class World:
    """The lab as built: where each run goes (a prefix of the command), what the servers published, and where their records are."""
    platform: str
    work: Path
    ports: matrix.Ports
    ca_bundle: Path
    geoip: Path
    prefix: Callable[[str], List[str]]
    services_log: Path
    proxy_logs: List[Path]
    trap_log: Optional[Path]
    description: Dict[str, Any]
    #: The record of the lab's DNS: every question of every client, the core's own before the launch of a browser included (a run begins at its mark).
    dns_log: Optional[Path] = None
    #: The compressed Firefox logs of the runs of ``mozlog.SELECTED_RUNS`` that ran, by run (an empty list: the run left no file). Diagnosis only.
    mozlogs: Dict[str, List[Path]] = field(default_factory=dict)
    #: For a log, the number of its first records that are the lab's own diagnosis (the questions of ``WindowsLab.dns_proof``), not of any run: no run reads them, whatever its mark is.
    diagnostic: Dict[Path, int] = field(default_factory=dict)

    def marks(self) -> Dict[Path, int]:
        return {path: max(len(lab.read_jsonl(path)), self.diagnostic.get(path, 0)) for path in [self.services_log] + self.proxy_logs + ([self.dns_log] if self.dns_log is not None else [])}

    def since(self, marks: Dict[Path, int], path: Path) -> List[Dict[str, Any]]:
        return lab.read_jsonl(path)[max(marks.get(path, 0), self.diagnostic.get(path, 0)):]


def _start(stack: contextlib.ExitStack, name: str, prefix: Sequence[str], argv: Sequence[str], folder: Path) -> lab.ServerProcess:
    server = lab.ServerProcess(name, list(prefix) + list(argv), folder)
    stack.callback(server.stop)
    server.start()
    return server


def _read_ports(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _proxy_places(platform: str) -> List[Tuple[str, str, List[str], str]]:
    """``(name of the process, namespace or "", the proxies' ``where`` values, the address it listens on)`` for each process of proxies: one per namespace on Linux, one in all on Windows."""
    if platform == WINDOWS:
        return [("proxies", "", [matrix.WHERE_PX, matrix.WHERE_CTX], lab.SITE4)]
    return [("proxies-px", lab.router("px").ns, [matrix.WHERE_PX], lab.PROXY_LAN4),
            ("proxies-pxa", lab.router(lab.CONTEXT_PROXY).ns, [matrix.WHERE_CTX], lab.context_proxy_host(4))]


def _trust_of_the_lab(work: Path, *bundles: Path) -> Path:
    """The file every client of the lab is given to trust it (``REQUESTS_CA_BUNDLE`` of the core, the root imported into the retail profile): the authorities of the lab, the one of the sites and the one of the
    HTTPS proxies, both made by ``LabAuthority`` and nothing else. The certificate of an HTTPS proxy is then verified like every other one, by the core that measures the exit through it and by the browser."""
    joined = work / "lab-trust.pem"
    joined.write_bytes(b"".join(path.read_bytes().rstrip(b"\n") + b"\n" for path in bundles))
    return joined


def prove_the_dns(windows: Any, dns_log: Path, description: Dict[str, Any], say: Callable[[str], None]) -> Dict[Path, int]:
    """The proof of the Windows DNS (``WindowsLab.dns_proof``: the rule, A and AAAA of dual.test, the cache cleared again), made once the lab's DNS answers and before any run: the text is printed with ``say`` and
    kept in ``description``; what comes back is the number of records of the lab's DNS log that the proof made (``World.diagnostic``), which no run reads. Never raises: it is a reading, not a judgement."""
    try:
        proof = windows.dns_proof()
    except Exception as failure:      # noqa: BLE001
        proof = "the proof could not be made: %s: %s" % (type(failure).__name__, failure)
    description["dns_proof"] = proof
    try:
        say("[dns proof] Windows, with the rule in and the DNS of the lab answering:\n" + proof)
    except Exception as failure:      # noqa: BLE001
        description["dns_proof_print_error"] = "%s: %s" % (type(failure).__name__, failure)
    return {dns_log: len(lab.read_jsonl(dns_log))}


def build_world(stack: contextlib.ExitStack, work: Path, say: Callable[[str], None] = lambda text: None) -> World:
    """Builds the lab of this system and starts everything in it; ``stack`` closes it all, the lab last. Raises ``lab.LabError`` (or the error of a server) when something cannot be made. ``say`` prints a line
    of the diagnosis where the job's log shows it (on Windows, what the system answers for ``dual.test`` once the rule and the lab's DNS are up)."""
    platform = LINUX if sys.platform.startswith("linux") else WINDOWS
    work.mkdir(parents=True, exist_ok=True)
    description: Dict[str, Any] = {"platform": sys.platform}
    if platform == LINUX:
        linux = lab.LinuxLab()
        stack.callback(linux.teardown)
        linux.build()
        description["linux"] = linux.describe()
        server_prefix, server_ns = linux.exec_prefix(lab.server_ns()), lab.server_ns()
        prefix_of: Callable[[str], List[str]] = lambda label: linux.exec_prefix(lab.client(label).ns)      # noqa: E731
        extra_services: List[str] = []
    else:
        windows = lab.WindowsLab()
        stack.callback(lambda: lab.WindowsLab.teardown(windows.nrpt_rule))
        windows.build()
        description["windows"] = windows.state()
        server_prefix, server_ns = [], lab.LABEL_ON_WINDOWS
        prefix_of = lambda label: []      # noqa: E731
        home = lab.client(lab.DUAL_STACK)
        extra_services = ["--declared-exits", home.seen[0], home.seen[-1]]
    zone = work / "zone.json"
    lab.run([sys.executable, str(SERVICES_SCRIPT), "zone", "--out", str(zone)])
    dns_log = work / "dns-log.jsonl"
    _start(stack, "dns", server_prefix, lab.dns_argv(server_ns, dns_log) + ["--zone", str(zone)], work)
    diagnostic = prove_the_dns(windows, dns_log, description["windows"], say) if platform == WINDOWS else {}
    out, ports_file = work / "services", work / "services-ports.json"
    _start(stack, "services", server_prefix, [sys.executable, str(SERVICES_SCRIPT), "serve", "--out", str(out), "--ports-file", str(ports_file), "--namespace", server_ns] + extra_services, work)
    _start(stack, "echo", server_prefix, lab.echo_argv(work / "echo-log.jsonl", work / "echo-port.json"), work)
    published = _read_ports(ports_file)
    trap_log: Optional[Path] = None
    if platform == LINUX:
        trap_log = work / "trap-log.jsonl"
        _start(stack, "trap", linux.exec_prefix(lab.router("px").ns), lab.trap_argv(lab.router("px").ns, trap_log), work)
    allow = work / "allow.json"
    allow.write_text(json.dumps(matrix.allowed_networks()), encoding="utf-8")
    authority = services.LabAuthority(work / "proxy-authority")
    proxy_ports: Dict[str, Tuple[str, int]] = {}
    proxy_logs: List[Path] = []
    configs_of: Dict[str, List[Dict[str, Any]]] = {}
    for name, namespace, wheres, host in _proxy_places(platform):
        certificate = authority.issue(name, [], [host])
        configs_of[name] = [item for where in wheres for item in matrix.proxy_configs(where, host, (str(certificate[0]), str(certificate[1])))]
    for name, namespace, _wheres, _host in _proxy_places(platform):
        config, log, listed = work / (name + "-config.json"), work / (name + "-log.jsonl"), work / (name + "-ports.json")
        config.write_text(json.dumps(configs_of[name]), encoding="utf-8")
        prefix = linux.exec_prefix(namespace) if platform == LINUX else []
        argv = [sys.executable, str(PROXIES_SCRIPT), "serve", "--config", str(config), "--dns", lab.DNS4, "--dns-port", str(lab.DNS_PORT), "--log", str(log), "--allow", str(allow),
                "--ports-file", str(listed)]
        _start(stack, name, prefix, argv, work)
        proxy_logs.append(log)
        proxy_ports.update({key: (item["host"], int(item["port"])) for key, item in _read_ports(listed)["ports"].items()})
    geoip = work / "geoip-aio-all.mmdb"
    geoip.write_bytes(_lab_egress.lab_database_bytes())
    ports = matrix.Ports(site=int(published["site"]), hint=int(published["hint"]), stun=int(published["stun"]), echo=lab.read_echo_port(work / "echo-port.json"), proxies=proxy_ports)
    return World(platform, work, ports, _trust_of_the_lab(work, out / services.CA_BUNDLE_NAME, authority.bundle), geoip, prefix_of, out / services.LOG_NAME, proxy_logs, trap_log, description, dns_log, diagnostic=diagnostic)


# ---------------------------------------------------------------------------------------------------------------------------------------------- one run

def declared_in_tree(pid: int) -> Optional[str]:
    """The value of ``STEALTHFOX_WEBRTC_NETWORK`` in the environment of the process ``pid`` or of one below it (the browser the core launched), None when none carries it (yet)."""
    try:
        root = psutil.Process(pid)
        family = [root] + root.children(recursive=True)
    except psutil.Error:
        return None
    for process in family:
        try:
            value = process.environ().get(cells.core_environment.WEBRTC_NETWORK)
        except (psutil.Error, OSError, NotImplementedError):
            continue
        if value:
            return value
    return None


class DeclarationWatch:
    """A thread that looks, with a deadline and until it sees it, at the environment of the browser started below ``pid``: what the core declared to the engine."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.value: Optional[str] = None
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, name="declaration-watch", daemon=True)

    def _seen(self) -> bool:
        if self._stopped.is_set():
            return True
        self.value = declared_in_tree(self.pid)
        return self.value is not None

    def _run(self) -> None:
        wait_until(self._seen, CASE_DEADLINE_S, lambda: time.sleep(WATCH_STEP_S))

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> Optional[str]:
        self._stopped.set()
        self._thread.join(30)
        return self.value


def _failed_record(side: str, name: str, why: str) -> Dict[str, Any]:
    record = cells.new_record(side, name)
    record["launch"] = {"ok": False, "error": {"class": "CellDidNotRun", "message": why}}
    record["errors"].append(why)
    return record


def _command(executor: str, side: str, case: Path, out: Path, world: World) -> List[str]:
    if executor == matrix.EXECUTOR_CELLS:
        return [sys.executable, str(CELLS_SCRIPT), "run", "--side", side, "--case", str(case), "--out", str(out)]
    if executor == matrix.EXECUTOR_PLAIN:
        return [sys.executable, str(MATRIX_SCRIPT), matrix.EXECUTOR_PLAIN, "--side", side, "--echo-port", str(world.ports.echo), "--case", str(case), "--out", str(out)]
    if executor == matrix.EXECUTOR_PRECONNECT:
        return [sys.executable, str(MATRIX_SCRIPT), matrix.EXECUTOR_PRECONNECT, "--side", side, "--site-log", str(world.services_log), "--case", str(case), "--out", str(out)]
    return [sys.executable, str(MATRIX_SCRIPT), matrix.EXECUTOR_CONTEXT, "--case", str(case), "--out", str(out)]


def execute(world: World, run_id: str, executor: str, side: str, case: Dict[str, Any], net: str, roads: Sequence[matrix.Road], watch: bool) -> matrix.RunData:
    """One run, in the network ``net``: the executor as a child process (closed with its tree at the deadline), its record, the declaration its browser carried, and the slices of the servers' records
    written during it. Never raises: a run that produced nothing is a record that says so."""
    folder = world.work / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    case_file, out_file, stderr_file = folder / (run_id + ".case.json"), folder / (run_id + ".out.json"), folder / (run_id + ".stderr.txt")
    case_file.write_text(json.dumps(case, indent=2, sort_keys=True), encoding="utf-8")
    out_file.unlink(missing_ok=True)
    marks = world.marks()
    env = {k: v for k, v in os.environ.items() if k != cells.core_environment.WEBRTC_NETWORK}
    log_folder = world.work / "mozlog"
    if mozlog.selected(run_id):
        log_folder.mkdir(parents=True, exist_ok=True)
        env.update(mozlog.environment(run_id, log_folder))
    argv = world.prefix(net) + _command(executor, side, case_file, out_file, world)
    value: Optional[str] = None
    why = ""
    with open(stderr_file, "w", encoding="utf-8") as stderr:
        process = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=stderr, text=True)
        watcher = DeclarationWatch(process.pid) if watch else None
        if watcher is not None:
            watcher.start()
        try:
            process.communicate(timeout=CASE_DEADLINE_S)
        except subprocess.TimeoutExpired:
            lab.kill_tree(process.pid)
            process.communicate()
            why = "the run %s did not end in %.0f s" % (run_id, CASE_DEADLINE_S)
        finally:
            if watcher is not None:
                value = watcher.stop()
    if mozlog.selected(run_id):
        world.mozlogs[run_id] = mozlog.compress(run_id, log_folder)
    if out_file.is_file():
        record = json.loads(out_file.read_text(encoding="utf-8"))
    else:
        tail = stderr_file.read_text(encoding="utf-8", errors="replace")[-600:]
        record = _failed_record(side, run_id, why or "the run %s exited %s and wrote no record: %s" % (run_id, process.returncode, tail))
    names = {r.name for r in roads}
    site = world.since(marks, world.services_log)
    proxy_records: List[Dict[str, Any]] = []
    for path in world.proxy_logs:
        proxy_records += [r for r in world.since(marks, path) if r.get("proxy") in names]
    return matrix.RunData(record=record, declared=value, site_log=[r for r in site if r.get("service") in ("site", "hint")], echo_log=[r for r in site if r.get("service") == "echo"],
                          doh_log=[r for r in site if r.get("service") == "doh"], stun_log=[r for r in site if r.get("service") == "stun"], dns_log=world.since(marks, world.dns_log) if world.dns_log is not None else [],
                          proxy_log=proxy_records, extra=dict(record.get("extra") or {}))


def _run_name(text: str) -> str:
    return "".join(c if c.isalnum() or c in "-." else "_" for c in text)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the matrix

@dataclass
class Measured:
    selected: List[matrix.Cell]
    perimeters: Dict[str, matrix.Perimeter]
    references: Dict[str, matrix.RunData]
    reference_list: List[matrix.Reference]
    ours: Dict[str, matrix.RunData]
    world: World
    #: D<n>: for each proxy diagnosis, the run of ours and the run of retail (reported, never judged).
    diagnoses: Dict[str, Tuple[matrix.RunData, matrix.RunData]]


def _net(world: World, label: str) -> str:
    return lab.LABEL_ON_WINDOWS if world.platform == WINDOWS else label


def run_matrix(world: World, part: Tuple[int, int]) -> Measured:
    """The references first (retail, one at a time), then each cell of the part (ours, one at a time): the order the lab is shared in. The part is the one ``matrix.plan_parts`` gives this system: its cells,
    the references they need (once each) and, in one part only, the diagnoses."""
    perimeters = {cell.id: matrix.perimeter(cell, world.platform) for cell in matrix.cells_catalogue()}
    plan = matrix.part_plan(matrix.cells_catalogue(), part, world.platform)
    selected = list(plan.cells)
    wanted: List[matrix.Reference] = list(plan.references) + (list(matrix.DIAGNOSTICS) if plan.diagnostics else [])
    references: Dict[str, matrix.RunData] = {}
    for ref in wanted:
        executor = ref.executor
        roads = [ref.road] if ref.road is not None else []
        references[ref.id] = execute(world, _run_name("retail-" + ref.id), executor, "retail", matrix.build_reference_case(ref, world.ports, str(world.ca_bundle), str(world.services_log)), _net(world, ref.net), roads, watch=False)
    ours: Dict[str, matrix.RunData] = {}
    for cell in selected:
        roads = ([cell.road] if cell.road is not None else []) + [c.road for c in cell.contexts]
        case = matrix.build_case(cell, world.ports, str(world.ca_bundle), str(world.geoip), str(world.services_log))
        ours[cell.id] = execute(world, _run_name("ours-" + cell.id), cell.executor, cell.side, case, _net(world, cell.net), roads, watch=True)
    diagnoses: Dict[str, Tuple[matrix.RunData, matrix.RunData]] = {}
    for diagnosis in matrix.PROXY_DIAGNOSES if plan.diagnostics else ():      # made once, by the part of the division that has them
        theirs = execute(world, _run_name("retail-" + diagnosis.id), matrix.EXECUTOR_CELLS, "retail", matrix.build_reference_case(diagnosis.reference, world.ports, str(world.ca_bundle)),
                         _net(world, diagnosis.net), [diagnosis.road], watch=False)
        mine = execute(world, _run_name("ours-" + diagnosis.id), matrix.EXECUTOR_CELLS, "ours", matrix.build_case(diagnosis.cell, world.ports, str(world.ca_bundle), str(world.geoip)),
                       _net(world, diagnosis.net), [diagnosis.road], watch=False)
        diagnoses[diagnosis.id] = (mine, theirs)
    return Measured(selected, perimeters, references, wanted, ours, world, diagnoses)


def _report_folder() -> Path:
    given = os.environ.get(matrix.REPORT_VARIABLE)
    return Path(given) if given else ROOT / "result" / "dualstack-matrix"


def _label(part: Tuple[int, int]) -> str:
    return "%dof%d" % part


@dataclass
class Outcome:
    measured: Measured
    controls: List[str]
    verdict: matrix.Verdict
    file_problems: List[str]
    results: List[matrix.CellResult]

    @property
    def red(self) -> List[str]:
        return self.controls + self.file_problems + self.verdict.red


def judge_all(measured: Measured) -> Outcome:
    world = measured.world
    zone_of = matrix.zone_reader(world.geoip)
    results = [matrix.judge_cell(cell, measured.ours[cell.id], measured.references, world.ports, zone_of, measured.perimeters[cell.id].skip_slots) for cell in measured.selected]
    judged = [d for d in matrix.PROXY_DIAGNOSES if d.id in measured.diagnoses]      # the part that has the diagnoses judges ours there; retail's run is only reported
    results += [matrix.judge_diagnosis(d, measured.diagnoses[d.id][0], world.ports) for d in judged]
    controls = matrix.control_problems(measured.references, measured.reference_list)
    raw = matrix.read_known()
    status, main = matrix.main_known()
    file_problems = matrix.known_problems(raw, matrix.judged_ids(), main, status)
    verdict = matrix.judge(results, raw.get("differences", []) if isinstance(raw, dict) else [], measured.perimeters,
                           [c.id for c in measured.selected] + [d.id for d in judged], system=world.platform)
    return Outcome(measured, controls, verdict, file_problems, results)


def _file_name(text: str) -> str:
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in text)


def write_records(measured: Measured, folder: Path) -> None:
    """The whole record of the executor for each cell (``ours-<cell>.json``) and each reference (``ref-<reference>.json``), as the executor wrote it: the artifact of the run keeps what the report summarises."""
    folder.mkdir(parents=True, exist_ok=True)
    runs = [("ours-" + cell_id, data) for cell_id, data in measured.ours.items()] + [("ref-" + ref_id, data) for ref_id, data in measured.references.items()]
    for name, (mine, theirs) in measured.diagnoses.items():
        runs += [("ours-" + name, mine), ("ref-" + name, theirs)]
    for name, data in runs:
        (folder / (_file_name(name) + ".json")).write_text(json.dumps(data.record, indent=2, sort_keys=True, default=list) + "\n", encoding="utf-8")


def write_diagnostic_logs(world: World, folder: Path, stem: str) -> Dict[str, Any]:
    """The Firefox logs of the selected runs (``mozlog``), the raw log of the DNS trap and the record of each process of the fake proxies (``proxy_logs``: one JSON line per request, with its ``target_kind``,
    ``target``, ``family`` and ``outcome``, so who resolved a name is read there), copied to ``<stem>.mozlog/`` of the report folder (so into the artifact of the part); what the report says of them: the
    modules, the runs selected, and for each run that ran its files (or ``no file``), where the trap's and each proxy's log is. Diagnosis only: a run with no file does not turn anything red."""
    target = folder / (stem + ".mozlog")
    target.mkdir(parents=True, exist_ok=True)
    ran: Dict[str, Any] = {}
    for run, paths in sorted(world.mozlogs.items()):
        for path in paths:
            shutil.copyfile(path, target / path.name)
        ran[run] = [stem + ".mozlog/" + path.name for path in paths] or mozlog.NO_FILE
    trap: Any = mozlog.NO_FILE
    if world.trap_log is not None and world.trap_log.is_file():
        name = "dns-trap-log.jsonl.gz"
        with open(world.trap_log, "rb") as source, gzip.open(target / name, "wb") as sink:
            shutil.copyfileobj(source, sink)
        trap = stem + ".mozlog/" + name
    proxy_logs: Dict[str, Any] = {}
    for path in world.proxy_logs:
        key = path.name[:-len("-log.jsonl")] if path.name.endswith("-log.jsonl") else path.name
        proxy_logs[key] = mozlog.NO_FILE
        if path.is_file():
            name = path.name + ".gz"
            with open(path, "rb") as source, gzip.open(target / name, "wb") as sink:
                shutil.copyfileobj(source, sink)
            proxy_logs[key] = stem + ".mozlog/" + name
    return {"modules": mozlog.MOZ_LOG, "selected": sorted(mozlog.SELECTED_RUNS), "ran": ran, "dns_trap_log": trap, "proxy_logs": proxy_logs}


def write_report(outcome: Outcome, part: Tuple[int, int]) -> Path:
    measured = outcome.measured
    results = {r.cell: r for r in outcome.results}
    report_cells: Dict[str, Any] = {}
    for cell in measured.selected:
        rows = [row for row in outcome.verdict.rows if row["cell"] == cell.id]
        result = results[cell.id]
        bad = any(r["status"] in ("differs", "unmeasured", "no longer seen") for r in rows) or bool(result.reference_problems)
        ours = measured.ours[cell.id]
        report_cells[cell.id] = {"references": [r.id for r in cell.references] or ["(none: measured against the plan of the lab)"], "status": "RED" if bad else "declared" if rows else "same",
                                 "rows": rows, "readings_ours": result.readings_ours, "readings_retail": result.readings_retail, "declared_v6": matrix.declared_v6(ours.declared),
                                 "webrtc.stun": matrix.stun_report(cell, ours, measured.references, measured.perimeters[cell.id].skip_slots),      # reported, never judged
                                 "prefs_that_differ": ours.record.get("prefs_that_differ"), "launch": ours.record.get("launch"), "errors": ours.record.get("errors")}
    diagnosis: Dict[str, Any] = {"lab": measured.world.description, "diagnostic_runs": {}, "references": {}}
    for ref in measured.reference_list:
        data = measured.references[ref.id]
        item = {"readings": matrix.readings(data.record, sync=True), "prefs_that_differ": data.record.get("prefs_that_differ"), "launch": data.record.get("launch"), "errors": data.record.get("errors"), **matrix.dns_report(data.dns_log)}
        if ref in matrix.DIAGNOSTICS:
            item["dns.queries"] = matrix.dns_queries(data.dns_log)      # the pairs [name, type] in the order they arrived: what the diagnosis reads
        (diagnosis["diagnostic_runs"] if ref in matrix.DIAGNOSTICS else diagnosis["references"])[ref.id] = item
    diagnosis["proxy_diagnoses"] = {name: {"ours": matrix.authority_records(mine), "retail": matrix.authority_records(theirs),
                                           "launch": {"ours": mine.record.get("launch"), "retail": theirs.record.get("launch")},
                                           "visits": {"ours": mine.record.get("visits"), "retail": theirs.record.get("visits")},
                                           "judged": {"ours": [row for row in outcome.verdict.rows if row["cell"] == name], "retail": "reported, never judged"},
                                           "dns.names": {"ours": matrix.dns_names(mine.dns_log), "retail": matrix.dns_names(theirs.dns_log)}}
                                    for name, (mine, theirs) in measured.diagnoses.items()}
    if measured.world.trap_log is not None:
        leaks, service = lab.trap_queries(lab.read_jsonl(measured.world.trap_log))
        diagnosis["queries_at_the_dns_trap"] = len(leaks)
        diagnosis["connectivity_service_queries_at_the_dns_trap"] = len(service)
    perimeter = {cell_id: [list(item) for item in p.why_os] for cell_id, p in measured.perimeters.items() if p.why_os}
    folder = _report_folder()
    folder.mkdir(parents=True, exist_ok=True)
    stem = "dualstack-matrix-%s-%s" % (measured.world.platform, _label(part))
    diagnosis["mozlog"] = write_diagnostic_logs(measured.world, folder, stem)
    report = {"part": "%d/%d" % part, "platform": measured.world.platform, "known_file": matrix.KNOWN_RELATIVE, "red": outcome.red, "known": outcome.verdict.known, "cells": report_cells, "os_perimeter": perimeter,
              "diagnosis": diagnosis}
    (folder / (stem + ".json")).write_text(json.dumps(report, indent=2, sort_keys=True, default=list) + "\n", encoding="utf-8")
    write_records(measured, folder / (stem + ".records"))
    path = folder / (stem + ".md")
    path.write_text(matrix.render_markdown({**report, "os_perimeter": {k: [tuple(i) for i in v] for k, v in perimeter.items()}}), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------------------------------------------------------------------------- the fixtures

def _inputs_missing() -> List[str]:
    missing: List[str] = []
    binary = os.environ.get(BINARY_VARIABLE, "")
    if not binary or not Path(binary).is_file():
        missing.append("%s names %r: the engine under test is not there" % (BINARY_VARIABLE, binary))
    try:
        retail.retail_executable()
    except retail.MissingReference as failure:
        missing.append(str(failure))
    return missing


def _say_in_the_log(request: Any) -> Callable[[str], None]:
    """A line printed where the log of the job shows it: pytest redirects the descriptors 1 and 2 while a fixture runs, so the capture is suspended for the line."""
    def say(text: str) -> None:
        manager = request.config.pluginmanager.getplugin("capturemanager")
        if manager is None:
            print(text, flush=True)
            return
        with manager.global_and_fixture_disabled():
            print(text, flush=True)
    return say


@pytest.fixture(scope="module")
def measured(tmp_path_factory: pytest.TempPathFactory, request: pytest.FixtureRequest) -> Any:
    """Everything of this part, measured once: the lab built, the references run, ours run, the lab closed."""
    missing = _inputs_missing()
    if missing:
        pytest.fail("the matrix cannot run, no finding about ours: " + "; ".join(missing), pytrace=False)
    try:
        part = matrix.parse_part(os.environ.get(matrix.PART_VARIABLE))
    except ValueError as failure:
        pytest.fail(str(failure), pytrace=False)
    with contextlib.ExitStack() as stack:
        try:
            world = build_world(stack, tmp_path_factory.mktemp("dualstack-matrix-" + lab.ns_prefix()), _say_in_the_log(request))
        except Exception as failure:      # noqa: BLE001  the lab that was not built is a red run with its words, and the stack tears down what was made
            pytest.fail("the lab was not built, no finding about ours: %s: %s" % (type(failure).__name__, failure), pytrace=False)
        yield run_matrix(world, part), part


@pytest.fixture(scope="module")
def outcome(measured: Any) -> Outcome:
    run, part = measured
    found = judge_all(run)
    write_report(found, part)
    return found


# ---------------------------------------------------------------------------------------------------------------------------------------------- the tests

def test_the_lab_is_built_and_retail_reads_what_the_lab_promises(outcome: Outcome) -> None:
    """A control that is broken is red whatever ours does: retail reaches the sites over IPv6 on cli46 and cli6 and never on cli4, and every retail run launched and read everything."""
    assert not outcome.controls, "the control is broken, no finding about ours:\n  " + "\n  ".join(outcome.controls)


def test_the_file_of_known_differences_is_sound_and_only_shortens(outcome: Outcome) -> None:
    assert not outcome.file_problems, "the file of known differences:\n  " + "\n  ".join(outcome.file_problems)


def test_every_cell_reads_what_retail_reads_or_its_difference_is_declared(outcome: Outcome) -> None:
    """The one verdict: ours against retail 159 in the same lab, cell by cell. Red for a difference nobody declares and for a declared one that is not seen any more."""
    assert not outcome.verdict.red, "%d cells of the matrix differ from retail:\n  " % len(outcome.verdict.red) + "\n  ".join(outcome.verdict.red)
