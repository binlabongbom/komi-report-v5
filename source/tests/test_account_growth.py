"""บัญชีที่เพิ่มหลังยืนยันฐานต้องไม่ทำให้รายงานของเครื่องหรือวันก่อนหน้าใช้ไม่ได้"""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, timedelta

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
        for subject, latest in (("9", 1), ("10", 0)):
            item = by_id[subject]
            assert item["latest_total"] == latest and item["needs_review"]
            assert item["warnings"] and not item["usage_available"] and item["interval_usage"] is None
        month, _ = peers._http(PRIOR, DAY)
        assert month["totals"]["usage"] == 4
        model = peers._desktop_users(DAY)
        assert len(model) == 3
        assert sorted(d["latest"] for d in model if d["review"] and d["account_windows"]) == [0, 1]
        book = tmp_path / f"new-accounts-{path.stem}.xlsx"
        peers._export(book, DAY, DAY)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            summary_row, = wb.worksheets[0].iter_rows(min_row=5, values_only=True)
            assert summary_row[-3] == 3
            accounts = list(wb.worksheets[1].iter_rows(min_row=5, values_only=True))
            assert len(accounts) == 3
            assert [r[-2] for r in accounts if r[0] == "Team"] == [2]
            assert all(r[-2] == "รอตรวจ" for r in accounts if r[0] != "Team")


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
        new = [u for u in users if u["subject_id"] in ("9", "10")]
        assert len(new) == 2 and all(u["needs_review"] and not u["usage_available"] for u in new)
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
