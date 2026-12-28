import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from services.roaming_report import _history, accepts_local, interval_note
from services.web_observations import _json


@pytest.mark.parametrize("fault", [
    "reset", "missing", "uncertain", "rename", "numeric", "boundary", "different_roster",
    "no_print", "wrong_device_delta", "wrong_account_delta", "unchanged", "conflict",
])
def test_unlabelled_usage_requires_matching_print_and_total_evidence(fault):
    from services.roaming_report import EpochHistory, id_print_deltas, read_neighbors

    a = datetime(2026, 12, 28, 16, 59, tzinfo=UTC)
    b = a + timedelta(minutes=2)
    account = ("counter.account.total.total", "account", "1")
    printed = ("counter.account.print.total", "account", "1")
    device = ("counter.total.total", "", "")
    points = {account: {a: 2, b: 3}, printed: {a: 2, b: 3}, device: {a: 99, b: 100},
              ("counter.print.total", "", ""): {a: 90, b: 91}}
    proof = EpochHistory(points, set(), {}, {("1", a): "", ("1", b): ""}, read_neighbors([a, b]))
    zone = UTC
    assert id_print_deltas(proof, zone) == {("1", a.date()): 1}
    if fault == "reset":
        points[account][b] = points[printed][b] = 0
    elif fault == "missing":
        proof = proof._replace(neighbors=read_neighbors([a, a + timedelta(minutes=1), b]))
    elif fault == "uncertain":
        proof = proof._replace(uncertain_readings={b})
    elif fault in {"rename", "numeric", "conflict"}:
        proof.account_names["1", b] = {"rename": "Team", "numeric": "001", "conflict": None}[fault]
    elif fault == "boundary":
        zone = timezone(timedelta(hours=7))
    elif fault == "different_roster":
        points["counter.account.total.total", "account", "2"] = {b: 0}
    elif fault == "no_print":
        del points[printed][a]
    elif fault == "wrong_device_delta":
        points[device][b] = 99
    elif fault == "wrong_account_delta":
        points[printed][b] = 4
    elif fault == "unchanged":
        points[printed][b] = points[account][b] = 2
    assert not id_print_deltas(proof, zone)


def evidence(rows):
    db = sqlite3.connect(":memory:")
    db.executescript("""
    create table lan_peer_group(document);
    create table lan_peer_members(member_id,origin,revoked);
    create table web_observation_state(key,value);
    create table slot_meter_assignments(epoch_id,event_id);
    create table web_observations(event_id,origin_id,observed_at,document_json);
    insert into lan_peer_group values('{"local_installation_id":"l"}');
    insert into lan_peer_members values('l','local',0),('r','remote',0);
    insert into web_observation_state values('origin','local');
    """)
    for i, (time, value, src) in enumerate(rows):
        p = dict(
            slot=0,
            serial="S",
            origin=src,
            observed_at=time,
            reading=dict(counters=[dict(canonical_field="total", count=value)]),
        )
        identity = hashlib.sha256(_json(p).encode()).hexdigest()
        event = dict(id=identity, payload=p)
        if not i:
            epoch = dict(id="e", document=dict(baseline_event=event, actor="setup_wizard", operation="initial"))
        db.execute("insert into web_observations values(?,?,?,?)", (identity, src, time, json.dumps(event)))
        db.execute("insert into slot_meter_assignments values('e',?)", (identity,))
    return db, epoch


a, b, c, d = [f"2026-12-{s}:00:00+00:00" for s in ("15T08", "15T20", "16T12", "16T15")]
key = ("total", "", "")


@pytest.mark.parametrize("latest", [7813, 7814])
def test_late_duplicate_and_setup(latest):
    db, e = evidence(
        [(a, 7806, "remote"), (d, latest, "local"), (b, 7811, "remote"), (c, 7813, "local"), (c, 7813, "remote")]
    )
    proof = _history(db, e)
    assert len(proof.points[key]) == 4 and not proof.drops
    day = date(2026, 12, 16)
    w = SimpleNamespace(
        day=day,
        covered_days=(day,),
        first_at=c,
        last_at=d,
        epoch_id="e",
        count=3,
        estimated=False,
        issues=(),
        billing_safe=True,
        closing=latest,
        delta=latest - 7811,
    )
    args = w, proof, e, key, datetime.fromisoformat(c), datetime.fromisoformat(d), 7806, latest, latest - 7806
    assert not accepts_local(*args, [])
    resolution = dict(
        actor="setup_wizard", epoch_id="e", baseline_event=e["document"]["baseline_event"]["id"], baseline=7806
    )
    assert accepts_local(*args, [resolution])
    assert not accepts_local(*args, [resolution], held=True)
    w.delta += 1
    assert not accepts_local(*args, [resolution])
    w.delta -= 1
    assert w.delta in (2, 3)
    db.execute("update lan_peer_members set revoked=1 where origin='remote'")
    assert _history(db, e) is None


