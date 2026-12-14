from datetime import datetime, time, timedelta

from services.polling import DevicePollState, PollingPolicy, PollingStateMachine, ScheduleWindow
from services.sync_schedule import (
    build_daily_timeline,
    default_schedule_windows,
    dump_schedule_windows,
    editable_schedule_windows,
    load_schedule_windows,
)


def test_saving_active_default_preserves_polling_and_web_conditions():
    fallback = timedelta(minutes=5)
    original = PollingPolicy(work_end=time(23, 28))
    stored = load_schedule_windows(dump_schedule_windows(editable_schedule_windows(original, 5)))
    assert stored
    saved = PollingPolicy(schedule_windows=stored)
    for day in (11, 12):  # Friday and Saturday
        midnight = datetime(2026, 12, day)
        for minute in range(1440):
            at = midnight + timedelta(minutes=minute, seconds=30)
            assert saved.snmp_interval_at(at, fallback) == original.snmp_interval_at(at, fallback)
            assert saved.web_interval_at(at) == original.web_interval_at(at)
        state = DevicePollState(last_snmp_total=2500)
        assert not PollingStateMachine(saved).snmp_success(state, 2500, midnight).request_web
        assert PollingStateMachine(saved).snmp_success(state, 2501, midnight).request_web


def test_adjacent_windows_and_days_use_the_same_validation_and_timeline():
    windows = default_schedule_windows()
    policy = PollingPolicy(schedule_windows=windows)
    friday = build_daily_timeline(policy, snmp_minutes=5, now=datetime(2026, 12, 11))
    assert [row.start_minute for row in friday[1:]] == [0, 480, 510, 990, 1020]
    assert 'Web ทุก 60' in friday[3].web
    saturday = build_daily_timeline(policy, snmp_minutes=5, now=datetime(2026, 12, 12))
    assert len(saturday) == 2
    assert saturday[1].snmp == "—"

    overlap = (
        ScheduleWindow(time(8), time(12), timedelta(minutes=5), weekdays=frozenset({0})),
        ScheduleWindow(time(9), time(10), timedelta(minutes=5), weekdays=frozenset({1})),
        ScheduleWindow(time(10), time(11), timedelta(minutes=5), weekdays=frozenset({0})),
    )
    assert load_schedule_windows(dump_schedule_windows(overlap)) is None


def test_single_minute_window_is_valid_and_has_numeric_boundaries():
    window = ScheduleWindow(time(23, 59), time(23, 59), timedelta(minutes=8), snmp_interval=timedelta(minutes=5))
    assert load_schedule_windows(dump_schedule_windows((window,))) == (window,)
    rows = build_daily_timeline(PollingPolicy(schedule_windows=(window,)), snmp_minutes=5)
    assert (rows[-1].time_range, rows[-1].start_minute, rows[-1].end_minute) == ("23:59", 1439, 1440)
