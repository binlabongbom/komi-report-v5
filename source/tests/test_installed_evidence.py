"""Operator CLI evidence over exact-source synthetic data, never installed UAT."""

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest
import database
from test_historical_upgrade_baselines import baseline
from test_import_preview import fingerprint, add_reference

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/acceptance"))
import installed_evidence as tool


@pytest.fixture
def prepared(tmp_path):
    root = tmp_path / "source"
    baseline.generate(root, "5.2.17")
    config = root / "runtime.toml"
    config.write_text("[runtime]\ndb_path = " + json.dumps(str(root / "data/baseline.sqlite3")) + "\n")
    fake = root / "KOMI_Report_V5_2_4_Installer.exe"
    fake.write_bytes(b"not an executable; filename is not provenance")
    return root


def run(root, output=None, **kw):
    return tool.collect(
        root,
        "data/baseline.sqlite3",
        "runtime.toml",
        mode="synthetic",
        declared_version=kw.pop("declared_version", "5.2.17"),
        output=output,
        prepared_copy=kw.pop("prepared_copy", True),
        private_output=True,
        **kw,
    )


def cli(root, *args):
    p = subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools/acceptance/installed_evidence.py"), *map(str, args)],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=60,
    )
    assert not p.stderr, p.stderr
    return p.returncode, json.loads(p.stdout)


