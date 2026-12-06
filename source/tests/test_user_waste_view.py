"""The report-wide gross/net choice must agree with Excel without repricing."""
import json
from datetime import date
from threading import Event

import pytest
from openpyxl import load_workbook
from PyQt6.QtWidgets import QApplication

import database
from i18n import set_language
from services.billing_ledger import post_daily_record
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.pricing import PriceList, PricingRepository
from services.report_export_job import export_report_selection
from services.report_excel_export import OPERATION_DEVICE_SUBHEADERS
from services.report_snapshot import load_report_snapshot
from ui.cloud_reports import CloudReportsWidget

DAY = date(2026, 7, 16)


def _mixed_prices(*, missing):
    devices = tuple(DeviceConfig(slot, f'Synthetic {slot}', f'192.0.2.{10+slot}',
                                serial=f'SYNTH-MONEY-{slot}') for slot in range(2))
    repository = DeviceConfigRepository()
    repository.replace_all(devices)
    database.set_cfg('billing_day', '31')
    # Retain the existing default of 2%, rather than configure another policy.
    with database._open() as conn:
        conn.execute("DELETE FROM settings WHERE key='waste_paper_pct'")
    assert database.get_waste_paper_pct() == 2
    for device, rates in zip(devices, ((1.23, 2.55), (2.34, 3.45))):
        PricingRepository().set_prices(device.slot, DAY, PriceList(a4_bw=rates[0], a4_color=rates[1]))
        identity = dict(serial=device.serial, name=device.name)
        with database._open() as conn:
            record = conn.execute('''INSERT INTO daily_meter_records(device_slot,record_date,
                opening_json,closing_json,delta_json,category_json,source_json,first_success,last_success,
                sample_count,error_count,incomplete,created_at) VALUES(?,?,'{}','{}',?,?,?, ?,?,2,0,0,?) RETURNING id''',
                (device.slot, DAY.isoformat(), json.dumps({'bw': 101, 'color': 25}),
                 json.dumps({'bw': 'a4_bw', 'color': 'a4_color'}),
                 json.dumps({'device_identity': identity, 'reconciliation': {'billing_safe': True}}),
                 f'{DAY}T08:00:00+07:00', f'{DAY}T18:00:00+07:00', f'{DAY}T18:00:00+07:00')).fetchone()[0]
            conn.execute('''INSERT INTO daily_subject_records(device_slot,record_date,subject_type,
                subject_id,subject_name,opening_total,closing_total,delta_total,sample_count,source_json,created_at)
                VALUES(?,?,'user','007','Synthetic User',1000,1126,126,2,?,?)''',
                (device.slot, DAY.isoformat(), json.dumps({'device_identity': identity}), DAY.isoformat()))
            for kind in ('', 'user'):
                for color, pages in (('bw', 101), ('full_color', 25)):
                    if missing and device.slot == 1 and not kind and color == 'bw':
                        continue  # No historical device denominator for this account category.
                    conn.execute('''INSERT INTO daily_raw_counter_records(device_slot,record_date,
                        canonical_field,label,subject_type,subject_id,subject_name,opening_value,
                        closing_value,delta_value,device_serial_snapshot,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,0,?,?,?,?,?)''',
                        (device.slot, DAY.isoformat(), f'counter.print.{color}.a4', f'Print {color} A4',
                         kind, '007' if kind else '', 'Synthetic User' if kind else '', pages, pages,
                         device.serial, DAY.isoformat(), DAY.isoformat()))
        post_daily_record(record)
    return devices, repository


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('missing', [False, True])
def test_users_waste_toggle_matches_excel_for_mixed_rates_and_missing_evidence(tmp_path, monkeypatch, language, missing):
    app = QApplication.instance() or QApplication([])
    set_language(language)
    devices, repository = _mixed_prices(missing=missing)
    snapshot = load_report_snapshot(1, (str(DAY), str(DAY)), cache=None, subject_cache=None,
        repository=repository, cancelled=Event(), database_path=database.get_db_path())
    with database._open(commit=False) as conn:
        before = conn.execute('SELECT * FROM billing_ledger ORDER BY id').fetchall()
        # 101*.98=98.98 ->99 BW pages; 25*.98=24.5 ->25 color pages per device/day.
        assert conn.execute('SELECT gross_cents,net_cents FROM billing_ledger ORDER BY id').fetchall() == [
            (18798, 18552), (32259, 31791)]
    widget = CloudReportsWidget(staged=True)
    widget.tabs.setCurrentIndex(3)  # The shared toggle is created on opening Usage.
    widget.tabs.setCurrentIndex(1)
    try:
        widget.set_data(**snapshot.data, tab_index=1)
        assert widget.usage_waste_checkbox.isChecked()
        help_text = widget.usage_waste_checkbox.toolTip()
        assert 'Billing Ledger' not in help_text
        assert ('จำนวนหน้าไม่เปลี่ยน' if language == 'th' else 'Page counts do not change') in help_text
        for net, amount in ((True, 503.43), (False, 510.57), (True, 503.43)):
            with monkeypatch.context() as guard:
                guard.setattr('services.report_excel_export.build_daily_category_costs',
                              lambda *a, **kw: pytest.fail('Checkbox repriced on GUI thread'))
                widget.usage_waste_checkbox.setChecked(net)
                app.processEvents()
            assert widget.users_table.item(0, 12).text() == '252'
            assert widget.users_table.item(0, 13).text() == ('—' if missing else f'{amount:,.2f}')
            # Matched device 0 stays known even if device 1 lacks a denominator.
            assert widget._user_rows[0]['by_slot'][0]['cost'] == (185.52 if net else 187.98)
            target = tmp_path / f'{language}-{net}.xlsx'
            export_report_selection(target, DAY, DAY, database_path=database.get_db_path(),
                devices=devices, sections=('users',), language=language,
                include_waste_adjustment=net, cancelled=Event(), progress=lambda *_: None)
            book = load_workbook(target, data_only=True)
            try:
                users = book['Users' if language == 'en' else 'มุมมองผู้ใช้']
                assert users.cell(5, users.max_column-1).value == 252
                device_costs = [users.cell(5, 3+(slot+1)*len(OPERATION_DEVICE_SUBHEADERS)).value
                                for slot in range(2)]
                assert device_costs[0] == (185.52 if net else 187.98)
                assert device_costs[1] == (None if missing else (317.91 if net else 322.59))
                assert (None if None in device_costs else round(sum(device_costs),2)) == (None if missing else amount)
            finally:
                book.close()
        # A cached/older prepared payload may lack gross proof. Keep its
        # observed users and pages visible, without reusing net as gross.
        legacy = dict(snapshot.data, subjects=(), category_costs_gross=(),
                      prepared_models={key: value for key, value in snapshot.data['prepared_models'].items()
                                       if key != 'users_gross'})
        widget.set_data(**legacy, tab_index=1)
        widget.usage_waste_checkbox.setChecked(False)
        app.processEvents()
        assert widget.users_table.item(0, 12).text() == '252'
        assert widget.users_table.item(0, 13).text() == '—'
        with database._open(commit=False) as conn:
            assert conn.execute('SELECT * FROM billing_ledger ORDER BY id').fetchall() == before
    finally:
        widget.close()
        app.processEvents()
