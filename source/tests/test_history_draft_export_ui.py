"""Reports preview -> explicit native draft export, over disposable copies only."""

from contextlib import closing
from concurrent.futures import CancelledError
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from threading import Event, get_ident

from openpyxl import load_workbook
import pytest
from PyQt6.QtCore import QDate, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QInputDialog

import database
from i18n import set_language, apply_language
from services import historical_reconciliation_draft as draft
from services import history_preview_model as model
from test_history_preview_ui import copied as copied
from test_history_preview_ui import reports_dialog, check_copy, preview, wait_until, capture_fixture_ui
from test_historical_reconciliation_draft import wrong
from test_history_preview import VERSIONS, db, refresh_variant
from test_import_preview import fingerprint


def destination(dialog, tmp_path, monkeypatch, name=None):
    name = name or tmp_path.name + "-draft"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path.parent))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (name, True))
    return tmp_path.parent / name


def choose_files(dialog, copied, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(copied))
    dialog.copy_button.click()
    for button, path in (
        (dialog.database_button, copied / "data/baseline.sqlite3"),
        (dialog.provenance_button, copied / "baseline.json"),
    ):
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, _path=path, **k: (str(_path), "synthetic"))
        button.click()
    dialog.acknowledged.setChecked(True)
    dialog.inspect_button.click()
    wait_until(lambda: dialog.future is None)
    assert dialog.checked is not None, dialog.status.text()


def ready(dialog, copied, monkeypatch, kind="device"):
    choose_files(dialog, copied, monkeypatch)
    assert not dialog.export_button.isEnabled()
    dialog.accounts.setCurrentIndex(
        next(i for i in range(dialog.accounts.count()) if dialog.accounts.itemData(i).kind == kind)
    )
    preview(dialog)
    assert dialog.export_button.isEnabled()


@pytest.mark.parametrize("copied", VERSIONS, indirect=True)
@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("kind", ["device", "track"])
def test_reports_button_exports_the_shown_scope_and_values_without_cli(copied, tmp_path, monkeypatch, language, kind):
    set_language(language)
    wrong(copied, kind)
    source_before = fingerprint(copied)
    with reports_dialog() as (page, dialog):
        assert not dialog.export_button.isEnabled()
        ready(dialog, copied, monkeypatch, kind)
        assert [dialog.table.item(0, i).text() for i in (2, 3)] == ["9", "5"]
        assert "31/08/2026" in dialog.export_scope.text() and "01/09/2026" in dialog.export_scope.text()
        if kind == "track":
            assert "007" in dialog.export_scope.text()
        active = Path(database.get_db_path())
        active_before = active.read_bytes()
        shown = dialog.view
        out = destination(dialog, tmp_path, monkeypatch)
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        assert dialog._status_key == "exported", dialog.status.text()
        assert dialog.view is shown and dialog.draft_path.isReadOnly()
        assert dialog.draft_path.text() == str(out / "draft.xlsx") and not dialog.draft_path.isHidden()
        assert not dialog.cancel_export_button.isVisible() and dialog.export_button.isEnabled()
        doc = json.loads((out / "draft.json").read_text())
        assert [(r["old_value"], r["new_value"]) for r in doc["items"]] == [
            (r.old_value, r.new_value) for r in shown.rows
        ]
        assert not any(
            doc[k]
            for k in ("apply_allowed", "approval_evidence", "installed_origin_verified", "monetary_recalculation")
        )
        with closing(load_workbook(out / "draft.xlsx", data_only=True)) as book:
            assert [book["Changes"].cell(5, i).value for i in (8, 9, 10)] == [9, 5, -4]
            assert [book["Matched"].cell(5, i).value for i in (8, 9, 10)] == [3, 3, 0]
            if kind == "track":
                assert book["Changes"].cell(5, 5).value == "007"
        before = fingerprint(out)
        for locale in ("th", "en"):
            set_language(locale)
            apply_language(page)
            assert dialog._status_key == "exported" and fingerprint(out) == before and dialog.future is None
            assert dialog.export_button.text() == ("บันทึก Excel สำหรับตรวจทาน…" if locale == "th" else "Save review Excel…")
        capture_fixture_ui(page, dialog, f"draft-export-{dialog.checked.version}-{language}-{kind}")
        assert active.read_bytes() == active_before
    assert fingerprint(copied) == source_before


