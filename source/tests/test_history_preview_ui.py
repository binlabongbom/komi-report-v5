"""Actual Reports menu, native selectors and async workers on synthetic copies."""

from contextlib import contextmanager, closing
from copy import deepcopy
from datetime import date
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from threading import Event, get_ident
from time import monotonic

import pytest
from PyQt6.QtCore import QDate, QTimer, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QPlainTextEdit, QPushButton, QTextBrowser

import database
from i18n import apply_language, set_language
from services import history_preview_model as model
from services.history_preview import historical_preview
from services.import_preview import PreviewBlocked
from test_historical_upgrade_baselines import baseline
from test_history_preview import append_wrong_ledger, db, refresh_variant
from test_import_preview import fingerprint
from ui.reports.page import PageHistoryV5

VERSIONS = ("5.2.4", "5.2.12", "5.2.16", "5.2.17")


def wait_until(predicate, seconds=30):
    deadline = monotonic() + seconds
    while not predicate() and monotonic() < deadline:
        QTest.qWait(15)
    assert predicate()


@pytest.fixture
def copied(request, tmp_path):
    root = tmp_path / "checked-copy"
    baseline.generate(root, getattr(request, "param", "5.2.17"))
    return root


@contextmanager
def reports_dialog():
    page = PageHistoryV5(staged=True)
    page.resize(1280, 780)
    apply_language(page)
    page.show()
    page.report_center.history_preview_action.trigger()
    QApplication.processEvents()
    dialog = page._history_preview_dialog
    try:
        yield page, dialog
    finally:
        page.shutdown_report_loading()
        page.close()
        QApplication.processEvents()


def check_copy(dialog, copied, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(copied))
    dialog.copy_button.click()
    dialog.acknowledged.setChecked(True)
    dialog.inspect_button.click()
    wait_until(lambda: dialog.future is None)
    assert dialog.checked is not None, dialog.status.text()


def preview(dialog):
    assert dialog.preview_button.isEnabled(), dialog.status.text()
    dialog.preview_button.click()
    wait_until(lambda: dialog.future is None)
    assert dialog.view is not None, dialog.status.text()


