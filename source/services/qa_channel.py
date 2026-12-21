"""Private seed only. An empty reviewed build pin never selects a public fallback."""

import hashlib
import json
import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from komi_version import APP_VERSION, require_current_release
from services import github_updates as gh
from services.update_service import UpdateBlocked, _version

# Set only in a reviewed private seed build, never via environment or preferences.
APPROVAL_SHA256 = None
PUBLISHER = "0ced52361edc4289243a3a466c28557e3a531bd92a9d85e5bb1339604d4443b6"
PATCH = "cbc0b67670367a7ef1b780f24375d10d4fe0565b"


def require(ok):
    if not ok:
        raise UpdateBlocked("qa_evidence_mismatch")


@dataclass(frozen=True)
class PrivateInstaller(gh.Installer):
    lab_vmid: int | None = None

    @property
    def url(self):
        return f"https://github.com/{gh.REPO}/releases/download/v{self.version}-qa.{PATCH[:7]}/{self.name}"


def select(rows, raw, *, machine, current=APP_VERSION):
    pins = APPROVAL_SHA256 if isinstance(APPROVAL_SHA256, tuple) else (APPROVAL_SHA256,)
    require(len(pins) in (1, 2) and len(set(pins)) == len(pins))
    require(all(isinstance(pin, str) and re.fullmatch("[a-f0-9]{64}", pin) for pin in pins))
    digest = hashlib.sha256(raw).hexdigest()
    require(digest in pins)
    approval = json.loads(raw)
    hosts = approval["hosts"]
    require(set(hosts) == {"103", "105"} and len(set(hosts.values())) == 2)
    require(re.fullmatch("[0-9a-f]{64}", machine) and machine in hosts.values())
    lab_vmid = None
    if len(pins) == 2:
        require(approval.get("lab_target") == (103, 105)[pins.index(digest)])
    if "lab_target" in approval:
        lab_vmid = approval["lab_target"]
        require(type(lab_vmid) is int and lab_vmid in (103, 105))
        require(hosts[str(lab_vmid)] == machine)
    require(approval["opt_in"] is True and approval["reading_patch"] == PATCH)
    require(
        approval["publisher"] == PUBLISHER
        and approval["production_go"] is False
        and approval["release_decision"] == "HOLD"
    )
    version = require_current_release(approval["version"])
    require(_version(version) > _version(current))
    tag = f"v{version}-qa.{PATCH[:7]}"
    require(approval["tag"] == tag and re.fullmatch("[0-9a-f]{40}", approval["source_commit"]))
    hits = [r for r in rows if r.get("tag_name") == tag]
    if not hits:
        return None
    require(len(hits) == 1)
    row = hits[0]
    require(
        row.get("draft") is False
        and row.get("prerelease") is True
        and row.get("target_commitish") == approval["source_commit"]
    )
    item = gh._installer_metadata(row, version)
    require(
        len(row["assets"]) == 1
        and item.signature
        and item.digest == approval["artifact_sha256"]
        and item.size == approval["bytes"]
        and item.name == approval["artifact"]
    )
    return PrivateInstaller(item.version, item.name, item.size, item.digest, item.signature, lab_vmid)


def approved(rows):
    require(sys.platform == "win32" and APPROVAL_SHA256 is not None)
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    ) as key:
        guid = winreg.QueryValueEx(key, "MachineGuid")[0]
    require(guid and platform.node())
    machine = hashlib.sha256((platform.node() + "|" + guid).casefold().encode()).hexdigest()
    with Path(sys.executable).with_name("qa-approval.json").open("rb") as stream:
        raw = stream.read(65537)
    require(len(raw) <= 65536)
    return select(rows, raw, machine=machine)
