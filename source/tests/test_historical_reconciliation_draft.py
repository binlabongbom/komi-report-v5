"""Independent expected draft deltas over existing historical preview fixtures."""

from contextlib import closing
from datetime import date
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

import pytest
from openpyxl import load_workbook
import database
from services import history_preview_model as model
from services import historical_reconciliation_draft as draft
from services.import_preview import PreviewBlocked
from test_history_preview import old as old
from test_history_preview import db, refresh_variant, append_wrong_ledger, add_subject, VERSIONS
from test_import_preview import fingerprint

ROOT = Path(__file__).resolve().parents[2]


def checked(old):
    return model.inspect_copy(model.CopySelection(old, "data/baseline.sqlite3", "baseline.json"), acknowledged=True)


def choose(slot=0, kind="device", subject_id="", start="2026-08-31", end="2026-09-01", serial=None):
    return dict(slot=slot, serial=serial or f"FIXTURE-{slot}", kind=kind, subject_id=subject_id, start=start, end=end)


def wrong(old, kind="device"):
    if kind == "device":
        append_wrong_ledger(old, 9)
    else:
        with closing(sqlite3.connect(db(old))) as conn, conn:
            conn.execute(
                "UPDATE daily_subject_records SET delta_total=9 WHERE device_slot=0 AND subject_type='track' AND record_date='2026-08-31'"
            )
    refresh_variant(old)


def cli(old, *args):
    p = subprocess.run(
        [
            sys.executable,
            "-I",
            str(ROOT / "tools/acceptance/historical_reconciliation.py"),
            *map(str, args),
            "--source-root",
            str(old),
            "--database",
            "data/baseline.sqlite3",
            "--provenance",
            "baseline.json",
            "--sanitized-copy",
        ],
        cwd=old,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=90,
    )
    assert not p.stderr, p.stderr
    return p.returncode, json.loads(p.stdout)


@pytest.mark.parametrize("old", VERSIONS, indirect=True)
@pytest.mark.parametrize("kind", ["device", "track"])
def test_operator_json_xlsx_and_native_model_agree_and_repeated_exports_are_identical(old, tmp_path, kind):
    wrong(old, kind)
    selections = [choose(kind=kind, subject_id="007" if kind == "track" else "")]
    selection_file = tmp_path / "selection.json"
    selection_file.write_text(json.dumps(selections))
    before = fingerprint(old)
    active = Path(database.get_db_path())
    active_bytes = active.read_bytes()
    out = tmp_path.with_name(tmp_path.name + "-draft")
    code, summary = cli(old, "export", "--selection-file", selection_file, "--output", out)
    assert code == 0 and summary["changes"] == 1 and summary["matched"] == 1 and summary["excluded"] == 0, summary
    doc = json.loads((out / "draft.json").read_text())
    assert [(r["old_value"], r["new_value"], r["delta"], r["category"]) for r in doc["items"]] == [
        (9, 5, -4, "changes"),
        (3, 3, 0, "matched"),
    ]
    assert (
        doc["groups"][0]["candidate_old_total"],
        doc["groups"][0]["candidate_new_total"],
        doc["groups"][0]["candidate_delta_total"],
    ) == (9, 5, -4)
    assert doc["grand_total"] is None and doc["full_period_total"] is None
    c = checked(old)
    s = next(s for s in c.scopes if s.slot == 0 and s.kind == kind)
    view = model.open_preview(c, s, date(2026, 8, 31), date(2026, 9, 1))
    assert [(r.old_value, r.new_value) for r in view.rows] == [(r["old_value"], r["new_value"]) for r in doc["items"]]
    with closing(load_workbook(out / "draft.xlsx", data_only=False)) as book:
        r = list(book["Changes"].iter_rows(min_row=5, values_only=True))
        assert len(r) == 1
        assert r[0][7:10] == (9, 5, -4)
        if kind == "track":
            assert book["Changes"].cell(5, 5).value == "007" and book["Changes"].cell(5, 5).data_type == "s"
        assert list(book["Matched"].iter_rows(min_row=5, values_only=True))[0][7:10] == (3, 3, 0)
        assert not book._external_links
    code, result = cli(old, "check", "--output", out)
    assert code == 0 and result["status"] == "current_for_review_only"
    before_out = fingerprint(out)
    code, _ = cli(old, "export", "--selection-file", selection_file, "--output", out)
    assert code == 2 and fingerprint(out) == before_out
    out2 = out.with_name(out.name + "-again")
    code, _ = cli(old, "export", "--selection-file", selection_file, "--output", out2)
    assert code == 0
    assert {k: v[0] for k, v in fingerprint(out2).items()} == {k: v[0] for k, v in before_out.items()}
    assert fingerprint(old) == before and active.read_bytes() == active_bytes and database.get_db_path() == active
    assert not any(
        doc[k] for k in ("apply_allowed", "approval_evidence", "installed_origin_verified", "monetary_recalculation")
    )


