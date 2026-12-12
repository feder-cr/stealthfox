"""Two labs of the dual-stack network tests can live on one machine: every name that is in the namespace space of the machine carries the prefix of its lab, nothing of a lab is in the root namespace.

``DUALSTACK_NS_PREFIX`` (one to four characters of [a-z0-9], ``ds`` when it is not set) is the prefix of the namespaces, of the veth ends before they are moved (the one thing a lab puts in the root
namespace, at most 15 characters), of ``/etc/netns/<ns>`` and of the folders a part works in. What is held here, with no root and no network (the commands of the lab are recorded, not run):

* a prefix is valid only as [a-z0-9]{1,4}, and a variable that names another is a ``LabError``, never a silent default;
* the names of the plan under two prefixes, of every resource of the lab, have nothing in common (a prefix that begins another one included), and every veth end fits the 15 characters of an interface;
* the commands of a whole build (the server, the routers, the clients, the firewall) touch the root namespace in two ways only: the creation of a veth pair under the temporary names of the prefix and
  its move into a namespace of the prefix; every other command, address, route, neighbour, sysctl and rule, is inside a namespace of the prefix;
* the teardown of a prefix removes the namespaces, the resolver folders and the veth ends of that prefix and no other, and the teardown asked for everything removes those of every prefix and still
  nothing that is not the lab's; the probe's ``cleanup`` takes ``--prefix`` and ``--all`` to that;
* the parts of a job of the workflow are tied to these prefixes in ``tests/test_the_e2e_suite_is_accounted_for.py``.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pytest

import _dualstack_lab as lab

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import dualstack_probe as probe  # noqa: E402

pytestmark = pytest.mark.unit

TWO_PREFIXES = [("d1", "d2"), ("d", "d1"), ("ds", "d1"), ("a", "ab"), ("z9", "9z")]
FOREIGN = "docker0"


@pytest.fixture(autouse=True)
def _no_prefix_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(lab.PREFIX_VARIABLE, raising=False)


class Recorder:
    """Stands in for ``lab.run``: records every command, and answers the three questions of the teardown from the state it is given."""

    def __init__(self, namespaces: Sequence[str] = (), links: Sequence[str] = ()) -> None:
        self.calls: List[List[str]] = []
        self.namespaces, self.links = list(namespaces), list(links)

    def __call__(self, argv: Sequence[str], check: bool = True, timeout: float = 120.0) -> "subprocess.CompletedProcess[str]":
        self.calls.append(list(argv))
        out = ""
        if list(argv) == ["ip", "netns", "list"]:
            out = "".join("%s (id: %d)\n" % (name, i) for i, name in enumerate(self.namespaces))
        elif list(argv) == ["ip", "-j", "link", "show"]:
            out = json.dumps([{"ifname": name} for name in ["lo", "eth0"] + self.links])
        return subprocess.CompletedProcess(list(argv), 0, out, "")


def scope_of(argv: Sequence[str]) -> Optional[str]:
    """The namespace a recorded command acts in; None for a command of the root namespace."""
    if list(argv[:3]) == ["ip", "netns", "exec"]:
        return argv[3]
    if list(argv[:2]) == ["ip", "-n"]:
        return argv[2]
    return None


def build_steps(monkeypatch: pytest.MonkeyPatch, prefix: str) -> "tuple[lab.LinuxLab, Recorder]":
    """The steps of ``LinuxLab.build`` after the namespaces exist, under ``prefix``, recorded."""
    monkeypatch.setenv(lab.PREFIX_VARIABLE, prefix)
    recorder = Recorder()
    monkeypatch.setattr(lab, "run", recorder)
    monkeypatch.setattr(lab, "held_addresses", lambda: [(4, lab.v4(203, 0, 113, 9)), (6, lab.v6(0x2001, 0xDB8, 0, 0, 0, 0, 0, 9))])
    linux = lab.LinuxLab()
    linux.firewall = "nft"
    linux._server()
    for router in lab.ROUTERS:
        linux._router(router)
    for client in lab.CLIENTS:
        linux._client(client)
    for router in lab.ROUTERS:
        linux._firewall(router)
    return linux, recorder


# ---------------------------------------------------------------------------------------------------------------------------------------------- the prefix

@pytest.mark.parametrize("prefix", ["ds", "d1", "a", "z9z9", "0", "d12"])
def test_a_prefix_of_one_to_four_lower_case_letters_and_digits_is_valid(prefix: str) -> None:
    assert lab.checked_prefix(prefix) == prefix


@pytest.mark.parametrize("prefix", ["", "D1", "d-1", "d12345", "d 1", "d_1", "d.", "d1\n", "é", "d/"])
def test_any_other_prefix_is_refused(prefix: str) -> None:
    with pytest.raises(lab.LabError):
        lab.checked_prefix(prefix)


def test_the_prefix_is_ds_without_the_variable_and_the_variable_otherwise(monkeypatch: pytest.MonkeyPatch) -> None:
    assert lab.ns_prefix() == "ds" == lab.DEFAULT_NS_PREFIX
    assert lab.server_ns() == "ds-srv" and lab.router("rt46").ns == "ds-rt46" and lab.client("cli46").ns == "ds-cli46"
    monkeypatch.setenv(lab.PREFIX_VARIABLE, "d2")
    assert lab.ns_prefix() == "d2" and lab.server_ns() == "d2-srv" and lab.router("rt46").ns == "d2-rt46" and lab.client("cli46").ns == "d2-cli46"
    assert lab.LinuxLab().namespaces() == [lab.namespace_name(label, "d2") for label in (lab.SERVER_LABEL, *[r.label for r in lab.ROUTERS], *[c.label for c in lab.CLIENTS])]


@pytest.mark.parametrize("value", ["", "D1", "toolong", "d-1"])
def test_a_variable_that_names_no_valid_prefix_is_an_error_and_not_the_default(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(lab.PREFIX_VARIABLE, value)
    with pytest.raises(lab.LabError):
        lab.ns_prefix()
    with pytest.raises(lab.LabError):
        lab.LinuxLab().namespaces()


# ---------------------------------------------------------------------------------------------------------------------------------------------- the names

def test_the_veth_ends_of_the_root_namespace_fit_an_interface_name_with_the_longest_prefix() -> None:
    for count in list(range(1, 200)) + [10 ** 6]:
        for name in lab.temp_link_names(count, "zzzz"):
            assert len(name) <= lab.IFACE_NAME_MAX, name
    with pytest.raises(lab.LabError):
        lab.temp_link_names(10 ** 9, "zzzz")


def test_two_veth_ends_of_a_pair_differ_and_two_prefixes_never_share_one() -> None:
    names = [n for prefix in ("d", "d1", "d11") for count in range(1, 60) for n in lab.temp_link_names(count, prefix)]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("first, second", TWO_PREFIXES)
def test_two_prefixes_make_names_that_do_not_overlap_for_every_resource_of_the_lab(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first: str, second: str) -> None:
    monkeypatch.setattr(lab.LinuxLab, "ETC", tmp_path / "netns")
    resources: Dict[str, set] = {}
    for prefix in (first, second):
        linux, recorder = build_steps(monkeypatch, prefix)
        for client in lab.CLIENTS:
            linux._resolver_files(client.ns, client.nameservers)
        for router in lab.ROUTERS:
            if not router.forwards:
                linux._resolver_files(router.ns, (lab.DNS4, lab.DNS6))
        roots = {name for argv in recorder.calls if scope_of(argv) is None for name in argv if name.startswith(prefix + "-t")}
        assert roots, "the build made no veth end in the root namespace"
        resources[prefix] = ({"namespace " + ns for ns in linux.namespaces()} | {"netns folder " + str(p.relative_to(tmp_path / "netns")) for p in (tmp_path / "netns").iterdir() if p.name.startswith(prefix + "-")}
                             | {"veth end " + name for name in roots})
        assert all(p.name in linux.namespaces() for p in (tmp_path / "netns").iterdir() if p.name.startswith(prefix + "-"))
    assert resources[first] and resources[second]
    assert not resources[first] & resources[second], sorted(resources[first] & resources[second])


# ---------------------------------------------------------------------------------------------------------------------------------------------- the root namespace

@pytest.mark.parametrize("prefix", ["ds", "d1", "zzzz"])
def test_a_build_touches_the_root_namespace_only_to_make_a_veth_pair_and_move_it(monkeypatch: pytest.MonkeyPatch, prefix: str) -> None:
    """No address, route, neighbour, sysctl, rule or table of the lab is in the root namespace: every command is inside a namespace of the prefix, but the creation of the veth pair under its
    temporary names and its move into a namespace (``LinuxLab.link``)."""
    linux, recorder = build_steps(monkeypatch, prefix)
    mine = set(linux.namespaces())
    made: List[str] = []
    moved: List[str] = []
    for argv in recorder.calls:
        namespace = scope_of(argv)
        if namespace is not None:
            assert namespace in mine, "%s acts in %s, which is no namespace of the lab %s" % (argv, namespace, prefix)
            continue
        if argv[:3] == ["ip", "link", "add"] and argv[4:6] == ["type", "veth"]:
            assert argv[6:8] == ["peer", "name"] and len(argv) == 9, argv
            made += [argv[3], argv[8]]
        elif argv[:3] == ["ip", "link", "set"] and argv[4] == "netns":
            assert argv[5] in mine, argv
            moved.append(argv[3])
        else:
            pytest.fail("a command of the root namespace that is neither the making nor the move of a veth end: %s" % (argv,))
    assert made and sorted(made) == sorted(moved), "every veth end is made in the root namespace and moved out of it"
    expected = [name for count in range(1, len(made) // 2 + 1) for name in lab.temp_link_names(count, prefix)]
    assert made == expected and all(len(n) <= lab.IFACE_NAME_MAX for n in made)


def test_the_server_namespace_forwards_nothing_and_holds_the_sites_whatever_the_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    linux, recorder = build_steps(monkeypatch, "d2")
    in_server = [argv for argv in recorder.calls if scope_of(argv) == "d2-srv"]
    assert any(argv[-1] == "lab0" or "lab0" in argv for argv in in_server)
    assert not [argv for argv in recorder.calls if scope_of(argv) == "ds-srv"]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the teardown

def lab_state(*prefixes: str) -> "tuple[List[str], List[str]]":
    namespaces = [lab.namespace_name(label, prefix) for prefix in prefixes for label in (lab.SERVER_LABEL, *[r.label for r in lab.ROUTERS], *[c.label for c in lab.CLIENTS])]
    links = [name for prefix in prefixes for name in lab.temp_link_names(3, prefix)]
    return namespaces + [FOREIGN, "mine5-srv", "ds-other"], links + ["tb3", "veth0abc"]


def deleted(recorder: Recorder, *words: str) -> List[str]:
    return [argv[-1] for argv in recorder.calls if argv[:len(words)] == list(words)]


@pytest.mark.parametrize("first, second", [("d", "d1"), ("d1", "d2"), ("ds", "d1")])
def test_the_teardown_of_a_prefix_removes_its_namespaces_folders_and_veth_ends_and_no_other(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first: str, second: str) -> None:
    namespaces, links = lab_state(first, second)
    recorder = Recorder(namespaces, links)
    monkeypatch.setattr(lab, "run", recorder)
    monkeypatch.setattr(lab.LinuxLab, "ETC", tmp_path)
    for name in namespaces:
        (tmp_path / name).mkdir()
        (tmp_path / name / "resolv.conf").write_text("nameserver x\n", encoding="utf-8")
    lab.LinuxLab.teardown(first)
    mine = {lab.namespace_name(label, first) for label in (lab.SERVER_LABEL, *[r.label for r in lab.ROUTERS], *[c.label for c in lab.CLIENTS])}
    assert sorted(deleted(recorder, "ip", "netns", "delete")) == sorted(mine)
    assert sorted(deleted(recorder, "ip", "link", "delete")) == sorted(lab.temp_link_names(3, first))
    assert {p.name for p in tmp_path.iterdir()} == set(namespaces) - mine
    assert FOREIGN in {p.name for p in tmp_path.iterdir()}


def test_the_teardown_with_no_prefix_is_the_one_of_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    namespaces, links = lab_state("d1", "d2")
    recorder = Recorder(namespaces, links)
    monkeypatch.setattr(lab, "run", recorder)
    monkeypatch.setattr(lab.LinuxLab, "ETC", Path("no-such-folder"))
    monkeypatch.setenv(lab.PREFIX_VARIABLE, "d2")
    lab.LinuxLab.teardown()
    assert sorted(deleted(recorder, "ip", "netns", "delete")) == sorted(n for n in namespaces if n.startswith("d2-"))


def test_the_teardown_asked_for_everything_removes_every_lab_and_nothing_that_is_not_a_lab(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    namespaces, links = lab_state("d1", "d2", "ds")
    recorder = Recorder(namespaces, links)
    monkeypatch.setattr(lab, "run", recorder)
    monkeypatch.setattr(lab.LinuxLab, "ETC", tmp_path)
    for name in namespaces:
        (tmp_path / name).mkdir()
    lab.LinuxLab.teardown(everything=True)
    removed = set(deleted(recorder, "ip", "netns", "delete"))
    assert removed == {n for n in namespaces if n not in (FOREIGN, "mine5-srv", "ds-other")}
    assert {p.name for p in tmp_path.iterdir()} == {FOREIGN, "mine5-srv", "ds-other"}
    assert sorted(deleted(recorder, "ip", "link", "delete")) == sorted(n for prefix in ("d1", "d2", "ds") for n in lab.temp_link_names(3, prefix))


def test_the_teardown_refuses_a_prefix_that_is_not_one() -> None:
    with pytest.raises(lab.LabError):
        lab.LinuxLab.teardown("d-1")


# ---------------------------------------------------------------------------------------------------------------------------------------------- the probe's cleanup

def test_cleanup_takes_a_prefix_or_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: List[Any] = []
    monkeypatch.setattr(probe, "cleanup", lambda prefix=None, everything=False: seen.append((prefix, everything)) or 0)
    assert probe.main(["cleanup"]) == 0 and probe.main(["cleanup", "--prefix", "d1"]) == 0 and probe.main(["cleanup", "--all"]) == 0
    assert seen == [(None, False), ("d1", False), (None, True)]


def test_on_linux_cleanup_tears_down_the_lab_of_its_prefix_and_leaves_the_processes_of_another_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ``--all`` it does not scan the processes by their command lines (the other part's servers have the same ones): the processes of a lab die with its namespaces."""
    import types

    torn: List[Any] = []
    monkeypatch.setattr(probe, "sys", types.SimpleNamespace(platform="linux"))
    monkeypatch.setattr(lab.LinuxLab, "teardown", classmethod(lambda cls, prefix=None, everything=False: torn.append((prefix, everything))))
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: pytest.fail("the processes of the machine were scanned"))
    assert probe.cleanup("d1") == 0 and probe.cleanup() == 0
    assert torn == [("d1", False), (None, False)]
    monkeypatch.setattr("psutil.process_iter", lambda *a, **k: [])
    assert probe.cleanup(everything=True) == 0
    assert torn[-1] == (None, True)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the name-resolution rule of Windows

