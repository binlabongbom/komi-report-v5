import base64
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from services import signed_channel as q
from services.update_service import _canonical_release


@pytest.fixture(scope="module")
def signer():
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    now = datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "fixture")])
    cert = (
        x509.CertificateBuilder()
        .issuer_name(name)
        .subject_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.DER)
    )

    def sign(doc):
        data = _canonical_release(doc)
        sig = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        return json.dumps(
            {k: base64.b64encode(v).decode() for k, v in dict(cert=cert, payload=data, signature=sig).items()}
        ).encode()

    return hashlib.sha256(cert).hexdigest(), sign


@pytest.fixture
def signed_lab(signer, monkeypatch):
    pin, sign = signer
    monkeypatch.setattr(q, "PUBLISHER", pin)
    now = int(time.time())
    base = dict(channel="preview", publisher=pin, group="first")
    origin = f"https://github.com/{q.gh.REPO}"
    raw = sign(dict(base, kind="enrollment", machine="1" * 64, origin=origin))

    def release(version, **changes):
        name = q._filename({"version": version})
        doc = dict(
            base,
            kind="release",
            version=version,
            name=name,
            url=f"{origin}/releases/download/v{version}-preview.first/{name}",
            issued=now - 5,
            expires=now + 3600,
            sha256=hashlib.sha256(version.encode()).hexdigest(),
            size=55,
            signature="A" * 512,
            commit="b" * 40,
            policy="authenticode-valid-and-pinned-v1",
        )
        return sign(dict(doc, **changes))

    return raw, release, now


def test_same_enrollment_two_releases(signed_lab, tmp_path):
    raw, release, now = signed_lab
    before = hashlib.sha256(raw).digest()
    previous = None
    for current, target in [("5.3.7", "5.3.8"), ("5.3.8", "5.3.9"), ("5.3.9", "5.3.10"), ("5.3.10", "5.3.11"), ("5.3.11", "5.3.12"), ("5.3.12", "5.3.13"), ("5.3.13", "5.3.14"), ("5.3.14", "5.3.15"), ("5.3.15", "5.3.16"), ("5.3.16", "5.3.17"), ("5.3.17", "5.3.18"), ("5.3.18", "5.3.19"), ("5.3.19", "5.3.20"), ("5.3.20", "5.3.21"), ("5.3.21", "5.3.22"), ("5.3.22", "5.3.23"), ("5.3.23", "5.3.24"), ("5.3.24", "5.3.25")]:
        lab = q.enrollment(raw, "1" * 64, now)
        item = q.select(release(target), lab, now, current)
        assert item.version == target
        q.remember(tmp_path, item)
        q.remember(tmp_path, item)
        if previous:
            with pytest.raises(q.UpdateBlocked):
                q.remember(tmp_path, previous)
        previous = item
        with pytest.raises(q.UpdateBlocked):
            q.remember(tmp_path, q.select(release(target, sha256="0" * 64), lab, now, current))
    assert hashlib.sha256(raw).digest() == before


@pytest.mark.parametrize("current,target", [("5.3.9", "5.3.10"), ("5.3.10", "5.3.11"), ("5.3.11", "5.3.12"), ("5.3.12", "5.3.13"), ("5.3.13", "5.3.14"), ("5.3.14", "5.3.15"), ("5.3.15", "5.3.16"), ("5.3.16", "5.3.17"), ("5.3.17", "5.3.18"), ("5.3.18", "5.3.19"), ("5.3.19", "5.3.20"), ("5.3.20", "5.3.21"), ("5.3.21", "5.3.22"), ("5.3.22", "5.3.23"), ("5.3.23", "5.3.24"), ("5.3.24", "5.3.25")])
def test_pilot_is_never_a_customer_upgrade(signer, signed_lab, monkeypatch, tmp_path, current, target):
    # ใช้ข้อมูลที่ลงนามชุดเดียวกันทั้งสองช่อง เพื่อทดสอบเลขรุ่นสองหลักและการแยกผู้รับ
    pin, sign = signer
    _, release, now = signed_lab
    origin = f"https://github.com/{q.gh.REPO}"
    profile = dict(channel="qa", group="pilot", origin=origin)
    raw = sign(dict(profile, publisher=pin, kind="enrollment", machine="1" * 64))

    def row(version):
        tag = f"v{version}-qa.pilot"
        name = q._filename({"version": version})
        body = release(version, channel="qa", group="pilot", url=f"{origin}/releases/download/{tag}/{name}")
        asset = dict(
            name=name, state="uploaded", size=55, digest="sha256:" + hashlib.sha256(version.encode()).hexdigest()
        )
        return dict(
            tag_name=tag, draft=False, prerelease=True, target_commitish="b" * 40, body=body.decode(), assets=[asset]
        )

    old, new = row(current), row(target)
    discover = q.discover
    monkeypatch.setattr(q, "discover", lambda rows, group, ts: discover(rows, group, ts, current))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lab"))
    monkeypatch.setattr(q, "machine_digest", lambda: "1" * 64)
    q.onboard(raw)
    for rows in ([old, new], [new, old]):
        monkeypatch.setattr(q.gh, "_releases", lambda rows=rows: rows)
        assert q.approved().version == target
    assert q.profile_path().read_bytes() == raw

    # จำลองเครื่องลูกค้าใหม่ ยังไม่มีไฟล์โปรไฟล์และต้องไม่ขอรหัสเครื่องหรือส่งข้อมูลล็อกอิน
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "customer"))
    monkeypatch.setattr(q, "BUILD_CHANNEL", "stable")
    monkeypatch.setattr(q, "machine_digest", lambda: pytest.fail("unexpected device lookup"))
    monkeypatch.setattr(q.gh, "build_opener", lambda *_: pytest.fail("unexpected network request"))
    for row_qa in (new, dict(new, prerelease=False), dict(new, tag_name=f"v{target}")):
        monkeypatch.setattr(q.gh, "_releases", lambda row_qa=row_qa: [row_qa])
        assert q.approved() is None
    monkeypatch.setattr(q.gh, "_releases", lambda: [dict(new, tag_name=f"v{target}", prerelease=False)])
    with pytest.raises(q.UpdateBlocked, match="channel_evidence_mismatch"):
        q.approved()
    assert not q.profile_path().exists()


