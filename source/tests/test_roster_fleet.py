"""หลายเครื่องหลายทะเบียน ใช้ข้อมูลจำลองคนละ serial และส่งเหตุการณ์ Web ซ้ำสองทิศ"""
import json
import sqlite3
import uuid
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta

import pytest
import test_group_calendar_peers as peers
from openpyxl import load_workbook
from test_roster_evidence import DAY, _subject

import database
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore

START = datetime.combine(DAY, time(8), peers.THAI)


def _fleet(tmp_path, schedules, *, kind="user"):
    paths = [database.get_db_path(), tmp_path / "copy.sqlite3"]
    devices = [DeviceConfig(i, f"Printer {i+1}", f"192.0.2.{i+20}", serial=f"TEST-{i+1}") for i in range(len(schedules))]
    DeviceConfigRepository().replace_all(devices)
    a, b = journals = [WebObservationStore(p) for p in paths]
    store = SlotEpochStore()
    epochs = []
    events = [[], []]

    def sample(slot, entry):
        minute, total, users = entry
        at = START + timedelta(minutes=minute)
        base = peers._reading(at, total=total)
        counters = list(base.counters[:-1])
        for sid, name, value in users:
            counters.extend(_subject(base.counters[-1], kind, str(sid), name, value))
        return at, replace(base, host=f"192.0.2.{slot+20}", counters=tuple(counters))

    for slot, entries in enumerate(schedules):
        at, reading = sample(slot, entries[0])
        anchor = a.record(slot, reading, at=at, serial=devices[slot].serial, printer_name=f"Printer {slot+1}")
        epoch = store.confirm(store.preview(slot, anchor["id"], operation="initial", actor="setup_wizard",
                                            reason="Reviewed setup"))
        epochs.append(epoch)
    origins = {"A": anchor["payload"]["origin"], "B": str(uuid.uuid4())}
    with closing(sqlite3.connect(paths[0])) as source, closing(sqlite3.connect(paths[1])) as other:
        source.backup(other)
    for i, path in enumerate(paths):
        with closing(sqlite3.connect(path)) as db, db:
            if i == 1:
                db.execute("UPDATE web_observation_state SET value=? WHERE key='origin'", (origins["B"],))
            db.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"local_installation_id": "AB"[i]}),))
            db.executemany("INSERT INTO lan_peer_members VALUES(?,?,?,'{}',0)",
                           [(key, origin, key.lower()) for key, origin in origins.items()])
    for slot, entries in enumerate(schedules):
        for index, entry in enumerate(entries):
            reader = (index // 2) % 2
            at, reading = sample(slot, entry)
            database.set_db_path(paths[reader])
            if index:
                event = journals[reader].record(slot, reading, at=at.astimezone(UTC), serial=devices[slot].serial,
                                                printer_name=f"Printer {slot+1}", epoch_id=epochs[slot])
                events[reader].append(event)
            RawCounterHistoryStore().update_reading(slot, reading, at=at)
        for i in range(2):
            batch = [event for event in events[1-i] if event["payload"]["slot"] == slot]
            if batch:
                for journal in (batch[::-1], batch):
                    journals[i].receive(journal, expected_slot=slot, expected_serial=devices[slot].serial,
                                        expected_epoch=epochs[slot])
    receipts = []
    for path in paths:
        with closing(sqlite3.connect(path)) as db:
            receipts.append(db.execute("SELECT event_id FROM web_observations ORDER BY event_id").fetchall())
    assert receipts[0] == receipts[1] and len(receipts[0]) == sum(map(len, schedules))
    database.set_db_path(paths[0])
    return paths


def _book(path, start, end=None):
    peers._export(path, start, end or start)
    with closing(load_workbook(path, read_only=True, data_only=True)) as wb:
        return tuple(list(ws.iter_rows(min_row=5, values_only=True)) for ws in wb.worksheets[:2])


@pytest.mark.parametrize("kind", ["user", "account"])
def test_continuous_zero_today_preserves_old_reset_and_current_holes(tmp_path, kind):
    # ประวัติเดิมเคยเป็น 1 ทั้งหมด วันนี้รหัส 2 ยืนยันศูนย์ได้ตลอดวันแม้ไม่มีชื่อ
    # รหัส 3 หายบางรอบ รหัส 4 เปลี่ยนชื่อ รหัส 5 รีเซ็ตในวัน ห้ามกลายเป็นศูนย์พร้อมใช้
    old = [(i, "Former", 1) for i in range(2, 6)]
    previous = [(2, "", 0), (3, "", 0), (4, "Four", 0), (5, "", 1)]
    after = [(2, "", 0), (3, "", 0), (4, "New Four", 0), (5, "", 0)]
    schedule = [(-2880, 100, old), (-1440, 100, previous), (-1430, 100, previous),
                (0, 100, previous), (10, 100, [previous[0], *previous[2:]]),
                (20, 100, after), (30, 100, after)]
    for path in _fleet(tmp_path, [schedule], kind=kind):
        database.set_db_path(path)
        summary, users = peers._http(DAY)
        assert summary["totals"]["usage"] == 0
        ids = {r["subject_id"]: r for r in users}
        assert set(ids) == {"2", "3", "4", "5"}
        assert ids["2"]["usage"] == ids["2"]["latest_total"] == 0
        assert ids["2"]["usage_available"] and not ids["2"]["needs_review"]
        for sid in ("3", "4", "5"):
            assert ids[sid]["needs_review"] and not ids[sid]["usage_available"], sid
        rows = {next(iter(row["source_accounts"]))[-1]: row for row in peers._desktop_users(DAY)}
        assert rows["2"]["usage"] == 0 and not rows["2"]["review"]
        assert all(rows[sid]["review"] for sid in ("3", "4", "5"))
        _, users_sheet = _book(tmp_path / f"zero-{kind}-{path.stem}.xlsx", DAY)
        values = {str(row[2]): row[-2:] for row in users_sheet}
        assert values["2"] == (0, "พร้อมใช้")
        assert all(values[sid] == ("ยังระบุไม่ได้", "ข้อมูลไม่ครบ") for sid in ("3", "4", "5"))
        # ยอดศูนย์วันนี้ไม่อนุมัติยอดของวันรีเซ็ต หรือย้อนกลับไปแก้ทั้งช่วง
        for end in (DAY - timedelta(days=1), DAY):
            _, mixed = peers._http(DAY - timedelta(days=1), end)
            row = next(r for r in mixed if r["subject_id"] == "2")
            assert row["needs_review"] and not row["usage_available"]


@pytest.mark.parametrize("n", [2, 3])
def test_device_local_addition_deletion_and_offline_peer(tmp_path, n):
    # เพิ่ม 2 รหัสเฉพาะ A ลบเฉพาะ B และ C ไม่ได้อ่านในวันปัจจุบัน
    first = [(1, "Team", 80), (2, "Local A", 20)]
    second = [(7, "Team", 180), (2, "Former", 20)]
    third = [(2, "Remote", 300)]
    schedules = [
        [(-1440, 100, first), (0, 100, first),
         (10, 103, [*first, (3, "New", 3), (4, "Unused", 0)]),
         (20, 105, [(1, "Team", 82), (2, "Local A", 20), (3, "New", 3), (4, "Unused", 0)])],
        [(-1440, 200, second), (0, 200, second), (10, 201, [(7, "Team", 181)]),
         (20, 201, [(7, "Team", 181)])],
        [(-1440, 300, third), (-1300, 302, [(2, "Remote", 302)])],
    ]
    prior = DAY - timedelta(days=1)
    for path in _fleet(tmp_path, schedules[:n]):
        database.set_db_path(path)
        before, old = peers._http(prior)
        assert before["totals"]["usage"] == (2 if n == 3 else 0)
        assert {r["subject_name"] for r in old if r["subject_id"] == "2"} == (
            {"Local A", "Former", "Remote"} if n == 3 else {"Local A", "Former"})
        result, users = peers._http(DAY)
        assert result["totals"]["usage"] == 6
        by_id = {(u["device_slot"], u["subject_id"]): u for u in users}
        assert not any(s == 2 for s, _ in by_id) and (1, "3") not in by_id
        for key, pages in [((0, "3"), 3), ((0, "4"), 0), ((0, "1"), 2), ((1, "7"), 1), ((0, "2"), 0)]:
            row = by_id[key]
            assert (row["usage"], row["usage_available"], row["needs_review"]) == (pages, True, False), key
        assert by_id[1, "2"]["needs_review"] and not by_id[1, "2"]["usage_available"]
        assert sum(u["usage"] for u in users) == 6
        models = {item["name"]: item for item in peers._desktop_users(DAY)}
        team = models["Team"]
        assert team["usage"] == 3 and len(team["source_accounts"]) == 2
        assert {s: entry["total"] for s, entry in team["by_slot"].items()} == {0: 2, 1: 1}
        assert models["New"]["usage"] == 3 and models["Unused"]["usage"] == 0
        summary, rows = _book(tmp_path / f"fleet-{path.stem}.xlsx", DAY)
        assert sum(r[-3] for r in summary if isinstance(r[-3], (int, float))) == 6
        values = {r[0]: r[-2] for r in rows}
        assert values["Team"] == values["New"] == 3 and values["Unused"] == 0
        assert values["Former"] == "ยังระบุไม่ได้" and values["Local A"] == 0


def test_new_printer_old_counts_do_not_become_current_usage(tmp_path):
    a = [(0, 10, [(1, "Old", 10)]), (20, 11, [(1, "Old", 11)]), (30, 12, [(1, "Old", 12)])]
    b = [(10, 208, [(1, "Other", 183)]), (20, 208, [(1, "Other", 183)]), (30, 209, [(1, "Other", 184)])]
    for path in _fleet(tmp_path, [a, b]):
        database.set_db_path(path)
        result, rows = peers._http(DAY)
        assert result["totals"]["usage"] == 3
        assert sorted((r["device_slot"], r["usage"], r["latest_total"]) for r in rows) == [(0, 2, 12), (1, 1, 184)]
        assert {r["name"]: r["usage"] for r in peers._desktop_users(DAY)} == {"Old": 2, "Other": 1}
        _, ws = _book(tmp_path / f"new-device-{path.stem}.xlsx", DAY)
        assert {r[0]: r[-2] for r in ws} == {"Old": 2, "Other": 1}


def test_offline_weekend_rejoin_counts_interval_once_while_other_keeps_reading(tmp_path):
    from threading import Event

    from services.daily_cache import DailyCacheStore
    from services.report_snapshot import load_report_snapshot
    from services.subject_history import SubjectDailyCacheStore

    fri = DAY + timedelta(days=2)
    mon = fri + timedelta(days=3)
    assert fri.weekday() == 4
    off = [(d * 1440 + t, v, [(1, "Offline", v)]) for d, t, v in
           [(2, 0, 100), (2, 30, 101), (5, 10, 105), (5, 25, 106), (5, 40, 106)]]
    on = [(d * 1440 + 5, v, [(1, "Online", v)]) for d, v in
          [(2, 200), (3, 201), (4, 203), (5, 204)]]
    for path in _fleet(tmp_path, [off, on]):
        database.set_db_path(path)
        sat, _ = peers._http(fri + timedelta(days=1))
        assert sat["totals"]["usage"] == 1
        peers.require_comparable_report_sources([0, 1], fri, mon)
        summary, users = peers._http(fri, mon)
        assert summary["totals"]["usage"] == 10
        by_name = {u["subject_name"]: u for u in users}
        assert by_name["Online"]["usage"] == 4 and not by_name["Online"]["gap_intervals"]
        assert by_name["Offline"]["usage"] == 2
        gap, = by_name["Offline"]["gap_intervals"]
        assert gap[2] == 4 and sum(u["usage"] for u in users) + gap[2] == 10
        snap = load_report_snapshot(1, (str(fri), str(mon)), cache=DailyCacheStore(),
                                    subject_cache=SubjectDailyCacheStore(), repository=DeviceConfigRepository(),
                                    cancelled=Event(), database_path=path)
        models = {m["name"]: m for m in snap.data["prepared_models"]["users"]}
        assert models["Offline"]["usage"] == 2 and models["Online"]["usage"] == 4
        assert [g[2] for g in models["Offline"]["gap_intervals"]] == [4]
        target = tmp_path / f"weekend-{path.stem}.xlsx"
        peers._export(target, fri, mon)
        with closing(load_workbook(target, read_only=True, data_only=True)) as wb:
            rows = list(wb.worksheets[1].iter_rows(min_row=5, values_only=True))
            assert {r[0]: r[-2] for r in rows} == {"Online": 4, "Offline": 2}
            gaps = list(wb["ยอดช่วงขาดการอ่าน"].iter_rows(min_row=2, values_only=True))
            assert [(r[4], r[-1]) for r in gaps] == [("Offline", 4)]


@pytest.mark.parametrize("new_name", ["  Team  ", "001", "123"])
def test_cosmetic_spacing_and_numeric_rename_keep_separate_printer_history(tmp_path, new_name, monkeypatch):
    subject = _subject

    def named(*args):
        return [replace(c, subject_name_source="registration") for c in subject(*args)]
    monkeypatch.setattr("test_roster_fleet._subject", named)
    a = [(-1440, 10, [(1, "Team", 10)]), (-1410, 11, [(1, "Team", 11)]),
         (0, 11, [(1, new_name, 11)]), (20, 12, [(1, new_name, 12)])]
    b = [(-1440, 20, [(1, "Other", 20)]), (0, 20, [(1, "Other", 20)]),
         (20, 22, [(1, "Other", 22)])]
    for path in _fleet(tmp_path, [a, b]):
        database.set_db_path(path)
        before, old = peers._http(DAY - timedelta(days=1))
        assert before["totals"]["usage"] == 1
        assert [(u["subject_name"], u["usage"]) for u in old if u["device_slot"] == 0] == [("Team", 1)]
        current, users = peers._http(DAY)
        assert current["totals"]["usage"] == 3
        rows = {u["device_slot"]: u for u in users}
        assert rows[1]["subject_name"] == "Other" and rows[1]["usage"] == 2
        assert not rows[1]["needs_review"]
        row = rows[0]
        assert row["subject_name"] == new_name.strip() and row["latest_total"] == 12
        assert row["usage"] == 1 and not row["needs_review"]
        models = {m["name"]: m for m in peers._desktop_users(DAY)}
        assert models["Other"]["usage"] == 2 and models[new_name.strip()]["usage"] == row["usage"]
        _, sheet = _book(tmp_path / f"rename-{path.stem}.xlsx", DAY)
        cells = {r[0]: r for r in sheet}
        assert cells["Other"][-2:] == (2, "พร้อมใช้")
        assert cells[new_name.strip()][-2:] == (1, "พร้อมใช้")


def test_ten_to_fifty_and_remove_only_on_a_preserves_b_and_c_on_both_peers(tmp_path):
    # สามเครื่องมีรหัส 2 เหมือนกัน ลบออกจาก A เพียงตัวเดียวหลังที่ A เพิ่มผู้ใช้เป็น 50 ราย
    first = [(i, f"A{i}", 10) for i in range(1, 11)]
    prior = [(i, name, 9 if i == 2 else n) for i, name, n in first]
    extra = [(i, f"A{i}", 3 if i == 11 else 0) for i in range(11, 51)]
    grown = [*first, *extra]
    final = [row for row in grown if row[0] != 2]
    schedules = [
        [(-1440, 99, prior), (-1400, 100, first), (0, 100, first), (10, 103, grown), (20, 103, final)],
        [(-1440, 100, [(2, "001", 100)]), (0, 100, [(2, "001", 100)]),
         (10, 102, [(2, "001", 102)]), (20, 102, [(2, "001", 102)])],
        [(-1440, 100, [(2, "1", 100)]), (0, 100, [(2, "1", 100)]),
         (10, 100, [(2, "1", 100)]), (20, 101, [(2, "1", 101)])],
    ]
    for path in _fleet(tmp_path, schedules):
        database.set_db_path(path)
        before, previous = peers._http(DAY - timedelta(days=1))
        assert before["totals"]["usage"] == 1
        assert {r["subject_name"]: r["usage"] for r in previous if r["subject_id"] == "2"} == {
            "A2": 1, "001": 0, "1": 0}
        summary, rows = peers._http(DAY)
        assert summary["totals"]["usage"] == 6 and len(rows) == 52
        users = {r["subject_name"]: r for r in rows}
        assert users["A2"]["needs_review"] and not users["A2"]["usage_available"]
        assert all(users[f"A{i}"]["usage_available"] and users[f"A{i}"]["usage"] == 0 for i in range(12, 51))
        assert {name: users[name]["usage"] for name in ("A11", "001", "1")} == {"A11": 3, "001": 2, "1": 1}
        assert sum(u["usage"] for u in rows) == 6
        ui = {u["name"]: u for u in peers._desktop_users(DAY)}
        assert ui["A2"]["review"] and ui["A11"]["usage"] == 3
        assert (ui["001"]["usage"], ui["1"]["usage"]) == (2, 1)
        machines, sheet = _book(tmp_path / f"grow-{path.stem}.xlsx", DAY)
        assert sorted(row[-3] for row in machines) == [1, 2, 3]
        cells = {r[0]: r for r in sheet}
        assert (cells["A2"][-2], cells["A11"][-2], cells["A50"][-2]) == ("ยังระบุไม่ได้", 3, 0)
        assert (cells["001"][-2], cells["1"][-2]) == (2, 1)
