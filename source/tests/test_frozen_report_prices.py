import json
from datetime import date

import pytest

from database import _open, init_db, set_db_path, set_cfg
from services.billing_ledger import post_daily_record, replace_entry, reverse_entry
from services.billing_repricing import BillingRepricingService
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.pricing import PriceList, PricingRepository
from services.report_excel_export import build_daily_category_costs


@pytest.fixture
def posted(tmp_path):
    set_db_path(tmp_path / 'synthetic.db')
    init_db()
    DeviceConfigRepository().replace_all([DeviceConfig(0, 'Synthetic', '192.0.2.10', serial='SYNTHETIC')])
    set_cfg('waste_paper_pct', '0')
    prices = PricingRepository()
    prices.set_prices(0, date(2026, 7, 1), PriceList(a4_bw=1, a4_color=2))
    with _open() as conn:
        record = conn.execute('''INSERT INTO daily_meter_records(device_slot,record_date,
            opening_json,closing_json,delta_json,category_json,source_json,first_success,last_success,
            sample_count,error_count,incomplete,created_at) VALUES(0,'2026-07-16','{}','{}',?,?,?,
            '2026-07-16T08:00:00','2026-07-16T09:00:00',2,0,0,'2026-07-16T09:00:00') RETURNING id''',
            (json.dumps({'a4_bw': 100, 'a4_color': 100}), json.dumps({'a4_bw': 'a4_bw', 'a4_color': 'a4_color'}),
             json.dumps({'reconciliation': {'billing_safe': True}}))).fetchone()[0]
    return post_daily_record(record), prices


def costs():
    records = tuple(load_usage_history([0], granularity='daily', today=date(2026, 7, 17)))
    return build_daily_category_costs(records)


def test_historical_price_edit_cannot_shift_frozen_report_allocation(posted):
    _entry, prices = posted
    before = costs()
    assert (before[0].a4_bw, before[0].a4_color, before[0].total) == (100, 200, 300)
    prices.set_prices(0, date(2026, 7, 1), PriceList(a4_bw=1, a4_color=3))
    assert costs() == before


def test_reviewed_reprice_uses_replacement_snapshot(posted):
    entry, prices = posted
    prices.set_prices(0, date(2026, 7, 1), PriceList(a4_bw=1, a4_color=3))
    service = BillingRepricingService()
    preview = service.preview(entry)
    service.confirm(entry, expected_revision=preview['revision'], actor='synthetic', reason='synthetic review')
    result = costs()[0]
    assert (result.a4_bw, result.a4_color, result.total) == (100, 300, 400)
    prices.set_prices(0, date(2026, 7, 1), PriceList(a4_bw=9, a4_color=9))
    assert costs()[0] == result


def test_manual_amount_remains_unallocated_instead_of_inventing_price(posted):
    entry, _prices = posted
    replace_entry(entry, gross_cents=1000, net_cents=1000, reason='synthetic manual amount')
    result = costs()[0]
    assert result.unallocated == 10
    assert result.a4_bw == result.a4_color == 0


def test_reversal_does_not_resurrect_old_category_amount(posted):
    entry, _prices = posted
    reverse_entry(entry, reason='synthetic reversal')
    assert all(result.total == 0 for result in costs())


