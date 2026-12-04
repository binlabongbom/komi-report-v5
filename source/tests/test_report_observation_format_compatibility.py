"""Reopen repeated exports from old/new timestamp fixtures without changing data."""
from datetime import datetime, timedelta
import json
from threading import Event

import pytest
from openpyxl import load_workbook

import database
from services.pricing import PriceList, PricingRepository
from services.report_export_job import export_report_selection
from test_counter_evidence_consistency import START, meter, parsed_total
from test_meter_pipeline_audit import OPENING, CLOSING


@pytest.mark.parametrize("legacy_seconds", [True, False])
def test_selected_export_reopens_old_and_precise_history_and_keeps_ledger(tmp_path, meter, legacy_seconds):
    database.set_waste_paper_pct(0)
    PricingRepository().set_prices(0, START.date(), PriceList(a3_color=8, a3_bw=2, a4_color=4, a4_bw=1))
    meter.manual(parsed_total(OPENING, START), START)
    last = START + timedelta(hours=1)
    meter.manual(parsed_total(CLOSING, last), last)
    if legacy_seconds:
        # Build disposable old-format bytes before finalization. No approved
        # source/ledger is altered and no installed legacy release is implied.
        for store in (meter.cache, meter.subjects):
            path = store.path(0, START.date())
            state = json.loads(path.read_text())
            for item in (state, *state.get("subjects", {}).values()):
                for key in ("first_success", "last_success", "last_checked"):
                    if item.get(key):
                        item[key] = datetime.fromisoformat(item[key]).isoformat(timespec="seconds")
            for anchor in state.get("counter_anchors", {}).get("values", {}).values():
                anchor["observed_at"] = datetime.fromisoformat(anchor["observed_at"]).isoformat(timespec="seconds")
            path.write_text(json.dumps(state), encoding="utf-8")
        with database._open() as conn:
            conn.execute("UPDATE daily_raw_counter_records SET first_success=?,last_success=?",
                         (START.isoformat(timespec="seconds"), last.isoformat(timespec="seconds")))
    meter.cache.finalize(0, START.date())
    meter.subjects.finalize(0, START.date())
    with database._open(commit=False) as conn:
        before = conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall()
        frozen = conn.execute("SELECT * FROM daily_meter_records ORDER BY id").fetchall()
    assert before
    target = tmp_path / "existing-report.xlsx"
    for _ in range(2):
        result = export_report_selection(target, START.date(), START.date(),
            database_path=database.get_db_path(), devices=tuple(meter.collector.repository.list()),
            sections=("printers", "users", "daily", "legacy_users"), language="en",
            cancelled=Event(), progress=lambda *args: None)
        book = load_workbook(result, data_only=True)
        try:
            printer, = book["Printer usage"].iter_rows(min_row=5, values_only=True)
            daily, = book["Daily usage"].iter_rows(min_row=5, values_only=True)
            user, = book["Users"].iter_rows(min_row=5, values_only=True)
            # Independent meter pairs: Print20 + Copy10 =30; Scan9 separate.
            # Paper category quantities4/4/8/14 at8/2/4/1 THB sum to86.
            assert printer[-6:-1] == (9, 20, 10, 30, 86)
            assert daily[0].date() == START.date() and daily[-2:] == (30, 86)
            assert user[1:3] == ("track", "007") and user[-2] == 30
            # This subject has no prior-day opening: existing policy leaves
            # its charge under review, even though printer cost is known.
            assert user[27] is None and user[-1] == "Review"
            assert book["Users"].cell(5, 3).data_type == "s"
            assert book["Legacy users"].max_row == 5
        finally:
            book.close()
        with database._open(commit=False) as conn:
            assert conn.execute("SELECT * FROM billing_ledger ORDER BY id").fetchall() == before
            assert conn.execute("SELECT * FROM daily_meter_records ORDER BY id").fetchall() == frozen
