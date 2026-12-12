"""The matrix of "our browser against retail 159 in the dual-stack lab" (``_dualstack_matrix``) judges what its docstring says, with no browser and no lab.

What is held:

* THE CATALOGUE: unique cells; the reference of every road (the exit's families against the network that has them, what travels over UDP against the network that has the road's UDP, SOCKS4 against cli4 or
  against the retail through the same proxy); the v6 each road must declare; every case file (ours and the retail reference) is one ``_dualstack_cells.parse_case`` reads; every proxy has its config; the DoH
  of the lab is in the prefs of ours wherever a proxy is used and nowhere else; the parts are disjoint and together the whole catalogue;
* THE READINGS and the comparison: an outcome is a class and a family, a candidate a token of what a page can tell, a value ours did not measure can never be declared, a column on one side only is a difference, a
  column retail did not measure is a broken control; the signatures of the declared differences are the ones the comparison writes (E1, E1-e, E4, the HTTP proxy, the contexts, the plain request);
* THE CHECKS beside the columns, each with its negative and its positive: the v6 the core wrote, the ATYP against the family the core's own requests arrived by, the A and AAAA of the DoH, the order of the
  refusal and the grant at the proxy, the leak of the home's address, the zone of the GeoIP of the lab, the zone of a context;
* THE CONTROLS: retail not reaching IPv6 on cli46 and cli6, or reaching it on cli4, or a run that did not launch or read something, is red whatever ours does;
* THE FILE of known differences: its shape, a reason and a line for every entry, only cells of the catalogue, no duplicate, no difference that was not measured, only a shortening against ``origin/main`` (and a
  pull request that introduces the file is free); and the verdict: undeclared is red, declared is not, a declared difference no longer seen is red, a slot a system cannot read is not judged;
* Each known difference is measured against retail in the same run: stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared.
* WINDOWS' PERIMETER: each cell that does not run there says which configuration of ``lab.WINDOWS_WHY_OS`` it lacks.
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence

import pytest

import _dualstack_cells as cells
import _dualstack_lab as lab
import _dualstack_matrix as m
import _dualstack_proxies as proxies
import _dualstack_services as services
from _engine_tag import engine_number_of_tag

pytestmark = pytest.mark.unit

HERE = Path(__file__).resolve().parent
SITE_PORT, HINT_PORT, STUN_PORT, ECHO_PORT = 40001, 443, 40002, 40003
FAKE_HOST = lab.PROXY_LAN4
IDS = [c.id for c in m.cells_catalogue()]


def sealed_tag(monkeypatch, tag: str) -> None:
    """The seal the process runs under has ``tag``, as ``active_seal()`` gives it (the number of the engine under test comes from it)."""
    from invisible_core import seal

    monkeypatch.setattr(seal, "active_seal", lambda: SimpleNamespace(tag=tag))


def sealed_to(monkeypatch, number: int) -> None:
    """The seal of the engine ``number`` under test: a tag ``firefox-<number>``."""
    sealed_tag(monkeypatch, "firefox-%d" % number)


def fake_ports() -> m.Ports:
    return m.Ports(SITE_PORT, HINT_PORT, STUN_PORT, ECHO_PORT, {r.name: (FAKE_HOST, 41000 + n) for n, r in enumerate(m.all_roads())})


def visit(dest: str, family: Any = 4, protocol: str = "h2", n: int = 1, outcome: str = "ok", context: str = cells.DEFAULT_CONTEXT) -> Dict[str, Any]:
    ok = outcome == "ok"
    return {"context": context, "dest": dest, "n": n, "outcome": outcome, "family": family if ok else None, "protocol": protocol if ok else None, "next_hop": protocol if ok else None}


def webrtc(candidates: Optional[List[Dict[str, Any]]] = None, srflx: Optional[List[Dict[str, Any]]] = None, consecutive: Any = None, gathering: str = "complete") -> Dict[str, Any]:
    """A WebRTC of a record. The relations to the public address are what the executor writes for these candidates: a host is public at an address the plan names as one a server sees (``<client>.lan6``, ``<router>.wan4``)."""
    found = candidates or []
    hosts = {f: [c for c in found if c["type"] == "host" and c["family"] == f] for f in (4, 6)}
    public = {"v%d" % f: (all(str(c["address_class"]).endswith((".lan6", ".wan4", ".wan6")) for c in hosts[f]) if hosts[f] else None) for f in (4, 6)}
    has_srflx = {"v%d" % f: any(c["type"] == "srflx" and c["family"] == f for c in found) for f in (4, 6)}
    return {"permission": False, "gathering": gathering, "candidates": found, "get_user_media": None,
            "relations": {"srflx_matches_host": srflx or [], "host_udp_ports_consecutive": consecutive, "host_is_public": public, "has_srflx": has_srflx}}


def candidate(kind: str, family: Optional[int], address_class: str, protocol: str = "udp") -> Dict[str, Any]:
    return {"type": kind, "protocol": protocol, "family": family, "port": 50000, "related_port": None, "address_class": address_class}


def record(visits: Optional[List[Dict[str, Any]]] = None, rtc: Any = None, session: Any = None, launch_ok: bool = True) -> Dict[str, Any]:
    return {"side": "ours", "case": "x", "launch": {"ok": launch_ok, "error": None if launch_ok else {"class": "GeoTimezoneError", "message": "refused"}}, "visits": visits or [],
            "webrtc": rtc, "session": session, "errors": [], "prefs_that_differ": {}}


def lab_rows(rec: Dict[str, Any], types: Sequence[str] = ("A", "AAAA")) -> List[Dict[str, Any]]:
    """The questions a real run puts to the names of its destinations: one for each of ``types`` (the address records) for the name of each destination of ``m.HTTPS_DESTINATIONS`` that the record visited."""
    visited = {v["dest"] for v in rec.get("visits") or [] if v.get("outcome") == "ok"}
    return [{"name": m.destination_host(dest), "type": kind} for dest in m.HTTPS_DESTINATIONS if dest in visited for kind in types]


def run(rec: Dict[str, Any], declared: Optional[str] = None, **logs: Any) -> m.RunData:
    """A run as the lab leaves it: the DNS and the DoH logs hold the address questions of the destinations visited (a run with no question at all for a name it reached is ``https_rr`` not measured), unless the test gives them."""
    logs.setdefault("dns_log", lab_rows(rec))
    logs.setdefault("doh_log", lab_rows(rec))
    return m.RunData(rec, declared, **logs)


def declared(v6: int) -> str:
    return "v4=%s;v6=%d;p6=%s" % (lab.v4(192, 168, 1, 2), v6, "")


# ---------------------------------------------------------------------------------------------------------------------------------------------- the catalogue

def test_every_cell_has_an_id_of_its_own_and_what_it_is_compared_with():
    assert len(IDS) == len(set(IDS))
    for cell in m.cells_catalogue():
        assert cell.executor == m.EXECUTOR_CONTEXT or cell.ref_family is not None, "%s has no reference: a cell is compared with retail" % cell.id
        assert cell.workload in m.WORKLOADS
        for ref in cell.references + (m.DIAGNOSTICS if cell.id == IDS[0] else ()):
            assert ref.workload in m.WORKLOADS and ref.net in {c.label for c in lab.CLIENTS}, "%s: the reference %s is not in the plan" % (cell.id, ref.id)


@pytest.mark.parametrize("kind, policy, udp, family, udp_reference", [
    ("http", "v4", None, "cli4", "cli46u"), ("http", "v6", None, "cli6", "cli46u"), ("http", "v6first", None, "cli46", "cli46u"), ("https", "v4first", None, "cli46", "cli46u"),
    ("socks5", "v4", "both", "cli4", None), ("socks5", "v6", "both", "cli6", None), ("socks5", "v6first", "both", "cli46", None), ("socks5", "v4first", "both", "cli46", None),
    ("socks5", "v4", "v4", "cli4", None), ("socks5", "v6", "v4", "cli6", "cli46u"), ("socks5", "v6first", "v4", "cli46", "cli46u"),
    ("socks5", "v4", "none", "cli4", "cli46u"), ("socks5", "v6first", "none", "cli46", "cli46u"),
    ("socks4", "v4", None, "cli4", "cli46u"), ("socks4", "v6first", None, "cli4", "cli46u"), ("socks4", "v4first", None, "cli4", "cli46u"),
])
def test_the_reference_of_a_road_is_the_network_that_has_its_exit_and_its_udp(kind, policy, udp, family, udp_reference):
    family_ref, udp_ref = m.road_references(m.road(kind, policy, udp))
    assert family_ref == m.Reference(family, "standard")
    assert udp_ref == (m.Reference(udp_reference, "standard") if udp_reference else None)


def test_socks4_with_an_exit_that_has_only_ipv6_is_read_against_retail_through_the_same_proxy():
    r = m.road("socks4", "v6")
    family_ref, udp_ref = m.road_references(r)
    assert family_ref == m.Reference("clipx", "standard", road=r) and udp_ref is None
    assert m.Reference("clipx", "standard", road=r).id.startswith("clipx/socks4-v6/")


@pytest.mark.parametrize("kind, policy, udp, expected", [
    ("socks4", "v6", None, False), ("socks4", "v6first", None, False), ("socks4", "v4", None, False),
    ("http", "v6", None, True), ("https", "v6first", None, True), ("socks5", "v4", "both", False), ("socks5", "v6", "none", True), ("socks5", "v4first", "v4", True),
])
def test_the_v6_a_road_must_declare_is_one_if_and_only_if_the_reference_has_ipv6_and_the_road_carries_it(kind, policy, udp, expected):
    r = m.road(kind, policy, udp)
    assert m.road_expects_v6(r, m.road_references(r)[0]) is expected
    assert [c.expect_v6 for c in m.cells_catalogue() if c.id == "proxy-" + r.name] == [expected]


def test_the_direct_cells_expect_v6_where_the_network_has_it():
    assert {c.id: c.expect_v6 for c in m.cells_catalogue() if c.group == "direct"} == {"direct-cli4": False, "direct-cli6": None, "direct-cli46": True, "direct-cli46u": True}


def test_each_kind_of_proxy_is_under_each_of_the_four_exit_policies():
    found = {(c.road.kind, c.road.udp, c.road.policy) for c in m.cells_catalogue() if c.group == "proxy" and c.road is not None}
    assert len(found) == 24
    for kind, udp in m.ROAD_KINDS:
        assert {p for k, u, p in found if k == kind and u == m.road(kind, "v4", udp).udp} == set(proxies.POLICIES)


@pytest.mark.parametrize("cell", m.cells_catalogue(), ids=IDS)
def test_the_case_file_of_ours_is_one_the_executor_reads(cell):
    case = m.build_case(cell, fake_ports(), "ca.pem", "geoip.mmdb")
    parsed = cells.parse_case(case, cell.side)
    assert parsed["name"] == cell.id and parsed["seed"] == m.SEED and parsed["ca_bundle"] == "ca.pem" and parsed["geoip_mmdb"] == "geoip.mmdb"
    assert (parsed["road"]["kind"] == cells.ROAD_DIRECT) == (cell.road is None)
    assert [c["name"] for c in parsed["contexts"]] == [c.name for c in cell.contexts]
    uses_a_proxy = cell.road is not None or bool(cell.contexts)
    assert (parsed["prefs"].get("network.trr.uri") is not None) == uses_a_proxy, "the DoH of the lab belongs in the prefs of ours where, and only where, a proxy is used"


@pytest.mark.parametrize("ref", m.references_of(list(m.cells_catalogue())), ids=lambda r: r.id)
def test_the_case_file_of_a_retail_reference_is_one_the_executor_reads(ref):
    parsed = cells.parse_case(m.build_reference_case(ref, fake_ports(), "lab-trust.pem"), "retail")
    assert parsed["declaration"] is None and parsed["contexts"] == [] and "network.trr.uri" not in parsed["prefs"]
    assert parsed["ca_bundle"] == "lab-trust.pem", "every retail run imports the authority of the lab: the executor reads it from the case"
    assert parsed["webrtc"] is None or parsed["webrtc"]["stun_port"] == STUN_PORT


def test_the_workloads_that_need_webrtc_ask_for_the_permission_or_not_as_their_name_says():
    assert m.WORKLOADS["standard"]["webrtc"]["permission"] is False and m.WORKLOADS["permission"]["webrtc"]["permission"] is True
    assert m.WORKLOADS["standard"]["destinations"][0] == "dual", "the dual name is visited first: the ATYP check reads the first connection"
    assert cells.HINT_DESTINATION in m.WORKLOADS["standard"]["destinations"] and m.WORKLOADS["standard"]["h3_visits"] > 0


def test_the_configs_make_every_road_of_the_catalogue_once_and_what_each_kind_needs():
    configs = m.proxy_configs(m.WHERE_PX, FAKE_HOST, ("cert.pem", "key.pem")) + m.proxy_configs(m.WHERE_CTX, FAKE_HOST, ("cert.pem", "key.pem"))
    assert sorted(c["name"] for c in configs) == sorted(r.name for r in m.all_roads())
    for config in configs:
        parsed = proxies.ProxyConfig.from_dict(config)
        assert parsed.port == 0 and (parsed.kind == "https") == (parsed.cert is not None)
        assert (parsed.kind == "socks5") == ("udp" in config)
    with pytest.raises(ValueError, match="certificate"):
        m.proxy_configs(m.WHERE_PX, FAKE_HOST, None)
    assert {r.where for r in m.all_roads()} == {m.WHERE_PX, m.WHERE_CTX}


def test_the_declaration_a_case_forces_is_the_one_the_engine_reads():
    on, off = m.declaration_text("cli46", True, engine=m.ENGINE_WITHOUT_P6 - 1), m.declaration_text("cli46", False, engine=m.ENGINE_WITHOUT_P6 - 1)
    assert on.endswith(";p6=3000:651:46::/64") and on.startswith("v4=%s;v6=1;" % lab.client("cli46").v4.client)
    assert off.endswith(";v6=0;p6=") and m.declared_v6(on) == 1 and m.declared_v6(off) == 0 and m.declared_v6(None) is None and m.declared_v6("nothing") is None


def test_the_declaration_of_the_engine_74_has_two_fields_and_no_p6_and_the_engine_73_keeps_its_third():
    home = lab.client("cli46").v4.client
    for engine in (m.ENGINE_WITHOUT_P6, m.ENGINE_WITHOUT_P6 + 1):
        assert m.declaration_text("cli46", True, engine=engine) == "v4=%s;v6=1" % home
        assert m.declaration_text("cli46", False, engine=engine) == "v4=%s;v6=0" % home
        assert m.declared_v6(m.declaration_text("cli46", True, engine=engine)) == 1 and m.declared_v6(m.declaration_text("cli46", False, engine=engine)) == 0
    for engine in (m.ENGINE_WITHOUT_P6 - 1, 73):
        assert m.declaration_text("cli46", True, engine=engine) == "v4=%s;v6=1;p6=3000:651:46::/64" % home
        assert m.declaration_text("cli46", False, engine=engine) == "v4=%s;v6=0;p6=" % home


def test_the_engine_of_a_declaration_is_the_number_of_the_tag_of_the_active_seal():
    from invisible_core import seal

    number = engine_number_of_tag(seal.active_seal().tag)
    assert number is not None and m.engine_number() == number and m.engine_number() > 0
    assert m.declaration_text("cli46", True) == m.declaration_text("cli46", True, engine=m.engine_number())
    assert m.declaration_text("cli46", False) == m.declaration_text("cli46", False, engine=m.engine_number())
    forced = [c for c in m.cells_catalogue() if c.declaration is not None]
    assert forced and all(c.declaration.startswith("v4=") and (";p6=" in c.declaration) == (m.engine_number() < m.ENGINE_WITHOUT_P6) for c in forced)


PLATFORMS = ("linux", "windows")


def runs_on(platform: str) -> List[str]:
    return [c.id for c in m.cells_catalogue() if m.perimeter(c, platform).runs]


def test_a_part_is_written_as_i_of_n():
    assert m.parse_part(None) == (1, 1) and m.parse_part("2/3") == (2, 3)
    for bad in ("0/3", "4/3", "x", "1/", "1of3"):
        with pytest.raises(ValueError, match="DUALSTACK_PART"):
            m.parse_part(bad)


@pytest.mark.parametrize("platform", PLATFORMS)
def test_the_parts_of_the_catalogue_are_disjoint_complete_and_the_same_every_time(platform):
    everything = m.cells_catalogue()
    for total in range(1, 13):
        parts = m.plan_parts(everything, total, platform)
        assert [p.index for p in parts] == list(range(1, total + 1))
        found = [c.id for p in parts for c in p.cells]
        assert len(found) == len(set(found)), "a cell is in two parts (%d parts)" % total
        assert sorted(found) == sorted(runs_on(platform)), "the parts together are not the cells that run on %s (%d parts)" % (platform, total)
        assert m.plan_parts(everything, total, platform) == parts, "another call gave another division"
        for index, part in enumerate(parts, 1):
            assert m.select_cells(everything, (index, total), platform) == list(part.cells)
            assert [c.id for c in part.cells] == sorted((c.id for c in part.cells), key=IDS.index), "the cells of a part are in the order of the catalogue"
        assert [p.diagnostics for p in parts].count(True) == 1, "the diagnoses are run by one part, not by each (%d parts)" % total


@pytest.mark.parametrize("platform", PLATFORMS)
def test_a_part_runs_each_reference_its_cells_need_once_and_no_other(platform):
    for total in (1, 4, 7):
        for part in m.plan_parts(m.cells_catalogue(), total, platform):
            needed = [r for c in part.cells for r in m.needed_references(c, m.perimeter(c, platform))]
            assert list(part.references) == list(dict.fromkeys(needed))
            assert part.browser_runs == len(part.cells) + len(part.references) + (len(m.diagnosis_runs()) if part.diagnostics else 0)


def test_windows_does_not_count_the_cells_it_does_not_run_nor_the_udp_references_it_does_not_read():
    everything = m.cells_catalogue()
    (only,) = m.plan_parts(everything, 1, "windows")
    assert [c.id for c in only.cells] == runs_on("windows") and "direct-cli4" not in [c.id for c in only.cells]
    assert m.Reference("cli46u", "standard") not in only.references, "proxy-http-v6first runs on Windows without its UDP slot: its reference of the UDP is not run"
    (linux,) = m.plan_parts(everything, 1, "linux")
    assert len(linux.cells) == len(everything) and m.Reference("cli46u", "standard") in linux.references


@pytest.mark.parametrize("platform", PLATFORMS)
def test_the_division_does_not_depend_on_the_hash_seed_of_the_process(platform):
    out = [subprocess.run([sys.executable, str(HERE / "_dualstack_matrix.py"), "plan", "--parts", "7", "--platform", platform], capture_output=True, text=True, check=True,
                          env={**os.environ, "PYTHONHASHSEED": seed}).stdout for seed in ("0", "1", "12345")]
    assert out[0] == out[1] == out[2] and out[0].startswith("part 1/7 (%s)" % platform)


def test_the_cost_of_a_part_is_a_count_of_visits_and_of_starts_of_a_browser():
    assert m.START_VISITS == 4
    with_udp, without_udp = m.Reference("cli46", "standard"), m.Reference("cli46u", "standard")
    assert m.run_visits("standard", with_udp) == (len(lab.DESTINATIONS) + 1) * (1 + m.H3_VISITS), "each destination: the first visit and the extra ones while it is not HTTP/3"
    assert m.run_visits("standard", without_udp) == len(lab.DESTINATIONS) + 1 and m.run_visits("standard", None) == len(lab.DESTINATIONS) + 1, "no UDP to the site: one visit each"
    assert m.run_visits("contexts", None, m.EXECUTOR_CELLS, m.cell_by_id("context-a").contexts) == 2 and m.run_visits("plain", None, m.EXECUTOR_PLAIN) == 1 and m.run_visits("preconnect", None, m.EXECUTOR_PRECONNECT) == 2
    cell = Cell_("only", ref=m.Reference("cli46", "dual-only"))
    part = m.PartPlan(1, (cell,), (cell.ref_family,))
    assert (part.browser_runs, part.visits, part.cost) == (2, 2, 2 + 2 * m.START_VISITS), "one run of ours and one of retail, one visit each"
    assert m.PartPlan(1, (cell,), (cell.ref_family,), True).browser_runs == 2 + len(m.diagnosis_runs())


def Cell_(cell_id: str, ref: Optional[m.Reference], workload: str = "dual-only") -> m.Cell:
    return m.Cell(cell_id, "synthetic", "cli46", workload=workload, ref_family=ref)


def test_cells_that_ask_the_same_reference_are_in_the_same_part_when_the_cost_allows():
    """A small catalogue: two cells of one reference and two of another: with two parts each pair stays together (a reference is run once, not twice)."""
    a, b = m.Reference("cli46", "standard"), m.Reference("cli4", "standard")
    synthetic = [Cell_("a1", a, "standard"), Cell_("a2", a, "standard"), Cell_("b1", b, "standard"), Cell_("b2", b, "standard")]
    first, second = m.plan_parts(synthetic, 2, "linux")
    assert sorted(c.id for c in first.cells) != sorted(c.id for c in second.cells)
    for part in (first, second):
        assert sorted(c.id for c in part.cells) in (["a1", "a2"], ["b1", "b2"]) and len(part.references) == 1
    assert sorted(c.id for c in first.cells + second.cells) == ["a1", "a2", "b1", "b2"]
    (single,) = m.plan_parts(synthetic, 1, "linux")
    assert [c.id for c in single.cells] == ["a1", "a2", "b1", "b2"] and set(single.references) == {a, b}


def test_a_group_that_costs_more_than_the_mean_is_cut_and_the_pieces_go_to_other_parts():
    a = m.Reference("cli46", "standard")
    synthetic = [Cell_("a%d" % n, a, "standard") for n in range(6)] + [Cell_("lone", m.Reference("cli4", "standard"), "standard")]
    parts = m.plan_parts(synthetic, 3, "linux")
    assert sorted(c.id for p in parts for c in p.cells) == sorted(c.id for c in synthetic)
    assert all(p.cells for p in parts), "no part is left empty while one holds a group that costs more than the mean"
    assert max(p.cost for p in parts) < m.plan_parts(synthetic, 1, "linux")[0].cost


def test_the_plan_command_prints_every_part_and_the_total(capsys):
    assert m.main(["plan", "--parts", "3", "--platform", "windows"]) == 0
    text = capsys.readouterr().out
    assert [line.split(":")[0] for line in text.splitlines() if line.startswith("part ")] == ["part %d/3 (windows)" % n for n in (1, 2, 3)]
    assert "total (windows, 3 parts)" in text and "browser_runs=" in text and "max_visits=" in text and "cost=" in text
    with pytest.raises(ValueError, match="at least 1"):
        m.plan_parts(m.cells_catalogue(), 0)


# ---------------------------------------------------------------------------------------------------------------------------------------------- where UDP reaches the site

def expected_quic_road(udp: Optional[m.Reference]) -> bool:
    """The rule from its definition: the network of the reference that carries what travels over UDP is a network of the lab that carries UDP, and it is not the retail through a proxy."""
    return udp is not None and udp.net in m.UDP_NETWORKS and udp.road is None


@pytest.mark.parametrize("cell", m.cells_catalogue(), ids=IDS)
def test_the_case_of_each_cell_says_whether_udp_reaches_the_site_by_the_network_of_its_udp_reference(cell):
    udp = cell.ref_udp if cell.ref_udp is not None else cell.ref_family
    case = m.build_case(cell, fake_ports(), "ca.pem", "geoip.mmdb")
    assert case["quic_road"] is expected_quic_road(udp)
    assert cells.parse_case(case, cell.side)["quic_road"] is case["quic_road"]


@pytest.mark.parametrize("ref", m.references_of(list(m.cells_catalogue())) + [d.reference for d in m.PROXY_DIAGNOSES], ids=lambda r: r.id)
def test_the_case_of_each_reference_says_whether_udp_reaches_the_site(ref):
    case = m.build_reference_case(ref, fake_ports(), "lab-trust.pem")
    assert case["quic_road"] is (ref.net in m.UDP_NETWORKS and ref.road is None)
    assert cells.parse_case(case, "retail")["quic_road"] is case["quic_road"]


def planned_visits(case: Dict[str, Any]) -> int:
    """The visits a case file asks for, read from the file: each destination of it (and of its contexts) once, and ``h3_visits`` more."""
    listed = len(case["destinations"]) + sum(len(c["destinations"]) for c in case.get("contexts", []))
    return listed * (1 + case["h3_visits"])


@pytest.mark.parametrize("cell", m.cells_catalogue(), ids=IDS)
def test_a_cell_gets_the_extra_visits_of_its_workload_only_where_udp_reaches_the_site(cell):
    udp = cell.ref_udp if cell.ref_udp is not None else cell.ref_family
    case = m.build_case(cell, fake_ports(), "ca.pem", "geoip.mmdb")
    reaches = udp is not None and udp.net in m.UDP_NETWORKS and udp.road is None
    assert case["h3_visits"] == (m.WORKLOADS[cell.workload]["h3_visits"] if reaches else 0)
    assert m.run_visits(cell.workload, cell.udp_reference, cell.executor, cell.contexts) == planned_visits(case) + m.EXECUTOR_VISITS.get(cell.executor, 0), "the plan counts the visits the case makes"


@pytest.mark.parametrize("ref", m.references_of(list(m.cells_catalogue())) + [d.reference for d in m.PROXY_DIAGNOSES], ids=lambda r: r.id)
def test_a_reference_gets_the_extra_visits_of_its_workload_only_where_udp_reaches_the_site(ref):
    case = m.build_reference_case(ref, fake_ports(), "lab-trust.pem")
    reaches = ref.net in m.UDP_NETWORKS and ref.road is None
    assert case["h3_visits"] == (m.WORKLOADS[ref.workload]["h3_visits"] if reaches else 0)
    assert m.run_visits(ref.workload, ref, ref.executor) == planned_visits(case) + m.EXECUTOR_VISITS.get(ref.executor, 0)


def test_the_cost_of_a_part_counts_the_visits_of_the_cases_it_makes():
    """A part's visits are the sum, over its cells, its references and the diagnoses, of the visits the case files of those runs ask for."""
    for part in m.plan_parts(m.cells_catalogue(), 5, "linux"):
        want = [planned_visits(m.build_case(c, fake_ports(), "ca.pem", "g.mmdb")) + m.EXECUTOR_VISITS.get(c.executor, 0) for c in part.cells]
        want += [planned_visits(m.build_reference_case(r, fake_ports(), "t.pem")) + m.EXECUTOR_VISITS.get(r.executor, 0) for r in part.references]
        if part.diagnostics:
            want += [planned_visits(m.build_reference_case(r, fake_ports(), "t.pem")) for r in m.DIAGNOSTICS]
            want += [planned_visits(case) for d in m.PROXY_DIAGNOSES for case in (m.build_case(d.cell, fake_ports(), "ca.pem", "g.mmdb"), m.build_reference_case(d.reference, fake_ports(), "t.pem"))]
        assert part.runs == want


