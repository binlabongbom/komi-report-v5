"""Private QA preflight only. No stable client import, installer launch or public writes."""

import argparse
import json
import platform
import re
import sys
import tempfile
from pathlib import Path

from services import github_updates as gh
from services.update_service import UpdateBlocked, _version
from tools.private_windows_build import NAME, PATCH, SIGNER, TAG, VERSION, identity, sha

BASELINE = "c1706d5ad9fc6043d4ad656a407fe1a26d5ca112135e1ff10c73c41219cf8401"


class Candidate(gh.Installer):
    @property
    def url(self):
        return f"https://github.com/{gh.REPO}/releases/download/{TAG}/{self.name}"


def require(condition):
    if not condition:
        raise UpdateBlocked("qa_evidence_mismatch")


def select(rows, approval, *, current, commit, vmid):
    require(type(vmid) is int and vmid in (103, 105))
    require(current == "5.3.6" and _version(VERSION) > _version(current))
    require(approval.get("vmid") == vmid and approval.get("opt_in") is True)
    require(
        approval.get("reading_patch") == PATCH
        and approval.get("source_commit") == commit
        and re.fullmatch("[a-f0-9]{40}", commit)
        and approval.get("publisher") == SIGNER
    )
    require(
        approval.get("tag") == TAG
        and approval.get("version") == VERSION
        and approval.get("artifact") == NAME
        and approval.get("production_go") is False
        and approval.get("release_decision") == "HOLD"
    )
    matches = [row for row in rows if row.get("tag_name") == TAG]
    if not matches:
        return None
    require(len(matches) == 1 and gh.latest_installer(matches, current) is None)
    row = matches[0]
    require(row.get("draft") is False and row.get("prerelease") is True and row.get("target_commitish") == commit)
    info = gh._installer_metadata(row, VERSION)
    require(info.signature and info.digest == approval.get("artifact_sha256") and info.size == approval.get("bytes"))
    require(len(row["assets"]) == 1)
    return Candidate(info.version, info.name, info.size, info.digest, info.signature)


def verify(approval, vmid):
    require(sys.platform == "win32" and platform.node().casefold() == approval["hostname"].casefold())
    program = Path.home() / "AppData/Local/Programs/KOMI Report V5.3/KOMI Report V5.3.exe"
    require(sha(program) == BASELINE)
    candidate = select(gh._releases(), approval, current="5.3.6", commit=identity()["source_commit"], vmid=vmid)
    if candidate is None:
        return "not_found"
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / candidate.name
        with gh._installer_file(candidate, path, lambda: False):
            require(
                gh._windows_signature(path, github_version=VERSION, release_signature=candidate.signature) == SIGNER
            )
    return "verified_only"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--vmid", type=int, choices=(103, 105), required=True)
    parser.add_argument("--approval", type=Path, required=True, help="Reviewed local QA record from the operator")
    args = parser.parse_args()
    print(verify(json.loads(args.approval.read_bytes()), args.vmid))
