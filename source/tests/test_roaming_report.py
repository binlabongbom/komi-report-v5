import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from services.roaming_report import _history, accepts_local, interval_note
from services.web_observations import _json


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


def grouped_day(*, account_drop=False, printer_drop=False):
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
            for field in ("total.total", "print.full_color"):
                counters.append(
                    WebCounterValue(
                        f"counter.account.{field}",
                        field,
                        0 if hour == 14 else 1,
                        "Account",
                        field,
                        subject_type="account",
                        subject_id="1",
                        subject_name="sample-team",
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
            counter["count"] = 1
    next_event = {"id": hashlib.sha256(_json(payload).encode()).hexdigest(), "payload": payload}
    for _ in range(2):
        WebObservationStore().receive([next_event], expected_slot=0, expected_serial="SER-1", expected_epoch=epoch)
    return date(2026, 9, 16)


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
