"""เวลาหน้าภาพรวมต้องตรงกับข้อมูล Web ที่เข้ารายงานของเครื่องนั้น"""
from datetime import UTC, date, datetime, timedelta

import pytest

import database
import web_api
from services.device_config import DeviceConfigRepository
from services.summary_service import build_overview_summary
from test_shared_report_history import event_at, receive, setup as start_meter


def overview(start=None, end=None):
    route = next(r for r in web_api.app.routes if r.path == "/api/v1/reports/overview")
    return route.response_model.model_validate(route.endpoint(start, end)).last_sync_at


@pytest.mark.parametrize("minutes", [-7, 7, None])
def test_overview_uses_newest_web_instant_without_changing_local_status(minutes):
    at = datetime(2026, 9, 18, 15, 53, tzinfo=UTC)
    anchor, epoch = start_meter(at - timedelta(hours=1))
    local = at + timedelta(minutes=minutes) if minutes is not None else None
    checked = (at + timedelta(hours=1)).isoformat()
    with database._open() as conn:
        conn.execute("UPDATE devices SET connection_status='offline', last_success_at=?, last_checked_at=? WHERE slot=0",
                     (local.isoformat() if local else None, checked))
    latest = event_at(anchor, epoch, 100, at)
    receive(latest, epoch)
    receive(event_at(anchor, epoch, 100, at - timedelta(minutes=3)), epoch)
    receive(latest, epoch)
    expected = max(at, local or at)
    summary = build_overview_summary("month", now=at.replace(tzinfo=None))
    assert datetime.fromisoformat(summary["quality"]["last_sync_at"]) == expected
    card = summary["devices"][0]
    assert datetime.fromisoformat(card["last_success_at"]) == expected
    assert card["status"] == "offline"
    assert card["last_checked_at"] == checked
    assert datetime.fromisoformat(overview()) == expected
    assert datetime.fromisoformat(overview(date(2020, 1, 1), date(2020, 1, 2))) == expected
    assert DeviceConfigRepository().get(0).last_success_at == (local.isoformat() if local else None)


@pytest.mark.parametrize("change", ["serial", "epoch", "disabled"])
def test_overview_excludes_other_scope(change):
    at = datetime(2026, 9, 18, 15, 53, tzinfo=UTC)
    anchor, epoch = start_meter(at)
    receive(event_at(anchor, epoch, 100, at + timedelta(minutes=1)), epoch)
    with database._open() as conn:
        conn.execute({
            "serial": "UPDATE devices SET serial='REPLACED' WHERE slot=0",
            "epoch": "DELETE FROM slot_meter_heads WHERE device_slot=0",
            "disabled": "UPDATE devices SET enabled=0 WHERE slot=0",
        }[change])
    assert not overview()
    assert not build_overview_summary("day", now=at.replace(tzinfo=None))["quality"]["last_sync_at"]


def test_no_web_read_does_not_use_clock_or_snmp():
    assert not overview()


def test_peer_read_does_not_leak_to_second_device():
    from services.device_config import DeviceConfig

    at = datetime(2026, 9, 18, 15, 53, tzinfo=UTC)
    anchor, epoch = start_meter(at)
    repo = DeviceConfigRepository()
    repo.replace_all([repo.get(0), DeviceConfig(1, "Other", "192.0.2.11", serial="REPORT-B")])
    receive(event_at(anchor, epoch, 101, at + timedelta(minutes=6)), epoch)
    summary = build_overview_summary("month", now=at.replace(tzinfo=None))
    first, second = summary["devices"]
    assert datetime.fromisoformat(first["last_success_at"]) == at + timedelta(minutes=6)
    assert not second["last_success_at"]
    assert summary["quality"]["last_sync_at"] == first["last_success_at"] == overview()
