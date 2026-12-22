"""ทดสอบตัวตรวจรีวิวกับ commit จริงใน Git ชั่วคราวที่ไม่มีข้อมูลเครื่องลูกค้า"""

import subprocess
from types import SimpleNamespace

import pytest

from tools import private_windows_build as build


def git(root, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "-c", "commit.gpgsign=false", *args], cwd=root, text=True,
    ).strip()


def put(root, paths, data):
    for name in paths:
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(data, encoding="utf-8")
    git(root, "add", "--", *paths)
    git(root, "commit", "-qm", "fixture")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def history(tmp_path, monkeypatch):
    root = tmp_path / "source-tree"
    root.mkdir()
    git(root, "init", "-q")
    base = put(root, build.REPORT_PATHS + build.STATUS_PATHS + build.SYNC_PATHS, "original")
    reviewed = put(root, build.STATUS_PATHS + build.SYNC_PATHS, "reviewed UI")
    monkeypatch.setattr(build, "ROOT", root)
    monkeypatch.setattr(build, "PATCH", base)
    monkeypatch.setattr(build, "STATUS_REVIEW", reviewed)
    monkeypatch.setattr(build, "SYNC_REVIEW", reviewed)
    monkeypatch.setattr(build, "VERSION", "5.3.11")
    monkeypatch.setattr(build, "assert_current_version_alignment", lambda: None)
    return SimpleNamespace(base=base, reviewed=reviewed, root=root, candidate=tmp_path / "candidate")


def test_approved_baseline_is_exact_and_does_not_replace_original_report_guard():
    assert build.PATCH == "cbc0b67670367a7ef1b780f24375d10d4fe0565b"
    assert build.STATUS_REVIEW == "09f2d6174c3b054d8ecc22c24fd8c8b34fc67ac4"
    assert set(build.STATUS_PATHS) == {
        "source/ui/cloud_reports.py", "web/app/cloud-report-views.tsx",
    }
    assert build.SYNC_REVIEW == "cc427e13c39965ead76ce2b7cdb4771029c2d55a"
    assert set(build.SYNC_PATHS) == {
        "source/web_api.py", "source/services/report_snapshot.py", "source/services/summary_service.py",
    }
    assert set(build.REPORT_PATHS) == {
        "source/services/shared_report_history.py", "source/services/subject_history.py",
        "source/services/report_models.py", "source/services/report_excel_export.py",
        "source/services/roaming_report.py", "web/app/dashboard-types.ts",
        "web/lib/report-user-rows.ts", "source/tests/test_report_reading_gaps.py",
    }


@pytest.mark.parametrize("name", build.REPORT_PATHS + build.STATUS_PATHS + build.SYNC_PATHS)
def test_any_changed_protected_file_is_rejected(history, name):
    assert build.identity()["source_commit"] == history.reviewed
    put(history.root, [name], "unreviewed")
    with pytest.raises(subprocess.CalledProcessError):
        build.identity()


def test_matching_content_without_review_ancestry_is_rejected(history):
    git(history.root, "checkout", "-q", "--detach", history.base)
    put(history.root, ["unrelated"], "side branch")
    put(history.root, build.STATUS_PATHS + build.SYNC_PATHS, "reviewed UI")
    with pytest.raises(subprocess.CalledProcessError):
        build.identity()


def test_older_report_changes_cannot_be_approved_by_reviewing_new_ui(history, monkeypatch):
    changed = put(history.root, [build.REPORT_PATHS[0]], "changed accounting")
    monkeypatch.setattr(build, "STATUS_REVIEW", changed)
    with pytest.raises(subprocess.CalledProcessError):
        build.identity()


def test_verifier_does_not_relabel_a_previous_build(history):
    git(history.root, "worktree", "add", "--quiet", "--detach", str(history.candidate), history.reviewed)
    tools = put(history.root, [
        "source/tools/private_windows_build.py", "source/tests/test_private_windows_review.py",
    ], "review tooling")
    meta = build.reviewed_5311_identity(history.candidate)
    assert meta["source_commit"] == history.reviewed and meta["verifier_commit"] == tools
    assert meta["reading_patch"] == history.base and meta["status_review"] == history.reviewed
    assert meta["release_decision"] == "HOLD" and meta["production_go"] is False
    with pytest.raises(RuntimeError, match="checkout root"):
        build.reviewed_5311_identity(history.candidate / "source")
    with pytest.raises(RuntimeError, match="Unexpected"):
        build.reviewed_5311_identity(history.root)
    put(history.root, ["source/unrelated.py"], "unreviewed change outside protected list")
    with pytest.raises(RuntimeError, match="differ only"):
        build.reviewed_5311_identity(history.candidate)
    (history.candidate / "new-file").write_text("dirty", encoding="utf-8")
    with pytest.raises(RuntimeError, match="clean"):
        build.reviewed_5311_identity(history.candidate)


def test_sync_review_cannot_approve_changes_to_other_status_files(history, monkeypatch):
    changed = put(history.root, [build.STATUS_PATHS[0]], "unreviewed status change")
    monkeypatch.setattr(build, "SYNC_REVIEW", changed)
    with pytest.raises(subprocess.CalledProcessError):
        build.identity()
