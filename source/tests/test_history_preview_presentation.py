"""Real Reports preview presentation; synthetic copies, no calculation changes."""
import os
from pathlib import Path

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLineEdit

from config import build_qss
from i18n import set_language, apply_language
from services import history_preview_model as model
from test_history_preview_ui import copied as copied, reports_dialog, check_copy, preview
from test_older_backup_history_ui import retained_variant
from test_import_preview import fingerprint
from ui.styles.typography import configure_application_font


def capture(dialog, name):
    folder = os.environ.get('V53_HISTORY_POLISH_SCREENSHOTS')
    if folder:
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        QApplication.processEvents()
        QTest.qWait(40)
        assert dialog.grab().save(str(path / (name + '.png')))


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('width', [1060, 800, 720])
def test_actual_preview_uses_summary_and_explicit_keyboard_technical_details(copied, monkeypatch, language, width):
    app = QApplication.instance()
    configure_application_font(app)
    app.setStyleSheet(build_qss())
    global_style = app.styleSheet()
    set_language(language)
    retained_variant(copied, 10, 10, old_amount=3)
    before = fingerprint(copied)
    outside = QLineEdit()
    with reports_dialog() as (_page, dialog):
        dialog.resize(width, 840 if width == 1060 else 800)
        check_copy(dialog, copied, monkeypatch)
        preview(dialog)
        view = dialog.view
        assert [dialog.table.item(0, c).text() for c in (2, 3)] == ['3', '10']
        assert not dialog.evidence_summary.isVisible()
        assert not dialog.copy_limits.isVisible()
        assert dialog.old_usage.text() == ('3 หน้า' if language == 'th' else '3 pages')
        assert dialog.new_usage.text() == ('10 หน้า' if language == 'th' else '10 pages')
        for value in (dialog.old_usage, dialog.new_usage):
            assert value.height() >= value.fontMetrics().lineSpacing() + 8
            assert value.mapTo(dialog.comparison, value.rect().bottomLeft()).y() < dialog.usage_interval_note.y()
        for field in (dialog.start_date, dialog.end_date):
            assert field.lineEdit().width() >= field.fontMetrics().horizontalAdvance('31/12/2026') + 4
        assert dialog.preview_button.text() == ('เปรียบเทียบยอด' if language == 'th' else 'Compare usage')
        assert dialog.view.rows[0].old_value == 3 and dialog.view.rows[0].new_value == 10
        assert dialog.table.horizontalHeaderItem(3).text() == ('ยอดจากหลักฐาน' if language == 'th' else 'Usage from evidence')
        assert not dialog.technical.toggle.isChecked() and not dialog.evidence.isVisible()
        summary = dialog.evidence_summary.text()
        assert '1,000' in summary and '1,010' in summary and '31/08/2026' in summary
        assert ('ค่าต้น' if language == 'th' else 'Opening') in summary
        assert 'row_sha256' not in summary and '{' not in summary and str(copied) not in summary
        for field in (dialog.printers, dialog.accounts, dialog.start_date, dialog.end_date):
            assert field.height() >= 40
            assert field.mapTo(dialog, field.rect().bottomRight()).x() < dialog.width()
        assert len({field.height() for field in (dialog.printers, dialog.accounts, dialog.start_date, dialog.end_date)}) == 1
        assert dialog.body_scroll.horizontalScrollBar().maximum() == 0
        assert dialog.export_button.isVisible() and dialog.close_button.isVisible()
        assert dialog.printers.accessibleName() == ('เครื่อง' if language == 'th' else 'Printer')
        if language == 'th':
            notice = dialog.preview_notice
            assert 'source' not in dialog.origin_label.text()
            assert 'ยังไม่ได้แก้ยอดจริง' in notice.text()
            dialog.copy_details_toggle.click()
            assert 'ไม่แก้ฐานหรือบัญชี' in dialog.limits_notice.text()
            assert 'ไม่ยืนยันยอดเต็มวันหรือค่าใช้จ่าย' in dialog.limits_notice.text()
            for label in (notice, dialog.origin_label, dialog.limits_notice):
                bounds = label.fontMetrics().boundingRect(
                    label.contentsRect(), Qt.TextFlag.TextWordWrap.value, label.text())
                assert bounds.height() <= label.height(), 'Thai notice is clipped'
            assert notice.height() < notice.fontMetrics().lineSpacing() * 1.5
            dialog.copy_details_toggle.click()
        dialog.printers.setFocus()
        QTest.keyClick(dialog.printers, Qt.Key.Key_Tab)
        assert dialog.accounts.hasFocus()
        raw = dialog.evidence.toPlainText()
        assert view.rows[0].evidence_text in raw
        dialog.table.setFocus()
        QTest.keyClick(dialog.table, Qt.Key.Key_Down)
        assert dialog.table.currentRow() == 1
        QTest.keyClick(dialog.table, Qt.Key.Key_Up)
        assert dialog.table.currentRow() == 0 and dialog.evidence.toPlainText() == raw
        QTest.keyClick(dialog.table, Qt.Key.Key_Tab)
        assert dialog.evidence_toggle.hasFocus(), 'Tab must leave the read-only table for evidence controls'
        QTest.keyClick(dialog.evidence_toggle, Qt.Key.Key_Space)
        assert dialog.evidence_summary.isVisible()
        assert dialog.evidence_summary.text() == summary
        QTest.keyClick(dialog.evidence_toggle, Qt.Key.Key_Space)
        assert not dialog.evidence_summary.isVisible()
        dialog.technical.toggle.setFocus()
        QTest.keyClick(dialog.technical.toggle, Qt.Key.Key_Space)
        assert dialog.evidence.isVisible() and dialog.evidence.isReadOnly()
        QTest.keyClick(dialog.technical.toggle, Qt.Key.Key_Tab)
        assert dialog.evidence.hasFocus()
        QApplication.processEvents()
        viewport = dialog.body_scroll.viewport()
        assert viewport.rect().contains(dialog.evidence.mapTo(viewport, dialog.evidence.rect().center()))
        dialog.evidence.selectAll()
        assert dialog.evidence.textCursor().selectedText()
        assert dialog.evidence.toPlainText() == raw and dialog.view is view
        dialog.technical.toggle.setFocus()
        QTest.keyClick(dialog.technical.toggle, Qt.Key.Key_Space)
        assert not dialog.evidence.isVisible()
        dialog.body_scroll.verticalScrollBar().setValue(0)
        capture(dialog, f'preview-{language}-{width}')
        if width == 1060 and language == 'th' and os.environ.get('V53_HISTORY_POLISH_SCREENSHOTS'):
            previous_size = dialog.size()
            dialog.resize(width, 1040)
            capture(dialog, 'preview-th-full')
            dialog.resize(previous_size)
        dialog.table.selectRow(1)
        assert dialog.view.rows[1].new_value is None
        assert dialog.new_usage.text() == ('ยังยืนยันไม่ได้' if language == 'th' else 'Unverified')
        assert dialog.old_usage.text() == ('3 หน้า' if language == 'th' else '3 pages')
        assert dialog.selected_day.text().endswith(dialog.table.item(1, 0).text())
        assert not dialog.evidence.isVisible()
        capture(dialog, f'insufficient-{language}-{width}')
        dialog.table.selectRow(0)
        # Live translation re-renders presentation only, with exact evidence.
        monkeypatch.setattr(model, 'open_preview', lambda *a, **k: pytest.fail('locale recalculated evidence'))
        set_language('en' if language == 'th' else 'th')
        apply_language(dialog)
        assert dialog.view is view and dialog.evidence.toPlainText() == raw
        assert not dialog.technical.toggle.isChecked()
        assert app.styleSheet() == global_style and not outside.styleSheet()
    outside.close()
    assert fingerprint(copied) == before


