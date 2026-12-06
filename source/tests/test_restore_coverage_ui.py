"""Settings restore chooser -> native default Keep, explicit choice and recheck."""
from pathlib import Path
import hashlib
import json
import os

import pytest
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton

import database
from i18n import set_language
from runtime_config import load_runtime_settings, save_runtime_database_path
from test_restore_coverage import snapshots as snapshots, independent
from ui.settings.legacy import PageSettings


def restore(monkeypatch, tmp_path, source, action="keep", during=None):
    config = tmp_path / "next.toml"
    active = Path(database.get_db_path())
    save_runtime_database_path(active, config_path=config)
    original_config = config.read_bytes()
    monkeypatch.setenv("KOMI_V53_RUNTIME_CONFIG", str(config))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(source), ""))
    saves = []
    destination = tmp_path / "chosen-separate-copy.db"

    def choose(*a, **k):
        saves.append(destination)
        return str(destination), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    warnings, information = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: information.append(a[2]))
    page = PageSettings()
    page.set_v5_embed_mode()
    page.show()
    captured = {}
    timer = QTimer()
    timer.setInterval(10)

    def respond():
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox) or box.objectName() != "restoreSnapshotReview":
            return
        timer.stop()
        captured.update(text=box.text(), informative=box.informativeText(),
                        plain=box.textFormat() == Qt.TextFormat.PlainText,
                        default=box.defaultButton().objectName(),
                        buttons={b.objectName(): b.text() for b in box.buttons()})
        evidence = os.environ.get("V53_RESTORE_COVERAGE_EVIDENCE_DIR")
        if evidence:
            folder = Path(evidence)
            folder.mkdir(parents=True, exist_ok=True)
            node = os.environ.get("PYTEST_CURRENT_TEST", tmp_path.name).split(" (", 1)[0]
            name = hashlib.sha256(node.encode()).hexdigest()[:12]
            captured["screenshot_saved"] = box.grab().save(str(folder / (name + ".png")))
            (folder / (name + ".json")).write_text(json.dumps(dict(node=node, **captured), ensure_ascii=False, indent=2), encoding="utf8")
        if during:
            during()
        if action in {"keep", "default"}:
            QTest.keyClick(box, Qt.Key.Key_Return if action == "default" else Qt.Key.Key_Escape)
        else:
            name = "restoreReviewCopy" if action == "import" else "restoreUseCopy"
            button = box.findChild(QPushButton, name)
            if button is None:
                captured["missing_button"] = name
                box.reject()
            else:
                button.click()

    timer.timeout.connect(respond)
    timer.start()
    page._btn_restore_db.click()
    timer.stop()
    assert captured and "missing_button" not in captured
    if os.environ.get("V53_RESTORE_COVERAGE_EVIDENCE_DIR"):
        assert captured["screenshot_saved"]
    return page, captured, config, original_config, destination, saves, warnings, information