def test_standalone_drop_and_conflict():
    db, e = evidence([(a, 5, "local")])
    assert _history(db, e) is None
    db, e = evidence([(a, 5, "local"), (a, 4, "remote")])
    assert _history(db, e) is None
    db, e = evidence([(a, 5, "local"), (b, 4, "remote")])
    assert key in _history(db, e).drops
    db.execute("update web_observations set document_json=replace(document_json,'\"count\": 4','\"count\": 8')")
    assert _history(db, e) is None


def test_interval_is_not_a_daily_claim():
    values = {datetime(2026, 12, 16, t, tzinfo=UTC): n for t, n in [(8, 1), (9, 0), (10, 1)]}
    assert "(+1)" in interval_note(values, date(2026, 12, 16), UTC)


@pytest.mark.parametrize("offset", [7, 0, -5])
def test_account_interval_uses_source_midnight(offset):
    # ใช้เขตเวลาของประวัติร่วมตัดวัน แม้เครื่องที่อ่านและเครื่องที่เปิดรายงานอยู่คนละเขตเวลา
    zone = timezone(timedelta(hours=offset))
    midnight = datetime(2026, 9, 1, tzinfo=zone)
    values = {
        (midnight - timedelta(minutes=1)).astimezone(UTC): 3,
        midnight.astimezone(UTC): 8,
        (midnight + timedelta(minutes=1)).astimezone(timezone(timedelta(hours=9))): 9,
    }
    assert interval_note(values, date(2026, 8, 31), zone) is None
    assert "(+1)" in interval_note(values, midnight.date(), zone)


def grouped_day(*, account_drop=False, printer_drop=False, account_names=None, account_values=(1, 0, 1, 2)):
    import database
    from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
    from services.device_config import DeviceConfig, DeviceConfigRepository
    from services.raw_counter_history import RawCounterHistoryStore
    from services.shared_web_read import SharedWebRead
    from services.slot_epoch_store import SlotEpochStore
    from services.web_observations import WebObservationStore

    def event(day, total, epoch=None, hour=8):
        at = datetime(2026, 9, day, hour, tzinfo=UTC)
        counts = {
            "counter.total.total": total,
            "counter.print.total": total,
            "counter.copy.total": 0,
            "counter.print.full_color_total": total,
            "counter.print.bw_total": 0,
            "counter.print.full_color.a4": total,
        }
        counters = [WebCounterValue(k, k, v, "Meter", "fixture") for k, v in counts.items()]
        if account_drop:
            name = "sample-team"
            if account_names:
                name = account_names[1] if day == 16 and hour >= 14 else account_names[0]
            for field in ("total.total", "print.full_color"):
                counters.append(
                    WebCounterValue(
                        f"counter.account.{field}",
                        field,
                        account_values[{14: 1, 16: 3}.get(hour, 0)],
                        "Account",
                        field,
                        subject_type="account",
                        subject_id="1",
                        subject_name=name,
                    )
                )
        reading = MeterReading("192.0.2.10", at.isoformat(), tuple(counters), "fixture", WebAuthState.ADMIN)
        return WebObservationStore().record(0, reading, at=at, serial="SER-1", printer_name="Office", epoch_id=epoch)

    DeviceConfigRepository().replace_all([DeviceConfig(0, "Office", "192.0.2.10", serial="SER-1")])
    anchor = event(15, 7806)
    store = SlotEpochStore()
    epoch = store.confirm(
        store.preview(0, anchor["id"], operation="initial", actor="setup_wizard", reason="Reviewed setup")
    )
    event(15, 7811, epoch, hour=17)
    event(16, 7811, epoch)
    local = event(16, 7813, epoch, hour=14)
    RawCounterHistoryStore().update_reading(0, SharedWebRead._reading(local), at=datetime(2026, 9, 16, 14, tzinfo=UTC))
    with database._open() as conn:
        origin = local["payload"]["origin"]
        conn.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps({"local_installation_id": "pc1"}),))
        conn.executemany(
            "INSERT INTO lan_peer_members VALUES(?,?,?,'{}',0)", [("pc1", origin, "a"), ("pc2", "peer", "b")]
        )
    payload = json.loads(_json(local["payload"]))
    payload.update(origin="peer", read_id="next", observed_at="2026-09-16T15:00:00+00:00")
    payload["reading"]["collected_at"] = payload["observed_at"]
    for counter in payload["reading"]["counters"]:
        if counter["count"] == 7813:
            counter["count"] = 7812 if printer_drop else 7814
        elif counter["subject_type"] == "account":
            counter["count"] = account_values[2]
    next_event = {"id": hashlib.sha256(_json(payload).encode()).hexdigest(), "payload": payload}
    for _ in range(2):
        WebObservationStore().receive([next_event], expected_slot=0, expected_serial="SER-1", expected_epoch=epoch)
    if account_names:
        event(16, 7815, epoch, hour=16)
    return date(2026, 9, 16)