@pytest.mark.parametrize("cell_id, wait", [
    ("direct-cli4", True), ("direct-cli46", True), ("direct-cli46u", False),
    ("proxy-socks5-both-v6first", True), ("proxy-socks5-both-v4", True), ("proxy-socks5-v4-v4", True),
    ("proxy-socks5-none-v4", False), ("proxy-socks5-v4-v6first", False), ("proxy-http-v4", False), ("proxy-https-v6first", False), ("proxy-socks4-v4", False), ("proxy-socks4-v6", False),
])
def test_the_wait_for_quic_is_for_the_networks_that_carry_udp_and_not_for_a_proxy_without_it_or_cli46u(cell_id, wait):
    assert m.build_case(m.cell_by_id(cell_id), fake_ports(), "ca.pem", "geoip.mmdb")["quic_road"] is wait


def test_the_references_of_the_selected_cells_are_made_once_and_the_diagnosis_last():
    found = m.references_of(list(m.cells_catalogue()))
    assert len(found) == len(set(found)) and found[-len(m.DIAGNOSTICS):] == list(m.DIAGNOSTICS)
    assert m.Reference("cli46", "standard") in found and m.Reference("cli46u", "standard") in found


# ---------------------------------------------------------------------------------------------------------------------------------------------- Windows' perimeter

def test_linux_runs_everything_and_windows_says_why_for_what_it_does_not():
    for cell in m.cells_catalogue():
        assert m.perimeter(cell, "linux") == m.Perimeter()
        windows = m.perimeter(cell, "windows")
        assert windows.runs or windows.why_os, "%s does not run on Windows and says nothing" % cell.id
        for key, why, cost in windows.why_os:
            assert key in lab.WINDOWS_WHY_OS and why == lab.WINDOWS_WHY_OS[key][0] and cost == lab.WINDOWS_WHY_OS[key][1]


@pytest.mark.parametrize("cell_id, runs, skip, keys", [
    ("direct-cli46", True, (), ()),
    ("direct-cli4", False, (), ("home with NAT44",)),
    ("direct-cli6", False, (), ("direct IPv6 only",)),
    ("direct-cli46u", False, (), ("dual-stack network that filters UDP",)),
    ("proxy-socks5-both-v6first", True, (), ()),
    ("proxy-http-v6first", True, (m.UDP,), ("dual-stack network that filters UDP",)),
    ("proxy-http-v4", False, (), ("home with NAT44",)),
    ("proxy-socks4-v6", True, (), ()),
    ("context-a", False, (), ("proxies with an exit of their own, reached from a home", "home with NAT44")),
    ("e1e-permission-no-udp", False, (), ("dual-stack network that filters UDP",)),
    ("e4-v6off", False, (), ("home with NAT44",)),
])
def test_the_perimeter_of_windows_for_some_cells(cell_id, runs, skip, keys):
    perimeter = m.perimeter(m.cell_by_id(cell_id), "windows")
    assert (perimeter.runs, perimeter.skip_slots, tuple(k for k, _w, _c in perimeter.why_os)) == (runs, skip, keys)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the readings

def test_an_outcome_is_a_class_a_family_and_a_protocol():
    rec = record([visit("dual", 6), visit("v6only", outcome="error:dnsNotFound"), visit("v4only", outcome="unmeasured"), visit("lit4", 4, "h2"), visit("lit4", 4, "h3", n=2)])
    got = m.readings(rec)
    assert got["tcp.dual"] == "ok/6/h2" and got["tcp.v6only"] == "error" and got["tcp.v4only"] == m.UNMEASURED
    assert got["h3.dual"] == "no-h3" and got["h3.v6only"] == "n/a" and got["h3.v4only"] == m.UNMEASURED and got["h3.lit4"] == "h3/4"
    assert m.readings(rec, dests=["lit6"]) == {"tcp.lit6": m.UNMEASURED, "h3.lit6": m.UNMEASURED}


def test_two_error_pages_with_other_codes_are_the_same_outcome():
    assert m.readings(record([visit("dual", outcome="error:proxyConnectFailure")]))["tcp.dual"] == m.readings(record([visit("dual", outcome="error:dnsNotFound")]))["tcp.dual"] == "error"


def test_the_family_of_tcp_and_of_quic_are_read_apart_and_together():
    rec = record([visit("h3hint", 4, "h2"), visit("h3hint", 6, "h3", n=2)])
    got = m.readings(rec, sync=True)
    assert got["tcp.h3hint"] == "ok/4" and got["h3.h3hint"] == "h3/6" and got["h3.sync.h3hint"] == "tcp=4,quic=6", "a destination that has an HTTPS record reads the outcome and the family of its first visit, never its protocol"
    assert m.readings(record([visit("dual", 4, "h2")]))["tcp.dual"] == "ok/4/h2", "a destination with no HTTPS record keeps the protocol in its reading"
    assert m.readings(record([visit("h3hint", 6, "h2"), visit("h3hint", 6, "h3", n=2)]), sync=True)["h3.sync.h3hint"] == "same"
    assert m.readings(record([visit("h3hint", 6, "h2")]), sync=True)["h3.sync.h3hint"] == "no-h3"
    assert m.slot_of("h3.sync.h3hint") == m.UDP and m.slot_of("webrtc.reflexive") == m.UDP and m.slot_of("tcp.dual") == m.FAMILY and m.slot_of("webrtc.host") == m.FAMILY
    assert m.slot_of("webrtc.relation.srflx") == m.UDP and m.slot_of("webrtc.relation.host") == m.FAMILY, "the server-reflexive relation travels over UDP, the host relation is the machine's"


def test_what_a_page_can_tell_of_a_candidate_is_its_type_family_and_the_kind_of_address():
    assert [m.role_of(c) for c in ("mdns", "private", "cli46.lan4", "cli46.lan6", "rt46.wan4", "px.wan6", "other")] == ["mdns", "private", "private", "public", "public", "public", "public"]
    got = m.webrtc_columns(webrtc([candidate("host", None, "mdns"), candidate("host", None, "mdns"), candidate("srflx", 4, "rt4.wan4")],
                                  [{"family": 4, "protocol": "udp", "matches_host": False}], consecutive=True))
    assert got == {"webrtc.host": "host/udp/-/mdns|host/udp/-/mdns|rel:ports_consecutive=True", "webrtc.reflexive": "rel:srflx/4/udp/matches_host=False|srflx/udp/4/public",
                   "webrtc.relation.host": "host4=none|host6=none", "webrtc.relation.srflx": "srflx4=yes|srflx6=no"}
    assert m.webrtc_columns(None) == {} and m.webrtc_columns(webrtc(gathering="gathering")) == {"webrtc.host": m.UNMEASURED, "webrtc.reflexive": m.UNMEASURED, "webrtc.relation.host": m.UNMEASURED, "webrtc.relation.srflx": m.UNMEASURED}
    assert m.webrtc_columns(webrtc())["webrtc.reflexive"] == "none"


def test_tokens_are_compared_as_a_multiset():
    assert m.token_diff("a|a|b", "a|b|c") == ["+a", "-c"] and m.token_diff("a|b", "a|b") == []


# ---------------------------------------------------------------------------------------------------------------------------------------------- the comparison

def test_a_column_that_agrees_is_no_difference_and_one_that_does_not_is_written_the_same_way_every_time():
    assert m.compare({"tcp.dual": "ok/6/h2"}, {"tcp.dual": "ok/6/h2"}, {}) == ([], [])
    differences, broken = m.compare({"tcp.dual": "ok/4/h2"}, {"tcp.dual": "ok/6/h2"}, {})
    assert broken == [] and [(d.column, d.signature, d.unmeasured) for d in differences] == [("tcp.dual", "tcp.dual ours=ok/4/h2 retail=ok/6/h2", False)]


def test_an_absence_is_not_an_agreement():
    differences, _ = m.compare({"tcp.dual": "ok/4/h2"}, {"tcp.dual": "ok/4/h2", "tcp.lit6": "ok/6/h2"}, {})
    assert [d.signature for d in differences] == ["tcp.lit6 ours=absent retail=ok/6/h2"]
    differences, _ = m.compare({"tcp.lit6": "ok/6/h2"}, {}, {})
    assert [d.signature for d in differences] == ["tcp.lit6 ours=ok/6/h2 retail=absent"]


def test_a_value_ours_did_not_measure_is_a_difference_and_one_retail_did_not_measure_is_a_broken_control():
    differences, broken = m.compare({"tcp.dual": m.UNMEASURED, "tcp.lit4": "ok/4/h2"}, {"tcp.dual": "ok/6/h2", "tcp.lit4": m.UNMEASURED}, {})
    assert [(d.column, d.unmeasured) for d in differences] == [("tcp.dual", True)] and broken == ["tcp.lit4"]


def test_each_column_is_read_against_the_reference_of_its_slot_and_a_skipped_slot_is_not_read():
    family, udp = {"tcp.dual": "ok/6/h2", "h3.dual": "h3/6"}, {"tcp.dual": "ok/4/h2", "h3.dual": "no-h3"}
    ours = {"tcp.dual": "ok/6/h2", "h3.dual": "no-h3"}
    assert m.compare(ours, family, udp) == ([], [])
    differences, _ = m.compare(ours, family, family)
    assert [d.column for d in differences] == ["h3.dual"]
    assert m.compare(ours, family, family, skip=(m.UDP,)) == ([], [])


def test_e1_with_the_permission_is_one_extra_reflexive_candidate_over_ipv6():
    retail = record(rtc=webrtc([candidate("host", 4, "cli46.lan4"), candidate("host", 6, "cli46.lan6"), candidate("srflx", 4, "rt46.wan4")],
                               [{"family": 4, "protocol": "udp", "matches_host": False}]))
    ours = record(rtc=webrtc([candidate("host", 4, "private"), candidate("host", 6, "other"), candidate("srflx", 4, "rt46.wan4"), candidate("srflx", 6, "cli46.lan6")],
                             [{"family": 4, "protocol": "udp", "matches_host": False}, {"family": 6, "protocol": "udp", "matches_host": False}]))
    differences, _ = m.compare(m.readings(ours, dests=[]), m.readings(retail, dests=[]), m.readings(retail, dests=[]))
    assert [d.signature for d in differences] == ["webrtc.reflexive +rel:srflx/6/udp/matches_host=False +srflx/udp/6/public", "webrtc.relation.host +host6=other -host6=public", "webrtc.relation.srflx -srflx6=no +srflx6=yes"]


def test_a_host_candidate_at_another_address_is_seen_by_the_relation_when_the_shape_is_the_same():
    """The shape (type, protocol, family, role) of ours and retail's candidates is the same; only the address of the IPv6 host differs from the public one. The old columns cannot see it."""
    retail = record(rtc=webrtc([candidate("host", 4, "cli46.lan4"), candidate("host", 6, "cli46.lan6"), candidate("srflx", 4, "rt46.wan4")], [{"family": 4, "protocol": "udp", "matches_host": False}]))
    ours = record(rtc=webrtc([candidate("host", 4, "private"), candidate("host", 6, "other"), candidate("srflx", 4, "rt46.wan4")], [{"family": 4, "protocol": "udp", "matches_host": False}]))
    got_ours, got_retail = m.readings(ours, dests=[]), m.readings(retail, dests=[])
    assert got_ours["webrtc.host"] == got_retail["webrtc.host"] and got_ours["webrtc.reflexive"] == got_retail["webrtc.reflexive"], "the shape of the candidates agrees"
    assert (got_retail["webrtc.relation.host"], got_retail["webrtc.relation.srflx"]) == ("host4=other|host6=public", "srflx4=yes|srflx6=no")
    assert (got_ours["webrtc.relation.host"], got_ours["webrtc.relation.srflx"]) == ("host4=other|host6=other", "srflx4=yes|srflx6=no")
    differences, _ = m.compare(got_ours, got_retail, got_retail)
    assert [d.signature for d in differences] == ["webrtc.relation.host +host6=other -host6=public"]
    assert m.compare(got_retail, got_retail, got_retail) == ([], []), "the public host and no IPv6 server-reflexive candidate agree with retail"


def test_the_relation_has_no_port_and_no_address_and_a_record_without_it_is_unmeasured():
    columns = m.webrtc_columns(webrtc([candidate("host", 6, "cli46.lan6"), candidate("srflx", 6, "cli46.lan6")]))
    got = columns["webrtc.relation.host"] + "|" + columns["webrtc.relation.srflx"]
    assert got == "host4=none|host6=public|srflx4=no|srflx6=yes" and not any(ch.isdigit() for ch in got.replace("host4", "").replace("host6", "").replace("srflx4", "").replace("srflx6", ""))
    old = webrtc([candidate("host", 6, "cli46.lan6")])
    old["relations"] = {"srflx_matches_host": [], "host_udp_ports_consecutive": None}
    unmeasured = m.webrtc_columns(old)
    assert unmeasured["webrtc.relation.host"] == unmeasured["webrtc.relation.srflx"] == m.UNMEASURED, "a record that does not carry the relations is not an agreement"


def test_e1e_with_no_udp_is_the_missing_ipv6_host_candidate():
    retail = record(rtc=webrtc([candidate("host", 4, "cli46u.lan4"), candidate("host", 6, "cli46u.lan6")]))
    ours = record(rtc=webrtc([candidate("host", 4, "private")]))
    differences, _ = m.compare(m.readings(ours, dests=[]), m.readings(retail, dests=[]), m.readings(retail, dests=[]))
    assert [d.signature for d in differences] == ["webrtc.host -host/udp/6/public", "webrtc.relation.host +host6=none -host6=public"]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the checks beside the columns

