"""Inactive imports through the operator entry point, using pinned old sources."""

from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event

import pytest
from openpyxl import load_workbook

import database
from services import copy_import as copies
from services.history_preview_model import CopySelection
from services.import_preview import PreviewBlocked
from test_historical_upgrade_baselines import baseline
from test_history_preview import refresh_variant
from test_import_preview import add_reference, fingerprint

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ("5.2.4", "5.2.12", "5.2.16", "5.2.17")


@pytest.fixture
def old(request, tmp_path):
    root = tmp_path / "sanitized-source"
    baseline.generate(root, getattr(request, "param", "5.2.17"))
    return root


def review(root):
    return copies.preview_copy(CopySelection(root, "data/baseline.sqlite3", "baseline.json"), acknowledged=True)


def output(tmp_path, name="staged"):
    # Current app DB is inside tmp_path; choose a separate sibling folder.
    return tmp_path.with_name(tmp_path.name + "-" + name)


def cli(*args):
    result = subprocess.run(
        [sys.executable, str(ROOT / "source/tools/db_recovery.py"), *map(str, args)],
        cwd=ROOT,
        env=dict(os.environ, KOMI_V53_DB_PATH=str(database.get_db_path())),
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=60,
    )
    assert not result.stderr, result.stderr
    return result.returncode, json.loads(result.stdout)


def source_args(root):
    return [
        "--source-root",
        root,
        "--database",
        "data/baseline.sqlite3",
        "--provenance",
        "baseline.json",
        "--sanitized-copy",
    ]


def commit_args(root, target, plan):
    args = ["stage-copy-import", *source_args(root), "--destination", target, "--confirm-new-staging"]
    for name in ("inventory_sha256", "snapshot_sha256", "source_state_sha256", "schema_contract_sha256"):
        args += ["--expected-" + name.replace("_", "-"), plan[name]]
    return args


def no_pending(target):
    assert not list(target.parent.glob(copies.PREFIX + "*"))


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
def test_public_review_import_inspect_recovery_and_second_run(old, tmp_path):
    # Expected-data inspection happens before freezing the source fingerprint;
    # test setup SQLite reads of WAL fixtures can touch their SHM timestamp.
    original = copies.projection(old / "data/baseline.sqlite3")
    before, active = fingerprint(old), Path(database.get_db_path())
    effective, contract = fingerprint(active.parent), copies.schema_contract()
    code, plan = cli("preview-copy-stage", *source_args(old))
    assert code == 0 and plan["status"] == "copy_reviewed", plan
    assert not plan["activation_allowed"] and not plan["installed_origin_verified"]
    target = output(tmp_path)
    code, result = cli(*commit_args(old, target, plan))
    assert code == 0 and result["status"] == "staged_ready", result
    assert result["source_schema"] == baseline.selection(result["source_version"])["expected_schema"]
    assert result["target_schema"] == contract[0] == 35
    assert result["schema_definitions"] == list(contract[1])
    assert result["all_original_rows_retained"] and result["source_unchanged"]
    assert not any(
        result[k]
        for k in (
            "database_activated",
            "collector_started",
            "credentials_retained",
            "history_apply_allowed",
            "business_completeness_proven",
        )
    )
    assert result["unresolved_imported_links"] == 4 and "installed_origin_unverified" in result["review_items"]
    copies.verify_retention(original, copies.projection(target / "data/database.sqlite3", original))
    assert copies.projection(target / "recovery/source.sqlite3", original) == original
    for relative, item in json.loads((old / "baseline.json").read_text())["imported_files"].items():
        assert hashlib.sha256((target / "data" / relative).read_bytes()).hexdigest() == item["sha256"]
    assert cli("inspect-copy-stage", "--root", target) == (0, result)
    retained = fingerprint(target)
    code, denied = cli(*commit_args(old, target, plan))
    assert code == 2 and denied["issues"] == ["staging_destination_exists"]
    assert fingerprint(target) == retained
    restored = output(tmp_path, "old-schema-recovered")
    code, recovery = cli("recover-copy-stage", "--root", target, "--destination", restored, "--confirm-new-staging")
    assert code == 0 and recovery["kind"] == "komi_inactive_source_recovery", recovery
    assert recovery["target_schema"] == result["source_schema"]
    assert recovery["schema_upgrade_performed"] is False and not recovery["database_activated"]
    assert copies.projection(restored / "data/database.sqlite3") == original
    assert copies.inspect_staging(restored) == recovery
    recovered = fingerprint(restored)
    code, denied = cli("recover-copy-stage", "--root", target, "--destination", restored, "--confirm-new-staging")
    assert code == 2 and denied["issues"] == ["staging_destination_exists"]
    assert fingerprint(restored) == recovered and fingerprint(target) == retained
    no_pending(target)
    assert copies.schema_contract() == contract and database.get_db_path() == active
    assert fingerprint(old) == before and fingerprint(active.parent) == effective


