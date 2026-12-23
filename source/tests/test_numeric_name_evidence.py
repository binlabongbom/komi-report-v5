"""ชื่อจริงอาจเป็นตัวเลขเหมือน ID ต้องมีช่องชื่อหรือคู่ ID ที่ตรวจสอบได้"""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PyQt6.QtWidgets import QTableWidget

import database
import i18n
import web_api
from komi_snmp_profiler.connectors import AuthenticatedWebConnectionCounterConnector as Connector, TlsPolicy
from komi_snmp_profiler.connectors import WebCounterCollection
from komi_snmp_profiler.credential_store import SessionCredentialStore
from komi_snmp_profiler.meter import MeterReader
from komi_snmp_profiler.meter_export import parse_meter_export, subject_name_map
from komi_snmp_profiler.models import MeterReading, WebAuthState
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.raw_counter_history import RawCounterHistoryStore
from services.report_export_job import export_report_selection
from services.report_snapshot import load_report_snapshot
from services.runtime_snapshots import RuntimeSnapshotStore
from services.shared_web_read import SharedWebRead
from services.slot_epoch_store import SlotEpochStore
from services.web_observations import WebObservationStore, validate_event
from services.subject_history import SubjectDailyCacheStore
from services.daily_cache import DailyCacheStore
from services.subject_preview import build_subject_preview_rows
from ui.pages.devices import PageImportV5

HOST = "192.0.2.31"
NOW = datetime(2026, 10, 4, 10, tzinfo=UTC)


def _counter(kind, sid, name=None, *, value=7, field=None):
    user = kind == "user"
    key = "AuthCounter" if user else "TrackCounter"
    row = {"AuthNo" if user else "TrackID": sid,
           "TotalCounterList": {"Counter": [{"Type": "Total", "Count": str(value)}]},
           "PrintCounterList": {"Counter": [{"Type": "Total", "Count": str(value)}]}}
    if name is not None or field:
        row[field or ("UserName" if user else "TrackName")] = name
    return Connector._parse_attributed_payload({"MFP": {key + "List": {key: row}}}, kind)


def _display(counters):
    reading = MeterReading(HOST, NOW.isoformat(), tuple(counters), "fixture", WebAuthState.ADMIN)
    snapshot = RuntimeSnapshotStore().update(0, reading, serial="S1")
    rows = build_subject_preview_rows(snapshot.subject_rows)
    page = SimpleNamespace(_format_number=PageImportV5._format_number)
    table = QTableWidget(len(rows), 5)
    try:
        PageImportV5._fill_subject_table(page, table, rows)
        return [(row.subject_type, table.item(i, 0).text(), table.item(i, 1).text(),
                 table.item(i, 2).text(), i18n.tr("ยังไม่ยืนยัน", "not verified") in table.item(i, 1).toolTip())
                for i, row in enumerate(rows)]
    finally:
        table.close()


@pytest.mark.parametrize("kind,field", [
    ("user", "UserName"), ("user", "AuthUserName"), ("account", "TrackName"), ("account", "TrackInfo"),
])
def test_explicit_decimal_names_are_visible_in_ram(kind, field):
    ids = ("1", "2", "3", "001")
    rows = [counter for sid in ids for counter in _counter(kind, sid, sid, field=field)]
    assert _display(rows) == [(kind, sid, sid, "7", False) for sid in ids]
    assert _display(_counter(kind, "1", "001", field=field)) == [(kind, "1", "001", "7", False)]


@pytest.mark.parametrize("language", ["th", "en"])
@pytest.mark.parametrize("kind", ["user", "account"])
def test_ten_numeric_subjects_have_separate_name_and_count_evidence(language, kind):
    previous = i18n.get_language()
    try:
        assert i18n.set_language(language) == language
        rows = [c for n in range(1, 11) for c in _counter(kind, str(n), n, value=20 - n)]
        assert _display(rows) == [(kind, str(n), str(n), str(20 - n), False) for n in range(1, 11)]
        unknown = [c for n in range(1, 11) for c in _counter(kind, str(n), value=20 - n)]
        assert _display(unknown) == [(kind, str(n), "—", str(20 - n), True) for n in range(1, 11)]
    finally:
        i18n.set_language(previous)


def test_conflicting_names_do_not_depend_on_field_order_or_hide_total():
    fields = _counter("user", "1", "1")[:1] + _counter("user", "1", "Second")[1:]
    assert _display(fields) == _display(fields[::-1]) == [("user", "1", "—", "7", True)]


