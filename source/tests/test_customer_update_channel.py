"""ตรวจเส้นทางอัปเดตลูกค้าด้วยฟีดและผู้เซ็นจำลองทั้งหมด"""

import hashlib
import io
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QObject
from test_qa_rolling import signer  # noqa: F401

import database
from services import github_updates as gh
from services import signed_channel as sc
from services.update_service import UpdateBlocked
from ui import update_panel

DATA = b"synthetic stable installer"
ORIGIN = f"https://github.com/{gh.REPO}"
TARGET = f"{gh.RELEASE_LINE}.{int(gh.APP_VERSION.split('.')[-1]) + 1}"


@pytest.fixture
def stable(monkeypatch, tmp_path, signer):  # noqa: F811
    pin, sign = signer
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sc, "BUILD_CHANNEL", "stable")
    monkeypatch.setattr(sc, "PUBLISHER", pin)
    monkeypatch.setattr(sc, "machine_digest", lambda: pytest.fail("customer device ID requested"))
    monkeypatch.setattr(gh, "latest_installer", lambda *_: pytest.fail("legacy installer path"))
    monkeypatch.setattr(gh, "build_opener", lambda *_: pytest.fail("unexpected network access"))
    now = int(time.time())
    name = sc._filename({"version": TARGET})
    doc = dict(
        kind="release",
        channel="stable",
        group="public",
        publisher=pin,
        version=TARGET,
        name=name,
        url=f"{ORIGIN}/releases/download/v{TARGET}/{name}",
        size=len(DATA),
        sha256=hashlib.sha256(DATA).hexdigest(),
        signature="A" * 512,
        issued=now - 60,
        expires=now + 3600,
        commit="a" * 40,
        policy="authenticode-valid-and-pinned-v1",
    )

    def row(**changes):
        return dict(
            tag_name=f"v{TARGET}",
            draft=False,
            prerelease=False,
            target_commitish=doc["commit"],
            body=sign(dict(doc, **changes)).decode(),
            assets=[dict(name=name, size=len(DATA), digest="sha256:" + doc["sha256"], state="uploaded")],
        )

    return row


def test_installed_customer_uses_public_feed_and_signed_transaction(stable, monkeypatch, tmp_path):
    # ใช้จุดเริ่มต้นจริงของโปรแกรมที่แพ็กแล้ว จำลอง HTTP, Windows และการเปิด Setup
    good = stable()
    feed = [
        dict(good, tag_name=f"v{TARGET}-qa.pilot", prerelease=True),
        dict(good, tag_name=f"v{TARGET}", draft=True),
        dict(good, tag_name=f"v{TARGET}", prerelease=True),
        dict(good, tag_name="v5.4.0"),
        good,
    ]
    events = []

    def respond(request, timeout):
        assert set(dict(request.header_items())) <= {"User-agent", "Accept"}
        if request.full_url == f"{gh.API}?per_page=100&page=1":
            events.append("index")
            response = io.BytesIO(json.dumps(feed).encode())
            response.headers = {}
            return response
        assert request.full_url == f"{ORIGIN}/releases/download/v{TARGET}/{good['assets'][0]['name']}"
        events.append("download")
        return io.BytesIO(DATA)

    def signature(path, **options):
        assert path.read_bytes() == DATA
        if options:
            assert options == {"github_version": TARGET, "release_signature": "A" * 512}
        events.append("detached" if options else "authenticode")
        return sc.PUBLISHER

    def launch(path, item, folder):
        assert item.version == TARGET and path.read_bytes() == DATA
        assert list(path.parent.glob("backups/*/database.sqlite3"))
        events.append("setup")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(gh, "build_opener", lambda *_: SimpleNamespace(open=respond))
    monkeypatch.setattr(gh, "_windows_signature", signature)
    monkeypatch.setattr(gh, "_windows_system_folder", lambda: tmp_path)
    monkeypatch.setattr(gh, "_read_locked", lambda path: path.open("rb"))
    monkeypatch.setattr(update_panel.update_service, "windows_installer_supported", lambda: True)
    pool = SimpleNamespace(start=lambda work: work.run())
    monkeypatch.setattr(update_panel, "QThreadPool", SimpleNamespace(globalInstance=lambda: pool))
    window = QObject()
    window.isActiveWindow = lambda: False
    window._quitting = False
    window._settings_page_with_draft = lambda: None
    window.polling = object()
    checks = update_panel.ReleaseChecks(window, load_policy=lambda: None)
    monkeypatch.setattr(checks, "_preflight", lambda item: events.append("preflight"))
    monkeypatch.setattr(checks, "_install", launch)
    checks.submit(automatic=True)
    assert checks.github_result == gh.CheckResult("installing", TARGET)
    assert events == ["index", "download", "detached", "authenticode", "preflight", "setup"]
    assert not sc.profile_path().exists()


