"""Exercise the source-only delivery layout, without building an installer."""

import json
import io
import os
from pathlib import Path
import subprocess
import sys

import pytest

import database
from test_copy_import_staging import commit_args, output, source_args
from test_historical_upgrade_baselines import baseline
from test_import_preview import fingerprint
from tools.build_windows_rc import copy_runtime_sources


def test_source_only_layout_contains_fixed_worker_and_can_import_without_checkout_pythonpath(tmp_path):
    old = tmp_path / "old"
    baseline.generate(old, "5.2.17")
    before = fingerprint(old)
    runtime = tmp_path / "owned-source-layout/source"
    copy_runtime_sources(runtime)  # Authored Python sources only; no build_payload.
    assert (runtime / "tools/copy_import_worker.py").is_file()
    assert not (runtime / "tools/build_windows_rc.py").exists()
    script = runtime / "tools/db_recovery.py"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["KOMI_V53_DB_PATH"] = str(database.get_db_path())

    def run(*args):
        result = subprocess.run(
            [sys.executable, "-I", str(script), *map(str, args)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf8",
            timeout=60,
        )
        assert not result.stderr, result.stderr
        return result.returncode, json.loads(result.stdout)

    code, review = run("preview-copy-stage", *source_args(old))
    assert code == 0 and review["status"] == "copy_reviewed", review
    target = output(tmp_path)
    code, receipt = run(*commit_args(old, target, review))
    assert code == 0 and receipt["status"] == "staged_ready", receipt
    assert not receipt["database_activated"] and receipt["target_schema"] == 35
    assert run("inspect-copy-stage", "--root", target) == (0, receipt)
    assert fingerprint(old) == before and Path(database.get_db_path()).is_file()


@pytest.mark.parametrize("encoding", ("ascii", "cp1252"))
def test_copy_cli_json_can_report_thai_inventory_on_non_utf8_stdout(tmp_path, monkeypatch, encoding):
    from services.copy_import import stage_copy
    from test_copy_import_staging import review
    from tools import db_recovery

    old = tmp_path / "old"
    baseline.generate(old, "5.2.17")
    target = output(tmp_path)
    expected = stage_copy(review(old), target, confirmed=True)
    assert any(any(ord(c) > 127 for c in path) for path in expected["files"])
    wire = io.BytesIO()
    stream = io.TextIOWrapper(wire, encoding=encoding, errors="strict")
    with monkeypatch.context() as patch:
        patch.setattr(sys, "argv", ["db_recovery.py", "inspect-copy-stage", "--root", str(target)])
        patch.setattr(sys, "stdout", stream)
        code = db_recovery.main()
        stream.flush()
    data = wire.getvalue()
    stream.detach()
    assert code == 0 and data.isascii()
    # ImportPlan uses an immutable tuple; its documented JSON form is an array.
    assert json.loads(data) == json.loads(json.dumps(expected))
