"""Reports administrator menu -> real review/new inactive staging, no CLI."""

from contextlib import contextmanager, closing
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import ast
import subprocess
from threading import Event, get_ident
from time import monotonic

import pytest
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QLabel, QPushButton, QTextBrowser

import database
from i18n import apply_language, set_language
from services import copy_import as service, copy_import_model as model
from services.import_preview import PreviewBlocked
from test_historical_upgrade_baselines import baseline
from test_import_preview import fingerprint, add_reference
from test_history_preview import refresh_variant
from ui.reports.page import PageHistoryV5

VERSIONS = ("5.2.4", "5.2.12", "5.2.17")


def wait_until(predicate, seconds=30):
    deadline = monotonic() + seconds
    while not predicate() and monotonic() < deadline:
        QTest.qWait(15)
    assert predicate()


@pytest.fixture
def old(request, tmp_path):
    root = tmp_path / "sanitized-source"
    baseline.generate(root, getattr(request, "param", "5.2.17"))
    return root


@contextmanager
def dialog():
    page = PageHistoryV5(staged=True)
    page.resize(1280, 800)
    page.show()
    page.report_center.copy_import_action.trigger()
    QApplication.processEvents()
    view = page._copy_import_dialog
    try:
        yield page, view
    finally:
        wait_until(lambda: view.future is None or view.closed)
        page.shutdown_report_loading()
        page.close()
        QApplication.processEvents()


def check(view, old, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(old))
    view.copy_button.click()
    view.acknowledged.setChecked(True)
    view.inspect_button.click()
    wait_until(lambda: view.future is None)


def destination(view, tmp_path, monkeypatch, name=None):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path.parent))
    view.parent_button.click()
    view.folder_name.setText(name or tmp_path.name + "-ui-staging")
    path = Path(view.destination_path.text())
    view.validate_button.click()
    wait_until(lambda: view.future is None)
    return path


def screenshot(view, name):
    dest = os.environ.get("V53_COPY_IMPORT_UI_EVIDENCE_DIR")
    if dest:
        from config import build_qss
        from ui.styles.typography import configure_application_font

        app = QApplication.instance()
        configure_application_font(app)
        app.setStyleSheet(build_qss())
        QApplication.processEvents()
        QTest.qWait(30)
        folder = Path(dest)
        folder.mkdir(parents=True, exist_ok=True)
        assert view.grab().save(str(folder / (name + ".png")))
        (folder / (name + ".json")).write_text(
            json.dumps(
                {
                    "scope": "Native Qt offscreen synthetic fixture; not installed UAT",
                    "version": view.review.plan.provenance[0] if view.review and view.review.plan else None,
                    "phase": view.phase,
                    "database_activated": False,
                    "collector_started": False,
                },
                indent=2,
            )
            + "\n"
        )


