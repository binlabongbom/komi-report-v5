"""Administrator copy import keeps decisions readable and exact proof optional."""
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from i18n import apply_language, set_language
from test_copy_import_ui import old as old, dialog, check
from test_import_preview import fingerprint
from test_everyday_report_context import capture


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('width', [800, 1040])
def test_copy_review_uses_readable_summary_and_collapsible_exact_evidence(old, monkeypatch, language, width):
    set_language(language)
    original = fingerprint(old)
    with dialog() as (_, view):
        view.resize(width, 780)
        check(view, old, monkeypatch)
        capture(view, f'import-{language}-{width}-review')
        assert not view.status.visibleRegion().isEmpty()
        raw = view.details.toPlainText()
        assert 'Source ref:' in raw and 'Snapshot SHA-256:' in raw
        assert not view.details.isVisible()
        assert view.review_notes.isVisible()
        assert str(view.review.unresolved_links) in view.review_notes.text()
        assert 'Source ref:' not in view.review_notes.text()
        assert view.details.isReadOnly()
        assert not view.create_button.isEnabled()
        view.technical.toggle.setFocus()
        QTest.keyClick(view.technical.toggle, Qt.Key.Key_Space)
        assert view.details.isVisible() and view.technical.text == raw
        for locale in ('en', 'th'):
            set_language(locale); apply_language(view)
            assert view.details.isVisible()
            assert view.review.plan is not None
        view.technical.copy_evidence()
        from PyQt6.QtWidgets import QApplication
        assert QApplication.clipboard().text() == view.details.toPlainText()
        QTest.keyClick(view.technical.toggle, Qt.Key.Key_Space)
        assert not view.details.isVisible()
        assert view.width() == width
        view.technical.toggle.setFocus()
        for _ in range(12):
            if view.folder_name.hasFocus():
                break
            QTest.keyClick(view.focusWidget(), Qt.Key.Key_Tab)
        assert view.folder_name.hasFocus()
        viewport = view.body_scroll.viewport()
        assert viewport.rect().contains(view.folder_name.mapTo(viewport, view.folder_name.rect().center()))
        assert view.body_scroll.horizontalScrollBar().maximum() == 0
    assert fingerprint(old) == original
