"""Keep runtime pins, secure downloads and locked CA tooling in sync."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
import zipfile
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from tools import build_windows_rc as windows
from tools import package_windows_test_kit as portable

ROOT = Path(__file__).resolve().parents[2]


def test_runtime_pins_match_windows_builders_and_web_metadata():
    python_version = (ROOT / ".python-version").read_text().strip()
    node_version = (ROOT / ".node-version").read_text().strip()
    package = json.loads((ROOT / "web/package.json").read_text())
    lock = json.loads((ROOT / "web/package-lock.json").read_text())
    assert python_version == portable.PYTHON_VERSION == "3.14.11"
    assert node_version == windows.NODE_VERSION == "24.24.0"
    assert windows.NPM_VERSION == "12.2.3"
    assert package["packageManager"] == f"npm@{windows.NPM_VERSION}"
    assert (
        package["engines"]
        == lock["packages"][""]["engines"]
        == {"node": f">={node_version} <25", "npm": f">={windows.NPM_VERSION} <13"}
    )
    setup = (ROOT / "tools/ci/setup_cloud.sh").read_text()
    assert f"npm@{windows.NPM_VERSION}" in setup
    assert "--locked" in setup


def test_ca_security_tools_remain_locked_with_hashes():
    lock = tomllib.loads((ROOT / "source/uv.lock").read_text())
    packages = {item["name"]: item for item in lock["package"]}
    exported = (ROOT / "source/requirements-dev.lock.txt").read_text()
    for name, version in [("certifi", "2026.11.20"), ("pip", "26.3.1"), ("uv", "0.14.0")]:
        assert packages[name]["version"] == version
        assert f"{name}=={version} \\\n    --hash=sha256:" in exported
        assert all(wheel["hash"].startswith("sha256:") for wheel in packages[name]["wheels"])


def test_python_runtime_checksum_is_verified_before_extraction(tmp_path, monkeypatch):
    archive = tmp_path / "python.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("python314._pth", "#import site\n")
        zipped.writestr("python.exe", b"synthetic runtime")
    data = archive.read_bytes()
    monkeypatch.setattr(portable.urllib.request, "urlretrieve", lambda _url, path: path.write_bytes(data))
    rejected = tmp_path / "rejected"
    with pytest.raises(RuntimeError, match="checksum verification failed"):
        portable.download_python_runtime(rejected)
    assert not list(rejected.iterdir())

    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(portable, "PYTHON_EMBED_SHA256", digest)
    accepted = tmp_path / "accepted"
    assert portable.download_python_runtime(accepted) == digest
    assert (accepted / "python.exe").is_file()
    assert "import site" in (accepted / "python314._pth").read_text()


def test_node_runtime_requires_reviewed_and_downloaded_checksums(tmp_path, monkeypatch):
    archive = tmp_path / "node.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("node/node.exe", b"synthetic runtime")
    data = archive.read_bytes()
    digest = hashlib.sha256(data).hexdigest()

    def download(url, path):
        if url == windows.NODE_ARCHIVE_URL:
            path.write_bytes(data)
        else:
            path.write_text(f"{digest}  {windows.NODE_ARCHIVE}\n")

    monkeypatch.setattr(windows, "_download", download)
    rejected = tmp_path / "rejected"
    with pytest.raises(windows.ReleaseContractError, match="checksum verification failed"):
        windows.install_node_runtime(rejected)
    assert not rejected.exists()
    monkeypatch.setattr(windows, "NODE_ARCHIVE_SHA256", digest)
    accepted = tmp_path / "accepted"
    assert windows.install_node_runtime(accepted) == digest
    assert (accepted / "node.exe").is_file()


def test_snmp_decoder_security_patch_is_aligned_in_all_locks():
    lock = tomllib.loads((ROOT / "source/uv.lock").read_text())
    packages = {item["name"]: item for item in lock["package"]}
    assert packages["pyasn1"]["version"] == "0.6.5"
    for name in ("requirements.lock.txt", "requirements-windows-x64.lock.txt", "requirements-dev.lock.txt"):
        exported = (ROOT / "source" / name).read_text()
        assert "pyasn1==0.6.5 \\\n    --hash=sha256:" in exported
        assert "pyasn1==0.6.4" not in exported


def _windows_pins(path: Path) -> dict[str, str]:
    """ตรวจ marker ของเครื่องเป้าหมายเดียวกัน แม้รันเทสต์บนระบบอื่น"""
    env = {
        "implementation_name": "cpython", "platform_python_implementation": "CPython",
        "sys_platform": "win32", "os_name": "nt", "platform_system": "Windows",
        "platform_machine": "AMD64", "python_version": "3.14",
        "python_full_version": (ROOT / ".python-version").read_text().strip(),
    }
    pins = {}
    for line in path.read_text(encoding="utf-8").replace("\\\n", "").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        text, *hashes = line.split("--hash=")
        assert hashes and all(re.fullmatch("sha256:[a-f0-9]{64}", h.strip()) for h in hashes)
        req = Requirement(text.strip())
        pin, = req.specifier
        assert pin.operator == "==" and "*" not in pin.version
        if not req.marker or req.marker.evaluate(env):
            name = canonicalize_name(req.name)
            assert name not in pins
            pins[name] = pin.version
    assert pins
    return pins


def test_windows_runtime_and_ci_match_the_shared_dev_lock():
    src = ROOT / "source"
    project = tomllib.loads((src / "pyproject.toml").read_text(encoding="utf-8"))
    direct = [s for s in (src / "requirements.txt").read_text().splitlines() if s and not s.startswith("#")]
    assert set(map(Requirement, direct)) == set(map(Requirement, project["project"]["dependencies"]))
    runtime = _windows_pins(src / "requirements.lock.txt")
    assert runtime == _windows_pins(src / "requirements-windows-x64.lock.txt")
    dev = _windows_pins(src / "requirements-dev.lock.txt")
    assert runtime.items() <= dev.items()
    for req in map(Requirement, direct):
        assert runtime[canonicalize_name(req.name)] in req.specifier
    audit = _windows_pins(ROOT / "tools/ci/requirements-audit.lock.txt")
    for name in audit.keys() & dev.keys():
        assert audit[name] == dev[name], name
    assert "tools/ci/requirements-audit.lock.txt" in (ROOT / ".github/workflows/free-security-audit.yml").read_text()
