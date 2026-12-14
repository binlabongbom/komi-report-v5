"""Carry forward only the current user's KOMI references during a V5.2 upgrade."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from komi_snmp_profiler.credential_store import CredentialStoreError, KeyringCredentialStore
from services.installation_identity import installation_private_key_reference
from services.registration_vault import KeyringRegistrationSecretStore, installation_token_reference
from services.v5_2_contract import _valid_uuid


class _LegacyPrinters(KeyringCredentialStore):
    SERVICE_NAME = "KOMI Report V5 Printer Credentials"


class _LegacyRegistration(KeyringRegistrationSecretStore):
    SERVICE_NAME = "KOMI Report V5 Registration Credentials"


@dataclass
class VaultMigration:
    copied: int = 0
    unchanged: int = 0
    missing: int = 0


def _references(staged: Path) -> tuple[list[str], list[str]]:
    """Derive the allowlist locally. Never follow a reference from the DB verbatim."""
    with closing(sqlite3.connect(staged.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        settings = dict(db.execute(
            "SELECT key, value FROM settings WHERE key IN ('credential_vault_id','installation_id')"
        ))
        printers = []
        vault_id = settings.get("credential_vault_id")
        for slot, reference in db.execute("SELECT slot,credential_ref FROM devices WHERE credential_ref<>''"):
            if (slot not in (0, 1, 2) or not isinstance(vault_id, str)
                    or not re.fullmatch("[0-9a-f]{32}", vault_id)):
                raise CredentialStoreError("upgrade52_invalid_printer_scope")
            expected = f"komi-report-v5:{vault_id}:device:{slot}"
            if reference != expected:
                raise CredentialStoreError("upgrade52_printer_reference_mismatch")
            printers.append(expected)

        installation = settings.get("installation_id", "")
        runtime = db.execute("SELECT installation_id, mode FROM v52_runtime_state WHERE singleton_id=1").fetchone()
        profile = db.execute("SELECT installation_id, token_ref FROM registration_profile WHERE singleton_id=1").fetchone()
        peer = db.execute("SELECT document FROM lan_peer_group WHERE singleton=1").fetchone()
        if not installation and not runtime and not profile and not peer:
            return printers, []
        if (not isinstance(installation, str) or installation.strip() != installation
                or not _valid_uuid(installation) or (runtime and runtime[0] != installation)
                or (profile and profile[0] != installation)):
            raise CredentialStoreError("upgrade52_installation_mismatch")
        if runtime and runtime[1] != "online":
            raise CredentialStoreError("upgrade52_offline_mode_requires_review")
        token = installation_token_reference(installation)
        if profile and profile[1] not in ("", token):
            raise CredentialStoreError("upgrade52_token_reference_mismatch")
        registration = [installation_private_key_reference(installation)]
        if runtime or (profile and profile[1]):
            registration.append(token)
        if peer:
            try:
                group = json.loads(peer[0])
                group_id = group["group_id"]
                if group["local_installation_id"] != installation or not re.fullmatch("[0-9a-f]{64}", group_id):
                    raise ValueError
            except (TypeError, KeyError, ValueError) as exc:
                raise CredentialStoreError("upgrade52_group_mismatch") from exc
            registration.append(f"komi-report-v5:lan:{installation}:{group_id}")
        return printers, registration


def _stores(printers: bool):
    if not sys.platform.startswith("win"):
        raise CredentialStoreError("upgrade52_windows_only")
    if printers:
        # Do not route a migration through a substitute or network keyring.
        import keyring
        from keyring.backends.Windows import WinVaultKeyring

        if not isinstance(keyring.get_keyring(), WinVaultKeyring):
            raise CredentialStoreError("upgrade52_windows_vault_required")
        return _LegacyPrinters(), KeyringCredentialStore()
    return _LegacyRegistration(), KeyringRegistrationSecretStore()


def _undo(store, reference, written) -> None:
    if store.load(reference) == written:
        store.delete(reference)


@contextmanager
def migrate_vault(staged: Path) -> Iterator[VaultMigration]:
    """Called with both apps stopped. Leave the original namespaces untouched.

    Missing entries stay missing, so the application can ask for them normally.
    Keep the context open through data publication so a failed cutover rolls back.
    """
    printers, registration = _references(staged)
    report = VaultMigration()
    with ExitStack() as rollback:
        for is_printer, references in ((True, printers), (False, registration)):
            if not references:
                continue
            old, new = _stores(is_printer)
            for reference in references:
                original = old.load(reference)
                existing = new.load(reference)
                if existing is not None and existing != original:
                    raise CredentialStoreError("upgrade52_vault_conflict")
                if original is None:
                    report.missing += 1
                elif existing is not None:
                    report.unchanged += 1
                else:
                    # Also unwind a provider that writes successfully and then raises.
                    rollback.callback(_undo, new, reference, original)
                    new.save(reference, original)
                    if new.load(reference) != original:
                        raise CredentialStoreError("upgrade52_vault_verification_failed")
                    report.copied += 1
        yield report
        rollback.pop_all()