def test_reports_menu_opens_separate_operator_dialog_and_preserves_history_preview():
    page = PageHistoryV5(staged=True)
    page.show()
    menu = page.report_center.report_tools_menu

    def choose():
        page.report_center.copy_import_action.trigger()
        menu.close()

    try:
        QTimer.singleShot(30, choose)
        QTest.mouseClick(page.report_center.report_tools_button, Qt.MouseButton.LeftButton)
        wait_until(lambda: page._copy_import_dialog is not None)
        view = page._copy_import_dialog
        assert view.isVisible() and not view.create_button.isEnabled() and not view.confirmed.isChecked()
        assert view.inventory_model.rowCount() == 0 and view.details.isReadOnly()
        assert not view.findChildren(QTextBrowser)
        labels = [b.text().lower() for b in view.findChildren(QPushButton)]
        assert not any(x in ("activate", "cutover", "เปิดใช้ฐาน", "ติดตั้ง") for x in labels)
        page.report_center.copy_import_action.trigger()
        assert page._copy_import_dialog is view
        page.report_center.history_preview_action.trigger()
        assert page._history_preview_dialog is not view
        assert not page._history_preview_dialog.preview_button.isEnabled()
        view.close()
        wait_until(lambda: page._copy_import_dialog is None)
        page.report_center.copy_import_action.trigger()
        assert page._copy_import_dialog.review is None
    finally:
        page.shutdown_report_loading()
        page.close()


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
@pytest.mark.parametrize("language", ("th", "en"))
def test_native_import_three_versions_keeps_source_active_db_and_existing_migration(
    old, tmp_path, monkeypatch, language
):
    set_language(language)
    before = fingerprint(old)
    active = Path(database.get_db_path())
    active_bytes = active.read_bytes()
    contract = service.schema_contract()
    main_thread = get_ident()
    calls = []
    original_upgrade = service._upgrade

    def upgrade(work):
        calls.append(get_ident())
        return original_upgrade(work)

    monkeypatch.setattr(service, "_upgrade", upgrade)
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        assert view.review.plan.provenance[0] in VERSIONS and not view.create_button.isEnabled()
        assert view.review.rows and all(r.state == "checked" for r in view.review.rows)
        assert view.review.unresolved_links == 4 and "4" in view.details.toPlainText()
        assert not view.source_panel.isVisible() and view.destination_panel.isVisible()
        assert calls == [] and fingerprint(old) == before
        target = destination(view, tmp_path, monkeypatch)
        assert view.destination == target and not target.exists() and not view.create_button.isEnabled()
        view.confirmed.setChecked(True)
        assert view.create_button.isEnabled()

        def forbidden(*a, **k):
            pytest.fail("UI rebound or initialized effective database")

        with monkeypatch.context() as patch:
            patch.setattr(database, "init_db", forbidden)
            patch.setattr(database, "set_db_path", forbidden)
            view.create_button.click()
            wait_until(lambda: view.future is None)
        assert view.phase == "created", view.status.text()
        assert calls and calls[0] != main_thread and len(calls) == 1
        result = service.inspect_staging(target)
        assert result["source_version"] in VERSIONS and result["target_schema"] == 35
        assert not any(
            result[k]
            for k in ("database_activated", "collector_started", "history_apply_allowed", "activation_allowed")
        )
        assert result["all_original_rows_retained"] and result["unresolved_imported_links"] == 4
        assert view.font().families()[0] == "Prompt"
        assert not view.create_button.isEnabled() and not view.confirmed.isChecked()
        assert str(target) in view.details.toPlainText()
        retained = fingerprint(target)
        view.create_button.click()
        QTest.qWait(50)
        assert len(calls) == 1 and fingerprint(target) == retained
        screenshot(view, f"import-{result['source_version']}-{language}")
        assert view.height() <= 820
    assert (
        service.schema_contract() == contract
        and database.get_db_path() == active
        and active.read_bytes() == active_bytes
    )
    assert fingerprint(old) == before


@pytest.mark.parametrize(
    "damage", ("missing_imported", "changed_imported", "missing_archive", "credential", "installed", "wrong_version")
)
def test_failed_review_displays_missing_and_blocks_creation_without_guessing_version(
    old, tmp_path, monkeypatch, damage
):
    if damage in ("missing_imported", "changed_imported"):
        leaf = next((old / "data/imported").rglob("*.csv"))
        if damage == "missing_imported":
            leaf.unlink()
        else:
            leaf.write_bytes(b"changed synthetic input")
    elif damage == "missing_archive":
        add_reference(old).unlink()
    elif damage == "credential":
        with closing(sqlite3.connect(old / "data/baseline.sqlite3")) as conn, conn:
            conn.execute("UPDATE devices SET password='SYNTHETIC_SECRET_SENTINEL' WHERE slot=0")
    else:
        p = old / "baseline.json"
        r = json.loads(p.read_text())
        r["kind" if damage == "installed" else "version"] = "installed-release" if damage == "installed" else "5.2.4"
        p.write_text(json.dumps(r))
    before = fingerprint(old)
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        assert view.review is None or view.review.plan is None
        assert view.phase in ("held", "error") and not view.create_button.isEnabled()
        assert "5.2.17" not in view.summary.text() and "SYNTHETIC_SECRET_SENTINEL" not in view.details.toPlainText()
        if damage in ("missing_imported", "changed_imported", "missing_archive"):
            rows = [r for r in view.review.rows if r.state == "missing_or_changed"]
            assert rows and any("imported" in r.path or "archives" in r.path for r in rows)
            if damage != "changed_imported":
                assert any(r.size is None for r in rows)
                row = next(i for i, r in enumerate(view.review.rows) if r.size is None)
                assert view.inventory_model.data(view.inventory_model.index(row, 1)) == "—"
        view.confirmed.setChecked(True)
        view.create_button.click()
        assert view.receipt is None
    assert fingerprint(old) == before


