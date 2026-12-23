"""วันของแคชไทยกับวัน UTC ของกลุ่มต้องมีหลักฐานตรงกันก่อนแสดงยอด"""

import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta, timezone

import pytest

import database
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore, load_raw_counter_history
from services.report_source_consistency import ReportSourceAmbiguity, require_comparable_report_sources
from services.shared_report_history import load_shared_counter_days
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore, _json

THAI = timezone(timedelta(hours=7))
TOTAL = "counter.total.total"
ACCOUNT = "counter.account.total.total"
HOST = "192.0.2.11"
SERIAL = "TEST-UTC"


def _reading(at, *, total=100, account=5, name="Team", account_path="fixture"):
    counts = {
        TOTAL: total,
        "counter.print.total": total,
        "counter.copy.total": 0,
        "counter.print.full_color_total": total,
        "counter.print.bw_total": 0,
        "counter.print.full_color.a4": total,
    }
    counters = [WebCounterValue(k, k, v, "Meter", "fixture") for k, v in counts.items()]
    if account is not None:
        counters.append(
            WebCounterValue(
                ACCOUNT,
                "Total",
                account,
                "Account",
                account_path,
                subject_type="account",
                subject_id="1",
                subject_name=name,
            )
        )
    return MeterReading(HOST, at.isoformat(), tuple(counters), "fixture", WebAuthState.ADMIN)


def _group(day, *, fault=None, prior_hold=False, increase_at=None, early=False, prior_use=False):
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Office", HOST, serial=SERIAL)])
    web = WebObservationStore()
    raw = RawCounterHistoryStore()
    midnight = datetime.combine(day, time.min, THAI)
    baseline = datetime.combine(day - timedelta(days=2), time(8), UTC)
    initial = _reading(baseline, account=4 if prior_hold == "recovered" else 8 if prior_hold is True else 5)
    anchor = web.record(0, initial, at=baseline, serial=SERIAL, printer_name="Office")
    store = SlotEpochStore()
    epoch = store.confirm(
        store.preview(0, anchor["id"], operation="initial", actor="setup_wizard", reason="Reviewed setup")
    )
    with database._open() as conn:
        conn.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"local_installation_id": "pc1"}),))
        conn.executemany(
            "INSERT INTO lan_peer_members VALUES(?,?,?,'{}',0)",
            [("pc1", anchor["payload"]["origin"], "a"), ("pc2", "peer", "b")],
        )
    # ถ้าไม่มีประวัติแคชก่อนหน้า โปรแกรมจะใช้ค่าที่ทบทวนในตัวช่วยตั้งค่าเป็นฐาน
    if fault != "resolution":
        raw.update_reading(0, initial, at=baseline.astimezone(THAI))
    if prior_hold:
        if prior_hold == "recovered":
            reset_at = baseline + timedelta(hours=1)
            dropped = _reading(reset_at, account=3)
            web.record(0, dropped, at=reset_at, serial=SERIAL, printer_name="Office", epoch_id=epoch)
            raw.update_reading(0, dropped, at=reset_at.astimezone(THAI))
        earlier = baseline + timedelta(hours=2)
        web.record(0, _reading(earlier), at=earlier, serial=SERIAL, printer_name="Office", epoch_id=epoch)
        raw.update_reading(0, _reading(earlier), at=earlier.astimezone(THAI))

    # แคชไทยมี 4 รอบ ส่วนกลุ่มเห็น 4 และ 11 รอบในสองวัน UTC ที่ติดกัน
    others = []
    if prior_hold == "peer":
        # เครื่องรับไม่เคยอ่านค่าสูงก่อนรีเซ็ตด้วยตนเอง เห็นค่านั้นในประวัติกลุ่มเท่านั้น
        at = baseline + timedelta(hours=1)
        payload = dict(anchor["payload"], format="komi.web.observation.v2", meter_epoch_id=epoch,
                       origin="peer", read_id="prior-peak", observed_at=at.isoformat(),
                       reading=json.loads(_json(_reading(at, account=8).to_dict())))
        others.append({"id": hashlib.sha256(_json(payload).encode()).hexdigest(), "payload": payload})
    hours = [1, 2, 3, 4] if early else [1, 2, 3, 4, *range(7, 18)]
    if prior_use:
        hours[:0] = [-6, -5]
    if early == "one":
        hours.remove(4)
    # ค่าที่เปลี่ยนในวันเดียวกันตาม UTC แต่อยู่นอกช่วงแคชไทย ห้ามถือว่าเป็นวันที่ยอดคงที่
    if fault == "before":
        hours.insert(0, 0)
    if fault == "after":
        hours.append(18)
    for hour in hours:
        at = midnight + timedelta(hours=hour)
        utc = at.astimezone(UTC)
        step = int(increase_at is not None and hour >= increase_at)
        step += int(prior_use and hour >= -5)
        counts = {"total": 100 + step, "account": 5 + step}
        if hour in (-6, -5, 1, 4, 8, 17):
            raw.update_reading(0, _reading(at, **counts), at=at)
            if fault == "duplicate":
                raw.update_reading(0, _reading(at, account_path="other"), at=at)
            if (hour, fault) in ((1, "missing-first"), (17, "missing-last")):
                continue
            web.record(0, _reading(utc, **counts), at=utc, serial=SERIAL, printer_name="Office", epoch_id=epoch)
            continue
        changes = {"gap": {"account": None}, "reset": {"account": 1}, "rename": {"name": "TEAM"}}
        if hour == (2 if early else 9):
            counts.update(changes.get(fault, {}))
        counts["total"] = {0: 99, 18: 101 + step}.get(hour, counts["total"])
        reading = _reading(utc, **counts)
        payload = dict(
            anchor["payload"],
            format="komi.web.observation.v2",
            meter_epoch_id=epoch,
            origin="peer",
            read_id=str(hour),
            observed_at=utc.isoformat(),
            reading=json.loads(_json(reading.to_dict())),
        )
        others.append({"id": hashlib.sha256(_json(payload).encode()).hexdigest(), "payload": payload})
    for _ in range(2):
        web.receive(others, expected_slot=0, expected_serial=SERIAL, expected_epoch=epoch)

    with database._open() as conn:
        mismatch = {
            "incomplete": ("incomplete", 1),
            "local-reset": ("reset_count", 1),
            "stale": ("last_success", (midnight + timedelta(hours=16, minutes=59)).isoformat()),
            "opening": ("opening_value", 4),
            "closing": ("closing_value", 6),
            "delta": ("delta_value", 1),
            "identity": ("subject_id", "2"),
            "name": ("subject_name", "TEAM"),
            "pending-empty": ("counter_review_json", "{}"),
            "pending-false": ("counter_review_json", "false"),
            "invalid-resolutions": ("counter_resolutions_json", "{}"),
            "wrong-count": ("sample_count", 5),
        }
        if fault in mismatch:
            column, value = mismatch[fault]
            conn.execute(
                f"UPDATE daily_raw_counter_records SET {column}=? WHERE canonical_field=? AND record_date=?",
                (value, ACCOUNT, day.isoformat()),
            )
    return web, epoch


