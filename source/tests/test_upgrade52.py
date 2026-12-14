import os
from contextlib import contextmanager

import pytest
from PyQt6.QtCore import QLockFile

from product_namespace import DATA_DIRECTORY, DATABASE_NAME
from services import upgrade52, upgrade52_data, upgrade52_vault
from services.side_by_side import require_owned_database

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows installer cutover")


@pytest.fixture
def site(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    app = tmp_path / "KOMI Report V5"
    appdata = home / "AppData/Roaming"
    startup = appdata / "Microsoft/Windows/Start Menu/Programs/Startup"
    old = home / "KOMI Report V5/KOMI_Report_V5.db"
    new = home / DATA_DIRECTORY / DATABASE_NAME
    for folder in (startup, app / ".komi-v53-pending", old.parent):
        folder.mkdir(parents=True)
    old.write_bytes(b"original")
    exe = app / "KOMI Report V5.3.exe"
    exe.touch()
    old_cmd = startup / "KOMI Report V5.cmd"
    new_cmd = startup / "KOMI Report V5.3.cmd"
    old_cmd.write_bytes(
        f'@echo off\r\r\nstart "" "{app}\\runtime\\pythonw.exe" "{app}\\source\\services\\background_agent.py"\r\r\n'.encode()
    )

    def stage(source, staged, destination):
        assert destination == new and not destination.exists()
        staged.write_bytes(source.read_bytes() + b"-upgraded")

    def no_vault(*args):
        pytest.fail("test mode must never use the live vault")

    monkeypatch.setattr(upgrade52_data, "stage_data", stage)
    monkeypatch.setattr(upgrade52_vault, "migrate_vault", no_vault)
    return (exe, home, appdata, {}), old, new, old_cmd, new_cmd


def test_publish_once_and_keep_startup_preference(site, tmp_path):
    args, old, new, old_cmd, new_cmd = site
    original = old_cmd.read_bytes()
    upgrade52.perform_upgrade(*args, test_root=tmp_path)
    assert old.read_bytes() == b"original"
    assert new.read_bytes() == b"original-upgraded"
    require_owned_database(new)
    assert not old_cmd.exists() and not list(old.parent.glob("*.lock"))
    assert (args[0].parent / ".komi-v53-pending" / (old_cmd.name + ".disabled")).read_bytes() == original
    assert new_cmd.read_bytes() == upgrade52.windows_startup_script([str(args[0]), "--background"])
    with pytest.raises(upgrade52.UpgradeBlocked) as error:
        upgrade52.perform_upgrade(*args, test_root=tmp_path)
    assert error.value.code == 11 and new.read_bytes() == b"original-upgraded"


def test_empty_install_does_not_enroll_in_startup(site, tmp_path):
    args, old, new, old_cmd, new_cmd = site
    old_cmd.unlink()
    old.unlink()
    upgrade52.perform_upgrade(*args, test_root=tmp_path)
    assert not new.parent.exists() and not new_cmd.exists()


@pytest.mark.parametrize("suffix", [".instance.lock", ".background-agent.lock"])
def test_busy_writer(site, tmp_path, suffix):
    args, old, new, old_cmd, new_cmd = site
    lock = QLockFile(str(old.with_suffix(suffix)))
    assert lock.tryLock(0)
    try:
        with pytest.raises(upgrade52.UpgradeBlocked) as error:
            upgrade52.perform_upgrade(*args, test_root=tmp_path)
        assert error.value.code == 12
        assert old_cmd.exists() and not new_cmd.exists() and not new.parent.exists()
    finally:
        lock.unlock()


def test_late_publish_failure_restores_startup_and_vault(site, monkeypatch):
    args, old, new, old_cmd, new_cmd = site
    before = old_cmd.read_bytes()
    events = []

    @contextmanager
    def vault(staged):
        events.append("enter")
        try:
            yield
        except Exception:
            events.append("restore")
            raise

    def fail(staged, final):
        assert not old_cmd.exists() and new_cmd.exists()
        raise FileExistsError

    monkeypatch.setattr(upgrade52_vault, "migrate_vault", vault)
    monkeypatch.setattr(upgrade52, "publish_upgrade_profile", fail)
    with pytest.raises(FileExistsError):
        upgrade52.perform_upgrade(*args)
    assert events == ["enter", "restore"]
    assert old_cmd.read_bytes() == before and not new_cmd.exists()
    assert not new.parent.exists() and old.read_bytes() == b"original"
    assert not list(args[1].glob(".komi-52-upgrade-*"))


@pytest.mark.parametrize("case", ["new", "unrelated", "malformed", "missing_db", "v53", "outside"])
def test_reject_ambiguous_install(site, tmp_path, case):
    args, old, new, old_cmd, new_cmd = site
    if case == "new":
        new_cmd.write_bytes(b"existing")
    if case == "unrelated":
        old_cmd.write_bytes(b"unrelated")
    if case == "malformed":
        (old.parent / "runtime.toml").write_text("[broken")
    if case == "missing_db":
        args[3]["KOMI_DB_PATH"] = str(tmp_path / "missing.db")
    if case == "v53":
        args[3]["KOMI_V53_APP_HOME"] = str(tmp_path / "v53")
    if case == "outside":
        args[3]["KOMI_RUNTIME_CONFIG"] = str(tmp_path.parent / "runtime.toml")
    before = old_cmd.read_bytes()
    with pytest.raises((upgrade52.UpgradeBlocked, ValueError)):
        upgrade52.perform_upgrade(*args, test_root=tmp_path)
    assert not new.parent.exists()
    assert old_cmd.read_bytes() == before and new_cmd.exists() == (case == "new")
    assert not list(args[1].glob(".komi-52-upgrade-*"))


@pytest.mark.parametrize("override", [False, True])
def test_legacy_path_precedence(site, tmp_path, override):
    args, old, new, old_cmd, new_cmd = site
    custom = tmp_path / "custom.db"
    custom.write_bytes(b"custom")
    (old.parent / "runtime.toml").write_text(f"[runtime]\ndb_path = '{custom}'\n", encoding="utf8")
    if override:
        args[3]["KOMI_DB_PATH"] = str(old)
    old_cmd.unlink()
    upgrade52.perform_upgrade(*args, test_root=tmp_path)
    assert new.read_bytes() == (b"original" if override else b"custom") + b"-upgraded"
    assert not new_cmd.exists()


@pytest.mark.parametrize("changed", [False, True])
def test_cancel_after_migration(site, tmp_path, changed):
    args, old, new, old_cmd, new_cmd = site
    original = old_cmd.read_bytes()
    upgrade52.perform_upgrade(*args, test_root=tmp_path)
    if changed:
        new.write_bytes(b"changed")
        with pytest.raises(upgrade52.UpgradeBlocked) as exc:
            upgrade52.rollback_upgrade(*args[:3], test_root=tmp_path)
        assert exc.value.code == 11
        assert new.read_bytes() == b"changed" and new_cmd.exists()
    else:
        upgrade52.rollback_upgrade(*args[:3], test_root=tmp_path)
        assert not new.exists() and not new_cmd.exists() and old_cmd.read_bytes() == original
        recovered = list(args[1].glob(".komi-52-recovery-*/" + DATABASE_NAME))
        assert len(recovered) == 1 and recovered[0].read_bytes() == b"original-upgraded"
    assert old.read_bytes() == b"original"
