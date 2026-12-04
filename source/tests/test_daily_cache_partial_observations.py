"""A missing Web field is not zero and must not discard its actual anchor."""
from datetime import datetime, timedelta, timezone
import json
from threading import Event

import pytest
from openpyxl import load_workbook

from database import _open, get_db_path
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore, load_raw_counter_history
from services.report_export_job import export_report_selection
from services.usage import default_usage_groups


BW = "counter.print.bw_total"
FIRST = datetime(2026, 12, 4, 8, tzinfo=timezone(timedelta(hours=7), "Asia/Bangkok"))


def reading(at, bw, *, total=None, schema="fixture-v1"):
    values = {"counter.total.total": total if total is not None else bw,
              "counter.print.total": total if total is not None else bw,
              "counter.copy.total": 0, "counter.print.bw_large": 0}
    if bw is not None:
        values[BW] = bw
    return MeterReading("printer.invalid", at.isoformat(), tuple(
        WebCounterValue(key, key, value, "fixture", "/counter") for key, value in values.items()
    ), "fixture", WebAuthState.ADMIN, schema_version=schema)


@pytest.fixture
def history(tmp_path):
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Synthetic", "printer.invalid", serial="AUDIT-A")])
    return DailyCacheStore(tmp_path / "cache"), RawCounterHistoryStore()


def save(history, at, bw, **kwargs):
    cache, raw = history
    result = reading(at, bw, **kwargs)
    state = cache.update_reading(0, result, at=at)
    raw.update_reading(0, result, at=at)
    return state


@pytest.mark.parametrize("opening,closing", [(100, 110), (0, 7)])
def test_partial_result_keeps_per_counter_anchor_and_agrees_with_exact_raw(history, tmp_path, opening, closing):
    save(history, FIRST, opening)
    save(history, FIRST + timedelta(hours=1), None, total=opening + 2)
    state = save(history, FIRST + timedelta(hours=2), closing)
    expected = closing - opening
    raw, = [r for r in load_raw_counter_history([0]) if r.canonical_field == BW]
    assert state["delta"][BW] == raw.delta_value == expected
    assert default_usage_groups(state["delta"])["A4 B&W (Print)"] == expected
    assert default_usage_groups(state["delta"])["Other size (Print)"] == 0
    result = export_report_selection(tmp_path / "partial-counter.xlsx", FIRST.date(), FIRST.date(),
        database_path=get_db_path(), devices=(), sections=("legacy_printers",),
        cancelled=Event(), progress=lambda *_args: None)
    book = load_workbook(result, data_only=True)
    try:
        row, = [row for row in book["Legacy-รายเครื่อง"].iter_rows(min_row=5, values_only=True) if row[1] == BW]
        assert row[2] == state["delta"][BW] == expected
    finally:
        book.close()


def test_missing_field_retains_its_observation_time_without_inventing_a_new_read(history):
    save(history, FIRST, 100)
    missing_at = FIRST + timedelta(hours=1)
    state = save(history, missing_at, None, total=105)
    assert BW not in state["latest"]
    assert BW not in state["source"]["counter_sources"]
    assert datetime.fromisoformat(state["last_success"]) == missing_at
    anchor = state["counter_anchors"]["values"][BW]
    assert anchor["value"] == 100
    assert datetime.fromisoformat(anchor["observed_at"]) == FIRST


def test_first_appearance_creates_its_own_zero_usage_baseline(history):
    save(history, FIRST, None, total=100)
    state = save(history, FIRST + timedelta(hours=1), 105)
    assert state["opening"][BW] == 105
    assert state["delta"][BW] == 0
    state = save(history, FIRST + timedelta(hours=2), 110)
    assert state["delta"][BW] == 5


def test_returned_measured_zero_is_retained_and_a_decrease_stays_held(history):
    save(history, FIRST, 100)
    save(history, FIRST + timedelta(hours=1), None, total=100)
    state = save(history, FIRST + timedelta(hours=2), 0)
    assert state["latest"][BW] == 0
    assert state["delta"][BW] == 0
    assert state["counter_review"][BW]["before"] == 100
    assert state["counter_review"][BW]["after"] == 0
    state = save(history, FIRST + timedelta(hours=3), 7)
    assert state["delta"][BW] == 0
    assert BW in state["counter_review"]


