"""The lab's gateway can have an IPv6 exit: the fake STUN answers an IPv6 mapped address, the relay carries an IPv6 destination (ATYP 4), and the echoes answer both families.

The declared network of the engine 74 is two fields (``v4=..;v6=<0|1>``): the IPv6 address of the machine is not declared, the engine OBSERVES it from the exit with a STUN
binding sent toward an IPv6 literal of the list of the pref ``stealthfox.network.exit_stun_servers``, through the relay when the proxy is SOCKS5. An e2e test that wants the
engine to show the IPv6 host candidate (``test_declared_host_network_e2e.py``) therefore needs a SOCKS5 gateway whose exit has IPv6 and whose relay reaches a STUN server by an
IPv6 literal. This file holds the lab to that: it is the part of the lab those tests stand on, and it needs no browser.

* ``FakeStun`` answers with an IPv6 mapped address (family 2, 16 bytes XORed with the cookie and the transaction id), whether it listens on IPv4 or on ``::1``;
* a ``coherent(exit_ip6=...)`` gateway: its relay carries a Binding request sent to :data:`V6_STUN_NUMBER` (ATYP 4) and answers it as from that literal, with the IPv6 exit;
* the exit the core measures through it has both families and a ``coherent`` UDP verdict (the relay carries each family the exit has, with the same address), and
  ``measure_servers`` names the IPv6 server in the form the list takes;
* every Binding request a fake STUN server of the gateway receives is written down, and the record is left at the close (``stun-bindings.json``, next to
  ``refused-destinations.json`` under ``$RUNNER_TEMP/invpw-evidence/<gateway>/``, written even when empty, nothing off a runner): the time, the family of the server
  (4 or 6), the destination the client named through the relay (the measure of the core is told from the page's by it), where it came from, and the answer
  (the mapped address, or ``mute``). A candidate that shows no IPv6 binding says by this file whether none arrived or one arrived and was not answered.
"""
from __future__ import annotations

import json
import socket
import struct
import time

import pytest

from _ipv6_documentation import V6_EXIT, V6_OTHER_EXIT
from _socks_servers import EXIT, MEASURE_NUMBER, STUN_NAME, STUN_NUMBER, STUN_PORT, V6_STUN_NUMBER, FakeStun, coherent

pytestmark = pytest.mark.unit

_COOKIE = b"\x21\x12\xa4\x42"


def _binding(txid: bytes) -> bytes:
    return b"\x00\x01\x00\x00" + _COOKIE + txid


def _mapped_of(reply: bytes, txid: bytes) -> str:
    """The address of the XOR-MAPPED-ADDRESS of a Binding success (family 2: the key is the cookie and the transaction id)."""
    assert reply[:2] == b"\x01\x01" and reply[4:8] == _COOKIE and reply[8:20] == txid
    attr = reply[20:]
    kind, size = struct.unpack("!HH", attr[:4])
    assert kind == 0x0020 and attr[5] == 2 and size == 4 + 16, (kind, size, attr[:6])
    key = _COOKIE + txid
    return socket.inet_ntop(socket.AF_INET6, bytes(a ^ b for a, b in zip(attr[8:24], key)))


def _ask(family: int, address: tuple, payload: bytes) -> bytes:
    with socket.socket(family, socket.SOCK_DGRAM) as client:
        client.settimeout(5)
        client.sendto(payload, address)
        return client.recv(2048)


def test_the_fake_stun_answers_an_ipv6_mapped_address_on_ipv4_and_on_ipv6():
    txid = bytes(range(12))
    stun = FakeStun(V6_EXIT)
    try:
        assert _mapped_of(_ask(socket.AF_INET, stun.address, _binding(txid)), txid) == V6_EXIT
    finally:
        stun.close()
    try:
        stun6 = FakeStun(V6_EXIT, bind_host="::1")
    except OSError as exc:                       # this test stands on an IPv6 loopback: a machine without one is a machine the lab cannot run on
        pytest.fail("this machine has no usable IPv6 loopback (::1), which the fake STUN server of an IPv6 exit listens on in this test: %s" % exc)
    try:
        assert _mapped_of(_ask(socket.AF_INET6, stun6.address[:2], _binding(txid)), txid) == V6_EXIT
    finally:
        stun6.close()


