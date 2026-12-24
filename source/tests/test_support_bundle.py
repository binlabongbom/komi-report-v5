"""ข้อมูลจำลองทุกชุด ตรวจ ZIP จริง รวมไฟล์ SQLite ที่อยู่ด้านใน."""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QLineEdit, QPushButton
from test_subject_history import _reading

from database import get_db_path
from services import raw_meter_archive as raw
from services import support_bundle as bundle
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.runtime_snapshots import RuntimeSnapshotStore
from services.web_observations import WebObservationStore

NOW = datetime(2026, 10, 18, 10, 5, tzinfo=UTC)
SECRET = "NO_EXPORTED_VALUE_93"
ISSUE = bundle.Issue("รายงานยอด", "เปิดรายงานแล้วพบช่องว่าง\npassword = " + SECRET, "แสดงยอด", NOW)


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".cache").mkdir()
    path = Path(get_db_path())
    logs = tmp_path / "testlogs"
    logs.mkdir()
    DeviceConfigRepository().replace_all([
        DeviceConfig(0, "Synthetic", "192.0.2.10", serial="TEST-SERIAL", model="Test 123")])
    reading = _reading(24, collected_at=NOW, subject_id=SECRET)
    journal = WebObservationStore()
    event = journal.record(0, reading, serial="TEST-SERIAL", printer_name="Synthetic", at=NOW)
    store = RuntimeSnapshotStore()
    store.update(0, reading, serial="TEST-SERIAL")
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT OR REPLACE INTO settings VALUES ('billing_day','8')")
        db.execute("INSERT OR REPLACE INTO settings VALUES ('test_api_key',?)", (SECRET,))
        db.execute("UPDATE devices SET credential_ref=?,last_error=? WHERE slot=0", (SECRET, SECRET))
        db.execute("""INSERT OR REPLACE INTO v52_runtime_state(singleton_id,company_name,installation_id,updated_at)
                      VALUES(1,'Demo Business','install-001',?)""", (NOW.isoformat(),))
        db.execute("CREATE TABLE auth_private(value TEXT)")
        db.execute("INSERT INTO auth_private VALUES (?)", (SECRET,))
        db.execute("""INSERT INTO daily_raw_counter_records(device_slot,record_date,canonical_field,label,
                      opening_value,closing_value,delta_value,created_at,updated_at,device_serial_snapshot)
                      VALUES(0,?,'counter.total.total',?,10,12,2,?,?,'TEST-SERIAL')""",
                   (NOW.date().isoformat(), SECRET, NOW.isoformat(), NOW.isoformat()))
        db.execute("INSERT INTO web_observation_receipts VALUES(?,?,?)", (SECRET, event["id"], NOW.isoformat()))
        db.execute("INSERT INTO reader_jobs VALUES('job','boot',?,0,?,?,?,1,'complete',?,?)",
                   (SECRET, SECRET, SECRET, NOW.isoformat(), event["id"], SECRET))
        db.commit()
    lines = [dict(timestamp=NOW.isoformat(), level="INFO", event="update_wait", operation="peer_not_ready",
                  message=SECRET, request_id=SECRET, exception=SECRET),
             dict(timestamp=NOW.isoformat(), level="ERROR", event=SECRET, operation=SECRET, message=SECRET),
             dict(timestamp=(NOW - timedelta(minutes=31)).isoformat(), event="poll_finished", operation="device_read")]
    (logs / "app-20261017.jsonl").write_text("\n".join(json.dumps(row) for row in lines), encoding="utf-8")
    (logs / "credentials.txt").write_text(SECRET, encoding="utf-8")
    return path, logs, store