@pytest.mark.parametrize("kind", ("exists", "active", "source", "escape"))
def test_destination_errors_are_recoverable_by_choosing_a_new_separate_name(old, tmp_path, monkeypatch, kind):
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        if kind == "exists":
            folder = tmp_path.with_name(tmp_path.name + "-exists")
            folder.mkdir()
            (folder / "keep").write_text("keep")
            parent, name = folder.parent, folder.name
        elif kind == "active":
            parent, name = tmp_path, "new"
        elif kind == "source":
            parent, name = old, "new"
        else:
            parent, name = tmp_path.parent, "../outside"
        view.parent_path.setText(str(parent))
        view.folder_name.setText(name)
        view.validate_button.click()
        wait_until(lambda: view.future is None)
        assert view.phase == "error" and view.destination is None and not view.create_button.isEnabled()
        assert view.review.plan is not None
        if kind == "exists":
            assert (folder / "keep").read_text() == "keep"
        target = destination(view, tmp_path, monkeypatch)
        assert view.phase == "ready" and view.destination == target and not target.exists()


@pytest.mark.parametrize("language", ("th", "en"))
def test_original_overlap_explains_safe_destination_and_preserves_diagnostics(old, tmp_path, monkeypatch, language):
    set_language(language)
    before = fingerprint(old)
    with dialog() as (page, view):
        check(view, old, monkeypatch)
        saved = view.review
        view.parent_path.setText(str(old))
        view.folder_name.setText("blocked-original-child")
        view.validate_button.click()
        wait_until(lambda: view.future is None)
        assert view.error_code == "staging_destination_overlaps_protected_data"
        expected = "ต้นฉบับ" if language == "th" else "original source"
        assert expected in view.status.text()
        assert view.review is saved and view.details.isVisible() and view.inventory.isVisible()
        assert view.status.textFormat() == Qt.TextFormat.PlainText
        assert not view.create_button.isEnabled() and not (old / "blocked-original-child").exists()
        screenshot(view, "original-overlap-" + language)
        for locale in ("en", "th"):
            set_language(locale)
            apply_language(page)
            assert ("original source" if locale == "en" else "ต้นฉบับ") in view.status.text()
            assert view.review is saved and view.destination is None
        assert destination(view, tmp_path, monkeypatch).name
        assert view.phase == "ready" and not view.create_button.isEnabled()
    assert fingerprint(old) == before


@pytest.mark.parametrize("language", ("th", "en"))
def test_real_legacy_recovery_refusal_has_native_guidance_without_new_recovery_action(
    old, tmp_path, monkeypatch, language
):
    # The production UI has no recover-of-recovery button. Exercise the actual
    # refusal first, then its existing native error renderer; do not invent a
    # new action or turn this presentation contract into a recovery adapter.
    staged = tmp_path.with_name(tmp_path.name + "-ready")
    recovered = tmp_path.with_name(tmp_path.name + "-recovered")
    service.stage_copy(service.preview_copy(
        service.CopySelection(old, "data/baseline.sqlite3", "baseline.json"), acknowledged=True
    ), staged, confirmed=True)
    service.recover_source_copy(staged, recovered, confirmed=True)
    owner_path = recovered / "owner.json"
    owner = json.loads(owner_path.read_text())
    del owner["original_source_root"]
    owner_path.write_text(json.dumps(owner))
    before, recovered_before = fingerprint(old), fingerprint(recovered)
    target = tmp_path.with_name(tmp_path.name + "-must-stay-absent")
    with pytest.raises(PreviewBlocked) as error:
        service.recover_source_copy(recovered, target, confirmed=True)
    assert str(error.value) == "recovery_original_source_boundary_unverified"
    assert service.inspect_staging(recovered)["status"] == "staged_ready"
    set_language(language)
    with dialog() as (page, view):
        check(view, old, monkeypatch)
        saved = view.review
        view.set_error(str(error.value))
        view.update_controls()
        text = view.status.text()
        assert ("หลักฐานขอบเขตต้นฉบับ" if language == "th" else "original-source boundary evidence") in text
        assert ("ชุดนำเข้าเดิมที่ตรวจแล้ว" if language == "th" else "original checked staging package") in text
        assert ("เปิดตรวจ" if language == "th" else "Diagnostic viewing") in text
        assert view.review is saved and view.inventory.isVisible() and view.details.isVisible()
        assert not view.create_button.isEnabled()
        screenshot(view, "missing-original-boundary-" + language)
        for locale in ("en", "th"):
            set_language(locale)
            apply_language(page)
            assert ("original-source boundary evidence" if locale == "en" else "หลักฐานขอบเขตต้นฉบับ") in view.status.text()
    assert fingerprint(old) == before and fingerprint(recovered) == recovered_before and not target.exists()


