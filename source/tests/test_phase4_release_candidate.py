from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from tools.build_windows_rc import (
    INNO_SCRIPT,
    RUNTIME_TOOL_FILES,
    START_CMD,
    START_VBS,
    copy_runtime_sources,
    remove_forbidden_dependency_assets,
    remove_node_build_tooling,
    source_identity,
    source_state_is_clean,
    stage_issuer_keys,
    write_hidden_launcher,
)
from tools.db_recovery import backup_database, inspect_database, restore_database
from tools.release_evidence import (
    ReleaseContractError,
    assert_native_payload_safe,
    assert_no_update_runtime_paths,
    assert_registration_fail_closed_payload,
    build_environment_label,
    cyclonedx_sbom,
    file_inventory,
    require_windows_x64,
)
from tools.release_safety import ReleaseSafetyError


def test_windows_rc_requires_target_native_x64_environment():
    assert require_windows_x64(platform_name="win32", machine="AMD64") == {
        "platform": "win32",
        "machine": "amd64",
        "evidence_level": "target-native-build",
    }

    with pytest.raises(ReleaseContractError, match="Windows x64"):
        require_windows_x64(platform_name="win32", machine="ARM64")
    with pytest.raises(ReleaseContractError, match="Windows x64"):
        require_windows_x64(platform_name="darwin", machine="arm64")


def test_environment_labels_never_promote_vm_or_arm_to_native():
    assert (
        build_environment_label(platform_name="win32", machine="AMD64", virtualized=False)
        == "windows-x64-native"
    )
    assert (
        build_environment_label(platform_name="win32", machine="AMD64", virtualized=True)
        == "windows-x64-vm-preflight"
    )
    assert (
        build_environment_label(platform_name="win32", machine="ARM64", virtualized=True)
        == "windows-arm64-vm-preflight"
    )


def test_update_runtime_gate_is_specific_and_fail_closed(tmp_path):
    safe = tmp_path / "safe"
    safe.mkdir()
    (safe / "model.py").write_text("updated_at = '2026-08-22'\n", encoding="utf-8")
    assert_no_update_runtime_paths(safe)

    unsafe = tmp_path / "unsafe"
    unsafe.mkdir()
    (unsafe / "update_client.py").write_text("KOMI_UPDATE_URL = 'https://invalid'\n", encoding="utf-8")
    with pytest.raises(ReleaseContractError, match="Phase 3 Update"):
        assert_no_update_runtime_paths(unsafe)


