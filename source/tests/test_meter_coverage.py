"""Cross-firmware meter coverage. All transports use in-memory test data."""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from komi_snmp_profiler.connectors import (
    EMPTY_SUBJECT_DIRECTORY,
    AuthenticatedWebConnectionCounterConnector,
    LegacyWebConnectionCounterConnector,
    WebConnectionError,
    WebCounterCollection,
)
from komi_snmp_profiler.credential_store import AdminCredential, SessionCredentialStore
from komi_snmp_profiler.meter import MeterReader
from komi_snmp_profiler.meter_export import parse_meter_export, subject_export_counters, subject_name_map
from komi_snmp_profiler.models import WebAuthState, WebCounterValue
from services.subject_history import extract_subject_totals

HOST = "192.0.2.17"
MACHINE_TOTAL = WebCounterValue("counter.total.total", "Total", 100, "Total", "fixture")


def export(serial="S1", kind="User", name="Team A", id_heading="", sid=""):
    label = "User Name" if kind == "User" else "Account Name"
    rows = [
        ["Machine Name", "Fixture"], ["Serial No.", serial],
        [label, "Total Counter", "Printer", "", "Copy", "Scan / Fax", id_heading],
        ["", "", "Total", "", "Total", "Total", ""],
        ["", "", "Black", "Total", "Total", "Scans", ""],
        [name, "12", "8", "10", "2", "0", sid],
    ]
    return parse_meter_export("\r\n".join("\t".join(row) for row in rows).encode("utf-16"), kind)


def reader(result, source):
    store = SessionCredentialStore()
    store.save(HOST, AdminCredential(password="synthetic"))
    connector = Mock()
    connector.collect_with_credential.return_value = result
    return MeterReader(store, admin_connector=connector, export_reader=source,
                       allow_subject_export_fallback=True)


@pytest.mark.parametrize(("kind", "mode", "subtype"), [("User", "C750i", "user"), ("Track", "C450i", "account")])
def test_recovers_explicit_counts_without_manufacturing_ids(kind, mode, subtype):
    result = WebCounterCollection((MACHINE_TOTAL,), "fixture", WebAuthState.ADMIN,
                                  warnings=(EMPTY_SUBJECT_DIRECTORY[kind],), missing_subject_exports=(kind,))
    source = Mock()
    source.read.return_value = export(kind=kind)
    reading = reader(result, source).read(HOST, model=mode, serial="S1")
    source.read.assert_called_once_with(HOST, kind)
    assert EMPTY_SUBJECT_DIRECTORY[kind] not in reading.warnings
    assert reading.counters[0] == MACHINE_TOTAL
    actual = {c.canonical_field: c.count for c in reading.counters[1:]}
    assert actual == {f"counter.{subtype}.{field}": n for field, n in
                      (("total.total", 12), ("print.total", 10), ("copy.total", 2), ("scan_fax.scan_total", 0))}
    assert all(c.subject_id is None and c.subject_name == "Team A" for c in reading.counters[1:])
    total, = extract_subject_totals(reading)
    assert total.total_counter == 12


def test_reordered_export_preserves_explicit_identity_and_zero():
    table = export(id_heading="User ID", sid="007")
    counters = subject_export_counters(table, "s1")
    assert {(c.subject_id, c.subject_name) for c in counters} == {("007", "Team A")}
    assert counters[-1].count == 0


@pytest.mark.parametrize(("header", "directory", "expected"), [
    ("Account Name,Total Counter", "Alpha,20\nBeta,-\nGamma,12", None),
    ("Account Name,Total Counter,Account ID", "Gamma,12,3\nBeta,-,2\nAlpha,20,1", "Beta"),
    ("Account Name,Total Counter", "Alpha,20\n,9\nGamma,12", None),
    ("User Name,Total Counter", "Alpha,20\nOther,17", None),
])
def test_account_id_never_moves_to_the_next_named_export_row(header, directory, expected):
    counter = replace(MACHINE_TOTAL, canonical_field="counter.account.print.total",
                      subject_type="account", subject_id="2")
    result = WebCounterCollection((counter,), "fixture", WebAuthState.ADMIN)
    source = Mock()
    source.read.return_value = parse_meter_export(f"Serial No.,S1\n{header}\n{directory}\n".encode(), "Track")
    reading = reader(result, source).read(HOST, model="bizhub C450i", serial="S1")
    account, = reading.counters
    assert (account.subject_id, account.subject_name) == ("2", expected)


