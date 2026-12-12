"""scripts/ci_lab_geoip.py: the GeoIP database of a CI leg is made by the repository, the same bytes on every run, and a leg says what it ran with."""
import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("ci_lab_geoip_under_test", ROOT / "scripts" / "ci_lab_geoip.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lab = _load()
EXITS = {"germany": lab.addr(1, 178, 10, 5), "japan": lab.addr(1, 0, 16, 5), "india": lab.addr(1, 6, 0, 5), "australia": lab.addr(1, 0, 4, 5),
         "brazil": lab.addr(1, 178, 32, 5), "united_states": lab.addr(1, 32, 239, 5)}


@pytest.fixture
def database(tmp_path):
    path = tmp_path / lab.FILE_NAME
    path.write_bytes(lab.build_bytes())
    return path


def test_the_same_bytes_on_every_run_and_the_pin_is_their_hash():
    first, second = lab.build_bytes(), lab.build_bytes()
    assert first == second
    pin = lab.load_pin(ROOT / "ci" / "geoip.json")
    assert lab.sha256_of_bytes(first) == pin["mmdb_sha256"], "the table of scripts/ci_lab_geoip.py and ci/geoip.json changed apart"
    assert len(first) == pin["mmdb_bytes"]


def test_the_exits_of_the_realness_suite_are_the_networks_of_the_database():
    support = (ROOT / "tests" / "_realness_support.py").read_text(encoding="utf-8")
    for label, address in EXITS.items():
        assert '"%s": _address(%s)' % (label, ", ".join(address.split("."))) in support, "%s moved in tests/_realness_support.py" % label
        net = ".".join(address.split(".")[:3]) + ".0/24"
        assert net in lab.NETWORKS, "%s (%s) is not a network of the lab database" % (label, address)


@pytest.mark.parametrize("mode", ["MODE_MMAP_EXT", "MODE_MMAP", "MODE_FILE", "MODE_MEMORY"])
def test_every_reader_of_maxminddb_opens_it(database, mode):
    maxminddb = pytest.importorskip("maxminddb")
    if not hasattr(maxminddb, mode):
        pytest.skip("no %s in this maxminddb" % mode)
    with maxminddb.open_database(str(database), mode=getattr(maxminddb, mode)) as reader:
        record = reader.get(EXITS["germany"])
    assert record["country"]["iso_code"] == "DE" and record["location"]["time_zone"] == "Europe/Berlin"


def test_the_core_reads_what_it_reads_from_it(database):
    from invisible_core._geo import ip_to_coordinates, ip_to_country, ip_to_timezone

    for cidr, (country, zone, lat, lon) in lab.NETWORKS.items():
        ip = cidr.split("/")[0].rsplit(".", 1)[0] + ".5"
        assert ip_to_country(ip, database) == country
        assert ip_to_timezone(ip, database) == zone
        assert ip_to_coordinates(ip, database) == (lat, lon)


def test_the_core_reads_the_ipv6_networks_of_the_lab_and_they_are_global_unicast_it_accepts(database):
    """The dual-stack lab's public IPv6 prefixes (tests/_dualstack_lab.py takes them from NETWORKS6): the core finds each one, and none is documentation, Teredo or 6to4."""
    import ipaddress

    from invisible_core._geo import ip_to_coordinates, ip_to_country, ip_to_timezone

    assert lab.NETWORKS6, "the lab database has no IPv6 network"
    for cidr, (country, zone, lat, lon) in lab.NETWORKS6.items():
        network = ipaddress.ip_network(cidr)
        for offset in (2, (1 << 64) + 2):      # a client of the first /64, and a router of the link /64
            ip = str(network.network_address + offset)
            assert ip_to_country(ip, database) == country
            assert ip_to_timezone(ip, database) == zone
            assert ip_to_coordinates(ip, database) == (lat, lon)
        assert network.network_address in ipaddress.ip_network(lab.addr6(0x3000, 0, 0, 0, 0, 0, 0, 0) + "/5"), "%s is outside 3000::/5" % cidr
        assert not network.overlaps(ipaddress.ip_network(lab.addr6(0x2001, 0xDB8, 0, 0, 0, 0, 0, 0) + "/32")), "%s overlaps the documentation range" % cidr


@pytest.mark.parametrize("address", ["198.51.100.4", "198.51.100.5", "198.51.100.6", "198.51.100.9", "203.0.113.7", "192.0.2.1", "192.0.2.53",
                                     "192.0.2.77", "127.0.0.1", "2001:db8::1", "::1"])
def test_an_address_that_is_not_in_it_is_not_in_the_database_and_never_an_error(database, address):
    from invisible_core._geo import GeoTimezoneError, ip_to_country, ip_to_timezone

    assert ip_to_country(address, database) is None
    with pytest.raises(GeoTimezoneError) as caught:
        ip_to_timezone(address, database)
    assert caught.value.kind == "ip_not_in_db"


def test_a_writer_that_no_longer_makes_the_pinned_bytes_is_refused_and_exports_nothing(tmp_path, monkeypatch, capsys):
    pin = tmp_path / "geoip.json"
    pin.write_text(json.dumps({"mmdb_sha256": "0" * 64}), encoding="utf-8")
    env_file = tmp_path / "github_env"
    monkeypatch.setenv("GITHUB_ENV", str(env_file))
    code = lab.main(["build", "--pin", str(pin), "--dest", str(tmp_path / "dest")])
    assert code == 1 and not env_file.exists() and not (tmp_path / "dest" / lab.FILE_NAME).exists()
    assert "change both in one commit" in capsys.readouterr().err


def test_a_pin_that_is_not_a_pin_is_refused(tmp_path):
    bad = tmp_path / "geoip.json"
    for text in ("not json", "{}", json.dumps({"mmdb_sha256": "xyz"})):
        bad.write_text(text, encoding="utf-8")
        with pytest.raises(lab.Refused):
            lab.load_pin(bad)


def test_the_evidence_is_what_the_environment_says(tmp_path):
    db = tmp_path / "db.mmdb"
    db.write_bytes(b"x")
    assert lab.evidence({lab.ENV: str(db)})["exists"] is True
    assert lab.evidence({}) == {"env": "", "exists": False, "sha256": None}
    assert lab.evidence({lab.ENV: str(tmp_path / "no")}) == {"env": str(tmp_path / "no"), "exists": False, "sha256": None}


def test_the_evidence_command_writes_the_file_the_judge_reads(tmp_path, monkeypatch):
    out = tmp_path / "result" / "geoip.json"
    monkeypatch.delenv(lab.ENV, raising=False)
    assert lab.main(["evidence", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {"env": "", "exists": False, "sha256": None}


@pytest.mark.parametrize("address", [lab.addr(20, 118, 230, 145), lab.addr(8, 8, 8, 8), lab.addr(1, 178, 11, 5), lab.addr(52, 0, 0, 1), lab.addr(223, 255, 255, 1)])
def test_a_public_address_that_is_not_a_lab_network_answers_the_declared_record(database, address):
    """A launch with no proxy asks the database for the egress address of the runner, which is not known in advance (run 43351424907 of PR 486: 495
    errors "egress IP ... not present in the geoip database", every one from a test that launches without a proxy). One declared record answers it."""
    from invisible_core._geo import ip_to_country, ip_to_timezone

    country, zone, _lat, _lon = lab.FALLBACK
    assert ip_to_country(address, database) == country and ip_to_timezone(address, database) == zone


def test_the_fallback_cuts_out_every_network_of_the_table_and_every_reserved_range():
    import ipaddress

    cut = lab.fallback_networks()
    for net in [ipaddress.ip_network(c) for c in lab.NETWORKS] + list(lab.RESERVED):
        assert not any(n.overlaps(net) for n in cut), "%s is covered by the fallback" % net
    assert sum(n.num_addresses for n in cut) + sum(ipaddress.ip_network(c).num_addresses for c in lab.NETWORKS) + sum(n.num_addresses for n in lab.RESERVED) == 1 << 32


@pytest.mark.parametrize("exit_name", [pytest.param("EXIT", id="exit"), pytest.param("SECOND_EXIT", id="second_exit")])
def test_the_exit_of_the_fake_proxy_is_in_the_database_with_a_country_a_zone_and_a_position(database, exit_name):
    """The core follows the exit of the proxy of a context and looks it up in the database (``_udp_exit.own_proxy_context`` to ``_geo.ip_to_timezone``), and
    refuses an exit that is not there ("egress IP ... not present in the geoip database": 14 reds of ``wrapper.e2e.context.egress`` in run 48882421045 for the
    exit of the session, and the second proxy of ``test_webrtc_realness.py`` in the same run). Both exits of the fake proxies of the tests
    (``_socks_servers.EXIT`` and ``SECOND_EXIT``, imported, not written again here) are a record of the database, and the zone is a valid IANA one."""
    import zoneinfo

    import _socks_servers
    from invisible_core._geo import ip_to_coordinates, ip_to_country, ip_to_timezone

    exit_ip = getattr(_socks_servers, exit_name)       # by name, in the body: a collection that imports SECOND_EXIT is an import error on the code before it existed
    country = ip_to_country(exit_ip, database)
    assert country is not None, "%s is not in the database: a context behind the proxy that leaves from it is refused" % exit_ip
    assert isinstance(country, str) and len(country) == 2 and country.isupper()
    zone = ip_to_timezone(exit_ip, database)
    assert zone == lab.FAKE_PROXY_EXITS[exit_ip + "/32"][1]
    zoneinfo.ZoneInfo(zone)
    latitude, longitude = ip_to_coordinates(exit_ip, database)
    assert -90 <= latitude <= 90 and -180 <= longitude <= 180


def test_the_two_fake_proxies_leave_from_a_different_country_and_a_different_zone(database):
    """The tests with two proxies (a session and a context of its own) tell the two contexts apart by where each one leaves from."""
    from _socks_servers import EXIT, SECOND_EXIT
    from invisible_core._geo import ip_to_country, ip_to_timezone

    assert EXIT != SECOND_EXIT
    assert ip_to_country(EXIT, database) != ip_to_country(SECOND_EXIT, database)
    assert ip_to_timezone(EXIT, database) != ip_to_timezone(SECOND_EXIT, database)


def test_the_exits_of_the_fake_proxies_are_single_documentation_addresses_that_no_other_record_covers():
    """A fake proxy exit sits in a reserved range (the documentation addresses of the lab) and is the only address of its record: the rest of the range
    stays "not in the database" (the DoH bootstrap 192.0.2.53, the servers of the tests), the six exits of the lab keep their /24, and the fallback
    covers none of it."""
    import ipaddress

    cut = lab.fallback_networks()
    assert lab.FAKE_PROXY_EXITS, "no fake proxy exit in the lab database"
    for cidr, (country, zone, _lat, _lon) in lab.FAKE_PROXY_EXITS.items():
        network = ipaddress.ip_network(cidr)
        assert network.prefixlen == 32, "%s is more than one address" % cidr
        assert any(network.subnet_of(reserved) for reserved in lab.RESERVED), "%s is not in a reserved (documentation) range" % cidr
        assert not any(network.overlaps(ipaddress.ip_network(other)) for other in lab.NETWORKS), "%s overlaps a network of the lab" % cidr
        assert not any(n.overlaps(network) for n in cut), "%s is covered by the fallback" % cidr
        assert network.network_address != ipaddress.ip_address("192.0.2.53"), "%s is the DoH bootstrap of the tests" % cidr
        assert network.network_address != ipaddress.ip_address(lab.addr(198, 51, 100, 9)), "%s is the address the lab holds on lo" % cidr
