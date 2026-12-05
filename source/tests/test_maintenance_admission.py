import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from services.maintenance_admission import MaintenancePending, require_writer_admission


def test_prepared_is_the_only_live_transaction_that_admits_a_writer(tmp_path):
    db = tmp_path / "test.sqlite"
    require_writer_admission(db)
    ready = tmp_path / "test.sqlite.updates-v53/prepared"
    ready.mkdir(parents=True)
    markers = [None, b"{", b"{}", b'{"status":"prepared"}', b" " * 16385]
    markers.extend(json.dumps({"status": status}).encode() for status in
                   ("arming", "applying", "recovery_required", "applied", "aborted", "rolled_back", "future"))
    journal = ready / "state.json"
    for raw in markers:
        if raw is not None:
            journal.write_bytes(raw)
        with pytest.raises(MaintenancePending):
            require_writer_admission(db)
    journal.write_text(json.dumps({"status": "prepared", "approval_sha256": "a"*64,
                                   "preview_backup_sha256": "b"*64}), encoding="utf-8")
    require_writer_admission(db)
    ready.rename(ready.with_name("archived-test"))
    require_writer_admission(db)
    assert not db.exists()


def test_fresh_agent_process_refuses_interrupted_database_before_init(tmp_path):
    db = tmp_path / "collector.sqlite"
    ready = tmp_path / "collector.sqlite.updates-v53/prepared"
    ready.mkdir(parents=True)
    (ready / "state.json").write_text('{"status":"applying"}', encoding="utf-8")
    env = dict(os.environ, KOMI_V53_DB_PATH=str(db), KOMI_V53_APP_HOME=str(tmp_path), KOMI_DISCOVERY_DISABLED="1",
               QT_QPA_PLATFORM="offscreen")
    source = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-m", "services.background_agent"], cwd=source,
                            env=env, capture_output=True, timeout=30)
    assert result.returncode == 3
    assert not db.exists()
    assert (ready / "state.json").is_file()