@pytest.mark.parametrize("failure", ["serial", "kind", "unavailable", "ambiguous", "invalid"])
def test_bad_export_preserves_machine_and_does_not_emit_partial_users(failure):
    source = Mock()
    table = export(serial="OTHER" if failure == "serial" else "S1", kind="Track" if failure == "kind" else "User")
    if failure in {"ambiguous", "invalid"}:
        bad = "Team A" if failure == "ambiguous" else "Team B"
        table = replace(table, rows=(*table.rows, (bad, "0", "0", "0" if failure == "ambiguous" else "-2", "0", "0", "")))
    source.read.side_effect = WebConnectionError("Unsupported export") if failure == "unavailable" else None
    source.read.return_value = table
    session = WebCounterCollection((MACHINE_TOTAL,), "fixture", WebAuthState.ADMIN, missing_subject_exports=("User",))
    reading = reader(session, source).read(HOST, model="C750i", serial="S1")
    assert reading.counters == (MACHINE_TOTAL,)
    assert reading.warnings


def test_direct_directory_rejection_does_not_request_an_export():
    connector = AuthenticatedWebConnectionCounterConnector()
    session = Mock()
    session.post_json.return_value = {"MFP":{"Result":{"ResultInfo":"Nack"}}}
    common = {"MFP":{"AuthSetting":{"AuthMode":{"AuthType":"Device"},"TrackMode":{"TrackType":"None"}}}}
    possible = []
    _, warnings = connector._collect_attributed(session, common, possible)
    assert warnings and possible == []
    session.post_json.return_value = {"MFP":{"Result":{"ResultInfo":"Ack"}}}
    connector._collect_attributed(session, common, possible)
    assert possible == ["User"]


def test_same_model_replacement_refreshes_names_and_rejects_old_export():
    unnamed = replace(MACHINE_TOTAL, canonical_field="counter.user.total.total", subject_type="user", subject_id="1")
    result = WebCounterCollection((MACHINE_TOTAL, unnamed), "fixture", WebAuthState.ADMIN)
    source = Mock()
    def directory(serial):
        return export(serial, name=f"Team {serial}", id_heading="User ID", sid="1")
    source.read.side_effect = [directory("A"), directory("A"), directory("B")]
    meter = reader(result, source)
    def read_name(serial):
        return meter.read(HOST, model="C750i", serial=serial).counters[1].subject_name
    assert read_name("A") == read_name("A") == "Team A"
    assert not read_name("B")
    assert read_name("B") == "Team B"
    assert source.read.call_count == 3


@pytest.mark.parametrize(("encoding", "delimiter"), [("utf-16-le", "\t"), ("utf-16-be", ";"), ("utf-8-sig", ",")])
def test_headers_survive_encoding_and_delimiter_variants(encoding, delimiter):
    raw = delimiter.join(("Serial No.", "S1")) + "\r\n"
    raw += delimiter.join(("User Name", "Total Counter", "User ID")) + "\r\n"
    raw += delimiter.join(("ฝ่ายบัญชี", "25", "021")) + "\r\n"
    table = parse_meter_export(raw.encode(encoding), "User")
    assert subject_name_map(table) == {"021": "ฝ่ายบัญชี"}
    counter, = subject_export_counters(table, "S1")
    assert (counter.subject_id, counter.subject_name, counter.count) == ("021", "ฝ่ายบัญชี", 25)


def test_flat_japanese_export_uses_named_totals_only():
    text = ("Serial No.,S1\nAccount Name,Account ID,Total,Print Total,Copy Total,Scans,Print Large\n"
            "経理課,041,20,17,3,0,5\n")
    table = parse_meter_export(text.encode("cp932"), "Track")
    counts = {c.canonical_field: (c.subject_name, c.count) for c in subject_export_counters(table, "S1")}
    assert counts == {f"counter.account.{field}": ("経理課", n) for field, n in (
        ("total.total", 20), ("print.total", 17), ("copy.total", 3), ("scan_fax.scan_total", 0))}