def capture_fixture_ui(page, dialog, name):
    destination = os.environ.get("V53_HISTORY_UI_EVIDENCE_DIR")
    if not destination:
        return
    from config import build_qss
    from ui.styles.typography import configure_application_font

    app = QApplication.instance()
    configure_application_font(app)
    app.setStyleSheet(build_qss())
    QApplication.processEvents()
    QTest.qWait(40)
    folder = Path(destination)
    folder.mkdir(parents=True, exist_ok=True)
    assert dialog.grab().save(str(folder / (name + ".png")))
    assert page.grab().save(str(folder / (name + "-reports.png")))
    (folder / (name + ".json")).write_text(
        json.dumps(
            {
                "kind": "Qt offscreen; synthetic exact-source fixture, not installed UAT",
                "version": dialog.checked.version,
                "slot": dialog.accounts.currentData().slot,
                "serial": dialog.accounts.currentData().serial,
                "subject_id": dialog.accounts.currentData().subject_id,
                "rows": [
                    {"day": row.day.isoformat(), "old": row.old_value, "new": row.new_value, "status": row.status}
                    for row in dialog.view.rows
                ],
                "apply_allowed": False,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf8",
    )


def test_reports_menu_opens_native_readonly_preview_without_cli():
    page = PageHistoryV5(staged=True)
    page.resize(1280, 780)
    page.show()
    try:
        menu = page.report_center.report_tools_menu

        def choose():
            page.report_center.history_preview_action.trigger()
            menu.close()

        QTimer.singleShot(30, choose)
        QTest.mouseClick(page.report_center.report_tools_button, Qt.MouseButton.LeftButton)
        wait_until(lambda: page._history_preview_dialog is not None)
        dialog = page._history_preview_dialog
        assert dialog.isVisible() and dialog.windowTitle() == "ตรวจและอ่านยอดย้อนหลัง"
        assert dialog.table.rowCount() == 0 and not dialog.preview_button.isEnabled()
        assert dialog.evidence.isReadOnly() and dialog.evidence.__class__ is QPlainTextEdit
        assert not dialog.findChildren(QTextBrowser)
        labels = [b.text().lower() for b in dialog.findChildren(QPushButton)]
        assert not any(label in ("apply", "save", "บันทึก", "ยืนยันฉบับแก้ไข") for label in labels)
    finally:
        page.shutdown_report_loading()
        page.close()


@pytest.mark.parametrize("copied", VERSIONS, indirect=True)
@pytest.mark.parametrize("language", ["th", "en"])
def test_menu_copy_selectors_preview_repeat_and_007_across_printers(copied, monkeypatch, language):
    set_language(language)
    before = fingerprint(copied)
    active = database.get_db_path()
    active_hash = hashlib.sha256(active.read_bytes()).hexdigest()
    with reports_dialog() as (page, dialog):
        check_copy(dialog, copied, monkeypatch)
        assert dialog.checked.version in VERSIONS
        assert dialog.printers.count() == 2 and dialog.accounts.count() == 2
        assert dialog.start_date.text() == "31/08/2026" and dialog.end_date.text() == "01/09/2026"
        assert dialog.font().families()[0] == "Prompt"
        assert dialog.table.rowCount() == 0
        for _ in range(2):
            preview(dialog)
            assert [dialog.table.item(i, 3).text() for i in range(2)] == ["5", "3"]
            assert [dialog.table.item(i, 2).text() for i in range(2)] == ["5", "3"]
            assert "row_sha256" in dialog.evidence.toPlainText()
        dialog.accounts.setCurrentIndex(
            next(i for i in range(dialog.accounts.count()) if dialog.accounts.itemData(i).kind == "track")
        )
        assert "007" in dialog.accounts.currentText() and dialog.table.rowCount() == 0
        preview(dialog)
        assert [r.new_value for r in dialog.view.rows] == [5, 3]
        dialog.printers.setCurrentIndex(1)
        dialog.accounts.setCurrentIndex(
            next(i for i in range(dialog.accounts.count()) if dialog.accounts.itemData(i).kind == "track")
        )
        preview(dialog)
        assert [r.new_value for r in dialog.view.rows] == [7, 4]
        saved = tuple((r.name, r.new_value, r.evidence_text) for r in dialog.view.rows)
        capture_fixture_ui(page, dialog, f"preview-{dialog.checked.version}-{language}")
        monkeypatch.setattr(model, "inspect_copy", lambda *a, **k: pytest.fail("locale change re-read source"))
        monkeypatch.setattr(model, "open_preview", lambda *a, **k: pytest.fail("locale change recalculated source"))
        for locale in ("en", "th"):
            set_language(locale)
            apply_language(page)
            assert dialog.table.item(0, 4).text() == ("Matched" if locale == "en" else "ตรงแล้ว")
            assert dialog.table.horizontalHeaderItem(2).text() == ("Old usage" if locale == "en" else "ยอดเดิม")
            assert page.report_center.history_preview_action.text() == (
                "Review historical usage" if locale == "en" else "ตรวจและอ่านยอดย้อนหลัง"
            )
            assert "007" in dialog.accounts.currentText()
            assert tuple((r.name, r.new_value, r.evidence_text) for r in dialog.view.rows) == saved
    assert fingerprint(copied) == before and database.get_db_path() == active
    assert hashlib.sha256(active.read_bytes()).hexdigest() == active_hash


def test_wrong_old_usage_and_missing_evidence_have_distinct_native_statuses(copied, monkeypatch):
    append_wrong_ledger(copied, 9)
    with closing(sqlite3.connect(db(copied))) as conn, conn:
        conn.execute("DELETE FROM daily_raw_counter_records WHERE device_slot=0 AND record_date='2026-09-01'")
        conn.execute("DELETE FROM daily_meter_records WHERE device_slot=0 AND record_date='2026-09-01'")
    refresh_variant(copied)
    before = fingerprint(copied)
    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        preview(dialog)
        assert [dialog.table.item(0, c).text() for c in (2, 3, 4)] == ["9", "5", "คำนวณใหม่ได้"]
        assert [dialog.table.item(1, c).text() for c in (2, 3, 4)] == ["3", "—", "ข้อมูลไม่พอ"]
        assert "คู่ค่าต้น" in dialog.table.item(1, 5).text()
    assert fingerprint(copied) == before


@pytest.mark.parametrize("missing", [False, True])
def test_native_zero_is_not_an_unavailable_counter(copied, monkeypatch, missing):
    with closing(sqlite3.connect(db(copied))) as conn, conn:
        conn.execute("UPDATE daily_raw_counter_records SET closing_value=opening_value WHERE device_slot=0")
        if missing:
            conn.execute("UPDATE daily_raw_counter_records SET opening_value='' WHERE device_slot=0")
    refresh_variant(copied)
    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        preview(dialog)
        assert dialog.table.item(0, 3).text() == ("—" if missing else "0")
        assert dialog.table.item(0, 4).text() == ("ข้อมูลไม่พอ" if missing else "คำนวณใหม่ได้")
        assert ("ค่าต้น —" in dialog.evidence_summary.text()) == missing
        assert not dialog.evidence.isVisible()


@pytest.mark.parametrize("language", ("th", "en"))
def test_missing_original_records_show_guidance_without_hiding_native_evidence_or_zeroing(
    copied, monkeypatch, language
):
    with closing(sqlite3.connect(db(copied))) as conn, conn:
        conn.execute("DELETE FROM daily_raw_counter_records WHERE device_slot=0 AND record_date='2026-09-01'")
        conn.execute("DELETE FROM daily_meter_records WHERE device_slot=0 AND record_date='2026-09-01'")
    refresh_variant(copied)
    before = fingerprint(copied)
    set_language(language)
    with reports_dialog() as (page, dialog):
        check_copy(dialog, copied, monkeypatch)
        preview(dialog)
        saved = dialog.view
        dialog.table.selectRow(1)
        QApplication.processEvents()
        original_evidence = saved.rows[1].evidence_text
        assert [dialog.table.item(1, c).text() for c in (2, 3)] == ["3", "—"]
        assert dialog.table.item(1, 4).text() == ("ข้อมูลไม่พอ" if language == "th" else "Insufficient evidence")
        expected = "ตรวจสำเนาหรือ archive เดิม" if language == "th" else "check the original copy or archive"
        assert expected in dialog.evidence_summary.text() and not dialog.evidence.isVisible()
        assert expected in dialog.evidence.toPlainText()
        assert original_evidence in dialog.evidence.toPlainText() and dialog.evidence.isReadOnly()
        assert saved.rows[1].new_value is None
        capture_fixture_ui(page, dialog, "missing-original-records-" + language)
        # Language changes re-render authored guidance, never reload evidence.
        monkeypatch.setattr(model, "inspect_copy", lambda *a, **k: pytest.fail("locale re-read source"))
        monkeypatch.setattr(model, "open_preview", lambda *a, **k: pytest.fail("locale recalculated source"))
        for locale in ("en", "th"):
            set_language(locale)
            apply_language(page)
            dialog.table.selectRow(1)
            QApplication.processEvents()
            assert ("check the original copy or archive" if locale == "en" else "ตรวจสำเนาหรือ archive เดิม") in dialog.evidence.toPlainText()
            assert dialog.view is saved and original_evidence in dialog.evidence.toPlainText()
            assert saved.rows[1].new_value is None
    assert fingerprint(copied) == before


@pytest.mark.parametrize("change", ["database", "manifest"])
def test_copy_change_between_discovery_and_preview_requires_new_review(copied, monkeypatch, change):
    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        if change == "database":
            with closing(sqlite3.connect(db(copied))) as conn, conn:
                conn.execute("UPDATE daily_raw_counter_records SET closing_value=closing_value+1 WHERE device_slot=0")
            refresh_variant(copied)
        else:
            p = copied / "baseline.json"
            r = json.loads(p.read_text())
            r["note"] = "explicit synthetic metadata change"
            p.write_text(json.dumps(r))
        dialog.preview_button.click()
        wait_until(lambda: dialog.future is None)
        assert dialog.view is None and dialog.checked is None and dialog.table.rowCount() == 0
        assert "สำเนาเปลี่ยนหลังตรวจ" in dialog.status.text()
        assert dialog.inspect_button.isEnabled() and not dialog.preview_button.isEnabled()


def test_single_day_without_verified_opening_is_not_confirmed_in_ui(copied, monkeypatch):
    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        dialog.start_date.setDate(QDate(2026, 9, 1))
        preview(dialog)
        assert dialog.table.rowCount() == 1 and dialog.table.item(0, 3).text() == "—"
        assert dialog.table.item(0, 4).text() == "ข้อมูลไม่พอ"
        dialog.start_date.setDate(QDate(2026, 8, 31))
        preview(dialog)
        assert [r.new_value for r in dialog.view.rows] == [5, 3]


@pytest.mark.parametrize("operation", ["check", "preview"])
def test_real_workers_keep_qt_responsive_and_reject_duplicate_work(copied, monkeypatch, operation):
    main = get_ident()
    started = Event()
    release = Event()
    calls = []
    ticks = []
    original = getattr(model, "inspect_copy" if operation == "check" else "open_preview")

    def slow(*a, **k):
        assert get_ident() != main
        calls.append(True)
        started.set()
        assert release.wait(10)
        return original(*a, **k)

    with reports_dialog() as (_page, dialog):
        if operation == "preview":
            check_copy(dialog, copied, monkeypatch)
        else:
            dialog.root_path.setText(str(copied))
            dialog.acknowledged.setChecked(True)
        monkeypatch.setattr(model, "inspect_copy" if operation == "check" else "open_preview", slow)
        timer = QTimer(dialog)
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(monotonic()))
        timer.start()
        try:
            (dialog.inspect_button if operation == "check" else dialog.preview_button).click()
            wait_until(started.is_set)
            assert not dialog.inspect_button.isEnabled() and not dialog.preview_button.isEnabled()
            (dialog.inspect if operation == "check" else dialog.preview)()
            QTest.qWait(180)
            assert len(ticks) > 5 and len(calls) == 1
            assert not dialog.progress.isHidden() and dialog.close_button.isEnabled()
            release.set()
            wait_until(lambda: dialog.future is None)
            assert dialog.checked is not None
            if operation == "preview":
                assert dialog.view.rows[0].new_value == 5
        finally:
            release.set()
            timer.stop()


def test_close_during_read_discards_late_result_and_reopen_is_empty(copied, monkeypatch):
    started = Event()
    release = Event()
    finished = Event()
    original = model.inspect_copy

    def slow(*a, **k):
        started.set()
        assert release.wait(10)
        try:
            return original(*a, **k)
        finally:
            finished.set()

    monkeypatch.setattr(model, "inspect_copy", slow)
    with reports_dialog() as (page, dialog):
        dialog.root_path.setText(str(copied))
        dialog.acknowledged.setChecked(True)
        dialog.inspect_button.click()
        try:
            wait_until(started.is_set)
            future = dialog.future
            dialog.close_button.click()
            QApplication.processEvents()
            assert page._history_preview_dialog is None
            release.set()
            wait_until(finished.is_set)
            assert isinstance(future.result(), model.CheckedCopy)
            page.report_center.history_preview_action.trigger()
            QApplication.processEvents()
            newer = page._history_preview_dialog
            assert newer is not dialog and newer.checked is None and newer.table.rowCount() == 0
        finally:
            release.set()


def test_programmatic_selection_change_while_busy_discards_stale_result(copied, monkeypatch):
    started = Event()
    release = Event()
    original = model.inspect_copy

    def slow(*a, **k):
        started.set()
        assert release.wait(10)
        return original(*a, **k)

    monkeypatch.setattr(model, "inspect_copy", slow)
    with reports_dialog() as (_page, dialog):
        dialog.root_path.setText(str(copied))
        dialog.acknowledged.setChecked(True)
        dialog.inspect_button.click()
        try:
            wait_until(started.is_set)
            dialog.provenance_path.setText("another.json")
            release.set()
            wait_until(lambda: dialog.future is None)
            assert dialog.checked is None and dialog.table.rowCount() == 0 and not dialog.preview_button.isEnabled()
        finally:
            release.set()


def test_rich_looking_names_and_evidence_remain_inert_plain_text(copied, tmp_path, monkeypatch):
    trap = tmp_path / "external-file.png"
    trap.write_text("must remain inert")
    literal = f'<img src="{trap}"><a href="file:///ignored">พร้อมใช้งาน</a>'
    with closing(sqlite3.connect(db(copied))) as conn, conn:
        conn.execute(
            "UPDATE daily_raw_counter_records SET subject_name=?,source_name=? WHERE subject_type='track'",
            (literal, literal),
        )
        conn.execute("UPDATE daily_subject_records SET subject_name=? WHERE subject_type='track'", (literal,))
    refresh_variant(copied)
    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda *_: pytest.fail("Preview attempted to open untrusted content")
    )
    with reports_dialog() as (page, dialog):
        check_copy(dialog, copied, monkeypatch)
        dialog.accounts.setCurrentIndex(1)
        preview(dialog)
        assert dialog.table.item(0, 1).text() == literal
        assert "<img src=" in dialog.evidence.toPlainText()
        assert dialog.evidence.__class__ is QPlainTextEdit and not dialog.findChildren(QTextBrowser)
        set_language("en")
        apply_language(page)
        assert dialog.table.item(0, 1).text() == literal
    assert trap.read_text() == "must remain inert"


