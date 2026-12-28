"""บัญชีที่เพิ่มหลังยืนยันฐานต้องไม่ทำให้รายงานของเครื่องหรือวันก่อนหน้าใช้ไม่ได้"""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta

import pytest
from openpyxl import load_workbook

import database
import test_group_calendar_peers as peers
from services.report_source_consistency import ReportSourceAmbiguity, require_comparable_report_sources
from services.shared_report_history import load_shared_counter_days

MISSING = "counter_without_reviewed_baseline"
DAY = peers.FEB + timedelta(days=2)
PRIOR = DAY - timedelta(days=1)


def _add_accounts(tmp_path, monkeypatch, *, readers="AABABA", new_name="", fault=None,
                  steps=(0, 1, 1, 4, 4, 4), group=peers.THAI, minutes=(-900, -800, 480, 570, 620, 680)):
    original = peers._reading

    def reading(at, *, total, account, name="Team"):
        added = total >= 104
        current = original(at, total=total, account=account if not added else 8, name=name)
        if not added:
            return current
        sample = current.counters[-1]
        extra = [replace(sample, subject_id="9", subject_name=new_name, count=total - 103),
                 replace(sample, subject_id="10", subject_name="", count=0)]
        if fault == "meter":
            extra.append(replace(current.counters[0], canonical_field="counter.unreviewed.total"))
        elif fault == "field":
            extra.append(replace(sample, canonical_field="counter.account.print.new_field"))
        return replace(current, counters=(*current.counters, *extra))

    monkeypatch.setattr(peers, "_reading", reading)
    return peers._pair(tmp_path, day=DAY, group=group, readers=readers[:len(steps)],
                       minutes=minutes[:len(steps)], steps=steps)


@pytest.mark.parametrize("readers", ["AABABA", "AAAAAA"])
def test_account_growth_keeps_device_and_prior_day_reports_on_both_peers(tmp_path, monkeypatch, readers):
    paths = _add_accounts(tmp_path, monkeypatch, readers=readers)
    for path in paths:
        database.set_db_path(path)
        with closing(sqlite3.connect(path)) as conn:
            rows = load_shared_counter_days(conn, [0], start=PRIOR, end=DAY, report_only=True)
            assert all(MISSING not in r.issues for r in rows if r.subject_id not in {"9", "10"})
            assert {r.subject_id for r in rows if MISSING in r.issues} == {"9", "10"}
            # กฎการยืนยันยอดเรียกเก็บและสถานะรอตรวจในฐานเดิมต้องไม่เปลี่ยน
            ledger_view = load_shared_counter_days(conn, [0], start=PRIOR, end=DAY, kind="device")
            assert ledger_view and all(MISSING in r.issues for r in ledger_view)
        require_comparable_report_sources([0], PRIOR, DAY)
        previous, old_users = peers._http(PRIOR)
        assert previous["totals"]["usage"] == 1
        assert [(u["subject_id"], u["usage"]) for u in old_users] == [("1", 1)]
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == 3
        by_id = {row["subject_id"]: row for row in users}
        assert len(users) == len(by_id) == 3
        assert by_id["1"]["usage"] == 2 and by_id["1"]["usage_available"]
        unknown = by_id["9"]
        assert unknown["latest_total"] == 1 and unknown["needs_review"]
        assert unknown["warnings"] and not unknown["usage_available"] and unknown["interval_usage"] is None
        zero = by_id["10"]
        assert zero["usage_available"] and not zero["needs_review"]
        assert zero["latest_total"] == zero["usage"] == 0
        month, _ = peers._http(PRIOR, DAY)
        assert month["totals"]["usage"] == 4
        model = peers._desktop_users(DAY)
        assert len(model) == 3
        assert [d["latest"] for d in model if d["review"] and d["account_windows"]] == [1]
        assert [d["latest"] for d in model if not d["review"] and not d["usage"]] == [0]
        book = tmp_path / f"new-accounts-{path.stem}.xlsx"
        peers._export(book, DAY, DAY)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            summary_row, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
            assert summary_row[-3] == 3
            accounts = list(wb.worksheets[1].iter_rows(min_row=5, values_only=True))
            assert len(accounts) == 3
            assert [r[-2] for r in accounts if r[0] == "Team"] == [2]
            assert {r[-2] for r in accounts if r[0] != "Team"} == {0, "ยังระบุไม่ได้"}


