"""Conflicting counters must not acquire a value by their position in a payload."""
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import database
from komi_snmp_profiler.connectors import WebConnectionCounterConnector
from services.background_polling import BackgroundPollingCoordinator
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.pricing import PriceList, PricingRepository
from services.raw_counter_history import RawCounterHistoryStore, load_raw_counter_history
from services.subject_history import SubjectDailyCacheStore
from test_meter_pipeline_audit import CLOSING, OPENING, THAI, FixedProbe, FixedReader, reading
from test_meter_subsecond_observations import ImmediateExecutor


START = datetime(2026, 8, 14, 8, tzinfo=THAI)
DEVICE_TOTAL = "counter.total.total"
TRACK_TOTAL = "counter.track.total.total"


def parsed_total(values, stamp, totals=None):
    entry = reading(values, stamp, "track")
    rows = [{"Type": "Total", "Count": str(value)} for value in
            (totals if totals is not None else [values["total.total"]])]
    parsed = WebConnectionCounterConnector._parse_counter_info(
        {"TotalCounterList": {"TotalCounter": rows}})
    return replace(entry, counters=(*parsed, *(c for c in entry.counters if c.canonical_field != DEVICE_TOTAL)))


@pytest.fixture
def meter():
    repository = DeviceConfigRepository()
    repository.replace_all([DeviceConfig(0, "Synthetic", "printer.invalid", serial="SYNTHETIC-METER")])
    PricingRepository().set_prices(0, START.date(), PriceList())
    cache, subjects, raw = DailyCacheStore(), SubjectDailyCacheStore(), RawCounterHistoryStore()
    clock = [START]
    reader = FixedReader(parsed_total(OPENING, START))
    collector = BackgroundPollingCoordinator(repository, probe=FixedProbe(), reader=reader,
        cache=cache, subject_cache=subjects, raw_counter_history=raw, clock=lambda: clock[0])
    collector.executor.shutdown(wait=True)
    collector.executor = ImmediateExecutor()

    def manual(entry, stamp):
        clock[0], reader.entry = stamp, entry
        collector.poll_now(0)
        assert not collector.active

    yield SimpleNamespace(manual=manual, cache=cache, subjects=subjects, raw=raw, collector=collector)
    collector.stop(wait=True)


@pytest.mark.parametrize("totals", [(150, 130), (130, 150)])
def test_conflicting_web_total_does_not_choose_first_or_last_value(meter, totals):
    meter.manual(parsed_total(OPENING, START), START)
    later = START + timedelta(hours=1)
    meter.manual(parsed_total(CLOSING, later, totals), later)
    device = meter.cache.load(0, START.date())
    subject = meter.subjects.load(0, START.date())["subjects"]["track:007"]
    raw, = [r for r in load_raw_counter_history([0]) if r.canonical_field == DEVICE_TOTAL]
    # The source claims both 150 and 130. Neither has proof of being the right
    # close. Keep the last unambiguous observation, including every subject.
    assert device["latest"][DEVICE_TOTAL] == subject["latest_total"] == raw.closing_value == 100
    assert device["delta"][DEVICE_TOTAL] == subject["delta_total"] == raw.delta_value == 0
    assert device["error_count"] == 1
    # Existing wire validation already rejects this identical source identity;
    # retain that protection while closing the different-name subject gap.
    assert len(meter.collector.observations.page()["events"]) == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_first_observation_cannot_count_between_two_names_of_one_account(meter, reverse):
    entry = parsed_total(OPENING, START)
    total, = [c for c in entry.counters if c.canonical_field == TRACK_TOTAL]
    conflicts = [replace(total, count=100, subject_name="Synthetic A"),
                 replace(total, count=200, subject_name="Synthetic B")]
    if reverse:
        conflicts.reverse()
    entry = replace(entry, counters=(*(c for c in entry.counters if c.canonical_field != TRACK_TOTAL), *conflicts))
    meter.manual(entry, START)
    assert not meter.subjects.load(0, START.date())
    assert not load_raw_counter_history([0])
    assert not meter.cache.load(0, START.date()).get("sample_count")
    assert len(meter.collector.observations.page()["events"]) == 1  # original ambiguity retained


@pytest.mark.parametrize("store", ["cache", "subjects", "raw"])
def test_direct_store_entry_rejects_conflict_before_mutating_valid_state(meter, store):
    target = getattr(meter, store)
    first = parsed_total(OPENING, START)
    target.update_reading(0, first, at=START)
    if store == "raw":
        with database._open(commit=False) as conn:
            before = conn.execute("SELECT * FROM daily_raw_counter_records ORDER BY id").fetchall()
    else:
        before = target.path(0, START.date()).read_bytes()
    later = START + timedelta(hours=1)
    with pytest.raises(ValueError, match="Conflicting Web counter"):
        target.update_reading(0, parsed_total(CLOSING, later, [150, 130]), at=later)
    if store == "raw":
        with database._open(commit=False) as conn:
            assert conn.execute("SELECT * FROM daily_raw_counter_records ORDER BY id").fetchall() == before
    else:
        assert target.path(0, START.date()).read_bytes() == before


@pytest.mark.parametrize("reverse", [False, True])
def test_equal_duplicate_totals_are_one_subject_observation(meter, reverse):
    for offset, values in enumerate((OPENING, CLOSING)):
        stamp = START + timedelta(hours=offset)
        entry = parsed_total(values, stamp)
        total, = [c for c in entry.counters if c.canonical_field == TRACK_TOTAL]
        aliases = [replace(total, subject_name="007"), replace(total, subject_name="Synthetic Team")]
        if reverse:
            aliases.reverse()
        entry = replace(entry, counters=(*(c for c in entry.counters if c.canonical_field != TRACK_TOTAL), *aliases))
        meter.manual(entry, stamp)
    subject = meter.subjects.load(0, START.date())["subjects"]["track:007"]
    assert subject["delta_total"] == 30
    assert subject["sample_count"] == 2  # exactly two observations, not four aliases
    assert subject["subject_id"] == "007" and subject["subject_name"] == "Synthetic Team"