def test_the_v6_the_core_wrote_is_read_from_the_environment_and_judged_by_the_road():
    assert m.check_declaration(True, declared(1)) is None and m.check_declaration(False, declared(0)) is None and m.check_declaration(None, None) is None
    assert m.check_declaration(True, declared(0)).signature == "declaration.v6 ours=0 expected=1"
    assert m.check_declaration(False, declared(1)).signature == "declaration.v6 ours=1 expected=0"
    missing = m.check_declaration(True, None)
    assert missing is not None and missing.unmeasured, "no declaration seen is not a pass"


def test_the_atyp_of_the_dual_visit_has_the_family_the_cores_own_requests_arrived_by():
    site = SITE_PORT
    connect = lambda atyp, outcome="ok", port=site: {"command": "CONNECT", "port": port, "atyp": atyp, "outcome": outcome}      # noqa: E731
    echo = lambda *families: [{"service": "echo", "family": f, "host": "icanhazip.com"} for f in families]      # noqa: E731
    assert m.check_atyp([connect(4)], site, echo(6)) is None
    assert m.check_atyp([connect(1)], site, echo(4)) is None
    assert m.check_atyp([connect(4), connect(1)], site, echo(4, 6)) is None
    assert m.check_atyp([connect(1)], site, echo(6)).signature == "atyp.family ours=4 expected=6"
    assert m.check_atyp([connect(3)], site, echo(4)).signature == "atyp.family ours=name expected=4"
    assert m.check_atyp([connect(4, "family_not_allowed"), connect(1)], site, echo(4)) is None, "the first grant is the dual visit: a refusal is not"
    assert m.check_atyp([connect(1, port=site + 1)], site, echo(4)).unmeasured and m.check_atyp([connect(1)], site, []).unmeasured


def test_the_doh_is_asked_for_a_always_and_for_aaaa_if_and_only_if_v6_is_declared():
    asked = lambda *types: [{"service": "doh", "type": t, "name": "dual.test"} for t in types]      # noqa: E731
    assert m.check_doh(asked("A", "AAAA", "HTTPS"), 1) is None and m.check_doh(asked("A", "A", "HTTPS"), 0) is None
    assert m.check_doh(asked("A"), 1).signature == "doh.types ours=A expected=A+AAAA"
    assert m.check_doh(asked("A", "AAAA"), 0).signature == "doh.types ours=A+AAAA expected=A"
    assert m.check_doh([], 0).signature == "doh.types ours=none expected=A"
    assert m.check_doh(asked("A"), None).unmeasured


def test_the_proxy_refuses_the_v6_literal_first_and_grants_the_v4_literal_after():
    site = SITE_PORT
    log = lambda *pairs: [{"command": "CONNECT", "port": site, "atyp": a, "outcome": o} for a, o in pairs]      # noqa: E731
    assert m.check_order(log((4, "family_not_allowed"), (1, "ok")), site) is None
    assert m.check_order(log((1, "ok"), (4, "family_not_allowed")), site).signature.startswith("order.atyp ours=1:ok,4:family_not_allowed")
    assert m.check_order(log((1, "ok")), site).signature.endswith("expected=4:family_not_allowed,1:ok")
    assert m.check_order([], site).unmeasured


def test_a_connection_from_the_exit_of_the_home_over_either_family_is_a_leak():
    quiet = [{"service": "site", "client": "unknown", "family": 6, "event": "accept"}, {"service": "echo", "client": "cli46", "family": 6}, {"service": "doh", "client": "cli46", "family": 4}]
    assert m.check_leak(quiet, "cli46") is None, "only what reaches a site counts, and only from the home's own exit"
    for family in (4, 6):
        loud = [{"service": "site", "client": "cli46", "family": family, "event": "accept"}, {"service": "hint", "client": "cli46", "family": family, "event": "handshake"}]
        assert m.check_leak(loud, "cli46").signature == "leak.site ours=2 expected=0"


def test_the_proxies_of_context_a_leave_by_an_exit_the_home_does_not_have():
    assert m.WHERE_CTX == lab.CONTEXT_PROXY and {r.where for r in (m.HOME_SOCKS5_V4, m.HOME_HTTP_V4)} == {lab.CONTEXT_PROXY}
    assert not set(lab.context_proxy_exits()) & set(lab.client("cli46").seen), "a connection from the exit of the home must be told from one that left a proxy"
    assert all(lab.client_of_source(a) == "unknown" for a in lab.context_proxy_exits())


def test_the_address_the_lab_sees_of_a_client_is_the_exit_of_its_router_or_its_own_ipv6_address():
    c46 = lab.client("cli46")
    assert m.address_seen("cli46", 6) == c46.v6.client and m.address_seen("cli46", 4) == lab.router("rt46").wan4.client
    assert m.address_seen("cli6", 6) == lab.client("cli6").v6.client
    with pytest.raises(ValueError, match="IPv4"):
        m.address_seen("cli6", 4)
    assert m.proxy_exit_address(4) == lab.router("px").wan4.client and m.proxy_exit_address(6) == lab.router("px").wan6.client


def test_the_database_of_the_lab_gives_the_zone_of_an_exit(tmp_path):
    import _lab_egress

    path = tmp_path / "geoip.mmdb"
    path.write_bytes(_lab_egress.lab_database_bytes())
    lookup = m.zone_reader(path)
    zones = {row[0]: row[1] for table in lab._geoip_tables() for row in table.values()}
    assert lookup(m.address_seen("cli46", 6)) == zones["PT"] and lookup(m.address_seen("cli46", 4)) == zones["DE"]
    assert lookup(m.proxy_exit_address(4)) == zones["BR"] and lookup(m.proxy_exit_address(6)) == zones["KR"]
    assert lookup(lab.SITE4) is None


def test_the_zone_ours_declares_is_the_zone_of_the_address_retail_arrived_by():
    seen = {m.address_seen("cli46", 6): "Europe/Lisbon", m.address_seen("cli46", 4): "Europe/Berlin"}
    zone_of = seen.get
    retail = record([visit("dual", 6)])
    good = record(session={"timezone": "Europe/Lisbon", "language": "pt-PT", "languages": ["pt-PT", "pt"]})
    assert m.check_zone(good, retail, "cli46", zone_of) == []
    wrong = m.check_zone(record(session={"timezone": "Europe/Berlin", "language": "de", "languages": ["de"]}), retail, "cli46", zone_of)
    assert [d.signature for d in wrong] == ["zone.timezone ours=Europe/Berlin expected=Europe/Lisbon"]
    v4 = m.check_zone(record(session={"timezone": "Europe/Berlin", "language": "de", "languages": ["de"]}), record([visit("dual", 4)]), "cli46", zone_of)
    assert v4 == []
    odd = m.check_zone(record(session={"timezone": "Europe/Lisbon", "language": "pt", "languages": ["pt-PT"]}), retail, "cli46", zone_of)
    assert [d.signature for d in odd] == ["zone.language ours=pt expected=pt-PT"]
    assert all(d.unmeasured for d in m.check_zone(record(session=None), retail, "cli46", zone_of))
    assert all(d.unmeasured for d in m.check_zone(good, record([visit("dual", outcome="error:x")]), "cli46", zone_of))


def test_the_zone_of_a_context_is_the_zone_of_the_exit_of_its_own_proxy():
    zones = {m.proxy_exit_address(6): "Asia/Seoul", m.proxy_exit_address(4): "America/Sao_Paulo"}
    both = m.CONTEXT_ROAD_DUAL
    assert m.check_context_zone({"timezone": "Asia/Seoul", "family": 6}, zones.get, both) is None
    assert m.check_context_zone({"timezone": "America/Sao_Paulo", "family": 6}, zones.get, both).signature == "zone.context ours=America/Sao_Paulo expected=Asia/Seoul"
    assert m.check_context_zone({"timezone": "Asia/Seoul", "family": None}, zones.get, both).unmeasured, "an exit with both families is known by the visit only"


def test_the_exit_of_a_context_with_one_family_is_known_when_its_visit_failed():
    """context-c: the visit of the name behind an exit that has only IPv6 ends in an error page, so the record has no family: the expected zone is still the one of the IPv6 exit of the road."""
    zones = {m.proxy_exit_address(6): "Asia/Seoul", m.proxy_exit_address(4): "America/Sao_Paulo"}
    road = m.CONTEXT_ROAD_V6
    assert m.context_exit_family(road, None) == 6 and m.context_exit_family(m.LAUNCH_ROAD, None) == 4 and m.context_exit_family(m.CONTEXT_ROAD_DUAL, None) is None
    assert m.context_exit_family(m.CONTEXT_ROAD_DUAL, 4) == 4
    failed = {"timezone": "America/Sao_Paulo", "family": None}
    assert m.check_context_zone(failed, zones.get, road).signature == "zone.context ours=America/Sao_Paulo expected=Asia/Seoul"
    assert m.check_context_zone({"timezone": "Asia/Seoul", "family": None}, zones.get, road) is None
    assert m.check_context_zone({"timezone": m.UNMEASURED, "family": None}, zones.get, road).unmeasured
    cell = m.cell_by_id("context-c")
    result = m.judge_cell(cell, run(record(), extra=failed), {}, fake_ports(), zones.get)
    assert [d.signature for d in result.differences] == ["zone.context ours=America/Sao_Paulo expected=Asia/Seoul"]


# ---------------------------------------------------------------------------------------------------------------------------------------------- one cell

def standard_visits(**families: Any) -> List[Dict[str, Any]]:
    out = []
    for dest in m.reads_of("standard"):
        out.append(visit(dest, families.get(dest, 6 if dest in ("dual", "v6only", "lit6", "h3hint") else 4)) if families.get(dest) != "error" else visit(dest, outcome="error:x"))
    return out


def standard_record(**families: Any) -> Dict[str, Any]:
    return record(standard_visits(**families), webrtc(), {"timezone": "Europe/Lisbon", "language": "pt-PT", "languages": ["pt-PT"]})


def refs_for(cell: m.Cell, rec: Dict[str, Any]) -> Dict[str, m.RunData]:
    return {r.id: run(copy.deepcopy(rec)) for r in cell.references}


def test_a_cell_that_reads_what_retail_reads_has_no_difference():
    cell = m.cell_by_id("direct-cli46")
    result = m.judge_cell(cell, run(standard_record(), declared(1)), refs_for(cell, standard_record()), fake_ports(), {m.address_seen("cli46", 6): "Europe/Lisbon"}.get)
    assert result.differences == [] and result.reference_problems == []


def test_a_cell_that_reads_ipv4_where_retail_reads_ipv6_differs_in_the_columns_and_in_the_declaration_of_the_core_of_today():
    cell = m.cell_by_id("direct-cli46")
    ours = standard_record(dual=4, h3hint=4)
    result = m.judge_cell(cell, run(ours, declared(0)), refs_for(cell, standard_record()), fake_ports(), lambda a: "Europe/Lisbon")
    assert sorted(d.signature for d in result.differences) == sorted(["declaration.v6 ours=0 expected=1", "tcp.dual ours=ok/4/h2 retail=ok/6/h2", "tcp.h3hint ours=ok/4 retail=ok/6"])


def test_a_launch_that_fails_is_one_difference_that_names_the_error_and_nothing_else():
    cell = m.cell_by_id("direct-cli46")
    result = m.judge_cell(cell, run(record(launch_ok=False)), refs_for(cell, standard_record()), fake_ports(), lambda a: None)
    assert [d.signature for d in result.differences] == ["launch ours=failed:GeoTimezoneError retail=ok"]


ECHOES = ("api.ipify.org", "icanhazip.com")
REFUSAL = ("an IPv6-only host without a proxy is not supported: the machine a session declares always has an IPv4 adapter. Use a proxy, or run on a network that has IPv4\n"
           "the IPv4 echoes asked of this exit failed (3):\n  https://api.ipify.org 0.1s connect_failed: x")


def refused(message: str = REFUSAL, cls: str = "GeoTimezoneError") -> m.RunData:
    rec = record()
    rec["launch"] = {"ok": False, "error": {"class": cls, "message": message}}
    return run(rec)


def test_a_direct_launch_on_an_exit_with_no_ipv4_must_be_refused_and_say_why_and_what_to_do():
    cell = m.cell_by_id("direct-cli6")
    assert cell.refusal and cell.checks == ("refusal",) and cell.expect_v6 is None
    judge = lambda data: [d.signature for d in m.judge_cell(cell, data, refs_for(cell, standard_record()), fake_ports(), lambda a: None, echo_names=ECHOES).differences]      # noqa: E731
    assert judge(refused()) == []
    assert judge(run(record())) == ["refusal.launch ours=launched expected=GeoTimezoneError ipv6_only_no_proxy"]
    assert judge(refused(cls="RuntimeError")) == ["refusal.launch ours=RuntimeError expected=GeoTimezoneError ipv6_only_no_proxy"]
    no_advice = judge(refused(REFUSAL.replace("Use a proxy, or ", "")))
    assert no_advice == ["refusal.message ours=without it expected=to use a proxy"]
    assert judge(refused(REFUSAL.replace("https://api.ipify.org", "<address>"))) == ["refusal.message ours=names no echo expected=the failed IPv4 echoes by name"]
    assert len(judge(refused("the geo database is missing"))) == 4


def test_with_a_proxy_that_has_only_ipv6_the_launch_is_not_refused():
    cell = m.cell_by_id("proxy-socks5-both-v6")
    assert not cell.refusal and cell.checks[0] == "declaration"
    result = m.judge_cell(cell, refused(), refs_for(cell, standard_record()), fake_ports(), lambda a: None)
    assert [d.signature for d in result.differences] == ["launch ours=failed:GeoTimezoneError retail=ok"], "a refusal behind a proxy is a difference nobody declares"


SOCKS4_REFUSAL = ("could not discover the egress IP through the proxy: nothing accepted a connection at the proxy host:port\n"
                  "tried 2 of 2 endpoint(s) in 0.0s of a 15s budget\n"
                  "  https://<address>/cdn-cgi/trace     0.00s  connect_failed: could not open a connection\n"
                  "  https://<address>/cdn-cgi/trace     0.00s  connect_failed: could not open a connection")


def test_a_launch_behind_socks4_on_an_exit_with_only_ipv6_must_be_refused_with_the_message_of_the_core():
    cell = m.cell_by_id("proxy-socks4-v6")
    assert cell.refusal and cell.checks == ("refusal",) and cell.road == m.road(m.proxies.SOCKS4, m.proxies.V6)
    assert [c.id for c in m.cells_catalogue() if c.refusal] == ["direct-cli6", "proxy-socks4-v6"]
    judge = lambda data: [d.signature for d in m.judge_cell(cell, data, refs_for(cell, standard_record()), fake_ports(), lambda a: None).differences]      # noqa: E731
    assert judge(refused(SOCKS4_REFUSAL)) == []
    assert judge(run(record())) == ["refusal.launch ours=launched expected=GeoTimezoneError"]
    assert judge(refused(SOCKS4_REFUSAL, cls="RuntimeError")) == ["refusal.launch ours=RuntimeError expected=GeoTimezoneError"]
    assert judge(refused(SOCKS4_REFUSAL.replace("through the proxy", "directly (no proxy set)"))) == ["refusal.message ours=without it expected=that the egress IP could not be discovered through the proxy"]
    assert judge(refused(SOCKS4_REFUSAL.replace("tried 2 of 2", "tried 1 of 2"))) == ["refusal.message ours=not every endpoint tried expected=every endpoint asked tried"]
    assert len(judge(refused("the geo database is missing"))) == 2
    other = m.cell_by_id("proxy-socks4-v4")
    assert not other.refusal and other.checks == ("declaration", "doh")


def test_a_reference_that_was_not_made_is_a_broken_control_and_not_a_pass():
    cell = m.cell_by_id("direct-cli46")
    result = m.judge_cell(cell, run(standard_record(), declared(1)), {}, fake_ports(), lambda a: "Europe/Lisbon")
    assert result.reference_problems == ["the retail run cli46/standard was not made"]


def test_a_cell_with_a_reference_of_the_udp_reads_its_columns_against_it():
    cell = m.cell_by_id("proxy-http-v6first")
    ours = standard_record()
    ours["visits"] = [dict(v) for v in ours["visits"]]
    refs = {"cli46/standard": run(standard_record()), "cli46u/standard": run(standard_record())}
    refs["cli46u/standard"].record["visits"] = [v for v in refs["cli46u/standard"].record["visits"]]
    result = m.judge_cell(cell, run(ours, declared(1)), refs, fake_ports(), lambda a: None)
    assert [d.signature for d in result.differences if d.column.startswith("h3.")] == []
    quic = standard_record()
    quic["visits"].append(visit("dual", 6, "h3", n=2))
    refs["cli46u/standard"] = run(quic)
    differences = m.judge_cell(cell, run(ours, declared(1)), refs, fake_ports(), lambda a: None).differences
    assert [d.signature for d in differences if d.column.startswith("h3.")] == ["h3.dual ours=no-h3 retail=h3/6"]
    skipped = m.judge_cell(cell, run(ours, declared(1)), {"cli46/standard": run(standard_record())}, fake_ports(), lambda a: None, skip=(m.UDP,))
    assert skipped.reference_problems == [] and [d for d in skipped.differences if d.column.startswith("h3.")] == []


def h3hint_record(family: Any, protocol: str = "h2", outcome: str = "ok", dest: str = "h3hint") -> Dict[str, Any]:
    """The standard record with the first visit of ``dest`` (the hint site, which has an HTTPS record, unless said otherwise) as given."""
    rec = standard_record()
    rec["visits"] = [visit(dest, family, protocol, outcome=outcome) if v["dest"] == dest else v for v in rec["visits"]]
    return rec


def tcp_h3hint(cell: m.Cell, ours: Dict[str, Any], family: Dict[str, Any], udp: Optional[Dict[str, Any]]) -> m.CellResult:
    refs = {cell.ref_family.id: run(family)}
    if cell.ref_udp is not None:
        refs[cell.ref_udp.id] = run(udp)
    return m.judge_cell(cell, run(ours, declared(0)), refs, fake_ports(), lambda a: None)


def test_the_protocol_of_the_first_visit_of_a_road_with_no_udp_is_read_against_the_reference_of_the_udp():
    """Run 48668050916: retail visits h3hint with h3 at the first visit on cli4 (QUIC reaches the site) and with h2 on cli46u and on every road with no UDP; ours behind an HTTP proxy reads h2."""
    cell = m.cell_by_id("proxy-http-v4")
    assert cell.ref_family.net == "cli4" and cell.ref_udp.net == "cli46u"
    dual = dict(dest="dual")
    result = tcp_h3hint(cell, h3hint_record(4, **dual), h3hint_record(4, "h3", **dual), h3hint_record(6, **dual))
    assert [d.signature for d in result.differences if d.column == "tcp.dual"] == [] and result.reference_problems == []
    assert result.readings_retail["tcp.dual"] == "ok/4/h2", "the outcome and the family are the families', the protocol is the UDP reference's"
    other = tcp_h3hint(cell, h3hint_record(6, **dual), h3hint_record(4, "h3", **dual), h3hint_record(6, **dual))
    assert [d.signature for d in other.differences if d.column == "tcp.dual"] == ["tcp.dual ours=ok/6/h2 retail=ok/4/h2"], "the family is still read against the families' reference"
    h3 = tcp_h3hint(cell, h3hint_record(4, "h3", **dual), h3hint_record(4, "h3", **dual), h3hint_record(6, **dual))
    assert [d.signature for d in h3.differences if d.column == "tcp.dual"] == ["tcp.dual ours=ok/4/h3 retail=ok/4/h2"], "ours reaching HTTP/3 where the road has no UDP is a difference"
    # the destination that has an HTTPS record: the outcome and the family are the families' reference's, the protocol of the first visit is reported and never a difference (a race in Firefox 159: nsHttpChannel.cpp:8343-8348)
    result = tcp_h3hint(cell, h3hint_record(4), h3hint_record(4, "h3"), h3hint_record(6))
    assert [d.signature for d in result.differences if d.column == "tcp.h3hint"] == [] and result.reference_problems == []
    assert result.readings_retail["tcp.h3hint"] == "ok/4" and result.readings_retail["protocol.h3hint"] == "h3" and result.readings_ours["protocol.h3hint"] == "h2"
    other = tcp_h3hint(cell, h3hint_record(6), h3hint_record(4, "h3"), h3hint_record(6))
    assert [d.signature for d in other.differences if d.column == "tcp.h3hint"] == ["tcp.h3hint ours=ok/6 retail=ok/4"], "the family is still read against the families' reference"
    h3 = tcp_h3hint(cell, h3hint_record(4, "h3"), h3hint_record(4, "h3"), h3hint_record(6))
    assert [d.signature for d in h3.differences if d.column == "tcp.h3hint"] == [], "ours reaching HTTP/3 at the first visit is no difference: retail's own first visit is h2 or h3 by a race"


