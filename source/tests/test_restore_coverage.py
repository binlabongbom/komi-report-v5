"""Committed three/ten-page snapshots; no device, credentials or installed app."""
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
import sqlite3

import pytest

import database
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.pricing import PriceList, PricingRepository
from services.raw_counter_history import RawCounterHistoryStore
from services.reconciliation import reconcile_web_counters
from services.restore_coverage import review_restore, review_still_matches
from services.subject_history import SubjectDailyCacheStore
from test_historical_upgrade_baselines import baseline


class Committed:
    def __init__(self, serial="FIXTURE-A", kind="track"):
        self.kind = kind
        DeviceConfigRepository().replace_all([DeviceConfig(0, "Fixture", "fixture.invalid", serial=serial)])
        database.set_cfg("waste_paper_pct", "0")
        PricingRepository().set_prices(0, date(2026, 8, 1), PriceList(a3_color=8, a3_bw=2, a4_color=4, a4_bw=1))
        self.daily, self.raw, self.subject = DailyCacheStore(), RawCounterHistoryStore(), SubjectDailyCacheStore()

    def interval(self, day, opening, closing):
        day = date(2026, 9, day)
        for hour, amount in ((8, opening), (9, closing)):
            at = datetime(day.year, day.month, day.day, hour, tzinfo=baseline.THAI)
            reading = baseline.meter_reading(0, 1000 + amount, 50 + amount, at)
            if self.kind != "track":
                reading = replace(reading, counters=tuple(
                    replace(c, canonical_field=c.canonical_field.replace(".track.", ".user."), subject_type="user")
                    if c.subject_type == "track" else c for c in reading.counters))
            proof = reconcile_web_counters({c.canonical_field: c.count for c in reading.counters if c.subject_type is None})
            assert proof.billing_safe
            self.daily.update_reading(0, reading, at=at, reconciliation=proof)
            self.subject.update_reading(0, reading, at=at)
            self.raw.update_reading(0, reading, at=at)
        assert self.daily.finalize(0, day) is not None
        self.subject.finalize(0, day)


@pytest.fixture
def snapshots(tmp_path):
    current = Path(database.get_db_path())
    writer = Committed()
    writer.interval(1, 0, 3)
    older = database.copy_database_for_first_run(tmp_path / "apparently-new-2099.db")
    writer.interval(2, 3, 10)
    same = database.copy_database_for_first_run(tmp_path / "apparently-old-2000.db")
    return current, older, same, writer


def independent(tmp_path, serial, kind="track", closing=10):
    original = database.get_db_path()
    path = tmp_path / f"independent-{serial}-{kind}.db"
    database.set_db_path(path)
    try:
        database.init_db()
        writer = Committed(serial, kind)
        writer.interval(1, 0, 3)
        writer.interval(2, 3, closing)
    finally:
        database.set_db_path(original)
    return path


def test_committed_ten_vs_three_identifies_only_same_device_account_missing_interval(snapshots):
    current, older, same, _ = snapshots
    before = {p: p.read_bytes() for p in (current, older, same)}
    review = review_restore(current, older)
    assert review.status == "missing_intervals" and review.selectable and not review.partial
    assert {(v.serial, v.kind, v.subject_id, v.closing - v.opening) for v in review.missing} == {
        ("FIXTURE-A", "device", "", 7), ("FIXTURE-A", "track", "007", 7)}
    assert all(v.last.startswith("2026-09-02T09:00:00") for v in review.missing)
    assert review_still_matches(review, current, older)
    assert all(p.read_bytes() == data for p, data in before.items())


def test_same_saved_coverage_and_copied_binding_do_not_use_filename_or_mtime(snapshots, tmp_path):
    import os
    current, older, same, _ = snapshots
    os.utime(older, None)  # A genuinely older saved stream touched today.
    assert review_restore(current, older).status == "missing_intervals"
    os.utime(older, (4102444800, 4102444800))
    os.utime(same, (946684800, 946684800))
    review = review_restore(current, same)
    assert review.status == "covered" and not review.missing and not review.partial
    assert review.current_digest == review.selected_digest
    copied = database.copy_database_for_first_run(tmp_path / "selected-copy.db", snapshot_source=same)
    assert review_still_matches(review, current, copied)
    assert review_restore(current, older).status == "missing_intervals"


@pytest.mark.parametrize("change", ("device", "kind"))
def test_another_device_or_user_007_never_proves_track_007_coverage(snapshots, tmp_path, change):
    current, _, _, _ = snapshots
    other = independent(tmp_path, "FIXTURE-B" if change == "device" else "FIXTURE-A",
                        "user" if change == "kind" else "track")
    review = review_restore(current, other)
    assert review.status == "incomparable" and not review.missing and review.partial
    assert review.selectable  # Only an explicit independent-database choice.