def test_the_windows_name_resolution_rule_covers_the_zone_the_echo_hosts_and_each_name_of_the_connectivity_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """A name the rule does not cover is asked of the internet by the runner: the rule has every name the zone answers, and is removed by its name when the lab is torn down."""
    import _dualstack_services as services

    scripts: List[str] = []

    def recorded(script: str, check: bool = True, timeout: float = 180.0) -> "subprocess.CompletedProcess[str]":
        scripts.append(script)
        return subprocess.CompletedProcess([script], 0, "rule-1\n" if "Add-DnsClientNrptRule" in script else "", "")

    monkeypatch.setattr(lab, "powershell", recorded)
    windows = lab.WindowsLab()
    windows._nrpt()
    add = [s for s in scripts if "Add-DnsClientNrptRule" in s]
    assert len(add) == 1 and windows.nrpt_rule == "rule-1"
    namespaces = re.search(r"-Namespace ((?:'[^']+',?)+) ", add[0])
    assert namespaces is not None, add[0]
    covered = re.findall(r"'([^']+)'", namespaces.group(1))
    assert lab.ZONE_SUFFIX in covered
    for host in list(services.CONNECTIVITY_HOSTS) + sorted(services.echo_hosts()[0]):
        assert host in covered, "the rule does not send %s to the DNS of the lab: %s" % (host, covered)
    assert set(services.CONNECTIVITY_HOSTS) == {"example.org", "cloudflare-dns.com", "firefox-portal-detection.com", "ipv4only.arpa"}
    assert "-NameServers '%s'" % lab.DNS4 in add[0]
    scripts.clear()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(lab, "find_devcon", lambda: None)
    lab.WindowsLab.teardown("rule-1")
    assert any("Remove-DnsClientNrptRule -Name 'rule-1'" in s for s in scripts) and any("-contains '%s'" % lab.ZONE_SUFFIX in s for s in scripts), "the rule is removed by its name, and any rule that holds the zone suffix with it"


