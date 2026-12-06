"""Lab adapter at real collector boundary; never installed/service acceptance."""
from contextlib import closing, ExitStack
from dataclasses import replace
from datetime import datetime
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3
from threading import Event
from time import perf_counter_ns
from uuid import uuid4

import pytest

import database
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.reader_jobs import ReadScope
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore
from test_roaming_mtls_lab import sample, check_report_and_workbook

LAB = Path(__file__).resolve().parents[2] / "tools" / "lab"


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(LAB))
    from roaming_authority import initialize
    baseline = sample("baseline")
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Synthetic printer", baseline.host, serial="FIXTURE-ROAM")])
    event = WebObservationStore().record(0, baseline, serial="FIXTURE-ROAM", printer_name="Synthetic printer",
        at=datetime.fromisoformat(baseline.collected_at))
    epochs = SlotEpochStore()
    epoch = epochs.confirm(epochs.preview(0, event["id"], operation="initial", actor="lab", reason="Synthetic baseline"))
    scope = ReadScope("fixture-company", 0, "FIXTURE-ROAM", "fixture-settings", epoch)
    target = {"host": baseline.host, "printer_name": "Synthetic printer",
              "origins": {member: str(uuid4()) for member in ("A", "B")}}
    directory = tmp_path / "authority"
    initialize(directory)
    return directory, scope, target


def adapter(member, scope, target, request, path, pending, ttl=2):
    from roaming_collector_adapter import FencedCollectorLabAdapter
    return FencedCollectorLabAdapter(member=member, scope=scope, target=target,
        request=request, observations=WebObservationStore(path), pending_directory=pending, ttl=ttl)


def run_read(runtime, key="first", read=None):
    return runtime.collect(0, manual=True, request_id=key, read=read or (lambda: sample(key)),
                           printer_name="Synthetic printer")


def _collector(control, upstream, member, path, pending, scope, target):
    from roaming_cluster_lab import exchange, close
    from roaming_fencing import Fenced, Unavailable
    from roaming_restore_witness import canonical

    def request(command):
        reply = exchange(upstream, command)
        if "error" in reply:
            raise {"Fenced": Fenced, "Unavailable": Unavailable,
                   "PermissionError": PermissionError}.get(reply["error"], ValueError)(reply["error"])
        return reply["result"]

    runtime = adapter(member, scope, target, request, path, pending)
    try:
        control[1].send_bytes(canonical({"phase": "ready"}))
        while True:
            command = json.loads(control[0].recv_bytes())
            if command["op"] == "stop":
                return
            try:
                def meter():
                    control[1].send_bytes(canonical({"phase": "reading"}))
                    assert control[0].poll(15), "Synthetic meter not released"
                    assert json.loads(control[0].recv_bytes()) == {"op": "resume"}
                    reading = sample(command["key"] if command["key"] != "third" else "second")
                    if command["key"] == "third":
                        reading = replace(reading, counters=tuple(replace(c, count=c.count +
                            (1 if c.subject_id == "001" else 2 if c.subject_id == "007" else 3))
                            for c in reading.counters))
                    return reading
                result = run_read(runtime, command["key"], read=meter)
                response = {"phase": "complete" if result else "denied"}
            except (Fenced, Unavailable) as exc:
                response = {"phase": type(exc).__name__}
            response.update(events=len(WebObservationStore(path).page()["events"]),
                            pending=len(list(Path(pending).glob("*.json"))))
            control[1].send_bytes(canonical(response))
    finally:
        close(control)
        close(upstream)


def _authority_with_test_clock(directory, control, sessions, scope, target, clock):
    # Only this spawned synthetic authority uses controlled elapsed time.
    # Normal authority/runtime clocks, lease TTL and fencing are unchanged.
    import roaming_authority
    roaming_authority.monotonic = lambda: clock.value
    roaming_authority.serve(directory, control, sessions, scope, target)