def test_source_mutated_after_confirmation_is_rejected_by_real_service(old, tmp_path, monkeypatch):
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        target = destination(view, tmp_path, monkeypatch)
        view.confirmed.setChecked(True)
        p = old / "baseline.json"
        p.write_text(p.read_text() + " ")
        before = fingerprint(old)
        view.create_button.click()
        wait_until(lambda: view.future is None)
        assert view.phase == "error" and view.error_code == "source_changed_since_review"
        assert not target.exists() and view.receipt is None and not view.confirmed.isChecked()
        assert fingerprint(old) == before


@pytest.mark.parametrize("operation", ("review", "create"))
def test_real_workers_keep_event_loop_alive_and_prevent_duplicate_submission(old, tmp_path, monkeypatch, operation):
    entered, release = Event(), Event()
    threads = []
    main = get_ident()
    module = model if operation == "review" else service
    name = "inspect_copy" if operation == "review" else "stage_copy"
    original = getattr(module, name)

    def delayed(*a, **k):
        threads.append(get_ident())
        entered.set()
        assert release.wait(10)
        return original(*a, **k)

    with dialog() as (_, view):
        if operation == "create":
            check(view, old, monkeypatch)
            target = destination(view, tmp_path, monkeypatch)
            view.confirmed.setChecked(True)
        else:
            view.root_path.setText(str(old))
            view.acknowledged.setChecked(True)
        monkeypatch.setattr(module, name, delayed)
        ticks = []
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start()
        button = view.inspect_button if operation == "review" else view.create_button
        try:
            button.click()
            wait_until(entered.is_set)
            button.click()
            QTest.qWait(80)
            assert len(ticks) >= 3 and threads == [threads[0]] and threads[0] != main
            assert view.progress.isVisible() and not button.isEnabled()
            if operation == "create":
                view.close()
                assert not view.closed and view.isVisible() and not target.exists()
        finally:
            release.set()
            timer.stop()
        wait_until(lambda: view.future is None)
        assert view.phase == ("reviewed" if operation == "review" else "created"), view.status.text()


def test_failed_migration_shows_actionable_error_and_leaves_destination_absent(old, tmp_path, monkeypatch):
    def fail(*a):
        raise PreviewBlocked("staging_upgrade_failed")

    with dialog() as (_, view):
        check(view, old, monkeypatch)
        target = destination(view, tmp_path, monkeypatch)
        view.confirmed.setChecked(True)
        monkeypatch.setattr(service, "_upgrade", fail)
        view.create_button.click()
        wait_until(lambda: view.future is None)
        assert view.phase == "error" and "อัปเกรด" in view.status.text()
        assert view.destination is None and not target.exists()
        assert not list(target.parent.glob(service.PREFIX + "*"))