# ---------------------------------------------------------------------------------------------------------------------------------------------- port 80 on Windows: the http.sys registration that holds it

#: ``netsh http show servicestate view=requestq verbose=yes`` as Windows prints it (the shape, not a copy of one machine): a queue of IIS with a URL on port 80, a queue of another service on
#: another port, and an unnamed queue whose URLs are on other ports and on a host name at port 80.
NETSH_PORT_80 = """Snapshot of HTTP service state (Request Queue View):
-----------------------------------------------------

Request queue name: Request queue is unnamed.
    Version: 2.0
    State: Active
    Request queue 503 verbosity level: Basic
    Max requests: 1000
    Number of active processes attached: 1
    Process IDs:
        2224
    Registered URLs:
        HTTP://+:5985/WSMAN/
        HTTP://+:47001/wsman/

Request queue name: DefaultAppPool
    Version: 2.0
    State: Active
    Request queue 503 verbosity level: Basic
    Max requests: 1000
    Number of active processes attached: 2
    Process IDs:
        6120
        6188
    Registered URLs:
        HTTP://*:80/
        HTTP://[::]:8080/
"""

NETSH_OTHER_PORT = """Snapshot of HTTP service state (Request Queue View):
-----------------------------------------------------

Request queue name: Request queue is unnamed.
    Version: 2.0
    State: Active
    Number of active processes attached: 1
    Process IDs:
        2224
    Registered URLs:
        HTTP://+:5985/WSMAN/
        HTTP://LOCALHOST:8080/
"""

