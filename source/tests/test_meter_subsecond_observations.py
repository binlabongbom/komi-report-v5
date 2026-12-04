"""Manual Collector observations retain precise ordering without rewriting history."""
from concurrent.futures import Future
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

import database
from services.background_polling import BackgroundPollingCoordinator
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.pricing import PriceList, PricingRepository
from services.raw_counter_history import load_raw_counter_history
from services.subject_history import SubjectDailyCacheStore
from test_meter_pipeline_audit import CLOSING, OPENING, THAI, FixedProbe, FixedReader, reading


BASE = datetime(2026, 8, 14, 23, 59, 59, tzinfo=THAI)
TOTAL = "counter.total.total"


class ImmediateExecutor:
    """Use the real submitted Collector worker, with deterministic completion."""
    def submit(self, operation, *args, **kwargs):
        future = Future()
        try:
            future.set_result(operation(*args, **kwargs))
        except BaseException as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_kwargs):
        pass


@pytest.fixture
def meter():
    repository = DeviceConfigRepository()
    repository.replace_all([DeviceConfig(0, "Synthetic", "printer.invalid", serial="SYNTHETIC-METER")])
    PricingRepository().set_prices(0, BASE.date(), PriceList())
    cache, subjects = DailyCacheStore(), SubjectDailyCacheStore()
    clock = [BASE]
    reader = FixedReader(reading(OPENING, BASE, "track"))
    collector = BackgroundPollingCoordinator(repository, probe=FixedProbe(), reader=reader,
        cache=cache, subject_cache=subjects, clock=lambda: clock[0])
    collector.executor.shutdown(wait=True)
    collector.executor = ImmediateExecutor()

    def manual(values, stamp):
        clock[0] = stamp
        reader.entry = reading(values, stamp, "track")
        collector.poll_now(0)
        assert not collector.active

    yield SimpleNamespace(manual=manual, cache=cache, subjects=subjects)
    collector.stop(wait=True)


def raw_total(day):
    record, = [r for r in load_raw_counter_history([0])
               if not r.subject_type and r.canonical_field == TOTAL and r.record_date == day]
    return record


@pytest.mark.parametrize("opening_microseconds", [0, 100000])
def test_distinct_subsecond_manual_observations_and_replay_keep_usage_on_the_observed_day(meter, opening_microseconds):
    first = BASE.replace(microsecond=opening_microseconds)
    second = BASE.replace(microsecond=900000)
    meter.manual(OPENING, first)
    meter.manual(CLOSING, second)
    meter.manual(CLOSING, second)  # Exact replay must not add usage or samples.
    state = meter.cache.load(0, BASE.date())
    subject = meter.subjects.load(0, BASE.date())["subjects"]["track:007"]
    raw = raw_total(BASE.date())
    assert state["delta"][TOTAL] == subject["delta_total"] == raw.delta_value == 30
    assert state["sample_count"] == subject["sample_count"] == raw.sample_count == 2
    assert not state.get("ordering_issues")
    assert state["last_success"] == second.isoformat(timespec="microseconds")
    assert state["counter_anchors"]["values"][TOTAL]["observed_at"] == second.isoformat(timespec="microseconds")
    assert subject["last_success"] == raw.last_success == second.isoformat(timespec="microseconds")
    assert state["first_success"] == first.isoformat(timespec="microseconds")
    assert raw.first_success == first.isoformat(timespec="microseconds")
    tomorrow = BASE.date() + timedelta(days=1)
    meter.manual(CLOSING, second.replace(day=15, hour=0, minute=0, second=0, microsecond=100000))
    meter.cache.finalize(0, tomorrow)
    meter.subjects.finalize(0, tomorrow)
    daily = load_usage_history([0], granularity="daily", cache=meter.cache,
                               period_start=BASE.date(), period_end=tomorrow)
    assert {row.period_start: row.total for row in daily} == {BASE.date(): 30, tomorrow: 0}
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT record_date,delta_total FROM daily_subject_records ORDER BY record_date").fetchall() == [
            (BASE.date().isoformat(), 30), (tomorrow.isoformat(), 0)]
    assert raw_total(BASE.date()).delta_value == 30
    assert raw_total(tomorrow).delta_value == 0


def test_genuine_exact_timestamp_conflict_still_rejects_new_values_in_all_stores(meter):
    stamp = BASE.replace(microsecond=100000)
    meter.manual(OPENING, stamp)
    meter.manual(CLOSING, stamp)
    state = meter.cache.load(0, BASE.date())
    subject_state = meter.subjects.load(0, BASE.date())
    subject = subject_state["subjects"]["track:007"]
    raw = raw_total(BASE.date())
    assert state["latest"][TOTAL] == subject["latest_total"] == raw.closing_value == 100
    assert state["delta"][TOTAL] == subject["delta_total"] == raw.delta_value == 0
    assert state["sample_count"] == subject["sample_count"] == raw.sample_count == 1
    assert state["ordering_issues"][-1]["reason"] == "same_timestamp_conflict"
    assert subject_state["ordering_issues"][-1]["reason"] == "same_timestamp_conflict"
    assert raw.reset_count == 0


