"""Late manual results remain evidence without rewinding a verified live scope."""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_meter_pipeline_audit import CLOSING, OPENING, THAI, FixedReader, reading
from test_meter_subsecond_observations import ImmediateExecutor

import database
from services.background_polling import BackgroundPollingCoordinator
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import load_raw_counter_history
from services.runtime_snapshots import RuntimeSnapshotStore, runtime_snapshots
from services.snmp_probe import SnmpProbeResult
from services.subject_history import SubjectDailyCacheStore
from services.web_observations import WebObservationStore


START = datetime(2026, 8, 14, 8, tzinfo=THAI)
SERIAL = "SYNTHETIC-METER"
TOTAL = "counter.total.total"


class Probe:
    serial = SERIAL
    total = 130

    def read(self, _host):
        return SnmpProbeResult(self.total, "Synthetic model", self.serial)


@pytest.fixture
def meter():
    runtime_snapshots.clear(0)
    repository = DeviceConfigRepository()
    repository.replace_all([DeviceConfig(0, "Synthetic", "printer.invalid", serial=SERIAL)])
    cache, subjects, probe = DailyCacheStore(), SubjectDailyCacheStore(), Probe()
    clock = [START]
    reader = FixedReader(reading(OPENING, START, "track"))
    state = SimpleNamespace(repository=repository, cache=cache, subjects=subjects, probe=probe)

    def new_collector():
        collector = BackgroundPollingCoordinator(repository, probe=probe, reader=reader,
            cache=cache, subject_cache=subjects, clock=lambda: clock[0])
        collector.executor.shutdown(wait=True)
        collector.executor = ImmediateExecutor()
        return collector

    state.collector = new_collector()

    def manual(values, observed, *, triggered=None, entry=None):
        clock[0] = triggered or observed
        reader.entry = entry or reading(values, observed, "track")
        state.collector.poll_now(0)
        assert not state.collector.active

    def restart():
        state.collector.stop(wait=True)
        runtime_snapshots.clear(0)
        state.collector = new_collector()

    state.manual, state.restart = manual, restart
    yield state
    state.collector.stop(wait=True)
    runtime_snapshots.clear(0)


def live_total(snapshot):
    return next(row.count for row in snapshot.web_rows if row.canonical_field == TOTAL)


def establish(meter):
    meter.manual(OPENING, START)
    meter.manual(CLOSING, START.replace(hour=10))


