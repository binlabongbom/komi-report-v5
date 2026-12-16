"""Desktop collection, peer coordination and separate agent admission."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QLockFile


def collection_permitted():
    return False


HOLD_REASON = "collector_cutover_authority_unavailable"


@dataclass(frozen=True)
class DesktopMeterScope:
    identities: frozenset[tuple[int, str, str]]
    locks: tuple[QLockFile, ...]
    legacy_config: Path

    def active(self) -> bool:
        if self.legacy_config.exists():
            return False
        for lock in self.locks:
            readable, pid, _, _ = lock.getLockInfo()
            if not lock.isLocked() or not readable or pid != os.getpid():
                return False
        return True

    def matches(self, device) -> bool:
        return device.enabled and (device.slot, device.host, device.serial) in self.identities

    def release(self) -> None:
        for lock in reversed(self.locks):
            lock.unlock()


desktop_scope: DesktopMeterScope | None = None
desktop_exclusive_requested = False


def _acquire_legacy_locks(legacy_database: Path) -> tuple[QLockFile, ...]:
    locks: list[QLockFile] = []
    for suffix in (".instance.lock", ".background-agent.lock"):
        lock = QLockFile(str(legacy_database.with_suffix(suffix)))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            for acquired in reversed(locks):
                acquired.unlock()
            return ()
        locks.append(lock)
    return tuple(locks)


def start_exclusive_desktop(repository, serials: tuple[str, ...]) -> bool:
    """Fence the installed per-user V5.2 before admitting the selected printers."""
    global desktop_scope, desktop_exclusive_requested
    desktop_exclusive_requested = True
    requested = frozenset(serials)
    if not requested or "" in requested:
        return False
    if desktop_scope is not None:
        return requested == {identity[2] for identity in desktop_scope.identities} and desktop_scope.active()
    if os.name != "nt" or any(os.environ.get(f"KOMI_{key}") for key in ("APP_HOME", "DB_PATH", "RUNTIME_CONFIG")):
        return False
    legacy_home = Path.home() / "KOMI Report V5"
    legacy_database = legacy_home / "KOMI_Report_V5.db"
    legacy_config = legacy_home / "runtime.toml"
    import ctypes
    if (ctypes.windll.kernel32.GetDriveTypeW(legacy_home.anchor) != 3
            or legacy_home.is_symlink() or getattr(legacy_home, "is_junction", lambda: False)()
            or legacy_database.is_symlink() or not legacy_database.is_file() or legacy_config.exists()):
        return False
    matches = [device for device in repository.list(enabled_only=True) if device.serial in requested]
    if len(matches) != len(requested) or {device.serial for device in matches} != requested:
        return False
    locks = _acquire_legacy_locks(legacy_database)
    if not locks:
        return False
    identities = frozenset((device.slot, device.host, device.serial) for device in matches)
    desktop_scope = DesktopMeterScope(identities, locks, legacy_config)
    return True


def desktop_collection_permitted() -> bool:
    if desktop_exclusive_requested:
        return desktop_scope is not None and desktop_scope.active()
    return True


def desktop_peers_permitted() -> bool:
    """The ordinary desktop can coordinate reads without activating the boot agent.

    The legacy side-by-side mode owns only a specific set of local printers.
    It must never publish or collect a group's full set of slots.
    """
    return not desktop_exclusive_requested and desktop_scope is None and desktop_collection_permitted()


def release_exclusive_desktop() -> None:
    global desktop_scope
    if desktop_scope is not None:
        desktop_scope.release()
        desktop_scope = None