def test_ids_types_slots_and_serials_do_not_share_subtotals_and_public_is_excluded(old):
    add_subject(old, "user", 1, name="same name")
    add_subject(old, "account", 4, name="same name")
    add_subject(old, "public", 2, name="same name")
    add_subject(old, "track", 9, subject_id="7", name="same name")
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute("UPDATE daily_subject_records SET delta_total=99")
    refresh_variant(old)
    selected = [
        choose(kind=k, subject_id=i, end="2026-08-31")
        for k, i in [("user", "007"), ("account", "007"), ("public", "007"), ("track", "007"), ("track", "7")]
    ]
    selected.append(choose(slot=1, kind="track", subject_id="007", end="2026-08-31"))
    doc = draft.build(checked(old), selected)
    rows = {(r["serial"], r["subject_type"], r["subject_id"]): r for r in doc["items"]}
    assert {(k, r["new_value"]) for k, r in rows.items()} == {
        (("FIXTURE-0", "user", "007"), 1),
        (("FIXTURE-0", "account", "007"), 4),
        (("FIXTURE-0", "public", "007"), 2),
        (("FIXTURE-0", "track", "007"), 5),
        (("FIXTURE-0", "track", "7"), 9),
        (("FIXTURE-1", "track", "007"), 7),
    }
    assert rows["FIXTURE-0", "public", "007"]["category"] == "excluded"
    assert rows["FIXTURE-0", "public", "007"]["delta"] is None
    assert "public_requires_separate_review" in rows["FIXTURE-0", "public", "007"]["reasons"]
    assert len(doc["groups"]) == 6 and doc["grand_total"] is None
    assert doc == draft.build(checked(old), list(reversed(selected)) + selected)


@pytest.mark.parametrize(
    "damage", ["missing", "reset", "lower", "ambiguous", "epoch", "old_missing", "initial", "single_day"]
)
def test_unsafe_or_unconfirmed_rows_cannot_enter_changes(old, damage):
    if damage == "old_missing":
        append_wrong_ledger(old, None)
    with closing(sqlite3.connect(db(old))) as conn, conn:
        if damage == "missing":
            conn.execute("UPDATE daily_raw_counter_records SET opening_value='' WHERE device_slot=0")
        elif damage == "reset":
            conn.execute("UPDATE daily_raw_counter_records SET reset_count=1 WHERE device_slot=0")
        elif damage == "lower":
            conn.execute("UPDATE daily_raw_counter_records SET closing_value=1 WHERE device_slot=0")
        elif damage == "initial":
            conn.execute("UPDATE daily_raw_counter_records SET sample_count=1 WHERE device_slot=0")
        elif damage == "old_missing":
            pass  # Preserve the append-only ledger; replacement has an unavailable old total.
        elif damage == "epoch":
            for ident, raw in conn.execute(
                "SELECT id,source_json FROM daily_meter_records WHERE device_slot=0"
            ).fetchall():
                source = json.loads(raw)
                source["slot_epoch"] = "unresolved-epoch"
                conn.execute("UPDATE daily_meter_records SET source_json=? WHERE id=?", (json.dumps(source), ident))
        elif damage == "ambiguous":
            conn.row_factory = sqlite3.Row
            r = dict(
                conn.execute(
                    "SELECT * FROM daily_raw_counter_records WHERE device_slot=0 AND canonical_field='counter.total.total' ORDER BY id LIMIT 1"
                ).fetchone()
            )
            r.pop("id")
            r["source_path"] = "fixture.conflict"
            r["closing_value"] = 1009
            keys = list(r)
            conn.execute(
                "INSERT INTO daily_raw_counter_records("
                + ",".join(keys)
                + ") VALUES("
                + ",".join("?" for _ in keys)
                + ")",
                tuple(r[k] for k in keys),
            )
    refresh_variant(old)
    selection = choose(
        start="2026-09-01" if damage == "single_day" else "2026-08-31",
        end="2026-08-31" if damage == "old_missing" else "2026-09-01",
    )
    doc = draft.build(checked(old), [selection])
    rows = doc["items"]
    assert all(r["category"] == "excluded" and r["delta"] is None for r in rows), doc
    assert all(r["reasons"] for r in rows) and all(g["candidate_new_total"] == 0 for g in doc["groups"])


