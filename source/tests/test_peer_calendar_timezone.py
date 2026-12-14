"""Billing history shared by devices must keep the source calendar's local time."""
from datetime import UTC, datetime, timedelta

from services.peer_billing_amendments import _zone


def test_peer_billing_uses_named_bangkok_timezone_across_day_boundary():
    zone = _zone({"name": "ICT", "iana": "Asia/Bangkok", "offset_seconds": 25200})
    instant = datetime(2026, 12, 13, 17, 0, tzinfo=UTC)
    assert instant.astimezone(zone).isoformat() == "2026-12-14T00:00:00+07:00"


def test_peer_billing_keeps_historical_offset_when_daylight_saving_changes():
    zone = _zone({"name": "New York", "iana": "America/New_York", "offset_seconds": -18000})
    assert datetime(2026, 1, 10, 12, tzinfo=zone).utcoffset() == timedelta(hours=-5)
    assert datetime(2026, 7, 10, 12, tzinfo=zone).utcoffset() == timedelta(hours=-4)
