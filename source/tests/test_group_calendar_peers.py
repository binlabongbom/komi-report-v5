"""แคชตามวันของเครื่องอ่านต้องไม่เปลี่ยนวันที่หรือยอดของกลุ่ม"""

import json
import sqlite3
import uuid
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from threading import Event

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_report_timezone_equivalence import ACCOUNT, HOST, SERIAL, THAI, TOTAL, _reading

import database
import web_api
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore, load_raw_counter_history
from services.report_export_job import EmptyReportError, export_report_selection
from services.report_source_consistency import require_comparable_report_sources
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore

FEB = date(2027, 2, 1)
WEST = timezone(timedelta(hours=-5))


def _pair(tmp_path, *, day=FEB, group=UTC, hosts=(THAI, THAI), readers="AAAAAAAA",
          steps=(0, 0, 3, 3, 3, 8, 8, 8), minutes=(-60, -10, 15, 419, 420, 435, 500, 510),
          names=None, user_names=None, aggregate_only=(), account_print=False):
    """ส่งเฉพาะหลักฐาน Web ไม่ส่งแคช แล้วส่งซ้ำย้อนลำดับเหมือนหลังกลับมาออนไลน์"""
    start = datetime.combine(day, time.min, THAI)
    paths = {"A": database.get_db_path(), "B": tmp_path / "receiver.sqlite3"}
    zones = dict(zip(paths, hosts, strict=True))
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Demo", HOST, serial=SERIAL)])
    first = (start + timedelta(minutes=minutes[0])).astimezone(group)
    a = WebObservationStore(paths["A"])
    names = names if names is not None else ["Team"] * len(steps)

    def reading_at(at, index):
        n = steps[index]
        reading = _reading(at, total=100 + n, account=None if index in aggregate_only else 5 + n, name=names[index])
        if account_print and index not in aggregate_only:
            counter = replace(reading.counters[-1], canonical_field="counter.account.print.total")
            reading = replace(reading, counters=(*reading.counters, counter))
        if user_names is None:
            return reading
        user = replace(reading.counters[-1], canonical_field="counter.user.total.total",
                       subject_type="user", subject_name=user_names[index], category="User")
        return replace(reading, counters=(*reading.counters, user))

    anchor = a.record(0, reading_at(first, 0), at=first, serial=SERIAL, printer_name="Demo")
    store = SlotEpochStore()
    epoch = store.confirm(
        store.preview(0, anchor["id"], operation="initial", actor="setup_wizard", reason="Reviewed setup")
    )
    assert readers[0] == "A" and steps[0] == 0
    origins = {"A": anchor["payload"]["origin"], "B": str(uuid.uuid4())}
    with closing(sqlite3.connect(paths["A"])) as source, closing(sqlite3.connect(paths["B"])) as other:
        source.backup(other)
    for member, path in paths.items():
        with closing(sqlite3.connect(path)) as conn, conn:
            if member == "B":
                conn.execute("UPDATE web_observation_state SET value=? WHERE key='origin'", (origins[member],))
            conn.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"local_installation_id": member}),))
            conn.executemany("INSERT INTO lan_peer_members VALUES(?,?,?,'{}',0)",
                             [(key, origin, key.lower()) for key, origin in origins.items()])
    journals = {node: WebObservationStore(path) for node, path in paths.items()}
    sent = {"A": [], "B": []}
    for i, (minute, reader) in enumerate(zip(minutes, readers, strict=True)):
        local = (start + timedelta(minutes=minute)).astimezone(zones[reader])
        utc = local.astimezone(UTC)
        reading = reading_at(utc, i)
        database.set_db_path(paths[reader])
        if i:
            event = journals[reader].record(0, reading, at=utc, serial=SERIAL, printer_name="Demo", epoch_id=epoch)
            sent[reader].append(event)
        RawCounterHistoryStore().update_reading(0, reading, at=local)
    journals_seen = []
    for member, other in (("A", "B"), ("B", "A")):
        for batch in (sent[other][::-1], sent[other]):
            if batch:
                journals[member].receive(batch, expected_slot=0, expected_serial=SERIAL, expected_epoch=epoch)
        with closing(sqlite3.connect(paths[member])) as conn:
            journals_seen.append(conn.execute("SELECT event_id FROM web_observations ORDER BY event_id").fetchall())
    assert journals_seen[0] == journals_seen[1] and len(journals_seen[0]) == len(minutes)
    database.set_db_path(paths["A"])
    return tuple(paths.values())