NETSH_HOST_80 = """Request queue name: Request queue is unnamed.
    Version: 2.0
    Process IDs:
        3100
    Registered URLs:
        HTTP://WEB.EXAMPLE.TEST:80/status/
"""

NETSH_EMPTY = """Snapshot of HTTP service state (Request Queue View):
-----------------------------------------------------

"""


def test_the_request_queues_of_netsh_are_read_with_their_process_ids_and_their_urls() -> None:
    queues = lab.parse_request_queues(NETSH_PORT_80)
    assert [(q.name, q.pids, q.urls) for q in queues] == [
        ("Request queue is unnamed.", (2224,), ("HTTP://+:5985/WSMAN/", "HTTP://+:47001/wsman/")),
        ("DefaultAppPool", (6120, 6188), ("HTTP://*:80/", "HTTP://[::]:8080/")),
    ]
    assert lab.parse_request_queues(NETSH_EMPTY) == [] and lab.parse_request_queues("") == []


def test_only_the_queues_with_a_url_on_port_80_are_holders_whatever_the_host_part_of_the_url_is() -> None:
    held = lab.queues_holding(lab.parse_request_queues(NETSH_PORT_80), 80)
    assert [q.name for q in held] == ["DefaultAppPool"], "the unnamed queue has ports 5985 and 47001 and the other URL of DefaultAppPool is 8080: only the URL on 80 makes a holder"
    assert lab.queues_holding(lab.parse_request_queues(NETSH_OTHER_PORT), 80) == []
    for text in (NETSH_HOST_80, NETSH_PORT_80.replace("HTTP://*:80/", "HTTP://+:80/"), NETSH_PORT_80.replace("HTTP://*:80/", "HTTPS://localhost:80/")):
        assert len(lab.queues_holding(lab.parse_request_queues(text), 80)) == 1, text
    assert lab.queues_holding(lab.parse_request_queues(NETSH_PORT_80.replace("HTTP://*:80/", "HTTP://*:8000/")), 80) == [], "8000 and 180 are not 80"
    assert lab.queues_holding(lab.parse_request_queues(NETSH_PORT_80.replace("HTTP://*:80/", "HTTP://*:180/")), 80) == []