def test_quantity_rounded_categories_are_not_redistributed_using_gross_weights(posted):
    entry, _prices = posted
    from services.billing_repricing import BillingRepricingService
    set_cfg('waste_paper_pct', '99.5')
    service = BillingRepricingService()
    preview = service.preview(entry, apply_current_discount=True)
    service.confirm(entry, expected_revision=preview['revision'], actor='synthetic', reason='rounding test', apply_current_discount=True)
    result = costs()[0]
    # Each 100-page category becomes 1 billable page (.5 rounds up).
    assert (result.a4_bw, result.a4_color, result.total) == (1, 2, 3)


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('mode', ['manual', 'mixed', 'priced', 'zero_rate'])
def test_report_export_does_not_promote_unallocated_category_costs(tmp_path, language, mode):
    """Manual totals remain known; their unknown B&W/color split is not zero."""
    from threading import Event

    from openpyxl import load_workbook
    from PyQt6.QtWidgets import QApplication

    import database
    from i18n import set_language
    from services.report_export_job import export_report_selection
    from services.report_snapshot import load_report_snapshot
    from ui.cloud_reports import CloudReportsWidget

    set_language(language)
    app = QApplication.instance() or QApplication([])
    repository = DeviceConfigRepository()
    device = DeviceConfig(0, 'Synthetic categories', '192.0.2.10', serial='SYNTH-CATEGORIES')
    repository.replace_all([device])
    day = date(2026, 7, 16)
    # Explicit zero is a real historical rate; it is not missing evidence.
    PricingRepository().set_prices(0, day, PriceList(a4_bw=1.23, a4_color=0 if mode == 'zero_rate' else 2.55))
    assert database.get_waste_paper_pct() == 2
    days = (day, date(2026, 7, 17)) if mode == 'mixed' else (day,)
    delta = {'counter.print.bw.a4': 10, 'counter.print.full_color.a4': 5,
             'counter.print.bw.a3': 0, 'counter.print.full_color.a3': 0,
             'counter.total.total': 15}
    categories = {key: ('a4_bw' if key.endswith('bw.a4') else
                        'a4_color' if key.endswith('color.a4') else 'no_charge') for key in delta}
    for index, observed in enumerate(days):
        with _open() as conn:
            record = conn.execute('''INSERT INTO daily_meter_records(device_slot,record_date,
                opening_json,closing_json,delta_json,category_json,source_json,first_success,last_success,
                sample_count,error_count,incomplete,created_at) VALUES(0,?,'{}','{}',?,?,?,?,?,2,0,0,?) RETURNING id''',
                (observed.isoformat(), json.dumps(delta), json.dumps(categories),
                 json.dumps({'device_identity': {'serial': device.serial, 'name': device.name},
                             'reconciliation': {'billing_safe': True}}),
                 f'{observed}T08:00:00+07:00', f'{observed}T09:00:00+07:00',
                 f'{observed}T09:00:00+07:00')).fetchone()[0]
        entry = post_daily_record(record)
        if mode == 'manual' or mode == 'mixed' and index == 1:
            replace_entry(entry, gross_cents=1000, net_cents=1000, reason='Synthetic reviewed total only')
    # Independent arithmetic: 10*1.23 + 5*2.55 = 25.05; manually reviewed day = 10.
    expected = {'manual': 10, 'mixed': 35.05, 'priced': 25.05, 'zero_rate': 12.30}[mode]
    with _open(commit=False) as conn:
        before = conn.execute('SELECT * FROM billing_ledger ORDER BY id').fetchall()
        source_before = conn.execute('SELECT * FROM daily_meter_records ORDER BY id').fetchall()
    snapshot = load_report_snapshot(0, (str(days[0]), str(days[-1])), cache=None, subject_cache=None,
        repository=repository, cancelled=Event(), database_path=database.get_db_path())
    widget = CloudReportsWidget()
    try:
        widget.set_data(**snapshot.data)
        assert widget.overview_kpis['total_cost']._full_value == f'฿{expected:,.2f}'
        for attempt in range(2):
            path = tmp_path / f'{language}-{mode}-{attempt}.xlsx'
            export_report_selection(path, days[0], days[-1], database_path=database.get_db_path(),
                devices=(device,), sections=('printers', 'daily'), language=language,
                cancelled=Event(), progress=lambda *_: None)
            book = load_workbook(path, data_only=True)
            try:
                printer = book['Printer usage' if language == 'en' else 'การใช้งานรายเครื่อง']
                daily = book['Daily usage' if language == 'en' else 'มุมมองรายวัน']
                assert printer.cell(5, printer.max_column - 1).value == expected
                # Both categories have observed positive usage. With any
                # unallocated day neither full-period category cost is proven.
                unknown = mode in {'manual', 'mixed'}
                assert printer['C5'].value == (None if unknown else (0 if mode == 'zero_rate' else 12.75))
                assert printer['E5'].value == (None if unknown else 12.30)
                # A measured zero-page bucket still has a genuine zero cost.
                assert printer['G5'].value == printer['I5'].value == 0
                manual_row = 6 if mode == 'mixed' else 5
                if unknown:
                    assert daily.cell(manual_row, 3).value is None
                    assert daily.cell(manual_row, 5).value is None
                    assert daily.cell(manual_row, daily.max_column).value == 10
                if mode == 'mixed':
                    assert daily['C5'].value == 12.75 and daily['E5'].value == 12.30
                if mode == 'zero_rate':
                    assert daily['C5'].value == 0
            finally:
                book.close()
        with _open(commit=False) as conn:
            assert conn.execute('SELECT * FROM billing_ledger ORDER BY id').fetchall() == before
            assert conn.execute('SELECT * FROM daily_meter_records ORDER BY id').fetchall() == source_before
    finally:
        widget.close()
        app.processEvents()