def test_track_uses_total_scans_not_large_size_scans():
    text = ("Serial No.,S1\nAccount Name,Printer,Scan / Fax,,\n,Total,Total,Large Size,\n"
            ",Total,Scans,Scans,Fax TX\nBlue,11,8,2,1\n")
    counts = subject_export_counters(parse_meter_export(text.encode(), "Track"), "S1")
    assert [(c.canonical_field, c.count) for c in counts] == [
        ("counter.account.print.total", 11), ("counter.account.scan_fax.scan_total", 8)]
    with pytest.raises(ValueError, match="Ambiguous"):
        subject_export_counters(parse_meter_export(text.replace("Large Size", "Total").encode(), "Track"), "S1")


def test_grouped_export_locates_total_after_monochrome_component():
    text = ("Serial No.,S1\nUser Name,Total Counter,,,Printer,,\n,Total,,,Total,,\n"
            ",Black,Total,Color,Black,Total,Color\nAlice,10,30,20,4,11,7\n")
    counts = subject_export_counters(parse_meter_export(text.encode(), "User"), "S1")
    assert [(c.canonical_field, c.count) for c in counts] == [
        ("counter.user.total.total", 30), ("counter.user.print.total", 11)]


def test_legacy_redirect_is_distinct_from_invalid_html():
    landing = b"""<html><script>location.replace('/wcd/index.html?access=abc')</script></html>"""
    with pytest.raises(WebConnectionError) as caught:
        LegacyWebConnectionCounterConnector.parse_xml(landing)
    assert caught.value.diagnostic_code == "web_session_redirect"
    assert "abc" not in str(caught.value)


def test_legacy_html_response_is_reported_as_a_missing_web_meter():
    landing = b'<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN"><HTML><BODY></BODY></HTML>'
    with pytest.raises(WebConnectionError, match="HTML") as caught:
        LegacyWebConnectionCounterConnector.parse_xml(landing)
    assert caught.value.diagnostic_code == "response_invalid"


def test_partial_export_preserves_measured_zero_and_omits_unavailable_counts():
    text = "Serial No.,S1\nUser Name,Total,Print,Copy,Scan\nA,10,0,-,N/A\nB,,—,2,3\n"
    counts = subject_export_counters(parse_meter_export(text.encode(), "User"), "S1")
    assert [(c.subject_name, c.canonical_field, c.count) for c in counts] == [
        ("A", "counter.user.total.total", 10), ("A", "counter.user.print.total", 0),
        ("B", "counter.user.copy.total", 2), ("B", "counter.user.scan_fax.scan_total", 3)]


def test_missing_live_serial_keeps_direct_ids_without_attaching_export():
    unnamed = replace(MACHINE_TOTAL, canonical_field="counter.user.total.total", subject_type="user", subject_id="1")
    result = WebCounterCollection((MACHINE_TOTAL, unnamed), "fixture", WebAuthState.ADMIN,
                                  missing_subject_exports=("Track",))
    source = Mock()
    read = reader(result, source).read(HOST, model="C450i", serial="")
    assert read.counters == result.counters and read.warnings
    source.read.assert_not_called()


