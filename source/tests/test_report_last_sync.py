"""เวลาหน้ารายงานต้องมาจากข้อมูลที่รับไว้ ไม่ใช่เวลาส่งหรือเวลาตรวจ SNMP"""
import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace

import pytest

import database
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfigRepository
from services.report_display import format_report_timestamp
from services.report_snapshot import load_report_snapshot, report_last_sync
from services.subject_history import SubjectDailyCacheStore
from test_group_meter_receipts import pair as pair
from test_shared_report_history import event_at, receive, setup as start_meter


def snapshot(index=0):
    return load_report_snapshot(
        index, ("2026-09-01", "2026-09-30"), cache=DailyCacheStore(),
        subject_cache=SubjectDailyCacheStore(), repository=DeviceConfigRepository(),
        cancelled=Event(),
    ).data["last_sync_at"]


@pytest.mark.parametrize("index", range(5))
def test_header_uses_latest_shared_read_even_when_meter_is_unchanged(index):
    local = datetime(2026, 9, 18, 23, 58, tzinfo=timezone(timedelta(hours=7)))
    shared = local.astimezone(UTC) + timedelta(minutes=7)
    anchor, epoch = start_meter(local)
    with database._open() as conn:
        conn.execute("UPDATE devices SET last_success_at=?, last_checked_at=? WHERE slot=0",
                     (local.isoformat(), (local + timedelta(days=1)).isoformat()))
    newer = event_at(anchor, epoch, 100, shared)
    receive(newer, epoch)
    receive(event_at(anchor, epoch, 100, shared - timedelta(minutes=2)), epoch)
    receive(newer, epoch)
    stamp = snapshot(index)
    assert datetime.fromisoformat(stamp) == shared
    assert format_report_timestamp(stamp) == shared.astimezone().strftime("%d/%m/%Y %H:%M")
    assert DeviceConfigRepository().get(0).last_success_at == local.isoformat()


def test_receiver_without_local_success_and_mismatched_serial():
    start = datetime(2026, 9, 18, 10, tzinfo=UTC)
    anchor, epoch = start_meter(start)
    shared = start + timedelta(minutes=7)
    receive(event_at(anchor, epoch, 101, shared), epoch)
    assert datetime.fromisoformat(snapshot()) == shared
    with database._open() as conn:
        conn.execute("UPDATE devices SET serial='REPLACEMENT' WHERE slot=0")
    assert snapshot(4) is None


def test_two_members_share_header_without_copying_local_success_or_cache(pair):
    expected = datetime(2026, 9, 21, 12, tzinfo=UTC)
    for path, local in ((pair.a, expected), (pair.b, expected - timedelta(minutes=7))):
        with sqlite3.connect(path) as conn:
            conn.execute("UPDATE devices SET last_success_at=? WHERE slot=0", (local.isoformat(),))
        with database.report_read_database(path):
            devices = DeviceConfigRepository().list(enabled_only=False)
            assert datetime.fromisoformat(report_last_sync(devices)) == expected
            assert devices[0].last_success_at == local.isoformat()
    assert not (pair.b.parent / "runtime-cache").exists()


def test_unindexed_peer_and_old_epoch_do_not_advance_header():
    start = datetime(2026, 9, 18, 10, tzinfo=UTC)
    anchor, epoch = start_meter(start)
    newer = event_at(anchor, epoch, 101, start + timedelta(minutes=4))
    receive(newer, epoch)
    devices = DeviceConfigRepository().list()
    with database._open() as conn:
        conn.execute("DELETE FROM shared_report_events WHERE event_id=?", (newer["id"],))
    assert datetime.fromisoformat(report_last_sync(devices)) == start
    with database._open() as conn:
        conn.execute("DELETE FROM slot_meter_heads WHERE device_slot=0")
    assert report_last_sync(devices) is None


def test_no_device_identity_does_not_open_shared_history(monkeypatch):
    from services import report_snapshot

    def unexpected_open(**kwargs):
        pytest.fail("ไม่มีหมายเลขเครื่องให้ค้นในประวัติกลุ่ม")

    monkeypatch.setattr(report_snapshot, "_open", unexpected_open)
    assert report_last_sync(()) is None
    local = datetime(2026, 9, 18, 17, 8, tzinfo=UTC)
    device = SimpleNamespace(slot=0, serial="", last_success_at=local.isoformat())
    assert datetime.fromisoformat(report_last_sync([device])) == local


def test_standalone_uses_newest_instant_across_offsets_and_skips_empty_slots():
    devices = [
        SimpleNamespace(slot=0, serial="FIRST", last_success_at="2026-09-19T00:02:00+07:00"),
        SimpleNamespace(slot=1, serial="SECOND", last_success_at="2026-09-18T17:08:00+00:00"),
        SimpleNamespace(slot=2, serial="", last_success_at=None),
    ]
    assert datetime.fromisoformat(report_last_sync(devices)) == datetime(2026, 9, 18, 17, 8, tzinfo=UTC)
    assert report_last_sync(()) is None
