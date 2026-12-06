"""Old restore evidence is not a newer total: real Reports preview/export.

The paired backups are explicit synthetic derivatives of exact-version source
fixtures, not installed backups. A retained 1000->1003 pair proves only three
pages through its own observation time; only a later 1000->1010 pair can support
ten. Neither preview nor a review draft changes the effective report/database.
"""

from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import shutil
import sqlite3

from openpyxl import load_workbook
import pytest
from PyQt6.QtCore import QDate
from PyQt6.QtWidgets import QFileDialog, QMessageBox

import database
from i18n import set_language
from test_historical_upgrade_baselines import baseline
from test_history_draft_export_ui import destination, ready
from test_history_preview import append_wrong_ledger, db, refresh_variant
from test_history_preview_ui import reports_dialog, preview, wait_until, capture_fixture_ui
from test_import_preview import fingerprint


VERSIONS = ("5.2.4", "5.2.12", "5.2.16", "5.2.17")
DAY = "2026-08-31"
FIELD = "counter.total.total"


def retained_variant(root, amount, hour, *, old_amount=None):
    """Alter only the selected device's observed total, with declared provenance.

    No billing/cost assertion is made from this synthetic total-only variation.
    The other device/account streams stay present to detect accidental joins.
    """
    end = f"{DAY}T{hour:02d}:00:00+07:00"
    with closing(sqlite3.connect(db(root))) as conn, conn:
        conn.execute(
            "UPDATE daily_raw_counter_records SET closing_value=opening_value+?, "
            "delta_value=?, last_success=? WHERE device_slot=0 AND record_date=? "
            "AND canonical_field=? AND subject_type='' AND subject_id=''",
            (amount, amount, end, DAY, FIELD),
        )
        row_id, value = conn.execute(
            "SELECT id,closing_json FROM daily_meter_records WHERE device_slot=0 AND record_date=?", (DAY,)
        ).fetchone()
        value = json.loads(value)
        value[FIELD] = 1000 + amount
        conn.execute("UPDATE daily_meter_records SET closing_json=?,last_success=? WHERE id=?",
                     (json.dumps(value), end, row_id))
    append_wrong_ledger(root, amount if old_amount is None else old_amount)
    refresh_variant(root)


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("language", ("th", "en"))
def test_same_device_old_three_new_ten_and_unavailable_backups_remain_distinct_in_ui_excel(
    tmp_path, monkeypatch, version, language
):
    newer, older, recovered, unavailable = [tmp_path / name for name in
                                          ("newer", "older", "stale-report-later-proof", "no-original-pair")]
    baseline.generate(newer, version)
    shutil.copytree(newer, older)
    shutil.copytree(newer, recovered)
    shutil.copytree(newer, unavailable)
    retained_variant(newer, 10, 10)
    retained_variant(older, 3, 9)
    # An old report value can be checked against later ORIGINAL counter evidence
    # only when that evidence actually survives in the same checked copy.
    retained_variant(recovered, 10, 10, old_amount=3)
    retained_variant(unavailable, 3, 9)
    with closing(sqlite3.connect(db(unavailable))) as conn, conn:
        for table in ("daily_raw_counter_records", "daily_meter_records"):
            conn.execute(f"DELETE FROM {table} WHERE device_slot=0 AND record_date=?", (DAY,))
        conn.execute("UPDATE devices SET last_total=999999 WHERE slot=0")
    refresh_variant(unavailable)
    sources = {root: fingerprint(root) for root in (newer, older, recovered, unavailable)}
    active = Path(database.get_db_path())
    active_before = active.read_bytes()
    set_language(language)
    outcomes = []
    for root, old, new, status, sheet in (
        (older, 3, 3, "matched", "Matched"),
        (newer, 10, 10, "matched", "Matched"),
        (recovered, 3, 10, "recomputable", "Changes"),
        (unavailable, 3, None, "insufficient", "Excluded"),
    ):
        with reports_dialog() as (page, dialog):
            ready(dialog, root, monkeypatch)
            dialog.end_date.setDate(QDate(2026, 8, 31))
            preview(dialog)
            view = dialog.view
            assert len(view.rows) == 1
            row, = view.rows
            assert (row.old_value, row.new_value, row.status) == (old, new, status)
            assert [dialog.table.item(0, c).text() for c in (0, 2, 3)] == [
                "31/08/2026", str(old), "—" if new is None else str(new)
            ]
            assert dialog.table.item(0, 4).text() == {
                "matched": ("ตรงแล้ว", "Matched"),
                "recomputable": ("คำนวณใหม่ได้", "Recomputable"),
                "insufficient": ("ข้อมูลไม่พอ", "Insufficient evidence"),
            }[status][language == "en"]
            evidence = json.loads(row.evidence_text)
            assert evidence["serial"] == "FIXTURE-0" and evidence["subject_type"] == ""
            scope = dialog.accounts.currentData()
            assert (scope.slot, scope.serial, scope.kind, scope.subject_id) == (0, "FIXTURE-0", "device", "")
            if new is not None:
                assert (evidence["opening"], evidence["closing"]) == (1000, 1000 + new)
                assert evidence["observed_end"] == f"{DAY}T{9 if root == older else 10:02d}:00:00+07:00"
            else:
                assert "no_verified_endpoint_pair" in row.reasons
                assert evidence["opening"] is None and evidence["closing"] is None
            # Opening/exporting a second time is a new document, never an
            # additive import or a second +7 posting to the effective ledger.
            drafts = []
            for iteration in range(2 if root == recovered else 1):
                if iteration:
                    preview(dialog)
                    assert dialog.view == view
                out = destination(dialog, tmp_path, monkeypatch,
                                  f"{tmp_path.name}-{root.name}-{iteration}")
                dialog.export_button.click()
                wait_until(lambda: dialog.future is None)
                assert dialog._status_key == "exported", dialog.status.text()
                doc = json.loads((out / "draft.json").read_text())
                assert len(doc["items"]) == 1
                item, = doc["items"]
                assert (item["old_value"], item["new_value"]) == (old, new)
                assert item["basis"] == "retained_observed_interval_only"
                assert doc["full_period_total"] is None and doc["grand_total"] is None
                assert not doc["apply_allowed"] and not doc["monetary_recalculation"]
                with closing(load_workbook(out / "draft.xlsx", data_only=True)) as book:
                    assert [book[sheet].cell(5, c).value for c in (8, 9)] == [old, new]
                    assert book[sheet].cell(5, 3).value == "FIXTURE-0"
                    assert "observed intervals" in book[sheet].cell(1, 1).value
                drafts.append(doc)
            if root == recovered:
                assert drafts[0] == drafts[1]
                assert drafts[0]["groups"][0]["candidate_delta_total"] == 7
            outcomes.append((old, new, status))
            capture_fixture_ui(page, dialog, f"old-backup-{version}-{language}-{root.name}")
    assert outcomes == [(3, 3, "matched"), (10, 10, "matched"),
                        (3, 10, "recomputable"), (3, None, "insufficient")]
    assert Path(database.get_db_path()) == active and active.read_bytes() == active_before
    assert all(fingerprint(root) == before for root, before in sources.items())