def test_late_observation_within_one_second_cannot_create_a_false_raw_reset(meter):
    meter.manual(OPENING, BASE.replace(microsecond=100000))
    meter.manual(CLOSING, BASE.replace(microsecond=900000))
    middle = {key: (OPENING[key] + CLOSING[key]) // 2 for key in OPENING}
    meter.manual(middle, BASE.replace(microsecond=500000))
    state = meter.cache.load(0, BASE.date())
    subject_state = meter.subjects.load(0, BASE.date())
    raw = raw_total(BASE.date())
    assert state["delta"][TOTAL] == subject_state["subjects"]["track:007"]["delta_total"] == raw.delta_value == 30
    assert state["latest"][TOTAL] == raw.closing_value == 130
    assert state["ordering_issues"][-1]["reason"] == "late_sample"
    assert subject_state["ordering_issues"][-1]["reason"] == "late_sample"
    assert raw.reset_count == 0 and not raw.pending_review


def make_legacy_second_only(meter, stamp):
    """Prepare old-format synthetic working state; never alter approved history."""
    cache = meter.cache.load(0, stamp.date())
    cache["first_success"] = cache["last_success"] = stamp.isoformat(timespec="seconds")
    for entry in cache.get("counter_anchors", {}).get("values", {}).values():
        entry["observed_at"] = stamp.isoformat(timespec="seconds")
    meter.cache.path(0, stamp.date()).write_text(json.dumps(cache), encoding="utf-8")
    subjects = meter.subjects.load(0, stamp.date())
    subjects["last_success"] = stamp.isoformat(timespec="seconds")
    for entry in subjects["subjects"].values():
        entry["first_success"] = entry["last_success"] = stamp.isoformat(timespec="seconds")
    meter.subjects.path(0, stamp.date()).write_text(json.dumps(subjects), encoding="utf-8")
    with database._open() as conn:
        conn.execute("UPDATE daily_raw_counter_records SET first_success=?,last_success=?",
                     (stamp.isoformat(timespec="seconds"), stamp.isoformat(timespec="seconds")))


def test_legacy_second_only_anchor_stays_conservative_until_an_unambiguous_later_second(meter):
    first = BASE.replace(hour=8, microsecond=100000)
    meter.manual(OPENING, first)
    make_legacy_second_only(meter, first)
    meter.manual(CLOSING, first.replace(microsecond=900000))
    state = meter.cache.load(0, first.date())
    subject = meter.subjects.load(0, first.date())["subjects"]["track:007"]
    raw = raw_total(first.date())
    assert state["latest"][TOTAL] == subject["latest_total"] == raw.closing_value == 100
    assert state["delta"][TOTAL] == subject["delta_total"] == raw.delta_value == 0
    assert state["last_success"] == subject["last_success"] == raw.last_success == first.isoformat(timespec="seconds")
    later = first + timedelta(seconds=1)
    meter.manual(CLOSING, later)
    state = meter.cache.load(0, first.date())
    subject = meter.subjects.load(0, first.date())["subjects"]["track:007"]
    raw = raw_total(first.date())
    assert state["delta"][TOTAL] == subject["delta_total"] == raw.delta_value == 30
    assert state["last_success"] == subject["last_success"] == raw.last_success == later.isoformat(timespec="microseconds")


def test_whole_second_input_keeps_its_time_and_explicit_precision_for_future_observations(meter):
    first = BASE.replace(hour=8, microsecond=0)
    second = first + timedelta(seconds=1)
    meter.manual(OPENING, first)
    meter.manual(CLOSING, second)
    state = meter.cache.load(0, first.date())
    raw = raw_total(first.date())
    assert state["delta"][TOTAL] == raw.delta_value == 30
    assert datetime.fromisoformat(state["last_success"]) == second
    assert state["last_success"] == raw.last_success == second.isoformat(timespec="microseconds")


def test_new_precision_does_not_rewrite_legacy_finalized_source_or_ledger(meter):
    first = BASE.replace(hour=8, microsecond=100000)
    meter.manual(OPENING, first)
    make_legacy_second_only(meter, first)
    meter.cache.finalize(0, first.date())
    meter.subjects.finalize(0, first.date())
    with database._open(commit=False) as conn:
        daily = conn.execute("SELECT * FROM daily_meter_records ORDER BY id").fetchall()
        subjects = conn.execute("SELECT * FROM daily_subject_records ORDER BY id").fetchall()
        ledger = conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall()
    meter.manual(CLOSING, first + timedelta(days=1))
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT * FROM daily_meter_records ORDER BY id").fetchall() == daily
        assert conn.execute("SELECT * FROM daily_subject_records ORDER BY id").fetchall() == subjects
        assert conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall() == ledger