def contents(preview):
    with ZipFile(io.BytesIO(preview.data)) as z:
        assert z.testzip() is None
        result = {key: z.read(key) for key in z.namelist()}
    assert {k: len(data) for k, data in result.items()} == dict(preview.files)
    manifest = json.loads(result["manifest.json"])
    assert set(result) == {"manifest.json", *(x["path"] for x in manifest["files"])}
    for item in manifest["files"]:
        assert item["bytes"] == len(result[item["path"]])
        assert item["sha256"] == hashlib.sha256(result[item["path"]]).hexdigest()
    assert all(SECRET.encode() not in data for data in result.values())
    return result, manifest


def test_include_only_selected_evidence_no_auth_no_phantom_raw(sample, tmp_path):
    db, logs, _ = sample
    preview = bundle.prepare(db, logs, ISSUE, bundle.Choices(), now=NOW)
    files, manifest = contents(preview)
    assert set(files) == {"issue.txt", "timeline.json", "manifest.json", "environment.json"}
    assert b"[removed]" in files["issue.txt"] and "รายงาน".encode() in files["issue.txt"]
    assert manifest["original_online_export"] == "unavailable"
    assert set(manifest["excluded"]) == {"originals", "identifiers", "screens", "counters", "snapshot"}
    assert b"Demo Business" not in files["environment.json"] and b"install-001" not in files["environment.json"]
    activity = json.loads(files["timeline.json"])
    assert {e["event"] for e in activity} == {"ack", "job_created", "unclassified", "update_wait"}
    assert {e.get("operation") for e in activity} == {None, "peer_not_ready"}
    downloads = tmp_path / "Downloads"
    first = bundle.save(preview, downloads)
    assert first.read_bytes() == preview.data and list(downloads.iterdir()) == [first]
    assert first != bundle.save(preview, downloads)


def test_sqlite_snapshot_committed_consistent_filtered_with_pending_write(sample):
    db, logs, store = sample
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE settings SET value='5' WHERE key='billing_day'")
        preview = bundle.prepare(db, logs, ISSUE, bundle.Choices(counters=True, snapshot=True, identifiers=True),
                                 now=NOW, snapshots={0: store.get(0)})
        assert writer.in_transaction
        writer.rollback()
    data, manifest = contents(preview)
    env = json.loads(data["environment.json"])
    assert env["company_name"] == "Demo Business" and env["installation_id"] == "install-001"
    assert env["settings"]["billing_day"] == 8 and env["devices"][0]["model"] == "Test 123"
    assert manifest["snapshot_completed_at"]
    rows = json.loads(data["counters.json"])
    assert len(rows) == 2 and {row["source"] for row in rows} == {"web_observations", "runtime_snapshots"}
    assert b"alice" not in data["counters.json"]
    for row in rows:
        assert row["collected_at"] == NOW.isoformat() and row["selection"] == "incident_window"
        assert {r["value"] for r in row["counters"]} == {12, 24}
        assert {r["alias"] for r in row["counters"]} == {1}
    with closing(sqlite3.connect(":memory:")) as clean:
        clean.deserialize(data["snapshot.sqlite3"])
        assert clean.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert {r[0] for r in clean.execute("SELECT name FROM sqlite_schema WHERE type='table'")} == {
            "settings", "devices", "daily_raw_counter_records"}
        assert clean.execute("SELECT value FROM settings WHERE key='billing_day'").fetchone() == (8,)
        assert clean.execute("SELECT device_slot,delta_value FROM daily_raw_counter_records").fetchone() == (1, 2)


