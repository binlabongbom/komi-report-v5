"""แถวหมายเหตุในวันเว้นอ่านต้องไม่ขึ้นกับการมีประวัติเฉพาะเครื่องในวันถัดไป"""
from datetime import UTC, datetime, timedelta

import pytest
from test_billing_web_amendment import event
from test_group_meter_receipts import pair  # noqa: F401

import database
from services.raw_counter_history import RawCounterHistoryStore, load_raw_counter_history
from services.web_observations import WebObservationStore


@pytest.mark.parametrize("only_gap", [False, True])
@pytest.mark.parametrize("days", [2, 3])
def test_mixed_peers_preserve_identical_unobserved_zero_day_notes(only_gap, days, pair):  # noqa: F811
    origin = datetime(2026, 9, 21, 8, tzinfo=UTC)
    resume = origin + timedelta(days=days)
    gap = (resume - timedelta(days=1)).date()
    with database._open() as conn:
        conn.execute("UPDATE web_observation_state SET value='peer-origin' WHERE key='origin'")
    event(resume.day, 505, pair.epoch)
    with database._open() as conn:
        conn.execute("UPDATE web_observation_state SET value=(SELECT origin FROM lan_peer_members "
                     "WHERE member_id='A') WHERE key='origin'")
    event(resume.day, 505, pair.epoch, hour=12)
    reading = WebObservationStore().latest_device_reading(0, "SER-1", "192.0.2.10")
    start, end = (gap, gap) if only_gap else (origin.date(), resume.date())

    def notes():
        return [r for r in load_raw_counter_history([0], period_start=start, period_end=end)
                if r.record_date == gap]

    expected = notes()
    assert expected and all(r.remarks and not r.sample_count and not r.delta_value for r in expected)
    RawCounterHistoryStore().update_reading(0, reading, at=resume.replace(hour=12))
    assert notes() == expected
    assert all(r.first_success is None and r.last_success is None for r in expected)