@pytest.mark.parametrize("version", tool.VERSIONS)
def test_three_versions_operator_entry_capture_verify_and_repeat_preserve_source_and_current_db(tmp_path, version):
    root = tmp_path / "source"
    baseline.generate(root, version)
    (root / "runtime.toml").write_text("[runtime]\ndb_path = " + json.dumps(str(root / "data/baseline.sqlite3")) + "\n")
    before = fingerprint(root)
    active = Path(database.get_db_path())
    current = active.read_bytes()
    out = tmp_path.with_name(tmp_path.name + "-private-backup")
    args = [
        "--mode",
        "synthetic",
        "--source-root",
        root,
        "--database",
        "data/baseline.sqlite3",
        "--config",
        "runtime.toml",
        "--declared-version",
        version,
        "--prepared-copy",
    ]
    code, report = cli(root, "inventory", *args)
    assert code == 0 and report["status"] == "inventory_hold" and report["imported_files"] == 4
    assert report["schema_is_product_version"] is False and report["declared_version"] == version
    assert not report["backup_created"] and fingerprint(root) == before
    code, report = cli(root, "capture", *args, "--output", out, "--private-output")
    assert code == 0 and report["backup_created"] and report["source_unchanged"], report
    assert report["snapshot"]["critical_counts"]["readings"] == 4
    assert report["snapshot"]["critical_counts"]["devices"] == 2
    assert not any(
        report[k]
        for k in (
            "installed_origin_verified",
            "version_verified",
            "activation_allowed",
            "collector_drain_proven",
            "latest_commit_proven",
            "import_allowed",
        )
    )
    with closing(sqlite3.connect((out / "payload/database.sqlite3").as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM readings").fetchone() == (4,)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == baseline.selection(version)["expected_schema"]
    code, verified = cli(root, "verify", "--mode", "synthetic", "--output", out)
    assert code == 0 and verified["backup_integrity_verified"]
    captured = fingerprint(out)
    code, repeated = cli(root, "capture", *args, "--output", out, "--private-output")
    assert code == 2 and not repeated["backup_created"] and fingerprint(out) == captured
    assert fingerprint(root) == before and active.read_bytes() == current and database.get_db_path() == active


@pytest.mark.parametrize("damage", ["secret", "unknown", "bad_toml", "mismatch", "relative", "missing"])
def test_config_never_dumped_or_copied_and_unknown_location_blocks(prepared, tmp_path, damage):
    p = prepared / "runtime.toml"
    data = p.read_text()
    if damage == "secret":
        data += 'api_token = "DO-NOT-LEAK-private-value"\n'
    elif damage == "unknown":
        data += 'unreviewed = "DO-NOT-LEAK-private-value"\n'
    elif damage == "bad_toml":
        data += "DO-NOT-LEAK-private-value = [ broken"
    elif damage == "mismatch":
        data = "[runtime]\ndb_path = " + json.dumps(str(tmp_path / "DO-NOT-LEAK-private-value.db"))
    elif damage == "relative":
        data = '[runtime]\ndb_path = "DO-NOT-LEAK-private-value.db"'
    if damage == "missing":
        p.unlink()
    else:
        p.write_text(data)
    out = tmp_path.with_name(tmp_path.name + "-backup")
    before = fingerprint(prepared)
    r = run(prepared, out)
    assert r["status"] == "blocked" and not out.exists() and not list(tmp_path.glob(".installed-evidence-*"))
    assert "DO-NOT-LEAK" not in json.dumps(r) and fingerprint(prepared) == before


def test_filename_schema_and_declared_label_never_prove_installed_origin(prepared):
    r = run(prepared, declared_version="5.2.4", package=prepared / "KOMI_Report_V5_2_4_Installer.exe")
    assert r["status"] == "inventory_hold" and r["schema_version"] == 35
    assert r["declared_version"] == "5.2.4" and not r["version_verified"]
    assert r["artifacts"][0]["file_version_claim"] is None and not r["artifacts"][0]["catalogue_matches"]
    assert not r["artifacts"][0]["executed"] and not r["artifacts"][0]["authenticity_verified"]


def test_operator_mode_remains_hold_without_admission_and_never_uses_fixture_provenance(prepared, tmp_path):
    (prepared / "baseline.json").write_text("not parsed as installed provenance")
    r = tool.collect(
        prepared,
        "data/baseline.sqlite3",
        "runtime.toml",
        mode="operator",
        declared_version="5.2.17",
        output=tmp_path.with_name(tmp_path.name + "-operator-backup"),
        prepared_copy=True,
        private_output=True,
    )
    assert r["status"] == "inventory_hold" and r["format"] == tool.FORMATS["operator"] and r["backup_created"]
    assert not r["installed_origin_verified"] and not r["import_allowed"]
    with pytest.raises(tool.PreviewBlocked, match="synthetic_operator_evidence_mismatch"):
        tool.verify(tmp_path.with_name(tmp_path.name + "-operator-backup"), mode="synthetic")


@pytest.mark.parametrize("damage", ["changed", "missing", "extra", "promoted", "mode", "manifest_injection"])
def test_backup_tamper_and_fake_promotion_fail_closed_and_manifest_text_is_not_echoed(prepared, tmp_path, damage):
    out = tmp_path.with_name(tmp_path.name + "-backup")
    assert run(prepared, out)["backup_created"]
    manifest = out / "private-manifest.json"
    record = json.loads(manifest.read_text())
    if damage in ("changed", "missing"):
        p = next((out / "payload/imported").rglob("*.csv"))
        if damage == "changed":
            p.write_bytes(b"changed")
        else:
            p.unlink()
    elif damage == "extra":
        (out / "payload/credentials.json").write_text("DO-NOT-LEAK-private-value")
    elif damage == "promoted":
        record["summary"]["installed_origin_verified"] = True
    elif damage == "mode":
        record["mode"] = "operator"
        record["format"] = tool.FORMATS["operator"]
    else:
        record["summary"]["private-name"] = "DO-NOT-LEAK-private-value"
    manifest.write_text(json.dumps(record))
    code, result = cli(prepared, "verify", "--mode", "synthetic", "--output", out)
    assert code == (0 if damage == "manifest_injection" else 2), result
    assert "DO-NOT-LEAK" not in json.dumps(result) and not result["import_allowed"]


@pytest.mark.parametrize("damage", ["none", "missing", "changed", "outside", "duplicate"])
def test_archive_references_use_existing_recovery_path_without_guessing(prepared, tmp_path, damage):
    p = add_reference(prepared, duplicate=damage == "duplicate")
    if damage == "missing":
        p.unlink()
    elif damage == "changed":
        p.write_bytes(b"changed")
    elif damage == "outside":
        with closing(sqlite3.connect(prepared / "data/baseline.sqlite3")) as conn, conn:
            conn.execute("UPDATE web_observation_archives SET relative_path='../outside'")
    out = tmp_path.with_name(tmp_path.name + "-backup")
    before = fingerprint(prepared)
    r = run(prepared, out)
    assert fingerprint(prepared) == before
    if damage == "none":
        assert r["backup_created"] and r["referenced_archives"] == 1
        assert tool.verify(out, mode="synthetic")["backup_integrity_verified"]
    else:
        assert r["status"] == "blocked" and not out.exists()


@pytest.mark.parametrize("damage", ["none", "truncated", "checksum", "header"])
def test_wal_committed_row_survives_and_corrupt_wal_never_silently_falls_back(prepared, tmp_path, damage):
    source = prepared / "data/baseline.sqlite3"
    with closing(sqlite3.connect(source)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO settings(key,value) VALUES('wal_only_fixture','committed-value')")
        writer.commit()
        copied = tmp_path / "closed"
        shutil.copytree(prepared, copied)
    (copied / "runtime.toml").write_text(
        "[runtime]\ndb_path = " + json.dumps(str(copied / "data/baseline.sqlite3")) + "\n"
    )
    wal = copied / "data/baseline.sqlite3-wal"
    raw = bytearray(wal.read_bytes())
    if damage == "truncated":
        raw = raw[:-1]
    elif damage == "checksum":
        raw[-1] ^= 1
    elif damage == "header":
        raw[0] = 0
    wal.write_bytes(raw)
    before = fingerprint(copied)
    out = tmp_path.with_name(tmp_path.name + "-backup")
    r = run(copied, out)
    assert fingerprint(copied) == before
    if damage == "none":
        assert r["backup_created"] and r["wal"]["commit_frames"] >= 1, r
        with closing(sqlite3.connect(out / "payload/database.sqlite3")) as conn:
            assert conn.execute("SELECT value FROM settings WHERE key='wal_only_fixture'").fetchone() == (
                "committed-value",
            )
    else:
        assert r["status"] == "blocked" and not out.exists()


@pytest.mark.parametrize("damage", ["hardlink", "collision", "credential", "reparse"])
def test_links_collision_and_stored_secrets_refused_without_leaks(prepared, tmp_path, damage, monkeypatch):
    if damage == "hardlink":
        os.link(prepared / "data/baseline.sqlite3", prepared / "data/second.db")
    elif damage == "collision":
        (prepared / "data/imported/Case.csv").write_text("a")
        (prepared / "data/imported/case.csv").write_text("b")
        if len(list((prepared / "data/imported").glob("*ase.csv"))) < 2:
            # On a case-insensitive FS use distinct NFC-equivalent names.
            (prepared / "data/imported/Case.csv").unlink()
            (prepared / "data/imported/é.csv").write_text("a")
            (prepared / "data/imported/é.csv").write_text("b")
    elif damage == "credential":
        with closing(sqlite3.connect(prepared / "data/baseline.sqlite3")) as conn, conn:
            conn.execute("INSERT INTO settings VALUES('web_password','DO-NOT-LEAK-private-value')")
    else:
        original = Path.lstat
        from types import SimpleNamespace

        def changed(path):
            x = original(path)
            if path == prepared / "runtime.toml":
                fields = {k: getattr(x, k) for k in dir(x) if k.startswith("st_")}
                fields["st_file_attributes"] = 1024
                return SimpleNamespace(**fields)
            return x

        # Exercise the generic reparse gate without creating a privileged link.
        monkeypatch.setattr(tool, "ordinary", lambda p, **kw: original(p))
        monkeypatch.setattr(Path, "lstat", changed)
    r = run(prepared, tmp_path.with_name(tmp_path.name + "-backup"))
    assert r["status"] == "blocked" and "DO-NOT-LEAK" not in json.dumps(r), r


def test_source_mutation_cleanup_and_no_original_sqlite_connection(prepared, tmp_path, monkeypatch):
    original = tool.backup_database

    def changed(*a, **kw):
        result = original(*a, **kw)
        (prepared / "runtime.toml").write_text((prepared / "runtime.toml").read_text() + "\n")
        return result

    monkeypatch.setattr(tool, "backup_database", changed)
    actual = sqlite3.connect

    def connection(path, *a, **kw):
        assert str(prepared) not in str(path), "Original source SQLite was connected"
        return actual(path, *a, **kw)

    monkeypatch.setattr(sqlite3, "connect", connection)
    r = run(prepared, tmp_path.with_name(tmp_path.name + "-backup"))
    assert r["status"] == "blocked" and not (tmp_path.with_name(tmp_path.name + "-backup")).exists()
    assert not list(tmp_path.glob(".installed-evidence-*"))


@pytest.mark.parametrize("where", ["source", "exists", "active"])
def test_destination_does_not_overlap_or_overwrite(prepared, tmp_path, where):
    out = {
        "source": prepared / "backup",
        "exists": tmp_path.with_name(tmp_path.name + "-backup"),
        "active": Path(database.get_db_path()).parent / "backup",
    }[where]
    if where == "exists":
        out.mkdir()
        (out / "keep").write_text("keep")
    r = run(prepared, out)
    assert r["status"] == "blocked"
    if where == "exists":
        assert (out / "keep").read_text() == "keep"


def test_windows_fixed_version_resource_is_read_without_executing_selected_file():
    result = tool.artifact(Path(sys.executable).resolve(), "installed_executable")
    assert result["executed"] is False and result["authenticity_verified"] is False
    if os.name == "nt":
        # Pinned CPython 3.14.10 Windows PE resource, observed independently in
        # Windows CI. FileVersion encodes release/build; it is not ProductVersion.
        assert result["file_version_claim"] == "3.14.10150.1013", result
    else:
        assert result["file_version_claim"] is None


def test_cli_argument_errors_never_echo_private_values(prepared):
    code, r = cli(prepared, "inventory", "--unknown-DO-NOT-LEAK-private-value")
    assert code == 2 and r["issues"] == ["arguments_invalid"] and "DO-NOT-LEAK" not in json.dumps(r)


@pytest.mark.parametrize("mode", tool.FORMATS)
def test_neither_evidence_format_is_accepted_as_application_provenance(prepared, mode):
    from services.import_preview import provenance_check

    class NoConnection:
        def execute(self, *a):
            pytest.fail("New evidence format reached fixture admission")

    with pytest.raises(tool.PreviewBlocked, match="source_version_provenance_unverified"):
        provenance_check(NoConnection(), {"version": "5.2.17", "kind": tool.FORMATS[mode]})


def test_acknowledgements_required_before_capture(prepared, tmp_path):
    out = tmp_path.with_name(tmp_path.name + "-backup")
    r = run(prepared, out, prepared_copy=False)
    assert r["issues"] == ["authorized_prepared_copy_required"] and not out.exists()
    r = tool.collect(
        prepared,
        "data/baseline.sqlite3",
        "runtime.toml",
        mode="synthetic",
        declared_version="5.2.17",
        output=out,
        prepared_copy=True,
    )
    assert r["issues"] == ["private_local_destination_acknowledgement_required"] and not out.exists()


def test_interruption_discards_only_owned_partial_backup(prepared, tmp_path, monkeypatch):
    before = fingerprint(prepared)

    def interrupted(*a, **kw):
        raise OSError("DO-NOT-LEAK-private-value")

    monkeypatch.setattr(tool, "backup_database", interrupted)
    out = tmp_path.with_name(tmp_path.name + "-backup")
    r = run(prepared, out)
    assert r["status"] == "blocked" and r["issues"] == ["evidence_unavailable"]
    assert not out.exists() and not list(out.parent.glob(".installed-evidence-*"))
    assert fingerprint(prepared) == before


def test_directory_symlink_or_windows_junction_cannot_select_a_source(prepared, tmp_path):
    link = tmp_path / "linked-source"
    if os.name == "nt":
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(prepared)], capture_output=True, check=True
        )
    else:
        link.symlink_to(prepared, target_is_directory=True)
    r = run(link)
    assert r["status"] == "blocked" and r["issues"] == ["linked_path_refused"]


def test_relabelled_wal_backup_is_refused_before_sqlite_can_create_sidecars(prepared, tmp_path, monkeypatch):
    out = tmp_path.with_name(tmp_path.name + "-backup")
    assert run(prepared, out)["backup_created"]
    database_path = out / "payload/database.sqlite3"
    sealed_bytes = database_path.read_bytes()
    manifest_bytes = (out / "private-manifest.json").read_bytes()
    with closing(sqlite3.connect(database_path)) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    record_path = out / "private-manifest.json"
    record = json.loads(record_path.read_text())
    record["retained_files"] = tool.payload_inventory(out)
    record["summary"]["snapshot"]["sha256"] = tool.read_file(database_path)["sha256"]
    record_path.write_text(json.dumps(record))
    before = fingerprint(out)

    def forbidden(*a, **kw):
        pytest.fail("Unsealed backup reached SQLite; could create WAL/SHM")

    monkeypatch.setattr(sqlite3, "connect", forbidden)
    with pytest.raises(tool.PreviewBlocked, match="backup_database_unsealed"):
        tool.verify(out, mode="synthetic")
    assert fingerprint(out) == before
    monkeypatch.undo()
    database_path.write_bytes(sealed_bytes)
    record_path.write_bytes(manifest_bytes)
    actual = sqlite3.connect

    def scratch_only(path, *a, **kw):
        assert str(out) not in str(path), "Verifier connected to inspected backup"
        return actual(path, *a, **kw)

    monkeypatch.setattr(sqlite3, "connect", scratch_only)
    assert tool.verify(out, mode="synthetic")["backup_integrity_verified"]