def test_tamper_and_target(signed_lab):
    raw, release, now = signed_lab
    with pytest.raises(q.UpdateBlocked):
        q.enrollment(raw, "2" * 64, now)
    lab = q.enrollment(raw, "1" * 64, now)
    packet = json.loads(release("5.3.8"))
    packet["payload"] = json.loads(release("5.3.9"))["payload"]
    with pytest.raises(q.UpdateBlocked):
        q.checked(q.select, json.dumps(packet).encode(), lab, now)
    with pytest.raises(q.UpdateBlocked):
        q.select(release("5.3.8"), lab, now, "5.3.9")
    with pytest.raises(q.UpdateBlocked):
        q.gh.GitHubRedirect().redirect_request(None, None, 302, None, None, "http://github.com/file")


@pytest.mark.parametrize(
    "change",
    [
        dict(group="second"),
        dict(channel="stable"),
        dict(url="https://github.com/"),
        dict(name="other.exe"),
        dict(size=True),
        dict(expires=0),
        dict(policy="other"),
        dict(publisher="0" * 64),
    ],
)
def test_signed_wrong_policy(signed_lab, change):
    raw, release, now = signed_lab
    with pytest.raises(q.UpdateBlocked):
        q.select(release("5.3.8", **change), q.enrollment(raw, "1" * 64, now), now, current="5.3.7")


def test_sequential_checks_preserve_seed(signed_lab, tmp_path, monkeypatch):
    import io
    from pathlib import Path

    import database
    from services import github_updates as gh

    raw, release, now = signed_lab
    db = Path(database.get_db_path())
    events = []
    stable_picker = gh.latest_installer
    monkeypatch.setattr(gh, "latest_installer", lambda *a: pytest.fail("no stable fallback"))
    monkeypatch.setattr(gh, "_windows_signature", lambda *args, **kw: q.PUBLISHER)
    monkeypatch.setattr(gh, "_windows_system_folder", lambda: tmp_path)
    monkeypatch.setattr(gh, "_read_locked", lambda path: path.open("rb"))

    def install(path, item, system_folder):
        assert path.read_bytes() == item.version.encode()
        assert list(path.parent.glob("backups/*/database.sqlite3"))
        events.append(item.version)

    def approved():
        lab = q.enrollment(raw, "1" * 64, now)
        row = dict(
            draft=False,
            prerelease=True,
            tag_name=f"v{target}-preview.first",
            body=packet.decode(),
            target_commitish="b" * 40,
            assets=[
                dict(
                    name=q._filename({"version": target}),
                    state="uploaded",
                    size=len(target),
                    digest="sha256:" + hashlib.sha256(target.encode()).hexdigest(),
                )
            ],
        )
        assert stable_picker([row], current="5.3.6") is None
        return q.discover([row], lab, now, gh.APP_VERSION)

    monkeypatch.setattr(q, "approved", approved)
    for current, target in (("5.3.7", "5.3.8"), ("5.3.8", "5.3.9"), ("5.3.9", "5.3.10"), ("5.3.10", "5.3.11"), ("5.3.11", "5.3.12"), ("5.3.12", "5.3.13"), ("5.3.13", "5.3.14"), ("5.3.14", "5.3.15"), ("5.3.15", "5.3.16"), ("5.3.16", "5.3.17"), ("5.3.17", "5.3.18"), ("5.3.18", "5.3.19"), ("5.3.19", "5.3.20"), ("5.3.20", "5.3.21"), ("5.3.21", "5.3.22"), ("5.3.22", "5.3.23"), ("5.3.23", "5.3.24"), ("5.3.24", "5.3.25")):
        monkeypatch.setattr(gh, "APP_VERSION", current)
        packet = release(target, size=len(target))
        monkeypatch.setattr(gh, "_open", lambda url, data=target: io.BytesIO(data.encode()))
        options = dict(automatic=True, enrolled=True, preflight=lambda item: None, auto_install=install)
        assert gh.check(db, **options).status == "installing"
        assert gh.check(db, **options).status == "already_opened"
        monkeypatch.setattr(gh, "APP_VERSION", target)
        assert gh.check(db, **options).status == "current"
    assert events == ["5.3.8", "5.3.9", "5.3.10", "5.3.11", "5.3.12", "5.3.13", "5.3.14", "5.3.15", "5.3.16", "5.3.17", "5.3.18", "5.3.19", "5.3.20", "5.3.21", "5.3.22", "5.3.23", "5.3.24", "5.3.25"]