@pytest.mark.parametrize("payload", ["html", "report"])
def test_untrusted_html_or_report_cannot_supply_a_provenance_path(copied, tmp_path, monkeypatch, payload):
    trap = tmp_path / "outside.json"
    trap.write_text("not an input")
    fake = copied / "untrusted.json"
    fake.write_text(
        f'<html><img src="{trap}"></html>'
        if payload == "html"
        else json.dumps({"status": "preview_complete", "source_path": str(trap), "html": f'<img src="{trap}">'})
    )
    import services.import_preview as gate

    original = gate.read_file

    def guarded(path, *a, **k):
        assert path != trap, "Untrusted content supplied an external path"
        return original(path, *a, **k)

    monkeypatch.setattr(gate, "read_file", guarded)
    with reports_dialog() as (_page, dialog):
        dialog.root_path.setText(str(copied))
        dialog.provenance_path.setText("untrusted.json")
        dialog.acknowledged.setChecked(True)
        dialog.inspect_button.click()
        wait_until(lambda: dialog.future is None)
        assert dialog.checked is None and dialog.table.rowCount() == 0 and not dialog.preview_button.isEnabled()
        assert "เปิดตัวอย่างไม่ได้" in dialog.status.text()


def test_native_file_picker_refuses_a_file_outside_the_selected_copy(copied, tmp_path, monkeypatch):
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(outside), ""))
    with reports_dialog() as (_page, dialog):
        dialog.root_path.setText(str(copied))
        dialog.provenance_button.click()
        assert dialog.provenance_path.text() == "baseline.json"
        assert "ภายในสำเนา" in dialog.status.text()