@pytest.mark.parametrize("cancel", ["parent", "name"])
def test_cancelled_destination_picker_does_not_export(copied, tmp_path, monkeypatch, cancel):
    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        shown = dialog.view
        out = destination(dialog, tmp_path, monkeypatch)
        if cancel == "parent":
            monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: "")
        else:
            monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))
        dialog.export_button.click()
        QApplication.processEvents()
        assert dialog.future is None and dialog.view is shown and not out.exists()
        assert dialog.export_button.isEnabled() and dialog._status_key == "opened"


def test_existing_destination_is_never_overwritten_and_can_retry(copied, tmp_path, monkeypatch):
    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        shown = dialog.view
        out = destination(dialog, tmp_path, monkeypatch)
        out.mkdir()
        (out / "draft.xlsx").write_bytes(b"existing document")
        before = fingerprint(out)
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        assert dialog._status_key == "draft_failed" and "ปลายทางมีอยู่แล้ว" in dialog.status.text()
        assert fingerprint(out) == before and dialog.view is shown and dialog.export_button.isEnabled()
        out2 = destination(dialog, tmp_path, monkeypatch, name=out.name + "-new")
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        assert dialog._status_key == "exported" and (out2 / "draft.xlsx").exists() and fingerprint(out) == before


@pytest.mark.parametrize("when", ["before", "during"])
def test_changed_source_requires_reload_and_cannot_publish(copied, tmp_path, monkeypatch, when):
    started, release = Event(), Event()
    original = draft.workbook_bytes

    def slow(*a, **kw):
        started.set()
        assert release.wait(20)
        return original(*a, **kw)

    def change():
        with closing(sqlite3.connect(db(copied))) as conn, conn:
            conn.execute("UPDATE daily_raw_counter_records SET closing_value=closing_value+1 WHERE device_slot=0")
        refresh_variant(copied)

    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        out = destination(dialog, tmp_path, monkeypatch)
        try:
            if when == "before":
                change()
            else:
                monkeypatch.setattr(draft, "workbook_bytes", slow)
            dialog.export_button.click()
            if when == "during":
                wait_until(started.is_set)
                change()
                release.set()
            before = fingerprint(copied)
            wait_until(lambda: dialog.future is None)
            assert dialog._status_key == "draft_reload", dialog.status.text()
            assert dialog.checked is None and dialog.view is None and not dialog.export_button.isEnabled()
            assert not out.exists() and fingerprint(copied) == before
        finally:
            release.set()


def test_export_worker_cancel_is_responsive_and_retry_works(copied, tmp_path, monkeypatch):
    started, release = Event(), Event()
    original = draft.workbook_bytes
    main = get_ident()
    ticks = []
    calls = []

    def slow(*a, **kw):
        assert get_ident() != main
        calls.append(True)
        started.set()
        assert release.wait(20)
        return original(*a, **kw)

    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        shown = dialog.view
        out = destination(dialog, tmp_path, monkeypatch)
        monkeypatch.setattr(draft, "workbook_bytes", slow)
        timer = QTimer(dialog)
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(True))
        timer.start()
        try:
            dialog.export_button.click()
            wait_until(started.is_set)
            assert not dialog.export_button.isEnabled() and not dialog.preview_button.isEnabled()
            dialog.export_draft()
            QTest.qWait(160)
            assert len(ticks) > 5 and len(calls) == 1
            assert dialog.cancel_export_button.isVisible()
            dialog.cancel_export_button.click()
            assert dialog._status_key == "export_cancelling" and not dialog.cancel_export_button.isEnabled()
            release.set()
            wait_until(lambda: dialog.future is None)
            assert dialog._status_key == "export_cancelled" and not out.exists() and dialog.view is shown
            assert dialog.export_button.isEnabled()
            monkeypatch.setattr(draft, "workbook_bytes", original)
            dialog.export_button.click()
            wait_until(lambda: dialog.future is None)
            assert dialog._status_key == "exported" and (out / "draft.xlsx").exists()
        finally:
            release.set()
            timer.stop()