def test_read_to_ram_does_not_look_up_a_second_name_or_retain_it_after_device_change():
    source = [_counter("user", "1", "1") + _counter("account", "1", "1", value=4)]
    calls = []

    def read(host, kind):
        calls.append((host, kind))
        return parse_meter_export("Serial No.\tS1\nUser Name\tUser ID\n1\t1\n".encode("utf-16"), kind)

    connector = SimpleNamespace(collect_result=lambda _: WebCounterCollection(
        tuple(source[0]), "fixture", WebAuthState.PUBLIC))
    reader = MeterReader(SessionCredentialStore(), public_connector=connector,
                         export_reader=SimpleNamespace(read=read))
    direct = reader.read(HOST, serial="S1")
    assert _display(direct.counters) == [("user", "1", "1", "7", False), ("account", "1", "1", "4", False)]
    assert not calls
    source[0] = _counter("user", "1")
    assert _display(reader.read(HOST, serial="S1").counters) == [("user", "1", "1", "7", False)]
    assert _display(reader.read(HOST, serial="S2").counters) == [("user", "1", "—", "7", True)]
    assert calls == [(HOST, "User"), (HOST, "User")]


@pytest.mark.parametrize("grouped", [False, True])
def test_numeric_presentation_preserves_old_receipts_without_inventing_confirmation(grouped):
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Printer", HOST, serial="S1")])
    store = WebObservationStore()
    counters = tuple(_counter("account", "001", "001"))
    reading = MeterReading(HOST, NOW.isoformat(), counters, "fixture", WebAuthState.ADMIN)
    epoch = None
    if grouped:
        then = NOW - timedelta(minutes=1)
        anchor = store.record(0, replace(reading, collected_at=then.isoformat()), at=then,
                              serial="S1", printer_name="Printer")
        epochs = SlotEpochStore()
        epoch = epochs.confirm(epochs.preview(0, anchor["id"], operation="initial", actor="A", reason="Fixture"))
    previous = store.page()["events"]
    key = dict(serial="S1", printer_name="Printer", at=NOW, read_id="one", epoch_id=epoch)
    event = store.record(0, reading, **key)
    validate_event(event)
    assert event["payload"]["format"] == ("komi.web.observation.v2" if grouped else "komi.web.observation.v1")
    published = event["payload"]["reading"]["counters"]
    assert all(c["subject_name"] == "001" and c["subject_id"] == "001"
               and c["count"] == 7 and "subject_name_source" not in c for c in published)
    legacy = SharedWebRead._reading(event)
    assert _display(reading.counters) == [("account", "001", "001", "7", False)]
    assert _display(legacy.counters) == [("account", "001", "—", "7", True)]
    assert store.record(0, legacy, **key) == event
    assert store.page()["events"] == [*previous, event]


@pytest.mark.parametrize("kind,field", [("user", "UserName"), ("account", "TrackName")])
def test_missing_or_unusable_name_is_not_evidence(kind, field):
    for counters in [_counter(kind, "1"), *(_counter(kind, "1", n, field=field)
                                             for n in (None, "", "   ", True, {"value": "1"}))]:
        assert _display(counters) == [(kind, "1", "—", "7", True)]
    legacy = [replace(c, subject_name="1", source_path="legacy") for c in _counter(kind, "1")]
    assert _display(legacy) == [(kind, "1", "—", "7", True)]


def test_registration_maps_explicit_name_independently_of_response_order():
    class Registration:
        def post_json(self, *_args, **_kwargs):
            return {"MFP": {"Result": {"ResultInfo": "Ack"}, "AuthUserSettingList": {
                "AuthUserSetting": [{"AuthNo": n, "UserName": n, "UserType": "User"} for n in ("3", "1")]}}}

    counters = [c for n in ("1", "2", "3") for c in _counter("user", n)]
    result, warnings = Connector()._attach_registered_user_names(
        Registration(), counters, token="", max_user=3, auth_type="Device")
    assert warnings
    assert _display(result) == [("user", "1", "1", "7", False), ("user", "2", "—", "7", True),
                                ("user", "3", "3", "7", False)]


def _map(kind, header, data, counters):
    table = parse_meter_export(("Serial No.\tS1\n" + header + "\n" + data).encode("utf-16"), kind)
    reader = MeterReader(SessionCredentialStore(), export_reader=SimpleNamespace(read=lambda *_: table))
    result, _ = reader._enrich_subject_names(HOST, counters, TlsPolicy(), scope=("fixture", "s1"))
    return result


