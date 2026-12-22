"""ทดสอบสิทธิ์ติดตั้งผ่าน TLS บน loopback เท่านั้น ใช้ฐานและตัวตนจำลองแยกกันทั้งสามเครื่อง"""

import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from test_peer_membership import member
from test_private_channel import friday  # noqa: F401
from test_reader_jobs import fixture as meter_fixture
from test_rolling_admission import observe, panel

import database
from services.installation_identity import load_or_create_installation_identity
from services.peer_membership import PeerMembership
from services.peer_network import PeerNetworkNode
from services.peer_settings_history import SettingsHistory
from services.peer_transport_factory import PeerTransportFactory
from services.registration_vault import SessionRegistrationSecretStore
from services.update_service import UpdateBlocked
from ui.update_panel import ReleaseChecks


@pytest.fixture
def cluster(tmp_path, friday, monkeypatch):  # noqa: F811
    # ใช้ฐานมิเตอร์เดียวกันก่อนลงทะเบียน แล้วออกใบรับรองเฉพาะสมาชิกเหมือนการใช้งานจริง
    meter_fixture()
    database.set_cfg("company_name", "Synthetic network")
    SettingsHistory().observe_current()
    # A ต้องรักษา origin ของการอ่านตั้งต้นไว้ จึงสร้างตัวตนใหม่เฉพาะสำเนา B และ C
    vault = SessionRegistrationSecretStore()
    peers = {
        "A": PeerMembership(
            path=database.get_db_path(), vault=vault, identity=load_or_create_installation_identity(vault, "A")
        )
    }
    peers.update({name: member(tmp_path, name) for name in "BC"})
    peers["A"].initialize_primary("Synthetic network")
    for name in "BC":
        peers[name].accept_invitation(peers["A"].invitation(), company="Synthetic network", primary_id="A")

    host = "127.0.0.1"
    factories = {
        name: PeerTransportFactory(peer, runtime_root=tmp_path, hostname=f"test-{name.lower()}", lan_ips=[host])
        for name, peer in peers.items()
    }
    offline = set()

    def connect(local, remote):
        if local in offline or remote in offline:
            raise ConnectionError("จำลองการขาดการเชื่อมต่อ")
        return factories[local].client(remote)

    nodes = {
        name: PeerNetworkNode(
            access=peer, client_for=lambda remote, local=name: connect(local, remote), ready=lambda slot: slot == 0
        )
        for name, peer in peers.items()
    }
    contexts = {name: factory.context(server=True) for name, factory in factories.items()}
    try:
        for name, node in nodes.items():
            _, port = node.start((host, 0), context=contexts[name])
            packet = factories[name].own_contact(host=host, port=port)
            for peer in peers.values():
                peer.accept_contact(packet)
        for name, factory in factories.items():
            factory.refresh_server_trust(contexts[name])
        observe(nodes, friday)
        assert nodes["A"].session("C").run().status == "complete"
        assert not nodes["C"].shared_reads.scheduled_owner(0)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        yield nodes, offline
    finally:
        for node in nodes.values():
            node.stop(wait=True)


def reserve(node):
    checks = panel(node, node.path)
    ReleaseChecks._preflight(checks, SimpleNamespace(version="5.3.12"))
    return checks._ticket


def test_two_standbys_racing_for_one_reader_only_one_can_install(cluster):
    nodes, _ = cluster
    together = Barrier(2)

    def attempt(name):
        together.wait(timeout=10)
        try:
            return name, reserve(nodes[name])
        except UpdateBlocked as error:
            assert str(error) == "waiting_for_reader"
            return name, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = dict(pool.map(attempt, ("B", "C")))
    granted = [ticket for ticket in results.values() if ticket is not None]
    assert len(granted) == 1
    ticket = granted[0]
    try:
        ticket.revalidate()
        assert ticket.valid()
        assert nodes["A"].election.owns(nodes["A"].current_scope(0))
        denied = next(name for name, claim in results.items() if claim is None)
        with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
            reserve(nodes[denied])
    finally:
        ticket.release()


def test_two_of_three_keep_reader_and_recheck_after_network_loss(cluster):
    nodes, offline = cluster
    offline.add("C")
    ticket = reserve(nodes["B"])
    try:
        assert nodes["B"].election.partial(0)
        assert nodes["B"].maintenance.roster(0) == ["A", "B", "C"]
        ticket.revalidate()
        assert ticket.valid()
        # ขาดการติดต่อหลังสำรองข้อมูล ต้องหยุดก่อนเปิดตัวติดตั้ง
        offline.add("A")
        with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
            ticket.revalidate()
        assert not ticket.valid()
    finally:
        ticket.release()


def test_isolated_member_cannot_update_and_recovers_on_rejoin(cluster):
    nodes, offline = cluster
    b = nodes["B"]
    offline.add("B")
    with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
        reserve(b)
    assert b.election.partial(0)
    assert not b.maintenance.departing and not b.maintenance.reserving
    offline.clear()
    ticket = reserve(b)
    try:
        ticket.revalidate()
        assert ticket.valid()
        assert b.election.owner(b.current_scope(0)) == "A"
    finally:
        ticket.release()