def assert_inactive_reports_and_excel(path, exported_path, language, monkeypatch):
    from i18n import set_language
    from services.daily_cache import DailyCacheStore
    from services.device_config import DeviceConfigRepository
    from services.monthly_history import load_usage_history
    from services.report_export_job import export_report_selection
    from services.report_snapshot import load_report_snapshot
    from services.subject_history import SubjectDailyCacheStore
    from ui.cloud_reports import CloudReportsWidget
    from PyQt6.QtWidgets import QApplication

    start, end = date(2026, 8, 31), date(2026, 9, 1)

    def forbidden(*args, **kwargs):
        pytest.fail("Inactive report attempted application activation")

    monkeypatch.setattr(database, "set_db_path", forbidden)
    monkeypatch.setattr(database, "init_db", forbidden)
    cache, subjects, repo = DailyCacheStore(), SubjectDailyCacheStore(), DeviceConfigRepository()
    with database.report_read_database(path):
        daily = load_usage_history([0, 1], granularity="daily", period_start=start, period_end=end, cache=cache)
        devices = repo.list()
        with database._open(commit=False) as conn:
            cents = [r[0] for r in conn.execute("SELECT net_cents FROM billing_ledger ORDER BY id")]
        assert cents == [500, 300, 700, 400]
        assert sum(Decimal(c) / 100 for c in cents) == Decimal("19.00")
        assert sum(Decimal(str(r.net_cost)) for r in daily) == Decimal("19.00")
    assert sorted((r.device_slot, r.period_start, r.total, r.net_cost) for r in daily) == [
        (0, start, 5, 5),
        (0, end, 3, 3),
        (1, start, 7, 7),
        (1, end, 4, 4),
    ]
    set_language(language)
    snapshot = load_report_snapshot(
        1,
        (start.isoformat(), end.isoformat()),
        cache=cache,
        subject_cache=subjects,
        repository=repo,
        database_path=path,
        cancelled=Event(),
    )
    assert sorted(r["usage"] for r in snapshot.data["prepared_models"]["users"]) == [8, 11]
    widget = CloudReportsWidget(staged=False)
    try:
        widget.tabs.setCurrentIndex(1)
        widget.set_data(**snapshot.data, tab_index=1)
        QApplication.processEvents()
        assert widget.users_table.rowCount() == 2
        assert sorted(widget.users_table.item(r, 0).text() for r in range(2)) == sorted(baseline.NAMES)
        exported = export_report_selection(
            exported_path,
            start,
            end,
            database_path=path,
            devices=devices,
            language=language,
            sections=("printers", "users", "daily"),
            cancelled=Event(),
            progress=lambda *_: None,
        )
        book = load_workbook(exported, data_only=True)
        try:
            printer_name = "Printer usage" if language == "en" else "การใช้งานรายเครื่อง"
            user_name = "Users" if language == "en" else "มุมมองผู้ใช้"
            rows = list(book[printer_name].iter_rows(min_row=5, values_only=True))
            assert sorted(r[-6:-1] for r in rows) == [(0, 8, 0, 8, 8), (0, 11, 0, 11, 11)]
            people = list(book[user_name].iter_rows(min_row=5, values_only=True))
            assert sorted(r[-2] for r in people) == [8, 11] and all(r[2] == "007" for r in people)
            assert all(book[user_name].cell(r, 3).data_type == "s" for r in (5, 6))
            cost_heading = book[printer_name].cell(4, book[printer_name].max_column - 1).value
            assert cost_heading == ("Cost (THB)" if language == "en" else "ค่าใช้จ่าย (บาท)")
            assert sum(Decimal(str(r[-2])) for r in rows) == Decimal("19.00")
        finally:
            book.close()
    finally:
        widget.close()
        set_language("th")
        # Release only this test's activation trap before DB fixture teardown.
        monkeypatch.undo()


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
@pytest.mark.parametrize("language", ("th", "en"))
def test_inactive_copy_opens_real_report_model_and_excel_without_switching_database(
    old, tmp_path, language, monkeypatch
):
    active = Path(database.get_db_path())
    source_before, active_before = fingerprint(old), active.read_bytes()
    target = output(tmp_path)
    copies.stage_copy(review(old), target, confirmed=True)
    retained, path = fingerprint(target), target / "data/database.sqlite3"
    assert_inactive_reports_and_excel(path, output(tmp_path, "report.xlsx"), language, monkeypatch)
    assert fingerprint(target) == retained and fingerprint(old) == source_before
    assert active.read_bytes() == active_before and database.get_db_path() == active


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
def test_repeated_recovery_cannot_publish_inside_original_source_and_reports_reopen(old, tmp_path, monkeypatch):
    # Model an operator-selected copy outside the effective DB directory. If it
    # stayed under tmp_path, the unrelated active-DB guard would mask this bug.
    external = output(tmp_path, "external-source")
    old.rename(external)
    old = external
    assert not old.is_relative_to(Path(database.get_db_path()).parent)
    original = copies.projection(old / "data/baseline.sqlite3")
    source_before, active = fingerprint(old), Path(database.get_db_path())
    active_before = active.read_bytes()
    target, recovered, twice = (output(tmp_path, name) for name in ("staged", "recovered", "recovered-twice"))
    copies.stage_copy(review(old), target, confirmed=True)
    assert cli("recover-copy-stage", "--root", target, "--destination", recovered,
               "--confirm-new-staging")[0] == 0
    retained = fingerprint(recovered)

    # Regression: a recovered package previously forgot the original protected
    # root and could publish a new directory inside it on the second recovery.
    nested = old / "must-not-publish"
    code, denied = cli("recover-copy-stage", "--root", recovered, "--destination", nested,
                       "--confirm-new-staging")
    assert code == 2 and denied["issues"] == ["staging_destination_overlaps_protected_data"], denied
    assert not nested.exists() and fingerprint(old) == source_before
    assert fingerprint(recovered) == retained
    code, result = cli("recover-copy-stage", "--root", recovered, "--destination", twice,
                       "--confirm-new-staging")
    assert code == 0 and result["target_schema"] == baseline.selection(result["source_version"])["expected_schema"]
    for root in (recovered, twice):
        assert copies.projection(root / "data/database.sqlite3") == original
        assert copies.inspect_staging(root)["schema_upgrade_performed"] is False
        for relative, item in json.loads((old / "baseline.json").read_text())["imported_files"].items():
            assert hashlib.sha256((root / "data" / relative).read_bytes()).hexdigest() == item["sha256"]
    sealed = {root: fingerprint(root) for root in (target, recovered, twice)}
    for language in ("th", "en"):
        for reopened in range(2):
            assert cli("inspect-copy-stage", "--root", target)[0] == 0
            assert_inactive_reports_and_excel(
                target / "data/database.sqlite3", output(tmp_path, f"reopened-{language}-{reopened}.xlsx"),
                language, monkeypatch,
            )
    assert all(fingerprint(root) == state for root, state in sealed.items())
    assert fingerprint(old) == source_before and active.read_bytes() == active_before
    assert database.get_db_path() == active
    no_pending(target)


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
def test_older_recovered_package_without_original_boundary_is_inspectable_but_not_recovered_again(old, tmp_path):
    target, recovered = output(tmp_path), output(tmp_path, "recovered")
    copies.stage_copy(review(old), target, confirmed=True)
    copies.recover_source_copy(target, recovered, confirmed=True)
    owner_path = recovered / "owner.json"
    owner = json.loads(owner_path.read_text())
    del owner["original_source_root"]  # Simulate the previously emitted local metadata.
    owner_path.write_text(json.dumps(owner))
    source_before, ready_before = fingerprint(old), fingerprint(recovered)
    assert cli("inspect-copy-stage", "--root", recovered)[0] == 0
    destination = output(tmp_path, "unverified-chain")
    code, denied = cli("recover-copy-stage", "--root", recovered, "--destination", destination,
                       "--confirm-new-staging")
    assert code == 2 and denied["issues"] == ["recovery_original_source_boundary_unverified"]
    assert not destination.exists() and fingerprint(recovered) == ready_before
    assert fingerprint(old) == source_before
    no_pending(destination)