def _deltas(path, start, end):
    database.set_db_path(path)
    require_comparable_report_sources([0], start, end)
    rows = load_raw_counter_history([0], period_start=start, period_end=end)
    selected = [(row.record_date, row.canonical_field, row.delta_value)
                for row in rows if row.canonical_field in (TOTAL, ACCOUNT)]
    assert len({x[:2] for x in selected}) == len(selected)
    return sorted(selected)


def _http(day, end=None):
    with closing(TestClient(web_api.app, raise_server_exceptions=False)) as client:
        params = dict(period_start=day.isoformat(), period_end=(end or day).isoformat())
        result = [client.get("/api/v1/reports/" + name, params=params) for name in ("overview", "users")]
        assert [r.status_code for r in result] == [200, 200]
        summary, users = (r.json() for r in result)
    return summary, users["items"]


def _export(path, start, end):
    export_report_selection(path, start, end, database_path=database.get_db_path(),
                            cancelled=Event(), progress=lambda *_: None)


def _desktop_snapshot(day, tab):
    from services.daily_cache import DailyCacheStore
    from services.report_snapshot import load_report_snapshot
    from services.subject_history import SubjectDailyCacheStore

    return load_report_snapshot(
        tab, (str(day), str(day)), cache=DailyCacheStore(), subject_cache=SubjectDailyCacheStore(),
        repository=DeviceConfigRepository(), cancelled=Event(), database_path=database.get_db_path(),
    )


def _desktop_users(day):
    return _desktop_snapshot(day, 1).data["prepared_models"]["users"]


@pytest.mark.parametrize("readers", ["AAAAAAAA", "ABAAAAAA", "AABBAABB", "AABBBBAA"])
@pytest.mark.parametrize("group,expected", [(UTC, (3, 5)), (THAI, (0, 8))])
def test_reader_and_receiver_use_the_same_calendar(tmp_path, readers, group, expected):
    previous = FEB - timedelta(days=1)
    left, right = _pair(tmp_path, group=group, readers=readers)
    for start, end in ((previous, previous), (FEB, FEB), (previous, FEB)):
        wanted = sorted((day, field, usage) for day, usage in zip((previous, FEB), expected, strict=True)
                        for field in (TOTAL, ACCOUNT) if start <= day <= end)
        assert _deltas(left, start, end) == _deltas(right, start, end) == wanted


@pytest.mark.parametrize("step", [0, 1])
def test_early_local_samples_do_not_invent_a_group_day(tmp_path, step):
    previous = FEB - timedelta(days=1)
    paths = _pair(tmp_path, readers="AAAA", minutes=(-60, -10, 1, 10), steps=(0, 0, 0, step))
    for path in paths:
        assert _deltas(path, FEB, FEB) == []
        summary, users = _http(FEB)
        assert summary["empty"] is True and not users
        assert not _desktop_users(FEB)
        book = tmp_path / f"{path.stem}.xlsx"
        with pytest.raises(EmptyReportError):
            _export(book, FEB, FEB)
        assert not book.exists()
        assert _deltas(path, previous, FEB) == sorted((previous, f, step) for f in (TOTAL, ACCOUNT))


@pytest.mark.parametrize("group", [UTC, THAI])
@pytest.mark.parametrize("identified", [True, False])
def test_returning_reader_after_peer_work_and_a_closed_day(tmp_path, group, identified):
    """A อ่าน 25, B อ่าน 26 แล้วหยุด 27, B ส่งคืน A วันที่ 28 หลังยอดขยับ"""
    day = date(2026, 12, 28)
    earlier = day - timedelta(days=2)
    times = (-3 * 1440 + 700, -2 * 1440 + 660, -2 * 1440 + 694,
             -2 * 1440 + 970, 509, 537, 540)
    paths = _pair(tmp_path, day=day, group=group, readers="ABBBBBA", minutes=times,
                  steps=(0, 0, 1, 1, 1, 2, 2), names=["Team" if identified else ""] * len(times))
    for path in paths:
        database.set_db_path(path)
        for start, end, amount in ((day, day, 1), (earlier, earlier, 1), (day.replace(day=1), day, 2)):
            summary, users = _http(start, end)
            assert summary["totals"]["usage"] == amount
            item, = users
            assert item["latest_total"] == (6 if end == earlier else 7)
            if identified:
                assert item["usage_available"] and item["usage"] == amount
            else:
                assert not item["usage_available"] and item["needs_review"]
        desktop, = _desktop_users(day)
        assert desktop["latest"] == 7
        book = tmp_path / f"{path.stem}-handback.xlsx"
        _export(book, day, day)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            row, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
            assert row[-3] == 1
            user, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            if identified:
                assert (user[0], user[-2]) == ("Team", 1)
            else:
                assert not isinstance(user[-2], (int, float))
        with database._open(commit=False) as conn:
            assert conn.execute("SELECT COUNT(DISTINCT event_id) FROM web_observations").fetchone() == (7,)
            assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()