@pytest.mark.parametrize("day", [date(2026, 9, 17), date(2026, 10, 1)])
def test_unchanged_thai_day_crossing_utc_midnight_is_not_double_counted(day):
    _group(day)
    previous = day - timedelta(days=1)
    with database._open(commit=False) as conn:
        samples = conn.execute(
            """SELECT sample_count,opening_value,closing_value,delta_value,first_success,last_success
            FROM daily_raw_counter_records WHERE record_date=? AND canonical_field=?""",
            (day.isoformat(), TOTAL),
        ).fetchone()
        assert samples[:4] == (4, 100, 100, 0)
        assert [datetime.fromisoformat(s).astimezone(UTC).date() for s in samples[4:]] == [previous, day]
        shared = load_shared_counter_days(conn, [0], start=previous, end=day, report_only=True)
        assert {r.day: (r.count, r.closing) for r in shared if r.field == TOTAL} == {previous: (4, 100), day: (11, 100)}

    for start, end in ((day, day), (previous, previous), (previous, day)):
        require_comparable_report_sources([0], start, end)
        rows = load_raw_counter_history([0], period_start=start, period_end=end)
        assert len({(r.record_date, r.canonical_field, r.subject_id) for r in rows}) == len(rows)
        assert {r.record_date for r in rows if r.canonical_field == TOTAL} == {start, end}
        assert all(r.delta_value == 0 for r in rows)


def test_constant_thai_day_preserves_account_review_from_an_earlier_reset():
    day = date(2026, 10, 1)
    _group(day, prior_hold=True)
    require_comparable_report_sources([0], day, day)
    records = load_raw_counter_history([0], period_start=day, period_end=day)
    (account,) = (r for r in records if r.canonical_field == ACCOUNT)
    assert account.needs_review and account.pending_review and account.delta_value == 0


