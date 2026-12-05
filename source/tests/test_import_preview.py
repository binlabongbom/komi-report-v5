"""Public offline preview against exact-source fixtures; no activation or source writes."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import unicodedata

import pytest

import database
from services import import_preview as preview
from test_historical_upgrade_baselines import baseline
from tools import db_recovery

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ("5.2.4", "5.2.12", "5.2.16", "5.2.17")


@pytest.fixture
def old(request, tmp_path):
    root = tmp_path / "old-copy"
    baseline.generate(root, getattr(request, "param", "5.2.17"))
    return root


def fingerprint(root):
    return {p.relative_to(root).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in root.rglob("*") if p.is_file()}


def run(old, output):
    return preview.preview_import(old, "data/baseline.sqlite3", "baseline.json", output, sanitized_copy=True)


def cli(old, output):
    result = subprocess.run([sys.executable, "-m", "tools.db_recovery", "preview-import",
        "--source-root", str(old), "--database", "data/baseline.sqlite3", "--provenance", "baseline.json",
        "--output", str(output), "--sanitized-copy"], cwd=ROOT / "source", capture_output=True, text=True, timeout=30)
    return result, json.loads(result.stdout)


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
def test_public_preview_three_versions_and_repeat_never_change_source_or_effective_database(old, tmp_path):
    before = fingerprint(old)
    active = Path(database.get_db_path())
    active_bytes = active.read_bytes()
    outputs = []
    for i in range(2):
        output = tmp_path / f"preview-{i}"
        result, report = cli(old, output)
        assert result.returncode == 0, report
        assert report["status"] == "preview_complete" and report["source_unchanged"]
        assert report["provenance"]["declared_version"] in VERSIONS
        assert report["provenance"]["installed_origin_verified"] is False
        assert report["snapshot"]["critical_counts"]["readings"] == 4
        assert report["snapshot"]["critical_counts"]["daily_meter_records"] == 4
        assert report["snapshot"]["critical_counts"]["billing_ledger"] == 4
        assert len([r for r in report["inventory"] if "/imported/" in r["path"]]) == 4
        # Same basename in different cards cannot establish a row->file link.
        assert report["unresolved_imported_links"] == 4
        assert report["usage_totals"] is None and not report["import_allowed"]
        assert not report["snapshot_retained"] and not report["credentials_retained"]
        assert set(p.name for p in output.iterdir()) == {"preview.json", "preview.html"}
        assert "ยังไม่เปิดใช้ฐานข้อมูล" in (output / "preview.html").read_text(encoding="utf8")
        outputs.append(report)
    assert outputs[0]["inventory"] == outputs[1]["inventory"]
    assert outputs[0]["snapshot"] == outputs[1]["snapshot"]
    assert fingerprint(old) == before
    assert database.get_db_path() == active and active.read_bytes() == active_bytes


@pytest.mark.parametrize("field,value", [("version", "5.2.99"), ("version", "5.2.4"),
    ("source_ref", "a" * 40), ("source_tree", "b" * 40), ("schema", 19),
    ("kind", "installed-release"), ("loaded_module_blobs", {})])
def test_schema_or_asserted_version_never_substitutes_for_catalogued_provenance(old, tmp_path, field, value):
    path = old / "baseline.json"
    record = json.loads(path.read_text());record[field] = value;path.write_text(json.dumps(record))
    before = fingerprint(old)
    report = run(old, tmp_path / "preview")
    assert report["status"] == "blocked" and not report["import_allowed"]
    assert fingerprint(old) == before


@pytest.mark.parametrize("damage", ["directory", "one_file", "changed", "extra", "escape"])
def test_incomplete_or_out_of_scope_imported_files_block_without_touching_source(old, tmp_path, damage):
    root = old / "data/imported"
    file = next(root.rglob("*.csv"))
    if damage == "directory": shutil.rmtree(root)
    elif damage == "one_file": file.unlink()
    elif damage == "changed": file.write_bytes(b"different synthetic file")
    elif damage == "extra": (root / "extra.csv").write_bytes(b"unrecorded")
    else:
        p=old / "baseline.json";record=json.loads(p.read_text());record["imported_files"]={"../outside.csv": {"bytes": 0, "sha256": "0"*64}};p.write_text(json.dumps(record))
    before = fingerprint(old)
    report = run(old, tmp_path / "preview")
    assert report["status"] == "blocked" and report["source_unchanged"]
    if damage in ("one_file", "changed"):
        assert file.relative_to(old).as_posix() in report["missing_or_changed_files"]
    assert fingerprint(old) == before


def add_reference(old, name="2024/fixture.sqlite3", duplicate=False):
    target = old / "data/archives/web-observations/2024/fixture.sqlite3"
    target.parent.mkdir(parents=True)
    with closing(sqlite3.connect(target)) as conn, conn:
        conn.execute("CREATE TABLE observations(event_id TEXT,payload BLOB,uncompressed_bytes INTEGER)")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    with closing(sqlite3.connect(old / "data/baseline.sqlite3")) as conn, conn:
        for number in range(2 if duplicate else 1):
            conn.execute("INSERT INTO web_observation_archives(id,year,relative_path,sha256,event_count,created_at) VALUES(?,2024,?,?,0,'2026-09-02')", (f"fixture-{number}", name if number == 0 else "2024/FIXTURE.sqlite3", digest))
    return target


@pytest.mark.parametrize("damage", ["none", "missing", "changed", "escape", "drive", "duplicate"])
def test_referenced_archives_are_verified_without_inferred_names(old, tmp_path, damage):
    target = add_reference(old, "../outside.sqlite3" if damage == "escape" else "C:/outside.sqlite3" if damage == "drive" else "2024/fixture.sqlite3", duplicate=damage == "duplicate")
    if damage == "missing": target.unlink()
    elif damage == "changed": target.write_bytes(b"changed")
    before = fingerprint(old)
    report = run(old, tmp_path / "preview")
    assert report["source_unchanged"] and fingerprint(old) == before
    if damage == "none":
        assert report["status"] == "preview_complete" and report["snapshot"]["archive_files"] == 1
    else:
        assert report["status"] == "blocked"
        if damage in ("missing", "changed"):
            assert target.relative_to(old).as_posix() in report["missing_or_changed_files"]


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
def test_wal_commit_is_included_on_scratch_only_with_source_files_unchanged(old, tmp_path, monkeypatch):
    path = old / "data/baseline.sqlite3"
    with closing(sqlite3.connect(path)) as keeper:
        keeper.execute("PRAGMA journal_mode=WAL")
        keeper.execute("PRAGMA wal_autocheckpoint=0")
        keeper.execute("INSERT INTO settings(key,value) VALUES('fixture.wal','committed')")
        keeper.commit()
        assert Path(str(path) + "-wal").stat().st_size > 0
        before = fingerprint(old)
        actual_connect, actual_backup = sqlite3.connect, db_recovery.backup_database
        seen = []
        def connect(*args, **kwargs):
            assert str(old) not in str(args[0]), "SQLite must never connect to selected source"
            return actual_connect(*args, **kwargs)
        def backup(source, destination):
            result = actual_backup(source, destination)
            with closing(actual_connect(destination)) as conn:
                assert conn.execute("SELECT value FROM settings WHERE key='fixture.wal'").fetchone()[0] == "committed"
            seen.append(result["sha256"])
            return result
        monkeypatch.setattr(sqlite3, "connect", connect)
        monkeypatch.setattr(db_recovery, "backup_database", backup)
        report = run(old, tmp_path / "preview")
        assert report["status"] == "preview_complete", report
        assert report["wal_present"] and report["wal_bytes"] > 0 and seen == [report["snapshot"]["sha256"]]
        assert report["source_unchanged"] and fingerprint(old) == before


@pytest.mark.parametrize("attack", ["hardlink", "unicode_collision", "credential_file"])
def test_link_and_portable_name_collisions_and_credentials_are_refused(old, tmp_path, attack):
    folder = old / "data/imported"
    if attack == "hardlink":
        file = next(folder.rglob("*.csv"));os.link(file, folder / "linked.csv")
    elif attack == "unicode_collision":
        first="é.csv";second=unicodedata.normalize("NFD", first)
        (folder / first).write_bytes(b"one");(folder / second).write_bytes(b"two")
    else:
        (folder / "private-key.pem").write_text("SYNTHETIC_NOT_A_KEY")
    before = fingerprint(old)
    report = run(old, tmp_path / "preview")
    assert report["status"] == "blocked" and fingerprint(old) == before


def test_stored_credential_is_rejected_and_never_retained_in_preview(old, tmp_path):
    with closing(sqlite3.connect(old / "data/baseline.sqlite3")) as conn, conn:
        conn.execute("UPDATE devices SET password='SYNTHETIC_CREDENTIAL_SENTINEL' WHERE slot=0")
    before = fingerprint(old)
    output = tmp_path / "preview"
    report = run(old, output)
    assert "credential_bearing_copy_refused" in report["issues"]
    assert set(p.name for p in output.iterdir()) == {"preview.json", "preview.html"}
    assert all(b"SYNTHETIC_CREDENTIAL_SENTINEL" not in p.read_bytes() for p in output.iterdir())
    assert fingerprint(old) == before


def test_collector_vault_and_current_database_are_never_used_or_copied(old, tmp_path, monkeypatch):
    for name in ("collector-agent.ps1", "credentials.json", "private-key.pem"):
        (old / name).write_text("SYNTHETIC_EXCLUDED_SENTINEL")
    def forbidden(*a, **k): pytest.fail("Preview attempted runtime activation")
    before = fingerprint(old)
    output = tmp_path / "preview"
    with monkeypatch.context() as patch:
        patch.setattr(database, "init_db", forbidden)
        patch.setattr(database, "set_db_path", forbidden)
        report = run(old, output)
    assert report["status"] == "preview_complete"
    assert all("SYNTHETIC_EXCLUDED_SENTINEL" not in p.read_text(encoding="utf8") for p in output.iterdir())
    assert not any(x["path"].endswith(("credentials.json", ".ps1", ".pem")) for x in report["inventory"])
    assert fingerprint(old) == before


def test_source_change_during_copy_stops_preview(old, tmp_path, monkeypatch):
    actual = preview.read_file
    def changed(path, destination=None):
        if destination is not None:
            with path.open("ab") as stream: stream.write(b"synthetic race")
        return actual(path, destination)
    monkeypatch.setattr(preview, "read_file", changed)
    report = run(old, tmp_path / "preview")
    assert report["status"] == "blocked" and not report["source_unchanged"]


@pytest.mark.parametrize("kind", ["nested", "existing", "no_copy_acknowledgement"])
def test_output_and_copy_admission_are_required_before_writing(old, tmp_path, kind):
    output = old / "preview" if kind == "nested" else tmp_path / "preview"
    if kind == "existing": output.mkdir();(output / "keep").write_text("keep")
    before = fingerprint(old)
    with pytest.raises(preview.PreviewBlocked):
        preview.preview_import(old, "data/baseline.sqlite3", "baseline.json", output, sanitized_copy=kind != "no_copy_acknowledgement")
    assert fingerprint(old) == before
    if kind == "existing": assert (output / "keep").read_text() == "keep"


@pytest.mark.parametrize("damage", ["duplicate_json", "snapshot_type", "imported_type", "source_changed_rows", "custom_imported_root"])
def test_malformed_or_mismatching_records_cannot_make_preview_ready(old, tmp_path, damage):
    path = old / "baseline.json"
    record = json.loads(path.read_text())
    if damage == "duplicate_json":
        path.write_text('{"version":"5.2.17","version":"5.2.4"}')
    elif damage == "snapshot_type":
        record["snapshot"] = [];path.write_text(json.dumps(record))
    elif damage == "imported_type":
        first = next(iter(record["imported_files"]));record["imported_files"][first]=[];path.write_text(json.dumps(record))
    else:
        with closing(sqlite3.connect(old / "data/baseline.sqlite3")) as conn, conn:
            if damage == "source_changed_rows": conn.execute("DELETE FROM readings WHERE id=(SELECT MAX(id) FROM readings)")
            else: conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('imported_path','../outside')")
    before = fingerprint(old)
    report = run(old, tmp_path / "preview")
    assert report["status"] == "blocked" and fingerprint(old) == before


@pytest.mark.parametrize("layout", ["checkout", "source-only-payload"])
def test_packaged_script_entry_point_needs_no_checkout_pythonpath_and_never_imports_old_code(old, tmp_path, layout):
    output = tmp_path / "direct-preview"
    env = {k:v for k,v in os.environ.items() if k != "PYTHONPATH" and not k.startswith("KOMI_")}
    script = ROOT / "source/tools/db_recovery.py"
    if layout == "source-only-payload":
        from tools.build_windows_rc import copy_runtime_sources
        staged = tmp_path / "authored-payload/source"
        copy_runtime_sources(staged)
        assert (staged / "services/upgrade_baseline_catalog.json").is_file()
        script = staged / "tools/db_recovery.py"
    result = subprocess.run([sys.executable, str(script), "preview-import",
        "--source-root", str(old), "--database", "data/baseline.sqlite3", "--provenance", "baseline.json",
        "--output", str(output), "--sanitized-copy"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == "preview_complete"


def test_local_html_escapes_inventory_filenames(old, tmp_path):
    record_path = old / "baseline.json";record = json.loads(record_path.read_text())
    name = next(iter(record["imported_files"]))
    target = str(Path(name).with_name("odd'&.csv")).replace("\\", "/")
    (old / "data" / name).rename(old / "data" / target)
    record["imported_files"][target] = record["imported_files"].pop(name)
    record_path.write_text(json.dumps(record))
    output = tmp_path / "preview"
    report = run(old, output)
    assert report["status"] == "preview_complete"
    assert "odd&#x27;&amp;.csv" in (output / "preview.html").read_text(encoding="utf8")