def test_locale_changes_do_not_reread_or_mutate_checked_data(old, tmp_path, monkeypatch):
    with dialog() as (page, view):
        check(view, old, monkeypatch)
        destination(view, tmp_path, monkeypatch)
        before = view.review
        rows = view.inventory_model.rows
        source = fingerprint(old)
        monkeypatch.setattr(model, "inspect_copy", lambda *a, **k: pytest.fail("Locale read source"))
        for language in ("en", "th", "en"):
            set_language(language)
            apply_language(page)
            assert view.review is before and view.inventory_model.rows == rows
            assert view.windowTitle() == (
                "Import a copy · Separate test package" if language == "en" else "นำเข้าจากสำเนา · ชุดทดสอบแยก"
            )
        assert fingerprint(old) == source


def test_metadata_and_html_looking_names_remain_inert_plain_text(old, tmp_path, monkeypatch):
    def forbidden(*a, **k):
        pytest.fail("UI attempted rich/external content")

    monkeypatch.setattr(QDesktopServices, "openUrl", forbidden)
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        # Presentation-only derivative of a real checked model; never used to
        # admit a different source or to create a filesystem path.
        attack = '<img src="file:///does-not-exist"><a href="https://invalid.example">unsafe</a>'
        row = replace(view.review.rows[0], path=attack)
        view.inventory_model.replace((row,))
        assert view.inventory_model.data(view.inventory_model.index(0, 0)) == attack
        assert view.inventory_model.data(view.inventory_model.index(0, 0), Qt.ItemDataRole.ToolTipRole) is None
        assert all(label.textFormat() == Qt.TextFormat.PlainText for label in view.findChildren(QLabel))
        assert not view.findChildren(QTextBrowser)


def test_changing_source_or_destination_clears_previous_confirmation(old, tmp_path, monkeypatch):
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        destination(view, tmp_path, monkeypatch)
        view.confirmed.setChecked(True)
        view.folder_name.setText(tmp_path.name + "-different")
        assert view.destination is None and not view.confirmed.isChecked() and not view.create_button.isEnabled()
        view.change_copy_button.click()
        assert view.review is None and view.inventory_model.rowCount() == 0 and view.source_panel.isVisible()


def test_frozen_adapter_still_fails_closed_through_ui(old, tmp_path, monkeypatch):
    import sys

    with dialog() as (_, view):
        check(view, old, monkeypatch)
        target = destination(view, tmp_path, monkeypatch)
        view.confirmed.setChecked(True)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        view.create_button.click()
        wait_until(lambda: view.future is None)
        assert view.phase == "error" and view.error_code == "source_migration_runner_unavailable"
        assert not target.exists()


@pytest.mark.parametrize("language", ("th", "en"))
def test_creation_keeps_service_optional_evidence_warnings_visible(old, tmp_path, monkeypatch, language):
    set_language(language)
    with closing(sqlite3.connect(old / "data/baseline.sqlite3")) as conn, conn:
        conn.execute("DELETE FROM daily_raw_counter_records")
    refresh_variant(old)
    extra = old / "data/archives/unreferenced.txt"
    extra.parent.mkdir(exist_ok=True)
    extra.write_text("synthetic inventory only")
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        destination(view, tmp_path, monkeypatch)
        view.confirmed.setChecked(True)
        view.create_button.click()
        wait_until(lambda: view.future is None)
        assert view.phase == "created"
        assert "raw_counter_history_missing_no_reconstruction" in view.receipt["review_items"]
        assert ("ประวัติตัวนับดิบขาด" if language == "th" else "Raw counter history is missing") in view.details.toPlainText()
        assert ("เก็บเฉพาะรายการตรวจ" if language == "th" else "inventory-only") in view.details.toPlainText()
        assert ("ตรวจสำเนาหรือ archive เดิม" if language == "th" else "Check the original copy or archive") in view.details.toPlainText()


@pytest.mark.parametrize("field", ("activation_allowed", "all_original_rows_retained"))
def test_incomplete_success_contract_is_never_presented_as_a_created_package(old, tmp_path, monkeypatch, field):
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        target = destination(view, tmp_path, monkeypatch)
        fake = {"status": "staged_ready", "database_activated": False, "collector_started": False}
        if field == "all_original_rows_retained":
            fake[field] = False
        monkeypatch.setattr(service, "stage_copy", lambda *a, **k: fake)
        view.confirmed.setChecked(True)
        view.create_button.click()
        wait_until(lambda: view.future is None)
        assert view.phase == "error" and view.receipt is None and not target.exists()


