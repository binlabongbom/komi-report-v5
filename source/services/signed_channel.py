"""Signed GitHub updates. The build selects QA enrollment or public stable."""

import base64
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from komi_version import APP_VERSION, require_current_release
from services import github_updates as gh
from services.update_service import UpdateBlocked, _filename, _version, _write_json

PUBLISHER = "0ced52361edc4289243a3a466c28557e3a531bd92a9d85e5bb1339604d4443b6"
# กำหนดตอนสร้างบิลด์เท่านั้น ชุดทดสอบที่ไม่มีโปรไฟล์ต้องไม่เปลี่ยนไปรับรุ่นลูกค้า
BUILD_CHANNEL = "qa"
SLUG = "[a-z][a-z0-9-]{0,39}"
LIMIT = 65536


def require(ok):
    if not ok:
        raise UpdateBlocked("channel_evidence_mismatch")


def unique(entries):
    result = dict(entries)
    require(len(result) == len(entries))
    return result


def verified(raw, kind, now):
    require(len(raw) <= LIMIT)
    envelope = json.loads(raw, object_pairs_hook=unique)
    require(set(envelope) == {"cert", "payload", "signature"})
    cert, data, sig = (base64.b64decode(envelope[k], validate=True) for k in ("cert", "payload", "signature"))
    require(hashlib.sha256(cert).hexdigest() == PUBLISHER)
    leaf = x509.load_der_x509_certificate(cert)
    key = leaf.public_key()
    require(isinstance(key, rsa.RSAPublicKey) and key.key_size == 3072)
    require(leaf.not_valid_before_utc.timestamp() <= now < leaf.not_valid_after_utc.timestamp())
    key.verify(sig, data, padding.PKCS1v15(), hashes.SHA256())
    doc = json.loads(data, object_pairs_hook=unique)
    require(doc["kind"] == kind and re.fullmatch(SLUG, doc["channel"]) and doc["publisher"] == PUBLISHER)
    return doc


@dataclass(frozen=True)
class EnrolledInstaller(gh.Installer):
    group: str = ""
    location: str = ""
    expires: int = 0

    @property
    def url(self):
        return self.location


def enrollment(raw, machine, now):
    doc = verified(raw, "enrollment", now)
    require(set(doc) == {"kind", "channel", "publisher", "origin", "machine", "group"})
    require(re.fullmatch(SLUG, doc["group"]))
    require(re.fullmatch("[a-f0-9]{64}", machine) and doc["machine"] == machine)
    require(doc["origin"] == f"https://github.com/{gh.REPO}")
    return doc


def _tag_suffix(profile):
    if BUILD_CHANNEL == "stable":
        require(profile["channel"] == "stable" and profile["group"] == "public")
        require(profile["origin"] == f"https://github.com/{gh.REPO}")
        return ""
    require(BUILD_CHANNEL == "qa")
    return f"-{profile['channel']}.{profile['group']}"


def select(raw, profile, now, current=APP_VERSION):
    doc = verified(raw, "release", now)
    require(
        set(doc)
        == {
            "kind",
            "channel",
            "publisher",
            "group",
            "version",
            "name",
            "url",
            "size",
            "sha256",
            "issued",
            "expires",
            "signature",
            "commit",
            "policy",
        }
    )
    require(doc["channel"] == profile["channel"] and doc["group"] == profile["group"])
    require(doc["policy"] == "authenticode-valid-and-pinned-v1")
    require(type(doc["issued"]) is int and type(doc["expires"]) is int)
    require(doc["issued"] <= now < doc["expires"] <= doc["issued"] + 7 * 86400)
    require(re.fullmatch("[0-9a-f]{40}", doc["commit"]))
    version = require_current_release(doc["version"])
    name = _filename(doc)
    tag = f"v{version}{_tag_suffix(profile)}"
    url = f"{profile['origin']}/releases/download/{tag}/{name}"
    require(doc["name"] == name and doc["url"] == url)
    require(type(doc["size"]) is int and 0 < doc["size"] <= 4 * 1024**3)
    require(re.fullmatch("[a-f0-9]{64}", doc["sha256"]) and re.fullmatch("[A-Za-z0-9+/]{512}", doc["signature"]))
    require(_version(version) >= _version(current))
    return EnrolledInstaller(
        version, name, doc["size"], doc["sha256"], doc["signature"], profile["group"], url, doc["expires"]
    )


