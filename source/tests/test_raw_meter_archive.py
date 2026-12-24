"""ไฟล์ตัวอย่างเท่านั้น ไม่ต้องมี MFP ไม่ใช้แคชของผู้ใช้."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from database import get_db_path
from services import raw_meter_archive as archive


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".cache").mkdir()
    return Path(get_db_path()), SimpleNamespace(slot=0, host="printer.test", serial="UNIT-TEST", model="Test MFP")


def payload(kind="User", value="11", encoding="utf-16"):
    heading = "User Name" if kind == "User" else "Account Name"
    return f"Serial No.\tUNIT-TEST\r\n{heading}\tPrinter Total\r\nคนทดสอบ\t{value}\r\n".encode(encoding)


def record(local, when, kind="User", data=None):
    path, device = local
    archive._write(path, device, device.serial, device.model, kind, data or payload(kind), when)


def epoch(path, offset):
    document = {"document": {"parent": None, "baseline_event": {"payload": {
        "serial": "UNIT-TEST", "observed_at": "2025-01-01T01:02:03" + offset}}}}
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO slot_meter_epochs VALUES ('a',0,NULL,?)", (json.dumps(document),))
        db.execute("INSERT INTO slot_meter_heads VALUES (0,'a')")
        db.commit()


@pytest.mark.parametrize("offset,first_day", [("+00:00", "2025-12-31"), ("+07:00", "2026-01-01")])
def test_hourly_sets_per_calendar_byte_identity_restart_and_no_database_changes(local, offset, first_day):
    path, device = local
    epoch(path, offset)
    start = datetime(2025, 12, 31, 23, 58, tzinfo=UTC)
    original = payload(encoding="utf-16-le")
    with closing(sqlite3.connect(path)) as monitor:
        prior = monitor.execute("PRAGMA data_version").fetchone()
        record(local, start, data=original)
        entry = archive.available(path)[0][0]
        # ไม่มี state ในหน่วยความจำที่จำเป็นสำหรับการเปิดรอบต่อไป
        record(local, start + timedelta(seconds=1), data=payload(value="26"))
        record(local, start + timedelta(minutes=3), data=payload(value="98"))
        record(local, start + timedelta(minutes=5), kind="Track")
        assert len(archive.available(path)) == 3
        assert len(archive.available(path, latest=True)) == 2
        assert monitor.execute("PRAGMA data_version").fetchone() == prior
        info, actual = archive.load_record(path, entry)
        assert info["report_day"] == first_day
        assert actual == original and info["sha256"] == hashlib.sha256(original).hexdigest()
        assert info["calendar"] == "group" and info["encoding"] == "utf-16-le"
        assert (info["slot"], info["host"], info["serial"]) == (1, device.host, device.serial)
        assert info["bytes"] == len(original) and info["kind"] == "User"


def test_exact_boundary_first_file_and_no_intervening_or_restart_duplicates(local):
    path, _ = local
    epoch(path, "+07:00")
    start = datetime(2026, 2, 28, 16, 59, 59, tzinfo=UTC)
    record(local, start)
    record(local, start + timedelta(seconds=1), data=payload(value="12"))
    for minutes in (1, 15, 30, 45, 59):
        record(local, start + timedelta(minutes=minutes), data=payload(value="99"))
    assert len(archive.available(path)) == 2
    assert len(archive.available(path, at=start)) == 1
    latest, = archive.available(path, at=start + timedelta(seconds=1))
    assert archive.load_record(path, latest[0])[1] == payload(value="12")
    assert not archive.available(path, at=start + timedelta(hours=2))


def test_rotation_only_owned_and_valid_at_sixty_days(local):
    path, _ = local
    epoch(path, "+00:00")
    start = datetime(2026, 1, 1, 1, tzinfo=UTC)
    record(local, start)
    root = archive._root(path)
    file = root / archive.available(path)[0][0]
    keep = [root / "operator.zip", root / "2025-01-01T00+0000-00000000000000000000000000000000-User.zip",
            path.parent / "imported.txt", root / "test.db"]
    for item in keep:
        item.write_bytes(b"not an owned record")
    assert archive.retention_days(path) == 60
    archive.maintain(path, now=start + timedelta(days=59))
    assert file.exists()
    archive.maintain(path, now=start + timedelta(days=60))
    assert not file.exists() and all(item.read_bytes() == b"not an owned record" for item in keep)
    archive.save_retention(path, 90)
    assert archive.retention_days(path) == 90
    with pytest.raises(ValueError):
        archive.save_retention(path, 0)


@pytest.mark.parametrize("bad", ["Password", "Pass word", "h_token", "X-API-Key", "Cookie", "Authorization",
                                "PIN", "<soap:Envelope>", "Community", "sessionId", "รหัสผ่าน", "パスワード"])
def test_do_not_cache_secrets_or_rejected_downloads(local, bad):
    with pytest.raises(ValueError):
        record(local, datetime.now(UTC), data=payload(value=bad + "\tDO-NOT-COPY"))
    assert not archive.available(local[0])


@pytest.mark.parametrize("bad", [b'{"Result":"ok"}', b"<html>Sign in</html>",
                                b"Serial No.\tOTHER\nUser Name\tTotal\nu1\t1", b"A\tB\nc\td"])
def test_only_meter_download_for_expected_mfp(local, bad):
    with pytest.raises(ValueError):
        record(local, datetime.now(UTC), data=bad)
    assert not archive.available(local[0])


def test_space_limit_does_not_evict_valid_days(local, monkeypatch):
    start = datetime.now(UTC) - timedelta(days=1)
    record(local, start)
    monkeypatch.setattr(archive, "CACHE_LIMIT", 1)
    record(local, start + timedelta(days=1))
    assert len(archive.available(local[0])) == 1
    assert archive.warning(local[0]) == "insufficient_space"
    assert archive.load_record(local[0], archive.available(local[0])[0][0])[1] == payload()
