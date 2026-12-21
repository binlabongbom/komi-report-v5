"""Discover published KOMI Windows releases and hand verified installers to Windows Setup."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from komi_version import APP_VERSION, RELEASE_LINE
from services.side_by_side import plain_path
from services.update_service import (
    UpdateBlocked,
    UpdateManager,
    _filename,
    _version,
    _windows_signature,
    _windows_system_folder,
    _write_json,
)
from tools.db_recovery import backup_database

REPO = "binlabongbom/komi-report-v5"
API = f"https://api.github.com/repos/{REPO}/releases"
ASSET_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}


@dataclass(frozen=True)
class Installer:
    version: str
    name: str
    size: int
    digest: str
    signature: str = ""

    def open_asset(self):
        return _open(self.url)

    @property
    def url(self):
        return f"https://github.com/{REPO}/releases/download/v{self.version}/{self.name}"


@dataclass(frozen=True)
class CheckResult:
    status: str
    version: str = ""


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (target.scheme != "https" or target.username is not None or target.password is not None
                or target.port not in (None, 443) or target.hostname not in ASSET_HOSTS):
            raise UpdateBlocked("github_untrusted_redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    headers = {"User-Agent": f"KOMI-Report/{APP_VERSION}"}
    if url.startswith(API + "?"):
        headers["Accept"] = "application/vnd.github+json"
    return build_opener(GitHubRedirect()).open(Request(url, headers=headers), timeout=30)


def _releases():
    for page in range(1, 101):
        with _open(f"{API}?per_page=100&page={page}") as response:
            limit = 8 * 1024 * 1024
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise UpdateBlocked("github_invalid_release")
            try:
                rows = json.loads(raw)
            except ValueError as error:
                raise UpdateBlocked("github_invalid_release") from error
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise UpdateBlocked("github_invalid_release")
            yield from rows
            if 'rel="next"' not in response.headers.get("Link", ""):
                return
    raise UpdateBlocked("github_invalid_release")


def latest_installer(releases, current=APP_VERSION):
    newest = _version(current)
    release = None
    for entry in releases:
        tag = entry.get("tag_name")
        if (entry.get("draft") is not False or entry.get("prerelease") is not False
                or not isinstance(tag, str)
                or not re.fullmatch(r"v" + re.escape(RELEASE_LINE) + r"\.(?:0|[1-9][0-9]{0,3})", tag)):
            continue
        candidate = _version(tag[1:])
        if candidate > newest:
            newest, release = candidate, entry
    if release is None:
        return None
    return _installer_metadata(release, release["tag_name"][1:])


def _installer_metadata(release, version):
    name = _filename({"version": version})
    items = release.get("assets")
    if not isinstance(items, list):
        raise UpdateBlocked("github_invalid_release")
    assets = [item for item in items if isinstance(item, dict) and item.get("name") == name]
    if len(assets) != 1:
        raise UpdateBlocked("github_installer_missing")
    asset = assets[0]
    size, digest = asset.get("size"), asset.get("digest")
    if (asset.get("state") != "uploaded" or type(size) is not int or not 0 < size <= 4 * 1024**3
            or not isinstance(digest, str) or not re.fullmatch("sha256:[0-9a-f]{64}", digest)):
        raise UpdateBlocked("github_invalid_release")
    body = release.get("body") or ""
    if not isinstance(body, str):
        raise UpdateBlocked("github_invalid_release")
    signature = re.search(r"^KOMI-SHA256-RSA: ([A-Za-z0-9+/]{512})\r?$", body, re.MULTILINE)
    return Installer(version, name, size, digest[7:], signature[1] if signature else "")


def _require_active(cancelled):
    if cancelled():
        raise UpdateBlocked("github_deferred")


def _download(installer, path, cancelled):
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as output:
        temporary = Path(output.name)
    try:
        with installer.open_asset() as response, temporary.open("wb") as output:
            remaining = installer.size
            digest = hashlib.sha256()
            while remaining:
                _require_active(cancelled)
                part = response.read(min(1024 * 1024, remaining))
                if not part:
                    raise UpdateBlocked("incomplete_artifact")
                remaining -= len(part)
                digest.update(part)
                output.write(part)
            if response.read(1) or digest.hexdigest() != installer.digest:
                raise UpdateBlocked("artifact_digest_mismatch")
        _require_active(cancelled)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _read_locked(path):
    """Hold the verified Windows file against writes and replacement through ShellExecute."""
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 1, None, 3, 0x80, None)  # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    with os.fdopen(fd, "rb") as stream:
        yield stream


def _matches(stream, installer):
    return (os.fstat(stream.fileno()).st_size == installer.size
            and hashlib.file_digest(stream, "sha256").hexdigest() == installer.digest)


@contextmanager
def _installer_file(installer, path, cancelled):
    # A failed handoff can be retried without downloading the same installer again.
    # Hold the read lock through verification and launch in both cases.
    if path.is_file():
        with _read_locked(path) as stream:
            if _matches(stream, installer):
                yield
                return
    _require_active(cancelled)
    _download(installer, path, cancelled)
    with _read_locked(path) as stream:
        if not _matches(stream, installer):
            raise UpdateBlocked("artifact_digest_mismatch")
        yield


def check(database, *, automatic, cancelled=lambda: False, auto_install=None, preflight=None, enrolled=False):
    try:
        _require_active(cancelled)
        if enrolled:
            from services import signed_channel
            installer = signed_channel.checked(signed_channel.approved)
            if installer is None:
                return CheckResult("current")
            guard = UpdateManager(Path(database), None)
            with guard.transaction_lock():
                signed_channel.checked(signed_channel.remember, guard.root, installer)
            if installer.version == APP_VERSION:
                return CheckResult("current")
        else:
            installer = latest_installer(_releases())
        _require_active(cancelled)
        if installer is None:
            return CheckResult("current")
        if enrolled and not automatic:
            return CheckResult("available", installer.version)
        if enrolled and (auto_install is None or preflight is None):
            raise UpdateBlocked("native_apply_unavailable")
        manager = UpdateManager(Path(database), None)
        with manager.transaction_lock(), ExitStack() as cleanup:
            if enrolled:
                signed_channel.checked(signed_channel.remember, manager.root, installer)
            if manager.ready.exists():
                raise UpdateBlocked("pending_transaction")
            folder = plain_path(manager.root / "github" / installer.version)
            folder.mkdir(parents=True, exist_ok=True)
            marker = plain_path(folder / "opened.json")
            opened_before = marker.exists()
            if automatic and opened_before:
                return CheckResult("already_opened", installer.version)
            path = plain_path(folder / installer.name)
            with _installer_file(installer, path, cancelled):
                _require_active(cancelled)
                signer = _windows_signature(path, github_version=installer.version, release_signature=installer.signature)
                if enrolled and (signer != signed_channel.PUBLISHER or _windows_signature(path) != signer):
                    raise UpdateBlocked("untrusted_publisher")
                _require_active(cancelled)
                if automatic and preflight is not None:
                    release = preflight(installer)
                    if release is not None:
                        cleanup.callback(release)
                    _require_active(cancelled)
                try:
                    backup_database(manager.database, plain_path(folder / "backups" / uuid4().hex / "database.sqlite3"))
                except (OSError, ValueError, sqlite3.Error) as error:
                    raise UpdateBlocked("github_backup_failed") from error
                system_folder = _windows_system_folder()
                _require_active(cancelled)
                # Persist before handoff so even an interrupted launch is not repeated automatically.
                if not opened_before:
                    _write_json(marker, {"version": installer.version, "sha256": installer.digest})
                try:
                    _require_active(cancelled)
                    if automatic and auto_install is not None:
                        if enrolled:
                            signed_channel.require(signed_channel.time.time() < installer.expires)
                        auto_install(path, installer, system_folder)
                        cleanup.pop_all()  # Keep peer admission until process exit.
                        return CheckResult("installing", installer.version)
                    os.startfile(str(path), "open", cwd=str(system_folder))
                except Exception as error:
                    if not opened_before:
                        marker.unlink(missing_ok=True)
                    if isinstance(error, UpdateBlocked):
                        raise
                    raise UpdateBlocked("github_launch_failed") from error
        return CheckResult("opened", installer.version)
    except HTTPError as error:
        if error.code in (403, 429):
            raise UpdateBlocked("github_access_limited") from error
        raise UpdateBlocked("github_unavailable") from error
    except (URLError, TimeoutError, HTTPException, ConnectionError) as error:
        raise UpdateBlocked("github_unavailable") from error