def test_registration_policy_artefact_is_never_packaged(tmp_path):
    (tmp_path / "source").mkdir()
    assert_registration_fail_closed_payload(tmp_path)

    (tmp_path / "registration-policy.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ReleaseContractError, match="must not enable Registration"):
        assert_registration_fail_closed_payload(tmp_path)


def test_legacy_registration_bootstrap_is_never_packaged(tmp_path):
    (tmp_path / "runtime-config").mkdir()
    (tmp_path / "runtime-config" / "komi-registration-bootstrap.dat").write_text(
        "legacy-shared-bootstrap",
        encoding="utf-8",
    )

    with pytest.raises(ReleaseContractError, match="must not enable Registration"):
        assert_registration_fail_closed_payload(tmp_path)


def test_inventory_is_sorted_and_hashes_each_payload_file(tmp_path):
    payload = tmp_path / "payload"
    payload.mkdir()
    (payload / "b.txt").write_text("b", encoding="utf-8")
    (payload / "a.txt").write_text("a", encoding="utf-8")

    inventory = file_inventory(payload)

    assert [item["path"] for item in inventory] == ["a.txt", "b.txt"]
    assert all(len(str(item["sha256"])) == 64 for item in inventory)


def test_sbom_covers_locked_python_and_web_dependencies(tmp_path):
    requirements = tmp_path / "requirements.lock.txt"
    requirements.write_text(
        "fastapi==0.141.1 \\\n+    --hash=sha256:abc\nPyQt6==6.10.2 \\\n+    --hash=sha256:def\n",
        encoding="utf-8",
    )
    package_lock = tmp_path / "package-lock.json"
    package_lock.write_text(
        json.dumps(
            {
                "packages": {
                    "": {"version": "5.1.0"},
                    "node_modules/next": {"version": "16.3.2"},
                    "node_modules/react": {"version": "19.2.8"},
                }
            }
        ),
        encoding="utf-8",
    )

    sbom = cyclonedx_sbom(
        version="5.1.0",
        source_commit="a" * 40,
        requirements_lock=requirements,
        package_lock=package_lock,
    )

    components = {(item["name"], item["version"]) for item in sbom["components"]}
    assert ("fastapi", "0.141.1") in components
    assert ("PyQt6", "6.10.2") in components
    assert ("next", "16.3.2") in components
    assert ("react", "19.2.8") in components


def test_offline_backup_and_restore_preserve_critical_counts(tmp_path):
    database = tmp_path / "KOMI_Report_V5.db"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE devices(id INTEGER PRIMARY KEY, name TEXT)")
        connection.execute("CREATE TABLE price_snapshot(id INTEGER PRIMARY KEY, cents INTEGER)")
        connection.execute("CREATE TABLE readings(id INTEGER PRIMARY KEY, total INTEGER)")
        connection.execute("CREATE TABLE billing_ledger(id INTEGER PRIMARY KEY, gross_cents INTEGER)")
        connection.execute("INSERT INTO devices(name) VALUES ('Synthetic device')")
        connection.execute("INSERT INTO price_snapshot(cents) VALUES (125)")
        connection.execute("INSERT INTO readings(total) VALUES (1000)")
        connection.execute("INSERT INTO billing_ledger(gross_cents) VALUES (125)")
        connection.execute("PRAGMA user_version=9")
        connection.commit()

    backup = tmp_path / "backup.db"
    backup_result = backup_database(database, backup)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("DELETE FROM devices")
        connection.execute("DELETE FROM billing_ledger")
        connection.commit()

    restored = restore_database(backup, database)

    assert backup_result["integrity"] == "ok"
    assert restored["critical_counts_match_backup"] is True
    assert restored["after"]["critical_counts"] == {
        "devices": 1,
        "price_snapshot": 1,
        "readings": 1,
        "billing_ledger": 1,
    }
    assert inspect_database(database)["user_version"] == 9
    assert restored["rollback_backup"]


def test_native_payload_allows_only_traced_dependency_roots(tmp_path):
    payload = tmp_path / "payload"
    dependency = payload / "web-runtime-seed" / "node_modules" / "next" / "dist" / "server.js"
    dependency.parent.mkdir(parents=True)
    dependency.write_text("export const version = 'synthetic';\n", encoding="utf-8")
    assert_native_payload_safe(payload)

    credential = payload / "web-runtime-seed" / "node_modules" / "next" / "test.pem"
    credential.write_text("synthetic", encoding="utf-8")
    with pytest.raises(ReleaseSafetyError, match="forbidden-file-type"):
        assert_native_payload_safe(payload)


def test_native_payload_allows_locked_dependency_code_examples_only(tmp_path):
    payload = tmp_path / "payload"
    dependency_code = (
        payload / "runtime" / "Lib" / "site-packages" / "pydantic" / "networks.py"
    )
    dependency_code.parent.mkdir(parents=True)
    dependency_code.write_text(
        "EXAMPLE = " + repr("https://user" + ":password@example.invalid") + "\n",
        encoding="utf-8",
    )
    assert_native_payload_safe(payload)

    credential = dependency_code.with_name("credentials.json")
    credential.write_text("{}\n", encoding="utf-8")
    with pytest.raises(ReleaseSafetyError, match="credential-file"):
        assert_native_payload_safe(payload)


def test_installer_is_per_user_stable_and_preserves_user_data():
    script = INNO_SCRIPT.read_text(encoding="utf-8")

    assert "AppId={{2977c0a7-1f44-57cc-92e7-f7412719fb67}" in script
    assert "PrivilegesRequired=lowest" in script
    assert "DefaultDirName={localappdata}\\Programs\\KOMI Report V5.3\n" in script
    assert "UsePreviousAppDir=no" in script
    assert 'Filename: "{sys}\\wscript.exe"' in script
    assert 'Parameters: """{app}\\{#AppLauncher}"""' in script
    assert '#define AppUserModelId "KonicaMinolta.KOMIReport.V53"' in script
    assert script.count('AppUserModelID: "{#AppUserModelId}"') == 4
    assert 'Filename: "{app}\\runtime\\pythonw.exe"; Parameters: """{app}\\source\\app.py"" --open-web"' in script
    assert "Check: ExistingWebShortcut" not in script
    assert "Check: ExistingDesktopShortcut" not in script
    assert "function ExistingDesktopShortcut(): Boolean;" not in script
    assert "[UninstallDelete]" not in script
    assert "KOMI Report V5\\KOMI_Report_V5.db" not in script


def test_rc_launcher_seeds_web_runtime_and_runs_canonical_source_layout():
    assert 'set "KOMI_PROJECT_ROOT=%~dp0"' in START_CMD
    assert 'set "PATH=%~dp0node-runtime;%PATH%"' in START_CMD
    assert 'robocopy "web-runtime-seed"' in START_CMD
    assert '"runtime\\pythonw.exe" "source\\app.py"' in START_CMD
    assert 'shell.Run command, 0, False' in START_VBS
    assert "db_recovery.py" in RUNTIME_TOOL_FILES


def test_unified_packaged_smoke_imports_from_staged_sources(tmp_path):
    staged_source = tmp_path / "source"
    copy_runtime_sources(staged_source)
    script = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from tools.edition_smoke import validate_edition\n"
        "print(json.dumps(validate_edition()))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script, str(staged_source)],
        check=True, capture_output=True, text=True, cwd=tmp_path, timeout=30,
    )
    assert json.loads(result.stdout) == {
        "edition": "normal",
        "host_transport_calls": 0,
        "offline_checks": "not-applicable",
    }