@pytest.mark.parametrize("state", ["error", "empty", "loading"])
def test_live_language_switch_relabels_all_states_without_reading_source(copied, monkeypatch, state):
    if state == "empty":
        # Presentation-only empty scope; preserve the append-only fixture ledger.
        original = model.inspect_copy
        monkeypatch.setattr(model, "inspect_copy", lambda *a, **k: replace(original(*a, **k), scopes=()))
    with reports_dialog() as (page, dialog):
        check_copy(dialog, copied, monkeypatch)
        if state == "error":
            dialog._set_status("blocked", code="source_changed_since_review")
        if state == "loading":
            dialog._set_status("reading")
        if state == "empty":
            assert not dialog.checked.scopes and not dialog.preview_button.isEnabled()
        monkeypatch.setattr(model, "inspect_copy", lambda *a, **k: pytest.fail("Language switch read source"))
        for locale in ("en", "th"):
            set_language(locale)
            apply_language(page)
            expected = {
                "error": ("The copy changed", "สำเนาเปลี่ยน"),
                "empty": ("no attributable", "ไม่มีขอบเขต"),
                "loading": ("Reading historical", "กำลังอ่านหลักฐาน"),
            }[state]
            assert expected[0 if locale == "en" else 1] in dialog.status.text()
            assert dialog.start_date.locale().name() == "en_US"


