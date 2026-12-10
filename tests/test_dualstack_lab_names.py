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
