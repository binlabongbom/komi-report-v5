from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from services.polling import PollingPolicy, ScheduleWindow

WORKDAYS = frozenset(range(5))


@dataclass(frozen=True)
class DailyTimelineEntry:
    time_range: str
    mode: str
    snmp: str
    web: str
    ram: str
    database: str
    note: str
    start_minute: int = 0
    end_minute: int = 0  # Exclusive.
    snmp_minutes: int = 0
    periodic_web_minutes: int = 0


def _clock(value: object) -> time | None:
    if not isinstance(value, str):
        return None
    try:
        hour, minute = (int(part) for part in value.split(":", 1))
        return time(hour, minute)
    except (TypeError, ValueError):
        return None


def _weekdays(value: object) -> frozenset[int] | None:
    if value is None:
        return frozenset(range(7))
    if not isinstance(value, list) or not value:
        return None
    try:
        parsed = frozenset(int(item) for item in value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed and all(0 <= item <= 6 for item in parsed) else None


def default_schedule_windows() -> tuple[ScheduleWindow, ...]:
    """Weekday policy used when an administrator starts the new table."""
    return (
        ScheduleWindow(time(0, 0), time(8, 0), timedelta(minutes=240), "นอกเวลางาน", timedelta(minutes=60), WORKDAYS),
        ScheduleWindow(time(8, 0), time(8, 30), timedelta(minutes=10), "ช่วงเร่งด่วน", timedelta(minutes=5), WORKDAYS),
        ScheduleWindow(time(8, 30), time(16, 30), timedelta(minutes=60), "เวลาทำงาน", timedelta(minutes=15), WORKDAYS),
        ScheduleWindow(time(16, 30), time(17, 0), timedelta(minutes=10), "ช่วงเร่งด่วน", timedelta(minutes=5), WORKDAYS),
        ScheduleWindow(time(17, 0), time(23, 59), timedelta(minutes=240), "นอกเวลางาน", timedelta(minutes=60), WORKDAYS),
    )


def schedule_overlap(windows: tuple[ScheduleWindow, ...]) -> tuple[ScheduleWindow, ScheduleWindow] | None:
    for weekday in range(7):
        previous = None
        for window in windows:
            if weekday not in window.weekdays:
                continue
            if previous is not None and (previous.end > window.start or previous.start == window.start):
                return previous, window
            previous = window
    return None


def valid_window_times(start: time, end: time) -> bool:
    return start < end or start == end == time(23, 59)


def load_schedule_windows(raw: str) -> tuple[ScheduleWindow, ...] | None:
    """Read a persisted user schedule and fail closed on malformed entries."""
    if not raw or not raw.strip():
        return None
    try:
        values = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(values, list):
        return None
    windows: list[ScheduleWindow] = []
    for index, value in enumerate(values, start=1):
        if not isinstance(value, dict):
            return None
        start = _clock(value.get("start"))
        end = _clock(value.get("end"))
        try:
            web_minutes = int(value.get("web_interval_minutes"))
        except (TypeError, ValueError):
            return None
        try:
            snmp_raw = value.get("snmp_interval_minutes")
            snmp_minutes = None if snmp_raw is None else int(snmp_raw)
        except (TypeError, ValueError):
            return None
        weekdays = _weekdays(value.get("weekdays"))
        web_on_change_only = value.get("web_on_change_only", False)
        if (
            start is None
            or end is None
            or not valid_window_times(start, end)
            or not 1 <= web_minutes <= 1_440
            or (snmp_minutes is not None and not 1 <= snmp_minutes <= 1_440)
            or weekdays is None
            or not isinstance(web_on_change_only, bool)
        ):
            return None
        label = str(value.get("label") or f"ช่วงที่ {index}").strip()
        windows.append(
            ScheduleWindow(
                start=start,
                end=end,
                web_interval=timedelta(minutes=web_minutes),
                label=label or f"ช่วงที่ {index}",
                snmp_interval=(timedelta(minutes=snmp_minutes) if snmp_minutes is not None else None),
                weekdays=weekdays,
                web_on_change_only=web_on_change_only,
            )
        )
    ordered = tuple(sorted(windows, key=lambda item: item.start))
    return None if schedule_overlap(ordered) else ordered


def dump_schedule_windows(windows: tuple[ScheduleWindow, ...] | list[ScheduleWindow]) -> str:
    """Persist only the user-editable scheduling fields."""
    return json.dumps(
        [
            {
                "label": window.label,
                "start": window.start.strftime("%H:%M"),
                "end": window.end.strftime("%H:%M"),
                "web_interval_minutes": int(window.web_interval.total_seconds() // 60),
                "weekdays": sorted(window.weekdays),
                **({"web_on_change_only": True} if window.web_on_change_only else {}),
                **(
                    {"snmp_interval_minutes": int(window.snmp_interval.total_seconds() // 60)}
                    if window.snmp_interval is not None
                    else {}
                ),
            }
            for window in windows
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def schedule_policy(config: Callable[[str, str], str]) -> PollingPolicy:
    return PollingPolicy(
        web_interval=timedelta(minutes=max(1, int(config("web_interval_minutes", "15") or 15))),
        peak_web_interval=timedelta(minutes=max(1, int(config("peak_web_interval_minutes", "5") or 5))),
        work_start=_clock(config("work_start", "08:00")) or time(8, 0),
        work_end=_clock(config("work_end", "17:00")) or time(17, 0),
        schedule_windows=load_schedule_windows(config("sync_schedule_windows", "")),
    )


def schedule_mode_at(now: datetime, policy: PollingPolicy) -> str:
    window = policy.window_at(now)
    if window is not None:
        return window.label
    return "Peak" if policy.is_peak(now) else "Normal"


def _minute_of_day(value: time) -> int:
    return value.hour * 60 + value.minute


def _format_minute(value: int) -> str:
    bounded = max(0, min(1_439, value))
    return f"{bounded // 60:02d}:{bounded % 60:02d}"


def _time_range(start: int, end: int) -> str:
    return _format_minute(start) if start == end else f"{_format_minute(start)}–{_format_minute(end)}"


def _legacy_boundaries(policy: PollingPolicy) -> list[int]:
    margin = int(policy.peak_margin.total_seconds() // 60)
    start = _minute_of_day(policy.work_start)
    end = _minute_of_day(policy.work_end)
    return sorted({0, 1_440, *(max(0, value - margin) for value in (start, end)),
                   *(min(1_440, value + margin + 1) for value in (start, end))})


def _clock_at(minute: int) -> time:
    return time(minute // 60, minute % 60)


def editable_schedule_windows(policy: PollingPolicy, snmp_minutes: int) -> tuple[ScheduleWindow, ...]:
    if policy.schedule_windows is not None:
        return policy.schedule_windows
    boundaries = _legacy_boundaries(policy)
    day = datetime.min
    return tuple(
        ScheduleWindow(
            start=_clock_at(start), end=_clock_at(min(end, 1_439)),
            web_interval=policy.web_interval_at(datetime.combine(day, _clock_at(start))),
            label="ช่วงเร่งด่วน" if policy.is_peak(datetime.combine(day, _clock_at(start))) else "ช่วงปกติ",
            snmp_interval=timedelta(minutes=snmp_minutes), web_on_change_only=True,
        )
        for start, end in zip(boundaries, boundaries[1:], strict=False)
    )


def build_daily_timeline(policy: PollingPolicy, *, snmp_minutes: int, now: datetime | None = None) -> tuple[DailyTimelineEntry, ...]:
    now = now or datetime.now().astimezone()
    if policy.schedule_windows is None:
        boundaries = _legacy_boundaries(policy)
    else:
        points = {0, 1_440}
        for window in policy.schedule_windows:
            if now.weekday() in window.weekdays:
                points.add(_minute_of_day(window.start))
                points.add(1_440 if window.end == time(23, 59) else _minute_of_day(window.end))
        boundaries = sorted(points)

    rows = [
        DailyTimelineEntry(
            time_range="00:00",
            mode="Daily rollover",
            snmp="รอบถัดไปตาม Timer",
            web="ไม่บังคับอ่านเพิ่ม",
            ram="ตรวจ Cache ของวันก่อน",
            database="แพ็ก 1 Daily Record / เครื่อง แล้วลบ Cache เมื่อ commit สำเร็จ",
            note="เกิดเมื่อโปรแกรมทำงานและตรวจพบว่าเปลี่ยนวัน",
        )
    ]
    for start, end in zip(boundaries, boundaries[1:], strict=False):
        at = datetime.combine(now.date(), _clock_at(start), now.tzinfo)
        window = policy.window_at(at)
        interval = policy.snmp_interval_at(at, timedelta(minutes=snmp_minutes))
        web_interval = policy.web_interval_at(at).total_seconds() / 60
        scheduled = interval is not None
        periodic = window is not None and window.periodic_web
        rows.append(
            DailyTimelineEntry(
                time_range=_time_range(start, end - 1),
                mode=schedule_mode_at(at, policy) if scheduled else "ไม่ได้ตั้งเวลาอ่าน",
                snmp=f"SNMP ทุก {interval.total_seconds() / 60:g} นาที" if interval else "—",
                web=(f"Web ทุก {web_interval:g} นาทีเมื่อถึงรอบอ่าน" if periodic else
                     f"Web เมื่อมิเตอร์เปลี่ยน · ห่างอย่างน้อย {web_interval:g} นาที") if scheduled else "—",
                ram="เก็บผลอ่านล่าสุด" if scheduled else "—",
                database="บันทึกยอดที่ตรวจสอบได้เมื่ออ่านสำเร็จ" if scheduled else "—",
                note="ตรวจ Web ตามรอบ SNMP" if periodic else "",
                start_minute=start,
                end_minute=end,
                snmp_minutes=int(interval.total_seconds() // 60) if interval else 0,
                periodic_web_minutes=int(web_interval) if scheduled and periodic else 0,
            )
        )
    return tuple(rows)
