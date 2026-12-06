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
@pytest.mark.parametrize('width', [1060, 800])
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
        assert dialog.evidence_summary.isVisible()
        assert not dialog.technical.toggle.isChecked() and not dialog.evidence.isVisible()
        summary = dialog.evidence_summary.text()
        assert '1,000' in summary and '1,010' in summary and '31/08/2026' in summary
        assert ('ค่าต้น' if language == 'th' else 'Opening') in summary
        assert 'row_sha256' not in summary and '{' not in summary and str(copied) not in summary
        for field in (dialog.printers, dialog.accounts, dialog.start_date, dialog.end_date):
            assert field.height() >= 40
            assert field.mapTo(dialog, field.rect().bottomRight()).x() < dialog.width()
        assert len({field.height() for field in (dialog.printers, dialog.accounts, dialog.start_date, dialog.end_date)}) == 1
        assert dialog.printers.accessibleName() == ('เครื่อง' if language == 'th' else 'Printer')
        if language == 'th':
            notice = next(widget for widget, _setter, labels in dialog._texts
                          if labels[1].startswith('Preview from a copy only.'))
            assert 'source' not in dialog.origin_label.text()
            assert 'ไม่แก้ฐานหรือบัญชี' in notice.text()
            assert 'ไม่ยืนยันยอดเต็มวันหรือค่าใช้จ่าย' in notice.text()
            for label in (notice, dialog.origin_label):
                bounds = label.fontMetrics().boundingRect(
                    label.contentsRect(), Qt.TextFlag.TextWordWrap.value, label.text())
                assert bounds.height() <= label.height(), 'Thai notice is clipped'
            assert notice.height() < notice.fontMetrics().lineSpacing() * 1.5
        dialog.printers.setFocus()
        QTest.keyClick(dialog.printers, Qt.Key.Key_Tab)
        assert dialog.accounts.hasFocus()
        raw = dialog.evidence.toPlainText()
        assert view.rows[0].evidence_text in raw
        dialog.technical.toggle.setFocus()
        QTest.keyClick(dialog.technical.toggle, Qt.Key.Key_Space)
        assert dialog.evidence.isVisible() and dialog.evidence.isReadOnly()
        dialog.evidence.selectAll()
        assert dialog.evidence.textCursor().selectedText()
        assert dialog.evidence.toPlainText() == raw and dialog.view is view
        QTest.keyClick(dialog.technical.toggle, Qt.Key.Key_Space)
        assert not dialog.evidence.isVisible()
        capture(dialog, f'preview-{language}-{width}')
        dialog.table.selectRow(1)
        assert dialog.view.rows[1].new_value is None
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
