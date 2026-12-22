"""การขอหลักฐานผ่าน HTTPS และคิว Qt ต้องรอผล Web จริงแม้มิเตอร์ไม่เปลี่ยน"""

import errno
import ssl
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_manual_polling_coordination import wait_until
from test_private_channel import friday, meter  # noqa: F401
from test_update_quorum import cluster, reserve  # noqa: F401

import database
from services.background_polling import BackgroundPollingCoordinator
from services.peer_network import PeerNetworkNode
from services.polling import DevicePollState
from services.reader_election import ReaderElection, ReaderPresence
from services.reader_jobs import ReadScope, VerifiedReader
from services.rolling_update import recent_origin
from services.runtime_snapshots import runtime_snapshots
from services.snmp_probe import SnmpProbeResult, SnmpTotalProbe
from services.update_service import UpdateBlocked


@pytest.mark.parametrize("purpose", ["prepare", "guard"])
def test_update_waits_for_new_committed_web_from_requested_peer(cluster, monkeypatch, purpose):  # noqa: F811
    nodes, offline = cluster
    incumbent, standby = nodes["A"], nodes["C"]
    # B อยู่ก่อน C ในรายชื่อสมาชิกที่ A ต้องตรวจเพื่อส่งมอบงาน
    offline.add("B")
    requester, peer = (incumbent, standby) if purpose == "prepare" else (standby, incumbent)
    target = "5.3.12"
    requester.maintenance.version = "5.3.11"
    peer.maintenance.version = target
    initial = incumbent.maintenance.wall()
    if purpose == "prepare":
        initial += timedelta(seconds=1)
        standby.shared_reads.collect(
            0,
            manual=True,
            request_id="baseline-standby",
            read=lambda: meter(initial, 2600, 1600, 1000),
            printer_name="Fixture",
        )
    scope = requester.current_scope(0)
    assert requester.maintenance.roster(0) == ["A", "B", "C"]
    old = recent_origin(requester, scope, peer.member_id, initial + timedelta(seconds=600))
    now = initial + timedelta(seconds=601)
    for node in (requester, peer):
        node.maintenance.wall = lambda: now
        node.maintenance.clock = lambda: 601.0
        with pytest.raises(UpdateBlocked):
            recent_origin(node, scope, peer.member_id, now)

    entered, finish = Event(), Event()

    def read_web(host):
        entered.set()
        assert finish.wait(20)
        return meter(now, 2600, 1600, 1000)

    # ใช้ฐานของสมาชิกผู้ตอบตลอดช่วงทำงานของ coordinator เท่านั้น
    original = database.get_db_path()
    database.set_db_path(peer.path)
    runtime_snapshots.clear(0)
    probe = Mock(spec=["read"])
    probe.read.return_value = SnmpProbeResult(2600, serial=scope.serial, total_oid=SnmpTotalProbe.PRIMARY_TOTAL_OID)
    reader = Mock()
    reader.read.side_effect = read_web
    worker = BackgroundPollingCoordinator(probe=probe, reader=reader, clock=lambda: now, shared_reads=peer.shared_reads)
    worker.peer_network = peer
    worker.states[0] = DevicePollState(last_snmp_total=2600, last_web_at=initial)
    monkeypatch.setattr(worker, "_preferred_total_oid", lambda _: SnmpTotalProbe.PRIMARY_TOTAL_OID)
    runtime = worker.peer_network_runtime
    runtime.state = "connected"
    request = Mock(side_effect=lambda slot: runtime._verification_read.emit(peer, slot))
    peer.maintenance.request_read = request
    packet = requester.maintenance._packet(scope, peer.election.boot_id, uuid4().hex)

    def evidence():
        return requester.maintenance._evidence(peer.member_id, scope, packet, target, purpose)

    try:
        assert not worker.machine.snmp_success(worker.states[0], 2600, now).request_web
        with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
            reserve(requester)
        request.assert_called_once_with(0)
        wait_until(entered.is_set)
        assert not requester.maintenance.departing
        with pytest.raises(UpdateBlocked):
            evidence()
        with pytest.raises(UpdateBlocked):
            recent_origin(peer, scope, peer.member_id, now)
        request.assert_called_once_with(0)
        finish.set()
        wait_until(lambda: not worker.active_slots())
        probe.read.assert_called_once()
        reader.read.assert_called_once()
        new = recent_origin(peer, scope, peer.member_id, now)
        assert new != old
        assert worker.states[0].last_web_at == now
        if purpose == "guard":
            # ผู้ขอจะใช้หมายเลขหลักฐานจากคำตอบอย่างเดียวไม่ได้ ต้องรับข้อมูลเข้าฐานด้วย
            with pytest.raises(UpdateBlocked):
                evidence()
            assert peer.session(requester.member_id).run().status == "complete"
        assert evidence() == new
        request.assert_called_once_with(0)
        if purpose == "guard":
            ticket = reserve(requester)
            try:
                ticket.revalidate()
                assert ticket.valid()
            finally:
                ticket.release()
    finally:
        finish.set()
        peer.maintenance.request_read = None
        worker.peer_network = None
        worker.stop(wait=True)
        runtime_snapshots.clear(0)
        database.set_db_path(original)


def _route_failure(error):
    scope = ReadScope("fixture", 0, "SERIAL", "revision", "epoch")

    def client_for(member):
        transport = Mock()
        presence = transport.reader_endpoint.return_value.presence
        if member == "B":
            presence.side_effect = error
        else:
            presence.return_value = ReaderPresence("C", "c" * 32, scope, True, True)
        return transport

    node = SimpleNamespace(member_id="A", client_for=client_for)
    election = ReaderElection(
        member_id="A",
        authorize=lambda member, slot: VerifiedReader(member, member, scope),
        members=lambda slot: ("A", "B", "C"),
        current_scope=lambda slot: scope,
        ready=lambda slot: True,
        probe=lambda member, current: PeerNetworkNode._probe(node, member, current),
    )
    return election, scope


@pytest.mark.parametrize("code", sorted({errno.ENETUNREACH, errno.EHOSTUNREACH, 10051, 10065}))
def test_unreachable_route_to_b_does_not_hide_incumbent_c(code):
    election, scope = _route_failure(OSError(code, "unreachable"))
    assert election.select(scope).member_id == "C"
    assert election.partial(0)


@pytest.mark.parametrize(
    "error",
    [PermissionError("authorization"), ssl.SSLCertVerificationError("identity"), OSError(errno.EIO, "local I/O")],
)
def test_route_error_handling_must_not_hide_rejected_peers(error):
    election, scope = _route_failure(error)
    with pytest.raises(type(error)) as rejected:
        election.select(scope)
    assert rejected.value is error
