"""Long history, process interruption and cache regressions, isolated from the user profile."""
import gc
import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import database
from services.daily_cache import DailyCacheStore
from services.usage import _usage_layout, default_usage_groups


def test_committed_snapshot_survives_abrupt_exit_and_partial_update_is_discarded(tmp_path):
    profile = tmp_path / "qa.db"
    child = """
import database, os, sys
database.set_db_path(sys.argv[1])
database.init_db()
with database._open() as db:
    db.execute("CREATE TABLE qa_reading(id INTEGER PRIMARY KEY, pages INTEGER)")
    db.execute("INSERT INTO qa_reading VALUES (1, 15)")
with database._open() as db:
    db.execute("UPDATE qa_reading SET pages=27 WHERE id=1")
    db.execute("INSERT INTO qa_reading VALUES (2, 3)")
    os._exit(23)
"""
    env = dict(os.environ, PYTHONPATH=str(Path(database.__file__).parent),
               KOMI_V53_APP_HOME=str(tmp_path), KOMI_V53_DB_PATH=str(profile))
    result = subprocess.run([sys.executable, "-c", child, str(profile)], env=env,
                            timeout=60, capture_output=True)
    assert result.returncode == 23, result.stderr
    original = database.get_db_path()
    try:
        database.set_db_path(profile)
        with database._open(commit=False) as db:
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert db.execute("PRAGMA synchronous").fetchone() == (2,)
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("SELECT * FROM qa_reading").fetchall() == [(1, 15)]
    finally:
        database.set_db_path(original)


def test_interrupted_daily_cache_replacement_keeps_prior_snapshot_and_allows_retry(tmp_path, monkeypatch):
    target = tmp_path / "meter.json"
    DailyCacheStore._atomic_write(target, {"pages": 15})

    def deny_replace(src, dst):
        assert dst == target and src.parent == dst.parent
        assert json.loads(src.read_text(encoding="utf8")) == {"pages": 27}
        raise PermissionError("busy")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", deny_replace)
        with pytest.raises(PermissionError, match="busy"):
            DailyCacheStore._atomic_write(target, {"pages": 27})
    assert json.loads(target.read_text(encoding="utf8")) == {"pages": 15}
    assert not list(tmp_path.glob("*.tmp"))
    DailyCacheStore._atomic_write(target, {"pages": 27})
    assert json.loads(target.read_text(encoding="utf8")) == {"pages": 27}


def test_five_year_cache_reuses_active_lock_without_retaining_old_dates(tmp_path):
    cache = DailyCacheStore(tmp_path)
    start = date(2021, 12, 12)
    active = cache.path(0, start)
    initial = len(cache._path_locks)
    held = cache._path_lock(active)
    with held:
        for day in range(1826):
            for slot in range(3):
                with cache._path_lock(cache.path(slot, start + timedelta(days=day))):
                    pass
        gc.collect()
        assert cache._path_lock(active) is held
        assert len(cache._path_locks) <= initial + 1


def test_repeated_usage_layout_reuses_only_keys_and_preserves_zero_and_unknown():
    sample = {"counter.print.full_color_total": 23, "counter.print.full_color_large": 4,
              "counter.print.full_color_long_size": 1, "counter.scan_fax.document_read_total": 9,
              "counter.scan_fax.print_total": 14, "counter.copy.a4.bw": 7}
    values = default_usage_groups(sample)
    assert (values["A3 Color (Print)"], values["A4 Color (Print)"]) == (5, 18)
    assert values["SCAN"] == 9 and values["A4 B&W (Copy)"] == 7
    zero = default_usage_groups(dict.fromkeys(sample, 0))
    assert zero["A4 Color (Print)"] == zero["A4 B&W (Copy)"] == zero["SCAN"] == 0
    assert zero["A3 B&W (Print)"] is None
    assert default_usage_groups({"counter.print.full_color_a4": 3})["A4 Color (Print)"] == 3
    for layout_id in range(256):
        default_usage_groups({f"counter.other.unknown_{layout_id}": layout_id})
    assert _usage_layout.cache_info().currsize <= 128


def test_v52_tls_opener_is_built_on_first_request_and_reused(monkeypatch):
    import ssl
    from unittest.mock import MagicMock

    from services import v5_2_client

    context = MagicMock(return_value=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    build = MagicMock()
    response = build.return_value.open.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = b"{}"
    monkeypatch.setattr(v5_2_client, "create_host_tls_context", context)
    monkeypatch.setattr(v5_2_client, "build_opener", build)
    transport = v5_2_client.UrllibV52Transport()
    context.assert_not_called()
    build.assert_not_called()
    for _ in range(2):
        result = transport.request(url="https://example.invalid", headers={}, body=b"{}", timeout=1)
        assert result.status == 200
    context.assert_called_once_with()
    build.assert_called_once()
    assert build.return_value.open.call_count == 2
