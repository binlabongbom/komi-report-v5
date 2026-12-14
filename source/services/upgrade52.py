"""Offline, per-user V5.2 cutover invoked only by the Windows installer."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tomllib
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from product_namespace import DATA_DIRECTORY, DATABASE_NAME, ENV_PREFIX
from services.autostart import windows_startup_script
from services.side_by_side import _check_local_path, plain_path, publish_upgrade_profile, require_owned_database


class UpgradeBlocked(Exception):
    def __init__(self, code: int):
        self.code = code
        super().__init__(code)


def _local(path: Path, scope: Path | None = None) -> Path:
    if not path.is_absolute() or ".." in path.parts or (scope and not path.is_relative_to(scope)):
        raise UpgradeBlocked(13)
    _check_local_path(path)
    path = path.resolve(strict=False)
    _check_local_path(path)
    if scope and not path.is_relative_to(scope):
        raise UpgradeBlocked(13)
    return path


def _source(home, program, env, scope):
    default = home / "KOMI Report V5"
    config = _local(Path(env.get("KOMI_RUNTIME_CONFIG") or default / "runtime.toml"), scope)
    if config.is_relative_to(program):
        raise UpgradeBlocked(13)
    settings = {}
    if config.exists() or env.get("KOMI_RUNTIME_CONFIG"):
        with config.open("rb") as stream:
            settings = tomllib.load(stream).get("runtime", {})
        if not isinstance(settings, dict):
            raise UpgradeBlocked(13)

    def setting(key):
        return env.get("KOMI_" + key, "").strip() or str(settings.get(key.lower(), "")).strip()

    base = Path(setting("APP_HOME") or default).expanduser()
    db = _local(Path(setting("DB_PATH") or base / "KOMI_Report_V5.db").expanduser(), scope)
    if db.is_relative_to(program) or db.is_relative_to(home / DATA_DIRECTORY):
        raise UpgradeBlocked(13)
    if db.is_file():
        return db
    # Only an unconfigured original install can start with no database.
    if (db.exists() or setting("DB_PATH") or setting("APP_HOME") or config.exists()
            or (default.exists() and any(default.glob("*.db*")))):
        raise UpgradeBlocked(13)
    return None


def _lock_database(stack: ExitStack, source: Path):
    from PyQt6.QtCore import QLockFile

    for suffix in (".instance.lock", ".background-agent.lock"):
        path = _local(source.with_suffix(suffix))
        lock = QLockFile(str(path))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise UpgradeBlocked(12)
        stack.callback(lock.unlock)


def _restore_startup(path, script):
    with path.open("xb") as stream:
        stream.write(script)


@contextmanager
def _redirect_startup(exe: Path, appdata: Path, scope, backup_dir: Path):
    folder = appdata / "Microsoft/Windows/Start Menu/Programs/Startup"
    old = _local(folder / "KOMI Report V5.cmd", scope)
    new = _local(folder / "KOMI Report V5.3.cmd", scope)
    if new.exists():
        raise UpgradeBlocked(15)
    if not old.exists():
        yield
        return
    original = old.read_bytes()
    _validate_startup(exe, original)
    with ExitStack() as rollback:
        backup = backup_dir / "KOMI Report V5.cmd.disabled"
        _restore_startup(backup, original)
        rollback.callback(backup.unlink)
        with new.open("xb") as output:
            rollback.callback(new.unlink)
            output.write(windows_startup_script([str(exe), "--background"]))
        if old.read_bytes() != original:
            raise UpgradeBlocked(15)
        old.unlink()
        rollback.callback(_restore_startup, old, original)
        yield
        rollback.pop_all()


def _validate_startup(exe, original):
    root = exe.parent
    lines = original.decode("utf-8-sig").replace("\r", "").strip().splitlines()
    scripts = {
        f'start "" "{root}\\runtime\\{python}" "{root}\\source\\{script}"'.casefold()
        for python in ("python.exe", "pythonw.exe")
        for script in (r"services\background_agent.py", "background_agent.py")
    }
    if len(lines) != 2 or lines[0].casefold() != "@echo off" or lines[1].casefold() not in scripts:
        raise UpgradeBlocked(15)


def perform_upgrade(exe: Path, home: Path, appdata: Path, env, *, test_root: Path | None = None) -> None:
    """Prepare the full profile before making it visible. Never open the network."""
    exe = _local(exe, test_root)
    home = _local(home, test_root)
    appdata = _local(appdata, test_root)
    if (home.is_relative_to(exe.parent) or appdata.is_relative_to(exe.parent)
            or any(env.get(ENV_PREFIX + name) for name in ("DB_PATH", "APP_HOME", "RUNTIME_CONFIG"))):
        raise UpgradeBlocked(11)
    final = plain_path(home / DATA_DIRECTORY / DATABASE_NAME)
    if final.parent.exists():
        raise UpgradeBlocked(11)
    source = _source(home, exe.parent, env, test_root)
    with ExitStack() as stack:
        if source is not None:
            _lock_database(stack, source)
            from services.upgrade52_data import stage_data

            work = stack.enter_context(TemporaryDirectory(prefix=".komi-52-upgrade-", dir=home))
            staged = Path(work) / final.name
            stage_data(source, staged, final)
            if test_root is None:
                from services.upgrade52_vault import migrate_vault

                try:
                    stack.enter_context(migrate_vault(staged))
                except Exception as exc:
                    raise UpgradeBlocked(14) from exc
        pending = exe.parent / ".komi-v53-pending"
        try:
            stack.enter_context(_redirect_startup(exe, appdata, test_root, pending))
        except (OSError, ValueError) as exc:
            raise UpgradeBlocked(15) from exc
        # The installer may still be cancelled while it copies its application
        # files. Keep the receipt with the old program, outside both profiles.
        receipt = pending / "cutover.json"
        record = {"db": _digest(staged) if source is not None else None,
                  "startup": (pending / "KOMI Report V5.cmd.disabled").exists()}
        with ExitStack() as publish:
            with receipt.open("x", encoding="utf8") as output:
                publish.callback(receipt.unlink)
                json.dump(record, output)
                output.flush()
                os.fsync(output.fileno())
            if source is not None:
                publish_upgrade_profile(staged, final)
            publish.pop_all()


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def rollback_upgrade(exe: Path, home: Path, appdata: Path, *, test_root: Path | None = None):
    """On a late Setup cancellation, preserve the new copy and restore sign-in."""
    pending = _local(exe.parent / ".komi-v53-pending", test_root)
    receipt = _local(pending / "cutover.json", test_root)
    record = json.loads(receipt.read_text(encoding="utf8"))
    final = plain_path(_local(home / DATA_DIRECTORY / DATABASE_NAME, test_root))
    move_profile = record["db"] is not None and final.parent.exists()
    if move_profile:
        require_owned_database(final)
        if _digest(final) != record["db"] or any(
            os.path.lexists(path) for path in (final.with_suffix(".instance.lock"),
                                              final.with_suffix(".background-agent.lock"),
                                              Path(str(final) + "-wal"), Path(str(final) + "-journal"))
        ):
            raise UpgradeBlocked(11)
    with ExitStack() as restore:
        if record["startup"]:
            folder = appdata / "Microsoft/Windows/Start Menu/Programs/Startup"
            new = _local(folder / "KOMI Report V5.3.cmd", test_root)
            old = _local(folder / "KOMI Report V5.cmd", test_root)
            backup = _local(pending / "KOMI Report V5.cmd.disabled", test_root)
            script = windows_startup_script([str(exe), "--background"])
            if new.read_bytes() != script or old.exists():
                raise UpgradeBlocked(15)
            original = backup.read_bytes()
            _validate_startup(exe, original)
            _restore_startup(old, original)
            restore.callback(old.unlink)
            new.unlink()
            restore.callback(_restore_startup, new, script)
        if move_profile:
            recovery = home / (".komi-52-recovery-" + uuid4().hex)
            final.parent.rename(recovery)
            restore.callback(recovery.rename, final.parent)
        receipt.rename(pending / "restored.json")
        restore.pop_all()


def _test_scope(home: Path, appdata: Path, program: Path) -> Path:
    import winreg

    root = _local(Path(os.environ["KOMI_UPGRADE_TEST_ROOT"]))
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Volatile Environment") as key:
        real_user = Path(winreg.QueryValueEx(key, "USERPROFILE")[0]).resolve()
    if (real_user.is_relative_to(root) or home.is_relative_to(program) or program.is_relative_to(home)
            or any(path == root or not path.is_relative_to(root) for path in (home, appdata, program))):
        raise UpgradeBlocked(13)
    return root


def installer_main(args) -> int:
    """Return only installer status codes. Never log profile or credential data."""
    try:
        if os.name != "nt" or not getattr(sys, "frozen", False):
            return 13
        if (not args or args[0] not in ("--upgrade-from-52", "--rollback-upgrade-52")
                or args[1:] not in ([], ["--upgrade-test-52"])):
            return 13
        # Setup runs a staged copy and selects its verified install folder as cwd.
        exe = _local(Path.cwd() / "KOMI Report V5.3.exe")
        marker = _local(exe.parent / ".komi-v53-pending" / "marker")
        if marker.read_bytes() != b"KOMIReportV52":
            return 13
        home, appdata = Path.home(), Path(os.environ["APPDATA"])
        scope = _test_scope(home, appdata, exe.parent) if len(args) == 2 else None
        if args[0] == "--rollback-upgrade-52":
            rollback_upgrade(exe, home, appdata, test_root=scope)
        else:
            perform_upgrade(exe, home, appdata, os.environ, test_root=scope)
        return 0
    except UpgradeBlocked as exc:
        return exc.code
    except Exception:
        return 13
