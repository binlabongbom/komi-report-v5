"""Install upgrade coverage using disposable databases and in-memory stores only."""

import json
import secrets
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest

from komi_snmp_profiler.credential_store import AdminCredential, CredentialStoreError, SessionCredentialStore
from services import upgrade52_vault as upgrade
from services.installation_identity import installation_private_key_reference
from services.registration_vault import SessionRegistrationSecretStore, installation_token_reference


@pytest.fixture
def staged(tmp_path, monkeypatch):
    path = tmp_path / "staged.sqlite3"
    installation = str(uuid4())
    group = secrets.token_hex(32)
    vault_id = secrets.token_hex(16)
    printers = [f"komi-report-v5:{vault_id}:device:{i}" for i in range(3)]
    registration = [
        installation_private_key_reference(installation),
        installation_token_reference(installation),
        f"komi-report-v5:lan:{installation}:{group}",
    ]
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE devices(slot INTEGER PRIMARY KEY, credential_ref TEXT);
            CREATE TABLE v52_runtime_state(singleton_id INTEGER PRIMARY KEY, installation_id TEXT, mode TEXT);
            CREATE TABLE registration_profile(singleton_id INTEGER PRIMARY KEY, installation_id TEXT, token_ref TEXT);
            CREATE TABLE lan_peer_group(singleton INTEGER PRIMARY KEY, document TEXT);
        """)
        db.executemany("INSERT INTO settings VALUES (?,?)", [
            ("credential_vault_id", vault_id), ("installation_id", installation),
        ])
        db.executemany("INSERT INTO devices VALUES (?,?)", enumerate(printers))
        db.execute("INSERT INTO v52_runtime_state VALUES (1,?,'online')", (installation,))
        db.execute("INSERT INTO registration_profile VALUES (1,?,?)", (installation, registration[1]))
        db.execute("INSERT INTO lan_peer_group VALUES (1,?)", (
            json.dumps({"local_installation_id": installation, "group_id": group}),
        ))
        db.commit()

    stores = {
        True: (SessionCredentialStore(), SessionCredentialStore()),
        False: (SessionRegistrationSecretStore(), SessionRegistrationSecretStore()),
    }
    monkeypatch.setattr(upgrade, "_stores", stores.__getitem__)
    for printer in printers[:2]:
        stores[True][0].save(printer, AdminCredential(secrets.token_urlsafe()))
    for reference in registration:
        stores[False][0].save(reference, secrets.token_urlsafe())
    return path, printers, registration, stores


@pytest.mark.parametrize("omit_table_rows", ["registration_profile", "v52_runtime_state", None])
def test_migrate_once_and_keep_source_unchanged(staged, omit_table_rows):
    path, printers, registration, stores = staged
    if omit_table_rows:
        with closing(sqlite3.connect(path)) as db:
            db.execute(f"DELETE FROM {omit_table_rows}")
            db.commit()
    unrelated = installation_token_reference(str(uuid4()))
    stores[False][0].save(unrelated, secrets.token_urlsafe())
    before = path.read_bytes()
    with upgrade.migrate_vault(path) as result:
        assert result == upgrade.VaultMigration(copied=5, missing=1)
    with upgrade.migrate_vault(path) as result:
        assert result == upgrade.VaultMigration(unchanged=5, missing=1)
    for refs, (old, new) in [(printers[:2], stores[True]), (registration, stores[False])]:
        for ref in refs:
            assert old.load(ref) is not None
            assert bool(new.load(ref) == old.load(ref))
    assert stores[True][1].load(printers[2]) is None
    assert stores[False][1].load(unrelated) is None
    assert path.read_bytes() == before


@pytest.mark.parametrize("change", [
    "UPDATE devices SET credential_ref=(SELECT credential_ref FROM devices WHERE slot=1) WHERE slot=0",
    "UPDATE settings SET value='bad-scope' WHERE key='credential_vault_id'",
    "UPDATE devices SET slot=5 WHERE slot=2",
    "UPDATE settings SET value='invalid' WHERE key='installation_id'",
    "UPDATE v52_runtime_state SET installation_id='unrelated'",
    "UPDATE v52_runtime_state SET mode='offline'",
    "UPDATE registration_profile SET token_ref='unrelated'",
    "UPDATE registration_profile SET installation_id='unrelated'",
    "UPDATE lan_peer_group SET document='{}'",
    "UPDATE lan_peer_group SET document=json_set(document, '$.group_id', 'unrelated')",
])
def test_invalid_references_abort_before_accessing_stores(staged, monkeypatch, change):
    path, *_ = staged
    with closing(sqlite3.connect(path)) as db:
        db.execute(change)
        db.commit()
    monkeypatch.setattr(upgrade, "_stores", lambda _: pytest.fail("Unexpected vault access"))
    with pytest.raises(CredentialStoreError), upgrade.migrate_vault(path):
        pytest.fail("Unexpected publication")


def test_no_registration_or_saved_printers(staged, monkeypatch):
    path, *_ = staged
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            DELETE FROM settings;
            DELETE FROM lan_peer_group;
            DELETE FROM v52_runtime_state;
            DELETE FROM registration_profile;
            UPDATE devices SET credential_ref='';
        """)
    monkeypatch.setattr(upgrade, "_stores", lambda _: pytest.fail("Unexpected vault access"))
    with upgrade.migrate_vault(path) as result:
        assert result == upgrade.VaultMigration()


def test_conflict_does_not_overwrite_and_rolls_back(staged):
    path, printers, registration, stores = staged
    old, new = stores[False]
    other = secrets.token_urlsafe()
    new.save(registration[1], other)
    with pytest.raises(CredentialStoreError, match="conflict"), upgrade.migrate_vault(path):
        pytest.fail("Unexpected publication")
    assert bool(new.load(registration[1]) == other)
    assert old.load(registration[0]) is not None
    assert new.load(registration[0]) is None
    assert all(stores[True][1].load(ref) is None for ref in printers)


def test_failed_publication_only_reverts_own_writes(staged):
    path, printers, registration, stores = staged
    old, new = stores[True]
    new.save(printers[0], old.load(printers[0]))
    replacement = AdminCredential(secrets.token_urlsafe())
    with pytest.raises(OSError, match="publication"), upgrade.migrate_vault(path):
        new.save(printers[1], replacement)
        raise OSError("publication")
    assert new.load(printers[0]) is not None
    assert bool(new.load(printers[1]) == replacement)
    assert all(stores[False][1].load(ref) is None for ref in registration)


def test_store_raises_after_writing(staged, monkeypatch):
    path, printers, registration, stores = staged
    new = stores[False][1]
    save = new.save

    def interrupted(ref, value):
        save(ref, value)
        raise CredentialStoreError("interrupted")

    monkeypatch.setattr(new, "save", interrupted)
    with pytest.raises(CredentialStoreError, match="interrupted"), upgrade.migrate_vault(path):
        pytest.fail("Unexpected publication")
    assert new.load(registration[0]) is None
    assert all(stores[True][1].load(ref) is None for ref in printers)
