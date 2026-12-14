from __future__ import annotations

import os
import plistlib
import shlex
import sys
from pathlib import Path


def launch_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--background"]
    return [sys.executable, str(Path(__file__).resolve().parent / "background_agent.py")]


def windows_startup_script(parts: list[str]) -> bytes:
    # cmd.exe expands percent signs even inside quotes. Switch to UTF-8
    # before reading the executable path, which can include Thai letters.
    command = " ".join(f'"{part.replace("%", "%%")}"' for part in parts)
    return (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        "chcp 65001 >nul\r\n"
        f'start "" {command}\r\n'
    ).encode()


def configure_autostart(enabled: bool, *, apply: bool = True) -> Path | None:
    """Return the planned OS registration path.

    Tests may pass ``apply=False`` to inspect the intended registration without
    touching the OS. Real registration remains available only at an explicit
    setup/save action, never as an app-start side effect.
    """
    if enabled and apply:
        from services import collector_activation

        # The Windows package starts the same desktop in the tray at sign-in.
        # Only source launches use the separately gated headless agent there.
        frozen_desktop = sys.platform.startswith("win") and getattr(sys, "frozen", False)
        permitted = (collector_activation.desktop_collection_permitted if frozen_desktop
                     else collector_activation.collection_permitted)
        if not permitted():
            return None
    if sys.platform == "darwin":
        path = Path.home() / "Library" / "LaunchAgents" / "com.komiminolta.komireportv53.plist"
        if not enabled and apply:
            path.unlink(missing_ok=True)
            return path
        if not apply:
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "Label": "com.komiminolta.komireportv53",
            "ProgramArguments": launch_command(),
            "RunAtLoad": True,
            "KeepAlive": False,
            "ProcessType": "Background",
        }
        path.write_bytes(plistlib.dumps(payload, sort_keys=True))
        return path
    if sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return None
        path = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "KOMI Report V5.3.cmd"
        if not enabled and apply:
            path.unlink(missing_ok=True)
            return path
        if not apply:
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        script = windows_startup_script(launch_command())
        if not path.exists() or path.read_bytes() != script:
            path.write_bytes(script)
        return path
    path = Path.home() / ".config" / "autostart" / "komi-report-v53.desktop"
    if not enabled and apply:
        path.unlink(missing_ok=True)
        return path
    if not apply:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    command = " ".join(shlex.quote(part) for part in launch_command())
    path.write_text(
        "[Desktop Entry]\nType=Application\nName=KOMI Report V5.3\n"
        f"Exec={command}\nX-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )
    return path


def refresh_existing_autostart() -> Path | None:
    """Refresh a previously enabled launcher without opting a user into sign-in startup."""

    planned = configure_autostart(True, apply=False)
    if planned is None or not planned.exists():
        return planned
    return configure_autostart(True, apply=True)
