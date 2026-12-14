from dataclasses import replace
from datetime import date
from io import BytesIO

from openpyxl import Workbook, load_workbook
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel

from i18n import tr
from services.device_config import DeviceConfig
from services.monthly_history import MonthlyUsage
from services.report_account_print import build_print_column
from services.report_excel_export import _write_user_sheet
from services.subject_history import SubjectPeriodUsage
from ui.cloud_reports import CloudReportsWidget


def test_cumulative_report_only_pairs_unambiguous_names_for_this_serial():
    device = DeviceConfig(2, "C450i", "192.0.2.55", model="C450i", serial="DEMO")
    names = {"A": 3, "B": 4, "Public": 0}
    sources = [{"key":"a", "name": "A", "source_accounts": {(2, "serial:DEMO", "account", "007")}},
               {"key":"b", "name": "B", "source_accounts": {(2, "serial:OLD", "account", "42")}}]
    column = build_print_column(device, ("2026-12-09", names, {"007": 3, "42": 4}), sources)
    assert column.by_key == {"a": 3}
    assert column.unmatched == [(None, "42", 4), ("B", None, 4), ("Public", None, 0)]


def test_users_report_displays_local_ids_and_preserves_them_in_excel():
    app = QApplication.instance() or QApplication([])
    day = date.today()
    user = SubjectPeriodUsage(0, day, day, "user", "007", "Sample User", 100, 4,
                              0, 0, 0, 1, day.isoformat(), (), device_identity="serial:DEMO-A")
    subjects = (
        user, replace(user, device_slot=1, device_identity="serial:DEMO-B", subject_id="42"),
        replace(user, subject_name="Name only", subject_id="name:name only"),
        replace(user, subject_name="Accounts", subject_type="account", subject_id="0"),
    )
    report = CloudReportsWidget()
    report.set_data(records=(), daily_records=(), subjects=subjects, devices=(),
                    period=(day.isoformat(), day.isoformat()), last_sync_at=None)
    report.tabs.setCurrentIndex(1)
    for button in (report.user_overview_button, report.user_printers_button):
        button.click()
        app.processEvents()
        table = report.users_table
        assert table.groupedHeaderItem(0, 1).text() == "User ID / Account ID"
        assert table.groupedHeaderSpan(0, 1) == (table._group_right.rowCount(), 1)
        assert {table.item(i, 0).text(): table.item(i, 1).text() for i in range(table.rowCount())} == {
            "Sample User": "007 / 42", "Name only": "—", "Accounts": "0",
        }
        for identity in tuple(table.printer_columns):
            table.toggle_buttons[identity].click()
            app.processEvents()
        cost_columns = {start + count - 1 for start, count in table.printer_columns.values()}
        for column in range(table.columnCount()):
            expected = (Qt.AlignmentFlag.AlignLeft if column == 0 else Qt.AlignmentFlag.AlignRight
                        if column in cost_columns else Qt.AlignmentFlag.AlignHCenter)
            assert table.item(0, column).textAlignment() == expected | Qt.AlignmentFlag.AlignVCenter
    report.close()

    book = Workbook()
    _write_user_sheet(book.active, subjects, (), day.isoformat(), (), (), cost_note="")
    output = BytesIO()
    book.save(output)
    book.close()
    output.seek(0)
    saved = load_workbook(output)
    sheet = saved.active
    assert sheet["C3"].value == "User ID / Account ID"
    ids = {row[0].value: tuple(cell.value for cell in row[2:4]) for row in sheet.iter_rows(min_row=5)}
    assert ids == {"Accounts": ("0", None), "Name only": (None, None), "Sample User": ("007", "42")}
    saved.close()