class _Machine:
    """What the Windows step reads and does, recorded: the netsh text (before the stops, and ``after`` them: the same text when ``after`` is not given), the services each pid hosts, the commands that stop, and the refusals of a bind (a list per call, the last one repeats)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, netsh: str, services: Dict[int, List[str]], refusals: Sequence[List[str]] = ((),), names: Optional[Dict[int, str]] = None,
                 after: Optional[str] = None) -> None:
        names = names or {}
        self.stopped: List[Any] = []
        self.refusals = list(refusals)
        reads = [netsh, netsh if after is None else after]      # the first read is before the stops, every later one is after them
        self.netsh_reads = 0

        def read_netsh() -> str:
            self.netsh_reads += 1
            return reads[0] if self.netsh_reads == 1 else reads[1]

        monkeypatch.setattr(lab, "netsh_request_queues", read_netsh)
        monkeypatch.setattr(lab, "services_of_pid", lambda pid: services.get(pid, []))
        monkeypatch.setattr(lab, "stop_service", lambda name: self.stopped.append(("service", name)))
        monkeypatch.setattr(lab, "stop_process", lambda pid: self.stopped.append(("process", pid)))
        monkeypatch.setattr(lab, "port_refusals", self.bind)
        monkeypatch.setattr(lab, "http_port_target", lambda: ([lab.SITE4, lab.SITE6], 80))
        monkeypatch.setattr(lab, "ancestor_pids", lambda: {999001, 999002, 999003})
        monkeypatch.setattr(lab, "process_name", lambda pid: names.get(int(pid), "svchost.exe"))
        monkeypatch.setattr(lab, "who_holds", lambda port: "; held by: TCP 0.0.0.0:%d LISTENING 4 (System)" % port)

    def bind(self, addresses: Sequence[str], port: int) -> List[str]:
        return self.refusals.pop(0) if len(self.refusals) > 1 else self.refusals[0]


def test_the_service_that_hosts_the_queue_on_port_80_is_stopped_and_nothing_else(monkeypatch: pytest.MonkeyPatch) -> None:
    """The holder is named in the lab's record: the queue on 80 (pid 6120 and 6188, hosted by W3SVC and WAS and by nothing) is stopped through the service; the queue of another port (pid 2224) is left alone."""
    machine = _Machine(monkeypatch, NETSH_PORT_80, {6120: ["W3SVC", "WAS"], 2224: ["WinRM"]}, refusals=[[]], after=NETSH_EMPTY)
    windows = lab.WindowsLab()
    windows._free_http_port()
    assert machine.stopped == [("service", "W3SVC"), ("service", "WAS"), ("process", 6188)], machine.stopped
    assert len(windows.freed) == 3 and "W3SVC" in windows.freed[0] and "DefaultAppPool" in windows.freed[0] and "6120" in windows.freed[0]
    assert "process 6188" in windows.freed[2]
    assert windows.state()["freed"] == windows.freed


def test_a_holder_that_is_not_a_service_is_stopped_as_a_process_and_nothing_is_stopped_when_no_queue_holds_port_80(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = _Machine(monkeypatch, NETSH_HOST_80, {}, refusals=[[]], after=NETSH_EMPTY)
    windows = lab.WindowsLab()
    windows._free_http_port()
    assert machine.stopped == [("process", 3100)] and "process 3100" in windows.freed[0]
    other = _Machine(monkeypatch, NETSH_OTHER_PORT, {2224: ["WinRM"]}, refusals=[[]])
    quiet = lab.WindowsLab()
    quiet._free_http_port()
    assert other.stopped == [] and quiet.freed == []


def test_the_system_process_and_the_whole_parent_chain_of_the_lab_are_never_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Process 4 is the kernel (the HTTP service itself) and 0 is idle: neither can be stopped; the lab's own process and its parent are not the holder to stop either. The refusal that follows names them."""
    text = NETSH_HOST_80.replace("3100", "4") + NETSH_HOST_80.replace("3100", "999001") + NETSH_HOST_80.replace("3100", "999002") + NETSH_HOST_80.replace("3100", "999003") + NETSH_HOST_80.replace("3100", "0")
    machine = _Machine(monkeypatch, text, {}, refusals=[[lab.SITE4 + ": [WinError 10013]"]])
    with pytest.raises(lab.LabError):
        lab.WindowsLab()._free_http_port()
    assert machine.stopped == []


def test_a_port_that_is_still_not_free_stops_the_lab_with_one_message_that_says_where_what_how_and_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """No queue holds port 80 and the bind is refused all the same (some other program holds it): the lab is not built, and the message names the function, the queue lines, the socket lines, the fix and the rule."""
    _Machine(monkeypatch, NETSH_OTHER_PORT, {}, refusals=[[lab.SITE4 + ": [WinError 10013] forbidden", lab.SITE6 + ": [WinError 10013] forbidden"]])
    with pytest.raises(lab.LabError) as raised:
        lab.WindowsLab()._free_http_port()
    text = str(raised.value)
    assert text.startswith("the lab was not built, no finding about ours: port 80 cannot be bound"), text
    assert "_dualstack_lab.py, WindowsLab._free_http_port" in text, "where"
    assert lab.SITE4 + ": [WinError 10013] forbidden" in text and lab.SITE6 in text
    assert "http.sys request queues with a URL on port 80: none" in text, "what: the queue lines (none here) ..."
    assert "held by: TCP 0.0.0.0:80 LISTENING 4 (System)" in text, "... and the socket lines of who_holds"
    assert "to fix:" in text and "netsh http show servicestate view=requestq verbose=yes" in text and "the rule:" in text
    assert "\n" not in text, "one message, one line"


def test_the_message_of_the_refusal_prints_the_queue_that_holds_the_port_when_stopping_it_did_not_free_it(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = _Machine(monkeypatch, NETSH_PORT_80, {6120: ["W3SVC"]}, refusals=[[lab.SITE4 + ": [WinError 10013]"]])
    with pytest.raises(lab.LabError) as raised:
        lab.WindowsLab()._free_http_port()
    text = str(raised.value)
    assert machine.stopped and "queues left: DefaultAppPool: HTTP://*:80/" in text, text
    assert NETSH_PORT_80 in text, "the text of netsh as it was printed, whole (its lines intact, the URLs of the other ports too): %s" % text
    assert "stopped before: " in text and "W3SVC" in text


def test_the_windows_build_frees_port_80_after_the_addresses_and_before_it_reports_the_lab_built(monkeypatch: pytest.MonkeyPatch) -> None:
    order: List[str] = []
    monkeypatch.setattr(lab.sys, "platform", "win32")
    monkeypatch.setattr(lab, "find_devcon", lambda: "devcon.exe")
    monkeypatch.setattr(lab, "run", lambda argv, check=True, timeout=120.0: subprocess.CompletedProcess(list(argv), 0, "", ""))
    monkeypatch.setattr(lab.WindowsLab, "teardown", classmethod(lambda cls, nrpt_rule=None: order.append("teardown")))
    for step in ("_wait_for_adapter", "_addresses", "_nrpt", "_free_http_port"):
        monkeypatch.setattr(lab.WindowsLab, step, lambda self, *a, _s=step, **k: order.append(_s))
    import ctypes

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"shell32": type("S", (), {"IsUserAnAdmin": staticmethod(lambda: 1)})}), raising=False)
    lab.WindowsLab().build()
    assert order == ["teardown", "_wait_for_adapter", "_addresses", "_free_http_port", "_nrpt"], order