def test_a_road_whose_udp_is_the_families_reference_keeps_reading_the_protocol_against_it():
    cell = m.cell_by_id("proxy-socks5-both-v4")
    assert cell.ref_udp is None and cell.udp_reference == cell.ref_family
    result = tcp_h3hint(cell, h3hint_record(4, dest="dual"), h3hint_record(4, "h3", dest="dual"), None)
    assert [d.signature for d in result.differences if d.column == "tcp.dual"] == ["tcp.dual ours=ok/4/h2 retail=ok/4/h3"]
    result = tcp_h3hint(cell, h3hint_record(4), h3hint_record(4, "h3"), None)
    assert [d.signature for d in result.differences if d.column == "tcp.h3hint"] == [], "the destination that has an HTTPS record does not judge the protocol of its first visit"


def test_a_first_visit_of_the_udp_reference_that_is_not_ok_leaves_the_protocol_not_measured_and_is_never_an_agreement():
    cell = m.cell_by_id("proxy-http-v4")
    result = tcp_h3hint(cell, h3hint_record(4, dest="dual"), h3hint_record(4, "h3", dest="dual"), h3hint_record(None, outcome="error:x", dest="dual"))
    assert [d.signature for d in result.differences if d.column == "tcp.dual"] == []
    assert "the retail reading tcp.dual was not measured" in result.reference_problems
    assert m.with_udp_protocol({"tcp.dual": "ok/4/h3", "tcp.v6only": "error"}, {"tcp.dual": "error", "tcp.v6only": "ok/6/h2"}) == {"tcp.dual": m.UNMEASURED, "tcp.v6only": "error"}
    assert m.with_udp_protocol({"tcp.dual": "ok/4/h3"}, {}) == {"tcp.dual": m.UNMEASURED}


def asked(*types: str, name: str = services.HINT_HOST) -> List[Dict[str, Any]]:
    """The questions of a browser to the lab's DNS (or to the DoH of the core) for ``name``, one for each type."""
    return [{"name": name, "type": kind} for kind in types]


def https_rr_of(result: m.CellResult) -> List[str]:
    return [d.signature for d in result.differences if d.column in ("https_rr.h3hint", "tcp.h3hint")]


def test_the_destinations_with_an_https_record_come_from_the_zone_of_the_lab():
    assert m.HTTPS_DESTINATIONS == ("h3hint",) and services.https_record_hosts() == frozenset({services.HINT_HOST})
    assert services.zone_records()[services.HINT_HOST]["HTTPS"] == services.page_zone_records()[services.HINT_HOST]["HTTPS"], "the zone the DNS server answers from is the table the destinations are read from"
    assert m.slot_of("https_rr.h3hint") == m.RESOLVER and m.slot_of("tcp.h3hint") == m.FAMILY


def test_a_first_visit_at_h3_against_a_retail_first_visit_at_h2_is_no_difference_when_the_https_record_was_asked_on_both_sides():
    """Run 48691380194: the same retail reference (cli46, standard) asked the HTTPS record of h3hint and went h2 at its first visit in part 4 and h3 in parts 3, 5 and 6: Firefox 159 does not wait for the record without TRR
    and without Happy Eyeballs (nsHttpChannel.cpp:8343-8348, nsHttpConnectionMgr.cpp:1759-1764, nsHttpTransaction.cpp:3816 ``if (mActivated)``), so the first visit is a race and the protocol is a reading, never a difference."""
    cell = m.cell_by_id("direct-cli46")
    zone_of = {m.address_seen("cli46", 6): "Europe/Lisbon"}.get
    log = asked("A", "AAAA", "HTTPS")
    retail_record = h3hint_record(6, "h2")
    retail_record["visits"].append(visit("h3hint", 6, "h3", n=2))      # retail reaches HTTP/3 at a later visit, as in the run
    retail = {cell.ref_family.id: run(retail_record, dns_log=log)}
    for ours_protocol in ("h3", "h2"):
        ours_record = h3hint_record(6, ours_protocol)
        ours_record["visits"].append(visit("h3hint", 6, "h3", n=2))
        result = m.judge_cell(cell, run(ours_record, declared(1), dns_log=log), retail, fake_ports(), zone_of)
        assert https_rr_of(result) == [] and result.differences == [] and result.reference_problems == []
        assert (result.readings_ours["protocol.h3hint"], result.readings_retail["protocol.h3hint"]) == (ours_protocol, "h2"), "the protocol is reported on both sides"
        assert (result.readings_ours["https_rr.h3hint"], result.readings_retail["https_rr.h3hint"]) == ("yes", "yes") and result.readings_ours["tcp.h3hint"] == result.readings_retail["tcp.h3hint"] == "ok/6"
    other = m.judge_cell(cell, run(h3hint_record(4, "h3"), declared(1), dns_log=log), retail, fake_ports(), zone_of)
    assert "tcp.h3hint ours=ok/4 retail=ok/6" in https_rr_of(other) and not any(s.startswith("https_rr.") for s in https_rr_of(other)), "the family of the first visit is still judged"


def test_ours_not_asking_the_https_record_where_retail_asks_it_is_the_difference_https_rr():
    """Behind a SOCKS proxy the names go to the DoH of the core (``doh_log``); the lab's DNS is retail's. A browser that asks A and AAAA and no HTTPS is the difference, whatever protocol its first visit has."""
    cell = m.cell_by_id("proxy-socks5-both-v6first")
    base = dict(proxy_log=[{"command": "CONNECT", "port": SITE_PORT, "atyp": 4, "outcome": "ok"}], echo_log=[{"service": "echo", "family": 6, "host": "icanhazip.com"}])
    retail = {cell.ref_family.id: run(h3hint_record(6, "h3"), dns_log=asked("A", "AAAA", "HTTPS"))}
    silent = m.judge_cell(cell, run(h3hint_record(6, "h2"), declared(1), doh_log=asked("A", "AAAA") + asked("A", "AAAA", name="dual.test"), **base), retail, fake_ports(), lambda a: None)
    assert https_rr_of(silent) == ["https_rr.h3hint ours=no retail=yes"], "the protocol (h2 against h3) is no difference, the HTTPS record not asked is"
    assert (silent.readings_ours["https_rr.h3hint"], silent.readings_retail["https_rr.h3hint"]) == ("no", "yes")
    asking = m.judge_cell(cell, run(h3hint_record(6, "h2"), declared(1), doh_log=asked("A", "AAAA", "HTTPS"), **base), retail, fake_ports(), lambda a: None)
    assert https_rr_of(asking) == [] and asking.readings_ours["https_rr.h3hint"] == "yes"
    other = m.judge_cell(cell, run(h3hint_record(6, "h2"), declared(1), dns_log=asked("A", "AAAA", "HTTPS"), doh_log=asked("A", "AAAA"), **base), retail, fake_ports(), lambda a: None)
    assert https_rr_of(other) == ["https_rr.h3hint ours=no retail=yes"], "behind a SOCKS proxy ours is read from the DoH, not from the lab's DNS"
    refused = m.judge_cell(cell, run(h3hint_record(None, outcome="error:x"), declared(1), doh_log=[], **base), retail, fake_ports(), lambda a: None)
    assert "https_rr.h3hint ours=no retail=yes" not in https_rr_of(refused) and refused.readings_ours["https_rr.h3hint"] == "n/a", "a destination that did not load is read by tcp.<dest>: no HTTPS question can be said of it"


def test_a_log_with_no_question_for_a_name_the_first_visit_reached_is_https_rr_not_measured_and_never_an_agreement():
    """``yes``: an HTTPS question for the name; ``no``: the name is in the log with A or AAAA and no HTTPS; not measured: the name is nowhere in the log although the first visit is ok (a log that lost the run)."""
    ok = {"tcp.h3hint": "ok/6/h2"}
    assert m.https_rr_readings(asked("A", "AAAA", "HTTPS"), ["h3hint"], ok) == {"https_rr.h3hint": "yes"}
    assert m.https_rr_readings(asked("A"), ["h3hint"], ok) == m.https_rr_readings(asked("AAAA"), ["h3hint"], ok) == {"https_rr.h3hint": "no"}
    assert m.https_rr_readings([], ["h3hint"], ok) == {"https_rr.h3hint": m.UNMEASURED}
    assert m.https_rr_readings(asked("A", "AAAA", name="dual.test"), ["h3hint"], ok) == {"https_rr.h3hint": m.UNMEASURED}, "another name is not this name"
    assert m.https_rr_readings([], ["h3hint"], {"tcp.h3hint": "error"}) == {"https_rr.h3hint": "no"}, "a first visit that did not load says nothing of the log (tcp.<dest> carries it)"
    cell = m.cell_by_id("direct-cli46")
    zone_of = {m.address_seen("cli46", 6): "Europe/Lisbon"}.get
    full = asked("A", "AAAA", "HTTPS")
    retail_ok = {cell.ref_family.id: run(h3hint_record(6), dns_log=full)}
    lost = m.judge_cell(cell, run(h3hint_record(6), declared(1), dns_log=[]), retail_ok, fake_ports(), zone_of)
    assert [(d.signature, d.unmeasured) for d in lost.differences] == [("https_rr.h3hint ours=unmeasured retail=yes", True)], "ours with no question at all does not agree with retail"
    lost_retail = m.judge_cell(cell, run(h3hint_record(6), declared(1), dns_log=asked("A", "AAAA")), {cell.ref_family.id: run(h3hint_record(6), dns_log=[])}, fake_ports(), zone_of)
    assert lost_retail.differences == [] and "the retail reading https_rr.h3hint was not measured" in lost_retail.reference_problems, "a retail log that lost the run is a broken control"
    both = m.judge_cell(cell, run(h3hint_record(6), declared(1), dns_log=[]), {cell.ref_family.id: run(h3hint_record(6), dns_log=[])}, fake_ports(), zone_of)
    assert [d.unmeasured for d in both.differences] == [True], "two lost logs are not an agreement either"
    socks = m.cell_by_id("proxy-socks5-both-v6first")
    base = dict(proxy_log=[{"command": "CONNECT", "port": SITE_PORT, "atyp": 4, "outcome": "ok"}], echo_log=[{"service": "echo", "family": 6, "host": "icanhazip.com"}])
    behind = m.judge_cell(socks, run(h3hint_record(6), declared(1), dns_log=full, doh_log=[], **base), retail_ok, fake_ports(), lambda a: None)
    assert [d.signature for d in behind.differences if d.column.startswith("https_rr.")] == ["https_rr.h3hint ours=unmeasured retail=yes"], "behind a SOCKS proxy ours is read from the DoH, whatever the lab's DNS holds"
    failed = m.judge_cell(cell, run(h3hint_record(None, outcome="error:x"), declared(1), dns_log=[]), retail_ok, fake_ports(), zone_of)
    assert [d.column for d in failed.differences if d.column.startswith("https_rr.")] == [], "a destination that did not load is n/a, not not measured"


def test_the_https_record_is_not_judged_behind_an_http_or_an_https_proxy_where_the_name_goes_to_the_proxy():
    for cell_id in ("proxy-http-v4", "proxy-https-v6first"):
        cell = m.cell_by_id(cell_id)
        assert m.unjudged_slots(cell) == (m.RESOLVER,)
        retail = {ref.id: run(h3hint_record(4 if "v4" in cell_id else 6, "h3"), dns_log=asked("A", "AAAA", "HTTPS")) for ref in cell.references}
        result = m.judge_cell(cell, run(h3hint_record(4 if "v4" in cell_id else 6), declared(1), dns_log=asked("A", "AAAA")), retail, fake_ports(), lambda a: None)
        assert [d for d in result.differences if d.column.startswith("https_rr.")] == [] and "https_rr.h3hint" not in result.readings_retail
        assert result.readings_ours["https_rr.h3hint"] == m.NAME_AT_PROXY_WHY and "8340" in m.NAME_AT_PROXY_WHY
    assert m.unjudged_slots(m.cell_by_id("direct-cli46")) == () and m.unjudged_slots(m.cell_by_id("proxy-socks5-both-v4")) == ()


def test_a_destination_with_no_https_record_keeps_the_protocol_of_its_first_visit_in_the_comparison():
    cell = m.cell_by_id("direct-cli46")
    retail_record = h3hint_record(6, "h2", dest="dual")
    retail_record["visits"].append(visit("dual", 6, "h3", n=2))
    retail = {cell.ref_family.id: run(retail_record)}
    result = m.judge_cell(cell, run(h3hint_record(6, "h3", dest="dual"), declared(1)), retail, fake_ports(), {m.address_seen("cli46", 6): "Europe/Lisbon"}.get)
    assert [d.signature for d in result.differences if d.column.startswith("tcp.")] == ["tcp.dual ours=ok/6/h3 retail=ok/6/h2"] and "https_rr.dual" not in result.readings_ours


def test_a_destination_no_side_reached_reads_n_a_for_http3_on_both_sides():
    """proxy-http-v6: lit4 and v4only are unreachable behind an exit with only IPv6, for ours and for the retail of the families (cli6); the reference of the UDP is a network that reaches them over TCP and
    has no HTTP/3 (cli46u), and its ``no-h3`` was compared with the ``n/a`` of ours."""
    cell = m.cell_by_id("proxy-http-v6")
    assert cell.ref_family.net == "cli6" and cell.udp_reference.net == "cli46u"
    unreached = {"lit4": "error", "v4only": "error"}
    ours = standard_record(**unreached)
    refs = {"cli6/standard": run(standard_record(**unreached)), "cli46u/standard": run(standard_record())}
    differences = m.judge_cell(cell, run(ours, declared(1)), refs, fake_ports(), lambda a: None).differences
    assert [d.signature for d in differences if d.column in ("tcp.lit4", "h3.lit4", "tcp.v4only", "h3.v4only")] == []
    # a destination the families reference reached keeps its UDP reading: ours that did not reach it differs in both columns
    reached = {"cli6/standard": run(standard_record()), "cli46u/standard": run(standard_record())}
    differences = m.judge_cell(cell, run(ours, declared(1)), reached, fake_ports(), lambda a: None).differences
    assert sorted(d.signature for d in differences if d.column.endswith(".lit4")) == ["h3.lit4 ours=n/a retail=no-h3", "tcp.lit4 ours=error retail=ok/4/h2"]


def test_the_h3_of_the_udp_reference_is_n_a_only_where_the_families_reference_did_not_reach_the_destination():
    udp = {"h3.lit4": "no-h3", "h3.dual": "h3/6", "h3.sync.dual": "same", "tcp.lit4": "ok/4/h2"}
    family = {"tcp.lit4": "error", "tcp.dual": "ok/6/h2"}
    assert m.h3_where_reached(udp, family) == {"h3.lit4": "n/a", "h3.dual": "h3/6", "h3.sync.dual": "same", "tcp.lit4": "ok/4/h2"}
    assert udp["h3.lit4"] == "no-h3", "the readings of the run are not changed"


def test_the_context_b_stays_on_ipv4_while_retail_reads_ipv6():
    cell = m.cell_by_id("context-b")
    ours = record([visit("dual", 4, context="dual")])
    result = m.judge_cell(cell, run(ours, declared(0)), {"cli46/dual-only": run(record([visit("dual", 6)]))}, fake_ports(), lambda a: None)
    assert [d.signature for d in result.differences] == ["ctx:dual/tcp.dual ours=ok/4/h2 retail=ok/6/h2"]
    fixed = m.judge_cell(cell, run(record([visit("dual", 6, context="dual")]), declared(0)), {"cli46/dual-only": run(record([visit("dual", 6)]))}, fake_ports(), lambda a: None)
    assert fixed.differences == []


def test_the_context_a_loads_the_site_over_ipv4_with_the_refusal_before_the_grant_and_no_leak():
    cell = m.cell_by_id("context-a")
    ours = record([visit("dual", 4, context="socks5v4"), visit("dual", 4, context="httpv4")])
    proxy = [{"command": "CONNECT", "port": SITE_PORT, "atyp": 4, "outcome": "family_not_allowed"}, {"command": "CONNECT", "port": SITE_PORT, "atyp": 1, "outcome": "ok"}]
    refs = {"cli4/dual-only": run(record([visit("dual", 4)]))}
    assert m.judge_cell(cell, run(ours, declared(1), proxy_log=proxy, site_log=[{"service": "site", "client": "unknown"}]), refs, fake_ports(), lambda a: None).differences == []
    reversed_log = m.judge_cell(cell, run(ours, declared(1), proxy_log=list(reversed(proxy))), refs, fake_ports(), lambda a: None).differences
    assert [d.column for d in reversed_log] == ["order.atyp"]
    leaked = m.judge_cell(cell, run(ours, declared(1), proxy_log=proxy, site_log=[{"service": "site", "client": "cli46", "family": 6}]), refs, fake_ports(), lambda a: None).differences
    assert [d.signature for d in leaked] == ["leak.site ours=1 expected=0"]
    v6 = m.judge_cell(cell, run(record([visit("dual", 6, context="socks5v4"), visit("dual", 4, context="httpv4")]), declared(1), proxy_log=proxy), refs, fake_ports(), lambda a: None).differences
    assert [d.signature for d in v6] == ["ctx:socks5v4/tcp.dual ours=ok/6/h2 retail=ok/4/h2"]


def test_the_context_c_reads_the_session_of_the_context_from_the_record_of_its_executor():
    cell = m.cell_by_id("context-c")
    assert cell.executor == m.EXECUTOR_CONTEXT and cell.references == ()
    zone_of = {m.proxy_exit_address(6): "Asia/Seoul"}.get
    bad = m.judge_cell(cell, run(record(), extra={"timezone": "America/Sao_Paulo", "family": 6}), {}, fake_ports(), zone_of)
    assert [d.signature for d in bad.differences] == ["zone.context ours=America/Sao_Paulo expected=Asia/Seoul"]
    assert m.judge_cell(cell, run(record(), extra={"timezone": "Asia/Seoul", "family": 6}), {}, fake_ports(), zone_of).differences == []


def test_a_socks5_cell_judges_the_atyp_and_the_doh_beside_its_columns():
    cell = m.cell_by_id("proxy-socks5-both-v6first")
    assert cell.checks == ("declaration", "atyp", "doh")
    rec = standard_record()
    connect = [{"command": "CONNECT", "port": SITE_PORT, "atyp": 4, "outcome": "ok"}]
    echo = [{"service": "echo", "family": 6, "host": "icanhazip.com"}]
    doh = [{"service": "doh", "type": "A", "name": "dual.test"}, {"service": "doh", "type": "AAAA", "name": "dual.test"}] + lab_rows(rec)
    refs = {"cli46/standard": run(copy.deepcopy(rec))}
    assert m.judge_cell(cell, run(rec, declared(1), proxy_log=connect, echo_log=echo, doh_log=doh), refs, fake_ports(), lambda a: None).differences == []
    today = m.judge_cell(cell, run(rec, declared(0), proxy_log=connect, echo_log=echo, doh_log=doh[:1] + lab_rows(rec, ("A",))), refs, fake_ports(), lambda a: None).differences
    assert [d.column for d in today] == ["declaration.v6"], "v6=0 with A only at the DoH is consistent: only the declaration differs from what the road gives"
    inconsistent = m.judge_cell(cell, run(rec, declared(0), proxy_log=connect, echo_log=echo, doh_log=doh), refs, fake_ports(), lambda a: None).differences
    assert sorted(d.column for d in inconsistent) == ["declaration.v6", "doh.types"]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the controls

def control_record(lit6: str, dual: str, launch_ok: bool = True, rtc: Any = None, quic: bool = True) -> m.RunData:
    visits = [visit("dual", **({"outcome": "error:x"} if dual == "error" else {"family": int(dual)})), visit("lit6", **({"outcome": "error:x"} if lit6 == "error" else {"family": int(lit6)})),
              visit("lit4", 4)]
    if quic:      # the server serves Alt-Svc: a destination that was reached is reached again over HTTP/3
        visits += [visit(v["dest"], v["family"], "h3", n=2) for v in list(visits) if v["outcome"] == "ok"]
    data = run(record(visits, rtc if rtc is not None else webrtc(), launch_ok=launch_ok))
    data.record["tls"] = cells.TLS_RETAIL_CA
    return data


