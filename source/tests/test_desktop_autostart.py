"""Exercise sign-in registration in a temporary profile, without launching anything."""

from types import SimpleNamespace

import pytest

from services import autostart, collector_activation


@pytest.fixture
def windows_desktop(tmp_path, monkeypatch):
    appdata = tmp_path / "isolated profile" / "AppData" / "Roaming"
    executable = tmp_path / "ทดสอบ 100%!" / "KOMI Report V5.3.exe"
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(autostart, "sys", SimpleNamespace(
        executable=str(executable), platform="win32", frozen=True,
    ))
    monkeypatch.setattr(collector_activation, "desktop_collection_permitted", lambda: True)
    monkeypatch.setattr(collector_activation, "collection_permitted", lambda: False)
    return appdata / "Microsoft/Windows/Start Menu/Programs/Startup/KOMI Report V5.3.cmd"


def test_frozen_desktop_starts_at_windows_sign_in_while_agent_is_held(windows_desktop):
    target = windows_desktop
    assert autostart.configure_autostart(True, apply=False) == target
    assert not target.parent.exists()
    assert autostart.configure_autostart(True) == target
    raw = target.read_bytes()
    assert b"\r\r\n" not in raw
    script = raw.decode("utf-8").splitlines()
    executable = autostart.sys.executable.replace("%", "%%")
    assert "setlocal DisableDelayedExpansion" in script[:-1]
    assert "chcp 65001 >nul" in script[:-1]
    assert script[-1] == f'start "" "{executable}" "--background"'
    assert b"background_agent.py" not in raw
    assert not collector_activation.collection_permitted()
    assert autostart.configure_autostart(False) == target
    assert not target.exists()
    autostart.refresh_existing_autostart()
    assert not target.exists()


def test_upgraded_desktop_refreshes_only_an_existing_entry(windows_desktop):
    target = windows_desktop
    autostart.refresh_existing_autostart()
    assert not target.exists()
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old installation")
    assert autostart.refresh_existing_autostart() == target
    assert b'"--background"' in target.read_bytes()
    assert b"old installation" not in target.read_bytes()


def test_source_agent_cannot_create_or_replace_desktop_entry_while_held(windows_desktop, monkeypatch):
    target = windows_desktop
    monkeypatch.setattr(autostart.sys, "frozen", False)
    assert autostart.launch_command()[-1].endswith("background_agent.py")
    assert autostart.configure_autostart(True) is None
    assert not target.exists()
    target.parent.mkdir(parents=True)
    target.write_bytes(b"previous desktop entry")
    assert autostart.refresh_existing_autostart() is None
    assert target.read_bytes() == b"previous desktop entry"


def test_desktop_hold_blocks_enable_but_allows_disable(windows_desktop, monkeypatch):
    target = windows_desktop
    assert autostart.configure_autostart(True) == target
    monkeypatch.setattr(collector_activation, "desktop_collection_permitted", lambda: False)
    monkeypatch.setattr(collector_activation, "collection_permitted", lambda: True)
    assert autostart.configure_autostart(True) is None
    assert autostart.configure_autostart(False) == target
    assert not target.exists()