def test_explicit_settings_restore_selects_old_three_separately_and_keeps_confirmed_ten_file(
    tmp_path, monkeypatch
):
    """Document manual selection, not proof of latest-total recovery/cutover.

    The explicit Settings action chooses backup contents at next startup. It
    does NOT merge the effective newer file into the selected older snapshot.
    Losing every later source still cannot be solved by this operation.
    """
    from runtime_config import load_runtime_settings
    from services.daily_cache import DailyCacheStore
    from services.device_config import DeviceConfig, DeviceConfigRepository
    from services.monthly_history import load_usage_history
    from services.pricing import PriceList, PricingRepository
    from services.raw_counter_history import RawCounterHistoryStore
    from services.reconciliation import reconcile_web_counters
    from ui.settings.legacy import PageSettings

    # This older contract models the operator's explicit independent/snapshot
    # choice. The coverage-dialog tests separately exercise Keep as default.
    monkeypatch.setattr(PageSettings, "_confirm_database_restore", lambda *a: "use")

    DeviceConfigRepository().replace_all([DeviceConfig(0, "Fixture", "fixture-0.invalid", serial="FIXTURE-0")])
    database.set_cfg("waste_paper_pct", "0")
    PricingRepository().set_prices(0, date(2026, 8, 1), PriceList(a3_color=8, a3_bw=2, a4_color=4, a4_bw=1))
    daily, raw = DailyCacheStore(), RawCounterHistoryStore()
    day = date.fromisoformat(DAY)

    def commit(amount, hour, observed_day=day):
        at = datetime(observed_day.year, observed_day.month, observed_day.day, hour, tzinfo=baseline.THAI)
        reading = baseline.meter_reading(0, 1000 + amount, 50 + amount, at)
        proof = reconcile_web_counters({c.canonical_field: c.count for c in reading.counters
                                        if c.subject_type is None})
        assert proof.billing_safe
        daily.update_reading(0, reading, at=at, reconciliation=proof)
        raw.update_reading(0, reading, at=at)

    def reported(path):
        with database.report_read_database(path):
            return sum(row.total for row in load_usage_history(
                [0], granularity="daily", period_start=day, period_end=date(2026, 9, 1)))

    active = Path(database.get_db_path())
    old, new, selected, selected_new = (tmp_path / name for name in (
        "old-three.db", "new-ten.db", "selected-old-copy.db", "selected-new-copy.db"))
    config = tmp_path / "next.toml"
    monkeypatch.setenv("KOMI_V53_RUNTIME_CONFIG", str(config))
    targets = iter((old, new, selected, selected_new))
    sources = iter((old, new))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(next(targets)), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(next(sources)), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: pytest.fail(str(a[1:])))
    page = PageSettings()
    try:
        commit(0, 8)
        commit(3, 9)
        assert daily.finalize(0, day) is not None
        assert reported(active) == 3
        page._btn_backup_db.click()
        assert reported(old) == 3
        next_day = date(2026, 9, 1)
        commit(3, 8, next_day)
        commit(10, 9, next_day)
        assert daily.finalize(0, next_day) is not None
        assert reported(active) == 10
        page._btn_backup_db.click()
        assert reported(new) == 10
        before = {p: p.read_bytes() for p in (active, old, new)}
        page._btn_restore_db.click()
        assert Path(database.get_db_path()) == active and reported(active) == 10
        assert all(p.read_bytes() == data for p, data in before.items())
        assert load_runtime_settings({}, config_path=config).db_path == selected
        assert reported(selected) == 3
        assert reported(new) == 10
        assert not page._next_start_database_path() == active
        # Providing the actual newer backup recovers ten without joining or
        # inventing the absent second day's seven pages in the older backup.
        page._btn_restore_db.click()
        assert load_runtime_settings({}, config_path=config).db_path == selected_new
        assert reported(selected_new) == 10 and reported(active) == 10
        assert all(p.read_bytes() == data for p, data in before.items())
    finally:
        page.close()
