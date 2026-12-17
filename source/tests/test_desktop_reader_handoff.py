"""Exercise Desktop startup and reader failover without touching a printer."""
import socket
from datetime import UTC, datetime, timedelta
from time import monotonic
from unittest.mock import Mock

from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from test_peer_enrollment import source

import database
from services.background_polling import BackgroundPollingCoordinator
from services.peer_enrollment import prepare_enrollment
from services.peer_network import PeerNetworkNode
from services.peer_network_runtime import PeerNetworkRuntime
from services.peer_transport_factory import PeerTransportFactory, local_membership
from services.polling import PollDecision
from services.registration_vault import SessionRegistrationSecretStore


def test_enrolled_desktop_takes_over_and_keeps_role_after_source_restarts(tmp_path, monkeypatch):
    # Only the desktop owns the process-wide DB. The other node uses its own
    # enrolled database and HTTPS server, just as it would on another PC.
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv('KOMI_V53_PEER_SYNC_STATE_FILE', str(tmp_path / 'approval.json'))
    monkeypatch.setattr('services.secondary_setup._active_ipv4_subnets', lambda: [])
    primary, endpoint, _, token = source(tmp_path, monkeypatch)
    database.set_cfg('installation_id', 'TARGET')  # SOURCE wins a cold tie.
    vault = SessionRegistrationSecretStore()
    host = '127.0.0.1'
    root = tmp_path / 'desktop'
    with socket.socket() as reservation:
        reservation.bind((host, 0))
        port = reservation.getsockname()[1]
        preview = prepare_enrollment(
            lambda operation, data: endpoint.call(token, '127.0.0.2', operation, data),
            vault=vault, runtime_root=root, host=host, port=port)
        try:
            preview.commit()
        finally:
            preview.close()
    desktop = local_membership(vault=vault)
    factory = PeerTransportFactory(primary, runtime_root=tmp_path / 'source', lan_ips=[host])

    def start_source(port):
        node = PeerNetworkNode(access=primary, client_for=factory.client, ready=lambda slot: True)
        address = node.start((host, port), context=factory.context(server=True))
        return node, address[1]

    now = datetime(2026, 9, 18, 10, tzinfo=UTC)
    polling = BackgroundPollingCoordinator(clock=lambda: now, probe=Mock(), reader=Mock())
    polling.peer_network_runtime = PeerNetworkRuntime(
        polling, membership_loader=lambda **kwargs: desktop, runtime_root=root,
        host=host, bind_host=host, port=port, enabled=True)
    # Drive individual scheduled rounds with a deterministic clock. No
    # background rollovers, live SNMP or Web requests are needed.
    monkeypatch.setattr(polling, '_activate_scheduler', lambda: None)
    monkeypatch.setattr(polling.archive_maintenance, 'start', lambda: None)
    probe = Mock(return_value=(PollDecision(False, 'ok', 'unchanged'), '', None))
    monkeypatch.setattr(polling, '_snmp_round', probe)
    remote, remote_port = start_source(0)
    try:
        packet = factory.own_contact(host=host, port=remote_port)
        primary.accept_contact(packet)
        desktop.accept_contact(packet)
        device = polling.repository.get(0)
        polling.start()
        # Deliver a timer request before Qt can install the prepared peer node.
        # It must not run a standalone read or consume the first scheduled round.
        polling._submit(device, force_web=False)
        assert not polling.active_slots() and not polling.last_poll
        runtime = polling.peer_network_runtime
        deadline = monotonic() + 30
        while (runtime.state == 'preparing' or polling.peer_history.busy) and monotonic() < deadline:
            QTest.qWait(10)
        assert runtime.state == 'connected', runtime.error
        assert not polling.peer_history.busy
        local = polling.peer_network
        scope = desktop.current_scope(0)

        assert remote.shared_reads.scheduled_owner(0)
        polling._poll_device(device, force_web=False)
        assert local.election.owner(scope) == remote.election.owner(scope) == 'SOURCE'
        assert not local.election.partial(0)
        probe.assert_not_called()

        remote.stop(wait=True)
        now += timedelta(minutes=5)
        polling._poll_device(device, force_web=False)
        assert local.election.owner(scope) == 'TARGET'
        assert local.election.partial(0)
        probe.assert_called_once()

        # A fresh boot must respect the live incumbent even though SOURCE
        # sorts first. Both sides must agree after the next scheduled round.
        remote, _ = start_source(remote_port)
        polling.network_recovered()
        deadline = monotonic() + 30
        while (runtime._future is not None or local.election.partial(0)
               or polling.peer_history.busy) and monotonic() < deadline:
            QTest.qWait(10)
        assert runtime.state == 'connected', runtime.error
        assert local.election.owner(scope) == 'TARGET'
        assert not local.election.partial(0)
        probe.assert_called_once()  # Reconnection checks roles without polling the printer.
        now += timedelta(minutes=5)
        assert remote.shared_reads.prepare(0, manual=False, request_id='restart', probe_only=True) is None
        polling._poll_device(device, force_web=False)
        assert local.election.owner(scope) == remote.election.owner(scope) == 'TARGET'
        assert not local.election.partial(0) and not remote.election.partial(0)
        assert probe.call_count == 2

        # พักแล้วกลับมาโดยไม่ปิดโปรแกรม ต้องเคารพงานที่เครื่องคู่รับไประหว่างพัก
        polling.pause('temporary')
        assert local.election.owner(scope) is None
        current = remote.shared_reads.prepare(0, manual=False, request_id='takeover', probe_only=True)
        assert current and current.job['can_read']
        polling.resume()
        deadline = monotonic() + 10
        while local.election.owner(scope) is None and monotonic() < deadline:
            QTest.qWait(10)
        assert local.election.owner(scope) == remote.election.owner(scope) == 'SOURCE'
        now += timedelta(minutes=5)
        polling._poll_device(device, force_web=False)
        assert probe.call_count == 2
        web = remote.shared_reads.finish_probe(current, request_web=True)
        assert remote.shared_reads.router.status(web)['can_read']
        polling.reader.read.assert_not_called()
    finally:
        polling.stop(wait=True)
        remote.stop(wait=True)
        app.processEvents()