def test_first_enrollment_no_overwrite_or_fallback(signed_lab, tmp_path, monkeypatch):
    raw, release, now = signed_lab
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(q, "machine_digest", lambda: "1" * 64)
    with pytest.raises(q.UpdateBlocked):
        q.checked(q.onboard, b"{}")
    assert not q.profile_path().exists()
    q.onboard(raw)
    with pytest.raises(FileExistsError):
        q.onboard(raw)
    assert q.profile_path().read_bytes() == raw

    def offline(url):
        assert url.startswith(q.gh.API + "?")
        raise q.gh.URLError("offline")

    monkeypatch.setattr(q.gh, "_open", offline)
    monkeypatch.setattr(q.gh, "latest_installer", lambda *a: pytest.fail("fallback"))
    with pytest.raises(q.UpdateBlocked, match="github_unavailable"):
        q.gh.check(tmp_path / "test.db", automatic=True, enrolled=True)
    assert q.profile_path().read_bytes() == raw


@pytest.mark.parametrize(
    "origin",
    [
        "http://updates.example.org",
        "https://guest@example.org",
        "https://updates.example.org/path",
        "https://updates.example.org?key=value",
    ],
)
def test_reject_ambiguous_origin(signer, monkeypatch, origin):
    pin, sign = signer
    monkeypatch.setattr(q, "PUBLISHER", pin)
    raw = sign(
        dict(channel="preview", group="first", publisher=pin, machine="1" * 64, kind="enrollment", origin=origin)
    )
    with pytest.raises(q.UpdateBlocked):
        q.enrollment(raw, "1" * 64, time.time())


def test_system_proxy_and_tls():
    import ssl
    from urllib.request import HTTPSHandler, ProxyHandler

    opener = q.gh.build_opener(q.gh.GitHubRedirect())
    assert (
        any(isinstance(h, ProxyHandler) for h in opener.handlers)
        or not __import__("urllib.request").request.getproxies()
    )
    tls = next(h for h in opener.handlers if isinstance(h, HTTPSHandler))
    ctx = tls._context or ssl.create_default_context()
    assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED


def test_published_metadata_must_match(signed_lab):
    raw, release, now = signed_lab
    profile = q.enrollment(raw, "1" * 64, now)
    v = "5.3.8"
    asset = dict(
        name=q._filename({"version": v}),
        state="uploaded",
        size=55,
        digest="sha256:" + hashlib.sha256(v.encode()).hexdigest(),
    )
    row = dict(
        draft=False,
        prerelease=True,
        tag_name=f"v{v}-preview.first",
        target_commitish="b" * 40,
        assets=[asset],
        body=release(v).decode(),
    )
    for invalid in (dict(row, draft=True), dict(row, prerelease=False), dict(row, tag_name=f"v{v}-preview.second")):
        assert q.discover([invalid], profile, now, "5.3.7") is None
    for invalid in (
        dict(row, target_commitish="main"),
        dict(row, assets=[asset, asset]),
        dict(row, assets=[dict(asset, size=54)]),
        dict(row, assets=[dict(asset, digest="sha256:" + "0" * 64)]),
    ):
        with pytest.raises(q.UpdateBlocked):
            q.discover([invalid], profile, now, "5.3.7")
