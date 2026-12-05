"""Exact 5.2.16 stays distinct from 5.2.17 despite identical schema numbers."""
import json
from pathlib import Path

import pytest

import database
from test_historical_upgrade_baselines import baseline
from test_import_preview import cli, fingerprint

SOURCE = "4b13023d6dda3ec82386b5a3dd26b45b33f7944e"


@pytest.mark.parametrize("damage", ["version", "source_ref", "version_module"])
def test_5216_same_schema_cannot_borrow_5217_source_provenance(tmp_path, damage):
    old = tmp_path / "old-5216"
    record = baseline.generate(old, "5.2.16")
    other = baseline.selection("5.2.17")
    assert record["source_ref"] == SOURCE
    assert record["schema"] == other["expected_schema"] == 35
    assert record["loaded_module_blobs"]["komi_version"] != other["fixture_module_blobs"]["komi_version"]
    if damage == "version":
        record["version"] = "5.2.17"
    elif damage == "source_ref":
        record["source_ref"] = other["source_ref"]
    else:
        record["loaded_module_blobs"]["komi_version"] = other["fixture_module_blobs"]["komi_version"]
    (old / "baseline.json").write_text(json.dumps(record), encoding="utf8")
    source_before, active = fingerprint(old), Path(database.get_db_path())
    active_before = active.read_bytes()
    process, report = cli(old, tmp_path / "preview")
    assert process.returncode == 2 and report["status"] == "blocked"
    assert report["usage_totals"] is None and not report["import_allowed"]
    assert not report["database_activated"] and report["source_unchanged"]
    assert fingerprint(old) == source_before
    assert database.get_db_path() == active and active.read_bytes() == active_before