def test_verified_zero_remains_zero_and_is_not_dropped(old):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute("UPDATE daily_raw_counter_records SET closing_value=opening_value WHERE device_slot=0")
    refresh_variant(old)
    doc = draft.build(checked(old), [choose(end="2026-08-31")])
    assert [(r["old_value"], r["new_value"], r["delta"], r["category"]) for r in doc["items"]] == [
        (5, 0, -5, "changes")
    ]


@pytest.mark.parametrize(
    "damage", ["source", "provenance", "draft_value", "promotion", "xlsx", "extra_file", "checksum", "selection"]
)
def test_recheck_rebuilds_current_preview_and_rejects_tampering_without_writing(old, tmp_path, damage):
    wrong(old)
    c = checked(old)
    out = tmp_path.with_name(tmp_path.name + "-draft")
    draft.export(c, [choose()], out)
    p = out / "draft.json"
    doc = json.loads(p.read_text())
    if damage == "source":
        with closing(sqlite3.connect(db(old))) as conn, conn:
            conn.execute("UPDATE daily_raw_counter_records SET closing_value=closing_value+1 WHERE device_slot=0")
        refresh_variant(old)
    elif damage == "provenance":
        f = old / "baseline.json"
        f.write_text(f.read_text() + " ")
    elif damage == "draft_value":
        doc["items"][0]["new_value"] = 999
        p.write_text(json.dumps(doc))
    elif damage == "promotion":
        doc["apply_allowed"] = True
        p.write_text(json.dumps(doc))
    elif damage == "selection":
        doc["selections"][0]["serial"] = "different"
        p.write_text(json.dumps(doc))
    elif damage == "xlsx":
        (out / "draft.xlsx").write_bytes(b"not parsed as workbook")
    elif damage == "extra_file":
        (out / "arbitrary-path.json").write_text("{}")
    else:
        (out / "SHA256SUMS").write_text("untrusted instructions")
    before = fingerprint(old)
    saved = fingerprint(out)
    code, result = cli(old, "check", "--output", out)
    assert code == 2 and result["status"] == "blocked" and not result["apply_allowed"]
    assert fingerprint(old) == before and fingerprint(out) == saved


@pytest.mark.parametrize(
    "damage", ["overlap", "outside", "id_number", "day_format", "unknown_field", "wrong_slot", "wrong_serial"]
)
def test_canonical_selection_is_explicit_and_cannot_join_or_guess(old, damage):
    chosen = [choose()]
    if damage == "overlap":
        chosen.append(choose(start="2026-09-01"))
    elif damage == "outside":
        chosen[0]["start"] = "2026-08-30"
    elif damage == "id_number":
        chosen[0].update(kind="track", subject_id=7)
    elif damage == "day_format":
        chosen[0]["start"] = "20260831"
    elif damage == "unknown_field":
        chosen[0]["path"] = "not interpreted"
    elif damage == "wrong_slot":
        chosen[0]["slot"] = True
    else:
        chosen[0]["serial"] = "FIXTURE-PAST"
    with pytest.raises((ValueError, TypeError)):
        draft.build(checked(old), chosen)