def test_the_fake_stun_still_answers_an_ipv4_mapped_address_as_before():
    stun = FakeStun(EXIT)
    try:
        txid = bytes(range(12))
        reply = _ask(socket.AF_INET, stun.address, _binding(txid))
        assert reply[20 + 4 + 1] == 1 and socket.inet_ntoa(bytes(a ^ b for a, b in zip(reply[28:32], _COOKIE))) == EXIT
    finally:
        stun.close()


def test_the_relay_of_a_gateway_with_an_ipv6_exit_carries_an_ipv6_destination_and_answers_as_from_it():
    txid = bytes(range(12, 24))
    with coherent(exit_ip6=V6_EXIT) as gateway:
        control = socket.create_connection(("127.0.0.1", gateway.port), timeout=5)
        try:
            control.sendall(b"\x05\x01\x00")
            assert control.recv(2) == b"\x05\x00"
            control.sendall(b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00")
            reply = control.recv(10)
            assert reply[:2] == b"\x05\x00"
            relay = (socket.inet_ntoa(reply[4:8]), struct.unpack("!H", reply[8:10])[0])
            request = (b"\x00\x00\x00\x04" + socket.inet_pton(socket.AF_INET6, V6_STUN_NUMBER) + struct.pack("!H", STUN_PORT) + _binding(txid))
            answer = _ask(socket.AF_INET, relay, request)
            assert answer[:4] == b"\x00\x00\x00\x04" and socket.inet_ntop(socket.AF_INET6, answer[4:20]) == V6_STUN_NUMBER, "the answer is not framed as from the IPv6 literal"
            assert _mapped_of(answer[22:], txid) == V6_EXIT
            # A datagram to another IPv6 destination goes nowhere. The proof is an event, not a pause: the relay reads one socket in order, so once the answer to a
            # second datagram (the IPv6 STUN literal, which it does carry) is here, the first one has been routed. The gateway refused and recorded it, and no
            # answer to it is waiting on the socket.
            txid2 = bytes(range(24, 36))
            other = (b"\x00\x00\x00\x04" + socket.inet_pton(socket.AF_INET6, V6_OTHER_EXIT) + struct.pack("!H", STUN_PORT) + _binding(txid))
            again = (b"\x00\x00\x00\x04" + socket.inet_pton(socket.AF_INET6, V6_STUN_NUMBER) + struct.pack("!H", STUN_PORT) + _binding(txid2))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                client.settimeout(5)
                client.sendto(other, relay)
                client.sendto(again, relay)
                assert _mapped_of(client.recv(2048)[22:], txid2) == V6_EXIT, "the first datagram was answered, or the answer is not the second's"
                assert (V6_OTHER_EXIT, STUN_PORT) in gateway.guard.refused("udp"), gateway.guard.refused("udp")
                client.setblocking(False)
                with pytest.raises(BlockingIOError):
                    client.recv(2048)
        finally:
            control.close()


def test_a_gateway_without_an_ipv6_exit_has_no_ipv6_server_and_the_list_says_so():
    from _udp_line import measure_servers
    with coherent() as gateway:
        assert gateway.exit_ip6 is None and not [s for s in measure_servers(gateway) if s.startswith("[")]
    with coherent(exit_ip6=V6_EXIT) as gateway:
        assert measure_servers(gateway)[-1] == "[%s]:%d" % (V6_STUN_NUMBER, STUN_PORT)


def test_the_exit_the_core_measures_through_a_gateway_with_an_ipv6_exit_has_both_families_and_a_coherent_relay(monkeypatch):
    from invisible_core import _geo, _udp_exit
    from _lab_egress import DeclaredExit
    from _udp_line import measure_servers
    with coherent(exit_ip6=V6_EXIT) as gateway:
        monkeypatch.setattr(_geo, "_http_get", DeclaredExit(None))
        exit = _udp_exit.context_exit(gateway.proxy, measure_servers(gateway))
        assert (exit.v4, exit.v6, exit.udp_verdict) == (EXIT, V6_EXIT, "coherent"), exit


# -- the record of the bindings the fake STUN servers received ---------------------------------------------------------------
def _datagram(host: str, txid: bytes) -> bytes:
    """A SOCKS5 UDP datagram carrying a Binding request to ``host`` (ATYP 4 for an IPv6 literal, 1 for an IPv4 one)."""
    address = (b"\x04" + socket.inet_pton(socket.AF_INET6, host)) if ":" in host else (b"\x01" + socket.inet_aton(host))
    return b"\x00\x00\x00" + address + struct.pack("!H", STUN_PORT) + _binding(txid)


def _associate(gateway):
    """A control connection with a UDP ASSOCIATE granted, and the address of its relay."""
    control = socket.create_connection(("127.0.0.1", gateway.port), timeout=5)
    control.sendall(b"\x05\x01\x00")
    assert control.recv(2) == b"\x05\x00"
    control.sendall(b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00")
    reply = control.recv(10)
    assert reply[:2] == b"\x05\x00"
    return control, (socket.inet_ntoa(reply[4:8]), struct.unpack("!H", reply[8:10])[0])


def _evidence_folder(runner_temp):
    [folder] = list((runner_temp / "invpw-evidence" / "socks5-gateway").iterdir())
    return folder


def _bindings_left_at_the_close(runner_temp) -> list:
    """The bindings the gateway left under ``$RUNNER_TEMP`` when it was closed (the artifact the e2e jobs upload)."""
    written = _evidence_folder(runner_temp) / "stun-bindings.json"
    assert written.is_file(), "the close left no stun-bindings.json: %s" % sorted(p.name for p in _evidence_folder(runner_temp).iterdir())
    return json.loads(written.read_text(encoding="utf-8"))["bindings"]


def _send_and_wait_for_the_relay_to_have_read_it(relay, datagrams, gateway) -> None:
    """Send ``datagrams`` and one more to a destination the lab refuses, whose record is the event that the relay (which reads in order) went past all of them."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        for datagram in datagrams:
            client.sendto(datagram, relay)
        client.sendto(b"\x00\x00\x00\x01" + socket.inet_aton("8.8.8.8") + struct.pack("!H", 53) + b"x", relay)
        deadline = time.monotonic() + 5
        while ("8.8.8.8", 53) not in gateway.guard.refused("udp"):
            assert time.monotonic() < deadline, "the relay did not read the datagrams"
            time.sleep(0.01)


def test_a_binding_to_the_ipv6_literal_is_written_with_family_6_the_destination_it_named_and_the_answer(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    txid = bytes(range(40, 52))
    with coherent(exit_ip6=V6_EXIT) as gateway:
        control, relay = _associate(gateway)
        try:
            answer = _ask(socket.AF_INET, relay, _datagram(V6_STUN_NUMBER, txid))
            assert _mapped_of(answer[22:], txid) == V6_EXIT
        finally:
            control.close()
    [binding] = _bindings_left_at_the_close(tmp_path)
    assert (binding["server_family"], binding["destination"], binding["port"]) == (6, V6_STUN_NUMBER, STUN_PORT), binding
    assert binding["response"] == {"mapped_ip": V6_EXIT, "mapped_port": 40000}, binding
    assert binding["origin"]["association"] == 0 and binding["origin"]["client"].startswith("127.0.0.1:"), binding
    assert isinstance(binding["t"], float)


def test_a_binding_to_the_measure_number_is_told_from_one_to_the_stun_number_and_to_the_name(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    with coherent() as gateway:
        control, relay = _associate(gateway)
        try:
            for index, host in enumerate((MEASURE_NUMBER, STUN_NUMBER)):
                txid = bytes([index]) * 12
                assert _ask(socket.AF_INET, relay, _datagram(host, txid))[:4] == b"\x00\x00\x00\x01"
            name = STUN_NAME.encode()
            by_name = b"\x00\x00\x00\x03" + bytes([len(name)]) + name + struct.pack("!H", STUN_PORT) + _binding(b"\x07" * 12)
            assert _ask(socket.AF_INET, relay, by_name)[:2] == b"\x00\x00"
        finally:
            control.close()
    bindings = _bindings_left_at_the_close(tmp_path)
    assert [(b["server_family"], b["destination"], b["port"]) for b in bindings] == [
        (4, MEASURE_NUMBER, STUN_PORT), (4, STUN_NUMBER, STUN_PORT), (4, STUN_NAME, STUN_PORT)], bindings
    assert all(b["response"] == {"mapped_ip": EXIT, "mapped_port": 40000} for b in bindings), bindings


def test_a_binding_the_mute_server_does_not_answer_is_still_written_as_mute(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    with coherent(exit_ip6=V6_EXIT) as gateway:
        gateway.stun_answers = False
        control, relay = _associate(gateway)
        try:
            _send_and_wait_for_the_relay_to_have_read_it(
                relay, [_datagram(MEASURE_NUMBER, b"\x01" * 12), _datagram(V6_STUN_NUMBER, b"\x02" * 12)], gateway)
        finally:
            control.close()
    bindings = _bindings_left_at_the_close(tmp_path)
    assert [(b["server_family"], b["destination"], b["response"]) for b in bindings] == [
        (4, MEASURE_NUMBER, "mute"), (6, V6_STUN_NUMBER, "mute")], bindings


def test_a_binding_sent_to_the_fake_server_direct_is_written_too_with_no_destination(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    txid = bytes(range(60, 72))
    with coherent() as gateway:
        assert _ask(socket.AF_INET, gateway.stun.address, _binding(txid))[8:20] == txid
    [binding] = _bindings_left_at_the_close(tmp_path)
    assert (binding["server_family"], binding["destination"], binding["origin"]["association"]) == (4, None, None), binding
    assert binding["origin"]["client"].startswith("direct 127.0.0.1:") and binding["response"] == {"mapped_ip": EXIT, "mapped_port": 40000}, binding


def test_the_close_writes_stun_bindings_next_to_the_refused_destinations_even_when_nothing_arrived(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    with coherent():
        pass
    folder = _evidence_folder(tmp_path)
    assert (folder / "refused-destinations.json").is_file()
    assert (folder / "stun-bindings.json").is_file(), sorted(p.name for p in folder.iterdir())
    assert json.loads((folder / "stun-bindings.json").read_text(encoding="utf-8"))["bindings"] == []


def test_off_a_runner_the_close_writes_no_stun_bindings(tmp_path, monkeypatch):
    on_a_runner, off_a_runner = tmp_path / "runner", tmp_path / "elsewhere"
    off_a_runner.mkdir()
    monkeypatch.setenv("RUNNER_TEMP", str(on_a_runner))
    with coherent(exit_ip6=V6_EXIT):
        pass
    assert (_evidence_folder(on_a_runner) / "stun-bindings.json").is_file(), "the same gateway, closed on a runner, leaves its bindings"
    monkeypatch.delenv("RUNNER_TEMP")
    monkeypatch.chdir(off_a_runner)
    with coherent(exit_ip6=V6_EXIT) as gateway:
        control, relay = _associate(gateway)
        try:
            assert _ask(socket.AF_INET, relay, _datagram(V6_STUN_NUMBER, bytes(range(12))))[:4] == b"\x00\x00\x00\x04"
        finally:
            control.close()
    assert list(off_a_runner.rglob("*")) == [] and list(tmp_path.glob("invpw-evidence")) == []