@pytest.mark.parametrize("kind,export,heading", [
    ("user", "User", "User Name\tUser ID"), ("account", "Track", "Account Name\tTrack ID"),
])
def test_export_uses_direct_pairs_and_cannot_replace_explicit_numeric_names(kind, export, heading):
    rows = _counter(kind, "1", "1") + _counter(kind, "2") + _counter(kind, "001")
    enriched = _map(export, heading + "\tTotal", "001\t001\t9\nOther\t1\t2\n2\t2\t8\n", rows)
    assert _display(enriched) == [(kind, n, n, "7", False) for n in ("1", "2", "001")]
    assert [c.count for c in enriched] == [c.count for c in rows]


@pytest.mark.parametrize("data", ["1\t1\n2\t2\n", "Second\t8\nFirst\t12\n"])
def test_unkeyed_export_rows_never_supply_ids(data):
    header = "User Name\tTotal"
    table = parse_meter_export((header + "\n" + data).encode("utf-16"), "User")
    assert subject_name_map(table) == {}
    assert _display(_map("User", header, data, _counter("user", "1"))) == [("user", "1", "—", "7", True)]


@pytest.mark.parametrize("header,data", [
    ("User Name\tUser ID", "1\t1\nOther\t1\n"),
    ("User Name\tUser ID", "\t1\n1\t1\n"),
    ("User Name\tUser ID\tUser Name", "1\t1\tOther\n"),
    ("User Name\tUser ID\tAuthNo", "1\t1\t2\n"),
    ("User Name\tUser ID", "001\t001\n"),
])
def test_ambiguous_or_inexact_export_ids_never_verify_a_name(header, data):
    assert _display(_map("User", header, data, _counter("user", "1"))) == [("user", "1", "—", "7", True)]


def test_id_column_may_come_before_name_but_never_identifies_another_row():
    fields = _counter("user", "1") + _counter("user", "001") + _counter("user", "2")
    enriched = _map("User", "User ID\tUser Name", "2\t2\n001\t001\n", fields)
    assert _display(enriched) == [("user", "1", "—", "7", True), ("user", "001", "001", "7", False),
                                  ("user", "2", "2", "7", False)]


def test_numeric_names_keep_exact_ids_types_and_devices_in_reports(tmp_path):
    repository = DeviceConfigRepository()
    repository.replace_all([DeviceConfig(i, f"Printer {i}", f"192.0.2.{31+i}", serial=f"S{i+1}")
                            for i in range(2)])
    subjects = SubjectDailyCacheStore()
    raw = RawCounterHistoryStore()
    identities = [(0, "user", "1", 1), (0, "user", "2", 2), (0, "user", "3", 3),
                  (0, "user", "001", 4), (0, "account", "1", 5), (1, "user", "1", 6)]
    day = NOW.date()
    for slot in (0, 1):
        for step in (0, 1):
            at = NOW + timedelta(minutes=step)
            counters = tuple(c for device, kind, sid, amount in identities if slot == device
                             for c in _counter(kind, sid, sid, value=10 + step * amount))
            reading = MeterReading(f"192.0.2.{31+slot}", at.isoformat(), counters, "fixture", WebAuthState.ADMIN)
            subjects.update_reading(slot, reading, at=at)
            raw.update_reading(slot, reading, at=at)
        subjects.finalize(slot, day)

    with closing(TestClient(web_api.app)) as client:
        response = client.get(f"/api/v1/reports/users?period_start={day}&period_end={day}")
        response.raise_for_status()
        items = response.json()["items"]
    assert sorted((u["device_slot"], u["subject_type"], u["subject_id"], u["usage"]) for u in items) == sorted(identities)
    assert all(u["subject_name"] == u["subject_id"] and u["latest_total"] == u["usage"] + 10 for u in items)
    assert len({u["report_user_key"] for u in items}) == len(identities)
    view = load_report_snapshot(1, (str(day), str(day)), cache=DailyCacheStore(), subject_cache=subjects,
                                repository=repository, cancelled=Event(), database_path=database.get_db_path())
    expected = sorted((sid, kind, amount) for _, kind, sid, amount in identities)
    assert sorted((row["name"], row["type"], row["usage"]) for row in view.data["prepared_models"]["users"]) == expected
    target = tmp_path / "paired-names.xlsx"
    export_report_selection(target, day, day, database_path=database.get_db_path(), devices=view.data["devices"],
                            cancelled=Event(), progress=lambda *_: None)
    with closing(load_workbook(target, data_only=True)) as book:
        rows = list(book["มุมมองผู้ใช้"].iter_rows(min_row=5, values_only=True))
        assert sorted((r[0], r[1], r[-2]) for r in rows) == expected
        assert all(r[0] == r[2] and isinstance(r[0], str) for r in rows)
    with database._open(commit=False) as conn:
        assert conn.execute("SELECT count(*) FROM billing_ledger").fetchone()[0] == 0