def test_close_before_publication_cancels_without_orphan_output(copied, tmp_path, monkeypatch):
    started, release = Event(), Event()
    original = draft.workbook_bytes

    def slow(*a, **kw):
        started.set()
        assert release.wait(20)
        return original(*a, **kw)

    with reports_dialog() as (page, dialog):
        ready(dialog, copied, monkeypatch)
        out = destination(dialog, tmp_path, monkeypatch)
        monkeypatch.setattr(draft, "workbook_bytes", slow)
        try:
            dialog.export_button.click()
            wait_until(started.is_set)
            future = dialog.future
            dialog.close_button.click()
            QApplication.processEvents()
            release.set()
            wait_until(future.done)
            with pytest.raises(CancelledError):
                future.result()
            assert not out.exists()
            page.report_center.history_preview_action.trigger()
            QApplication.processEvents()
            assert (
                page._history_preview_dialog is not dialog
                and not page._history_preview_dialog.export_button.isEnabled()
            )
        finally:
            release.set()


def test_programmatic_selection_change_cancels_old_export(copied, tmp_path, monkeypatch):
    started, release = Event(), Event()
    original = draft.workbook_bytes

    def slow(*a, **kw):
        started.set()
        assert release.wait(20)
        return original(*a, **kw)

    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        out = destination(dialog, tmp_path, monkeypatch)
        monkeypatch.setattr(draft, "workbook_bytes", slow)
        try:
            dialog.export_button.click()
            wait_until(started.is_set)
            dialog.end_date.setDate(QDate(2026, 8, 31))
            release.set()
            wait_until(lambda: dialog.future is None)
            assert not out.exists() and dialog.view is None and not dialog.export_button.isEnabled()
            monkeypatch.setattr(draft, "workbook_bytes", original)
            preview(dialog)
            assert len(dialog.view.rows) == 1 and "31/08/2026–31/08/2026" in dialog.export_scope.text()
        finally:
            release.set()


def test_different_displayed_model_is_rejected_instead_of_silent_export(copied, tmp_path, monkeypatch):
    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        original = model.open_preview

        def altered(*a, **kw):
            view = original(*a, **kw)
            return replace(view, rows=(replace(view.rows[0], old_value=999), *view.rows[1:]))

        monkeypatch.setattr(model, "open_preview", altered)
        preview(dialog)
        assert dialog.table.item(0, 2).text() == "999"
        monkeypatch.setattr(model, "open_preview", original)
        out = destination(dialog, tmp_path, monkeypatch)
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        assert not out.exists() and dialog._status_key == "draft_reload" and dialog.view is None


def test_same_reports_access_and_copy_acknowledgement_gate(copied, tmp_path, monkeypatch):
    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        out = destination(dialog, tmp_path, monkeypatch)
        dialog.setEnabled(False)
        dialog.export_draft()
        assert dialog.future is None and not out.exists()
        dialog.setEnabled(True)
        dialog.acknowledged.setChecked(False)
        assert not dialog.export_button.isEnabled() and dialog.view is None
        dialog.export_draft()
        assert dialog.future is None and not out.exists()


def test_late_cancel_reports_success_and_preserves_published_package(copied, tmp_path, monkeypatch):
    published, release = Event(), Event()
    original = draft.export

    def slow(*a, **kw):
        result = original(*a, **kw)
        published.set()
        assert release.wait(20)
        return result

    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        out = destination(dialog, tmp_path, monkeypatch)
        monkeypatch.setattr(draft, "export", slow)
        try:
            dialog.export_button.click()
            wait_until(published.is_set)
            before = fingerprint(out)
            dialog.cancel_export_button.click()
            release.set()
            wait_until(lambda: dialog.future is None)
            assert dialog._status_key == "exported" and fingerprint(out) == before
            assert dialog.draft_path.text() == str(out / "draft.xlsx")
        finally:
            release.set()