@pytest.mark.parametrize("previous", ["Sample", "SAMPLE", "Different"])
def test_account_reset_keeps_interval_out_of_daily_usage_and_cost(previous):
    import database
    from services.subject_history import load_subject_history
    from services.roaming_report import window_label

    day = grouped_day(account_drop=True, account_names=(previous, "Sample"))
    with database.report_read_database(database.get_db_path()):
        record, = load_subject_history([0], today=day, period_start=day, period_end=day)
    assert record.subject_name == "Sample" and record.latest_total == 2
    assert record.needs_review and record.incomplete_days == 1 and record.period_usage == 0
    assert window_label(record.account_windows) == "ช่วง +2"
    assert "0 → 2 (+2)" in record.account_windows[0].note


def test_account_scope_changes_without_counter_reset_and_missing_observations():
    from services.roaming_report import EpochHistory, account_windows, read_neighbors, window_label

    key = ("counter.account.total.total", "account", "7")
    times = [datetime(2026, 9, 16, h, tzinfo=UTC) for h in range(5)]

    def windows(names, values):
        stamps = times[:len(names)]
        points = {t: v for t, v in zip(stamps, values) if v is not None}
        proof = EpochHistory({key: points}, set(), {key: sorted(points)},
                             {("7", t): n for t, n in zip(stamps, names)}, read_neighbors(stamps))
        return tuple(account_windows(proof, key, UTC).values())

    assert windows(["new", "new"], [7, 10]) == ()
    for initial in ("NEW", "other"):
        assert window_label(windows([initial, "new"], [7, 10])) == "ยังระบุไม่ได้"
        assert window_label(windows([initial, "new", "new"], [7, 10, 13])) == "ช่วง +3"
    assert window_label(windows(["new", None, "new"], [1, None, 9])) == "ยังระบุไม่ได้"
    assert window_label(windows([None, "new"], [None, 9])) == "ยังระบุไม่ได้"
    assert window_label(windows(["new", "new", None], [4, 6, None])) == "ช่วง +2"
    assert window_label(windows(["new", "new", "new", "new"], [7, 1, 4, 0])) == "ยังระบุไม่ได้"
    assert window_label(windows(["new", "new", None], [7, 1, 4])) == "ยังระบุไม่ได้"
    assert window_label(windows(["new", "NEW", "NEW"], [3, 3, 5]), english=True) == "Interval +2"
    assert window_label(windows(["new", "NEW", "NEW"], [3, 3, 5]) * 2) == "ยังระบุไม่ได้"


def test_pending_account_never_absorbs_similarly_named_account():
    from services.report_subject_names import build_subject_name_index
    from services.roaming_report import AccountWindow

    def account(slot, sid, name, window=None):
        return SimpleNamespace(device_slot=slot, subject_type="account", subject_id=sid,
                               subject_name=name, account_window=window)

    # แถวแรกกับแถวสองเป็นคนละตัวนับในบัญชีเดียวกัน แถวอื่นเพียงชื่อคล้ายกัน
    rows = [account(0, "7", "team"), account(0, "7", "team", AccountWindow("team", None, "")),
            account(0, "8", "TEAM"), account(1, "7", "team")]
    names = build_subject_name_index((), rows)
    cache = {}
    first, second, other, another_printer = [names.presentation(row, cache=cache)[0] for row in rows]
    assert first == second
    assert first != other and first != another_printer