@pytest.mark.parametrize(
    "fault",
    [
        "missing-first",
        "missing-last",
        "stale",
        "pending-empty",
        "pending-false",
        "invalid-resolutions",
        "wrong-count",
        "gap",
        "reset",
        "rename",
        "local-reset",
        "incomplete",
        "opening",
        "closing",
        "delta",
        "identity",
        "name",
        "duplicate",
        "before",
        "after",
        "resolution",
    ],
)
def test_unproved_thai_day_is_still_blocked(fault):
    day = date(2026, 10, 1)
    _group(day, fault=fault)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


@pytest.mark.parametrize("held", [False, "recovered"])
def test_proven_increase_after_boundary_only_counts_on_shared_date(held):
    day = date(2026, 10, 1)
    previous = day - timedelta(days=1)
    _group(day, prior_hold=held, increase_at=15)
    for start, end in ((previous, previous), (day, day), (previous, day)):
        rows = load_raw_counter_history([0], period_start=start, period_end=end)
        for field in (TOTAL, ACCOUNT):
            matches = [r for r in rows if r.canonical_field == field]
            assert len(matches) == (end - start).days + 1
            assert sum(r.delta_value for r in matches) == int(end == day)
            assert all(r.delta_value == 0 for r in matches if r.record_date == previous)
            if held and field == ACCOUNT:
                assert all(r.needs_review for r in matches)


def test_below_previous_high_without_conserved_delta_must_not_be_promoted():
    day = date(2026, 10, 1)
    _group(day, prior_hold=True, increase_at=15)
    with database._open(commit=False) as conn:
        rows = load_shared_counter_days(conn, [0], start=day, end=day, report_only=True)
        account, = (r for r in rows if r.field == ACCOUNT)
        assert (account.opening, account.closing, account.delta) == (5, 6, 0)
    rows = load_raw_counter_history([0], period_start=day, period_end=day)
    subject, = (r for r in rows if r.canonical_field == ACCOUNT)
    assert subject.delta_value == 0 and subject.pending_review and subject.needs_review
    assert (subject.opening_value, subject.closing_value) == (5, 6)
    assert sum(r.delta_value for r in rows if r.canonical_field == TOTAL) == 1


@pytest.mark.parametrize("hour", [3, 7])
def test_increase_before_or_across_group_midnight_remains_ambiguous(hour):
    day = date(2026, 10, 1)
    _group(day, increase_at=hour)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


@pytest.mark.parametrize("fault", ["gap", "reset", "rename", "stale", "incomplete", "duplicate", "after"])
def test_increase_does_not_hide_a_gap_or_unconfirmed_identity(fault):
    day = date(2026, 10, 1)
    _group(day, fault=fault, increase_at=15)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


@pytest.mark.parametrize("early", ["one", True, False])
@pytest.mark.parametrize("prior_use", [False, True])
def test_flat_early_cache_is_not_a_second_group_day(early, prior_use):
    day = date(2026, 10, 1)
    previous = day - timedelta(days=1)
    _group(day, early=early, prior_use=prior_use)
    for start, end in ((day, day), (previous, previous), (previous, day)):
        records = load_raw_counter_history([0], period_start=start, period_end=end)
        for field in (TOTAL, ACCOUNT):
            rows = [r for r in records if r.canonical_field == field]
            expected = [d for d in (previous, day) if start <= d <= end and (d != day or not early)]
            assert [r.record_date for r in rows] == expected
            assert sum(r.delta_value for r in rows) == int(start == previous and prior_use)


@pytest.mark.parametrize("fault", [
    "gap", "reset", "rename", "local-reset", "incomplete", "wrong-count", "name",
    "pending-empty", "missing-first", "delta", "closing", "identity", "duplicate", "before",
])
def test_flat_early_cache_does_not_excuse_invalid_evidence(fault):
    day = date(2026, 10, 1)
    _group(day, early=True, fault=fault)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


def test_increase_within_early_cache_is_not_shifted_to_yesterday():
    day = date(2026, 10, 1)
    _group(day, early=True, increase_at=3)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


@pytest.mark.parametrize("early", ["one", False])
def test_prior_growth_below_old_high_keeps_review_and_is_not_rebilled(early):
    day = date(2026, 10, 1)
    previous = day - timedelta(days=1)
    _group(day, early=early, prior_hold=True, prior_use=True)
    rows = load_raw_counter_history([0], period_start=previous, period_end=day)
    account = [row for row in rows if row.canonical_field == ACCOUNT]
    assert len(account) == (1 if early else 2)
    assert all(row.needs_review and row.pending_review and row.delta_value == 0 for row in account)
    assert sum(row.delta_value for row in rows if row.canonical_field == TOTAL) == 1