def test_partial_close_carries_real_anchor_across_day_and_holds_uncertain_day_allocation(history):
    cache, _ = history
    save(history, FIRST, 100)
    save(history, FIRST + timedelta(hours=9), None, total=105)
    first = cache.finalize(0, FIRST.date())
    assert BW not in first.closing
    with _open(commit=False) as conn:
        source, = conn.execute("SELECT source_json FROM daily_meter_records").fetchone()
    assert datetime.fromisoformat(json.loads(source)["counter_anchors"]["values"][BW]["observed_at"]) == FIRST
    returned_at = FIRST + timedelta(days=1)
    state = save(history, returned_at, 110)
    raw, = [r for r in load_raw_counter_history([0]) if r.canonical_field == BW and r.record_date == returned_at.date()]
    assert state["opening"][BW] == 100
    assert state["delta"][BW] == raw.delta_value == 10
    assert state["opening_before_gap"] == FIRST.date().isoformat()
    final = cache.finalize(0, returned_at.date())
    assert final.incomplete


def test_schema_change_rebaselines_instead_of_reusing_old_missing_field_anchor(history):
    save(history, FIRST, 100)
    save(history, FIRST + timedelta(hours=1), None, total=105)
    state = save(history, FIRST + timedelta(hours=2), 900, schema="fixture-v2")
    assert state["opening"][BW] == 900
    assert state["delta"][BW] == 0
    assert state["normalization_rebaseline"]["to_schema"] == "fixture-v2"
    state = save(history, FIRST + timedelta(hours=3), 905, schema="fixture-v2")
    assert state["delta"][BW] == 5


def test_identity_change_never_subtracts_another_printers_retained_anchor(history):
    save(history, FIRST, 100)
    save(history, FIRST + timedelta(hours=1), None, total=105)
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Replacement", "printer.invalid", serial="AUDIT-B")])
    state = save(history, FIRST + timedelta(hours=2), 900)
    assert state["delta"][BW] == 0
    assert state["identity_conflict"]["captured"]["serial"] == "AUDIT-A"
    assert state["identity_conflict"]["current"]["serial"] == "AUDIT-B"


def test_legacy_cache_without_anchor_metadata_keeps_source_shape_and_retry_idempotent(history):
    cache, _ = history
    state = save(history, FIRST, 100)
    state.pop("counter_anchors", None)
    for key in ("first_success", "last_success", "last_checked"):
        state[key] = datetime.fromisoformat(state[key]).isoformat(timespec="seconds")
    cached = json.dumps(state)
    cache.path(0, FIRST.date()).write_text(cached, encoding="utf-8")
    assert cache.finalize(0, FIRST.date()) is not None
    with _open(commit=False) as conn:
        source, = conn.execute("SELECT source_json FROM daily_meter_records").fetchone()
        ledger_before = conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall()
    assert "counter_anchors" not in json.loads(source)
    cache.path(0, FIRST.date()).write_text(cached, encoding="utf-8")
    assert cache.finalize(0, FIRST.date()) is None
    assert not cache.path(0, FIRST.date()).exists()
    with _open(commit=False) as conn:
        assert conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall() == ledger_before


def test_legacy_partial_cache_with_lost_anchor_requires_review_instead_of_reconstructing_usage(history):
    cache, _ = history
    save(history, FIRST, 100)
    state = save(history, FIRST + timedelta(hours=1), None, total=105)
    state.pop("counter_anchors", None)  # The old implementation had no retained per-field evidence.
    cache.path(0, FIRST.date()).write_text(json.dumps(state), encoding="utf-8")
    state = save(history, FIRST + timedelta(hours=2), 110)
    assert state["delta"][BW] == 0
    assert BW in state["counter_anchor_unavailable"]
    assert state["unsafe_reconciliation_seen"]
    state = save(history, FIRST + timedelta(hours=3), 115)
    assert state["delta"][BW] == 5  # Only the newly observed 110 -> 115 interval is provable.
    assert state["unsafe_reconciliation_seen"]
