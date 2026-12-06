"""Collection admission is distinct from a historical successful reading."""
import pytest
from dataclasses import replace
from PyQt6.QtWidgets import QApplication, QLabel
from i18n import set_language, apply_language
from services import collector_activation
from services.pipeline_log import pipeline_log
from test_sync_log_page import _Repository, _Cache
from test_everyday_report_context import capture
from ui.pages.activity import PagePipelineLog


@pytest.mark.parametrize('language', ['th', 'en'])
@pytest.mark.parametrize('has_previous', [False, True])
def test_closed_collection_never_promises_a_first_poll_or_current_health(monkeypatch, language, has_previous):
    app = QApplication.instance() or QApplication([])
    set_language(language)
    pipeline_log.clear()
    monkeypatch.setattr(collector_activation, 'collection_permitted', lambda: False)
    class Repo(_Repository):
        def list(self, **kwargs):
            return [replace(super().list(**kwargs)[0],
                last_success_at='2026-07-01T08:00:00+07:00' if has_previous else None)]
    view = PagePipelineLog(repository=Repo(), cache=_Cache())
    view.resize(900, 740); view.show(); apply_language(view)
    try:
        capture(view, f'collector-{language}-closed-{has_previous}')
        assert ('ยังไม่เปิดการอ่านอัตโนมัติ' if language == 'th' else 'Automatic collection is not enabled') in view.status_banner.text()
        assert not view.sync_button.isEnabled()
        text = '\n'.join(x.text() for x in view.status_rows.itemAt(0).widget().findChildren(QLabel))
        assert ('ผลอ่านเดิม' if language == 'th' else 'Previous reading') in text if has_previous else (
            'ยังไม่มีผลอ่าน' if language == 'th' else 'No reading yet') in text
        assert ('รอรอบแรก' if language == 'th' else 'Waiting for first') not in text
        assert ('ปกติ' if language == 'th' else 'Healthy') not in text
        called=[]; view.sync_requested.connect(lambda: called.append(True)); view.sync_button.click()
        assert not called
    finally:
        view.close(); app.processEvents(); pipeline_log.clear()


@pytest.mark.parametrize('language', ['th', 'en'])
def test_web_read_failure_cannot_produce_an_all_printers_ready_headline(language):
    app = QApplication.instance() or QApplication([])
    set_language(language)
    pipeline_log.clear()
    class Repo(_Repository):
        def list(self, **kwargs):
            return [replace(super().list(**kwargs)[0], connection_status='online',
                last_error='KOMI Diagnostic v1\nCode: auth_rejected\n',
                last_success_at='2026-07-01T08:00:00+07:00')]
    view = PagePipelineLog(repository=Repo(), cache=_Cache())
    try:
        assert ('ต้องตรวจสอบ 1/1' if language == 'th' else 'Needs attention on 1/1') in view.status_banner.text()
        assert ('ทุกเครื่องปกติ' if language == 'th' else 'All printers are ready') not in view.status_banner.text()
    finally:
        view.close(); app.processEvents(); pipeline_log.clear()
