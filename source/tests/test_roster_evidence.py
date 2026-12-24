"""การเปลี่ยนทะเบียนประจำวัน ใช้สองฐานจำลองและหลักฐาน Web ที่ส่งซ้ำย้อนลำดับ"""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, time, timedelta

import pytest
from openpyxl import load_workbook

import database
import test_group_calendar_peers as peers

DAY = peers.FEB + timedelta(days=2)


def _subject(template, kind, sid, name, value):
    """ยอดรวมและทุกหน้าที่พิมพ์ในกรณีทดสอบนี้เป็นสี A4"""
    root = "AuthCounter" if kind == "user" else "TrackCounter"
    values = {"total.total": value}
    for job in ("print", "copy"):
        for part in ("total", "full_color", "full_color_large", "bw", "bw_large"):
            values[f"{job}.{part}"] = value if job == "print" and part in {"total", "full_color"} else 0
    return [replace(template, canonical_field=f"counter.{kind}.{field}", subject_type=kind, subject_id=sid,
                    subject_name=name, count=amount, category=kind.title(),
                    source_path=f"MFP.{root}List.{root}[{sid}].{field}") for field, amount in values.items()]


def _first_print(tmp_path, monkeypatch, kind, *, fault="", tail=()):
    original = peers._reading
    minutes = (480, 485, 500, 515, 530, 545)
    start = datetime.combine(DAY, time.min, peers.THAI)

    def reading(at, *, total, account, name):
        index = minutes.index(int((at - start).total_seconds() // 60))
        base = original(at, total=total, account=0)
        counters = list(base.counters[:-1])
        first_value = 96 if fault == "partial" else 100
        counters.extend(_subject(base.counters[-1], kind, "1", "Old", first_value))
        if index >= 2 or fault == "preexisting":
            label = "" if fault == "no-name" else "Added"
            counters.extend(_subject(base.counters[-1], kind, "2", label, max(3, total - 100)))
        return replace(base, counters=tuple(counters),
                       warnings=("Incomplete subject roster",) if fault == "warning" else ())

    monkeypatch.setattr(peers, "_reading", reading)
    steps = (0, 0, 3, *tail)
    return peers._pair(tmp_path, day=DAY, group=peers.THAI, minutes=minutes[:len(steps)],
                       readers="AABABA"[:len(steps)], steps=steps)


@pytest.mark.parametrize("kind", ["account", "user"])
@pytest.mark.parametrize("tail", [(), (3, 4, 4)])
def test_new_id_prints_before_next_poll_complete_previous_totals(tmp_path, monkeypatch, kind, tail):
    # ก่อนเพิ่ม ทุกหน้าตลอดอายุเครื่องอยู่ใน ID เดิมครบ 100 หน้า
    # หลังเพิ่ม ID เดิมยัง 100 เครื่องเป็น 103 ตัวใหม่ 3 จึงไม่มีหน้าก่อนเพิ่มที่ต้องหัก
    expected = tail[-1] if tail else 3
    for path in _first_print(tmp_path, monkeypatch, kind, tail=tail):
        database.set_db_path(path)
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == expected
        new, = (u for u in users if u["subject_id"] == "2")
        assert new["latest_total"] == expected
        assert (new["usage"], new["usage_available"], new["needs_review"]) == (expected, True, False)
        assert sum(u["usage"] for u in users) == expected
        model, = (row for row in peers._desktop_users(DAY) if row["name"] == "Added")
        assert (model["usage"], model["review"]) == (expected, False)
        book = tmp_path / f"first-{path.stem}.xlsx"
        peers._export(book, DAY, DAY)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            rows = list(wb.worksheets[1].iter_rows(min_row=5, values_only=True))
            assert [r[-2:] for r in rows if r[0] == "Added"] == [(expected, "พร้อมใช้")]
            assert sum(r[-3] for r in wb.worksheets[0].iter_rows(min_row=5, values_only=True)) == expected


@pytest.mark.parametrize("fault", ["partial", "no-name", "warning", "preexisting"])
def test_existing_or_incomplete_roster_never_invents_first_three(tmp_path, monkeypatch, fault):
    for path in _first_print(tmp_path, monkeypatch, "user", fault=fault):
        database.set_db_path(path)
        summary, users = peers._http(DAY)
        new, = (u for u in users if u["subject_id"] == "2")
        assert summary["totals"]["usage"] == 3
        assert new["latest_total"] == 3 and new["usage"] == 0
        if fault != "preexisting":
            assert not new["usage_available"] and new["needs_review"]


@pytest.mark.parametrize("missing", ["auth_state", "warnings"])
def test_older_history_retains_meter_but_cannot_prove_new_opening(tmp_path, monkeypatch, missing):
    import hashlib
    import json
    import sqlite3

    from services.roaming_report import _history
    from services.web_observations import _json

    source, _ = _first_print(tmp_path, monkeypatch, "user")
    # ปรับเฉพาะเหตุการณ์จำลองในหน่วยความจำ ไม่แตะไฟล์ของฝั่งส่งหรือรับ
    with closing(sqlite3.connect(":memory:")) as db:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
            src.backup(db)
        epoch = json.loads(db.execute("SELECT document_json FROM slot_meter_epochs").fetchone()[0])
        assert ("user", "2") in _history(db, epoch).new_starts
        event = json.loads(db.execute(
            "SELECT document_json FROM web_observations ORDER BY julianday(observed_at) DESC LIMIT 1"
        ).fetchone()[0])
        old = event["id"]
        assert old != epoch["document"]["baseline_event"]["id"]
        payload = event["payload"]
        del payload["reading"][missing]
        event["id"] = hashlib.sha256(_json(payload).encode()).hexdigest()
        db.execute("UPDATE slot_meter_assignments SET event_id=? WHERE event_id=?", (event["id"], old))
        db.execute("UPDATE web_observations SET event_id=?, document_json=? WHERE event_id=?",
                   (event["id"], _json(event), old))
        proof = _history(db, epoch)
        assert not proof.new_starts
        assert max(proof.points["counter.total.total", "", ""].values()) == 103