def test_pending_discard_respects_retained_original_source_boundary(old, tmp_path):
    external = output(tmp_path, "external-source")
    old.rename(external)
    root = external / (copies.PREFIX + "d" * 32)
    root.mkdir()
    copies._write_json(root / "owner.json", {
        "kind": "komi_inactive_copy_staging", "nonce": "d" * 32,
        "source_root": str(output(tmp_path, "immediate-recovery-input")),
        "original_source_root": str(external),
    })
    before = fingerprint(external)
    code, denied = cli("discard-pending-copy", "--root", root, "--confirm-discard-owned")
    assert code == 2 and denied["issues"] == ["staging_destination_overlaps_protected_data"]
    assert root.is_dir() and fingerprint(external) == before


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
def test_committed_wal_and_available_archive_survive_staging_and_recovery(old, tmp_path):
    # Schema19 predates archive catalog tables. Do not invent one for 5.2.4.
    version = json.loads((old / "baseline.json").read_text())["version"]
    archive = add_reference(old) if version != "5.2.4" else None
    path = old / "data/baseline.sqlite3"
    with closing(sqlite3.connect(path)) as keeper:
        keeper.execute("PRAGMA journal_mode=WAL")
        keeper.execute("PRAGMA wal_autocheckpoint=0")
        keeper.execute("INSERT INTO settings VALUES('fixture.wal','committed')")
        keeper.commit()
        before = fingerprint(old)
        assert Path(str(path) + "-wal").stat().st_size > 0
        target, recovered = output(tmp_path), output(tmp_path, "recovered")
        copies.stage_copy(review(old), target, confirmed=True)
        copies.recover_source_copy(target, recovered, confirmed=True)
        for root in (target, recovered):
            for name in ("data/database.sqlite3", "recovery/source.sqlite3"):
                with closing(sqlite3.connect(root / name)) as conn:
                    assert conn.execute("SELECT value FROM settings WHERE key='fixture.wal'").fetchone() == (
                        "committed",
                    )
            if archive is not None:
                relative = archive.relative_to(old / "data")
                assert (root / "data" / relative).read_bytes() == archive.read_bytes()
                assert (root / "recovery" / relative).read_bytes() == archive.read_bytes()
        assert fingerprint(old) == before