def test_customer_rejects_wrong_channel_manifest_and_asset(stable, monkeypatch):
    good = stable()
    for row in (
        stable(channel="qa", group="pilot"),
        stable(group="pilot"),
        stable(url=f"{ORIGIN}/wrong"),
        stable(expires=0),
        stable(publisher="f" * 64),
        dict(good, body="unsigned"),
        dict(good, target_commitish="main"),
        dict(good, assets=[dict(good["assets"][0], size=1)]),
    ):
        monkeypatch.setattr(gh, "_releases", lambda row=row: [row])
        with pytest.raises(UpdateBlocked):
            sc.checked(sc.approved)
    # รุ่นเก่าที่ติดตั้งแล้วและแท็ก QA ที่ไม่ติดธง prerelease ต้องไม่ส่งต่อให้ Setup
    skipped = [dict(good, tag_name=f"v{TARGET}-qa.pilot"), dict(good, tag_name=f"v{gh.APP_VERSION}", body="old")]
    monkeypatch.setattr(gh, "_releases", lambda: skipped)
    assert sc.approved() is None


def test_build_and_profile_errors_never_fall_back_to_public(stable, signer, monkeypatch):  # noqa: F811
    pin, sign = signer
    machine = "7" * 64
    profile = sign(dict(kind="enrollment", channel="qa", group="pilot", publisher=pin, origin=ORIGIN, machine=machine))
    path = sc.profile_path()
    path.parent.mkdir(parents=True)
    monkeypatch.setattr(gh, "_releases", lambda: pytest.fail("unexpected public feed"))
    monkeypatch.setattr(sc, "machine_digest", lambda: machine)
    with pytest.raises(UpdateBlocked):
        sc.onboard(profile)
    for build, contents in (("qa", None), ("unknown", None), ("stable", profile), ("stable", b"{}"), ("qa", b"{}")):
        monkeypatch.setattr(sc, "BUILD_CHANNEL", build)
        if contents is not None:
            path.write_bytes(contents)
        with pytest.raises(UpdateBlocked):
            sc.checked(sc.approved)
    path.write_bytes(profile)
    monkeypatch.setattr(gh, "_releases", lambda: [stable()])
    assert sc.approved() is None


def test_customer_rejects_mismatched_windows_signature_before_preflight(stable, monkeypatch):
    monkeypatch.setattr(gh, "_releases", lambda: [stable()])
    monkeypatch.setattr(gh, "_open", lambda _: io.BytesIO(DATA))
    monkeypatch.setattr(gh, "_read_locked", lambda path: path.open("rb"))
    for first, second in [(sc.PUBLISHER, "0" * 64), ("0" * 64, sc.PUBLISHER)]:
        monkeypatch.setattr(
            gh, "_windows_signature", lambda *a, first=first, second=second, **kw: first if kw else second
        )
        with pytest.raises(UpdateBlocked, match="untrusted_publisher"):
            gh.check(
                Path(database.get_db_path()),
                automatic=True,
                enrolled=True,
                auto_install=lambda *_: pytest.fail("launched"),
                preflight=lambda *_: pytest.fail("accepted"),
            )