def test_cumulative_column_preserves_period_groups_values_and_selection(monkeypatch):
    app = QApplication.instance() or QApplication([])
    day = date.today()
    device = DeviceConfig(0, "C368", "192.0.2.55", model="C368", serial="DEMO")
    missing_device = DeviceConfig(1, "C458", "192.0.2.56", model="C458", serial="OTHER")
    user = SubjectPeriodUsage(0, day, day, "account", "007", "A", 88, 3, 0, 0, 0, 1,
                              day.isoformat(), (), device_identity="serial:DEMO")
    reading = None
    monkeypatch.setattr("services.report_account_print.latest_print_report",
                        lambda _path, printer, **_kwargs: reading if printer.slot == device.slot else None)
    report = CloudReportsWidget()
    report.set_data(records=(), daily_records=(), subjects=(user,), devices=(device, missing_device),
                    period=(day.isoformat(), day.isoformat()), last_sync_at=None)
    report.tabs.setCurrentIndex(1)
    table = report.users_table
    for button in (report.user_overview_button, report.user_printers_button):
        reading = None
        button.click()
        app.processEvents()
        cells = [table.item(0, i).text() for i in range(table.columnCount())]
        headings = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
        groups = dict(table.printer_columns)
        reading = (day.isoformat(), {"A": 88, "Public": 0}, {"007": 88})
        report._render_users_table()
        assert report.users_table is table and not table.isHidden() and button.isChecked()
        overview = button is report.user_overview_button
        assert table.rowCount() == (1 if overview else 2)
        assert table.printer_columns == {k: (offset+1, n) for k,(offset,n) in groups.items()}
        assert [table.item(0, i).text() for i in range(table.columnCount())] == [*cells[:2], "88", *cells[2:]]
        assert table.item(0, 2).textAlignment() == Qt.AlignmentFlag.AlignCenter
        expected_header = "Total" if overview else f"C368\n{tr('Print สะสม', 'Cumulative Print')}"
        assert table.horizontalHeaderItem(2).text() == expected_header
        if overview:
            start, _count = table.printer_columns["all"]
            heading = table._group_right.cellWidget(0, start - 1).findChild(QLabel)
            assert heading.alignment() == Qt.AlignmentFlag.AlignCenter
        assert [table.horizontalHeaderItem(i).text() for i in range(table.columnCount()) if i != 2] == headings
        if not overview:
            assert table.item(1, 0).text() == "Public" and table.item(1, 2).text() == "0"
            assert all(table.item(1, i).text() == "—" for i in range(3, table.columnCount()))
        assert report.users_evidence_note.text().splitlines()[-1].endswith(" · C458")
    report.close()


def test_users_overview_rolls_up_only_matched_cumulative_print(monkeypatch):
    app = QApplication.instance() or QApplication([])
    day = date.today()
    devices = tuple(DeviceConfig(slot, name, f"192.0.2.{slot + 1}", model=name, serial=f"DEMO-{slot}")
                    for slot, name in enumerate(("C368", "C458", "C450i")))
    accounts = tuple(SubjectPeriodUsage(
        device.slot, day, day, "account", str(device.slot + 1), "Sample", 100, 4, 0, 0, 0, 1,
        day.isoformat(), (), device_identity=f"serial:{device.serial}",
    ) for device in devices)
    values = (15, 0, 7)
    readings = {device.slot: (day.isoformat(), {"Sample": value, "Other": 75},
                              {str(device.slot + 1): value}) for device, value in zip(devices, values, strict=True)}
    monkeypatch.setattr("services.report_account_print.latest_print_report",
                        lambda _path, printer, **_kwargs: readings.get(printer.slot))
    report = CloudReportsWidget()
    report.set_data(records=(), daily_records=(), subjects=accounts, devices=devices,
                    period=(day.isoformat(), day.isoformat()), last_sync_at=None)
    report.tabs.setCurrentIndex(1)
    app.processEvents()
    table = report.users_table
    assert table.rowCount() == 1
    assert table.printer_columns["all"][0] == 3
    assert table.item(0, 2).text() == "22"
    assert "Total" in report.users_evidence_note.text()

    report.user_printers_button.click()
    app.processEvents()
    assert table.printer_columns["slot:0"][0] == 5
    assert tuple(table.item(0, col).text() for col in range(2, 5)) == ("15", "0", "7")
    report.close()


def test_public_user_checkbox_groups_only_usage_without_account_history(monkeypatch):
    app = QApplication.instance() or QApplication([])
    day = date.today()
    devices = tuple(DeviceConfig(slot, name, f"192.0.2.{slot + 1}", model=name, serial=f"DEMO-{slot}")
                    for slot, name in enumerate(("C368", "C458", "C450i")))
    records = tuple(MonthlyUsage(
        device.slot, day, day, pages, 0, 0, pages, 0, 0, 0, 0, 1, 0,
        device_identity=f"serial:{device.serial}", print_a4_color=pages, print_available=True,
    ) for device, pages in zip(devices, (60, 35, 20), strict=True))
    named = SubjectPeriodUsage(2, day, day, "account", "1", "AT1", 20, 3, 0, 0, 0, 1,
                               day.isoformat(), (), device_identity="serial:DEMO-2")
    monkeypatch.setattr("services.report_account_print.latest_print_report", lambda *_args, **_kwargs: None)
    report = CloudReportsWidget()
    report.set_data(records=records, daily_records=records, subjects=(named,), devices=devices,
                    period=(day.isoformat(), day.isoformat()), last_sync_at=None)
    report.tabs.setCurrentIndex(1)
    app.processEvents()
    table = report.users_table
    assert table.rowCount() == 1 and table.item(0, 0).text() == "AT1"

    report.public_user_checkbox.click()
    assert report.public_user_checkbox.isChecked()
    public_note = next(line for line in report.users_evidence_note.text().splitlines() if line.startswith("Public User"))
    assert "C368" in public_note and "C458" in public_note and "C450i" not in public_note
    assert [table.item(row, 0).text() for row in range(table.rowCount())] == ["Public User", "AT1"]

    def public_total(group):
        start, count = table.printer_columns[group]
        return table.item(0, start + count - 2).text()

    assert public_total("all") == "95"
    report.user_printers_button.click()
    assert tuple(public_total(f"slot:{slot}") for slot in range(3)) == ("60", "35", "—")
    report.public_user_checkbox.click()
    assert not report.public_user_checkbox.isChecked()
    assert table.rowCount() == 1 and table.item(0, 0).text() == "AT1"
    report.close()