@pytest.mark.parametrize("when", ("review", "after_copy", "final_gate"))
def test_source_change_never_publishes_and_cleans_only_own_work(old, tmp_path, monkeypatch, when):
    plan, target = review(old), output(tmp_path)
    actual, calls = copies.preview_import, []

    def change(*args, **kwargs):
        calls.append(1)
        result = actual(*args, **kwargs)
        if len(calls) == (1 if when == "after_copy" else 2):
            leaf = next((old / "data/imported").rglob("*.csv"))
            leaf.write_bytes(leaf.read_bytes() + b"test change")
        return result

    if when == "review":
        (old / "baseline.json").write_text((old / "baseline.json").read_text() + " ")
    else:
        monkeypatch.setattr(copies, "preview_import", change)
    with pytest.raises(PreviewBlocked, match="source_changed"):
        copies.stage_copy(plan, target, confirmed=True)
    assert not target.exists()
    no_pending(target)


@pytest.mark.parametrize(
    "damage", ("missing_imported", "missing_archive", "changed_archive", "credential", "unverified_version")
)
def test_rejected_evidence_never_creates_staging_or_copies_credentials(old, tmp_path, damage):
    if damage == "missing_imported":
        next((old / "data/imported").rglob("*.csv")).unlink()
    elif damage in ("missing_archive", "changed_archive"):
        archive = add_reference(old)
        if damage == "missing_archive":
            archive.unlink()
        else:
            archive.write_bytes(b"bad synthetic archive")
    elif damage == "credential":
        with closing(sqlite3.connect(old / "data/baseline.sqlite3")) as conn, conn:
            conn.execute("UPDATE devices SET password='SYNTHETIC_CREDENTIAL_SENTINEL' WHERE slot=0")
    else:
        path = old / "baseline.json"
        item = json.loads(path.read_text())
        item["kind"] = "installed-release"
        path.write_text(json.dumps(item))
    before = fingerprint(old)
    code, result = cli("preview-copy-stage", *source_args(old))
    assert code == 2 and result["status"] == "blocked"
    assert "SYNTHETIC_CREDENTIAL_SENTINEL" not in json.dumps(result)
    assert fingerprint(old) == before
    no_pending(output(tmp_path))