def test_unified_profile_pins_the_exact_public_issuer_bundle(tmp_path):
    import base64
    import hashlib
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    root = tmp_path / "payload"
    copy_runtime_sources(root / "source")
    key = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    entry = {"kid": "synthetic", "public_key_base64url": base64.urlsafe_b64encode(key).rstrip(b"=").decode()}
    supplied = tmp_path / "issuer.json"
    supplied.write_text(json.dumps({"algorithm": "Ed25519", "schema_version": 1, "keys": [entry]}))
    stage_issuer_keys(supplied, root, pin_emergency=True)
    digest = hashlib.sha256(supplied.read_bytes()).hexdigest()
    assert (root / "runtime-config/public-verification-keys.json").read_bytes() == supplied.read_bytes()
    assert f'EMERGENCY_TRUST_BUNDLE_SHA256 = "{digest}"' in (root / "source/services/build_edition.py").read_text()
    assert not (root / "source/tools/issue_emergency_grant.py").exists()


def test_hidden_launcher_is_ascii_without_utf8_bom(tmp_path):
    launcher = tmp_path / "START_KOMI_REPORT.vbs"

    write_hidden_launcher(launcher)

    raw = launcher.read_bytes()
    assert raw.startswith(b"Option Explicit\r\n")
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"shell.Run command, 0, False\r\n" in raw


def test_archived_source_commit_is_not_trusted_without_content_identity(tmp_path, monkeypatch):
    commit = "a" * 40
    (tmp_path / "SOURCE_COMMIT.txt").write_text(commit + "\n", encoding="ascii")
    monkeypatch.setattr("tools.build_windows_rc.PROJECT_ROOT", tmp_path)

    with pytest.raises(ReleaseContractError, match="identity verification failed"):
        source_identity(commit)


def test_verified_source_archive_is_a_clean_build_input():
    assert source_state_is_clean("clean") is True
    assert source_state_is_clean("archive-clean") is True
    assert source_state_is_clean("dirty") is False


def test_forbidden_dependency_assets_are_removed_before_packaging(tmp_path):
    payload = tmp_path / "payload"
    package = payload / "Lib" / "site-packages" / "synthetic_package"
    package.mkdir(parents=True)
    (package / "runtime.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "test-data.csv").write_text("synthetic,data\n", encoding="utf-8")
    (package / "compressed.csv.gz").write_text("synthetic,data\n", encoding="utf-8")
    (package / "debug.log").write_text("synthetic\n", encoding="utf-8")
    (package / "customer.komirequest").write_text("opaque\n", encoding="utf-8")
    (package / "customer.komilicense").write_text("opaque\n", encoding="utf-8")

    assert remove_forbidden_dependency_assets(payload) == 5
    assert (package / "runtime.py").is_file()
    assert not (package / "test-data.csv").exists()
    assert not (package / "compressed.csv.gz").exists()
    assert not (package / "debug.log").exists()
    assert not (package / "customer.komirequest").exists()
    assert not (package / "customer.komilicense").exists()


def test_node_build_tooling_is_removed_after_standalone_build(tmp_path):
    node_root = tmp_path / "node-runtime"
    npm_runtime = node_root / "node_modules" / "npm"
    npm_runtime.mkdir(parents=True)
    (node_root / "node.exe").write_bytes(b"runtime")
    (node_root / "npm.cmd").write_text("synthetic\n", encoding="utf-8")
    (npm_runtime / ".npmrc").write_text("synthetic\n", encoding="utf-8")

    assert remove_node_build_tooling(node_root) == 2
    assert (node_root / "node.exe").is_file()
    assert not (node_root / "npm.cmd").exists()
    assert not (node_root / "node_modules").exists()