@pytest.mark.parametrize("higher", [False, True])
def test_late_manual_result_cannot_rewind_live_snapshot_or_success_time(meter, higher):
    establish(meter)
    before = runtime_snapshots.get(0)
    values = ({key: OPENING[key] + 2 * (CLOSING[key] - OPENING[key]) for key in OPENING}
              if higher else {key: (OPENING[key] + CLOSING[key]) // 2 for key in OPENING})
    meter.manual(values, START.replace(hour=9), triggered=START.replace(hour=10, minute=15))
    snapshot = runtime_snapshots.get(0)
    assert snapshot is before
    assert live_total(snapshot) == 130
    device = meter.repository.get(0)
    assert datetime.fromisoformat(device.last_success_at) == START.replace(hour=10)
    assert datetime.fromisoformat(device.last_checked_at) == START.replace(hour=10, minute=15)
    assert device.last_total == 130  # The current SNMP heartbeat cannot be overwritten by stale Web.
    state = meter.cache.load(0, START.date())
    assert state["latest"][TOTAL] == 130 and state["delta"][TOTAL] == 30
    raw, = [row for row in load_raw_counter_history([0]) if not row.subject_type and row.canonical_field == TOTAL]
    assert raw.closing_value == 130
    assert len(WebObservationStore().page()["events"]) == 3


def test_newer_lower_counter_is_visible_and_still_requires_existing_baseline_review(meter):
    establish(meter)
    meter.probe.total = 100
    meter.manual(OPENING, START.replace(hour=11))
    snapshot = runtime_snapshots.get(0)
    assert live_total(snapshot) == 100
    assert datetime.fromisoformat(snapshot.collected_at) == START.replace(hour=11)
    assert datetime.fromisoformat(meter.repository.get(0).last_success_at) == START.replace(hour=11)
    state = meter.cache.load(0, START.date())
    assert state["counter_review"][TOTAL]["before"] == 130
    assert state["counter_review"][TOTAL]["after"] == 100
    assert state["delta"][TOTAL] == 30


def test_equal_replay_keeps_same_live_observation_and_does_not_duplicate_usage(meter):
    establish(meter)
    meter.manual(CLOSING, START.replace(hour=10), triggered=START.replace(hour=10, minute=15))
    snapshot = runtime_snapshots.get(0)
    assert live_total(snapshot) == 130
    assert datetime.fromisoformat(snapshot.collected_at) == START.replace(hour=10)
    assert datetime.fromisoformat(meter.repository.get(0).last_success_at) == START.replace(hour=10)
    state = meter.cache.load(0, START.date())
    assert state["sample_count"] == 2 and state["delta"][TOTAL] == 30


def test_physical_transition_does_not_inherit_old_snapshot_or_success_clock(meter):
    establish(meter)
    old = meter.repository.get(0)
    meter.repository.replace_all([replace(old, serial="REPLACEMENT")])
    meter.probe.serial, meter.probe.total = "REPLACEMENT", 100
    meter.manual(OPENING, START.replace(hour=9), triggered=START.replace(hour=10, minute=15))
    snapshot = runtime_snapshots.get(0)
    assert snapshot.serial == "REPLACEMENT" and live_total(snapshot) == 100
    assert datetime.fromisoformat(meter.repository.get(0).last_success_at) == START.replace(hour=9)


@pytest.mark.parametrize("transition", ["serial", "epoch"])
def test_snapshot_order_guard_is_scoped_to_physical_printer_and_epoch(transition):
    store = RuntimeSnapshotStore()
    before = store.update(0, reading(CLOSING, START.replace(hour=10), "track"), serial=SERIAL, epoch_id="a" * 64)
    serial, epoch = ("REPLACEMENT", "a" * 64) if transition == "serial" else (SERIAL, "b" * 64)
    after = store.update(0, reading(OPENING, START.replace(hour=9), "track"), serial=serial, epoch_id=epoch)
    assert after is not before and (after.serial, after.epoch_id) == (serial, epoch)
    assert live_total(after) == 100


@pytest.mark.parametrize("finalized", [False, True])
def test_restart_uses_matching_saved_scope_proof_without_inventing_a_live_snapshot(meter, finalized):
    establish(meter)
    if finalized:
        meter.cache.finalize(0, START.date())
        meter.subjects.finalize(0, START.date())
    with database._open(commit=False) as conn:
        before = conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall()
    meter.restart()
    meter.manual(OPENING, START.replace(hour=9), triggered=START.replace(hour=10, minute=15))
    assert runtime_snapshots.get(0) is None
    assert datetime.fromisoformat(meter.repository.get(0).last_success_at) == START.replace(hour=10)
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall() == before


def test_crossday_late_manual_result_preserves_later_day_live_status(meter):
    establish(meter)
    latest = START.replace(day=15, hour=9)
    meter.manual(CLOSING, latest)
    before = runtime_snapshots.get(0)
    meter.manual(OPENING, START.replace(hour=9), triggered=latest.replace(hour=10))
    assert runtime_snapshots.get(0) is before
    assert datetime.fromisoformat(meter.repository.get(0).last_success_at) == latest


def test_rejected_ambiguous_reading_cannot_block_a_later_valid_live_observation(meter):
    meter.manual(OPENING, START)
    invalid_at = START.replace(hour=10)
    entry = reading(CLOSING, invalid_at, "track")
    field = "counter.track.total.total"
    total, = [counter for counter in entry.counters if counter.canonical_field == field]
    entry = replace(entry, counters=(
        *(counter for counter in entry.counters if counter.canonical_field != field),
        replace(total, count=200, subject_name="Synthetic A"),
        replace(total, count=300, subject_name="Synthetic B")))
    meter.manual(CLOSING, invalid_at, entry=entry)
    assert live_total(runtime_snapshots.get(0)) == 100
    assert datetime.fromisoformat(meter.repository.get(0).last_success_at) == START
    valid_at = START.replace(hour=9)
    meter.manual(CLOSING, valid_at, triggered=START.replace(hour=11))
    snapshot = runtime_snapshots.get(0)
    assert live_total(snapshot) == 130
    assert datetime.fromisoformat(snapshot.collected_at) == valid_at
    assert datetime.fromisoformat(meter.repository.get(0).last_success_at) == valid_at
    assert len(WebObservationStore().page()["events"]) == 3