@pytest.mark.parametrize('language', ['th', 'en'])
def test_empty_preview_has_no_raw_text_or_fake_editable_selection(language):
    set_language(language)
    configure_application_font(QApplication.instance())
    QApplication.instance().setStyleSheet(build_qss())
    with reports_dialog() as (_page, dialog):
        assert dialog.view is None and not dialog.evidence.isVisible()
        assert not dialog.technical.isVisible() and not dialog.evidence_summary.isVisible()
        assert all(not field.isEnabled() for field in (dialog.printers, dialog.accounts, dialog.start_date, dialog.end_date))
        assert dialog.reviewed_path.isReadOnly()
        capture(dialog, 'empty-' + language)


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('operation', ['check', 'preview'])
def test_failure_names_actual_operation_and_keeps_next_step_visible(copied, monkeypatch, language, operation):
    from services.import_preview import PreviewBlocked
    from test_history_preview_ui import wait_until

    set_language(language)
    before = fingerprint(copied)
    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        preview(dialog)
        assert dialog.table.rowCount() > 0
        if operation == 'check':
            dialog.change_copy_button.click()
            target = 'inspect_copy'
        else:
            target = 'open_preview'
        def unavailable(*args, **kwargs):
            raise PreviewBlocked('copy_or_record_unavailable')
        monkeypatch.setattr(model, target, unavailable)
        (dialog.inspect_button if operation == 'check' else dialog.preview_button).click()
        wait_until(lambda: dialog.future is None)
        expected = {
            ('th', 'check'): 'ตรวจสำเนาไม่ได้',
            ('th', 'preview'): 'ดูยอดเปรียบเทียบไม่ได้',
            ('en', 'check'): 'Copy check unavailable',
            ('en', 'preview'): 'Comparison unavailable',
        }[language, operation]
        assert dialog.status.text().startswith(expected)
        assert ('ตรวจสำเนาอีกครั้ง' if language == 'th' else 'Check the copy again') in dialog.status.text()
        assert dialog.status.isVisible()
        assert dialog.checked is None and dialog.view is None
        assert dialog.table.rowCount() == 0 and not dialog.export_button.isEnabled()
        assert not dialog.evidence.isVisible()
        capture(dialog, f'failure-{operation}-{language}')
    assert fingerprint(copied) == before


@pytest.mark.parametrize('language', ['th', 'en'])
def test_verified_zero_is_not_missing_and_scope_change_clears_the_selected_values(copied, monkeypatch, language):
    set_language(language)
    retained_variant(copied, 0, 10, old_amount=0)
    before = fingerprint(copied)
    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        preview(dialog)
        assert dialog.view.rows[0].old_value == 0 and dialog.view.rows[0].new_value == 0
        expected = '0 หน้า' if language == 'th' else '0 pages'
        assert dialog.old_usage.text() == dialog.new_usage.text() == expected
        assert [dialog.table.item(0, i).text() for i in (2, 3)] == ['0', '0']
        capture(dialog, 'verified-zero-' + language)
        dialog.table.selectRow(1)
        assert dialog.view.rows[1].new_value is None
        assert dialog.new_usage.text() == ('ยังยืนยันไม่ได้' if language == 'th' else 'Unverified')
        dialog.printers.setCurrentIndex(1)
        assert dialog.view is None and dialog.table.rowCount() == 0
        assert not dialog.comparison.isVisible() and not dialog.export_button.isEnabled()
        assert not dialog.old_usage.text() and not dialog.new_usage.text()
    assert fingerprint(copied) == before
