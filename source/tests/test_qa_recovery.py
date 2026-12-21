"""Local maintenance rehearsal with inert bytes and a disposable real SQLite database."""

import sqlite3
from contextlib import closing, nullcontext
from unittest.mock import Mock

import pytest
from test_sidebar_updates import signed_package

import database
from services.update_service import UpdateBlocked, UpdateManager


def test_lock_and_missing_maintenance_block_apply(tmp_path):
    db = database.get_db_path()
    policy = signed_package(tmp_path, "5.3.9999")
    first = UpdateManager(db, policy, publisher_check=lambda *_: None)
    with first.transaction_lock(), pytest.raises(UpdateBlocked, match="another_update_is_running"):
        with UpdateManager(db, None).transaction_lock():
            pytest.fail("second updater admitted")
    first.prepare(automatic=True)
    with pytest.raises(UpdateBlocked, match="native_apply_unavailable"):
        first.apply()
    assert first._state()["status"] == "prepared"


@pytest.mark.parametrize("admission_lost", [False, True])
def test_failed_install_respects_final_snapshot_and_admission(tmp_path, admission_lost):
    db = database.get_db_path()
    policy = signed_package(tmp_path, "5.3.9999")
    session = Mock(
        spec=[
            "assert_quiescent",
            "verified_rollback_version",
            "block_restart_until_recovery",
            "assert_continuous_admission",
            "install",
            "restore_previous_program",
            "verify_installed",
            "allow_restart",
        ]
    )
    session.verified_rollback_version.return_value = "5.3.7"
    manager = UpdateManager(
        db, policy, current="5.3.7", publisher_check=lambda *_: None, maintenance=lambda: nullcontext(session)
    )
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE qa_meter(account TEXT PRIMARY KEY, total INTEGER)")
        conn.executemany("INSERT INTO qa_meter VALUES (?,?)", [("AT1", 1600), ("AT2", 1000)])
        conn.commit()
    manager.prepare(automatic=True)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE qa_meter SET total=1664 WHERE account='AT1'")
        conn.commit()

    def failure(*args):
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("UPDATE qa_meter SET total=1047 WHERE account='AT2'")
            conn.commit()
        if admission_lost:
            session.assert_continuous_admission.side_effect = UpdateBlocked("admission_lost")
        raise OSError("fixture install failure")

    session.install.side_effect = failure
    with pytest.raises(
        UpdateBlocked if admission_lost else OSError,
        match="admission_lost" if admission_lost else "fixture install failure",
    ):
        manager.apply()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert dict(conn.execute("SELECT * FROM qa_meter")) == {"AT1": 1664, "AT2": 1047 if admission_lost else 1000}
    if admission_lost:
        assert manager._state()["status"] == "recovery_required"
        session.allow_restart.assert_not_called()
        session.restore_previous_program.assert_not_called()
    else:
        session.restore_previous_program.assert_called_once_with("5.3.7")
        session.allow_restart.assert_called_once()
        assert list(manager.root.glob("rolled-back-*"))