def test_an_ancestor_of_the_lab_and_a_runner_agent_are_not_stopped_and_the_refusal_names_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """The grandparent (999003) and the processes named like the runner's agents run the job: stopping one ends the run. They are kept, with their names, and the refusal says so."""
    assert set(lab.RUNNER_AGENTS) == {"Runner.Listener", "Runner.Worker", "hosted-compute-agent", "provisioner"}
    text = "".join(NETSH_HOST_80.replace("3100", str(pid)) for pid in (999003, 5001, 5002, 5003, 5004))
    names = {5001: "Runner.Listener.exe", 5002: "Runner.Worker.exe", 5003: "hosted-compute-agent.exe", 5004: "Provisioner.exe"}
    machine = _Machine(monkeypatch, text, {}, refusals=[[lab.SITE4 + ": [WinError 10013]"]], names=names)
    windows = lab.WindowsLab()
    with pytest.raises(lab.LabError) as raised:
        windows._free_http_port()
    message = str(raised.value)
    assert machine.stopped == [] and windows.freed == [] and len(windows.kept) == 5
    assert "process 999003 svchost.exe" in message and "an ancestor of the lab process" in message
    for pid, name in names.items():
        assert "process %d %s" % (pid, name) in message and "a runner agent" in message, message
    assert windows.state()["kept"] == windows.kept


def test_an_unrelated_process_next_to_a_runner_agent_is_still_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    text = NETSH_HOST_80.replace("3100", "5001") + NETSH_HOST_80.replace("3100", "3100")
    machine = _Machine(monkeypatch, text, {}, refusals=[[]], names={5001: "Runner.Worker.exe"}, after=NETSH_EMPTY)
    windows = lab.WindowsLab()
    windows._free_http_port()
    assert machine.stopped == [("process", 3100)] and len(windows.kept) == 1


# ---------------------------------------------------------------------------------------------------------------------------------------------- port 80 held by an IIS pool with no process

#: The text of ``netsh http show servicestate view=requestq verbose=yes`` the lab printed in the refusal of the Windows job 149707994864 (run 48703273060), copied byte for byte (sha256
#: 59c5695cddd83eba79c7e327c20e20dcf369bd91274430357a5b36736ea5de80): the lines of netsh are stripped and joined by one space, as the refusal prints them. The queue ``DefaultAppPool`` holds
#: ``HTTP://*:80/``; it has no ``Process IDs`` line and no controller line, and its log directory is the one of IIS (``W3SVC1``).
NETSH_IIS_POOL_NO_PROCESS_FILE = ROOT / "tests" / "data" / "dualstack_netsh" / "netsh-requestq-iis-pool-no-process.txt"
NETSH_IIS_POOL_NO_PROCESS_SHA256 = "59c5695cddd83eba79c7e327c20e20dcf369bd91274430357a5b36736ea5de80"


def _real_netsh() -> str:
    return NETSH_IIS_POOL_NO_PROCESS_FILE.read_bytes().decode("utf-8")


