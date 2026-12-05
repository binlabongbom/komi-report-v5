"""Historical preview via the operator CLI, on disposable copies only."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

import database
from services.history_preview import historical_preview
from services.import_preview import PreviewBlocked
from test_historical_upgrade_baselines import baseline
from test_import_preview import fingerprint

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ("5.2.4", "5.2.12", "5.2.16", "5.2.17")


@pytest.fixture
def old(request, tmp_path):
    root = tmp_path / "historical-copy"
    baseline.generate(root, getattr(request, "param", "5.2.17"))
    return root


def db(old):
    return old / "data/baseline.sqlite3"


def refresh_variant(old):
    # Explicit synthetic derivative, not a claim that an old release had this bug.
    path = old / "baseline.json"
    record = json.loads(path.read_text())
    record["snapshot"] = baseline.table_snapshot(db(old))
    record["synthetic_variant"] = "Test-only projected-data/evidence mutation; not installed history"
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")


def run(old, output, **kwargs):
    selection = dict(slot=0, serial="FIXTURE-0", start="2026-08-31", end="2026-09-01", kind="device", subject_id="")
    selection.update(kwargs)
    return historical_preview(old, "data/baseline.sqlite3", "baseline.json", output, sanitized_copy=True, **selection)


def append_wrong_ledger(old, value=9, *, kind="replacement"):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute("SELECT * FROM billing_ledger WHERE device_slot=0 ORDER BY id LIMIT 1").fetchone())
        original_id = row.pop("id")
        row.update(entry_kind=kind, replaces_ledger_id=original_id, idempotency_key="synthetic-wrong-or-reversed")
        delta = json.loads(row["delta_json"]);delta["counter.total.total"] = value;row["delta_json"] = json.dumps(delta)
        columns = list(row)
        conn.execute("INSERT INTO billing_ledger("+",".join(columns)+") VALUES("+",".join("?" for _ in columns)+")", tuple(row[c] for c in columns))


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
@pytest.mark.parametrize("kind", ["device", "track", "public"])
def test_operator_cli_three_sources_exact_scope_and_repeat_are_readonly(old, tmp_path, kind):
    active = database.get_db_path()
    before_active = Path(active).read_bytes()
    before = fingerprint(old)
    reports = []
    for iteration in range(2):
        output = tmp_path / f"history-{iteration}"
        args = [sys.executable, str(ROOT / "source/tools/db_recovery.py"), "history-preview", "--source-root", str(old),
            "--database", "data/baseline.sqlite3", "--provenance", "baseline.json", "--output", str(output),
            "--sanitized-copy", "--slot", "0", "--serial", "FIXTURE-0", "--start-day", "2026-08-31", "--end-day", "2026-09-01", "--kind", kind]
        if kind != "device": args += ["--subject-id", "007"]
        result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout)
        assert report["source_unchanged"] and report["status"] == "preview_complete"
        assert not report["apply_allowed"] and not report["monetary_recalculation"]
        assert report["period_total"] is None and not report["full_selected_period_confirmed"]
        if kind == "public":
            assert all(r["status"] == "insufficient" and r["new_value"] is None for r in report["rows"])
        else:
            assert [r["new_value"] for r in report["rows"]] == [5, 3]
            assert all(r["status"] == "matched" and r["status_label"] == "ตรงแล้ว" for r in report["rows"])
            assert all(r["old_source"] and r["evidence"] for r in report["rows"])
            assert all(len(e["row_sha256"]) == 64 for r in report["rows"] for e in r["evidence"])
        assert set(p.name for p in output.iterdir()) == {"preview.json", "preview.html", "history.json", "history.html"}
        assert "ตรวจและอ่านยอดย้อนหลัง" in (output / "history.html").read_text(encoding="utf8")
        reports.append(report)
    assert reports[0] == reports[1]
    assert fingerprint(old) == before and database.get_db_path() == active and Path(active).read_bytes() == before_active


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
def test_wrong_old_report_is_recomputable_from_unchanged_original_endpoints(old, tmp_path):
    append_wrong_ledger(old, 9)
    refresh_variant(old)
    before = fingerprint(old)
    report = run(old, tmp_path / "preview")
    row = report["rows"][0]
    assert (row["old_value"], row["new_value"], row["status_label"]) == (9, 5, "คำนวณใหม่ได้")
    assert row["old_source"]["latest_kind"] == "replacement"
    assert row["opening"] == 1000 and row["closing"] == 1005
    assert fingerprint(old) == before


def test_mutable_daily_or_raw_delta_does_not_replace_canonical_ledger_or_original_points(old, tmp_path):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute("UPDATE daily_meter_records SET delta_json=? WHERE device_slot=0", (json.dumps({"counter.total.total": 999}),))
        conn.execute("UPDATE daily_raw_counter_records SET delta_value=999 WHERE device_slot=0")
    refresh_variant(old)
    report = run(old, tmp_path / "preview")
    assert [r["old_value"] for r in report["rows"]] == [5, 3]
    assert [r["new_value"] for r in report["rows"]] == [5, 3]
    assert all(r["status"] == "matched" for r in report["rows"])


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
@pytest.mark.parametrize("kind", ["device", "track"])
def test_only_retained_opening_and_closing_pair_is_explicitly_interval_scoped(old, tmp_path, kind):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute("DELETE FROM daily_raw_counter_records")
    refresh_variant(old)
    report = run(old, tmp_path / "preview", kind=kind, subject_id="007" if kind == "track" else "")
    assert [r["new_value"] for r in report["rows"]] == [5, 3]
    assert all(not r["full_calendar_day_proven"] and r["scope"] == "retained_observed_interval_only" for r in report["rows"])
    assert all(any(e["origin"] == "retained_endpoint_pair" for e in r["evidence"]) for r in report["rows"])


def test_absent_historical_evidence_never_uses_current_meter(old, tmp_path):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute("DELETE FROM daily_raw_counter_records")
        conn.execute("DELETE FROM daily_meter_records")
        conn.execute("UPDATE devices SET last_total=999999 WHERE slot=0")
    refresh_variant(old)
    report = run(old, tmp_path / "preview")
    assert all(r["status_label"] == "ข้อมูลไม่พอ" and r["new_value"] is None for r in report["rows"])


@pytest.mark.parametrize("damage", ["missing_open", "reset", "lower", "first_sample", "naive_time", "outside_period", "identity_missing", "epoch", "unsafe_projection", "malformed_review"])
def test_missing_or_unsafe_counter_scope_is_not_confirmed(old, tmp_path, damage):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        if damage == "missing_open": conn.execute("UPDATE daily_raw_counter_records SET opening_value='' WHERE device_slot=0")
        elif damage == "reset": conn.execute("UPDATE daily_raw_counter_records SET reset_count=1 WHERE device_slot=0")
        elif damage == "lower": conn.execute("UPDATE daily_raw_counter_records SET closing_value=1 WHERE device_slot=0")
        elif damage == "first_sample": conn.execute("UPDATE daily_raw_counter_records SET sample_count=1 WHERE device_slot=0")
        elif damage == "naive_time": conn.execute("UPDATE daily_raw_counter_records SET first_success='2026-08-31T08:00:00' WHERE device_slot=0")
        elif damage == "outside_period": conn.execute("UPDATE daily_raw_counter_records SET first_success='2026-08-30T08:00:00+07:00' WHERE device_slot=0")
        elif damage == "malformed_review": conn.execute("UPDATE daily_raw_counter_records SET counter_review_json='unreadable' WHERE device_slot=0")
        else:
            for ident, value in conn.execute("SELECT id,source_json FROM daily_meter_records WHERE device_slot=0").fetchall():
                source=json.loads(value)
                if damage == "identity_missing": source.pop("device_identity")
                elif damage == "epoch": source["slot_epoch"] = "epoch-one" if ident == 1 else "epoch-two"
                else: source["unsafe_reconciliation_seen"] = True
                conn.execute("UPDATE daily_meter_records SET source_json=? WHERE id=?", (json.dumps(source), ident))
    refresh_variant(old)
    report = run(old, tmp_path / "preview")
    assert all(r["status"] == "insufficient" and r["new_value"] is None for r in report["rows"]), report


@pytest.mark.parametrize("endpoints_only", [False, True])
def test_prior_day_anchor_cannot_be_claimed_as_selected_day_opening(endpoints_only, old, tmp_path):
    if endpoints_only:
        with closing(sqlite3.connect(db(old))) as conn, conn: conn.execute("DELETE FROM daily_raw_counter_records")
        refresh_variant(old)
    report = run(old, tmp_path / "preview", start="2026-09-01", end="2026-09-01")
    assert report["rows"][0]["new_value"] is None
    assert "observed_interval_not_proven_within_selection" in report["rows"][0]["reasons"]


def add_subject(old, kind, amount, *, subject_id="007", name=""):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.row_factory=sqlite3.Row
        for table in ("daily_raw_counter_records", "daily_subject_records"):
            row=dict(conn.execute(f"SELECT * FROM {table} WHERE device_slot=0 AND record_date='2026-08-31' AND subject_type='track' AND subject_id='007' LIMIT 1").fetchone());row.pop("id")
            row.update(subject_type=kind, subject_id=subject_id, subject_name=name)
            if table == "daily_raw_counter_records":
                row.update(canonical_field=f"counter.{kind}.total.total", source_path=f"fixture.{kind}", opening_value=5000, closing_value=5000+amount, delta_value=amount)
            else:
                row.update(opening_total=5000, closing_total=5000+amount, delta_total=amount)
                source=json.loads(row["source_json"]);source["canonical_field"]=f"counter.{kind}.total.total";row["source_json"]=json.dumps(source)
            columns=list(row)
            conn.execute(f"INSERT INTO {table}("+",".join(columns)+") VALUES("+",".join("?" for _ in columns)+")", tuple(row[k] for k in columns))


def test_user_track_public_and_padded_ids_are_independent_even_with_same_label(old, tmp_path):
    add_subject(old,"user",1,name="same recorded name")
    add_subject(old,"public",2,name="same recorded name")
    add_subject(old,"account",4,name="same recorded name")
    add_subject(old,"track",9,subject_id="7",name="same recorded name")
    refresh_variant(old)
    for i,(kind,ident,expected) in enumerate((("user","007",1),("public","007",2),("account","007",4),("track","007",5),("track","7",9))):
        report=run(old,tmp_path/f"preview-{i}",kind=kind,subject_id=ident,end="2026-08-31")
        assert report["rows"][0]["new_value"] == expected
        assert report["rows"][0]["subject_id"] == ident


def test_missing_name_is_unavailable_and_same_id_on_another_printer_is_not_used(old, tmp_path):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute("UPDATE daily_raw_counter_records SET subject_name='' WHERE device_slot=0 AND subject_type='track'")
        conn.execute("UPDATE daily_subject_records SET subject_name='' WHERE device_slot=0 AND subject_type='track'")
    refresh_variant(old)
    a=run(old,tmp_path/'a',kind='track',subject_id='007',end='2026-08-31')
    b=run(old,tmp_path/'b',slot=1,serial='FIXTURE-1',kind='track',subject_id='007',end='2026-08-31')
    assert a['rows'][0]['new_value']==5 and a['rows'][0]['name'] is None
    assert b['rows'][0]['new_value']==7


@pytest.mark.parametrize("conflict", [False, True])
def test_replayed_aliases_never_double_count_and_conflicts_hold(old, tmp_path, conflict):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.row_factory=sqlite3.Row
        row=dict(conn.execute("SELECT * FROM daily_raw_counter_records WHERE device_slot=0 AND record_date='2026-08-31' AND canonical_field='counter.total.total'").fetchone());row.pop('id');row['source_path']='fixture.alias'
        if conflict: row['closing_value']+=1
        columns=list(row);conn.execute("INSERT INTO daily_raw_counter_records("+','.join(columns)+") VALUES("+','.join('?' for _ in columns)+")",tuple(row[k] for k in columns))
    refresh_variant(old)
    report=run(old,tmp_path/'preview',end='2026-08-31')
    assert report['rows'][0]['new_value'] == (None if conflict else 5)


def test_intentional_reversal_is_not_recommended_for_automatic_restoration(old,tmp_path):
    append_wrong_ledger(old,kind='reversal');refresh_variant(old)
    report=run(old,tmp_path/'preview',end='2026-08-31')
    assert report['rows'][0]['status']=='insufficient' and report['rows'][0]['new_value'] is None


def test_app_database_context_snapshot_and_runtime_are_preserved(old,tmp_path,monkeypatch):
    before=fingerprint(old);active=database.get_db_path();active_hash=hashlib.sha256(Path(active).read_bytes()).hexdigest()
    from services.background_polling import BackgroundPollingCoordinator
    def forbidden(*a,**k):pytest.fail('historical preview attempted activation or Collector startup')
    with monkeypatch.context() as patch:
        patch.setattr(database,'init_db',forbidden);patch.setattr(database,'set_db_path',forbidden)
        patch.setattr(BackgroundPollingCoordinator,'__init__',forbidden)
        report=run(old,tmp_path/'preview')
    assert report['status']=='preview_complete' and fingerprint(old)==before
    assert database.get_db_path()==active and hashlib.sha256(Path(active).read_bytes()).hexdigest()==active_hash


@pytest.mark.parametrize('layout',['checkout','source-only-payload'])
def test_direct_operator_layout_without_pythonpath(old,tmp_path,layout):
    script=ROOT/'source/tools/db_recovery.py'
    if layout=='source-only-payload':
        from tools.build_windows_rc import copy_runtime_sources
        staged=tmp_path/'payload/source';copy_runtime_sources(staged);script=staged/'tools/db_recovery.py'
    env={k:v for k,v in os.environ.items() if k!='PYTHONPATH' and not k.startswith('KOMI_')}
    result=subprocess.run([sys.executable,str(script),'history-preview','--source-root',str(old),'--database','data/baseline.sqlite3','--provenance','baseline.json','--output',str(tmp_path/'preview'),'--sanitized-copy','--slot','0','--serial','FIXTURE-0','--start-day','2026-08-31','--end-day','2026-08-31'],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr
    assert json.loads(result.stdout)['rows'][0]['new_value']==5


@pytest.mark.parametrize('selection',[{'start':'not-a-date'},{'end':'2026-08-01'},{'kind':'all'}, {'slot':True},{'kind':'track'}, {'kind':'device','subject_id':'007'},{'epoch':''}])
def test_invalid_selection_cannot_start_preview(old,tmp_path,selection):
    with pytest.raises(PreviewBlocked,match='invalid_historical_selection'):
        run(old,tmp_path/'preview',**selection)
    assert not (tmp_path/'preview').exists()


@pytest.mark.parametrize('missing', [False, True])
def test_zero_is_a_value_and_missing_is_not_zero(old, tmp_path, missing):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute("UPDATE daily_raw_counter_records SET closing_value=opening_value WHERE device_slot=0")
        if missing:
            conn.execute("UPDATE daily_raw_counter_records SET opening_value='' WHERE device_slot=0")
    refresh_variant(old)
    row = run(old, tmp_path/'preview', end='2026-08-31')['rows'][0]
    assert row['new_value'] == (None if missing else 0)
    assert row['status'] == ('insufficient' if missing else 'recomputable')


def test_explicit_epoch_has_no_implicit_legacy_fallback(old, tmp_path):
    report = run(old, tmp_path/'preview', epoch='synthetic-reviewed-epoch-not-yet-supported')
    assert all(r['new_value'] is None and 'epoch_bound_original_events_required' in r['reasons'] for r in report['rows'])


def test_preparation_template_cannot_become_provenance_by_version_and_schema(old, tmp_path):
    template = json.loads((ROOT/'docs/v5.3/templates/installed-524-evidence-request.json').read_text())
    template.update(version='5.2.17', schema=35)
    (old/'baseline.json').write_text(json.dumps(template))
    report = run(old, tmp_path/'preview')
    assert report['status'] == 'blocked' and report['rows'] == []
    assert 'source_version_provenance_unverified' in report['issues']


def test_snapshot_reader_cannot_write_or_activate(old, tmp_path, monkeypatch):
    from services import history_preview
    original = history_preview.compare_snapshot
    def inspect(conn, path, **selection):
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            conn.execute('UPDATE devices SET last_total=1')
        return original(conn, path, **selection)
    monkeypatch.setattr(history_preview, 'compare_snapshot', inspect)
    assert run(old, tmp_path/'preview')['rows'][0]['new_value'] == 5


def test_modified_scratch_snapshot_discards_computed_candidates(old, tmp_path, monkeypatch):
    from services import history_preview
    original = history_preview.compare_snapshot
    def inspect(conn, path, **selection):
        result = original(conn, path, **selection)
        with path.open('ab') as stream:
            stream.write(b'synthetic tamper')
        return result
    before = fingerprint(old)
    monkeypatch.setattr(history_preview, 'compare_snapshot', inspect)
    report = run(old, tmp_path/'preview')
    assert report['status'] == 'blocked' and report['rows'] == []
    assert 'inspection_changed_snapshot' in report['issues']
    assert fingerprint(old) == before


def test_different_serial_in_same_slot_never_merges_original_counter_pairs(old, tmp_path):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute("SELECT * FROM daily_raw_counter_records WHERE device_slot=0 AND record_date='2026-08-31' AND canonical_field='counter.total.total'").fetchone())
        row.pop('id')
        row.update(device_serial_snapshot='FIXTURE-PAST', source_path='fixture.other-printer', opening_value=2000, closing_value=2007)
        columns = list(row)
        conn.execute('INSERT INTO daily_raw_counter_records('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+')', tuple(row[k] for k in columns))
    refresh_variant(old)
    a = run(old, tmp_path/'a', end='2026-08-31')['rows'][0]
    b = run(old, tmp_path/'b', end='2026-08-31', serial='FIXTURE-PAST')['rows'][0]
    assert (a['new_value'], b['new_value']) == (5, 7)
    assert a['old_value'] == 5 and b['old_value'] is None