@pytest.mark.parametrize("damage", ("no_originals", "reset", "epoch", "unreadable"))
def test_missing_or_unsafe_evidence_does_not_invent_age_or_usage(snapshots, damage):
    current, older, _, _ = snapshots
    if damage == "unreadable":
        older.write_bytes(b"synthetic unreadable database")
    else:
        with closing(sqlite3.connect(older)) as conn, conn:
            if damage == "no_originals":
                conn.execute("DELETE FROM daily_raw_counter_records")
                conn.execute("DELETE FROM daily_meter_records")
                conn.execute("DELETE FROM daily_subject_records")
            elif damage == "reset":
                conn.execute("UPDATE daily_raw_counter_records SET reset_count=1")
                conn.execute("UPDATE daily_meter_records SET incomplete=1")
                conn.execute("UPDATE daily_subject_records SET incomplete=1")
            else:
                # Existing metadata, no schema/version change or epoch adapter.
                conn.execute("UPDATE daily_meter_records SET source_json=json_set(source_json,'$.slot_epoch','fixture-epoch')")
                conn.execute("UPDATE daily_subject_records SET source_json=json_set(source_json,'$.slot_epoch','fixture-epoch')")
    before = older.read_bytes(), current.read_bytes()
    review = review_restore(current, older)
    assert review.status in {"incomparable", "unreadable"} and not review.missing
    if damage == "unreadable":
        assert not review.selectable
    assert (older.read_bytes(), current.read_bytes()) == before


def test_current_commit_after_review_invalidates_the_choice(snapshots):
    current, older, _, writer = snapshots
    review = review_restore(current, older)
    writer.interval(3, 10, 12)
    assert not review_still_matches(review, current, older)


def test_conflicting_counter_at_same_time_is_not_called_an_older_snapshot(snapshots, tmp_path):
    current, _, _, _ = snapshots
    conflicting = independent(tmp_path, "FIXTURE-A", closing=8)
    review = review_restore(current, conflicting)
    assert review.status == "incomparable" and not review.missing and review.partial


def test_wal_committed_interval_is_compared_without_changing_source_db_or_wal(snapshots):
    current, _, same, writer = snapshots
    with closing(sqlite3.connect(current)) as held:
        held.execute("PRAGMA journal_mode=WAL")
        writer.interval(3, 10, 12)
        wal = Path(str(current) + "-wal")
        assert wal.exists() and wal.stat().st_size > 0
        before = current.read_bytes(), wal.read_bytes(), same.read_bytes()
        review = review_restore(current, same)
        assert review.status == "missing_intervals"
        assert any(v.last.startswith("2026-09-03T09:00:00") and v.closing-v.opening == 2
                   for v in review.missing)
        assert (current.read_bytes(), wal.read_bytes(), same.read_bytes()) == before


def test_newer_printer_b_observation_never_hides_printer_a_missing_interval(snapshots):
    current, older, _, _ = snapshots
    database.set_db_path(older)
    try:
        DeviceConfigRepository().replace_all([
            DeviceConfigRepository().list()[0],
            DeviceConfig(1, "Fixture B", "fixture-b.invalid", serial="FIXTURE-B"),
        ])
        PricingRepository().set_prices(1, date(2026, 8, 1), PriceList(a3_color=8, a3_bw=2, a4_color=4, a4_bw=1))
        day = date(2026, 9, 10)  # Later than A's current and old observations.
        daily, raw, subjects = DailyCacheStore(), RawCounterHistoryStore(), SubjectDailyCacheStore()
        for hour, amount in ((8, 1000), (9, 1005)):
            at = datetime(2026, 9, 10, hour, tzinfo=baseline.THAI)
            reading = baseline.meter_reading(1, amount, amount, at)
            proof = reconcile_web_counters({c.canonical_field: c.count for c in reading.counters if c.subject_type is None})
            daily.update_reading(1, reading, at=at, reconciliation=proof)
            raw.update_reading(1, reading, at=at)
            subjects.update_reading(1, reading, at=at)
        assert daily.finalize(1, day) is not None
        subjects.finalize(1, day)
    finally:
        database.set_db_path(current)
    before = current.read_bytes(), older.read_bytes()
    review = review_restore(current, older)
    assert review.status == "missing_intervals" and review.partial
    assert {v.serial for v in review.missing} == {"FIXTURE-A"}
    assert {v.subject_id for v in review.missing} == {"", "007"}
    assert all(v.last.startswith("2026-09-02T09:00:00") for v in review.missing)
    assert (current.read_bytes(), older.read_bytes()) == before
