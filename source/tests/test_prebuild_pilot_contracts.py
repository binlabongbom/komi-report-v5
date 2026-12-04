"""Pre-build metadata/source contracts only; no executable or installer fixture."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from komi_version import APP_VERSION, require_current_release
from services import update_service as updates
from services.update_coordinator import ApplyCoordinator
from tools import build_windows_rc as builder
from tools.build_customer_delivery import CustomerDeliveryError, verify_windows
from tools.release_evidence import (
    CLOSED_PILOT_RUNTIME_SHA256, PILOT_UPDATE_STATE, ReleaseContractError,
    assert_no_update_runtime_paths, assert_registration_fail_closed_payload,
    assert_update_runtime_profile, validate_update_runtime_profile, write_release_evidence,
)
from tools.version_gate import assert_current_version_alignment

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def staged(tmp_path):
    root = tmp_path / "source-only-stage"
    for relative in CLOSED_PILOT_RUNTIME_SHA256:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    return root


def test_current_metadata_and_actual_qt_identity_are_5_3_0():
    import config
    from PyQt6.QtWidgets import QApplication
    from services.application_identity import configure_qt_application_identity
    assert APP_VERSION == config.APP_VER == config.PACKAGE_VERSION == "5.3.0"
    assert_current_version_alignment()
    app = QApplication.instance()
    configure_qt_application_identity(app, version=config.APP_VER)
    assert app.applicationVersion() == "5.3.0"


@pytest.mark.parametrize("version", ["5.2.18", "5.2.4", "5.1.0", "5.4.0", "5.3", "5.3.00", "5.3.0rc1"])
def test_old_or_ambiguous_new_build_identity_is_rejected(version):
    with pytest.raises(RuntimeError, match="5.3.x"):
        require_current_release(version)


def test_exact_closed_source_needs_explicit_profile_and_never_enables_policy(staged, monkeypatch):
    with pytest.raises(ReleaseContractError, match="Phase 3 Update"):
        assert_update_runtime_profile(staged)
    assert assert_update_runtime_profile(staged, profile="closed-pilot") == PILOT_UPDATE_STATE
    monkeypatch.setenv("KOMI_UPDATE_ENABLED", "1")  # No environment-based admission or broker loader exists.
    assert updates.TRUSTED_POLICY_SHA256 is None and updates.configured_policy() is None
    with pytest.raises(updates.UpdateBlocked, match="native_coordinator_unavailable"):
        ApplyCoordinator(None).apply(None, confirmed=True)


@pytest.mark.parametrize("relative", list(CLOSED_PILOT_RUNTIME_SHA256))
def test_each_missing_reviewed_component_fails_closed(staged, relative):
    (staged / relative).unlink()
    with pytest.raises(ReleaseContractError, match="missing"):
        assert_update_runtime_profile(staged, profile="closed-pilot")


@pytest.mark.parametrize("change", ["policy_pin", "broker", "ui_factory", "comment"])
def test_modified_code_or_enabling_policy_is_not_grandfathered_by_filename(staged, change):
    relative = {"policy_pin": "source/services/update_service.py", "broker": "source/services/update_coordinator.py",
                "ui_factory": "source/ui/update_panel.py", "comment": "source/services/update_service.py"}[change]
    path = staged / relative
    text = path.read_text()
    if change == "policy_pin":
        text = text.replace("TRUSTED_POLICY_SHA256 = None", 'TRUSTED_POLICY_SHA256 = "' + "a" * 64 + '"')
    elif change == "broker":
        text = text.replace("broker=None", 'broker="unapproved-native"')
    elif change == "ui_factory":
        text += "\nUNAPPROVED_APPLY = True\n"
    else:
        text += "\n# unreviewed change\n"
    path.write_text(text)
    with pytest.raises(ReleaseContractError, match="differs from reviewed"):
        assert_update_runtime_profile(staged, profile="closed-pilot")


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["LF", "CRLF"])
def test_standard_checkout_line_endings_preserve_reviewed_source_semantics(staged, newline):
    for relative in CLOSED_PILOT_RUNTIME_SHA256:
        path = staged / relative
        canonical = path.read_bytes().replace(b"\r\n", b"\n")
        path.write_bytes(canonical.replace(b"\n", newline))
    assert assert_update_runtime_profile(staged, profile="closed-pilot") == PILOT_UPDATE_STATE


@pytest.mark.parametrize("name,text", [
    ("runtime-config/approved-updates.json", "{}"),
    ("source/services/update_native_broker.py", "# no activation markers needed\n"),
    ("source/services/update_client.py", "# bare updater module\n"),
    ("source/services/unreviewed.py", "from services import update_service\n"),
    ("source/services/unreviewed.py", "from ui.update_panel import UpdatePanel\n"),
    ("source/services/unreviewed.py", 'TRUSTED_POLICY_SHA256 = "unapproved"\n'),
    ("source/services/unreviewed.py", 'KOMI_UPDATE_URL = "https://fixture.invalid"\n'),
])
def test_extra_policy_broker_transport_or_wiring_is_rejected(staged, name, text):
    path = staged / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    with pytest.raises(ReleaseContractError, match="unapproved Update activation"):
        assert_update_runtime_profile(staged, profile="closed-pilot")


def test_hardlink_is_not_a_reviewed_local_source_copy(staged):
    path = staged / "source/services/update_service.py"
    os.link(path, path.with_name("duplicate.py"))
    with pytest.raises(ReleaseContractError, match="ordinary bounded"):
        assert_update_runtime_profile(staged, profile="closed-pilot")


@pytest.mark.parametrize("profile", ["production", "enabled", "native-ready", "", True])
def test_profile_cannot_enable_update_by_claiming_prerequisites(profile):
    with pytest.raises(ReleaseContractError):
        validate_update_runtime_profile(profile)


def test_closed_profile_cannot_request_customer_output_even_with_claimed_evidence(staged):
    with pytest.raises(ReleaseContractError, match="customer/production"):
        assert_update_runtime_profile(staged, profile="closed-pilot", customer_release=True)


@pytest.mark.parametrize("state", [PILOT_UPDATE_STATE, None, "enabled-and-approved"])
def test_delivery_refuses_closed_missing_or_unapproved_update_claims_before_artifact_access(tmp_path, state):
    from tools.build_customer_delivery import VERSION
    manifest = {"version": VERSION, "source_commit": "a" * 40,
                "release_profile": "customer-production-behavior", "update_runtime": state,
                "signing": "verified", "production_go": True,
                "joint_staging_e2e": {"verified": True}}
    (tmp_path / "WINDOWS_MANIFEST.json").write_text(json.dumps(manifest))
    with pytest.raises(CustomerDeliveryError, match="cannot promote"):
        verify_windows(tmp_path, "a" * 40)
    assert not list(tmp_path.glob("*.exe"))


def test_metadata_evidence_cannot_self_promote_closed_pilot(staged, tmp_path):
    # A text input is only for exercising manifest/hash contracts, never a PE.
    artifact = tmp_path / "synthetic-metadata.artifact"
    artifact.write_text("inert metadata input")
    manifest = write_release_evidence(artifact=artifact, payload_root=staged, output_dir=tmp_path / "evidence",
        version=APP_VERSION, source_commit="a" * 40, source_state="clean", target="Windows x64",
        build_environment="metadata-contract-only", signing="unsigned-blocked",
        requirements_lock=ROOT / "source/requirements-windows-x64.lock.txt", package_lock=ROOT / "web/package-lock.json",
        update_runtime_profile="closed-pilot")
    assert manifest["version"] == "5.3.0" and manifest["update_runtime"] == PILOT_UPDATE_STATE
    assert manifest["release_decision"] == "HOLD" and manifest["production_go"] is False
    assert manifest["installed_acceptance_proven"] is False
    with pytest.raises(ReleaseContractError, match="customer/production"):
        write_release_evidence(artifact=artifact, payload_root=staged, output_dir=tmp_path / "rejected",
            version=APP_VERSION, source_commit="a" * 40, source_state="clean", target="Windows x64",
            build_environment="metadata-contract-only", signing="verified",
            requirements_lock=ROOT / "source/requirements-windows-x64.lock.txt", package_lock=ROOT / "web/package-lock.json",
            update_runtime_profile="closed-pilot", customer_release=True)
    assert not (tmp_path / "rejected").exists() and not list(tmp_path.rglob("*.exe"))


def test_registration_and_default_update_absence_guards_stay_strict(staged):
    with pytest.raises(ReleaseContractError, match="Phase 3 Update"):
        assert_no_update_runtime_paths(staged)
    path = staged / "registration-policy.json"
    path.write_text("{}")
    with pytest.raises(ReleaseContractError, match="must not enable Registration"):
        assert_registration_fail_closed_payload(staged)


def test_real_builder_cli_rejects_customer_pilot_combination_before_any_build(tmp_path):
    result = subprocess.run([sys.executable, "-m", "tools.build_windows_rc", "--closed-update-pilot",
        "--customer-release", "--preflight-only", "--output", str(tmp_path / "must-not-exist")],
        cwd=ROOT / "source", capture_output=True, text=True, timeout=30)
    assert result.returncode != 0 and "customer/production" in result.stderr
    assert not (tmp_path / "must-not-exist").exists() and not list(tmp_path.rglob("*.exe"))


def test_preflight_reuses_real_source_staging_without_download_compile_or_launch(monkeypatch):
    for name in ("build_payload", "compile_installer", "download_python_runtime", "install_node_runtime", "build_web_runtime_seed"):
        monkeypatch.setattr(builder, name, lambda *a, **k: pytest.fail("metadata preflight attempted a build"))
    monkeypatch.delenv("KOMI_OFFLINE_LICENSE_PUBLIC_KEYS_BUILD_FILE", raising=False)
    report = builder.preflight_build_contract(update_runtime_profile="closed-pilot", unified=True)
    assert report["metadata_contract_ready"] and report["installer_built"] is False
    assert report["pilot_build_ready"] is False and "authorized_public_issuer_bundle_required" in report["blockers"]
    assert report["production_go"] is False and report["customer_release_approved"] is False


def test_preflight_can_report_only_pilot_build_readiness_under_explicit_host_and_source_standins(monkeypatch):
    monkeypatch.setattr(builder, "source_identity", lambda *_: ("a" * 40, "clean"))
    monkeypatch.setattr(builder, "require_windows_x64", lambda: {"platform": "win32", "machine": "amd64"})
    report = builder.preflight_build_contract(update_runtime_profile="closed-pilot", unified=False)
    assert report["pilot_build_ready"] is True and not report["blockers"]
    assert report["pilot_acceptance_proven"] is False and report["production_go"] is False
    assert report["installer_built"] is False