def test_optional_missing_history_and_ambiguous_names_are_not_reconstructed(old, tmp_path):
    with closing(sqlite3.connect(old / "data/baseline.sqlite3")) as conn, conn:
        conn.execute("DELETE FROM daily_raw_counter_records")
    refresh_variant(old)
    extra = old / "data/archives/not-referenced.txt"
    extra.parent.mkdir(exist_ok=True)
    extra.write_text("synthetic inventory only")
    before, target = fingerprint(old), output(tmp_path)
    result = copies.stage_copy(review(old), target, confirmed=True)
    assert "raw_counter_history_missing_no_reconstruction" in result["review_items"]
    assert "unreferenced_archives_inventory_only" in result["review_items"]
    assert not result["business_completeness_proven"] and result["unresolved_imported_links"] == 4
    inventory = json.loads((target / "source-inventory.json").read_text())
    assert inventory["inventory_only_unreferenced_archives"] == [extra.relative_to(old).as_posix()]
    assert not (target / "data/archives/not-referenced.txt").exists()
    with closing(sqlite3.connect(target / "data/database.sqlite3")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM daily_raw_counter_records").fetchone() == (0,)
    assert fingerprint(old) == before


@pytest.mark.parametrize("kind", ("empty", "file", "source", "active", "race"))
def test_destination_must_be_new_and_separate_even_at_atomic_publish(old, tmp_path, monkeypatch, kind):
    plan, target = review(old), output(tmp_path)
    if kind == "empty":
        target.mkdir()
    elif kind == "file":
        target.write_bytes(b"keep")
    elif kind == "source":
        target = old / "new-copy"
    elif kind == "active":
        target = Path(database.get_db_path()).parent / "new-copy"
    else:
        publish = copies.publish_new_directory

        def race(source, destination):
            destination.mkdir()
            return publish(source, destination)

        monkeypatch.setattr(copies, "publish_new_directory", race)
    before = fingerprint(old)
    with pytest.raises((PreviewBlocked, FileExistsError)):
        copies.stage_copy(plan, target, confirmed=True)
    if kind in ("empty", "race"):
        assert target.is_dir() and not list(target.iterdir())
    elif kind == "file":
        assert target.read_bytes() == b"keep"
    else:
        assert not target.exists()
    assert fingerprint(old) == before
    no_pending(output(tmp_path))


@pytest.mark.parametrize("failure", ("worker", "cancel", "retention"))
def test_failed_or_cancelled_upgrade_cannot_leave_a_ready_copy(old, tmp_path, monkeypatch, failure):
    plan, before, target, actual = review(old), fingerprint(old), output(tmp_path), copies._upgrade

    def fail(root):
        if failure == "cancel":
            raise KeyboardInterrupt()
        if failure == "worker":
            raise PreviewBlocked("staging_upgrade_failed")
        actual(root)
        with closing(sqlite3.connect(root / "data/database.sqlite3")) as conn, conn:
            conn.execute("DELETE FROM readings")

    monkeypatch.setattr(copies, "_upgrade", fail)
    with pytest.raises(KeyboardInterrupt if failure == "cancel" else PreviewBlocked):
        copies.stage_copy(plan, target, confirmed=True)
    assert not target.exists() and fingerprint(old) == before
    no_pending(target)


@pytest.mark.parametrize("phase", ("before_upgrade", "after_publish"))
def test_real_process_death_is_incomplete_or_preserves_published_copy(old, tmp_path, phase):
    before, target = fingerprint(old), output(tmp_path)
    # Static test-only crash injection. Production accepts no runner/callback.
    script = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from services import copy_import as c
from services.history_preview_model import CopySelection
root, target, phase = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
if phase == 'before_upgrade':
    c._upgrade = lambda work: os._exit(82)
else:
    original = c.publish_new_directory
    def publish(work, destination):
        original(work, destination)
        os._exit(84)
    c.publish_new_directory = publish
plan = c.preview_copy(CopySelection(root, 'data/baseline.sqlite3', 'baseline.json'), acknowledged=True)
c.stage_copy(plan, target, confirmed=True)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(ROOT / "source"), str(old), str(target), phase],
        cwd=ROOT,
        env=dict(os.environ, KOMI_V53_DB_PATH=str(database.get_db_path())),
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == (82 if phase == "before_upgrade" else 84), result.stderr
    if phase == "before_upgrade":
        assert not target.exists()
        folders = [p for p in target.parent.glob(copies.PREFIX + "*") if p.is_dir()]
        assert len(folders) == 1
        code, state = cli("inspect-pending-copy", "--root", folders[0])
        assert code == 2 and state["status"] == "interrupted_staging" and not state["resume_allowed"]
        code, state = cli("inspect-copy-stage", "--root", folders[0])
        assert code == 2 and state["issues"] == ["staging_not_published"]
        code, state = cli("discard-pending-copy", "--root", folders[0], "--confirm-discard-owned")
        assert code == 0 and state["status"] == "owned_pending_discarded", state
        copies.stage_copy(review(old), target, confirmed=True)
    else:
        retained = fingerprint(target)
        assert copies.inspect_staging(target)["status"] == "staged_ready"
        with pytest.raises(PreviewBlocked, match="destination_exists"):
            copies.stage_copy(review(old), target, confirmed=True)
        assert fingerprint(target) == retained
        # A dead parent's sibling lease is not data; QLockFile verifies stale PID.
        for lock in target.parent.glob(copies.PREFIX + "*.operation.lock"):
            from PyQt6.QtCore import QLockFile

            lease = QLockFile(str(lock))
            lease.setStaleLockTime(0)
            assert lease.tryLock(0)
            lease.unlock()
    no_pending(target)
    assert fingerprint(old) == before