def test_original_is_opt_in_unmodified_and_sha_bound(sample):
    db, logs, _ = sample
    device = SimpleNamespace(slot=0, host="printer.example")
    txt = b"Account Name\tTotal\r\nSynthetic Name\t42\r\n"
    raw._write(db, device, "TEST-SERIAL", "Test 123", "Track", txt, NOW)
    key, info = raw.available(db)[0]
    data, m = contents(bundle.prepare(db, logs, ISSUE, bundle.Choices(), now=NOW))
    assert m["original_online_export"] == "excluded" and not any(p.startswith("originals/") for p in data)
    for digest, expected in (("0"*64, False), (info["sha256"], True)):
        choices = bundle.Choices(logs=False, originals=((key, digest),))
        data, m = contents(bundle.prepare(db, logs, ISSUE, choices, now=NOW))
        assert "timeline.json" not in data
        assert [v for k, v in data.items() if k.startswith("originals/")] == ([txt] if expected else [])
        assert m["original_online_export"] == ("included" if expected else "unavailable")
    # ถ้าไม่มีการดาวน์โหลดในชั่วโมงที่เกิดอาการ ต้องไม่เอาชั่วโมงอื่นมาแทน
    other = bundle.Issue("Original", "Checking a different hour", when=NOW+timedelta(hours=1))
    data, m = contents(bundle.prepare(db, logs, other, bundle.Choices(), now=NOW))
    assert m["original_online_export"] == "unavailable"
    assert "original/no_txt_in_incident_hour" in m["unavailable"]
    assert not any(k.startswith("originals/") for k in data)


def test_no_cross_device_data_or_multiline_secret(sample):
    db, logs, store = sample
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE devices SET serial='NEW-UNIT' WHERE slot=0")
        conn.commit()
    issue = bundle.Issue("No data", "password:\n" + SECRET, "Private-Key: " + SECRET)
    data, m = contents(bundle.prepare(db, logs, issue, bundle.Choices(counters=True, snapshot=True),
                                      snapshots={0: store.get(0)}, now=NOW))
    assert "counters.json" not in data
    assert "web_observations/unavailable" in m["unavailable"]
    assert "ram/1/unknown_time_or_device" in m["unavailable"]
    assert "snapshot/no_matching_daily_meter" in m["unavailable"]


def test_missing_records_and_cancel_leave_no_output(sample, tmp_path):
    db, logs, _ = sample
    choices = bundle.Choices(counters=True, snapshot=True)
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(InterruptedError):
        bundle.prepare(db, logs, ISSUE, choices, now=NOW, cancelled=cancelled)
    data, m = contents(bundle.prepare(tmp_path / "absent.db", logs, ISSUE, choices, now=NOW))
    assert "snapshot.sqlite3" not in data and "counters.json" not in data
    assert not (tmp_path / "absent.db").exists() and m["unavailable"]


def wait_ready(dialog):
    for _ in range(400):
        QApplication.processEvents()
        if dialog._future is None:
            break
        QTest.qWait(25)
    assert dialog.preview is not None, dialog.message.text()