def test_stale_checked_copy_and_source_mutation_during_export_cannot_publish(old, tmp_path, monkeypatch):
    c = checked(old)
    out = tmp_path.with_name(tmp_path.name + "-draft")
    actual = draft.workbook_bytes

    def changed(document):
        value = actual(document)
        p = old / "baseline.json"
        p.write_text(p.read_text() + " ")
        return value

    monkeypatch.setattr(draft, "workbook_bytes", changed)
    with pytest.raises(PreviewBlocked):
        draft.export(c, [choose()], out)
    assert not out.exists() and not list(out.parent.glob(".komi-review-draft-*"))


def test_excel_strings_are_inert_and_evidence_is_not_truncated(old):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute(
            "UPDATE daily_raw_counter_records SET subject_name='=HYPERLINK(\"https://invalid.example\",\"name\")' WHERE subject_type='track'"
        )
        conn.execute(
            "UPDATE daily_subject_records SET subject_name='=HYPERLINK(\"https://invalid.example\",\"name\")' WHERE subject_type='track'"
        )
        conn.execute("UPDATE daily_subject_records SET delta_total=9 WHERE device_slot=0")
    refresh_variant(old)
    doc = draft.build(checked(old), [choose(kind="track", subject_id="007")])
    raw = draft.workbook_bytes(doc)
    assert raw == draft.workbook_bytes(doc)
    with zipfile.ZipFile(BytesIO(raw)) as z:
        assert all(x.date_time == (2000, 1, 1, 0, 0, 0) for x in z.infolist())
    with closing(load_workbook(BytesIO(raw), data_only=False)) as book:
        assert book["Changes"].cell(5, 7).value.startswith("=HYPERLINK") and book["Changes"].cell(5, 7).data_type == "s"
        assert all(c.data_type != "f" and not c.hyperlink for ws in book for row in ws for c in row)
        parts = {}
        for key, index, text in book["Evidence"].iter_rows(min_row=5, values_only=True):
            parts.setdefault(key, []).append(text)
        for row in doc["items"]:
            assert json.loads("".join(parts[row["key"]])) == row["evidence"]


def test_builder_never_initializes_or_switches_active_database(old, monkeypatch):
    c = checked(old)
    before = fingerprint(old)

    def forbidden(*a, **k):
        pytest.fail("Draft invoked runtime/write path")

    with monkeypatch.context() as m:
        m.setattr(database, "init_db", forbidden)
        m.setattr(database, "set_db_path", forbidden)
        result = draft.build(c, [choose()])
    assert fingerprint(old) == before and not result["apply_allowed"]


def test_unrepresentable_recorded_text_blocks_export_without_echo_or_partial_package(old, tmp_path):
    with closing(sqlite3.connect(db(old))) as conn, conn:
        conn.execute(
            "UPDATE daily_raw_counter_records SET subject_name=? WHERE subject_type='track'",
            ("private\x00recorded-name",),
        )
        conn.execute(
            "UPDATE daily_subject_records SET subject_name=? WHERE subject_type='track'", ("private\x00recorded-name",)
        )
    refresh_variant(old)
    before = fingerprint(old)
    out = tmp_path.with_name(tmp_path.name + "-draft")
    with pytest.raises(PreviewBlocked, match="draft_text_not_exportable"):
        draft.export(checked(old), [choose(kind="track", subject_id="007")], out)
    assert not out.exists() and fingerprint(old) == before
    selection_file = tmp_path / "selection.json"
    selection_file.write_text(json.dumps([choose(kind="track", subject_id="007")]))
    code, result = cli(old, "export", "--selection-file", selection_file, "--output", out)
    assert code == 2 and result["issues"] == ["draft_text_not_exportable"]
    assert "private" not in json.dumps(result) and not out.exists()