def test_two_process_fenced_return_outage_recovery_and_unique_report_delta(configured, tmp_path):
    from roaming_authority import open_authority
    from roaming_cluster_lab import channel, close, exchange, receive, stop
    from roaming_restore_witness import read_record

    directory, scope, target = configured
    ctx = get_context("spawn")
    # Advance only after completed request/reply barriers, not real scheduling
    # time. No additional lock, protocol or persistent state is introduced.
    clock = ctx.RawValue("d", 1000.0)
    paths = {m: tmp_path / (m + ".sqlite3") for m in ("A", "B")}
    for path in paths.values():
        with closing(sqlite3.connect(database.get_db_path())) as source, closing(sqlite3.connect(path)) as dest:
            source.backup(dest)
    pending = {m: tmp_path / (m + "-pending") for m in paths}
    with ExitStack() as cleanup:
        control, authority_control = channel(ctx)
        cleanup.callback(close, control)
        sessions = {m: channel(ctx) for m in paths}
        service = ctx.Process(target=_authority_with_test_clock, args=(directory, authority_control,
            [(m, pair[1]) for m, pair in sessions.items()], scope.document(), {scope.document(): target}, clock))
        service.start()
        cleanup.callback(stop, service)
        close(authority_control)
        for _, server in sessions.values():
            close(server)
        assert receive(control) == {"ready": True}
        peers = {}
        for member in paths:
            parent, child = channel(ctx)
            cleanup.callback(close, parent)
            process = ctx.Process(target=_collector, args=(child, sessions[member][0], member,
                paths[member], pending[member], scope, target))
            process.start()
            cleanup.callback(stop, process)
            close(child)
            close(sessions[member][0])
            peers[member] = parent
            assert receive(parent) == {"phase": "ready"}

        for key in ("first", "second", "third"):
            assert exchange(control, {"op": "schedule", "scope": scope.document(), "id": key}) == {"result": key}

        def begin(member, key):
            return exchange(peers[member], {"op": "read", "key": key})

        def resume(member):
            return exchange(peers[member], {"op": "resume"})

        assert begin("A", "first") == {"phase": "reading"}
        assert resume("A") == {"phase": "complete", "events": 2, "pending": 0}
        assert begin("A", "second") == {"phase": "reading"}
        assert begin("B", "second") == {"phase": "denied", "events": 1, "pending": 0}
        # A is paused inside its sensor callback (partition/process-stall model).
        # Expire the SAME two-second lease only at the intended partition
        # boundary; a slow Windows process must not expire an earlier grant.
        clock.value += 3
        assert begin("B", "second") == {"phase": "reading"}
        assert resume("B") == {"phase": "complete", "events": 2, "pending": 0}
        assert resume("A") == {"phase": "Fenced", "events": 2, "pending": 1}
        # Authority dies AFTER the read starts. No accepted local evidence may
        # be returned even though a valid grant existed before the failure.
        assert begin("B", "third") == {"phase": "reading"}
        stop(service)
        assert resume("B") == {"phase": "Unavailable", "events": 2, "pending": 1}

    with open_authority(directory, [(m, scope.document()) for m in paths],
                        web_targets={scope.document(): target}) as authority:
        state = authority.request(None, {"op": "inspect"})
        assert len(state["web_events"][scope.document()]) == 2
        assert state["work"][scope.document()]["third"] is None
        assert [state["work"][scope.document()][key][2] for key in ("first", "second")] == ["A", "B"]
        for member, path in paths.items():
            runtime = adapter(member, scope, target, lambda r: authority.request(member, r), path, pending[member])
            assert runtime.sync_accepted() == runtime.sync_accepted() == 2
            assert len(WebObservationStore(path).page()["events"]) == 3
            check_report_and_workbook(path)  # Independent expected: 001=3, 007=7, total=10.
            held = [read_record(p) for p in pending[member].glob("*.json")]
            assert len(held) == 1 and held[0]["state"] == "unacknowledged"