def test_selection_change_while_preview_is_running_discards_stale_rows(copied, monkeypatch):
    started, release = Event(), Event()
    original = model.open_preview

    def slow(*a, **kw):
        started.set()
        assert release.wait(20)
        return original(*a, **kw)

    with reports_dialog() as (_page, dialog):
        check_copy(dialog, copied, monkeypatch)
        monkeypatch.setattr(model, "open_preview", slow)
        try:
            dialog.preview_button.click()
            wait_until(started.is_set)
            dialog.end_date.setDate(QDate(2026, 8, 31))
            release.set()
            wait_until(lambda: dialog.future is None)
            assert dialog.view is None and dialog.table.rowCount() == 0
            monkeypatch.setattr(model, "open_preview", original)
            preview(dialog)
            assert len(dialog.view.rows) == 1 and dialog.view.rows[0].day.isoformat() == "2026-08-31"
        finally:
            release.set()


def test_switching_printer_keeps_007_and_exports_5_and_7_separately(copied, tmp_path, monkeypatch):
    with closing(sqlite3.connect(db(copied))) as conn, conn:
        conn.execute(
            "UPDATE daily_subject_records SET delta_total=CASE device_slot WHEN 0 THEN 9 ELSE 11 END WHERE record_date='2026-08-31' AND subject_type='track'"
        )
    refresh_variant(copied)
    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch, "track")
        out0 = destination(dialog, tmp_path, monkeypatch)
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        first = fingerprint(out0)
        dialog.printers.setCurrentIndex(1)
        assert dialog.view is None and not dialog.export_button.isEnabled() and not dialog.draft_path.text()
        dialog.accounts.setCurrentIndex(
            next(i for i in range(dialog.accounts.count()) if dialog.accounts.itemData(i).kind == "track")
        )
        preview(dialog)
        assert "FIXTURE-1" in dialog.export_scope.text() and "007" in dialog.export_scope.text()
        out1 = destination(dialog, tmp_path, monkeypatch, name=out0.name + "-second")
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        for out, serial, old, new in ((out0, "FIXTURE-0", 9, 5), (out1, "FIXTURE-1", 11, 7)):
            d = json.loads((out / "draft.json").read_text())
            r = next(r for r in d["items"] if r["category"] == "changes")
            assert (r["serial"], r["subject_id"], r["old_value"], r["new_value"]) == (serial, "007", old, new)
            with closing(load_workbook(out / "draft.xlsx", data_only=True)) as book:
                assert book["Changes"].cell(5, 5).value == "007" and book["Changes"].cell(5, 9).value == new
        assert fingerprint(out0) == first


def test_destroy_during_destination_picker_cannot_export(copied, tmp_path, monkeypatch):
    from PyQt6 import sip

    with reports_dialog() as (page, dialog):
        ready(dialog, copied, monkeypatch)

        def close_picker(*a, **kw):
            dialog.close()
            QApplication.processEvents()
            if not sip.isdeleted(dialog):
                sip.delete(dialog)
            return str(tmp_path.parent)

        monkeypatch.setattr(QFileDialog, "getExistingDirectory", close_picker)
        dialog.export_draft()
        assert page._history_preview_dialog is None and dialog.future is None


@pytest.mark.parametrize("damage", ["provenance", "database"])
def test_unreadable_changed_source_requires_reload(copied, tmp_path, monkeypatch, damage):
    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        out = destination(dialog, tmp_path, monkeypatch)
        if damage == "provenance":
            (copied / "baseline.json").write_text("not a valid provenance record")
        else:
            db(copied).unlink()
        before = fingerprint(copied)
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        assert dialog._status_key == "draft_reload", dialog.status.text()
        assert dialog.view is None and dialog.checked is None and not out.exists()
        assert fingerprint(copied) == before


def test_write_denial_keeps_preview_and_never_publishes(copied, tmp_path, monkeypatch):
    def denied(*a, **kw):
        raise PermissionError("not echoed private destination")

    with reports_dialog() as (_page, dialog):
        ready(dialog, copied, monkeypatch)
        shown = dialog.view
        out = destination(dialog, tmp_path, monkeypatch)
        before = fingerprint(copied)
        monkeypatch.setattr(draft, "publish_new_directory", denied)
        dialog.export_button.click()
        wait_until(lambda: dialog.future is None)
        assert dialog._status_key == "draft_failed" and "สิทธิ์เขียน" in dialog.status.text()
        assert "private" not in dialog.status.text() and dialog.view is shown and dialog.export_button.isEnabled()
        assert not out.exists() and fingerprint(copied) == before