def test_partial_report_counts_only_adjacent_increases_inside_the_same_day():
    from services.roaming_report import EpochHistory, account_windows, read_neighbors

    zone = timezone(timedelta(hours=7))
    key = ("counter.account.total.total", "account", "7")
    midnight = datetime(2026, 9, 16, tzinfo=zone)

    def windows(counts, names=None, *, partial_name=None):
        times = [(midnight + timedelta(hours=i - 1)).astimezone(UTC) for i in range(len(counts))]
        points = {t: n for t, n in zip(times, counts) if n is not None}
        names = names or ["Group"] * len(counts)
        observed_names = {("7", t): name for t, name in zip(times, names) if t in points}
        if partial_name:
            observed_names["7", times[counts.index(None)]] = partial_name
        proof = EpochHistory({key: points}, set(), {key: sorted(points)}, observed_names,
                             read_neighbors(times + times[::-1]))
        return account_windows(proof, key, zone)[midnight.date()]

    def usage(window):
        return window.increase if window.reportable else 0

    # ค่าก่อนเที่ยงคืนสูงกว่าและรอบแรกขาดบัญชี ไม่ลบจากวันเก่าหรือจากศูนย์
    opening = windows([8, None, 1, 1, 2, 3])
    assert usage(opening) == 2
    split = windows([0, 1, 2, None, 9, 10])
    assert usage(split) == 2 and split.note.count("(+1)") == 2
    assert usage(windows([0, 1, 2, None, 9, 10], partial_name="GROUP")) == 0
    assert usage(windows([0, 1, None, 10])) == 0
    assert usage(windows([0, 1, 3, None])) == 2
    assert usage(windows([1, None, 5])) == 0
    # การขาดรอบไม่ปลดข้อห้ามเมื่อพบรีเซ็ต ชื่อเปลี่ยน หรือชื่อขัดแย้งในวันเดียวกัน
    assert usage(windows([0, None, 7, 1, 4])) == 0
    for old in ("GROUP", "Other", None):
        assert usage(windows([0, None, 1, 3, 5], ["Group", None, old, "Group", "Group"])) == 0


@pytest.mark.parametrize("counts, label", [
    ((1, 0, 1, 2), "ช่วง +2"),
    ((1, 2, 3, 4), 3),
    ((1, 2, 2, 2), 1),
])
def test_account_window_is_labelled_equally_on_screen_and_in_excel(tmp_path, counts, label):
    import database
    from openpyxl import load_workbook
    from threading import Event
    from services.daily_cache import DailyCacheStore
    from services.device_config import DeviceConfigRepository
    from services.report_export_job import export_report_selection
    from services.report_snapshot import load_report_snapshot
    from services.subject_history import SubjectDailyCacheStore
    from ui.cloud_reports import CloudReportsWidget

    day = grouped_day(account_drop=True, account_names=("TEAM", "team"), account_values=counts)
    path = database.get_db_path()
    data = load_report_snapshot(1, (str(day), str(day)), cache=DailyCacheStore(),
                                subject_cache=SubjectDailyCacheStore(), repository=DeviceConfigRepository(),
                                cancelled=Event(), database_path=path).data
    view = CloudReportsWidget()
    try:
        view.tabs.setCurrentIndex(1)
        view.set_data(**data, tab_index=1)
        for button in (view.user_overview_button, view.user_printers_button):
            button.click()
            view._render_users_table()
            table = view.users_table
            assert table.item(0, 0).text() == "team"
            if label == "ช่วง +2":
                assert "(+2)" in table.item(0, 0).toolTip()
            assert table.item(0, table.columnCount() - 2).text() == str(label)
            # ชุดนี้มีเฉพาะยอดรวมและสี จึงไม่ควรแสดงราคาที่ไม่มีหลักฐาน
            assert table.item(0, table.columnCount() - 1).text() == "—"
        legacy = load_report_snapshot(4, (str(day), str(day)), cache=DailyCacheStore(),
                                      subject_cache=SubjectDailyCacheStore(), repository=DeviceConfigRepository(),
                                      cancelled=Event(), database_path=path).data
        view.tabs.setCurrentIndex(4)
        view.set_data(**legacy, tab_index=4)
        view.legacy_view.setCurrentIndex(3)
        table = view.legacy_user_table
        assert table.item(0, 0).text() == "team (account)"
        assert [table.item(0, i).text() for i in (1, 2)] == [str(label), str(label)]
    finally:
        view.close()
    outfile = tmp_path / "interval.xlsx"
    export_report_selection(outfile, day, day, database_path=path, devices=data["devices"],
                            cancelled=Event(), progress=lambda *args: None)
    book = load_workbook(outfile, data_only=True)
    try:
        sheet = book["มุมมองผู้ใช้"]
        row, = [r for r in sheet.iter_rows(min_row=5) if r[0].value == "team"]
        assert row[-4].value == row[-2].value == label
        assert row[-3].value is None and row[-1].value == "ข้อมูลไม่ครบ"
        if label == "ช่วง +2":
            assert "(+2)" in row[-2].comment.text
        assert list(book["Legacy-ผู้ใช้"].values)[4] == ("team (account)", label, label)
        assert list(book["การใช้งานรายเครื่อง"].values)[4][24] == 4
    finally:
        book.close()


