"""Exercise the timer, manual read and authenticated two-PC handoff, without device I/O."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_background_polling import FakeProbe, FakeReader
from test_manual_polling_coordination import coordinator, wait_until
from test_poll_logging import poll_result
from test_shared_web_read import network

import database
from komi_snmp_profiler.connectors import WebConnectionAuthenticationError
from services.background_polling import BackgroundPollingCoordinator
from services.polling import PollingStateMachine
from services.runtime_snapshots import RuntimeSnapshotStore


@pytest.fixture
def clocked(monkeypatch):
    monkeypatch.setattr("services.background_polling.runtime_snapshots", RuntimeSnapshotStore())
    worker, device, now = coordinator(monkeypatch)
    worker.machine = PollingStateMachine()
    worker.repository.replace_all([replace(device, model="bizhub C450i")])
    try:
        yield worker, now
    finally:
        worker.stop(wait=True)


def test_unchanged_hourly_and_new_day_keep_zero_real_and_do_not_repeat(clocked, caplog):
    worker, now = clocked
    now[0] = now[0].replace(hour=22, minute=55)
    assert poll_result(worker, caplog, manual=True) == "device_read"
    for step in (5, 50):
        now[0] += timedelta(minutes=step)
        assert poll_result(worker, caplog) == "poll_skipped_meter_unchanged"
    now[0] += timedelta(minutes=5)
    assert poll_result(worker, caplog) == "device_read"  # 23:55
    now[0] += timedelta(minutes=5)
    assert poll_result(worker, caplog) == "device_read"  # first scheduled read on new day
    now[0] += timedelta(minutes=5)
    assert poll_result(worker, caplog) == "poll_skipped_meter_unchanged"
    assert worker.reader.calls == len(worker.observations.page()["events"]) == 3


def test_c450i_meter_increase_refreshes_without_waiting_fifteen_minutes(clocked, monkeypatch, caplog):
    worker, now = clocked
    assert poll_result(worker, caplog, manual=True) == "device_read"
    worker.states[0].last_scheduled_web_at = now[0]
    worker.states[0].scheduled_clock_initialized = True
    now[0] += timedelta(minutes=5)
    old = worker.probe.read
    monkeypatch.setattr(worker.probe, "read", lambda host: replace(
        old(host), total=102, total_candidates=((old(host).total_oid, 102),)))
    read = worker.reader.read
    def printed(host):
        reading = read(host)
        return replace(reading, counters=(replace(reading.counters[0], count=102), *reading.counters[1:]))
    monkeypatch.setattr(worker.reader, "read", printed)
    assert poll_result(worker, caplog) == "device_read"
    now[0] += timedelta(minutes=5)
    assert poll_result(worker, caplog) == "poll_skipped_meter_unchanged"
    assert worker.reader.calls == 2


def test_startup_on_existing_meter_never_skips_first_web_of_day(clocked, caplog):
    worker, now = clocked
    assert poll_result(worker, caplog, manual=True) == "device_read"
    now[0] += timedelta(days=1)
    worker.states.clear()
    worker.poll_now(automatic=True)
    wait_until(lambda: not worker.active_slots())
    worker.tick()
    wait_until(lambda: not worker.active_slots())
    assert worker.reader.calls == 2
    assert len(worker.observations.page()["events"]) == 2


def test_hourly_unchanged_does_not_bypass_rejected_credentials(clocked, monkeypatch, caplog):
    worker, now = clocked
    read = Mock(side_effect=WebConnectionAuthenticationError("fixture", diagnostic_code="auth_rejected"))
    monkeypatch.setattr(worker.reader, "read", read)
    assert poll_result(worker, caplog, manual=True) == "poll_failed"
    for dt in (60, 1440):
        now[0] += timedelta(minutes=dt)
        assert poll_result(worker, caplog) == "poll_skipped_web_retry"
    read.assert_called_once()
    assert not worker.observations.page()["events"]


def test_other_device_still_honours_on_change_policy(clocked, monkeypatch, caplog):
    worker, now = clocked
    old = worker.probe.read
    monkeypatch.setattr(worker.probe, "read", lambda host: replace(old(host), model="bizhub 950i"))
    assert poll_result(worker, caplog, manual=True) == "device_read"
    now[0] += timedelta(hours=2)
    assert poll_result(worker, caplog) == "poll_skipped_meter_unchanged"


def test_standby_startup_then_two_real_grants_in_different_terms(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr("services.background_polling.runtime_snapshots", RuntimeSnapshotStore())
    runtimes, stores, authorities, scope, _ = network(tmp_path)
    original = database.get_db_path()
    database.set_db_path(stores["B"].path)
    now = [datetime(2026, 9, 18, 10, 10, tzinfo=UTC)]
    probe = Mock(spec=FakeProbe)
    probe.read.return_value = replace(FakeProbe().read("fixture"), serial="SER-A")
    reader = Mock()
    reader.read.side_effect = lambda host: replace(FakeReader().read(host), collected_at=now[0].isoformat())
    worker = BackgroundPollingCoordinator(probe=probe, reader=reader, observations=stores["B"],
                                          shared_reads=runtimes["B"], clock=lambda: now[0])
    try:
        worker.repository.replace_all([replace(worker.repository.get(0), model="bizhub C450i")])
        worker.machine = PollingStateMachine()
        monkeypatch.setattr(worker, "_preferred_total_oid", lambda _: probe.read.return_value.total_oid)
        worker.poll_now(automatic=True)
        wait_until(lambda: not worker.active_slots())
        probe.read.assert_not_called()
        reader.read.assert_not_called()
        election_a = authorities["A"].election
        election_b = authorities["B"].election
        election_a.ready = lambda slot: False
        now[0] += timedelta(minutes=5)
        assert poll_result(worker, caplog) == "device_read"
        assert election_b.owns(scope[0])
        now[0] += timedelta(minutes=5)
        assert poll_result(worker, caplog) == "poll_skipped_meter_unchanged"
        election_b.ready = lambda slot: False
        election_a.ready = lambda slot: True
        assert runtimes["A"].scheduled_owner(0)
        now[0] += timedelta(minutes=5)
        assert poll_result(worker, caplog) == "poll_skipped_role"
        election_b.ready = lambda slot: True
        election_a.ready = lambda slot: False
        now[0] += timedelta(minutes=5)
        assert poll_result(worker, caplog) == "device_read"
        assert reader.read.call_count == 2
        events = stores["B"].page()["events"]
        assert len(events) == len({e["id"] for e in events}) == 3
        assert len({e["payload"]["read_id"] for e in events}) == 3
    finally:
        worker.stop(wait=True)
        database.set_db_path(original)


def test_read_now_from_receiver_commits_on_owner_once_then_receives(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr("services.background_polling.runtime_snapshots", RuntimeSnapshotStore())
    runtimes, stores, authorities, scopes, _ = network(tmp_path)
    original = database.get_db_path()
    database.set_db_path(stores["B"].path)
    now = datetime(2026, 9, 18, 10, 10, tzinfo=UTC)
    receiver = BackgroundPollingCoordinator(probe=Mock(), reader=Mock(), observations=stores["B"],
                                            shared_reads=runtimes["B"], clock=lambda: now)
    invoked = []
    def queue(scope, job):
        invoked.append((scope, job))
        grant = runtimes["A"].queued_read(scope, job)
        assert grant.job["can_read"]
        runtimes["A"].collect(
            0, manual=True, prepared=grant, request_id="owner", printer_name="Fixture",
            read=lambda: replace(FakeReader().read("192.0.2.10"), collected_at=now.isoformat()))
    authorities["A"].queue_owner_read = queue
    try:
        assert poll_result(receiver, caplog, manual=True) == "peer_read_received"
        receiver.reader.read.assert_not_called()
        receiver.probe.read.assert_not_called()
        assert len(invoked) == 1
        assert authorities["A"].election.owns(scopes[0])
        assert runtimes["A"].queued_read(*invoked[0]) is None
        a, b = (stores[k].page()["events"] for k in "AB")
        assert len(a) == len(b) == 2 and a[-1] == b[-1]
        assert a[-1]["payload"]["read_id"] == invoked[0][1]
        assert a[-1]["payload"]["origin"] == authorities["A"].election._authorize("A", scopes[0]).observation_origin
    finally:
        receiver.stop(wait=True)
        database.set_db_path(original)


def test_replayed_manual_request_and_joiners_wake_reader_only_once(tmp_path):
    runtimes, _, authorities, scopes, _ = network(tmp_path)
    queue = Mock()
    authorities["A"].queue_owner_read = queue
    requests = [runtimes[pc].prepare(0, manual=True, request_id=rid, owner_only=True)
                for pc, rid in [("B", "once"), ("C", "another"), ("B", "once")]]
    job = requests[0].job["job_id"]
    queue.assert_called_once_with(scopes[0], job)
    assert all(r.job["job_id"] == job and r.job["reader_id"] == "A" and not r.job["can_read"]
               for r in requests)
    authorities["A"].election.invalidate(0)
    assert runtimes["A"].queued_read(scopes[0], job) is None


def test_manual_request_via_authenticated_route_cannot_choose_another_reader(tmp_path):
    from dataclasses import asdict

    from services.peer_https import PeerDataEndpoint
    _, _, authorities, scopes, _ = network(tmp_path)
    queue = Mock()
    authorities["A"].queue_owner_read = queue
    endpoint = PeerDataEndpoint(history=None, epochs=None, amendments=None, reader=authorities["A"])
    packet = {"scope": asdict(scopes[0]), "requester": "B", "request_id": "one"}
    with pytest.raises(PermissionError):
        endpoint("C", "reader.request_owner", packet)
    with pytest.raises(ValueError):
        endpoint("B", "reader.request_owner", dict(packet, reader_id="C"))
    queue.assert_not_called()
    reply = endpoint("B", "reader.request_owner", packet)
    assert reply["reader_id"] == "A" and reply["joined"] and not reply["can_read"]
    queue.assert_called_once_with(scopes[0], reply["job_id"])


def test_queued_qt_reader_uses_the_original_grant_and_no_second_fetch(tmp_path, monkeypatch):
    monkeypatch.setattr("services.background_polling.runtime_snapshots", RuntimeSnapshotStore())
    runtimes, stores, authorities, scopes, _ = network(tmp_path)
    old = database.get_db_path()
    database.set_db_path(stores["A"].path)
    at = datetime(2026, 9, 18, 10, 10, tzinfo=UTC)
    probe = Mock(spec=FakeProbe)
    probe.read.return_value = replace(FakeProbe().read("fixture"), serial="SER-A")
    reader = Mock()
    reader.read.return_value = replace(FakeReader().read("192.0.2.10"), collected_at=at.isoformat())
    owner = BackgroundPollingCoordinator(probe=probe, reader=reader, observations=stores["A"],
                                         shared_reads=runtimes["A"], clock=lambda: at)
    node = SimpleNamespace(election=authorities["A"].election, member_id="A",
                            maintenance=SimpleNamespace(departing=False))
    owner.peer_network = node
    authorities["A"].queue_owner_read = lambda scope, job: owner.peer_network_runtime._manual_read.emit(
        node, scope, job)
    try:
        request = runtimes["B"].prepare(0, manual=True, request_id="button", owner_only=True)
        wait_until(lambda: reader.read.call_count and not owner.active_slots())
        response = runtimes["B"].collect(
            0, manual=True, prepared=request, request_id="receiver", printer_name="Fixture",
            read=lambda: pytest.fail("Receiver touched printer"))
        assert not response.local and response.event["payload"]["read_id"] == request.job["job_id"]
        assert response.event in stores["A"].page()["events"] and response.event in stores["B"].page()["events"]
        owner.peer_network_runtime._read_on_owner(node, scopes[0], request.job["job_id"])
        wait_until(lambda: not owner.active_slots())
        reader.read.assert_called_once()
        probe.read.assert_called_once()
    finally:
        owner.peer_network = None
        owner.stop(wait=True)
        database.set_db_path(old)


def test_stale_web_total_does_not_force_a_login_every_probe(clocked, monkeypatch, caplog):
    worker, now = clocked
    assert poll_result(worker, caplog, manual=True) == "device_read"
    # The calibrated source stays at 101 when another SNMP candidate reports 102.
    original = worker.probe.read
    monkeypatch.setattr(worker.probe, "read", lambda host: replace(original(host), total=102))
    now[0] += timedelta(minutes=5)
    assert poll_result(worker, caplog) == "device_read"
    now[0] += timedelta(minutes=5)
    assert poll_result(worker, caplog) == "poll_skipped_web_throttle"
    assert worker.reader.calls == 2
