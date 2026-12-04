"""Exercise registration and permanent Emergency activation from an installed Unified fixture.

The parent runs this with the installer-bundled Python on a disposable Windows
runner. Only the Host transport is simulated. The wizard, SQLite, worker and
registration vault use the installed product code.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import base64
import importlib.util
import secrets
import subprocess
import sys
from unittest.mock import patch
from time import monotonic, sleep
from uuid import uuid4


class LabFailure(RuntimeError):
    """Messages are static labels safe to print on a public runner."""


def require(condition, stage):
    if not condition:
        raise LabFailure(stage)


def wait_for(app, condition, stage):
    deadline = monotonic() + 20
    while monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        sleep(0.02)
    raise LabFailure(stage)


class FixtureTransport:
    def __init__(self, success=False):
        self.success = success
        self.calls = 0

    def request(self, *, url, headers, body, timeout):
        from services.v5_2_client import V52TransportResponse

        self.calls += 1
        require(url == "http://127.0.0.1/api/v1/installations/register", "unexpected_transport")
        if not self.success:
            return V52TransportResponse(503, {}, b"{}")
        request = json.loads(body)
        response = {
            "schema_version": request["schema_version"],
            "installation_id": request["installation_id"],
            "registration_status": "registered",
            "registered_at": request["created_at"],
            "installation_token": secrets.token_urlsafe(32),
            "token_type": "Bearer",
            "expires_in": 86400,
            "next_status_after_seconds": 21600,
            "next_meter_after_seconds": 21600,
        }
        return V52TransportResponse(200, {}, json.dumps(response).encode())


def coordinator(transport, vault):
    from services.v5_2_client import V52ContractClient, V52RuntimeConfig
    from services.v5_2_runtime import V52RuntimeCoordinator

    client = V52ContractClient(V52RuntimeConfig("http://127.0.0.1", "local"), transport=transport)
    return V52RuntimeCoordinator(client, vault=vault)


def wizard_flow(app, installation_id, vault, signer=None):
    from PyQt6.QtCore import QCoreApplication, QEvent
    from PyQt6.QtWidgets import QDialog, QFileDialog
    from ui.setup.wizard import SetupWizardV5

    transport = FixtureTransport(success=signer is None)
    runtime = coordinator(transport, vault)
    wizard = SetupWizardV5(registration_runtime=runtime, legacy_source_paths=[], lab_mode=True)
    accepted = QDialog.DialogCode.Accepted
    try:
        wizard.show()
        # Enter where local setup hands off to registration. Discovery/printing
        # are separate physical UAT and are not started on a hosted runner.
        wizard.discovered_devices = [{"serial": "LAB-FIXTURE", "model": "Synthetic printer",
                                      "selected": True, "slot": 0}]
        wizard._complete_setup_registration("Synthetic installer lab", "online", installation_id)
        if signer is None:
            wait_for(app, lambda: wizard.result() == accepted, "online_wizard")
            require(transport.calls == 1 and runtime.snapshot()["status"] == "registered"
                    and runtime.usage_eligibility()[0], "online_registration")
            return

        wait_for(app, lambda: wizard.registration_offline_button.isVisible(), "failure_dialog")
        require(transport.calls == 1 and runtime.snapshot()["status"] == "retrying"
                and not runtime.usage_eligibility()[0], "online_failure")
        wizard.registration_offline_button.click()
        dialog = wizard._emergency_dialog
        from services.emergency_activation import issuer_keys
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        helper_path = Path(__file__).resolve().with_name("emergency_grant_fixture.py")
        spec = importlib.util.spec_from_file_location("lab_only_issuer", helper_path)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        public = base64.urlsafe_b64encode(signer.public_key().public_bytes_raw()).decode().rstrip("=")
        matching = [kid for kid, key in issuer_keys().items() if key == public]
        require(len(matching) == 1, "fixture_signer_not_bundled")
        request_path = Path(os.environ["KOMI_APP_HOME"]) / "device.komirequest"
        grant_path = request_path.with_suffix(".komilicense")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(request_path), "")):
            dialog.export_button.click()
        request = json.loads(request_path.read_text(encoding="utf-8"))
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(grant_path), "")):
            for issuer in (Ed25519PrivateKey.generate(), signer):
                grant = helper.signed_grant(request, issuer, matching[0])
                grant_path.write_text(json.dumps(grant), encoding="utf-8")
                dialog.import_button.click()
                wait_for(app, lambda: dialog.thread is None, "activation_worker")
                if issuer is not signer:
                    require(dialog.isVisible() and not runtime.emergency_active()
                            and wizard.result() != accepted, "unknown_issuer")
        require(wizard.result() == accepted and runtime.usage_eligibility() == (True, "emergency_offline"),
                "emergency_activation")
        require(runtime.processor.run_once(force_recovery=True) is False and transport.calls == 1,
                "unexpected_host_after_activation")
    finally:
        runtime.stop(wait=True)
        wizard.close()
        wizard.deleteLater()
        runtime.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def verify_restart(vault):
    transport = FixtureTransport()
    runtime = coordinator(transport, vault)
    try:
        runtime.start()
        require(runtime.snapshot().get("emergency_active") is True and not runtime.timer.isActive()
                and runtime.usage_eligibility() == (True, "emergency_offline"), "fresh_process_receipt")
        runtime.processor.run_once(force_recovery=True)
        require(transport.calls == 0, "fresh_process_host_request")
    finally:
        runtime.stop(wait=True)


def run_lab(args):
    require(sys.platform == "win32" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_OS") == "Windows",
            "requires_disposable_windows_runner")
    temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    for path in (args.app_root, args.work_dir, args.fixture_signing_key_file, args.evidence):
        if path is not None:
            require(temp in path.resolve().parents, "requires_runner_temp_paths")
    root, work = args.app_root.resolve(), args.work_dir.resolve()
    require(Path(sys.executable).resolve() == root / "runtime" / "python.exe", "installed_python_required")
    require(not work.is_relative_to(root), "separate_runtime_data_required")
    if args.restart:
        require(args.fixture_signing_key_file is None and args.evidence is None
                and (work / "emergency.sqlite3").is_file(), "invalid_restart_inputs")
    else:
        require(args.fixture_signing_key_file and args.evidence and not args.evidence.exists(), "invalid_lab_inputs")
        work.mkdir(exist_ok=False)

    os.environ.update(QT_QPA_PLATFORM="offscreen", KOMI_DISCOVERY_DISABLED="1", KOMI_APP_HOME=str(work),
                      KOMI_RUNTIME_CONFIG=str(work / "runtime.toml"), KOMI_LOG_DIR=str(work / "logs"),
                      KOMI_DB_PATH=str(work / "emergency.sqlite3"))
    os.chdir(work)

    def deny_network(event, _args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
            raise LabFailure("unexpected_socket_activity")

    sys.addaudithook(deny_network)
    # The installed Python's ._pth includes its own ../source. Adding the
    # checkout to sys.path here would invalidate the installed-code evidence.
    import database
    from PyQt6.QtWidgets import QApplication
    from services import emergency_activation
    from services.build_edition import BUILD_EDITION
    from services.installation_identity import installation_private_key_reference
    from services.registration_vault import installation_token_reference, platform_registration_secret_store
    from ui.setup import wizard

    source = root / "source"
    for module in (database, emergency_activation, wizard):
        require(Path(module.__file__).resolve().is_relative_to(source), "checkout_source_import")
    require(BUILD_EDITION == "normal" and emergency_activation.bundle_path().resolve()
            == root / "runtime-config" / "public-verification-keys.json", "unexpected_installed_edition")
    app = QApplication([])
    vault = platform_registration_secret_store()
    if args.restart:
        verify_restart(vault)
        return

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    fixture = Ed25519PrivateKey.from_private_bytes(args.fixture_signing_key_file.read_bytes())
    refs = []
    try:
        for scenario, signer in (("online", None), ("emergency", fixture)):
            database.set_db_path(work / (scenario + ".sqlite3"))
            database.init_db()
            identity = str(uuid4())
            owned = [installation_private_key_reference(identity), installation_token_reference(identity),
                     emergency_activation.grant_reference(identity), emergency_activation.device_key_reference(identity),
                     emergency_activation.pending_request_reference(identity)]
            require(all(vault.load(ref) is None for ref in owned), "vault_fixture_collision")
            refs.extend(owned)
            wizard_flow(app, identity, vault, signer)
        subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--restart",
                        "--app-root", str(root), "--work-dir", str(work)], check=True, timeout=60)
    finally:
        for ref in refs:
            vault.delete(ref)
        require(all(vault.load(ref) is None for ref in refs), "vault_cleanup")
    evidence = dict.fromkeys(("online_registered", "failure_offered_emergency", "wrong_issuer_rejected",
                              "signed_request_exported", "emergency_accepted", "restart_offline",
                              "no_host_after_activation", "vault_cleaned"), True)
    with args.evidence.open("x", encoding="utf-8") as out:
        json.dump(evidence, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-root", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--fixture-signing-key-file", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--restart", action="store_true", help=argparse.SUPPRESS)
    try:
        run_lab(parser.parse_args())
    except LabFailure as error:
        sys.exit(f"Installed UI lab failed ({error}).")
    except Exception as error:
        sys.exit(f"Installed UI lab failed ({type(error).__name__}).")
