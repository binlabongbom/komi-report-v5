import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from services import build_edition, emergency_activation
from PyQt6.QtWidgets import QApplication
from services.v5_2_runtime import V52RuntimeCoordinator
from test_v5_2_runtime import FakeClient, FakeDevices, INSTALLATION_ID, _configured
from services.registration_vault import SessionRegistrationSecretStore


def test_issuer_command_validates_signed_requests_and_grants_one_installation(tmp_path, monkeypatch, capsys):
    source = Path(__file__).resolve().parents[2] / "tools/issuer/issue_emergency_grant.py"
    spec = importlib.util.spec_from_file_location("test_issuer_operator", source)
    operator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(operator)
    signer = Ed25519PrivateKey.generate()
    password = secrets.token_urlsafe(20)
    pem = tmp_path / "issuer.pem"
    pem.write_bytes(signer.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.BestAvailableEncryption(password.encode())))
    monkeypatch.setattr(operator.getpass, "getpass", lambda _: password)
    pub = base64.urlsafe_b64encode(signer.public_key().public_bytes_raw()).rstrip(b"=").decode()
    bundle = tmp_path / "issuer.json"
    bundle.write_text(json.dumps({"schema_version": 1, "algorithm": "Ed25519",
                                  "keys": [{"kid": "fixture", "public_key_base64url": pub}]}))
    monkeypatch.setattr(emergency_activation, "bundle_path", lambda: bundle)
    monkeypatch.setattr(build_edition, "EMERGENCY_TRUST_BUNDLE_SHA256", hashlib.sha256(bundle.read_bytes()).hexdigest())
    app = QApplication.instance() or QApplication([])
    vault = SessionRegistrationSecretStore()
    runtime = V52RuntimeCoordinator(FakeClient([]), state_repository=_configured(), vault=vault, device_repository=FakeDevices())
    req = tmp_path / "device.komirequest"
    runtime.create_emergency_request(req)
    request = json.loads(req.read_bytes())
    grant = tmp_path / "authorized.komilicense"
    args = ["--approved-request", str(req), "--kid", "fixture", "--issuer-keys", str(bundle),
            "--signing-key", str(pem), "--output", str(grant)]
    assert operator.main(args) == 0
    authorized = grant.read_bytes()
    try:
        runtime.activate_emergency(grant)
        assert runtime.usage_eligibility() == (True, "emergency_offline")
        other = SessionRegistrationSecretStore()
        emergency_activation.device_identity(other, INSTALLATION_ID, create_if_missing=True)
        with pytest.raises(emergency_activation.EmergencyActivationError):
            emergency_activation.EmergencyActivation(other).activate(INSTALLATION_ID, grant)
    finally:
        runtime.stop(wait=True)
        app.processEvents()
    assert operator.main(args) != 0 and grant.read_bytes() == authorized
    grant.unlink()
    req.write_text(json.dumps(dict(request, purpose="changed-after-signature")))
    assert operator.main(args) != 0 and not grant.exists()
    output = capsys.readouterr()
    assert password not in output.out + output.err