@pytest.mark.parametrize("role", ("operation", "worker"))
def test_pending_discard_refuses_live_parent_or_worker(old, tmp_path, role):
    root = output(tmp_path).parent / (copies.PREFIX + "a" * 32)
    root.mkdir()
    copies._write_json(
        root / "owner.json", {"kind": "komi_inactive_copy_staging", "nonce": "a" * 32, "source_root": str(old)}
    )
    lease = copies.operation_lock(root, role)
    try:
        with pytest.raises(PreviewBlocked, match="staging_operation_busy"):
            copies.discard_pending(root, confirmed=True)
        assert root.is_dir()
    finally:
        lease.unlock()
    assert copies.discard_pending(root, confirmed=True)["status"] == "owned_pending_discarded"
    no_pending(output(tmp_path))


@pytest.mark.parametrize("damage", ("database_newer", "archive", "receipt", "extra"))
def test_recovery_refuses_modified_or_newer_staging(old, tmp_path, damage):
    add_reference(old)
    target = output(tmp_path)
    copies.stage_copy(review(old), target, confirmed=True)
    if damage == "database_newer":
        with closing(sqlite3.connect(target / "data/database.sqlite3")) as conn, conn:
            conn.execute("INSERT INTO settings VALUES('newer.data','must not rollback')")
    elif damage == "archive":
        next((target / "recovery/archives").rglob("*.sqlite3")).write_bytes(b"changed")
    elif damage == "receipt":
        path = target / "receipt.json"
        value = json.loads(path.read_text())
        value["database_activated"] = True
        path.write_text(json.dumps(value))
    else:
        (target / "unexpected.txt").write_text("synthetic extra file")
    before, restored = fingerprint(target), output(tmp_path, "recovered")
    code, result = cli("recover-copy-stage", "--root", target, "--destination", restored, "--confirm-new-staging")
    assert code == 2 and result["status"] == "blocked"
    assert not restored.exists() and fingerprint(target) == before
    no_pending(target)