@pytest.mark.parametrize("early", ["one", False])
def test_peer_only_reset_keeps_previous_hold_on_a_flat_local_day(early):
    day = date(2026, 10, 1)
    previous = day - timedelta(days=1)
    _group(day, early=early, prior_hold="peer", prior_use=True)
    with database._open(commit=False) as conn:
        cached = conn.execute(
            """SELECT opening_value,closing_value,delta_value,counter_review_json
               FROM daily_raw_counter_records WHERE canonical_field=? AND record_date=?""",
            (ACCOUNT, day.isoformat()),
        ).fetchone()
        assert cached[:3] == (6, 6, 0) and json.loads(cached[3]) is None
        shared = load_shared_counter_days(conn, [0], start=previous, end=previous, report_only=True)
        prior, = (r for r in shared if r.field == ACCOUNT)
        assert (prior.opening, prior.closing, prior.delta) == (5, 6, 0)
        assert "lower_counter_or_clock_conflict" in prior.issues
    for start, end in ((day, day), (previous, previous), (previous, day)):
        rows = load_raw_counter_history([0], period_start=start, period_end=end)
        account = [r for r in rows if r.canonical_field == ACCOUNT]
        assert [r.record_date for r in account] == [
            d for d in (previous, day) if start <= d <= end and (d != day or not early)
        ]
        assert all(r.needs_review and r.pending_review and r.delta_value == 0 for r in account)
        assert sum(r.delta_value for r in rows if r.canonical_field == TOTAL) == int(start == previous)


@pytest.mark.parametrize("prior_use", [False, True])
def test_local_growth_cannot_release_a_group_hold_after_a_peer_reset(prior_use):
    day = date(2026, 10, 1)
    previous = day - timedelta(days=1)
    _group(day, prior_hold="peer", prior_use=prior_use, increase_at=15)
    with database._open(commit=False) as conn:
        delta, review = conn.execute(
            """SELECT delta_value,counter_review_json FROM daily_raw_counter_records
               WHERE record_date=? AND canonical_field=?""",
            (day.isoformat(), ACCOUNT),
        ).fetchone()
        assert delta == 1 and json.loads(review) is None
    for start, end in ((day, day), (previous, previous), (previous, day)):
        rows = load_raw_counter_history([0], period_start=start, period_end=end)
        account = [r for r in rows if r.canonical_field == ACCOUNT]
        assert [r.record_date for r in account] == sorted({start, end})
        assert all(r.needs_review and r.pending_review and r.delta_value == 0 for r in account)
        assert sum(r.delta_value for r in rows if r.canonical_field == TOTAL) == (
            int(end == day) + int(start == previous and prior_use)
        )


@pytest.mark.parametrize("fault", [
    "gap", "rename", "reset", "delta", "wrong-count", "pending-empty", "pending-false",
    "missing-first", "missing-last", "identity", "local-reset", "stale", "invalid-resolutions",
])
def test_earlier_peer_reset_never_excuses_inconsistent_local_evidence(fault):
    day = date(2026, 10, 1)
    _group(day, prior_hold="peer", prior_use=True, fault=fault)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


@pytest.mark.parametrize("fault", ["no-drop-previous", "no-drop-today", "estimated", "wrong-epoch", "unsafe"])
def test_group_only_hold_needs_matching_safe_evidence_on_both_days(fault, monkeypatch):
    from dataclasses import replace

    from services import shared_report_history
    from services.roaming_report import DROP

    day = date(2026, 10, 1)
    previous = day - timedelta(days=1)
    _group(day, prior_hold="peer", prior_use=True, increase_at=15)

    def changed_evidence(*args, **kwargs):
        for row in load_shared_counter_days(*args, **kwargs):
            if row.field == ACCOUNT and row.day == (previous if fault == "no-drop-previous" else day):
                if fault.startswith("no-drop"):
                    assert DROP in row.issues
                    row = replace(row, issues=tuple(i for i in row.issues if i != DROP))
                elif fault == "estimated":
                    row = replace(row, estimated=True)
                elif fault == "wrong-epoch":
                    row = replace(row, epoch_id="another")
                else:
                    row = replace(row, billing_safe=False)
            yield row

    monkeypatch.setattr(shared_report_history, "load_shared_counter_days", changed_evidence)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], previous, day)