@pytest.mark.parametrize("steps, expected", [((0, 1, 4), None), ((0, 1, 4, 5, 6), 2)])
def test_new_named_account_starts_from_actual_first_sample_not_zero(tmp_path, monkeypatch, steps, expected):
    for path in _add_accounts(tmp_path, monkeypatch, steps=steps, new_name="New team"):
        database.set_db_path(path)
        require_comparable_report_sources([0], DAY, DAY)
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == steps[-1] - 1
        item, = (u for u in users if u["subject_id"] == "9")
        assert item["needs_review"] and item["latest_total"] == steps[-1] - 3
        assert item["usage_available"] == (expected is not None)
        assert item["usage"] == (expected or 0)


def test_unidentified_account_added_during_the_day_stays_pending_across_local_midnight(tmp_path, monkeypatch):
    # วันกลุ่มเดียวกัน แต่จุดสุดท้ายอยู่ในแคชถัดไปตามนาฬิกาของเครื่องอ่าน
    paths = _add_accounts(tmp_path, monkeypatch, group=UTC, minutes=(-900, -800, 480, 570, 620, 1510))
    for path in paths:
        database.set_db_path(path)
        require_comparable_report_sources([0], DAY, DAY)
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == 3
        new = {u["subject_id"]: u for u in users}
        assert new["9"]["needs_review"] and not new["9"]["usage_available"]
        assert not new["10"]["needs_review"] and new["10"]["usage_available"] and new["10"]["usage"] == 0
        empty, users = peers._http(DAY + timedelta(days=1))
        assert empty["empty"] and not users


@pytest.mark.parametrize("fault", ["meter", "field", "tamper", "delta", "unindexed"])
def test_account_growth_never_approves_unrelated_or_unproven_counters(tmp_path, monkeypatch, fault):
    path, _ = _add_accounts(tmp_path, monkeypatch, fault=fault)
    database.set_db_path(path)
    with closing(sqlite3.connect(path)) as conn, conn:
        if fault == "tamper":
            conn.execute("UPDATE web_observations SET document_json=json_set(document_json, '$.payload.slot', 2)")
        elif fault == "delta":
            conn.execute("UPDATE daily_raw_counter_records SET delta_value=1 WHERE subject_id='9'")
        elif fault == "unindexed":
            conn.execute("DELETE FROM shared_report_events")
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], PRIOR, DAY)