def reference_set(**runs: m.RunData) -> Dict[str, m.RunData]:
    return {m.Reference(label, "standard").id: data for label, data in runs.items()}


def test_retail_that_reaches_ipv6_where_it_should_and_not_where_it_should_not_is_a_sound_control():
    runs = reference_set(cli46=control_record("6", "6"), cli6=control_record("6", "6"), cli4=control_record("error", "4"))
    assert m.control_problems(runs, [m.Reference(label, "standard") for label in ("cli46", "cli6", "cli4")]) == []


@pytest.mark.parametrize("label, lit6, dual, text", [
    ("cli46", "error", "6", "does not reach the IPv6 literal over IPv6 on cli46"),
    ("cli6", "error", "error", "does not reach the IPv6 literal over IPv6 on cli6"),
    ("cli46", "6", "4", "does not prefer IPv6 for the dual name on cli46"),
    ("cli4", "6", "4", "reaches the IPv6 literal from the IPv4-only network cli4"),
])
def test_a_broken_control_is_named(label, lit6, dual, text):
    problems = m.control_problems(reference_set(**{label: control_record(lit6, dual)}), [m.Reference(label, "standard")])
    assert any(text in p for p in problems), problems


def test_a_retail_run_that_did_not_launch_was_not_made_or_did_not_read_something_is_a_broken_control():
    ref = m.Reference("cli46", "standard")
    assert any("did not launch" in p for p in m.control_problems(reference_set(cli46=control_record("6", "6", launch_ok=False)), [ref]))
    assert any("was not made" in p for p in m.control_problems({}, [ref]))
    untrusted = control_record("6", "6")
    untrusted.record["tls"] = cells.TLS_RETAIL
    assert any("did not import the lab's authority" in p for p in m.control_problems(reference_set(cli46=untrusted), [ref])), "a retail run that does not trust the lab reads every https visit as an error"
    assert any("webrtc.host was not measured" in p for p in m.control_problems(reference_set(cli46=control_record("6", "6", rtc=webrtc(gathering="gathering"))), [ref]))
    diagnosis = m.DIAGNOSTICS[0]
    assert m.control_problems({diagnosis.id: control_record("error", "error")}, [diagnosis]) == [], "the diagnosis is reported, never judged"


# ---------------------------------------------------------------------------------------------------------------------------------------------- the file of known differences
# stock-test: tests/test_dualstack_matrix_e2e.py::test_every_cell_reads_what_retail_reads_or_its_difference_is_declared

def entry(cell: str = "proxy-http-v4first", signature: str = "tcp.dual ours=ok/4/h2 retail=ok/6/h2", **changes: str) -> Dict[str, str]:
    return {**{"cell": cell, "signature": signature, "why": "a reason", "closes": "74: a line"}, **changes}


def file_of(*entries: Dict[str, str]) -> Dict[str, Any]:
    return {"differences": list(entries)}


def test_the_file_of_known_differences_of_the_branch_is_sound():
    raw = m.read_known()
    assert m.known_problems(raw, m.judged_ids(), None, "absent") == []
    assert m.known_problems(raw, m.judged_ids(), raw, "present") == [], "a file equal to main's is a shortening of it"
    assert {e["cell"] for e in raw["differences"]} <= set(m.judged_ids()) and len(raw["differences"]) >= 12
    for e in raw["differences"]:
        assert re.fullmatch(r"(\d+): \S.*", e["closes"]) and int(e["closes"].split(":", 1)[0]) >= m.FIRST_UNTIL_ENGINE and e["why"].strip(), e


def test_every_difference_the_file_declares_is_one_the_comparison_can_write():
    """The signature of each entry starts with a column the cell has (or a check it makes), so the entry can be seen."""
    for e in m.read_known()["differences"]:
        diagnosis = e["cell"] in [d.id for d in m.PROXY_DIAGNOSES]
        cell = None if diagnosis else m.cell_by_id(e["cell"])
        column = e["signature"].split(" ", 1)[0]
        base = column.split("/")[-1]
        names = {"tcp", "h3", "webrtc"}
        assert base.split(".")[0] in names | {"declaration", "atyp", "doh", "zone", "order", "leak", "connect", "h2", "preconnect", "https_rr"}, e
        if base.startswith("https_rr."):
            dest = base.split(".", 1)[1]
            assert m.RESOLVER not in m.unjudged_slots(cell) and dest in m.HTTPS_DESTINATIONS and dest in m.reads_of(cell.workload), "a cell that is not judged on the HTTPS record, or that does not read the destination, cannot see it: %s" % e
        if base.startswith("declaration"):
            assert "declaration" in cell.checks, e
        if base.startswith("zone.context"):
            assert "context-zone" in cell.checks, e
        if base.startswith("preconnect."):
            assert "preconnect" in cell.checks, e
        if base.startswith("connect."):
            assert "connect-target" in cell.checks, e
        if base.startswith("h2."):
            assert diagnosis, e


@pytest.mark.parametrize("raw, text", [
    ([], "must be"), ({"differences": {}}, "must be"), ({"differences": [], "extra": 1}, "must be"),
    (file_of({"cell": "proxy-http-v4first"}), "exactly the keys"),
    (file_of(entry(why="")), "why is empty"), (file_of(entry(closes=" ")), "closes is empty"),
    (file_of(entry(cell="no-such-cell")), "not in the catalogue"),
    (file_of(entry(signature="tcp.dual ours=unmeasured retail=ok/6/h2")), "not measured"),
    (file_of(entry(), entry()), "declared twice"),
])
def test_a_file_that_is_not_sound_says_where_and_what(raw, text):
    assert any(text in p for p in m.known_problems(raw, IDS, None, "absent")), m.known_problems(raw, IDS, None, "absent")


def test_the_file_may_only_shorten_against_main_and_the_pull_request_that_introduces_it_is_free():
    mine = file_of(entry(), entry(cell="proxy-https-v4first"))
    assert m.known_problems(mine, IDS, None, "absent") == []
    assert m.known_problems(mine, IDS, mine, "present") == []
    assert m.known_problems(file_of(entry()), IDS, mine, "present") == []
    grown = m.known_problems(mine, IDS, file_of(entry()), "present")
    assert len(grown) == 1 and "may only shorten" in grown[0] and "proxy-https-v4first" in grown[0]
    assert "cannot be read" in m.known_problems(mine, IDS, None, "unknown")[0]


def test_the_file_of_main_is_read_from_git_or_from_the_copy_a_job_without_history_names(tmp_path):
    def fake(returns: Dict[str, Any]):
        def runner(argv, **_kw):
            key = "show" if "show" in argv else "verify"
            code, text = returns[key]
            return subprocess.CompletedProcess(argv, code, text, "")
        return runner

    body = json.dumps(file_of(entry()))
    assert m.main_known(fake({"verify": (0, ""), "show": (0, body)}), environ={}) == ("present", file_of(entry()))
    assert m.main_known(fake({"verify": (0, ""), "show": (128, "")}), environ={}) == ("absent", None)
    assert m.main_known(fake({"verify": (1, ""), "show": (128, "")}), environ={}) == ("unknown", None)
    copy_of_main = tmp_path / "main.json"
    copy_of_main.write_text(body, encoding="utf-8")
    assert m.main_known(environ={m.MAIN_FILE_VARIABLE: str(copy_of_main)}) == ("present", file_of(entry()))
    assert m.main_known(environ={m.MAIN_FILE_VARIABLE: "absent"}) == ("absent", None)


# ---------------------------------------------------------------------------------------------------------------------------------------------- the verdict

def result(cell: str, *signatures: str, unmeasured: bool = False, problems: Optional[List[str]] = None) -> m.CellResult:
    return m.CellResult(cell, [m.Difference(s.split(" ", 1)[0], s, unmeasured) for s in signatures], list(problems or []))


SIG = "tcp.dual ours=ok/4/h2 retail=ok/6/h2"


def test_a_difference_nobody_declares_is_red_and_says_where_what_and_how_to_correct_it():
    verdict = m.judge([result("proxy-http-v4first", SIG)], [], {}, ["proxy-http-v4first"])
    assert len(verdict.red) == 1 and verdict.rows[0]["status"] == "differs"
    for word in ("proxy-http-v4first", SIG, "Where:", "How:", m.KNOWN_RELATIVE, "74"):
        assert word in verdict.red[0]


def test_a_declared_difference_is_not_red_and_carries_its_reason():
    verdict = m.judge([result("proxy-http-v4first", SIG)], [entry()], {}, ["proxy-http-v4first"])
    assert verdict.red == [] and verdict.rows == [{"cell": "proxy-http-v4first", "column": "tcp.dual", "signature": SIG, "status": "declared", "why": "a reason", "closes": "74: a line"}]


def test_a_declared_difference_that_is_no_longer_seen_is_red():
    verdict = m.judge([result("proxy-http-v4first")], [entry()], {}, ["proxy-http-v4first"])
    assert len(verdict.red) == 1 and "no longer seen" in verdict.red[0] and verdict.rows[0]["status"] == "no longer seen"


@pytest.mark.parametrize("cell", m.cells_catalogue(), ids=IDS)
def test_only_the_e1_cells_launch_ours_with_the_lab_stun_over_ipv4_and_over_ipv6_and_only_from_the_engine_that_takes_it(cell):
    e1 = cell.id in ("e1-permission", "e1e-permission-no-udp")
    assert cell.exit_stun is e1
    wanted = ["%s:%d" % (cells.services.STUN4, STUN_PORT), "[%s]:%d" % (cells.services.STUN6, STUN_PORT)]
    on_74 = m.build_case(cell, fake_ports(), "ca.pem", "geoip.mmdb", engine=74)
    assert on_74.get("udp_stun") == (wanted if e1 else None)
    assert cells.parse_case(on_74, cell.side)["udp_stun"] == (wanted if e1 else [])
    assert "udp_stun" not in m.build_case(cell, fake_ports(), "ca.pem", "geoip.mmdb", engine=73), "the core of the engine 73 refuses an IPv6 literal: nothing changes there"
    for reference in cell.references:
        assert "udp_stun" not in m.build_reference_case(reference, fake_ports(), "ca.pem"), "the retail browser is given nothing"


def test_an_entry_that_an_engine_closed_declares_nothing_from_that_engine_on():
    closed = entry(until_engine=74)
    on_73 = m.judge([result("proxy-http-v4first", SIG)], [closed], {}, ["proxy-http-v4first"], engine=73)
    assert on_73.red == [] and on_73.rows[0]["status"] == "declared", "on the engine 73 the entry declares"
    on_74 = m.judge([result("proxy-http-v4first", SIG)], [closed], {}, ["proxy-http-v4first"], engine=74)
    assert len(on_74.red) == 1 and on_74.rows[0]["status"] == "differs" and "Where:" in on_74.red[0], "on the engine 74 the same line is red"
    gone = m.judge([result("proxy-http-v4first")], [closed], {}, ["proxy-http-v4first"], engine=74)
    assert gone.red == [] and gone.rows == [] and gone.known == [], "an entry that does not hold is not no longer seen"
    assert m.judge([result("proxy-http-v4first")], [closed], {}, ["proxy-http-v4first"], engine=73).rows[0]["status"] == "no longer seen"
    assert m.judge([result("proxy-http-v4first")], [closed], {}, ["proxy-http-v4first"], engine=75).red == []


@pytest.mark.parametrize("engine", [0, 73, 74, 99])
def test_an_entry_without_until_engine_holds_for_every_engine(engine):
    verdict = m.judge([result("proxy-http-v4first", SIG)], [entry()], {}, ["proxy-http-v4first"], engine=engine)
    assert verdict.red == [] and verdict.rows[0]["status"] == "declared"


def test_an_entry_with_os_windows_declares_its_difference_on_windows():
    windows_only = entry(os="windows")
    seen = m.judge([result("proxy-http-v4first", SIG)], [windows_only], {}, ["proxy-http-v4first"], system="windows")
    assert seen.red == [] and seen.rows[0]["status"] == "declared" and seen.known[0]["status"] == "seen"
    gone = m.judge([result("proxy-http-v4first")], [windows_only], {}, ["proxy-http-v4first"], system="windows")
    assert len(gone.red) == 1 and "no longer seen" in gone.red[0] and gone.rows[0]["status"] == "no longer seen", "on its own system the entry is judged as any entry: not seen is red"


def test_an_entry_with_os_windows_declares_nothing_on_linux_the_difference_is_red_and_the_absent_one_is_not_no_longer_seen():
    windows_only = entry(os="windows")
    seen = m.judge([result("proxy-http-v4first", SIG)], [windows_only], {}, ["proxy-http-v4first"], system="linux")
    assert len(seen.red) == 1 and seen.rows[0]["status"] == "differs" and "Where:" in seen.red[0] and seen.known == [], "the same line is red on Linux"
    gone = m.judge([result("proxy-http-v4first")], [windows_only], {}, ["proxy-http-v4first"], system="linux")
    assert gone.red == [] and gone.rows == [] and gone.known == [], "an entry of the other system is not no longer seen"
    linux_only = entry(os="linux")
    assert m.judge([result("proxy-http-v4first", SIG)], [linux_only], {}, ["proxy-http-v4first"], system="windows").red != []
    assert m.judge([result("proxy-http-v4first")], [linux_only], {}, ["proxy-http-v4first"], system="windows").red == []


@pytest.mark.parametrize("system", PLATFORMS)
def test_an_entry_without_os_holds_on_both_systems(system):
    verdict = m.judge([result("proxy-http-v4first", SIG)], [entry()], {}, ["proxy-http-v4first"], system=system)
    assert verdict.red == [] and verdict.rows[0]["status"] == "declared"
    gone = m.judge([result("proxy-http-v4first")], [entry()], {}, ["proxy-http-v4first"], system=system)
    assert len(gone.red) == 1 and gone.rows[0]["status"] == "no longer seen"


@pytest.mark.parametrize("platform, system", [("win32", "windows"), ("linux", "linux"), ("linux2", "linux")])
def test_the_system_of_the_judge_is_the_one_the_process_runs_on_unless_the_call_names_one(monkeypatch, platform, system):
    monkeypatch.setattr(m.sys, "platform", platform)
    assert m.system_name() == system
    windows_only = entry(os="windows")
    assert m.entry_applies(windows_only) is (system == "windows")
    assert (m.judge([result("proxy-http-v4first", SIG)], [windows_only], {}, ["proxy-http-v4first"]).red == []) is (system == "windows")


@pytest.mark.parametrize("value", ["macos", "Windows", "win32", "", "both", None, 1, True, ["windows"]])
def test_the_file_check_refuses_an_os_that_is_not_linux_or_windows(value):
    problems = m.known_problems(file_of(entry(os=value)), IDS, None, "absent")
    assert any("os must be one of linux or windows" in p and "entry 0" in p for p in problems), problems


def test_the_file_check_accepts_linux_and_windows_and_two_entries_of_one_difference_for_the_two_systems_and_refuses_the_ones_that_overlap():
    assert m.known_problems(file_of(entry(os="linux"), entry(cell="proxy-https-v4first", os="windows")), IDS, None, "absent") == []
    assert m.known_problems(file_of(entry(os="linux"), entry(os="windows")), IDS, None, "absent") == [], "the same difference on two systems, each with its own reason"
    for first, second in (({}, {"os": "windows"}), ({"os": "windows"}, {}), ({"os": "windows"}, {"os": "windows"})):
        problems = m.known_problems(file_of(entry(**first), entry(**second)), IDS, None, "absent")
        assert any("declared twice" in p and "entry 1" in p for p in problems), (first, second, problems)


def test_an_entry_that_adds_drops_or_changes_its_os_against_main_is_a_new_entry_and_the_file_may_only_shorten():
    plain, windows, linux = file_of(entry()), file_of(entry(os="windows")), file_of(entry(os="linux"))
    assert m.known_problems(windows, IDS, windows, "present") == [] and m.known_problems(plain, IDS, plain, "present") == []
    assert m.known_problems(plain, IDS, file_of(entry(), entry(cell="proxy-https-v4first", os="windows")), "present") == [], "dropping an entry is a shortening"
    for mine, main in ((windows, plain), (plain, windows), (linux, windows), (windows, linux)):
        problems = m.known_problems(mine, IDS, main, "present")
        assert len(problems) == 1 and "may only shorten" in problems[0] and "proxy-http-v4first" in problems[0], (mine, main, problems)
    assert "os windows" in m.known_problems(windows, IDS, plain, "present")[0]


def test_the_entries_of_the_file_that_name_an_os_are_ones_the_system_runs_and_write_the_difference_the_comparison_writes():
    named = [e for e in m.read_known()["differences"] if "os" in e]
    assert {(e["cell"], e["signature"], e["os"]) for e in named} == (
        {(c, m.difference_of("https_rr.h3hint", "yes", "no").signature, "windows")
         for c in ("proxy-socks5-none-v4first", "proxy-socks5-none-v6first", "proxy-socks5-both-v4first", "proxy-socks5-both-v6first", "proxy-socks5-v4-v4first", "proxy-socks5-v4-v6first")}
        | {(c, m.difference_of("h3.lit6", "no-h3", "h3/6").signature, "windows") for c in ("proxy-socks5-both-v4first", "proxy-socks5-both-v6first")})
    for e in named:
        assert m.perimeter(m.cell_by_id(e["cell"]), e["os"]).runs, e
        assert e["closes"].startswith("75: ") and e["why"].strip(), e
    assert [e for e in named if e["signature"].startswith("h3.lit6")][0]["closes"] == "75: Happy Eyeballs attraverso il nostro proxy"
    assert all("IsWin11OrLater" in e["why"] for e in named if e["signature"].startswith("https_rr."))
    assert all("nsHttpChannel.cpp:8359-8361" in e["why"] for e in named if e["signature"].startswith("h3.lit6"))


def test_the_engine_under_test_is_the_one_the_core_is_sealed_to_unless_the_call_names_one(monkeypatch):
    closed = entry(until_engine=74)
    for number, red in ((73, 0), (74, 1)):
        sealed_to(monkeypatch, number)
        assert len(m.judge([result("proxy-http-v4first", SIG)], [closed], {}, ["proxy-http-v4first"]).red) == red


@pytest.mark.parametrize("tag, number", [("firefox-74-candidate", 74), ("firefox-73", 73)])
def test_the_engine_number_is_the_one_of_the_tag_of_the_active_seal_a_candidate_included(monkeypatch, tag, number):
    from invisible_core import constants

    monkeypatch.setattr(constants, "CONTRACT_N", 0)  # the core's own number for the seal of a candidate (core seal.py, ``Seal.contract_n``): it is not the engine under test
    sealed_tag(monkeypatch, tag)
    assert m.engine_number() == number


def test_a_seal_with_no_engine_number_is_an_error_that_names_its_tag_and_never_engine_0(monkeypatch):
    sealed_tag(monkeypatch, "local")
    with pytest.raises(RuntimeError) as refused:
        m.engine_number()
    assert "'local'" in str(refused.value) and "firefox-N-candidate" in str(refused.value)


def test_under_the_seal_of_the_candidate_74_the_cells_that_ask_it_launch_with_the_stun_of_the_lab_and_an_entry_until_engine_74_does_not_apply(monkeypatch):
    from invisible_core import constants

    monkeypatch.setattr(constants, "CONTRACT_N", 0)
    stun_cell = next(c for c in m.cells_catalogue() if c.exit_stun and c.id.startswith("e1"))
    closed = entry(until_engine=74)
    sealed_tag(monkeypatch, "firefox-73")
    assert "udp_stun" not in m.build_case(stun_cell, fake_ports(), "ca.pem", "geoip.mmdb")
    assert m.judge([result("proxy-http-v4first", SIG)], [closed], {}, ["proxy-http-v4first"]).red == []
    sealed_tag(monkeypatch, "firefox-74-candidate")
    assert m.build_case(stun_cell, fake_ports(), "ca.pem", "geoip.mmdb")["udp_stun"] == cells.exit_stun_servers(fake_ports().stun)
    assert len(m.judge([result("proxy-http-v4first", SIG)], [closed], {}, ["proxy-http-v4first"]).red) == 1