class _FakePowerShell:
    """The commands of PowerShell the lab runs, recorded: each ``Get-Service -Name '<x>'`` script is answered with the state given for ``<x>`` (``Stopped`` when none is given)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, states: Optional[Dict[str, str]] = None) -> None:
        self.states = states or {}
        self.scripts: List[str] = []
        monkeypatch.setattr(lab, "powershell", self.run)

    def run(self, script: str, check: bool = True, timeout: float = 180.0) -> "subprocess.CompletedProcess[str]":
        self.scripts.append(script)
        found = re.search(r"Get-Service -Name '([A-Za-z0-9_.-]+)'", script)
        assert found is not None, script
        return subprocess.CompletedProcess(["powershell.exe"], 0, self.states.get(found.group(1), "Stopped") + "\n", "")

    def services(self) -> List[str]:
        return [re.search(r"Get-Service -Name '([A-Za-z0-9_.-]+)'", script).group(1) for script in self.scripts]      # type: ignore[union-attr]


def test_the_real_netsh_text_of_an_iis_pool_with_no_process_is_the_file_of_the_job_and_reads_as_a_holder_of_port_80() -> None:
    import hashlib

    raw = NETSH_IIS_POOL_NO_PROCESS_FILE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == NETSH_IIS_POOL_NO_PROCESS_SHA256, "the fixture is the text of the job, byte for byte"
    queues = lab.parse_request_queues(_real_netsh())
    assert [(q.name, q.pids, q.urls) for q in queues] == [("DefaultAppPool", (), ("HTTP://*:80/",))]
    assert [q.name for q in lab.queues_holding(queues, 80)] == ["DefaultAppPool"]
    assert "Log directory: C:\\inetpub\\logs\\LogFiles\\W3SVC1" in queues[0].raw and "Number of registered URLs: 1" in queues[0].raw, "the block is kept as netsh printed it"
    assert "Controller process ID" not in _real_netsh() and "Process IDs" not in _real_netsh()


def test_the_queues_are_read_by_their_labels_so_a_text_with_its_lines_joined_reads_as_the_text_with_its_lines() -> None:
    lines = """Request queue name: Request queue is unnamed.
    Version: 2.0
    Process IDs:
        12
        34
    Registered URLs:
        HTTP://*:80/
        HTTP://[::]:8080/
Request queue name: Other
    Registered URLs:
        HTTP://+:5985/WSMAN/