def test_account_issue_cannot_clear_printer_or_billing_holds():
    import database
    from services.raw_counter_history import load_raw_counter_history
    from services.roaming_report import DROP
    from services.shared_report_history import load_shared_counter_days

    day = grouped_day(account_drop=True)
    with database.report_read_database(database.get_db_path()):
        rows = load_raw_counter_history([0], period_start=day, period_end=day)
        (total,) = [r for r in rows if r.canonical_field == "counter.total.total"]
        assert not total.needs_review and total.delta_value == 3
        (account,) = [r for r in rows if r.canonical_field == "counter.account.print.full_color"]
        assert account.needs_review and account.delta_value == 0 and account.closing_value == 1
        assert any("(+1)" in remark for remark in account.remarks)
        with database._open(commit=False) as conn:
            billing = load_shared_counter_days(conn, [0], start=day, end=day, kind="device")
            assert billing and all(DROP in r.issues for r in billing)


def test_printer_decrease_is_never_scoped_to_accounts():
    from services.report_source_consistency import ReportSourceAmbiguity, require_comparable_report_sources

    day = grouped_day(account_drop=True, printer_drop=True)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)


def test_project_setup_subset_once_without_rewriting_source():
    import database
    from services.monthly_history import load_usage_history
    from services.raw_counter_history import load_raw_counter_history
    from services.report_user_counters import load_user_counter_history

    day = grouped_day()
    for load in (load_raw_counter_history, load_user_counter_history):
        rows = load([0], period_start=day, period_end=day)
        (total,) = [r for r in rows if r.canonical_field == "counter.total.total"]
        assert total.delta_value == 3
    usage = load_usage_history([0], granularity="daily", today=day, period_start=day, period_end=day)
    assert sum(r.provisional_total for r in usage) == 3
    with database._open(commit=False) as conn:
        assert conn.execute(
            "SELECT opening_value,closing_value,delta_value FROM daily_raw_counter_records "
            "WHERE canonical_field='counter.total.total'"
        ).fetchall() == [(7806, 7813, 7)]
        assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE daily_raw_counter_records SET counter_resolutions_json='[]'",
        "UPDATE daily_raw_counter_records SET incomplete=1",
        "UPDATE daily_raw_counter_records SET reset_count=1",
        "UPDATE daily_raw_counter_records SET closing_value=7815,delta_value=9",
        "UPDATE lan_peer_members SET revoked=1 WHERE member_id='pc2'",
        "INSERT INTO report_archive_days VALUES('raw',0,'2026-09-16')",
        "DELETE FROM shared_report_events",
    ],
)
def test_unproven_mixed_totals_stay_blocked(tamper):
    import database
    from services.report_source_consistency import ReportSourceAmbiguity, require_comparable_report_sources

    day = grouped_day()
    assert require_comparable_report_sources([0], day, day)
    with database._open() as conn:
        conn.execute(tamper)
    with pytest.raises(ReportSourceAmbiguity):
        require_comparable_report_sources([0], day, day)