def remember(root, item):
    """Call under the existing transaction lock. Allow identical retries only."""
    require(time.time() < item.expires)
    path = gh.plain_path(root / "channel-highest.json")
    if path.exists():
        old = json.loads(path.read_bytes(), object_pairs_hook=unique)
        require(
            _version(item.version) > _version(old["version"])
            or (item.version == old["version"] and item.digest == old["sha256"])
        )
        if item.version == old["version"]:
            return
    _write_json(path, {"version": item.version, "sha256": item.digest})


def machine_digest():
    require(sys.platform == "win32")
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    ) as key:
        guid = winreg.QueryValueEx(key, "MachineGuid")[0]
    require(isinstance(guid, str) and guid)
    return hashlib.sha256(guid.casefold().encode()).hexdigest()


def profile_path():
    return gh.plain_path(Path(os.environ["LOCALAPPDATA"]) / "KOMI-Updates" / "enrollment.json")


def onboard(raw):
    require(BUILD_CHANNEL == "qa")
    profile = enrollment(raw, machine_digest(), time.time())
    path = profile_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Provision once. The Settings import must never replace a managed profile.
    with path.open("xb") as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    return profile


def approved():
    path = profile_path()
    if BUILD_CHANNEL == "stable":
        # เครื่องที่มีโปรไฟล์เดิมหรืออ่านสถานะไม่ได้ ต้องหยุดให้ตรวจสอบก่อนเสมอ
        try:
            path.lstat()
        except FileNotFoundError:
            profile = dict(channel="stable", group="public", origin=f"https://github.com/{gh.REPO}")
        else:
            raise UpdateBlocked("channel_evidence_mismatch")
    else:
        require(BUILD_CHANNEL == "qa")
        with path.open("rb") as stream:
            profile = enrollment(stream.read(LIMIT + 1), machine_digest(), time.time())
    return discover(gh._releases(), profile, time.time())


def discover(rows, profile, now, current=APP_VERSION):
    # Untrusted index fields can only select a packet for verification.
    suffix = _tag_suffix(profile)
    prerelease = BUILD_CHANNEL == "qa"
    pattern = re.compile(r"v(5[.]3[.](?:0|[1-9][0-9]{0,3}))" + re.escape(suffix))
    candidates = {}
    for row in rows:
        if row.get("draft") is not False or row.get("prerelease") is not prerelease:
            continue
        match = pattern.fullmatch(row.get("tag_name") or "")
        if not match:
            continue
        version = match[1]
        if not prerelease and _version(version) <= _version(current):
            continue
        require(version not in candidates)
        candidates[version] = row
    if not candidates:
        return None
    version = max(candidates, key=_version)
    row = candidates[version]
    raw = row["body"].strip().encode("utf-8")
    item = select(raw, profile, now, current)
    require(item.version == version)
    require(verified(raw, "release", now)["commit"] == row["target_commitish"])
    asset = gh._installer_metadata(row, version)
    require(len(row["assets"]) == 1 and asset.size == item.size and asset.digest == item.digest)
    return item


def checked(fn, *args):
    try:
        return fn(*args)
    except UpdateBlocked:
        raise
    except (
        InvalidSignature,
        UnsupportedAlgorithm,
        AttributeError,
        TypeError,
        KeyError,
        ValueError,
        RuntimeError,
        OverflowError,
    ) as error:
        raise UpdateBlocked("channel_evidence_mismatch") from error
    except (gh.HTTPError, gh.URLError, TimeoutError, ConnectionError):
        raise
    except OSError as error:
        raise UpdateBlocked("channel_state_unavailable") from error