@pytest.mark.parametrize("action", ("source_change", "close"))
def test_stale_or_closed_inspection_does_not_restore_a_previous_plan(old, tmp_path, monkeypatch, action):
    entered, release = Event(), Event()
    original = model.inspect_copy

    def delayed(*a, **k):
        entered.set()
        assert release.wait(10)
        return original(*a, **k)

    with dialog() as (_, view):
        view.root_path.setText(str(old))
        view.acknowledged.setChecked(True)
        monkeypatch.setattr(model, "inspect_copy", delayed)
        view.inspect_button.click()
        wait_until(entered.is_set)
        future = view.future
        try:
            if action == "source_change":
                view.root_path.setText(str(tmp_path / "another-copy"))
            else:
                view.close()
        finally:
            release.set()
        wait_until(future.done)
        if action == "source_change":
            wait_until(lambda: view.future is None)
            assert view.review is None and not view.create_button.isEnabled()
        else:
            assert view.closed


def test_destination_created_after_validation_is_preserved(old, tmp_path, monkeypatch):
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        target = destination(view, tmp_path, monkeypatch)
        view.confirmed.setChecked(True)
        target.mkdir()
        (target / "keep.txt").write_text("keep")
        view.create_button.click()
        wait_until(lambda: view.future is None)
        assert view.phase == "error" and view.error_code == "staging_destination_exists"
        assert (target / "keep.txt").read_text() == "keep" and view.receipt is None


def test_zero_file_size_is_distinct_from_missing_and_large_inventory_is_virtual(old, monkeypatch):
    with dialog() as (_, view):
        check(view, old, monkeypatch)
        rows = (
            model.InventoryRow("zero.csv", 0, "checked"),
            model.InventoryRow("missing.csv", None, "missing_or_changed"),
        )
        view.inventory_model.replace(rows)
        assert view.inventory_model.data(view.inventory_model.index(0, 1)) == "0"
        assert view.inventory_model.data(view.inventory_model.index(1, 1)) == "—"
        many = tuple(model.InventoryRow(f"synthetic/{i:05d}.csv", i, "checked") for i in range(10000))
        view.inventory_model.replace(many)
        ticks = []
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start()
        QTest.qWait(70)
        timer.stop()
        assert len(ticks) >= 3 and view.inventory_model.rowCount() == 10000
        assert view.inventory_model.data(view.inventory_model.index(9999, 0)) == "synthetic/09999.csv"


def test_migration_backup_retention_and_publication_are_the_verified_existing_path():
    # Blob from service at remote7336f60b (local2875a380 has identical bytes).
    root = Path(__file__).resolve().parents[2]
    original = subprocess.check_output(
        ["git", "cat-file", "blob", "33c9a9fa564f0ad8bc9ca98a25794127dfd9f6e7"], cwd=root
    ).decode("utf8")
    current = (root / "source/services/copy_import.py").read_text(encoding="utf8")

    def functions(text):
        tree = ast.parse(text)
        # The single additional worker field binds the already copied bytes.
        # All migration, backup, retention and publication statements stay exact.
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for i in reversed(range(len(node.keys))):
                    if isinstance(node.keys[i], ast.Constant) and node.keys[i].value == "database_sha256":
                        assert ast.unparse(node.values[i]) == "hashlib.sha256((work / 'data/database.sqlite3').read_bytes()).hexdigest()"
                        del node.keys[i]
                        del node.values[i]
        return {
            f.name: ast.dump(f, include_attributes=False)
            for f in tree.body
            if isinstance(f, ast.FunctionDef)
        }

    old, now = functions(original), functions(current)
    for name in (
        "stage_copy",
        "_upgrade",
        "recover_source_copy",
        "schema_contract",
        "verify_retention",
        "seal_database",
        "publish_new_directory",
        "_new_destination",
    ):
        assert now[name] == old[name], name