@pytest.mark.parametrize("value", [73, 0, -1, "74", 74.0, True, None, [74]])
def test_the_file_check_refuses_an_until_engine_that_is_not_an_integer_of_74_or_more(value):
    problems = m.known_problems(file_of(entry(until_engine=value)), IDS, None, "absent")
    assert any("until_engine must be an integer of at least 74" in p for p in problems), problems


@pytest.mark.parametrize("closes", ["da assegnare (x)", "73: x", "75:", "74:x", "74:  ", "x74: y", "-75: x"])
def test_the_file_check_refuses_a_closes_that_is_not_an_engine_number_of_74_or_more_then_a_line(closes):
    problems = m.known_problems(file_of(entry(closes=closes)), IDS, None, "absent")
    assert any("closes must be" in p and "entry 0" in p and m.KNOWN_RELATIVE in p for p in problems), (closes, problems)


def test_the_file_check_refuses_an_until_engine_that_differs_from_the_number_of_closes_and_accepts_a_closes_without_until_engine():
    problems = m.known_problems(file_of(entry(until_engine=74, closes="75: x")), IDS, None, "absent")
    assert any("until_engine 74" in p and "closes" in p and "entry 0" in p for p in problems), problems
    assert m.known_problems(file_of(entry(closes="75: E5 (record HTTPS dietro SOCKS5 con UDP)")), IDS, None, "absent") == []


def test_the_file_check_accepts_until_engine_and_an_entry_without_it_and_the_file_marks_what_the_74_closes():
    assert m.known_problems(file_of(entry(until_engine=74), entry(cell="proxy-https-v4first", until_engine=80, closes="80: a line"), entry(cell="e4-v6off")), IDS, None, "absent") == []
    assert any("exactly the keys" in p for p in m.known_problems(file_of(entry(other=1)), IDS, None, "absent"))
    marked = {(e["cell"], e["signature"].split(" ", 1)[0]) for e in m.read_known()["differences"] if e.get("until_engine") == 74}
    assert marked == {("proxy-http-v4first", "tcp.dual"), ("proxy-https-v4first", "tcp.dual"), ("context-b", "ctx:dual/tcp.dual"), ("context-c", "zone.context"),
                      ("e1-permission", "webrtc.host"), ("e1-permission", "webrtc.reflexive"), ("e1-permission", "webrtc.relation.host"), ("e1-permission", "webrtc.relation.srflx"),
                      ("e1e-permission-no-udp", "webrtc.host"), ("e1e-permission-no-udp", "webrtc.relation.host"), ("e4-v6off", "h3.h3hint"), ("e4-v6off", "tcp.h3hint"),
                      ("d-h2-authority-of-an-ipv6-literal", "h2.authority.lit6"), ("d-h2-authority-of-an-ipv6-literal", "h2.authority.v6only"),
                      ("preconnect-http-proxy", "connect.target"), ("preconnect-http-proxy", "preconnect.pre"),
                      ("proxy-http-v4first", "tcp.h3hint"), ("proxy-https-v4first", "tcp.h3hint")}
    for e in m.read_known()["differences"]:
        assert ("until_engine" in e) == ((e["cell"], e["signature"].split(" ", 1)[0]) in marked), e
        assert "until_engine" not in e or e["closes"].startswith("%d: " % e["until_engine"]), e


def test_another_difference_in_a_cell_that_has_a_declared_one_is_red_and_the_declared_one_is_not():
    verdict = m.judge([result("proxy-http-v4first", SIG, "tcp.lit6 ours=error retail=ok/6/h2")], [entry()], {}, ["proxy-http-v4first"])
    assert len(verdict.red) == 1 and "tcp.lit6" in verdict.red[0]


def test_a_difference_ours_did_not_measure_is_red_even_when_an_entry_has_its_text():
    text = "tcp.dual ours=unmeasured retail=ok/6/h2"
    verdict = m.judge([result("proxy-http-v4first", text, unmeasured=True)], [entry(signature=text)], {}, ["proxy-http-v4first"])
    assert len(verdict.red) == 1 and verdict.rows[0]["status"] == "unmeasured"


def test_a_reference_that_was_not_measured_is_red_whatever_ours_did():
    verdict = m.judge([result("direct-cli46", problems=["the retail reading tcp.lit4 was not measured"])], [], {}, ["direct-cli46"])
    assert len(verdict.red) == 1 and "control broken" in verdict.red[0]


def test_an_entry_of_a_cell_that_did_not_run_in_this_part_or_a_slot_a_system_cannot_read_is_not_judged():
    udp_entry = entry(cell="proxy-http-v6first", signature="h3.dual ours=no-h3 retail=h3/6")
    assert m.judge([], [entry(), udp_entry], {}, []).red == []
    skipped = {"proxy-http-v6first": m.Perimeter(True, (m.UDP,), ())}
    assert m.judge([result("proxy-http-v6first")], [udp_entry], skipped, ["proxy-http-v6first"]).red == []
    assert len(m.judge([result("proxy-http-v6first")], [udp_entry], {}, ["proxy-http-v6first"]).red) == 1


def test_the_report_names_each_cell_its_references_and_what_differs():
    verdict = m.judge([result("proxy-http-v4first", SIG)], [entry()], {}, ["proxy-http-v4first"])
    text = m.render_markdown({"part": "1/3", "platform": "linux", "red": ["a red line"], "diagnosis": {"x": 1}, "os_perimeter": {"direct-cli4": [("home with NAT44", "w", "cost")]},
                              "cells": {"proxy-http-v4first": {"references": ["cli46/standard"], "status": "declared", "rows": verdict.rows}}})
    assert "part 1/3" in text and "RED (1)" in text and "| proxy-http-v4first | cli46/standard | declared |" in text and "declared: 74: a line" in text and "direct-cli4: home with NAT44" in text


def test_the_known_file_is_a_list_of_cells_the_catalogue_runs_and_every_cell_has_at_most_the_columns_it_reads():
    runnable = set(m.judged_ids())
    assert {e["cell"] for e in m.read_known()["differences"]} <= runnable
    assert Path(m.KNOWN_PATH).is_file() and m.KNOWN_RELATIVE == "tests/gates/dualstack_known_differences.json"


def test_a_cell_that_did_not_launch_is_one_difference_and_its_declared_ones_are_not_also_no_longer_seen():
    cell = "proxy-http-v4first"
    verdict = m.judge([result(cell, "launch ours=failed:GeoTimezoneError retail=ok")], [entry()], {}, [cell])
    assert len(verdict.red) == 1 and "launch" in verdict.red[0]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the strict relay, the preconnect, the HTTP/2 proxy, the calibration

def test_the_socks5_relay_that_carries_a_family_the_exit_lacks_expects_no_udp_and_is_read_against_the_udp_filtering_network():
    """The core's rule: the relay is coherent only when it carries every family the exit has and none the exit lacks. ``extra`` carries IPv4 and IPv6 whatever the policy: behind an exit with only
    IPv4 it is the incoherent relay, the families are those of cli4 and what travels over UDP is read against the network that filters UDP (cli46u), as for a road without UDP."""
    cell = m.cell_by_id("proxy-socks5-extra-v4")
    assert cell.road.udp == proxies.UDP_EXTRA and cell.road.policy == proxies.V4 and cell.road.name == "socks5-extra-v4" and cell.expect_v6 is False
    assert (cell.ref_family, cell.ref_udp) == (m.Reference("cli4", "standard"), m.Reference("cli46u", "standard")) and cell.workload == "standard"
    assert cell.udp_reference == m.Reference("cli46u", "standard")
    assert cell.checks == ("declaration", "atyp", "doh")
    assert m.quic_road(cell.udp_reference) is False and m.build_case(cell, fake_ports(), "ca.pem", "geoip.mmdb")["quic_road"] is False
    config = [c for c in m.proxy_configs(m.WHERE_PX, FAKE_HOST, ("c", "k")) if c["name"] == "socks5-extra-v4"]
    assert len(config) == 1 and config[0]["policy"] == "v4" and proxies.ProxyConfig.from_dict(config[0]).udp == proxies.UDP_EXTRA


@pytest.mark.parametrize("policy, expected", [
    ("v4", (m.Reference("cli4", "standard"), m.Reference("cli46u", "standard"))),
    ("v6", (m.Reference("cli6", "standard"), m.Reference("cli46u", "standard"))),
    ("v6first", (m.Reference("cli46", "standard"), None)),
    ("v4first", (m.Reference("cli46", "standard"), None)),
])
def test_the_relay_that_carries_both_families_is_coherent_only_where_the_exit_has_both(policy, expected):
    assert m.road_references(m.road("socks5", policy, "extra")) == expected


@pytest.mark.parametrize("udp", ["both", "strict"])
@pytest.mark.parametrize("policy, family", [("v4", "cli4"), ("v6", "cli6"), ("v6first", "cli46"), ("v4first", "cli46")])
def test_the_relay_of_both_and_strict_carries_the_families_of_the_exit_so_udp_is_expected_whatever_the_policy(udp, policy, family):
    assert m.road_references(m.road("socks5", policy, udp)) == (m.Reference(family, "standard"), None)


def test_the_strict_socks5_relay_is_read_like_socks5_both_and_its_ice_must_succeed_on_the_published_engine():
    cell = m.cell_by_id("proxy-socks5-strict-v4")
    assert cell.road.udp == proxies.UDP_STRICT and cell.road.name == "socks5-strict-v4" and cell.expect_v6 is False
    assert (cell.ref_family, cell.ref_udp) == (m.Reference("cli4", "standard"), None) and cell.workload == "standard"
    assert m.road_references(m.road("socks5", "v6first", "strict")) == (m.Reference("cli46", "standard"), None)
    config = [c for c in m.proxy_configs(m.WHERE_PX, FAKE_HOST, ("c", "k")) if c["name"] == "socks5-strict-v4"]
    assert len(config) == 1 and config[0]["udp"] == "strict" and proxies.ProxyConfig.from_dict(config[0]).udp == proxies.UDP_STRICT
    # a srflx born through the relay is the column that says the ICE succeeded: when it is lost, the comparison on cli4 finds the column missing on ours
    retail = record(rtc=webrtc([candidate("host", None, "mdns"), candidate("srflx", 4, "rt4.wan4")], [{"family": 4, "protocol": "udp", "matches_host": False}]))
    ours = record(rtc=webrtc([candidate("host", None, "mdns")]))
    differences, _ = m.compare(m.readings(ours, dests=[]), m.readings(retail, dests=[]), m.readings(retail, dests=[]))
    assert [d.column for d in differences] == ["webrtc.reflexive", "webrtc.relation.srflx"]


