"""Local V5.3 QA build. Never upload, install, switch policy or issue certificates."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from komi_version import require_current_release
from tools.release_safety import git_identity
from tools.version_gate import assert_current_version_alignment

ROOT = Path(__file__).resolve().parents[2]
PATCH = "cbc0b67670367a7ef1b780f24375d10d4fe0565b"
# จุดอ้างอิงเดิมของยอดรายงานยังมีผลกับทั้ง 8 ไฟล์
# เปลี่ยนเฉพาะการแสดงคำเตือน Web ที่ตรวจเทียบผลรายงานแล้วใน 5.3.11
STATUS_REVIEW = "09f2d6174c3b054d8ecc22c24fd8c8b34fc67ac4"
STATUS_PATHS = (
    "source/ui/cloud_reports.py",
    "web/app/cloud-report-views.tsx",
)
# ตรวจเฉพาะการแก้เวลา Web ใน 5.3.14 โดยยังตรึงไฟล์รายงานและหน้าจออื่นที่รุ่นเดิม
SYNC_REVIEW = "cc427e13c39965ead76ce2b7cdb4771029c2d55a"
SYNC_PATHS = (
    "source/web_api.py",
    "source/services/summary_service.py",
    "source/services/report_snapshot.py",
)
REPORT_PATHS = (
    "source/services/shared_report_history.py",
    "source/services/subject_history.py",
    "source/services/report_models.py",
    "source/services/report_excel_export.py",
    "source/services/roaming_report.py",
    "web/app/dashboard-types.ts",
    "web/lib/report-user-rows.ts",
    "source/tests/test_report_reading_gaps.py",
)
SIGNER = "0ced52361edc4289243a3a466c28557e3a531bd92a9d85e5bb1339604d4443b6"
VERSION = require_current_release()
TAG = f"v{VERSION}-qa.{PATCH[:7]}"
NAME = f"KOMI_Report_V{VERSION.replace('.', '_')}_Windows_x64_Unified_Installer.exe"


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _clean_commit(root):
    commit, state = git_identity(root)
    require(state == "clean" and re.fullmatch("[a-f0-9]{40}", commit), "Need a clean, committed checkout")
    return commit


def _check_report_sources(root, commit):
    for baseline, paths in ((PATCH, REPORT_PATHS), (STATUS_REVIEW, STATUS_PATHS), (SYNC_REVIEW, SYNC_PATHS)):
        subprocess.run(["git", "merge-base", "--is-ancestor", baseline, commit], cwd=root, check=True)
        subprocess.run(
            ["git", "diff", "--exit-code", "--quiet", "--no-ext-diff", "--no-textconv",
             baseline, commit, "--", *paths],
            cwd=root,
            check=True,
        )


def _identity(root, commit):
    _check_report_sources(root, commit)
    return {
        "version": VERSION,
        "source_commit": commit,
        "reading_patch": PATCH,
        "status_review": STATUS_REVIEW,
        "sync_review": SYNC_REVIEW,
        "tag": TAG,
        "release_decision": "HOLD",
        "production_go": False,
    }


def identity():
    assert_current_version_alignment()
    return _identity(ROOT, _clean_commit(ROOT))


def reviewed_5311_identity(candidate: Path):
    """ตรวจบิลด์เดิมที่สร้างก่อนเพิ่มตัวตรวจ โดยแยก SHA แอปและเครื่องมือตรวจอย่างชัดเจน"""
    tools = identity()
    candidate = candidate.resolve(strict=True)
    top = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=candidate, text=True).strip()
    require(Path(top).resolve(strict=True) == candidate, "Expected checkout root")
    commit = _clean_commit(candidate)
    require(VERSION == "5.3.11" and commit == STATUS_REVIEW, "Unexpected 5.3.11 build source")
    # ไฟล์ทั้งหมดที่ใช้สร้างโปรแกรมต้องตรงกัน รวมทั้งเลขรุ่นและสคริปต์ลงนาม
    changed = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "-z", commit, tools["source_commit"]],
        cwd=ROOT,
    )
    require(set(changed.split(b"\0")) == {
        b"source/tools/private_windows_build.py",
        b"source/tests/test_private_windows_review.py",
        b"",
    }, "Review checkout must differ only in its verifier and tests")
    return dict(_identity(candidate, commit), verifier_commit=tools["source_commit"])


def verify(root, meta):
    from services.update_service import _windows_signature

    setup = root / "staging" / NAME
    signature = setup.with_suffix(".exe.release.txt").read_text("ascii").strip()
    require(re.fullmatch(r"KOMI-SHA256-RSA: [A-Za-z0-9+/]{512}", signature), "Invalid release signature format")
    publisher = _windows_signature(setup, github_version=VERSION, release_signature=signature.split()[1])
    require(publisher == SIGNER, "Unexpected release signer")
    app = root / "build" / "dist" / "KOMI Report V5.3" / "KOMI Report V5.3.exe"
    result = dict(
        meta,
        artifact=NAME,
        artifact_sha256=sha(setup),
        app_sha256=sha(app),
        bytes=setup.stat().st_size,
        publisher=publisher,
    )
    with (root / "WINDOWS_MANIFEST.json").open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    return result


def build(out, meta):
    require(sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64"), "Windows x64 required")
    require(platform.python_version() == (ROOT / ".python-version").read_text().strip(), "Wrong Python")
    require(not out.exists() and not out.is_relative_to(ROOT), "Use a new external build folder")
    node = shutil.which("node.exe")
    npm = shutil.which("npm.cmd")
    require(node and npm, "Need Node and npm")
    web = ROOT / "web"
    require(
        subprocess.check_output([node, "-v"], text=True).strip() == "v" + (ROOT / ".node-version").read_text().strip(),
        "Wrong Node",
    )
    require(
        "npm@" + subprocess.check_output([npm, "-v"], text=True).strip()
        == json.loads((web / "package.json").read_bytes())["packageManager"],
        "Wrong npm",
    )
    require(
        not (web / ".next").exists() and not (web / "node_modules").exists() and not list(web.glob(".env*")),
        "Need pristine Web inputs",
    )
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    run = [str(shell), "-NoProfile", "-NonInteractive"]
    policy = subprocess.check_output([*run, "-Command", "Get-ExecutionPolicy"], text=True).strip()
    require(policy in ("AllSigned", "RemoteSigned"), "No permitted signed-build session")
    env = dict(os.environ, NEXT_TELEMETRY_DISABLED="1", KOMI_DISCOVERY_DISABLED="1", QT_QPA_PLATFORM="offscreen")
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-q",
            "tests/test_private_channel.py",
            "tests/test_update_schedule.py",
            "tests/test_qa_recovery.py",
            "tests/test_fix6_peer_qa.py",
            "tests/test_two_account_weekend.py",
            "tests/test_report_reading_gaps.py",
            "tests/test_manual_peer_report.py",
            "tests/test_desktop_reader_handoff.py",
            "tests/test_github_updates.py",
            "tests/test_sidebar_updates.py",
        ],
        cwd=ROOT / "source",
        env=env,
        check=True,
    )
    for cmd in (["ci", "--no-audit", "--no-fund"], ["run", "test:report-users"], ["run", "build"]):
        subprocess.run([npm, *cmd], cwd=web, env=env, check=True)
    require(identity() == meta, "Source changed")
    out.mkdir(parents=True)
    subprocess.run(
        [
            *run,
            "-File",
            str(ROOT / "packaging/windows/Build-V53.ps1"),
            "-Python",
            sys.executable,
            "-NodeExe",
            node,
            "-WebRoot",
            str(web),
            "-BuildRoot",
            str(out / "build"),
            "-Output",
            str(out / "staging"),
        ],
        cwd=out,
        env=env,
        check=True,
    )
    require(identity() == meta, "Source changed during packaging")
    return verify(out, meta)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, help="Build locally on authorized signing machine only")
    args = parser.parse_args()
    meta = identity()
    print(json.dumps(build(args.output.resolve(), meta) if args.output else meta, indent=2))