@pytest.mark.parametrize("frozen", [date(2026, 9, 30), date(2026, 10, 1)])
def test_early_observation_cannot_override_archived_day(frozen):
    day = date(2026, 10, 1)
    _group(day, early="one")
    with database._open() as conn:
        conn.execute("INSERT INTO report_archive_days VALUES('raw',0,?)", (frozen.isoformat(),))
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


def _receipt_before_local_projection(day):
    web, epoch = _group(day)
    at = datetime.combine(day, time(18), THAI)
    reading = _reading(at, total=101, account=6)
    web.record(0, reading, at=at.astimezone(UTC), serial=SERIAL, printer_name="Office", epoch_id=epoch)
    return at, reading


@pytest.mark.parametrize("entry", ["api", "preview", "excel"])
def test_inflight_local_projection_is_rechecked_once_before_returning(entry, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from threading import Event

    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    import web_api
    from services.daily_cache import DailyCacheStore
    from services.report_export_job import export_report_selection
    from services.report_snapshot import load_report_snapshot
    from services.report_source_consistency import _CalendarProof
    from services.subject_history import SubjectDailyCacheStore

    day = date(2026, 10, 1)
    at, reading = _receipt_before_local_projection(day)
    reconcile = _CalendarProof.reconcile_day
    pending = []

    def simulate_reader_finishing(*args, **kwargs):
        try:
            return reconcile(*args, **kwargs)
        except ReportSourceAmbiguity:
            # ขั้น Web บันทึกเหตุการณ์แล้ว แต่ตัวเขียนรายวันยังไม่ได้ปิดงาน
            if not pending:
                pending.append(writer.submit(RawCounterHistoryStore().update_reading, 0, reading, at=at))
            raise

    monkeypatch.setattr(_CalendarProof, "reconcile_day", simulate_reader_finishing)
    with ThreadPoolExecutor(max_workers=1) as writer:
        if entry == "api":
            with closing(TestClient(web_api.app, raise_server_exceptions=False)) as client:
                result = client.get(f"/api/v1/reports/users?period_start={day}&period_end={day}")
                assert result.status_code == 200
                row, = result.json()["items"]
                assert (row["subject_name"], row["usage"], row["latest_total"]) == ("Team", 1, 6)
        elif entry == "preview":
            view = load_report_snapshot(
                1, (str(day), str(day)), cache=DailyCacheStore(), subject_cache=SubjectDailyCacheStore(),
                repository=DeviceConfigRepository(), cancelled=Event(), database_path=database.get_db_path(),
            )
            row, = view.data["prepared_models"]["users"]
            assert (row["name"], row["usage"], row["latest"]) == ("Team", 1, 6)
        else:
            path = tmp_path / "projected.xlsx"
            export_report_selection(path, day, day, database_path=database.get_db_path(),
                                    cancelled=Event(), progress=lambda *_: None)
            with closing(load_workbook(path, data_only=True)) as book:
                row, = [r for r in book["มุมมองผู้ใช้"].values if r[0] == "Team"]
                assert row[-2] == 1
        assert len(pending) == 1 and pending[0].result() > 0


@pytest.mark.parametrize("fault", ["rename", "missing-last", "unfinished"])
def test_users_http_does_not_publish_an_ambiguous_report(fault):
    from contextlib import closing

    from fastapi.testclient import TestClient

    import web_api

    day = date(2026, 10, 1)
    if fault == "unfinished":
        _receipt_before_local_projection(day)
    else:
        _group(day, fault=fault)
    with closing(TestClient(web_api.app, raise_server_exceptions=False)) as client:
        result = client.get(f"/api/v1/reports/users?period_start={day}&period_end={day}")
        assert result.status_code == 409
        assert result.json() == {"detail": "report_source_ambiguous"}


def test_cancel_while_waiting_for_local_sample_keeps_export_unwritten(tmp_path, monkeypatch):
    from concurrent.futures import CancelledError
    from threading import Event

    from services import report_source_consistency
    from services.report_export_job import export_report_selection

    day = date(2026, 10, 1)
    _receipt_before_local_projection(day)
    cancelled = Event()
    monkeypatch.setattr(report_source_consistency, "sleep", lambda _: cancelled.set())
    target = tmp_path / "not-ready.xlsx"
    with pytest.raises(CancelledError):
        export_report_selection(target, day, day, database_path=database.get_db_path(),
                                cancelled=cancelled, progress=lambda *_: None)
    assert cancelled.is_set() and not target.exists()