@pytest.mark.parametrize("language", ["th", "en"])
def test_settings_log_action_preview_cancel_edit_and_save(sample, tmp_path, monkeypatch, language):
    from test_settings_v5 import _WebServiceDouble

    from i18n import get_language, set_language
    from pages import PageSettings
    from ui.settings import fleet as fleet_page
    from ui.settings import support_bundle as screen
    from v5_pages import PageSettingsV5

    app = QApplication.instance() or QApplication([])
    home = tmp_path / "Downloads"
    opened = []
    monkeypatch.setattr(screen, "_downloads", lambda: home)
    monkeypatch.setattr(screen, "_open_folder", lambda path: opened.append(path) or True)
    monkeypatch.setattr(fleet_page, "web_service_manager", lambda: _WebServiceDouble(tmp_path))
    monkeypatch.setattr(fleet_page, "configure_autostart", lambda *a, **kw: tmp_path / "autostart")
    from dataclasses import replace

    from ui.settings import legacy
    monkeypatch.setattr(legacy, "RUNTIME_SETTINGS", replace(legacy.RUNTIME_SETTINGS, log_dir=sample[1]))
    before = get_language()
    set_language(language)
    page = PageSettingsV5(PageSettings())
    page.resize(1040, 725)
    page.show()
    try:
        page.show_advanced()
        tools = page.advanced_tools
        tools.select("logs")
        app.processEvents()
        action = page.findChild(QPushButton, "support_bundle_button")
        assert action is not None and action.text() == "Support Bundle" and action.isVisible()
        old_indices = page.stack.currentIndex(), tools.selector.currentIndex()
        page_moves = QSignalSpy(page.stack.currentChanged)
        def click(widget):
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

        click(action)
        app.processEvents()
        dialog = page.legacy_content._support_bundle_dialog
        assert dialog.isVisible() and not dialog.preview and not dialog.save.isVisible()
        assert not dialog.identifiers.isChecked() and not dialog.snapshot.isChecked()
        assert not dialog.screens.isChecked() and not dialog.raw_choice.isChecked()
        click(dialog.next)
        assert dialog._future is None and dialog.message.text()
        click(dialog.cancel)
        app.processEvents()
        assert not home.exists() and page.legacy_content._support_bundle_dialog is None

        click(action)
        app.processEvents()
        dialog = page.legacy_content._support_bundle_dialog
        dialog.title.setText("Offline test")
        dialog.symptoms.setPlainText("Steps\nAuthorization: " + SECRET)
        dialog.snapshot.setChecked(True)
        dialog.screens.setChecked(True)
        dialog.identifiers.setChecked(True)
        click(dialog.next)
        wait_ready(dialog)
        content, manifest = contents(dialog.preview)
        assert "snapshot.sqlite3" in content and "views/settings.png" in content
        assert content["views/settings.png"].startswith(b"\x89PNG")
        assert "Demo Business" in dialog.details.toPlainText()
        assert "reports_unavailable" in str(manifest["unavailable"])
        assert not home.exists() and not opened
        click(dialog.back)
        assert dialog.preview is None and dialog.title.text() == "Offline test"
        dialog.snapshot.setChecked(False)
        dialog.screens.setChecked(False)
        dialog.identifiers.setChecked(False)
        click(dialog.next)
        wait_ready(dialog)
        reviewed = dialog.preview
        assert "views/settings.png" not in dict(reviewed.files)
        assert "snapshot.sqlite3" not in dict(reviewed.files)
        assert "Demo Business" not in dialog.details.toPlainText()
        assert f"{len(reviewed.data):,}" in dialog.message.text()
        click(dialog.save)
        app.processEvents()
        saved, = home.iterdir()
        assert saved.suffix == ".zip" and saved.read_bytes() == reviewed.data
        assert opened == [home] and not page_moves
        assert old_indices == (page.stack.currentIndex(), tools.selector.currentIndex())
    finally:
        page.close()
        app.processEvents()
        set_language(before)


def test_thai_kpi_labels_preserve_sara_am_but_disguised_password_is_rejected():
    from PyQt6.QtWidgets import QFrame, QLabel

    from services.support_evidence import redact
    from ui.settings.support_views import _safe_png

    app = QApplication.instance() or QApplication([])
    owner = QFrame()
    panel = QFrame(owner)
    panel.resize(420, 60)
    title = QLabel("พิมพ์ขาวดำ สำเนาสี สำเนาขาวดำ", panel)
    assert redact(title.text()) == title.text()
    assert _safe_png(panel).startswith(b"\x89PNG")
    title.setText("ＰＡＳＳＷＯＲＤ：" + SECRET)
    assert _safe_png(panel) is None
    assert SECRET not in redact("ＴＯＫＥＮ：\n" + SECRET)
    owner.close()
    app.processEvents()


def test_refuse_screenshot_of_input_even_on_named_panel(monkeypatch):
    from PyQt6.QtWidgets import QFrame

    from ui.settings import support_views
    app = QApplication.instance() or QApplication([])
    owner = QFrame()
    frame = QFrame(owner)
    frame.setObjectName("support_actions")
    field = QLineEdit(SECRET, frame)
    field.setEchoMode(QLineEdit.EchoMode.Password)
    monkeypatch.setattr(frame, "grab", lambda: pytest.fail("must not capture input"))
    owner._support_actions = frame
    images, missing = support_views.capture(owner, False)
    assert not images and "settings_unavailable" in missing
    owner.close()
    app.processEvents()