@pytest.mark.parametrize("ack", ["lost", "mismatched"])
def test_committed_but_unacknowledged_is_quarantined_then_replayed_once(configured, tmp_path, ack):
    from roaming_authority import open_authority
    from roaming_fencing import Unavailable
    directory, scope, target = configured
    with open_authority(directory, [("A", scope.document())], web_targets={scope.document(): target}) as authority:
        authority.request(None, {"op": "schedule", "scope": scope.document(), "id": "first"})
        def request(value):
            result = authority.request("A", value)
            if value["op"] == "publish":
                if ack == "lost":
                    raise Unavailable("Synthetic lost acknowledgement")
                return [*result[:3], "0" * 64, result[4]]
            return result
        runtime = adapter("A", scope, target, request, database.get_db_path(), tmp_path / "pending")
        with pytest.raises((Unavailable, ValueError)):
            run_read(runtime)
        assert len(WebObservationStore().page()["events"]) == 1
        assert len(list((tmp_path / "pending").glob("*.json"))) == 1
        assert runtime.sync_accepted() == runtime.sync_accepted() == 1
        assert len(WebObservationStore().page()["events"]) == 2


@pytest.mark.parametrize("failure", [None, "acquire", "publish"])
@pytest.mark.parametrize("pause_before_notification", [False, True])
def test_real_poll_now_only_admits_acknowledged_observations(configured, tmp_path, failure, pause_before_notification, monkeypatch):
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication
    from services.background_polling import BackgroundPollingCoordinator
    from services.daily_cache import DailyCacheStore
    from services.subject_history import SubjectDailyCacheStore
    from roaming_authority import open_authority
    from roaming_restore_witness import read_record
    from roaming_fencing import Unavailable
    from test_background_polling import FakeProbe
    from test_manual_polling_coordination import wait_until

    directory, scope, target = configured
    trace = []
    started = perf_counter_ns()
    request_entered, allow_request = Event(), Event()
    notification_boundary, allow_notification, callback_returned = Event(), Event(), Event()
    outcomes = []
    def mark(event, **fields):
        trace.append({"event": event, "elapsed_ns": perf_counter_ns() - started, **fields})
    with open_authority(directory, [("A", scope.document())], web_targets={scope.document(): target}) as authority:
        authority.request(None, {"op": "schedule", "scope": scope.document(), "id": "first"})
        def request(value):
            operation = value["op"]
            if pause_before_notification and operation == 'acquire':
                request_entered.set()
                assert allow_request.wait(5), 'Synthetic poll driver did not release preparation'
            mark('authority_request', operation=operation)
            try:
                if operation == failure:
                    raise Unavailable("Synthetic authority outage")
                result = authority.request("A", value)
            except Exception as error:
                mark('authority_rejected', operation=operation, error=type(error).__name__)
                raise
            mark('authority_accepted', operation=operation)
            return result
        runtime = adapter("A", scope, target, request, database.get_db_path(), tmp_path / "pending")
        class Probe(FakeProbe):
            calls = 0
            def read(self, host):
                self.calls += 1
                return replace(super().read(host), serial=scope.serial)
        class Reader:
            calls = 0
            def read(self, host):
                self.calls += 1
                return sample("first")
        cache = DailyCacheStore(tmp_path / "cache")
        worker = BackgroundPollingCoordinator(probe=Probe(), reader=Reader(), shared_reads=runtime,
            cache=cache, subject_cache=SubjectDailyCacheStore(tmp_path / "subject-cache"),
            clock=lambda: datetime.fromisoformat(sample("first").collected_at))
        completed = []
        worker.reading_saved.connect(completed.append)
        worker.reading_saved.connect(lambda slot: mark('reading_saved_emitted', slot=slot), Qt.ConnectionType.DirectConnection)
        finished = worker._finished
        def observed_finished(slot, future, device):
            try:
                result = future.result()
                outcomes.append({"saved": bool(result)})
            except Exception as error:
                outcomes.append({"error": type(error).__name__})
            mark('callback_entered')
            try:
                return finished(slot, future, device)
            finally:
                mark('callback_returned')
                callback_returned.set()
        monkeypatch.setattr(worker, '_finished', observed_finished)
        def before_notification(_slot):
            mark('device_updated_emitted', active=list(worker.active_slots()))
            if pause_before_notification:
                notification_boundary.set()
                assert allow_notification.wait(5), 'Synthetic poll driver did not release notification'
        worker.device_updated.connect(before_notification, Qt.ConnectionType.DirectConnection)
        with closing(sqlite3.connect(database.get_db_path())) as conn:
            original = [conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                        for table in ("daily_meter_records", "daily_raw_counter_records")]
        try:
            worker.poll_now(0)  # Actual UI/Agent public entry; fake admission is pytest-only.
            if pause_before_notification:
                assert request_entered.wait(5)
                allow_request.set()
                assert notification_boundary.wait(5)
                # Reproduce the old early-return point without changing a
                # lease/clock: a finished read has no active Slot while its
                # actual completion callback is still delivering notifications.
                assert not worker.active_slots()
                assert not callback_returned.is_set()
                assert completed == []
                before_notification = read_record(directory / 'ledger.json')
                assert (before_notification['work'][scope.document()]['first'] is not None) is (failure is None)
                ledger_before_release = (directory / 'ledger.json').read_bytes()
                allow_notification.set()
            # Active work and delivered completion are different boundaries.
            # Observe the real callback return, then drain the already-posted
            # Qt signal, using the original ten-second helper/deadline.
            wait_until(callback_returned.is_set)
            QApplication.processEvents()
            at_assert = {"signals": list(completed), "callback_returned": callback_returned.is_set(),
                         "active": list(worker.active_slots()), "future_outcomes": list(outcomes)}
            persisted = read_record(directory / 'ledger.json')
            cache_state = cache.load(0, datetime.fromisoformat(sample("first").collected_at).date())
            diagnostic = {**at_assert, "failure": failure, "paused_before_notification": pause_before_notification,
                "authority_committed": persisted['work'][scope.document()]['first'] is not None,
                "durable_authority_events": len(persisted.get('web_events', {}).get(scope.document(), [])),
                "local_observation_events": len(WebObservationStore().page()['events']),
                "pending": len(list((tmp_path / 'pending').glob('*.json'))),
                "cache_sample_count": cache_state.get('sample_count') if cache_state else None,
                "probe_calls": worker.probe.calls, "reader_calls": worker.reader.calls, "trace": list(trace)}
            print('ROAMING_POLL_DIAGNOSTIC ' + json.dumps(diagnostic, sort_keys=True))
            assert completed == ([0] if failure is None else []), json.dumps(diagnostic, sort_keys=True)
            assert callback_returned.is_set()
            if pause_before_notification:
                assert (directory / 'ledger.json').read_bytes() == ledger_before_release
            if failure is None:
                assert sum(e['event'] == 'authority_accepted' and e.get('operation') == 'publish' for e in trace) == 1
                assert sum(e['event'] == 'reading_saved_emitted' for e in trace) == 1
            assert len(WebObservationStore().page()["events"]) == (2 if failure is None else 1)
            assert len(list((tmp_path / "pending").glob("*.json"))) == (1 if failure == "publish" else 0)
            state = cache.load(0, datetime.fromisoformat(sample("first").collected_at).date())
            assert worker.reader.calls == worker.probe.calls == (0 if failure == "acquire" else 1)
            if failure == "acquire":
                assert state is None  # No cache, rather than a fabricated zero observation.
            else:
                assert state["sample_count"] == (1 if failure is None else 0)
            if failure is None:
                assert len(authority.state["web_events"][scope.document()]) == 1
            else:
                assert "web_events" not in authority.state
                with closing(sqlite3.connect(database.get_db_path())) as conn:
                    assert [conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                            for table in ("daily_meter_records", "daily_raw_counter_records")] == original
        finally:
            allow_request.set()
            allow_notification.set()
            worker.stop(wait=True)


def test_one_device_epoch_cannot_have_two_independent_scope_leases(configured):
    from roaming_authority import open_authority
    directory, scope, target = configured
    alias = replace(scope, settings_revision="other-settings", slot=1)
    with pytest.raises(ValueError, match="Overlapping"):
        with open_authority(directory, [("A", scope.document()), ("B", alias.document())],
                            web_targets={scope.document(): target, alias.document(): target}):
            pytest.fail("Two independent leases for one device epoch")