def _roster(tmp_path, monkeypatch, kind, *, change=False, remove=False):
    """จำลองเฉพาะยอดที่เครื่องส่งจริง ไม่ใช้ลำดับแถวเป็นรหัสผู้ใช้"""
    original = peers._reading
    minutes = (-900, -840, 480, 540, 600, 660)
    steps = (0, 0, 1, 1, 1, 2) if change else (0, 0, 0, 0, 1, 1)
    start = datetime.combine(DAY, time.min, peers.THAI)

    def reading(at, *, total, account, name):
        i = minutes.index(int((at - start).total_seconds() // 60))
        sample = original(at, total=total, account=0, name=name)
        counters = list(sample.counters[:-1])
        size = 50 if i >= 2 and not (change and i == 3) and not (remove and i >= 4) else 10
        for n in range(1, size + 1):
            label, value = f"Group {n}", 0
            if n == 11:
                value = int(i in (2, 5)) if change else int(i >= 4)
                if change and i > 3:
                    label = "Replacement"
            elif n == 13:
                label = ""
            elif n == 14:
                label, value = "", 1
            counters.append(replace(sample.counters[-1], canonical_field=f"counter.{kind}.total.total",
                                    subject_type=kind, subject_id=str(n), subject_name=label, count=value))
            if n == 11:
                # เอกสารที่มีเพียงยอดรวมยังยืนยันชนิดกระดาษไม่ได้ ให้ข้อมูลพิมพ์จริงครบชุด
                user = counters[-1]
                for task in ("print", "copy"):
                    for field in ("total", "full_color", "full_color_large", "bw", "bw_large"):
                        count = value if task == "print" and field in ("total", "full_color") else 0
                        counters.append(replace(user, canonical_field=f"counter.{kind}.{task}.{field}", count=count))
        return replace(sample, counters=tuple(counters))

    monkeypatch.setattr(peers, "_reading", reading)
    return peers._pair(tmp_path, day=DAY, group=peers.THAI, readers="AABABA", minutes=minutes, steps=steps)


@pytest.mark.parametrize("kind", ["account", "user"])
def test_ten_to_fifty_zero_and_first_print_survive_replayed_events(tmp_path, monkeypatch, kind):
    for path in _roster(tmp_path, monkeypatch, kind):
        database.set_db_path(path)
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == 1
        ids = {row["subject_id"]: row for row in users}
        assert len(users) == len(ids) == 50
        for n in ("1", "12", "13", "50"):
            assert ids[n]["usage_available"] and not ids[n]["needs_review"], n
            assert ids[n]["usage"] == ids[n]["latest_total"] == 0
        assert ids["11"]["usage_available"] and ids["11"]["usage"] == ids["11"]["latest_total"] == 1
        assert not ids["11"]["needs_review"]
        assert ids["14"]["latest_total"] == 1 and not ids["14"]["usage_available"] and ids["14"]["needs_review"]
        assert sum(row["usage"] for row in users) == 1
        models = {next(iter(r["source_accounts"]))[-1]: r for r in peers._desktop_users(DAY)}
        assert len(models) == 50
        for n in ("11", "12", "13"):
            assert models[n]["usage"] == ids[n]["usage"] and not models[n]["review"]
        assert models["14"]["review"] and models["14"]["account_windows"]
        book = tmp_path / f"roster-{kind}-{path.stem}.xlsx"
        peers._export(book, DAY, DAY)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            rows = list(wb.worksheets[1].iter_rows(min_row=5, values_only=True))
            assert len(rows) == 50
            assert [row[-2:] for row in rows].count((0, "พร้อมใช้")) == 48
            assert [row[-2:] for row in rows].count((1, "พร้อมใช้")) == 1
            assert [row[-2:] for row in rows].count(("ยังระบุไม่ได้", "ข้อมูลไม่ครบ")) == 1


@pytest.mark.parametrize("kind", ["account", "user"])
def test_removed_and_reassigned_id_does_not_join_two_people(tmp_path, monkeypatch, kind):
    for path in _roster(tmp_path, monkeypatch, kind, change=True):
        database.set_db_path(path)
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == 2
        ids = {row["subject_id"]: row for row in users}
        assert len(ids) == len(users) == 50
        assert ids["11"]["needs_review"] and not ids["11"]["usage_available"]
        assert ids["11"]["latest_total"] == 1
        assert ids["1"]["usage_available"] and not ids["1"]["needs_review"]
        assert not ids["12"]["usage_available"] and ids["12"]["needs_review"]
        assert sum(row["usage"] for row in users) == 0
        previous, old = peers._http(PRIOR)
        assert previous["totals"]["usage"] == 0 and len(old) == 10


def test_missing_counter_after_removal_is_not_a_new_zero(tmp_path, monkeypatch):
    for path in _roster(tmp_path, monkeypatch, "account", remove=True):
        database.set_db_path(path)
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == 1
        ids = {row["subject_id"]: row for row in users}
        assert ids["12"]["latest_total"] == 0
        assert ids["12"]["needs_review"] and not ids["12"]["usage_available"]
        assert ids["1"]["usage_available"] and not ids["1"]["needs_review"]
        assert ids["14"]["latest_total"] == 1 and not ids["14"]["usage_available"]
        assert not any(row["usage"] for row in users)