def test_setup_uses_detected_model_serial_and_tls_for_export(monkeypatch):
    from komi_snmp_profiler.meter_export import MeterCountExportConnector
    from services.device_config import DeviceConfig
    from services.snmp_probe import SnmpProbeResult, SnmpTotalProbe
    from ui.setup.workers import DeviceTestWorker

    model = "KONICA MINOLTA bizhub 950i"
    pin = "ab" * 32
    device = DeviceConfig(0, "Office", HOST, password="fixture", model="Old machine", serial="REPLACED",
                          tls_mode="fingerprint", tls_fingerprint=pin)
    monkeypatch.setattr(SnmpTotalProbe, "read", lambda probe, host: SnmpProbeResult(100, model, "S1"))

    # A replacement at the same IP needs confirmation before using its Web account.
    previous = Mock(side_effect=AssertionError("Old credentials must not reach a replacement printer"))
    monkeypatch.setattr(AuthenticatedWebConnectionCounterConnector, "collect_with_credential", previous)
    changed = DeviceTestWorker([device])._test(device)
    previous.assert_not_called()
    assert changed["identity_changed"] and not changed["web_ok"] and changed["serial"] == "S1"
    assert changed["model"] == model and changed["tls_fingerprint"] == pin
    device = replace(device, serial=changed["serial"], password="fixture-confirmed")

    def read_counters(connector, host, credential):
        assert credential.password == "fixture-confirmed"
        assert host == HOST and connector.read_user_registration and connector.mono_950i_model == model
        assert connector.tls_policy.fingerprint_sha256 == pin
        return WebCounterCollection((MACHINE_TOTAL,), "fixture", WebAuthState.ADMIN, missing_subject_exports=("User",))

    def read_export(connector, host, credential, kind):
        assert host == HOST and kind == "User" and connector.tls_policy.fingerprint_sha256 == pin
        return export(id_heading="User ID", sid="017")

    monkeypatch.setattr(AuthenticatedWebConnectionCounterConnector, "collect_with_credential", read_counters)
    monkeypatch.setattr(MeterCountExportConnector, "collect", read_export)
    result = DeviceTestWorker([device])._test(device)
    assert result["web_ok"] and result["serial"] == "S1", result["error"]
    assert any(c.subject_id == "017" and c.count == 12 for c in result["meter_reading"].counters)


def test_replayed_poll_saves_recovered_accounts_without_recounting(tmp_path):
    from PyQt6.QtWidgets import QApplication

    import database
    from services.background_polling import BackgroundPollingCoordinator
    from services.daily_cache import DailyCacheStore
    from services.device_config import DeviceConfig, DeviceConfigRepository
    from services.runtime_snapshots import runtime_snapshots
    from services.snmp_probe import SnmpProbeResult, SnmpTotalProbe
    from services.subject_history import SubjectDailyCacheStore
    from services.web_observations import WebObservationStore

    app = QApplication.instance() or QApplication([])
    original = database.get_db_path()
    database.set_db_path(tmp_path / "meter.db")
    coordinator = None
    try:
        database.init_db()
        device = DeviceConfig(0, "MFP", HOST, model="bizhub C450i", serial="S1")
        repository = DeviceConfigRepository(SessionCredentialStore())
        repository.replace_all([device])
        source = Mock()
        source.read.return_value = export(kind="Track", id_heading="Account ID", sid="007")
        result = WebCounterCollection((MACHINE_TOTAL,), "fixture", WebAuthState.ADMIN, missing_subject_exports=("Track",))
        probe = SnmpProbeResult(100, device.model, device.serial, total_oid=SnmpTotalProbe.PRIMARY_TOTAL_OID,
                                total_candidates=((SnmpTotalProbe.PRIMARY_TOTAL_OID, 100),))
        coordinator = BackgroundPollingCoordinator(repository, reader=reader(result, source),
            probe=SimpleNamespace(read=lambda host: probe), cache=DailyCacheStore(tmp_path / "cache"),
            subject_cache=SubjectDailyCacheStore(tmp_path / "accounts"))
        for _ in range(2):
            assert coordinator._poll_device(repository.get(0), force_web=True)
        app.processEvents()
        runtime_snapshots.clear()
        saved = WebObservationStore().latest_subject_reading(0, device.serial, HOST)
        counts = {c.canonical_field: c.count for c in saved.counters}
        assert counts["counter.account.print.total"] == 10
        assert all(c.subject_id == "007" and c.subject_name == "Team A" for c in saved.counters)
        day = datetime.fromisoformat(saved.collected_at).astimezone().date()
        account = coordinator.subject_cache.load(0, day)["subjects"]["account:007"]
        assert (account["latest_total"], account["delta_total"]) == (12, 0)
    finally:
        if coordinator is not None:
            coordinator.stop(wait=True)
        runtime_snapshots.clear()
        database.set_db_path(original)