@pytest.mark.parametrize(
    "damage",
    [
        "apply",
        "wrong_scope",
        "account",
        "date",
        "row_count",
        "missing_fingerprint",
        "matched_without_value",
        "non_finite",
        "epoch",
        "installed",
    ],
)
def test_model_boundary_rejects_inconsistent_results_before_native_rendering(copied, tmp_path, damage):
    checked = model.inspect_copy(
        model.CopySelection(copied, "data/baseline.sqlite3", "baseline.json"), acknowledged=True
    )
    scope = next(s for s in checked.scopes if s.slot == 0 and s.kind == "device")
    report = historical_preview(
        copied,
        "data/baseline.sqlite3",
        "baseline.json",
        tmp_path / "preview",
        sanitized_copy=True,
        slot=0,
        serial="FIXTURE-0",
        start=scope.first.isoformat(),
        end=scope.last.isoformat(),
    )
    bad = deepcopy(report)
    if damage == "apply":
        bad["apply_allowed"] = True
    elif damage == "wrong_scope":
        bad["rows"][0]["serial"] = "another printer"
    elif damage == "account":
        bad["rows"][0]["subject_id"] = "007"
    elif damage == "date":
        bad["rows"][0]["day"] = "2026-08-30"
    elif damage == "row_count":
        bad["rows"].pop()
    elif damage == "missing_fingerprint":
        bad["rows"][0]["evidence"][0]["row_sha256"] = ""
    elif damage == "matched_without_value":
        bad["rows"][0]["new_value"] = None
    elif damage == "non_finite":
        bad["rows"][0]["new_value"] = float("nan")
    elif damage == "epoch":
        bad["rows"][0]["requested_epoch"] = "unreviewed"
    else:
        bad["provenance"]["installed_origin_verified"] = True
    with pytest.raises(PreviewBlocked, match="invalid_preview_model"):
        model.validate_view(bad, scope, scope.first, scope.last)