def test_returning_reader_cannot_skip_a_missing_intermediate_group_day(tmp_path):
    """ไม่มีหลักฐานวันที่อีกคนอ่าน ต้องไม่ใช้ผลต่างแคชข้ามวันแทน"""
    from services.report_source_consistency import ReportSourceAmbiguity

    day = date(2026, 12, 28)
    left, _ = _pair(tmp_path, day=day, readers="ABBBBBA",
                    minutes=(-3620, -2220, -2186, -1910, 509, 537, 540),
                    steps=(0, 0, 1, 1, 1, 2, 2))
    database.set_db_path(left)
    require_comparable_report_sources([0], day, day)
    with database._open() as conn:
        deleted = conn.execute("DELETE FROM shared_report_days WHERE record_date='2026-12-26'")
        assert deleted.rowcount == 1
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT COUNT(*) FROM web_observations").fetchone() == (7,)
        assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()


def test_id_print_delta_is_visible_without_attributing_a_name_or_charge(tmp_path):
    # Same account ID on consecutive group reads. A weekend is not a daily interval.
    paths = _pair(tmp_path, readers="ABAAB", names=[""] * 5, account_print=True,
                  minutes=(-3 * 1440 + 600, 510, 553, 823, 851), steps=(0, 1, 2, 2, 3))
    for path in paths:
        database.set_db_path(path)
        summary, users = _http(FEB)
        item, = users
        assert summary["totals"]["usage"] == 2
        assert item["latest_total"] == 8 and item["subject_name"] == "1"
        assert item["usage_available"] and item["usage"] == 2 and item["needs_review"]
        row, = _desktop_users(FEB)
        assert row["usage"] == 2 and row["review"] and not row["quantity_verified"]
        book = tmp_path / f"{path.stem}-by-id.xlsx"
        _export(book, FEB, FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            account, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert account[-3:] == (None, 2, "ข้อมูลไม่ครบ")
        with database._open(commit=False) as conn:
            assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()


def test_peer_work_with_a_gap_keeps_id_only_counters_out_of_daily_charges(tmp_path):
    """บัญชีเพิ่มหลังตั้งค่า วันหยุดมีส่วนต่าง ช่วงนี้มีเฉพาะรหัสและไม่ยืนยันชื่อ"""
    day = date(2026, 12, 28)
    paths = _pair(tmp_path, day=day, readers="AABBBBBA", names=[""] * 8,
                  minutes=(-3*1440+620, -3*1440+700, -2*1440+660, -2*1440+694,
                           -2*1440+970, 509, 537, 540),
                  aggregate_only=(0,), steps=(0, 0, 0, 1, 1, 2, 3, 3))
    for path in paths:
        database.set_db_path(path)
        for start, end, amount in ((day, day, 1), (day.replace(day=1), day, 3)):
            summary, users = _http(start, end)
            assert summary["totals"]["usage"] == amount
            item, = users
            assert item["latest_total"] == 8
            assert item["needs_review"] and not item["usage_available"]
        with database._open(commit=False) as conn:
            assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()
        book = tmp_path / f"{path.stem}-id-only.xlsx"
        _export(book, day, day)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            device, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
            account, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert device[-3] == 1 and not isinstance(account[-2], (int, float))


@pytest.mark.parametrize("new_after_setup", [False, True])
def test_old_name_and_missing_roster_cannot_override_id_only_peer_history(tmp_path, new_after_setup):
    # ไม่ใช้ชื่อเก่าก่อนขาดข้อมูล แม้แคชมีป้ายชื่อเดิมอยู่
    day = date(2026, 12, 28)
    sequence = (-6*1440, -5*1440, -4*1440, -3*1440, -2*1440, -2*1440+40, 0, 20, 30)
    paths = _pair(tmp_path, day=day, readers="AABAABBBA", minutes=tuple(t + 600 for t in sequence),
                  names=["" if new_after_setup else "Former"] + [""] * 8,
                  aggregate_only=(0, 2) if new_after_setup else (2,),
                  steps=(0, 0, 0, 0, 0, 1, 2, 3, 3))
    for path in paths:
        database.set_db_path(path)
        overview, users = _http(day)
        assert overview["totals"]["usage"] == 1
        item, = users
        assert item["latest_total"] == 8 and not item["usage_available"]
        assert "Former" not in item["subject_name"]
        raw, = (r for r in load_raw_counter_history([0], period_start=day, period_end=day)
                if r.canonical_field == ACCOUNT)
        assert raw.subject_name != "Former" and raw.pending_review
        assert (raw.opening_value, raw.closing_value, raw.delta_value) == (7, 8, 1)


def test_two_months_user_report_and_export_conserve_usage(tmp_path):
    previous = FEB - timedelta(days=1)
    paths = _pair(tmp_path, readers="ABAAAAAA")
    for path in paths:
        database.set_db_path(path)
        for start, end, usage in ((previous, previous, 3), (FEB, FEB, 5), (previous, FEB, 8)):
            summary, users = _http(start, end)
            assert not summary["empty"] and summary["totals"]["usage"] == usage
            assert [(item["subject_name"], item["usage"]) for item in users] == [("Team", usage)]
            book = tmp_path / f"{path.stem}-{start}-{end}.xlsx"
            _export(book, start, end)
            with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
                main = wb.worksheets[0]
                row, = main.iter_rows(min_row=5, values_only=True)
                assert row[-3] == usage
                daily, = (sheet for sheet in wb if "รายวัน" in sheet.title and "Legacy" in sheet.title)
                dates = [(row[0].date(), max(row[1:])) for row in daily.iter_rows(min_row=5, values_only=True)]
                assert dates == [(d, v) for d, v in ((previous, 3), (FEB, 5)) if start <= d <= end]
            with database._open(commit=False) as conn:
                assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()
                assert conn.execute("SELECT COUNT(DISTINCT event_id) FROM web_observations").fetchone() == (8,)


@pytest.mark.parametrize("group,hosts,expected", [
    (UTC, (UTC, THAI), (3, 5)),
    (UTC, (THAI, UTC), (3, 5)),
    (UTC, (WEST, THAI), (3, 5)),
    (THAI, (WEST, UTC), (0, 8)),
    (THAI, (THAI, WEST), (0, 8)),
])
def test_december_to_january_in_different_pc_timezones(tmp_path, group, hosts, expected):
    day = date(2027, 1, 1)
    prev = day - timedelta(days=1)
    paths = _pair(tmp_path, day=day, hosts=hosts, group=group, readers="AABBBBAA")
    for path in paths:
        rows = _deltas(path, prev, day)
        assert rows == sorted((d, field, amount) for d, amount in zip((prev, day), expected, strict=True)
                              for field in (TOTAL, ACCOUNT))
        assert rows == _deltas(path, prev, prev) + _deltas(path, day, day)


@pytest.mark.parametrize("readers", ["AAAAAAAA", "ABAAAAAA", "AABBBBAA"])
def test_observed_zero_is_not_an_empty_day(tmp_path, readers):
    for path in _pair(tmp_path, readers=readers, steps=(0,) * 8):
        database.set_db_path(path)
        summary, users = _http(FEB)
        assert summary["empty"] is False and summary["totals"]["usage"] == 0
        assert [(row["subject_name"], row["usage"]) for row in users] == [("Team", 0)]
        assert users[0]["usage_available"] and users[0]["interval_usage"] is None
        assert summary["top_users"][0]["usage_available"]
        book = tmp_path / f"zero-{path.stem}.xlsx"
        _export(book, FEB, FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            row, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
            assert row[-3] == 0


@pytest.mark.parametrize("readers", ["AAAAAAAA", "ABAAAAAA", "AABBBBAA"])
def test_id_only_tail_preserves_name_amount_and_review_across_the_split(tmp_path, readers):
    for path in _pair(tmp_path, readers=readers, names=["Team"] * 7 + [""]):
        database.set_db_path(path)
        summary, users = _http(FEB)
        assert summary["totals"]["usage"] == 5
        item, = users
        assert (item["subject_name"], item["usage"], item["needs_review"]) == ("Team", 5, True)
        assert item["usage_available"] and item["interval_usage"] is None
        book = tmp_path / f"review-{path.stem}.xlsx"
        _export(book, FEB, FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            row, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert (row[0], row[-2], row[-1]) == ("Team", 5, "ข้อมูลไม่ครบ")


@pytest.mark.parametrize("readers", ["AAAAAAAA", "ABAAAAAA", "AABBAABB"])
def test_whole_day_without_names_is_unknown_not_confirmed_zero(tmp_path, readers):
    for path in _pair(tmp_path, readers=readers, names=[""] * 8):
        database.set_db_path(path)
        summary, users = _http(FEB)
        assert summary["totals"]["usage"] == 5
        item, = users
        assert item["needs_review"] and item["warnings"] and item["latest_total"] == 13
        assert not item["usage_available"] and item["interval_usage"] is None
        assert not summary["top_users"][0]["usage_available"]
        row, = _desktop_users(FEB)
        assert row["review"] and row["account_windows"] and row["latest"] == 13
        book = tmp_path / f"pending-{path.stem}.xlsx"
        _export(book, FEB, FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            row, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert (row[-2], row[-1]) == ("ยังระบุไม่ได้", "ข้อมูลไม่ครบ")


@pytest.mark.parametrize("reason", ["billing", "price"])
def test_new_day_first_read_can_increase_without_releasing_a_price_hold(tmp_path, reason):
    from services.monthly_history import load_usage_history
    from services.pricing import PriceList, PricingRepository

    for path in _pair(tmp_path, readers="AABBBBAA", group=THAI, hosts=(WEST, UTC)):
        database.set_db_path(path)
        database.set_cfg("billing_day", "31" if reason == "billing" else "25")
        pricing = PricingRepository()
        pricing.set_prices(0, FEB - timedelta(days=1), PriceList(a4_color=1))
        if reason == "price":
            pricing.set_prices(0, FEB, PriceList(a4_color=2))
        assert _deltas(path, FEB, FEB) == sorted((FEB, f, 8) for f in (TOTAL, ACCOUNT))
        records = load_raw_counter_history([0], period_start=FEB, period_end=FEB)
        (counter,) = (r for r in records if r.canonical_field == TOTAL)
        assert counter.needs_review and counter.remarks
        (day,) = load_usage_history([0], granularity="daily", today=FEB, period_start=FEB, period_end=FEB)
        assert not day.provisional_cost_available
        assert day.provisional_total == 8 and day.total == 0 and day.day_count == 0
        with database._open(commit=False) as conn:
            assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()


@pytest.mark.parametrize("fault", ["missing", "duplicate", "unbound", "renamed", "stale", "frozen", "cross-slot"])
def test_split_requires_a_complete_accepted_journal(tmp_path, fault):
    from services.report_source_consistency import ReportSourceAmbiguity

    paths = _pair(tmp_path, readers="ABAAAAAA")
    database.set_db_path(paths[0])
    with database._open() as conn:
        sql = {
            "missing": "DELETE FROM shared_report_events",
            "duplicate": "UPDATE daily_raw_counter_records SET sample_count=sample_count+1",
            "unbound": "UPDATE lan_peer_members SET revoked=1 WHERE member_id='B'",
            "renamed": "UPDATE daily_raw_counter_records SET subject_name='team' WHERE subject_type='account'",
            "stale": "UPDATE daily_raw_counter_records SET opening_value=opening_value+1",
            "frozen": "INSERT INTO report_archive_days VALUES('raw',0,'2027-01-31')",
            "cross-slot": "UPDATE web_observations SET document_json=json_set(document_json,'$.payload.slot',2)",
        }
        conn.execute(sql[fault])
    target = tmp_path / "blocked.xlsx"
    with pytest.raises(ReportSourceAmbiguity):
        _export(target, FEB, FEB)
    assert not target.exists()


@pytest.mark.parametrize("group,expected", [(UTC, 5), (THAI, 8)])
@pytest.mark.parametrize("readers", ["AAAAAAAA", "AABBBBAA"])
def test_names_of_user_and_account_with_equal_ids_stay_separate(tmp_path, group, expected, readers):
    for path in _pair(tmp_path, group=group, readers=readers, names=["0018"] * 8, user_names=["Staff"] * 8):
        database.set_db_path(path)
        summary, users = _http(FEB)
        assert summary["totals"]["usage"] == expected
        assert sorted((r["subject_type"], r["subject_name"], r["usage"]) for r in users) == [
            ("account", "0018", expected), ("user", "Staff", expected),
        ]
        assert sorted((r["name"], r["usage"]) for r in _desktop_users(FEB)) == [
            ("0018", expected), ("Staff", expected),
        ]
        book = tmp_path / f"names-{path.stem}.xlsx"
        _export(book, FEB, FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            rows = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert sorted((r[0], r[-2]) for r in rows) == [("0018", expected), ("Staff", expected)]


@pytest.mark.parametrize("readers", ["AAAABABA", "ABABABAB"])
@pytest.mark.parametrize("increase", [0, 2])
def test_carried_label_cannot_block_or_credit_a_later_id_only_day(tmp_path, readers, increase):
    # เวลา 00:00 ในไทยเป็นวันก่อนของกลุ่ม UTC ชื่อท้ายวันเก่าค้างอยู่ในแคช
    # แต่วันใหม่มีเพียงรหัส ยอดเครื่องต้องตรงกันและห้ามยกหน้าให้ชื่อเดิม
    paths = _pair(tmp_path, readers=readers, names=["Team"] * 3 + [""] * 5,
                  minutes=(-90, -30, -15, 0, 440, 500, 528, 560),
                  steps=(0, 0, 1, 1, 1, 1 + increase, 1 + increase, 1 + increase))
    for path in paths:
        database.set_db_path(path)
        summary, users = _http(FEB)
        assert summary["totals"]["usage"] == increase
        account, = users
        assert account["latest_total"] == 6 + increase
        assert account["needs_review"] and not account["usage_available"]
        assert not account["usage"] and account["interval_usage"] is None
        row, = _desktop_users(FEB)
        assert row["review"] and not row["quantity_verified"] and not row["usage"]
        book = tmp_path / f"carried-{path.stem}.xlsx"
        _export(book, FEB, FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            main, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
            item, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert main[-3] == increase and item[-2:] == ("ยังระบุไม่ได้", "ข้อมูลไม่ครบ")


@pytest.mark.parametrize("fault", ["different_case", "unseen_name", "missing", "rename", "reset"])
def test_carried_label_requires_a_continuous_local_source(tmp_path, fault):
    from services.report_source_consistency import ReportSourceAmbiguity

    # รอบ 00:00 เป็นของผู้รับช่วง B ส่วนแคชของ A เริ่ม 00:01 แล้วยังอ่านตอน 07:20
    names = ["Team"] * 3 + [""] * 5
    steps = [0, 0, 1, 1, 1, 1, 1, 1]
    if fault == "rename":
        names[3] = "Other"
    if fault == "reset":
        steps[3] = 0
    left, _ = _pair(tmp_path, readers="AAABAAAA", names=names, steps=steps,
                    minutes=(-90, -30, -15, 0, 1, 440, 500, 560),
                    aggregate_only=(3,) if fault == "missing" else ())
    database.set_db_path(left)
    if fault in {"different_case", "unseen_name"}:
        with database._open() as conn:
            conn.execute("UPDATE daily_raw_counter_records SET subject_name=? "
                         "WHERE subject_type='account' AND record_date=?",
                         ("team" if fault == "different_case" else "Other", str(FEB)))
    target = tmp_path / "blocked-label.xlsx"
    with pytest.raises(ReportSourceAmbiguity):
        _export(target, FEB, FEB)
    assert not target.exists()


@pytest.mark.parametrize("readers", ["AAAAAAAA", "AABBBBAA"])
def test_id_only_crossing_group_midnight_keeps_review_on_both_machines(tmp_path, readers):
    for path in _pair(tmp_path, group=THAI, hosts=(WEST, UTC), readers=readers, names=[""] * 8):
        database.set_db_path(path)
        summary, users = _http(FEB)
        assert summary["totals"]["usage"] == 8
        account, = users
        assert account["needs_review"] and not account["usage_available"]
        assert account["latest_total"] == 13 and account["interval_usage"] is None
        row, = _desktop_users(FEB)
        assert row["review"] and row["account_windows"]
        book = tmp_path / f"unknown-{path.stem}.xlsx"
        _export(book, FEB, FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            account_row, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert account_row[-2:] == ("ยังระบุไม่ได้", "ข้อมูลไม่ครบ")


@pytest.mark.parametrize("group", [THAI, UTC])
@pytest.mark.parametrize("readers", ["AAAAAAAA", "AABBBBAA"])
def test_group_day_matching_local_day_still_preserves_pending_identity(tmp_path, group, readers):
    paths = _pair(tmp_path, group=group, hosts=(group, group), readers=readers, names=[""] * 8)
    for path in paths:
        database.set_db_path(path)
        records = load_raw_counter_history([0], period_start=FEB, period_end=FEB)
        row, = (r for r in records if r.canonical_field == ACCOUNT)
        assert row.needs_review and row.account_window and not row.account_window.reportable
        target = tmp_path / f"same-day-{path.stem}.xlsx"
        _export(target, FEB, FEB)
        with closing(load_workbook(target, read_only=True, data_only=True)) as wb:
            raw, = (sheet for sheet in wb if "Legacy" in sheet.title and "ผู้ใช้" in sheet.title)
            subject, = raw.iter_rows(min_row=5, values_only=True)
            assert subject[1] == "ยังระบุไม่ได้"


@pytest.mark.parametrize("bad_name", ["", "1"])
def test_user_counter_never_inherits_an_account_label_when_its_own_name_is_missing(tmp_path, bad_name):
    from services.report_source_consistency import ReportSourceAmbiguity

    left, _ = _pair(tmp_path, user_names=["Staff"] * 3 + [bad_name] + ["Staff"] * 4)
    database.set_db_path(left)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], FEB, FEB)


@pytest.mark.parametrize("temporary_name", ["STAFF", "Team"])
def test_verified_user_rename_back_keeps_id_separate_from_account_at_midnight(tmp_path, temporary_name):
    for path in _pair(tmp_path, user_names=["Staff"] * 3 + [temporary_name] + ["Staff"] * 4):
        database.set_db_path(path)
        for day, name, delta in ((FEB - timedelta(days=1), temporary_name, 3), (FEB, "Staff", 5)):
            summary, rows = _http(day)
            assert summary["totals"]["usage"] == delta
            assert sorted((r["subject_type"], r["subject_name"], r["usage"]) for r in rows) == [
                ("account", "Team", delta), ("user", name, delta),
            ]


@pytest.mark.parametrize("kind,usage,label", [
    ("unknown", None, "ยังระบุไม่ได้"),
    ("zero", 0, "0"),
    ("zero-tail", 0, "0 · ข้อมูลไม่ครบ"),
    ("partial", 5, "5 · ข้อมูลไม่ครบ"),
    ("measured", 5, "5"),
])
def test_desktop_overview_uses_the_same_evidence_as_users_and_excel(tmp_path, kind, usage, label):
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    from ui.cloud_reports import CloudReportsWidget

    names = [""] * 8 if kind == "unknown" else ["Team"] * 8
    if kind in ("partial", "zero-tail"):
        names[-1] = ""
    options = {"steps": (0,) * 8} if usage == 0 else {}
    paths = _pair(tmp_path, readers="AABBBBAA", names=names, **options)
    app = QApplication.instance() or QApplication([])
    for path in paths:
        database.set_db_path(path)
        summary, users = _http(FEB)
        item, = users
        assert (item["usage"] if item["usage_available"] else None) == usage
        data = _desktop_snapshot(FEB, 0).data
        widget = CloudReportsWidget(staged=True)
        try:
            widget.resize(1160, 720)
            widget.show()
            widget.ensure_tab(0)
            widget.set_data(**data, tab_index=0, snapshot_token=(kind, path.stem, data["period"]))
            for attempt in range(400):
                QTest.qWait(10)
                if not widget._context_rendering and attempt >= 4:
                    break
            assert not widget._context_rendering and not widget._total_unverified
            assert widget.overview_users.item(0, 3).text() == label
            assert int(widget.overview_kpis["total_usage"]._full_value) == summary["totals"]["usage"]
        finally:
            widget.close()
            app.processEvents()
        target = tmp_path / f"visible-{path.stem}.xlsx"
        _export(target, FEB, FEB)
        with closing(load_workbook(target, read_only=True, data_only=True)) as wb:
            subject, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert subject[-2] == ("ยังระบุไม่ได้" if usage is None else usage)


@pytest.mark.parametrize("group,expected", [(UTC, (3, 5)), (THAI, (0, 8))])
@pytest.mark.parametrize("readers", ["AAAAAAAA", "ABABABAB", "AAAAABBB", "AABBBBAA"])
def test_increase_exactly_at_both_midnights_counts_once(tmp_path, group, expected, readers):
    day = date(2027, 1, 1)
    prior = day - timedelta(days=1)
    paths = _pair(tmp_path, day=day, group=group, readers=readers, hosts=(THAI, UTC),
                  minutes=(-60, -1, 0, 1, 419, 420, 421, 435), steps=(0, 0, 1, 1, 3, 4, 4, 8))
    for path in paths:
        combined = _deltas(path, prior, day)
        assert combined == sorted((d, f, n) for d, n in zip((prior, day), expected, strict=True)
                                  for f in (TOTAL, ACCOUNT))
        assert combined == _deltas(path, prior, prior) + _deltas(path, day, day)


@pytest.mark.parametrize("readers", ["AAAAAAAA", "AAAAAABB", "ABBBBBAA"])
def test_first_aggregate_only_read_does_not_replace_account_evidence_in_a_month(tmp_path, readers):
    # ต้นวันเครื่องอ่านได้เฉพาะมิเตอร์รวม ตอนเช้าได้ชื่อครบ กลางคืนอีกเครื่องรับช่วง
    # ใช้เพิ่ม 1 หน้าก่อนมีข้อมูลบัญชีและ 2 หน้าหลังจากนั้น ห้ามยกหน้าแรกให้บัญชีนี้
    paths = _pair(tmp_path, readers=readers, minutes=(-1500, -960, -890, -800, -300, -1, 0, 300),
                  steps=(0, 0, 1, 1, 2, 3, 3, 3), aggregate_only=(1,))
    start = date(2027, 1, 1)
    end = FEB - timedelta(days=1)
    for path in paths:
        database.set_db_path(path)
        require_comparable_report_sources([0], start, end)
        summary, users = _http(start, end)
        assert summary["totals"]["usage"] == 3
        account, = users
        assert account["usage"] == 2 and account["latest_total"] == 8 and account["needs_review"]
        row, = _desktop_users(end)
        assert row["usage"] == 2 and row["review"]
        output = tmp_path / f"aggregate-{path.stem}.xlsx"
        _export(output, start, end)
        with closing(load_workbook(output, read_only=True, data_only=True)) as wb:
            item, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert item[-2:] == (2, "ข้อมูลไม่ครบ")


@pytest.mark.parametrize("fault", ["gap", "rename", "lower", "missing-index", "wrong-total"])
def test_partial_first_day_cannot_hide_a_second_gap_or_conflict(tmp_path, fault):
    from services.report_source_consistency import ReportSourceAmbiguity

    _, right = _pair(
        tmp_path, readers="AAAAAABB", minutes=(-1500, -960, -890, -800, -300, -1, 0, 300),
        steps=(0, 0, 1, 1, 2, 1 if fault == "lower" else 3, 3, 3),
        names=["Team"] * 4 + ["Other" if fault == "rename" else "Team"] + ["Team"] * 3,
        aggregate_only=(1, 4) if fault == "gap" else (1,),
    )
    database.set_db_path(right)
    with database._open() as conn:
        if fault == "missing-index":
            conn.execute("DELETE FROM shared_report_events")
        if fault == "wrong-total":
            conn.execute("UPDATE daily_raw_counter_records SET delta_value=delta_value+1 WHERE subject_type='account'")
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], date(2027, 1, 1), FEB - timedelta(days=1))