def test_users_frozen_name_and_values_select_one_account_after_scrolling_and_rebuild():
    app = QApplication.instance() or QApplication([])
    day = date.today()
    subjects = tuple(
        SubjectPeriodUsage(0, day, day, "account", str(n), f"AT{n}", n, 3, 0, 0, 0, 1,
                           day.isoformat(), (), device_identity="serial:DEMO")
        for n in range(1, 51)
    )
    report = CloudReportsWidget()
    report.resize(900, 680)
    # Make the actual table narrower than its expanded columns even with
    # the default Qt font. The window size alone depends on toolbar hints.
    report.users_table.setMaximumWidth(560)
    report.show()
    report.set_data(records=(), daily_records=(), subjects=subjects, devices=(),
                    period=(day.isoformat(), day.isoformat()), last_sync_at=None)
    report.tabs.setCurrentIndex(1)
    report.user_overview_button.click()
    app.processEvents()
    table = report.users_table
    left, right = table._left, table._right
    model, selection = left.model(), left.selectionModel()
    assert right.model() is model and right.selectionModel() is selection

    def verify(row):
        assert [index.row() for index in selection.selectedRows()] == [row]
        assert all(selection.isSelected(model.index(row, col)) for col in range(table.columnCount()))
        assert left.currentIndex().row() == right.currentIndex().row() == row
        assert report._selected_user == table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def click(view, row, column):
        position = view.visualRect(model.index(row, column)).center()
        assert view.viewport().rect().contains(position)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=position)
        verify(row)

    click(left, 1, 0)
    click(right, 2, 1)
    QTest.keyClick(right, Qt.Key.Key_Down)
    verify(3)
    table._vsb.setValue(table._vsb.maximum())
    app.processEvents()
    horizontal = right.horizontalScrollBar()
    assert table._vsb.value() > 0 and horizontal.maximum() > 0
    horizontal.setValue(horizontal.maximum())
    app.processEvents()
    assert horizontal.value() > 0
    row = right.rowAt(10) + 1
    assert row == left.rowAt(10) + 1
    last_col = table.columnCount() - 1
    click(right, row, last_col)
    scrolled_to = horizontal.value()
    click(left, row + 1, 0)
    assert horizontal.value() == scrolled_to
    QTest.keyClick(left, Qt.Key.Key_Up)
    verify(row)
    key = report._selected_user
    for button in (report.user_printers_button, report.user_overview_button):
        button.click()
        app.processEvents()
        verify(row)
        assert report._selected_user == key
    # The user can leave the selection offscreen while reading a different row.
    table._vsb.setValue(67)
    horizontal.setValue(horizontal.maximum() // 2)
    app.processEvents()
    top_row = left.rowAt(0)
    top_key = table.item(top_row, 0).data(Qt.ItemDataRole.UserRole)
    offset = left.rowViewportPosition(top_row)
    left_offset = horizontal.value()
    assert 0 < left_offset < horizontal.maximum()
    assert row > left.rowAt(left.viewport().height() - 1)
    extra = replace(subjects[0], subject_id="999", subject_name="New", period_usage=9999)
    for readings in (subjects, (*subjects, extra)):
        report.set_data(records=(), daily_records=(), subjects=readings, devices=(),
                        period=(day.isoformat(), day.isoformat()), last_sync_at=None)
        QTest.qWait(30)
        top_row = left.rowAt(0)
        assert table.item(top_row, 0).data(Qt.ItemDataRole.UserRole) == top_key
        assert left.rowViewportPosition(top_row) == offset
        assert right.rowAt(0) == top_row and horizontal.value() == left_offset
        assert report._selected_user == key
        verify(left.currentIndex().row())
    right.clearSelection()
    assert not left.selectionModel().hasSelection() and report._selected_user is None
    report.close()