"""
    joined = " ".join(line.strip() for line in lines.splitlines())
    expected = [("Request queue is unnamed.", (12, 34), ("HTTP://*:80/", "HTTP://[::]:8080/")), ("Other", (), ("HTTP://+:5985/WSMAN/",))]
    for text in (lines, joined):
        assert [(q.name, q.pids, q.urls) for q in lab.parse_request_queues(text)] == expected, text
    assert "Number of registered URLs: 2" not in lab.parse_request_queues("Request queue name: A Number of registered URLs: 2 Registered URLs: HTTP://*:80/")[0].urls


def test_a_pool_with_no_process_holding_port_80_is_freed_by_stopping_the_web_services_in_order_and_the_netsh_read_again_is_free(monkeypatch: pytest.MonkeyPatch) -> None:
    """Job 149707994864: ``stopped before: nothing`` and port 80 refused, because the queue lists no process. The services W3SVC then WAS are stopped through PowerShell, each waited for by its state."""
    machine = _Machine(monkeypatch, _real_netsh(), {}, refusals=[[]], after=NETSH_EMPTY)
    shell = _FakePowerShell(monkeypatch)
    windows = lab.WindowsLab()
    windows._free_http_port()
    assert shell.services() == ["W3SVC", "WAS"], shell.services()
    assert machine.stopped == [] and machine.netsh_reads == 2, "no process and no pid service is stopped; netsh is read before and after"
    assert [line.split(" (")[0] for line in windows.freed] == ["service W3SVC stopped", "service WAS stopped"], windows.freed
    assert all("request queue DefaultAppPool, HTTP://*:80/, no process attached" in line for line in windows.freed), windows.freed
    assert all("WaitForStatus('Stopped'" in script and "Start-Sleep" not in script for script in shell.scripts), "the wait is on the state of the service, never a fixed pause"


def test_a_web_service_the_machine_does_not_have_is_written_as_not_installed_and_is_no_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _Machine(monkeypatch, _real_netsh(), {}, refusals=[[]], after=NETSH_EMPTY)
    _FakePowerShell(monkeypatch, {"WAS": "not installed"})
    windows = lab.WindowsLab()
    windows._free_http_port()
    assert windows.freed[0].startswith("service W3SVC stopped") and windows.freed[1].startswith("service WAS not installed"), windows.freed


def test_a_queue_that_netsh_still_shows_after_the_stops_stops_the_lab_with_the_whole_text_of_netsh(monkeypatch: pytest.MonkeyPatch) -> None:
    _Machine(monkeypatch, _real_netsh(), {}, refusals=[[]])
    _FakePowerShell(monkeypatch)
    with pytest.raises(lab.LabError) as raised:
        lab.WindowsLab()._free_http_port()
    text = str(raised.value)
    assert "still has a URL registered on port 80" in text and "queues left: DefaultAppPool: HTTP://*:80/" in text, text
    assert text.endswith(_real_netsh()), "the text of netsh as it printed it, whole and last"
    assert "service W3SVC stopped" in text and "service WAS stopped" in text
    _Machine(monkeypatch, _real_netsh(), {}, refusals=[[]], after=NETSH_PORT_80)
    with pytest.raises(lab.LabError) as multiline:
        lab.WindowsLab()._free_http_port()
    assert str(multiline.value).endswith(NETSH_PORT_80), "the lines of netsh are intact"


def test_a_service_that_is_not_stopped_when_the_limit_ends_stops_the_lab_with_the_state_read_last(monkeypatch: pytest.MonkeyPatch) -> None:
    _Machine(monkeypatch, _real_netsh(), {}, refusals=[[]], after=NETSH_EMPTY)
    shell = _FakePowerShell(monkeypatch, {"W3SVC": "StopPending"})
    with pytest.raises(lab.LabError) as raised:
        lab.WindowsLab()._free_http_port()
    text = str(raised.value)
    assert "service W3SVC is not Stopped" in text and "'StopPending'" in text, text
    assert shell.services() == ["W3SVC"], "WAS waits for W3SVC: nothing after a service that did not stop"


def test_the_netsh_text_before_and_after_is_saved_in_the_folder_of_the_report_of_the_part(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import _dualstack_matrix as matrix

    assert lab.REPORT_DIR_VARIABLE == matrix.REPORT_VARIABLE, "the folder the report of the part is written in, and the artifact of the job uploads"
    monkeypatch.setenv(lab.REPORT_DIR_VARIABLE, str(tmp_path / "report"))
    _Machine(monkeypatch, _real_netsh(), {}, refusals=[[]], after=NETSH_EMPTY)
    _FakePowerShell(monkeypatch)
    lab.WindowsLab()._free_http_port()
    assert (tmp_path / "report" / "netsh-requestq-before.txt").read_bytes().decode("utf-8") == _real_netsh()
    assert (tmp_path / "report" / "netsh-requestq-after.txt").read_bytes().decode("utf-8") == NETSH_EMPTY
    monkeypatch.delenv(lab.REPORT_DIR_VARIABLE)
    _Machine(monkeypatch, _real_netsh(), {}, refusals=[[]], after=NETSH_EMPTY)
    lab.WindowsLab()._free_http_port()
    assert sorted(path.name for path in (tmp_path / "report").iterdir()) == ["netsh-requestq-after.txt", "netsh-requestq-before.txt"], "nothing is written when the variable is not set"


# ---------------------------------------------------------------------------------------------------------------------------------------------- the proof of the Windows DNS (printed by the job, never judged)

def _proof_machine(monkeypatch: pytest.MonkeyPatch, answers: Optional[Dict[str, Any]] = None) -> List[str]:
    """powershell replaced by a recorder: each script is kept, and answered by the first key of ``answers`` it contains (a text, or an exception to raise)."""
    scripts: List[str] = []
    wanted = answers or {}

    def recorded(script: str, check: bool = True, timeout: float = 180.0) -> "subprocess.CompletedProcess[str]":
        scripts.append(script)
        assert check is False, "the proof is a reading: a failing command is its text, not a stop"
        for key, value in wanted.items():
            if key in script:
                if isinstance(value, BaseException):
                    raise value
                return subprocess.CompletedProcess([script], 0, value, "")
        return subprocess.CompletedProcess([script], 0, "", "")

    monkeypatch.setattr(lab, "powershell", recorded)
    return scripts


def test_the_dns_proof_asks_for_the_rule_and_for_a_and_aaaa_of_dual_test_and_clears_the_cache_after_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """The job prints what Windows says of dual.test once the rule is in (rosso windows.3): the rule that was added, A and AAAA of the name, and then the cache of the DNS client is emptied again so no browser finds the name in it."""
    assert hasattr(lab.WindowsLab, "dns_proof"), "the Windows lab has no proof of what the system resolves for dual.test"
    scripts = _proof_machine(monkeypatch, {"Get-DnsClientNrptRule": "Namespace : {.test}", "-Type AAAA": '{"IPAddress":"2001:db8::1"}', "-Type A ": '{"IPAddress":"192.0.2.1"}'})
    windows = lab.WindowsLab()
    windows.nrpt_rule = "rule-7"
    text = windows.dns_proof()
    assert len(scripts) == 4, scripts
    assert "Get-DnsClientNrptRule -Name 'rule-7'" in scripts[0]
    assert "Resolve-DnsName -Name 'dual.test' -Type A " in scripts[1] and "Resolve-DnsName -Name 'dual.test' -Type AAAA " in scripts[2]
    assert scripts[3] == "Clear-DnsClientCache", "the cache is emptied after the questions, last"
    assert "Namespace : {.test}" in text and "192.0.2.1" in text and "2001:db8::1" in text and "rule-7" in text, text


def test_a_reading_of_the_dns_proof_that_fails_is_said_in_its_text_and_the_others_and_the_cache_clearing_still_run(monkeypatch: pytest.MonkeyPatch) -> None:
    assert hasattr(lab.WindowsLab, "dns_proof"), "the Windows lab has no proof of what the system resolves for dual.test"
    scripts = _proof_machine(monkeypatch, {"-Type A ": OSError("the shell is gone"), "Clear-DnsClientCache": RuntimeError("no cache")})
    windows = lab.WindowsLab()
    windows.nrpt_rule = "rule-7"
    text = windows.dns_proof()
    assert len(scripts) == 4 and scripts[-1] == "Clear-DnsClientCache", scripts
    assert "dual.test A: error: OSError: the shell is gone" in text, text
    assert "Clear-DnsClientCache: error: RuntimeError: no cache" in text, text