@pytest.mark.parametrize(
    "field", ("inventory_sha256", "snapshot_sha256", "source_state_sha256", "schema_contract_sha256")
)
def test_cli_binds_all_reviewed_evidence_before_creating_destination(old, tmp_path, field):
    plan = copies.plan_record(review(old))
    plan[field] = "0" * 64
    target = output(tmp_path)
    code, result = cli(*commit_args(old, target, plan))
    assert code == 2 and result["issues"] == ["reviewed_copy_or_contract_changed"]
    assert not target.exists()
    no_pending(target)


def test_confirmation_schema_contract_and_fixed_source_runner_are_required(old, tmp_path, monkeypatch):
    plan, target = review(old), output(tmp_path)
    with pytest.raises(PreviewBlocked, match="sanitized_disposable_copy_required"):
        copies.preview_copy(CopySelection(old, "data/baseline.sqlite3", "baseline.json"))
    with pytest.raises(PreviewBlocked, match="new_staging_confirmation_required"):
        copies.stage_copy(plan, target)
    with pytest.raises(PreviewBlocked, match="schema_contract_changed"):
        copies.stage_copy(replace(plan, target_schema=99), target, confirmed=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(PreviewBlocked, match="source_migration_runner_unavailable"):
        copies.stage_copy(plan, target, confirmed=True)
    assert not target.exists()
    no_pending(target)


def test_worker_environment_excludes_credentials_and_dynamic_python_paths(tmp_path, monkeypatch):
    for name in ("KOMI_AUTH_TOKEN", "VPN_KEY", "PYTHONPATH", "PYTHONHOME", "LD_PRELOAD", "FAKE_SECRET"):
        monkeypatch.setenv(name, "SYNTHETIC_SENTINEL")
    env = copies._worker_environment(tmp_path)
    assert "SYNTHETIC_SENTINEL" not in env.values()
    assert env["KOMI_V53_DB_PATH"] == str(tmp_path / "data/database.sqlite3") and env["KOMI_DISCOVERY_DISABLED"] == "1"
    assert env.get("HOME") == os.environ.get("HOME")


@pytest.mark.parametrize("missing", ("target_schema", "source_schema", "files", "activation_allowed"))
def test_corrupt_receipt_is_structured_rejection_without_modifying_package(old, tmp_path, missing):
    target = output(tmp_path)
    copies.stage_copy(review(old), target, confirmed=True)
    path = target / "receipt.json"
    record = json.loads(path.read_text())
    del record[missing]
    path.write_text(json.dumps(record))
    before = fingerprint(target)
    code, result = cli("inspect-copy-stage", "--root", target)
    assert code == 2 and result["issues"] == ["staging_integrity_unverified"]
    assert fingerprint(target) == before


def test_staging_never_connects_sqlite_to_source_or_activates_parent_or_copies_vault(old, tmp_path, monkeypatch):
    for name in ("credentials.json", "collector-agent.ps1", "private-key.pem"):
        (old / name).write_text("SYNTHETIC_EXCLUDED_SENTINEL")
    plan, before = review(old), fingerprint(old)
    actual = sqlite3.connect

    def connect(*args, **kwargs):
        assert str(old) not in str(args[0]), "SQLite connected to selected source"
        return actual(*args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Staging activated parent application")

    target = output(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", connect)
        patch.setattr(database, "init_db", forbidden)
        patch.setattr(database, "set_db_path", forbidden)
        copies.stage_copy(plan, target, confirmed=True)
    assert fingerprint(old) == before
    assert all(b"SYNTHETIC_EXCLUDED_SENTINEL" not in p.read_bytes() for p in target.rglob("*") if p.is_file())


@pytest.mark.parametrize("damage", ("ownership", "unexpected_file"))
def test_pending_discard_holds_unrecognized_layout_without_deleting_it(old, tmp_path, damage):
    root = output(tmp_path).parent / (copies.PREFIX + "b" * 32)
    root.mkdir()
    owner = {"kind": "komi_inactive_copy_staging", "nonce": "b" * 32, "source_root": str(old)}
    if damage == "ownership":
        owner["nonce"] = "c" * 32
    copies._write_json(root / "owner.json", owner)
    if damage == "unexpected_file":
        (root / "keep.txt").write_text("keep")
    before = fingerprint(root)
    code, result = cli("discard-pending-copy", "--root", root, "--confirm-discard-owned")
    assert code == 2 and result["status"] == "blocked" and fingerprint(root) == before
