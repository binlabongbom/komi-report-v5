"""Local, permanent emergency activation with private build verification input.

No activation code or verification material is committed to source. Packaging
supplies the verifier privately; activation receipts stay in the account's OS
vault, bound to the installation. A settings flag alone grants no entitlement.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sys

from komi_snmp_profiler.credential_store import CredentialStoreError

_POLICY_NAME = 'emergency-policy.json'
_KDF_N, _KDF_R, _KDF_P = 131072, 8, 1


class EmergencyActivationError(ValueError):
    """A static, non-sensitive failure; never include entered text."""


def policy_path() -> Path:
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    return root / 'runtime-config' / _POLICY_NAME


def create_policy(code: str) -> dict:
    """Private build tooling only. Never serialize the entered code."""
    if not isinstance(code, str) or not code.strip() or len(code) > 128:
        raise EmergencyActivationError('invalid_activation_input')
    salt = secrets.token_bytes(32)
    return {'version': 1, 'kdf': 'scrypt', 'salt': salt.hex(),
            'verifier': _derive(code.strip(), salt).hex()}


def _derive(code: str, salt: bytes) -> bytes:
    digest = hashlib.sha256(code.encode('utf-8')).digest()
    return hashlib.scrypt(digest, salt=salt, n=_KDF_N, r=_KDF_R,
                          p=_KDF_P, dklen=32, maxmem=256 * 1024 * 1024)


def validate_policy(value: object) -> dict:
    if (not isinstance(value, dict) or set(value) != {'version', 'kdf', 'salt', 'verifier'}
            or type(value['version']) is not int or value['version'] != 1 or value['kdf'] != 'scrypt'):
        raise EmergencyActivationError('activation_unavailable')
    try:
        if any(not isinstance(value[key], str) or len(value[key]) != 64
               or len(bytes.fromhex(value[key])) != 32 for key in ('salt', 'verifier')):
            raise ValueError
    except (ValueError, TypeError):
        raise EmergencyActivationError('activation_unavailable') from None
    return dict(value)


def load_policy() -> dict:
    try:
        raw = policy_path().read_bytes()
        if not 0 < len(raw) <= 4096:
            raise ValueError
        return validate_policy(json.loads(raw))
    except (OSError, ValueError, TypeError):
        raise EmergencyActivationError('activation_unavailable') from None


class EmergencyActivation:
    def __init__(self, vault, *, policy_loader=load_policy):
        self.vault, self.policy_loader = vault, policy_loader

    @staticmethod
    def _references(installation_id):
        if not isinstance(installation_id, str) or not installation_id.strip() or len(installation_id) > 200:
            raise EmergencyActivationError('installation_required')
        prefix = f'komi-report-v5:emergency:{installation_id}'
        return prefix + ':key', prefix + ':receipt'

    @staticmethod
    def _message(installation_id):
        return ('komi-report-v5/emergency/v1\0' + installation_id).encode('utf-8')

    def active(self, installation_id: str) -> bool:
        key_ref, receipt_ref = self._references(installation_id)
        receipt = self.vault.load(receipt_ref)
        if not receipt:
            return False
        key = self.vault.load(key_ref)
        if not key:
            return False
        try:
            key_bytes = bytes.fromhex(key)
            value = json.loads(receipt)
            if (len(key_bytes) != 32 or not isinstance(value, dict)
                    or set(value) != {'version', 'installation_id', 'tag'}
                    or type(value['version']) is not int or value['version'] != 1 or value['installation_id'] != installation_id
                    or not isinstance(value['tag'], str)):
                return False
            expected = hmac.digest(key_bytes, self._message(installation_id), 'sha256').hex()
            return hmac.compare_digest(value['tag'], expected)
        except (ValueError, TypeError):
            return False

    def activate(self, installation_id: str, code: str) -> None:
        if self.active(installation_id):
            return
        if not isinstance(code, str) or not code.strip() or len(code) > 128:
            raise EmergencyActivationError('activation_rejected')
        policy = validate_policy(self.policy_loader())
        actual = _derive(code.strip(), bytes.fromhex(policy['salt']))
        if not hmac.compare_digest(actual, bytes.fromhex(policy['verifier'])):
            raise EmergencyActivationError('activation_rejected')
        key_ref, receipt_ref = self._references(installation_id)
        previous_key, previous_receipt = self.vault.load(key_ref), self.vault.load(receipt_ref)
        key = secrets.token_bytes(32)
        receipt = json.dumps({'version': 1, 'installation_id': installation_id,
                              'tag': hmac.digest(key, self._message(installation_id), 'sha256').hex()},
                             sort_keys=True, separators=(',', ':'))
        try:
            self.vault.save(key_ref, key.hex())
            self.vault.save(receipt_ref, receipt)
        except Exception:
            for reference, previous in ((key_ref, previous_key), (receipt_ref, previous_receipt)):
                try:
                    self.vault.delete(reference) if previous is None else self.vault.save(reference, previous)
                except CredentialStoreError:
                    pass
            raise EmergencyActivationError('activation_unavailable') from None