def test_date_range_cannot_escape_checked_scope(copied):
    checked = model.inspect_copy(
        model.CopySelection(copied, "data/baseline.sqlite3", "baseline.json"), acknowledged=True
    )
    scope = checked.scopes[0]
    with pytest.raises(PreviewBlocked, match="invalid_historical_selection"):
        model.open_preview(checked, scope, date(2026, 8, 30), scope.last)


@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("size", [(1060, 760), (800, 680)])
def test_preview_rows_and_controls_remain_visible_with_application_theme(copied, monkeypatch, language, size):
    from config import build_qss
    from ui.styles.typography import configure_application_font

    app = QApplication.instance()
    configure_application_font(app)
    app.setStyleSheet(build_qss())
    set_language(language)
    with reports_dialog() as (_page, dialog):
        dialog.resize(*size)
        check_copy(dialog, copied, monkeypatch)
        preview(dialog)
        QTest.qWait(40)
        for index in range(2):
            rect = dialog.table.visualItemRect(dialog.table.item(index, 3))
            assert rect.height() > 0 and rect.bottom() < dialog.table.viewport().height(), (
                "Usage row is clipped below the header"
            )
        for control in (dialog.preview_button, dialog.close_button, dialog.printers, dialog.accounts):
            assert control.isVisible() and control.mapTo(dialog, control.rect().bottomRight()).x() < dialog.width()