@pytest.mark.parametrize("language", ("th", "en"))
@pytest.mark.parametrize("scenario", ("older", "same", "different_device", "missing", "unreadable"))
def test_native_keep_default_cancels_without_destination_or_config_changes(
    snapshots, monkeypatch, tmp_path, language, scenario
):
    from contextlib import closing
    import sqlite3

    current, older, same, _ = snapshots
    source = same if scenario == "same" else older
    if scenario == "different_device":
        source = independent(tmp_path, "FIXTURE-B")
    elif scenario == "missing":
        with closing(sqlite3.connect(source)) as conn, conn:
            for table in ("daily_raw_counter_records", "daily_meter_records", "daily_subject_records"):
                conn.execute(f"DELETE FROM {table}")
    elif scenario == "unreadable":
        source.write_bytes(b"synthetic unreadable database")
    before = current.read_bytes(), source.read_bytes()
    set_language(language)
    page, message, config, original, target, saves, warnings, _ = restore(monkeypatch, tmp_path, source)
    try:
        assert message["default"] == "restoreKeepCurrent" and message["plain"]
        assert message["buttons"]["restoreKeepCurrent"] == ("คงฐานปัจจุบัน" if language == "th" else "Keep current database")
        assert message["buttons"]["restoreReviewCopy"] == ("ตรวจผ่านนำเข้าจากสำเนา…" if language == "th" else "Review through Import a copy…")
        if scenario == "older":
            assert "02/09/2026" in message["text"] and "007" in message["text"]
            assert ("ไม่ครอบคลุม" if language == "th" else "does not cover") in message["text"]
        elif scenario == "same":
            assert ("ยังครอบคลุม" if language == "th" else "are covered") in message["text"]
        elif scenario == "unreadable":
            assert "restoreUseCopy" not in message["buttons"]
        else:
            assert ("ไม่สรุปว่าสำเนาเก่าหรือใหม่กว่า" if language == "th" else "No older/newer conclusion") in message["text"]
        assert not saves and not target.exists() and not warnings
        assert config.read_bytes() == original
        assert load_runtime_settings({}, config_path=config).db_path == current
        assert Path(database.get_db_path()) == current
        assert (current.read_bytes(), source.read_bytes()) == before
    finally:
        page.close()


@pytest.mark.parametrize("scenario", ("same", "independent", "explicit_older"))
def test_only_explicit_native_choice_creates_separate_copy_and_changes_next_path(
    snapshots, monkeypatch, tmp_path, scenario
):
    current, older, same, _ = snapshots
    source = independent(tmp_path, "FIXTURE-B") if scenario == "independent" else older if scenario == "explicit_older" else same
    before = current.read_bytes(), source.read_bytes()
    page, message, config, _, target, saves, warnings, information = restore(monkeypatch, tmp_path, source, "use")
    try:
        assert saves == [target] and target.exists() and not warnings and information
        assert load_runtime_settings({}, config_path=config).db_path == target
        assert Path(database.get_db_path()) == current
        assert (current.read_bytes(), source.read_bytes()) == before
        if scenario == "independent":
            assert "ฐานอิสระ" in message["buttons"]["restoreUseCopy"]
        if scenario == "explicit_older":
            assert "ขาดช่วง" in message["buttons"]["restoreUseCopy"]
    finally:
        page.close()


def test_import_choice_opens_existing_inactive_copy_dialog_without_selecting_database(snapshots, monkeypatch, tmp_path):
    current, older, _, _ = snapshots
    from ui.copy_import import CopyImportDialog

    page, _, config, original, target, saves, warnings, _ = restore(monkeypatch, tmp_path, older, "import")
    try:
        assert isinstance(page._restore_copy_review, CopyImportDialog)
        assert page._restore_copy_review.isVisible()
        assert config.read_bytes() == original and not saves and not target.exists() and not warnings
        assert Path(database.get_db_path()) == current
        page._restore_copy_review.close()
    finally:
        page.close()


def test_enter_uses_keep_default_without_changing_pending_configuration(snapshots, monkeypatch, tmp_path):
    current, older, _, _ = snapshots
    page, message, config, original, target, saves, warnings, _ = restore(monkeypatch, tmp_path, older, "default")
    try:
        assert message["default"] == "restoreKeepCurrent"
        assert config.read_bytes() == original and not saves and not target.exists() and not warnings
        assert Path(database.get_db_path()) == current
    finally:
        page.close()


def test_new_current_commit_while_review_is_open_keeps_config_and_created_copy_inactive(snapshots, monkeypatch, tmp_path):
    current, older, _, writer = snapshots
    before_source = older.read_bytes()
    page, _, config, original, target, _, warnings, information = restore(
        monkeypatch, tmp_path, older, "use", during=lambda: writer.interval(3, 10, 12))
    try:
        assert target.exists() and warnings and not information
        assert config.read_bytes() == original
        assert load_runtime_settings({}, config_path=config).db_path == current
        assert older.read_bytes() == before_source and Path(database.get_db_path()) == current
    finally:
        page.close()