def fenced(*pre: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [{"service": "site", "event": "request", "host": "dual.test", "query": "?v=%d" % m.FENCE_VISIT, "seq": 99}, *pre]


def test_the_preconnect_is_what_the_record_of_the_site_says_of_the_name_only_a_preconnect_names():
    name = m.services.PRE_HOST
    assert m.preconnect_reading(fenced()) == "none"
    assert m.preconnect_reading(fenced({"service": "site", "event": "handshake", "host": name, "conn": 3})) == "handshake"
    assert m.preconnect_reading(fenced({"event": "handshake", "host": name}, {"event": "request", "host": name, "query": ""})) == "handshake+request"
    assert m.preconnect_reading(fenced({"event": "accept", "conn": 2})) == "none", "an accepted connection has no name yet: only its handshake does"
    assert m.preconnect_reading([{"event": "handshake", "host": name}]) == m.UNMEASURED, "no fence request in the record: it is not complete"


def http_connect(kind: Optional[str], port: int = SITE_PORT, form: str = "connect", command: str = "CONNECT") -> Dict[str, Any]:
    target = {"name": "pre.test", "lit4": str(lab.SITE4), "lit6": str(lab.SITE6), None: None}[kind]
    return {"proxy": "http-v4first", "type": "http", "command": command, "form": form, "target_kind": kind, "target": target, "port": port, "outcome": "ok"}


def test_the_preconnect_cell_is_judged_against_retail_with_the_same_page_and_the_same_presence():
    cell = m.cell_by_id("preconnect-http-proxy")
    assert cell.executor == m.EXECUTOR_PRECONNECT and cell.ref_family == m.Reference("cli46", "preconnect", executor=m.EXECUTOR_PRECONNECT) and m.reads_of("preconnect") == []
    arrived = fenced({"event": "handshake", "host": m.services.PRE_HOST})
    ref = {cell.ref_family.id: m.RunData(record(), site_log=arrived)}
    literal = [http_connect("lit6")]
    judge = lambda log, proxy_log=literal: [d.signature for d in m.judge_cell(cell, m.RunData(record(), site_log=log, proxy_log=proxy_log), ref, fake_ports(), lambda a: None).differences]      # noqa: E731
    assert "connect-target" in cell.checks
    assert judge(arrived) == [] and judge(fenced()) == ["preconnect.pre ours=none retail=handshake"]
    assert m.judge_cell(cell, m.RunData(record(), site_log=[], proxy_log=literal), ref, fake_ports(), lambda a: None).differences[0].unmeasured
    trusted = record([visit("dual")])
    trusted["tls"] = cells.TLS_RETAIL_CA
    broken = m.control_problems({cell.ref_family.id: m.RunData(trusted, site_log=[])}, [cell.ref_family])
    assert any("fence request" in p for p in broken)


def test_the_case_of_the_preconnect_and_of_the_diagnosis_are_ones_the_executor_reads():
    cell = m.cell_by_id("preconnect-http-proxy")
    parsed = cells.parse_case(m.build_case(cell, fake_ports(), "ca.pem", "g.mmdb"), "ours")
    assert parsed["destinations"] == [] and parsed["road"]["kind"] == "http" and "site_port" not in parsed
    assert m.build_case(cell, fake_ports(), "ca.pem", "g.mmdb")["site_port"] == SITE_PORT, "the executor of this module reads the port from the file"
    for diagnosis in m.PROXY_DIAGNOSES:
        ours = cells.parse_case(m.build_case(diagnosis.cell, fake_ports(), "ca.pem", "g.mmdb"), "ours")
        assert ours["destinations"] == ["lit6", "v6only"] and ours["road"]["kind"] == "https" and ours["h3_visits"] == 0
        retail_case = cells.parse_case(m.build_reference_case(diagnosis.reference, fake_ports(), "ca.pem"), "retail")
        assert retail_case["destinations"] == ["lit6", "v6only"] and retail_case["h3_visits"] == 0
        assert m.run_visits(diagnosis.workload, diagnosis.cell.udp_reference) == 2, "one visit for each destination"
        assert diagnosis.cell.id not in IDS, "a diagnosis is reported, never judged"


def test_the_https_proxy_of_the_diagnosis_offers_http2_and_its_raw_authority_is_reported_as_the_proxy_recorded_it():
    road_h2 = m.H2_ROAD
    assert road_h2.h2 and road_h2.name == "https-h2-v6first" and road_h2 in m.all_roads()
    config = [c for c in m.proxy_configs(m.WHERE_PX, FAKE_HOST, ("c", "k")) if c["name"] == road_h2.name]
    assert len(config) == 1 and config[0]["h2"] is True and proxies.ProxyConfig.from_dict(config[0]).h2
    assert all("h2" not in c for c in m.proxy_configs(m.WHERE_PX, FAKE_HOST, ("c", "k")) if c["name"] != road_h2.name)
    data = m.RunData(record(), proxy_log=[{"form": "h2", "authority": "[2001:db8::1]:443", "outcome": "ok", "status": 200, "target_kind": "lit6"},
                                          {"form": "h2", "authority": "2001:db8::1:443", "outcome": "bad_authority", "status": 400, "target_kind": None},
                                          {"form": "connect", "authority": None, "outcome": "ok"}])
    assert [(r["authority"], r["outcome"], r["status"]) for r in m.authority_records(data)] == [("[2001:db8::1]:443", "ok", 200), ("2001:db8::1:443", "bad_authority", 400)]


def h2_record(authority: Optional[str], outcome: str = "ok", status: int = 200) -> Dict[str, Any]:
    return {"proxy": "https-h2-v6first", "type": "https", "command": "CONNECT", "form": "h2", "authority": authority, "outcome": outcome, "status": status, "target_kind": None, "port": SITE_PORT}


LIT6 = str(lab.SITE6)
V6ONLY = lab.NAMES["v6only"]
LIT6_UNBRACKETED = "h2.authority.lit6 ours=unbracketed expected=bracketed"
V6ONLY_NAME = "h2.authority.v6only ours=name expected=bracketed"
H2_SIGNATURE = LIT6_UNBRACKETED
UNMEASURED_LIT6, UNMEASURED_V6ONLY = "h2.authority.lit6 ours=unmeasured expected=bracketed", "h2.authority.v6only ours=unmeasured expected=bracketed"


def bracketed(address: str = LIT6, port: int = SITE_PORT) -> Dict[str, Any]:
    return h2_record("[%s]:%d" % (address, port))


def bare(address: str = LIT6, port: int = SITE_PORT) -> Dict[str, Any]:
    return h2_record("%s:%d" % (address, port), "bad_authority", 400)


def named(port: int = SITE_PORT) -> Dict[str, Any]:
    return h2_record("%s:%d" % (V6ONLY, port))


@pytest.mark.parametrize("log, signatures", [
    ([bracketed(), bracketed()], []),
    ([bare(), named()], [LIT6_UNBRACKETED, V6ONLY_NAME]),
    ([bracketed(), named()], [V6ONLY_NAME]),
    ([bare(), bracketed()], [LIT6_UNBRACKETED]),
    ([bare(), bare()], [LIT6_UNBRACKETED, "h2.authority.v6only ours=unbracketed expected=bracketed"]),
    ([bracketed(), h2_record("dual.test:%d" % SITE_PORT)], ["h2.authority.v6only ours=other expected=bracketed"]),
    ([h2_record("dual.test:%d" % SITE_PORT)], ["h2.authority.lit6 ours=other expected=bracketed", "h2.authority.v6only ours=other expected=bracketed"]),
    ([bracketed()], [UNMEASURED_V6ONLY]),
    ([named()], [UNMEASURED_LIT6, V6ONLY_NAME]),
    ([bracketed(port=SITE_PORT + 1), bracketed(port=443)], [UNMEASURED_LIT6, UNMEASURED_V6ONLY]),
    ([h2_record(None, "refused_outside_lab", 403)], [UNMEASURED_LIT6, UNMEASURED_V6ONLY]),
    ([{"form": "connect", "target_kind": "lit6", "port": SITE_PORT}], [UNMEASURED_LIT6, UNMEASURED_V6ONLY]),
    ([], [UNMEASURED_LIT6, UNMEASURED_V6ONLY]),
], ids=["both bracketed", "73: unbracketed literal and a name", "the literal bracketed and the name not resolved", "the name not visited", "both unbracketed", "another name", "only another name",
        "no record of the name", "no record of the literal", "other ports", "no authority", "no h2 record", "no record"])
def test_the_raw_authority_of_ours_is_the_bracketed_form_for_the_literal_and_for_the_name_and_an_absent_value_is_red(log, signatures):
    """The engine 73: the literal is expected bracketed as well (the engine 74 writes it as Mozilla does, see the test of the engine 74 below)."""
    found = m.check_h2_authority(log, SITE_PORT, engine=73)
    assert [d.signature for d in found] == signatures
    assert [d.unmeasured for d in found] == [sig.endswith("ours=unmeasured expected=bracketed") for sig in signatures]
    diagnosis = "d-h2-authority-of-an-ipv6-literal"
    verdict = m.judge([m.CellResult(diagnosis, list(found))], [], {}, [diagnosis])
    assert len(verdict.red) == len(signatures)
    assert all("ours=unmeasured" not in sig or any(sig in line and "unmeasured" in line for line in verdict.red) for sig in signatures)
    declared = [entry(cell=diagnosis, signature=sig) for sig in signatures if "unmeasured" not in sig]
    assert len(m.judge([m.CellResult(diagnosis, list(found))], declared, {}, [diagnosis]).red) == sum("unmeasured" in sig for sig in signatures)


UNMEASURED_LIT6_74 = "h2.authority.lit6 ours=unmeasured expected=unbracketed"
LIT6_BRACKETED_74 = "h2.authority.lit6 ours=bracketed expected=unbracketed"


@pytest.mark.parametrize("log, signatures", [
    ([bare(), bracketed()], []),
    ([bare(), bare()], ["h2.authority.v6only ours=unbracketed expected=bracketed"]),
    ([bracketed(), bracketed()], [LIT6_BRACKETED_74]),
    ([bracketed(), named()], [LIT6_BRACKETED_74, V6ONLY_NAME]),
    ([bare(), named()], [V6ONLY_NAME]),
    ([bare(), h2_record("dual.test:%d" % SITE_PORT)], ["h2.authority.v6only ours=other expected=bracketed"]),
    ([h2_record("dual.test:%d" % SITE_PORT)], ["h2.authority.lit6 ours=other expected=unbracketed", "h2.authority.v6only ours=other expected=bracketed"]),
    ([bare()], [UNMEASURED_V6ONLY]),
    ([named()], [UNMEASURED_LIT6_74, V6ONLY_NAME]),
    ([bare(port=SITE_PORT + 1), bracketed(port=443)], [UNMEASURED_LIT6_74, UNMEASURED_V6ONLY]),
    ([], [UNMEASURED_LIT6_74, UNMEASURED_V6ONLY]),
], ids=["literal unbracketed and name bracketed", "both unbracketed", "both bracketed", "literal bracketed and a name", "literal unbracketed and a name", "another name", "only another name",
        "no record of the name", "no record of the literal", "other ports", "no record"])
def test_the_raw_authority_of_the_engine_74_is_the_origin_as_mozilla_writes_it_for_the_literal_and_the_bracketed_form_for_the_resolved_name(log, signatures):
    """Engine source commit 0510a2bbec (StealthConnectTarget.cpp, StealthConnectAuthorityOf): an origin the browser does not replace is returned unchanged, as Firefox 159 Http2StreamTunnel.cpp:309-312 builds it
    (``GetOrigin() + ":" + port``, no brackets, the same as retail); only an address resolved through the proxy is written as an RFC 3986 authority."""
    found = m.check_h2_authority(log, SITE_PORT, engine=74)
    assert [d.signature for d in found] == signatures
    assert [d.unmeasured for d in found] == ["ours=unmeasured" in sig for sig in signatures]
    assert m.check_h2_authority(log, SITE_PORT, engine=75) == found and m.ENGINE_WITH_MOZILLA_AUTHORITY == 74
    assert [m.h2_expected_form(d, 74) for d in m.H2_DESTINATIONS] == ["unbracketed", "bracketed"] and [m.h2_expected_form(d, 73) for d in m.H2_DESTINATIONS] == ["bracketed", "bracketed"]


def test_the_expected_authority_is_the_one_of_the_engine_the_core_is_sealed_to_unless_the_call_names_one(monkeypatch):
    for number, expected in ((73, "bracketed"), (74, "unbracketed")):
        sealed_to(monkeypatch, number)
        assert m.h2_expected_form("lit6") == expected and m.h2_expected_form("v6only") == "bracketed"
        assert [d.signature for d in m.check_h2_authority([bracketed(), bracketed()], SITE_PORT)] == ([] if number == 73 else [LIT6_BRACKETED_74])
        assert [d.signature for d in m.check_h2_authority([bare(), bracketed()], SITE_PORT)] == ([LIT6_UNBRACKETED] if number == 73 else [])


def test_the_authority_is_read_whatever_the_text_of_the_address_and_the_destinations_are_told_apart_by_the_order_of_the_records():
    expanded = "2001:0db8:0651:0000:0000:0000:0000:0065"
    assert m.h2_authority_readings([bracketed(expanded), bracketed(expanded)], SITE_PORT) == {"lit6": "bracketed", "v6only": "bracketed"}
    assert m.h2_authority_readings([bare(expanded), named()], SITE_PORT) == {"lit6": "unbracketed", "v6only": "name"}
    assert m.h2_authority_readings([bare(), bracketed()], SITE_PORT) == {"lit6": "unbracketed", "v6only": "bracketed"}
    assert m.h2_authority_readings([bracketed(), bare()], SITE_PORT) == {"lit6": "bracketed", "v6only": "unbracketed"}
    assert m.h2_authority_readings([named(), bare()], SITE_PORT) == {"lit6": "unbracketed", "v6only": "name"}, "the name is told by its own text, wherever it is"
    assert m.h2_authority_readings([bracketed(lab.SITE6, 443)], SITE_PORT) == {"lit6": m.UNMEASURED, "v6only": m.UNMEASURED}, "the core's own requests (another port) are not the site's"
    assert m.h2_resolved_address("lit6") == lab.SITE6 == m.h2_resolved_address("v6only"), "the name has only the AAAA record of the lab's zone, the site's address"
    assert "A" not in lab.ZONE_RECORDS[V6ONLY] and m.WORKLOADS["h2-authority"]["destinations"] == list(m.H2_DESTINATIONS) == ["lit6", "v6only"]


def test_the_diagnosis_is_judged_for_ours_and_the_retail_run_never_reaches_the_verdict(monkeypatch):
    import inspect

    sealed_to(monkeypatch, 73)

    diagnosis = m.diagnosis_by_id("d-h2-authority-of-an-ipv6-literal")
    assert list(inspect.signature(m.judge_diagnosis).parameters) == ["diagnosis", "ours", "ports"], "no retail argument: the retail run is reported and never judged"
    unbracketed = bare()
    ours_bad, ours_good = m.RunData(record(), proxy_log=[unbracketed, named()]), m.RunData(record(), proxy_log=[bracketed(), bracketed()])
    judged = m.judge_diagnosis(diagnosis, ours_bad, fake_ports())
    assert [d.signature for d in judged.differences] == [LIT6_UNBRACKETED, V6ONLY_NAME] and judged.readings_ours == {"h2.authority.lit6": "unbracketed", "h2.authority.v6only": "name"}
    assert m.judge_diagnosis(diagnosis, ours_good, fake_ports()).differences == []
    # the report keeps retail's records (``authority_records``); the verdict is made of ours alone: undeclared is red, declared is not
    assert m.authority_records(m.RunData(record(), proxy_log=[unbracketed, bracketed()])) == [{"authority": "%s:%d" % (LIT6, SITE_PORT), "outcome": "bad_authority", "status": 400, "target_kind": None},
                                                                                         {"authority": "[%s]:%d" % (LIT6, SITE_PORT), "outcome": "ok", "status": 200, "target_kind": None}]
    bad = m.judge_diagnosis(diagnosis, ours_bad, fake_ports())
    assert len(m.judge([bad], [], {}, [diagnosis.id]).red) == 2
    assert m.judge([bad], [entry(cell=diagnosis.id, signature=LIT6_UNBRACKETED), entry(cell=diagnosis.id, signature=V6ONLY_NAME)], {}, [diagnosis.id]).red == []
    assert len(m.judge([bad], [entry(cell=diagnosis.id, signature=LIT6_UNBRACKETED)], {}, [diagnosis.id]).red) == 1, "one entry for each signature"
    assert m.judge([m.judge_diagnosis(diagnosis, ours_good, fake_ports())], [], {}, [diagnosis.id]).red == []
    assert m.control_problems({}, [diagnosis.reference]) != [] and diagnosis.reference not in m.references_of(list(m.cells_catalogue())), "the retail run of the diagnosis is no reference of a cell"
    launched_not = m.judge_diagnosis(diagnosis, m.RunData(record(launch_ok=False)), fake_ports())
    assert [d.signature for d in launched_not.differences] == ["launch ours=failed:GeoTimezoneError expected=ok"]


def test_the_diagnosis_of_the_engine_74_judges_the_literal_unbracketed_and_the_known_differences_of_the_engine_73_no_longer_apply(monkeypatch):
    sealed_to(monkeypatch, 74)
    diagnosis = m.diagnosis_by_id("d-h2-authority-of-an-ipv6-literal")
    good = m.judge_diagnosis(diagnosis, m.RunData(record(), proxy_log=[bare(), bracketed()]), fake_ports())
    assert good.differences == [] and good.readings_ours == {"h2.authority.lit6": "unbracketed", "h2.authority.v6only": "bracketed"}
    assert m.judge([good], [], {}, [diagnosis.id]).red == []
    old = m.judge_diagnosis(diagnosis, m.RunData(record(), proxy_log=[bracketed(), named()]), fake_ports())
    assert [d.signature for d in old.differences] == [LIT6_BRACKETED_74, V6ONLY_NAME]
    # the entries of the engine 73 (until_engine 74) do not cover the engine 74: both are red there, and the literal unbracketed is no longer a difference to declare
    known = [e for e in m.read_known()["differences"] if e["cell"] == diagnosis.id]
    assert {e["signature"] for e in known} == {LIT6_UNBRACKETED, V6ONLY_NAME} and all(e["until_engine"] == 74 for e in known)
    assert len(m.judge([old], known, {}, [diagnosis.id], engine=74).red) >= 2
    sealed_to(monkeypatch, 73)
    bad73 = m.judge_diagnosis(diagnosis, m.RunData(record(), proxy_log=[bare(), named()]), fake_ports())
    assert [d.signature for d in bad73.differences] == [LIT6_UNBRACKETED, V6ONLY_NAME]
    assert m.judge([bad73], known, {}, [diagnosis.id], engine=73).red == []


def test_the_diagnosis_runs_once_for_each_platform_and_its_ids_are_what_the_known_file_may_name():
    assert "d-h2-authority-of-an-ipv6-literal" in m.judged_ids() and "d-h2-authority-of-an-ipv6-literal" not in IDS
    for platform in PLATFORMS:
        for total in (1, 3, 8):
            assert [p.diagnostics for p in m.plan_parts(m.cells_catalogue(), total, platform)].count(True) == 1, (platform, total)
    with pytest.raises(KeyError):
        m.diagnosis_by_id("no-such-diagnosis")


@pytest.mark.parametrize("log, signature", [
    ([http_connect("lit6")], None), ([http_connect("lit4")], None), ([http_connect("lit4"), http_connect("lit6")], None),
    ([http_connect("name")], "connect.target ours=name expected=literal"),
    ([http_connect("lit4"), http_connect("name")], "connect.target ours=name expected=literal"),
    ([], "connect.target ours=unmeasured expected=literal"),
    ([http_connect("lit6", port=443)], "connect.target ours=unmeasured expected=literal"),
    ([http_connect("lit6", form="absolute", command="GET")], "connect.target ours=unmeasured expected=literal"),
    ([http_connect(None)], "connect.target ours=unmeasured expected=literal"),
], ids=["literal 6", "literal 4", "both literals", "name", "a name among literals", "no record", "another port", "not a CONNECT", "refused target"])
def test_the_target_of_the_connect_of_the_preconnect_is_an_address_and_an_absent_value_is_red(log, signature):
    found = m.check_connect_target(log, SITE_PORT)
    assert (found.signature if found else None) == signature
    assert found is None or found.unmeasured == signature.endswith("ours=unmeasured expected=literal")
    cell = m.cell_by_id("preconnect-http-proxy")
    arrived = fenced({"event": "handshake", "host": m.services.PRE_HOST})
    ref = {cell.ref_family.id: m.RunData(record(), site_log=arrived)}
    differences = m.judge_cell(cell, m.RunData(record(), site_log=arrived, proxy_log=log), ref, fake_ports(), lambda a: None).differences
    assert [d.signature for d in differences] == ([signature] if signature else [])


def test_the_signatures_of_the_known_file_are_the_ones_the_checks_write_and_the_file_names_the_line_of_74():
    entries = {(e["cell"], e["signature"]): e for e in m.read_known()["differences"]}
    h2 = "d-h2-authority-of-an-ipv6-literal"
    written = [(h2, d.signature) for d in m.check_h2_authority([bare(), named()], SITE_PORT, engine=73)] + [("preconnect-http-proxy", m.check_connect_target([http_connect("name")], SITE_PORT).signature)]
    assert written == [(h2, LIT6_UNBRACKETED), (h2, V6ONLY_NAME), ("preconnect-http-proxy", "connect.target ours=name expected=literal")]
    for key in written:
        assert not any(ch.isdigit() for ch in key[1].split("=", 1)[1].split()[0]), "a signature carries no port"
        assert entries[key]["closes"] == "74: E2" and entries[key]["why"].strip(), key
    assert "Http2StreamTunnel.cpp:309-312" in entries[(h2, LIT6_UNBRACKETED)]["why"] and "name" in entries[(h2, V6ONLY_NAME)]["why"]


def test_the_declared_differences_of_e1_are_the_ones_the_columns_write_and_say_the_fact():
    """The engine 73 gives an IPv6 host candidate also on an exit with no UDP (a host candidate needs no packet), built from the declared prefix and a random identifier (run 48654348789, e1-permission and
    e1e-permission-no-udp): both cells read ``host6=other`` against the public address of retail."""
    entries = {}
    for e in m.read_known()["differences"]:
        if e["cell"] in ("e1-permission", "e1e-permission-no-udp"):
            entries.setdefault(e["cell"], {})[e["signature"]] = e
    retail = webrtc([candidate("host", 4, "cli46.lan4"), candidate("host", 6, "cli46.lan6"), candidate("srflx", 4, "rt46.wan4")], [{"family": 4, "protocol": "udp", "matches_host": False}], consecutive=False)
    with_udp = webrtc([candidate("host", 4, "private"), candidate("host", 6, "other"), candidate("srflx", 4, "rt46.wan4"), candidate("srflx", 6, "cli46.lan6"), candidate("srflx", 6, "cli46.lan6")],
                      [{"family": 4, "protocol": "udp", "matches_host": False}] + [{"family": 6, "protocol": "udp", "matches_host": False}] * 2, consecutive=True)
    no_udp_retail = webrtc([candidate("host", 4, "cli46u.lan4"), candidate("host", 6, "cli46u.lan6")], consecutive=False)
    no_udp = webrtc([candidate("host", 4, "private"), candidate("host", 6, "other")], consecutive=True)
    for cell_id, ours, reference in (("e1-permission", with_udp, retail), ("e1e-permission-no-udp", no_udp, no_udp_retail)):
        got, ref = m.readings(record(rtc=ours), dests=[]), m.readings(record(rtc=reference), dests=[])
        written = [d.signature for d in m.compare(got, ref, ref)[0]]
        assert sorted(entries[cell_id]) == sorted(written), "%s: the file declares what the columns write for the measured shape: %s" % (cell_id, written)
        for entry in entries[cell_id].values():
            assert entry["closes"] == "74: E1" and entry["why"].strip()
    assert entries["e1-permission"]["webrtc.relation.host +host6=other -host6=public"]["why"].count("random identifier") == 1
    assert "webrtc.relation +host6=none -host6=public" not in entries["e1e-permission-no-udp"] and not any(sig.startswith("webrtc.relation +") for e in entries.values() for sig in e), "no entry is of the old column"


def test_each_declared_difference_is_reported_seen_or_not_seen_even_when_the_rest_is_red():
    other = entry(cell="proxy-https-v4first")
    third = entry(cell="proxy-http-v6first", signature="h3.dual ours=no-h3 retail=h3/6")
    fourth = entry(cell="context-b", signature="ctx:dual/tcp.dual ours=ok/4/h2 retail=ok/6/h2")
    fifth = entry(cell="e4-v6off", signature="h3.h3hint ours=h3/6 retail=h3/4")
    results = [result("proxy-http-v4first", SIG, "tcp.lit6 ours=error retail=ok/6/h2"), result("proxy-https-v4first"), result("proxy-http-v6first"),
               result("e4-v6off", "launch ours=failed:GeoTimezoneError retail=ok")]
    skipped = {"proxy-http-v6first": m.Perimeter(True, (m.UDP,), ())}
    verdict = m.judge(results, [entry(), other, third, fourth, fifth], skipped, ["proxy-http-v4first", "proxy-https-v4first", "proxy-http-v6first", "e4-v6off"])
    states = {(k["cell"]): k["status"] for k in verdict.known}
    assert states == {"proxy-http-v4first": "seen", "proxy-https-v4first": "not seen", "proxy-http-v6first": "not judged: the column is of a slot this system cannot read",
                      "context-b": "not judged: the cell did not run in this part or on this system", "e4-v6off": "not judged: the browser of the cell did not launch"}
    assert verdict.red, "the rest is red and the calibration is there all the same"
    text = m.render_markdown({"part": "1/1", "platform": "linux", "red": verdict.red, "diagnosis": {}, "os_perimeter": {}, "cells": {}, "known": verdict.known})
    assert "Declared differences (calibration)" in text and "| proxy-http-v4first |" in text and "| not seen |" in text


def test_the_doh_judges_the_names_of_the_page_and_shows_the_other_names_apart():
    page, ice = "dual.test", m.services.STUN_HOST
    asked = lambda *items: [{"service": "doh", "name": n, "type": t} for n, t in items]      # noqa: E731
    assert {page, "v6only.test", "v4only.test", m.services.HINT_HOST} <= m.PAGE_NAMES and ice not in m.PAGE_NAMES
    # the core of today declares v6=0: the page asks A only, and the ICE lookup of the STUN name asks A and AAAA
    today = asked((page, "A"), (ice, "A"), (ice, "AAAA"))
    assert m.check_doh(today, 0) is None, "an AAAA of a name that is not the page's is not a difference of the page"
    assert m.doh_names(today) == "dual.test:A, stun.test (not a name of the page):A+AAAA"
    assert m.check_doh(asked((page, "A"), (page, "AAAA"), (ice, "AAAA")), 0).signature == "doh.types ours=A+AAAA expected=A", "an AAAA for the page's own name is a real difference"
    assert m.check_doh(asked((ice, "A"), (ice, "AAAA")), 0).signature == "doh.types ours=none expected=A" and m.doh_names([]) == "none"
    assert m.check_doh(asked((page, "A"), (page, "AAAA")), 1) is None


def test_retail_that_reaches_a_destination_and_never_over_http3_on_a_network_with_udp_is_a_broken_control():
    for label in ("cli4", "cli6", "cli46"):
        ref = m.Reference(label, "standard")
        good = control_record("6", "6") if label != "cli4" else control_record("error", "4")
        assert m.control_problems({ref.id: good}, [ref]) == [], label
        silent = control_record("6", "6", quic=False) if label != "cli4" else control_record("error", "4", quic=False)
        problems = m.control_problems({ref.id: silent}, [ref])
        assert any("never over HTTP/3 (h3.dual is no-h3)" in p and "prove nothing" in p for p in problems), (label, problems)
    ref = m.Reference("cli46u", "standard")
    assert m.control_problems({ref.id: control_record("6", "6", quic=False)}, [ref]) == [], "cli46u drops UDP: there is no HTTP/3 to reach"
    only_one = control_record("6", "6")
    only_one.record["visits"] = [v for v in only_one.record["visits"] if not (v["dest"] == "lit4" and v["n"] == 2)]
    named = m.control_problems({"cli46/standard": only_one}, [m.Reference("cli46", "standard")])
    assert len(named) == 1 and "lit4" in named[0]


def test_retail_that_reaches_the_ipv6_literal_without_http3_on_a_network_with_udp_is_a_sound_control_and_a_name_without_it_is_not():
    """Firefox never uses an Alt-Svc mapping for an IPv6 literal origin (Firefox 159, FIREFOX_159_0_RELEASE 9a2dc53c369c7ae5172018b35988e1d2ffeff402: netwerk/protocol/http/AlternateServices.cpp:320-322, 467-571, 792-826, 977-1033, nsHttpChannel.cpp:8264): the literal stays on HTTP/2 whatever the network carries, while a name does not."""
    for label in ("cli6", "cli46"):
        ref = m.Reference(label, "standard")
        records = control_record("6", "6")
        records.record["visits"] = [v for v in records.record["visits"] if not (v["dest"] == "lit6" and v["n"] == 2)]
        reading = m.readings(records.record)
        assert reading["tcp.lit6"] == "ok/6/h2" and reading["h3.lit6"] == "no-h3" and reading["h3.dual"] == "h3/6"
        assert m.control_problems({ref.id: records}, [ref]) == [], label
        named = control_record("6", "6")
        named.record["visits"] = [v for v in named.record["visits"] if not (v["dest"] == "dual" and v["n"] == 2)]
        problems = m.control_problems({ref.id: named}, [ref])
        assert len(problems) == 1 and "never over HTTP/3 (h3.dual is no-h3)" in problems[0], (label, problems)


def test_the_report_opens_with_the_line_of_issue_651_for_each_cell():
    cell = {"references": ["cli46/standard"], "status": "RED", "declared_v6": 0, "rows": [{"signature": "zone.timezone ours=Europe/Berlin expected=Europe/Lisbon", "status": "differs"}],
            "readings_ours": {"tcp.dual": "ok/4/h2", "tcp.v6only": "error", "tcp.lit6": "ok/6/h2", "webrtc.reflexive": "srflx/udp/4/public"},
            "readings_retail": {"tcp.dual": "ok/6/h2", "tcp.v6only": "ok/6/h2", "tcp.lit6": "ok/6/h2", "webrtc.reflexive": "rel:srflx/6/udp/matches_host=False|srflx/udp/4/public|srflx/udp/6/public"}}
    report = {"part": "1/3", "platform": "linux", "red": ["x"], "diagnosis": {}, "os_perimeter": {}, "cells": {"direct-cli46": cell, "context-c": {**cell, "rows": [], "declared_v6": None}}}
    rows = m.summary_rows(report)
    assert rows[0] == {"cell": "direct-cli46", "v6 declared (ours vs expected)": "0 vs 1", "tcp.dual": "ok/4/h2 vs ok/6/h2", "tcp.v6only": "error vs ok/6/h2", "tcp.lit6": "ok/6/h2 vs ok/6/h2",
                       "IPv6 srflx": "no vs yes", "zone": "ours=Europe/Berlin expected=Europe/Lisbon"}
    assert rows[1]["v6 declared (ours vs expected)"] == "? vs -" and rows[1]["zone"] == "-"
    text = m.render_markdown(report)
    assert text.index("The line of issue 651") < text.index("- RED") < text.index("| cell | retail reference |")
    assert "| direct-cli46 | 0 vs 1 | ok/4/h2 vs ok/6/h2 | error vs ok/6/h2 | ok/6/h2 vs ok/6/h2 | no vs yes | ours=Europe/Berlin expected=Europe/Lisbon |" in text


def test_the_names_a_run_asked_the_dns_of_the_lab_are_read_in_the_format_of_the_doh_with_the_names_of_the_page_first():
    page, ice = "dual.test", m.services.STUN_HOST
    asked = lambda *items: [{"name": n, "type": t, "family": 4, "client": "cli46", "ns": "x", "transport": "udp"} for n, t in items]      # noqa: E731
    log = asked((ice, "A"), (page, "HTTPS"), (page, "AAAA"), (page, "A"), (ice, "AAAA"), (page, "A"))
    assert m.dns_names(log) == "dual.test:A+AAAA+HTTPS, stun.test (not a name of the page):A+AAAA", "the page first, the others marked, the types sorted"
    assert m.dns_names([]) == "none" and m.dns_names(asked((page, "PTR"))) == "none"
    assert m.dns_names(asked((m.services.HINT_HOST, "HTTPS"))) == "%s:HTTPS" % m.services.HINT_HOST
    assert m.dns_queries(log) == [[ice, "A"], [page, "HTTPS"], [page, "AAAA"], [page, "A"], [ice, "AAAA"]], "the order they arrived, a pair once"


def test_the_types_that_are_not_a_aaaa_or_https_are_counted_apart_and_never_named():
    page = "dual.test"
    log = [{"name": page, "type": t} for t in ("A", "PTR", "SOA", "PTR", "TYPE99", "HTTPS")] + [{"name": "other.test", "type": "TXT"}, {"name": "no-type.test"}]
    assert m.dns_other_types(log) == "PTR:2, SOA:1, TXT:1, TYPE99:1"
    assert m.dns_names(log) == "dual.test:A+HTTPS", "a name asked only a type of the others is not listed with them"
    assert m.dns_other_types([{"name": page, "type": "A"}]) == "none"
    assert [p[1] for p in m.dns_queries(log)] == ["A", "PTR", "SOA", "TYPE99", "HTTPS", "TXT"], "the pairs of the diagnosis hold every type"
    assert m.dns_report(log) == {"dns.names": "dual.test:A+HTTPS", "dns.other_types": "PTR:2, SOA:1, TXT:1, TYPE99:1"}


def test_the_dns_names_are_in_the_readings_of_ours_and_the_report_and_never_in_the_comparison():
    cell = m.cell_by_id("direct-cli46")
    refs = refs_for(cell, standard_record())
    zone_of = {m.address_seen("cli46", 6): "Europe/Lisbon"}.get
    quiet = m.judge_cell(cell, run(standard_record(), declared(1)), refs, fake_ports(), zone_of)
    asked = [{"name": "dual.test", "type": t} for t in ("A", "AAAA", "HTTPS")] + [{"name": "dual.test", "type": "PTR"}]
    loud = m.judge_cell(cell, run(standard_record(), declared(1), dns_log=asked + lab_rows(standard_record())), refs, fake_ports(), zone_of)
    assert quiet.differences == loud.differences == [] and quiet.reference_problems == loud.reference_problems == []
    assert quiet.readings_ours["dns.names"] == "h3hint.test:A+AAAA" and quiet.readings_ours["dns.other_types"] == "none", "a run that reached h3hint asked its address records: no question at all would be https_rr not measured"
    assert loud.readings_ours["dns.names"] == "dual.test:A+AAAA+HTTPS, h3hint.test:A+AAAA" and loud.readings_ours["dns.other_types"] == "PTR:1"
    assert not any(k.startswith("dns.") for k in loud.readings_retail), "retail's readings are the columns; the names are only shown"
    other = [{"name": "dual.test", "type": "A"}] + lab_rows(standard_record())
    assert m.judge_cell(cell, run(standard_record(), declared(1), dns_log=other), refs, fake_ports(), zone_of).differences == [], "a difference only in dns.names is not a difference"
    # the DoH cell: the names of the DNS do not enter its check either
    socks = m.cell_by_id("proxy-socks5-both-v6first")
    connect = [{"command": "CONNECT", "port": SITE_PORT, "atyp": 4, "outcome": "ok"}]
    echo = [{"service": "echo", "family": 6, "host": "icanhazip.com"}]
    doh = [{"service": "doh", "type": "A", "name": "dual.test"}, {"service": "doh", "type": "AAAA", "name": "dual.test"}] + lab_rows(standard_record())
    base = dict(proxy_log=connect, echo_log=echo, doh_log=doh)
    refs_socks = {"cli46/standard": run(standard_record())}
    judged = lambda log: m.judge_cell(socks, run(standard_record(), declared(1), dns_log=log, **base), refs_socks, fake_ports(), lambda a: None).differences      # noqa: E731
    assert judged([]) == judged(asked) == []
    text = m.render_markdown({"part": "1/1", "platform": "linux", "red": [], "diagnosis": {}, "os_perimeter": {},
                              "cells": {"direct-cli46": {"references": [], "status": "same", "rows": [], "readings_ours": loud.readings_ours, "readings_retail": {}, "declared_v6": 1}}})
    assert "Names our browser asked the lab's DNS (reported, never judged)" in text and "| direct-cli46 | dual.test:A+AAAA+HTTPS, h3hint.test:A+AAAA | PTR:1 |" in text
    assert m.RunData(standard_record()).dns_log == [], "a run that has no record of the DNS has no query"


def test_a_road_with_no_udp_is_not_judged_on_the_srflx_relation_against_a_reference_that_has_udp():
    """The relation of the server-reflexive candidates is read against the reference of the UDP: on a road with no UDP (the reference of the UDP is cli46u) ours and retail both have no server-reflexive
    candidate, while the reference of the families (cli4, which carries UDP) has one. Read against that one, the column said ``+srflx4=no -srflx4=yes`` for a road that is its own reference."""
    udp_less = record(rtc=webrtc([candidate("host", None, "mdns")]))
    with_udp = record(rtc=webrtc([candidate("host", None, "mdns"), candidate("srflx", 4, "rt4.wan4")], [{"family": 4, "protocol": "udp", "matches_host": False}]))
    ours, family_ref, udp_ref = (m.readings(r, dests=[]) for r in (udp_less, with_udp, udp_less))
    assert m.compare(ours, family_ref, udp_ref) == ([], []), "the road agrees with the reference that carries what the road carries"
    assert [d.signature for d in m.compare(ours, family_ref, family_ref)[0]] == ["webrtc.reflexive +none -rel:srflx/4/udp/matches_host=False -srflx/udp/4/public", "webrtc.relation.srflx +srflx4=no -srflx4=yes"]


def test_the_host_relation_is_read_against_the_reference_of_the_families_and_the_srflx_one_against_the_udp_one():
    host_other, host_public = record(rtc=webrtc([candidate("host", 6, "other")])), record(rtc=webrtc([candidate("host", 6, "cli46.lan6")]))
    ours, same, different = (m.readings(r, dests=[]) for r in (host_other, host_other, host_public))
    assert [d.signature for d in m.compare(ours, same, different)[0]] == [], "the reference of the UDP does not judge the host candidates"
    assert [d.signature for d in m.compare(ours, different, same)[0]] == ["webrtc.relation.host +host6=other -host6=public"], "the reference of the families does"
    no_srflx, srflx = (m.readings(record(rtc=webrtc([candidate("host", 6, "other")] + extra)), dests=[]) for extra in ([], [candidate("srflx", 6, "px.wan6")]))
    assert [d.column for d in m.compare(no_srflx, no_srflx, srflx)[0]] == ["webrtc.reflexive", "webrtc.relation.srflx"], "the reference of the UDP judges the server-reflexive candidates"
    assert m.compare(no_srflx, srflx, no_srflx)[0] == [], "the reference of the families does not"


def test_the_exits_with_only_ipv6_declare_what_run_48654348789_read_and_name_the_line_that_closes_them():
    """Behind a SOCKS5 proxy whose exit has only IPv6 the DoH bootstrap of the core (one IPv4 address, prefs.py) is out of reach: nothing resolves, whatever the UDP mode. A machine declared with a private IPv4
    address has two host candidates more than a retail home that has only IPv6, on every proxy road with such an exit."""
    bootstrap = "74: il bootstrap del DoH segue le famiglie dell'uscita (oggi solo IPv4, core prefs.py:468)"
    host = "74: da assegnare (macchina dichiarata con IPv4 privato anche con uscita solo IPv6)"
    declared: Dict[str, Dict[str, str]] = {}
    for e in m.read_known()["differences"]:
        if "os" not in e:      # the entries that hold on both systems; those of one system (os) are the exact set of test_the_entries_of_the_file_that_name_an_os_are_ones_the_system_runs_and_write_the_difference_the_comparison_writes
            declared.setdefault(e["cell"], {})[e["signature"]] = e["closes"]
    for cell, h3 in (("proxy-socks5-both-v6", "h3/6"), ("proxy-socks5-none-v6", "no-h3"), ("proxy-socks5-v4-v6", "no-h3")):      # the protocol of the first visit to h3hint (a destination with an HTTPS record) is no longer in the signature
        wanted = {"tcp.dual ours=error retail=ok/6/h2": bootstrap, "tcp.h3hint ours=error retail=ok/6": bootstrap, "tcp.v6only ours=error retail=ok/6/h2": bootstrap,
                  "doh.types ours=none expected=A+AAAA": bootstrap, "webrtc.host +host/tcp/-/mdns +host/udp/-/mdns": host}
        wanted.update({"h3.%s ours=n/a retail=%s" % (dest, h3): bootstrap for dest in ("dual", "h3hint", "v6only")})
        if cell == "proxy-socks5-both-v6":      # run 48691380194, part 8 (webrtc.stun): ours does not resolve the STUN name, so its one srflx6 is answered by the literal only, retail's two by the literal and the name
            wanted["webrtc.reflexive -rel:srflx/6/udp/matches_host=False -srflx/udp/6/public"] = bootstrap
        assert declared[cell] == wanted, cell
    for cell in ("proxy-http-v6", "proxy-https-v6"):
        assert declared[cell] == {"webrtc.host +host/tcp/-/mdns +host/udp/-/mdns": host}, cell
    alt_svc = "75: E5 (record HTTPS dietro SOCKS4)"
    assert declared["proxy-socks5-extra-v4"] == {"doh.types ours=A+AAAA expected=A": "74: E4"}      # run 48726788097: the HTTPS record is asked behind every SOCKS5 road, so only the SOCKS4 cells keep the difference
    for cell, sigs in declared.items():
        for sig, closes in sigs.items():
            assert not (sig.startswith("tcp.h3hint") and re.search(r"/h\d", sig)), (cell, sig, "the protocol of the first visit to a destination with an HTTPS record is a reading, never in a signature")
            if sig.startswith("https_rr."):
                assert cell.startswith("proxy-socks4-") and sig == "https_rr.h3hint ours=no retail=yes" and closes == alt_svc, (cell, sig, "the HTTPS record ours never asks behind a SOCKS4 proxy; an HTTP or an HTTPS proxy is not judged on it")
    assert not [cell for cell, sigs in declared.items() if cell.startswith(("proxy-http-", "proxy-https-")) and any(sig.startswith("https_rr.") for sig in sigs)]


# ---------------------------------------------------------------------------------------------------------------------------------------------- the STUN server of each server-reflexive candidate

def srflx_at(address_class: str, port: int = 50000, family: int = 6, kind: str = "srflx") -> Dict[str, Any]:
    return {**candidate(kind, family, address_class), "port": port}


def answered(via: str, mapped: str, port: int = 50000) -> Dict[str, Any]:
    """A record of the lab's STUN: the ICE server of the page the request reached, the source port, the class of the address it reported back."""
    return {"service": "stun", "family": 6, "client": "cli6", "ns": "x", "via": via, "port": port, "mapped": mapped}


def test_each_srflx_candidate_reads_the_stun_servers_that_answered_it():
    wan = "rt6.wan6"
    retail = record(rtc=webrtc([candidate("host", 6, "cli6.lan6"), srflx_at(wan), srflx_at(wan)]))
    both = [answered("lit6", wan), answered("name", wan)]
    assert m.stun_sources(retail, both) == "srflx/udp/6/rt6.wan6<-lit6+name|srflx/udp/6/rt6.wan6<-lit6+name", "two candidates of the same class and port, each read with the two servers that answered"
    ours = record(rtc=webrtc([candidate("host", 6, "cli6.lan6"), srflx_at(wan)]))
    assert m.stun_sources(ours, [answered("lit6", wan)]) == "srflx/udp/6/rt6.wan6<-lit6"
    assert m.stun_sources(ours, [answered("lit6", wan), answered("lit6", wan)]) == "srflx/udp/6/rt6.wan6<-lit6", "the same server twice is named once"


def test_a_run_with_no_srflx_candidate_reads_none_and_a_candidate_with_no_answer_reads_a_question_mark():
    assert m.stun_sources(record(rtc=webrtc([candidate("host", 6, "cli6.lan6")])), [answered("lit6", "rt6.wan6")]) == "none"
    assert m.stun_sources(record(rtc=None), []) == "none" and m.stun_sources(record(), []) == "none"
    assert m.stun_sources(record(rtc=webrtc([srflx_at("rt6.wan6", kind="relay")])), [answered("name", "rt6.wan6")]) == "none", "only the server-reflexive candidates are read"
    lone = record(rtc=webrtc([srflx_at("rt6.wan6"), srflx_at("rt4.wan4", family=4)]))
    assert m.stun_sources(lone, []) == "srflx/udp/6/rt6.wan6<-?|srflx/udp/4/rt4.wan4<-?"
    assert m.stun_sources(lone, [answered("lit4", "rt4.wan4")]) == "srflx/udp/6/rt6.wan6<-?|srflx/udp/4/rt4.wan4<-lit4", "an answer is attributed by its class: the other candidate keeps its question mark"


def test_an_answer_of_another_port_is_not_attributed_to_a_candidate():
    ours = record(rtc=webrtc([srflx_at("rt6.wan6", port=50000)]))
    assert m.stun_sources(ours, [answered("name", "rt6.wan6", port=50001)]) == "srflx/udp/6/rt6.wan6<-?"
    assert m.stun_sources(ours, [answered("name", "rt6.wan6", port=50001), answered("lit6", "rt6.wan6", port=50000)]) == "srflx/udp/6/rt6.wan6<-lit6"
    assert m.stun_sources(ours, [answered("name", "rt4.wan4", port=50000)]) == "srflx/udp/6/rt6.wan6<-?", "another class is not the candidate's answer either"


def test_the_stun_server_of_a_candidate_is_reported_and_never_compared():
    cell = m.cell_by_id("direct-cli46")
    rec = standard_record()
    rec["webrtc"] = webrtc([candidate("host", 6, "cli46.lan6"), srflx_at("rt46.wan6"), srflx_at("rt46.wan6")])
    refs = refs_for(cell, rec)
    zone_of = {m.address_seen("cli46", 6): "Europe/Lisbon"}.get
    plain = m.judge_cell(cell, run(copy.deepcopy(rec), declared(1)), refs, fake_ports(), zone_of)
    loud = m.judge_cell(cell, run(copy.deepcopy(rec), declared(1), stun_log=[answered("lit6", "rt46.wan6")]), refs, fake_ports(), zone_of)
    assert plain.differences == loud.differences == [] and plain.readings_ours == loud.readings_ours and plain.readings_retail == loud.readings_retail, "a run that differs only in the server of the candidates differs in nothing"
    assert not any("stun" in key for key in list(loud.readings_ours) + list(loud.readings_retail)), "the server of a candidate is no reading"
    assert m.judge([plain], [], {}, ["direct-cli46"]).red == m.judge([loud], [], {}, ["direct-cli46"]).red == []
    retail_runs = {r.id: run(copy.deepcopy(rec), stun_log=[answered("lit6", "rt46.wan6"), answered("name", "rt46.wan6")]) for r in cell.references}
    reported = m.stun_report(cell, run(copy.deepcopy(rec), declared(1), stun_log=[answered("lit6", "rt46.wan6")]), retail_runs)
    assert reported == {"ours": "srflx/udp/6/rt46.wan6<-lit6|srflx/udp/6/rt46.wan6<-lit6", "retail": "srflx/udp/6/rt46.wan6<-lit6+name|srflx/udp/6/rt46.wan6<-lit6+name"}
    assert m.stun_report(cell, run(record(rtc=None)), retail_runs) is None, "a cell that has no WebRTC has nothing to report"
    assert m.RunData(standard_record()).stun_log == []


def test_the_stun_servers_are_a_table_of_the_report_and_wired_in_the_executor_of_the_matrix():
    entry = {"references": [], "status": "same", "rows": [], "readings_ours": {}, "readings_retail": {}, "declared_v6": 1,
             "webrtc.stun": {"ours": "srflx/udp/6/rt6.wan6<-lit6", "retail": "srflx/udp/6/rt6.wan6<-lit6+name|srflx/udp/6/rt6.wan6<-lit6+name"}}
    text = m.render_markdown({"part": "1/1", "platform": "linux", "red": [], "diagnosis": {}, "os_perimeter": {}, "cells": {"direct-cli46": entry, "other": {**entry, "webrtc.stun": None}}})
    assert "STUN server of each server-reflexive candidate (reported, never judged)" in text
    assert "| direct-cli46 | srflx/udp/6/rt6.wan6<-lit6 | srflx/udp/6/rt6.wan6<-lit6+name\\|srflx/udp/6/rt6.wan6<-lit6+name |" in text and "| other |" not in text.split("STUN server of each")[1]
    quiet = m.render_markdown({"part": "1/1", "platform": "linux", "red": [], "diagnosis": {}, "os_perimeter": {}, "cells": {"direct-cli46": {**entry, "webrtc.stun": None}}})
    assert "STUN server of each" not in quiet
    source = (HERE / "test_dualstack_matrix_e2e.py").read_text(encoding="utf-8")
    assert 'stun_log=[r for r in site if r.get("service") == "stun"]' in source, "the executor hands the records of the STUN of the run's slice to RunData"
    assert '"webrtc.stun": matrix.stun_report(' in source, "the cell entry of the JSON report carries webrtc.stun"


def test_the_doh_report_shows_the_https_record_asked_for_a_name_and_for_a_name_of_the_service_binding():
    hint, port = m.services.HINT_HOST, 8443
    asked = lambda *items: [{"service": "doh", "name": n, "type": t} for n, t in items]      # noqa: E731
    shown = m.doh_names(asked((hint, "A"), (hint, "HTTPS"), ("_%d._https.dual.test" % port, "HTTPS")))
    assert shown == "%s:A+HTTPS, _%d._https.dual.test (not a name of the page):HTTPS" % (hint, port), "the report of the DoH shows the HTTPS question, the service binding name included"
    assert m.doh_names(asked((hint, "A"), (hint, "AAAA"))) == "%s:A+AAAA" % hint and m.doh_names(asked((hint, "TXT"))) == "none"
