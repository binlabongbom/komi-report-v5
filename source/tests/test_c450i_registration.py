"""C450i Web Connection template 003_002_TRA000. Offline, synthetic replies."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from komi_snmp_profiler.connectors import AuthenticatedWebConnectionCounterConnector as Admin
from komi_snmp_profiler.connectors import (
    ReadOnlyWebConnectionSession,
    WebConnectionError,
)
from komi_snmp_profiler.credential_store import AdminCredential
from komi_snmp_profiler.meter import MeterReader

REGISTER = "api/AppReqGetTrackSetting"
ACCOUNTS = "api/AppReqGetTrackCounterInfo"
TOTAL = "api/AppReqGetCounterInfo/_Total"


def directory(*rows):
    return {"MFP": {"Result": {"ResultInfo": "Ack"}, "TrackList": {
        "ArraySize": str(len(rows)), "Track": [
            {"TrackID": sid, "TrackName": name, "Password": "private-fixture"} for sid, name in rows]}}}


def session(reply, max_track=50, track_mode="On", direct=""):
    s = Mock(spec=ReadOnlyWebConnectionSession)
    s.get.return_value = {"MFP": {"LoginMode": "Admin", "MaxTrack": max_track, "Token": "test-only",
                                  "AuthSetting": {"TrackMode": {"TrackType": track_mode}}}}
    def post(path, body):
        if path == TOTAL:
            return {"MFP": {"Result": {"ResultInfo": "Ack"}, "UserCounterInfo": {
                "TotalCounterList": {"Counter": [{"Type": "Total", "Count": "123"}]}}}}
        if path == REGISTER:
            if isinstance(reply, Exception):
                raise reply
            return reply.pop(0) if isinstance(reply, list) else reply
        assert path == ACCOUNTS
        return {"MFP": {"TrackCounterList": {"TrackCounter": [
            {"TrackID": sid, "TrackName": direct if sid == "1" else "",
             "TotalCounterList": {"Counter": [{"Type": "Total", "Count": "7"}]}}
            for sid in ("1", "2", "9", "51")]}}}
    s.post_json.side_effect = post
    return s


def read(s):
    obj = Admin(read_track_registration=True, session_factory=lambda *a, **kw: s)
    result = obj.collect_with_credential("192.0.2.5", AdminCredential(password="fixture-only"))
    assert s.prepare_admin_login.call_count == 1
    assert [c.args[0] for c in s.post_session_form.call_args_list] == ["login.cgi", "a_user.cgi"]
    assert "private-fixture" not in repr(result) and "test-only" not in repr(result)
    assert [c.count for c in result.counters] == [123, 7, 7, 7, 7]
    return {c.subject_id: c.subject_name for c in result.counters if c.subject_id}


def test_c450i_registration_precedes_account_totals_in_the_same_session():
    s = session(directory((9, "Blue"), ("1", "001"), ("2", "1")))
    assert read(s) == {"1": "001", "2": "1", "9": "Blue", "51": ""}
    assert [c.args[0] for c in s.post_json.call_args_list] == [TOTAL, REGISTER, ACCOUNTS]
    assert s.post_json.call_args_list[1].args[1] == {"TrackListCondition": {
        "TrackType": "Private", "ObtainCondition": {"Type": "IndexList", "IndexRange": {"Start": 1, "End": 50}},
        "BackUp": "false"}, "Token": "test-only"}
    assert REGISTER in ReadOnlyWebConnectionSession.JSON_POST_PATHS


def test_roster_pagination_uses_actual_ids_not_ordinals():
    first = directory(*[(str(i), f"test-{i}") for i in range(50, 0, -1)])
    s = session([first, directory(("51", "Another"))], max_track=100)
    assert read(s)["51"] == "Another"
    assert s.post_json.call_args_list[2].args[1]["TrackListCondition"]["ObtainCondition"]["IndexRange"] == {
        "Start": 51, "End": 100}


@pytest.mark.parametrize("bad", [
    WebConnectionError("private-fixture"), {"MFP": {"Result": {"ResultInfo": "Nack"}}},
    directory(("1", "One"), ("1", "Duplicate")), directory(("51", "Outside")),
    directory(("1", "")), directory(("2", None)), directory(("001", "Leading")),
    {"MFP": {"Result": {"ResultInfo": "Ack"}, "TrackList": {"ArraySize": "1", "Track": []}}},
])
def test_unknown_registration_does_not_lose_counters_or_reuse_a_name(bad):
    assert not any(read(session(bad)).values())


def test_counter_conflict_and_password_mode():
    assert read(session(directory(("1", "Stale")), direct="Fresh"))["1"] == "Fresh"
    s = session(directory(("1", "Ignored")), track_mode="Password")
    assert read(s)["1"] == ""
    assert [c.args[0] for c in s.post_json.call_args_list] == [TOTAL, ACCOUNTS]


@pytest.mark.parametrize("model,expected", [("bizhub C450i", True), ("C450i", True), ("bizhub 950i", False)])
def test_reader_entry(monkeypatch, model, expected):
    s = session(directory(("1", "Current")))
    import komi_snmp_profiler.meter as meter
    monkeypatch.setattr(meter, "AuthenticatedWebConnectionCounterConnector",
                        lambda **kw: Admin(session_factory=lambda *a, **k: s, **kw))
    store = SimpleNamespace(load=lambda host: AdminCredential(password="fixture-only"))
    reading = MeterReader(store).read("192.0.2.5", model=model, serial="TEST")
    assert (REGISTER in [c.args[0] for c in s.post_json.call_args_list]) == expected
    if expected:
        row = next(c for c in reading.counters if c.subject_id == "1")
        assert (row.subject_name, row.subject_name_source) == ("Current", "registration")


def test_directory_returns_after_id_only_prints_on_both_reports(tmp_path):
    from contextlib import closing

    import test_group_calendar_peers as peers
    from openpyxl import load_workbook

    import database

    current = read(session(directory(("1", "Current"))))["1"]
    paths = peers._pair(tmp_path, readers="ABAAB", names=["", "", "", current, current],
                        minutes=(510, 520, 530, 540, 550), steps=(0, 1, 2, 2, 3), account_print=True)
    for path in paths:
        database.set_db_path(path)
        summary, users = peers._http(peers.FEB)
        assert summary["totals"]["usage"] == 3
        user, = users
        assert (user["subject_name"], user["usage"], user["latest_total"]) == ("Current", 3, 8)
        row, = peers._desktop_users(peers.FEB)
        assert (row["name"], row["usage"], row["review"]) == ("Current", 3, True)
        book = tmp_path / f"{path.stem}-directory.xlsx"
        peers._export(book, peers.FEB, peers.FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            account, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert (account[0], account[-3], account[-2]) == ("Current", None, 3)


def test_directory_looks_up_exact_names_and_ids_without_using_row_position():
    from komi_snmp_profiler.models import WebCounterValue

    def counter(sid, label):
        return WebCounterValue("counter.account.print.total", "Print", 7, "Track", "test",
                               subject_type="account", subject_id=sid, subject_name=label,
                               subject_name_source="counter" if label else None)

    rows = [counter(None, "001"), counter(None, "1"), counter("11", ""),
            counter(None, "team"), counter(None, "Other")]
    for mapping in ({"11": "Team", "7": "1", "12": "001"}, {"12": "001", "11": "Team", "7": "1"}):
        result = Admin._attach_track_names(rows, mapping)
        assert [(r.subject_id, r.subject_name) for r in result] == [
            ("12", "001"), ("7", "1"), ("11", "Team"), (None, "team"), (None, "Other")]
        assert [r.count for r in result] == [7] * 5
    assert Admin._attach_track_names(rows, {"3": "001", "4": "001"}) == rows
    conflict = [counter("2", "Old"), counter(None, "New")]
    assert Admin._attach_track_names(conflict, {"2": "New"}) == conflict


def test_name_only_track_export_uses_only_same_read_directory_and_matching_serial():
    import test_meter_coverage as coverage

    from komi_snmp_profiler.connectors import WebCounterCollection
    from komi_snmp_profiler.models import WebAuthState

    source = Mock()
    result = WebCounterCollection((coverage.MACHINE_TOTAL,), "fixture", WebAuthState.ADMIN,
                                  missing_subject_exports=("Track",), track_directory=(("7", "001"), ("8", "1")))
    reader = coverage.reader(result, source)
    source.read.return_value = coverage.export(kind="Track", name="001")
    reading = reader.read(coverage.HOST, model="C450i", serial="S1")
    assert len(reading.counters) == 5
    assert {(r.subject_id, r.subject_name) for r in reading.counters[1:]} == {("7", "001")}
    assert reader.read(coverage.HOST, model="C450i", serial="S2").counters == (coverage.MACHINE_TOTAL,)


@pytest.fixture
def registered_peers(monkeypatch):
    from dataclasses import replace

    import test_group_calendar_peers as peers

    make_reading = peers._reading

    def registered_reading(*args, **kwargs):
        label = kwargs.pop("name")
        value = make_reading(*args, name="", **kwargs)
        if not label:
            return value
        return replace(value, counters=tuple(Admin._attach_track_names(value.counters, {"1": label})))

    monkeypatch.setattr(peers, "_reading", registered_reading)
    return peers


@pytest.mark.parametrize("label", ["Current", "001"])
def test_roster_after_missing_labels_does_not_block_or_lose_id_prints(tmp_path, registered_peers, label):
    from contextlib import closing

    from openpyxl import load_workbook

    import database

    peers = registered_peers
    paths = peers._pair(tmp_path, readers="ABAAB", names=["", "", "", label, label],
                        minutes=(510, 520, 530, 540, 550), steps=(0, 1, 2, 3, 3), account_print=True)
    for path in paths:
        database.set_db_path(path)
        summary, users = peers._http(peers.FEB)
        assert summary["totals"]["usage"] == 3
        user, = users
        assert (user["subject_name"], user["usage"], user["latest_total"]) == (label, 3, 8)
        row, = peers._desktop_users(peers.FEB)
        assert (row["name"], row["usage"], row["review"]) == (label, 3, True)
        book = tmp_path / f"{path.stem}-registered.xlsx"
        peers._export(book, peers.FEB, peers.FEB)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            account, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert (account[0], account[-3], account[-2]) == (label, None, 3)


def test_new_directory_does_not_assign_yesterdays_missing_read_to_a_name(tmp_path, registered_peers):
    from datetime import date

    import database

    peers = registered_peers
    day = date(2026, 12, 28)
    paths = peers._pair(tmp_path, day=day, readers="AABBBBBA", names=[""] * 7 + ["Current"],
                        minutes=(-3*1440+620, -3*1440+700, -2*1440+660, -2*1440+694,
                                 -2*1440+970, 509, 537, 540),
                        aggregate_only=(0,), steps=(0, 0, 0, 1, 1, 2, 3, 3))
    for path in paths:
        database.set_db_path(path)
        for start, pages in ((day, 1), (day.replace(day=1), 3)):
            summary, users = peers._http(start, day)
            assert summary["totals"]["usage"] == pages
            user, = users
            assert user["subject_name"] == "Current" and user["latest_total"] == 8
            assert user["needs_review"] and not user["usage_available"]
        with database._open(commit=False) as conn:
            assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()


def test_registered_last_read_is_the_next_days_opening_after_handoff(tmp_path, registered_peers):
    import database

    peers = registered_peers
    paths = peers._pair(tmp_path, readers="AABA", names=["", "Current", "Current", "Current"],
                        minutes=(380, 400, 430, 440), steps=(0, 1, 2, 3), account_print=True)
    for path in paths:
        database.set_db_path(path)
        summary, users = peers._http(peers.FEB)
        assert summary["totals"]["usage"] == 2
        user, = users
        assert (user["subject_name"], user["latest_total"], user["usage"]) == ("Current", 8, 2)


@pytest.mark.parametrize("new_name", ["Current", "001"])
def test_registered_rename_does_not_discard_proved_days_when_range_extends(tmp_path, registered_peers, new_name):
    from contextlib import closing
    from datetime import timedelta

    from openpyxl import load_workbook

    import database

    peers = registered_peers
    start = peers.FEB
    middle, end = start + timedelta(days=1), start + timedelta(days=2)
    paths = peers._pair(tmp_path, readers="AAABBBA", account_print=True,
                        names=["Old", "Old", "", "", new_name, new_name, new_name],
                        minutes=(510, 520, 1950, 1960, 1970, 3390, 3400), steps=(0, 5, 5, 8, 8, 9, 10))
    for path in paths:
        database.set_db_path(path)
        for first, last, label, amount in ((start, start, "Old", 5), (start, middle, new_name, 8),
                                           (end, end, new_name, 2), (start, end, new_name, 10)):
            summary, users = peers._http(first, last)
            row, = users
            assert (row["subject_name"], row["usage"], summary["totals"]["usage"]) == (label, amount, amount)
        assert row["needs_review"] and row["latest_total"] == 15
        book = tmp_path / f"{path.stem}-period.xlsx"
        peers._export(book, start, end)
        with closing(load_workbook(book, read_only=True, data_only=True)) as wb:
            account, = wb.worksheets[1].iter_rows(min_row=5, values_only=True)
            assert (account[0], account[-3], account[-2]) == (new_name, None, 10)
        with database._open(commit=False) as conn:
            assert not conn.execute("SELECT 1 FROM billing_ledger").fetchone()


@pytest.mark.parametrize("fault", ["none", "gap", "unverified", "conflicting", "drop", "absent",
                                   "meter", "missing-print", "old-directory", "no-directory", "other-id"])
def test_track_continuity_requires_the_complete_same_id_run(fault):
    from datetime import UTC, datetime, timedelta

    from services.roaming_report import EpochHistory, read_neighbors, registered_account_runs

    start = datetime(2026, 1, 31, 21, tzinfo=UTC)
    times = [start + timedelta(hours=i) for i in range(4)]
    a, b, c, d = times
    names = {("1", t): value for t, value in zip(times, ["Old", "Old", "", "Current"], strict=True)}
    directory = {("1", d): "Current"}
    points = {}
    for part in ("print", "total"):
        points[f"counter.account.{part}.total", "account", "1"] = dict(zip(times, [1, 2, 3, 4], strict=True))
        points[f"counter.{part}.total", "", ""] = dict(zip(times, [100, 101, 102, 103], strict=True))
    channels = points["counter.account.print.bw", "account", "1"] = dict.fromkeys(times, 1)
    uncertain = frozenset()
    if fault == "gap":
        for field, kind, sid in list(points):
            if kind == "account":
                del points[field, kind, sid][c]
    elif fault == "unverified":
        uncertain = frozenset([c])
    elif fault == "conflicting":
        names["1", c] = None
    elif fault == "drop":
        channels[c] = 0
    elif fault == "absent":
        del names["1", c]
    elif fault == "meter":
        points["counter.print.total", "", ""][d] = 102
    elif fault == "missing-print":
        del points["counter.account.print.total", "account", "1"]
    elif fault == "old-directory":
        directory = {("1", a): "Old"}
    elif fault == "no-directory":
        directory = {}
    elif fault == "other-id":
        directory = {("2", d): "Current"}
    proof = EpochHistory(points, set(), {}, names, read_neighbors(times),
                         registration_labels=directory, uncertain_readings=uncertain)
    assert registered_account_runs(proof, UTC, a.date()) == {}
    assert registered_account_runs(proof, UTC, d.date()) == ({"1": (a, d)} if fault == "none" else {})


def test_registration_preview_requires_explicit_columns_and_same_read():
    from komi_snmp_profiler.meter_export import parse_meter_export
    from services.account_registration import match_registration
    text = ("Serial No.,TEST\nAccount Name,Total,Print,Copy\n"
            "001,7,4,3\n1,7,4,3\nOther,7,4,3\n")
    when = "2026-12-28T08:00:00+00:00"
    counters = [
        {"subject_type": "account", "subject_id": sid, "canonical_field": f"counter.account.{key}.total",
         "count": n, "subject_name": ""}
        for sid in ("1", "2", "3") for key, n in (("total", 7), ("print", 4), ("copy", 3))]
    event = {"serial": "TEST", "meter_epoch_id": "E", "slot": 0, "observed_at": when,
             "reading": {"counters": counters}}
    options = dict(slot=0, serial="TEST", epoch="E", registered_at=when, observation=event,
                   export=parse_meter_export(text.encode(), "Track"), downloaded_at=when)
    pairs = [("No.", "Account Name"), ("2", "001"), ("1", "1")]
    result = match_registration(pairs, **options)
    assert result.labels == {"1": ("1", 7), "2": ("001", 7)}
    record = SimpleNamespace(device_slot=0, subject_id="2", device_identity="serial:TEST",
                             device_serial_snapshot="TEST", subject_type="account", latest_total=7,
                             latest_at=when, epoch_id="E")
    assert result.label_for(record) == "001"
    for key, value in (("latest_at", "2026-12-28T07:59:59Z"), ("subject_type", "user"),
                       ("epoch_id", "REPLACED"), ("latest_total", 8), ("device_slot", 1),
                       ("device_serial_snapshot", "OTHER"), ("subject_id", "3")):
        assert result.label_for(SimpleNamespace(**{**vars(record), key: value})) is None
    for bad in (pairs[1:], pairs + [("1", "Other")], pairs + [("3", "001")]):
        with pytest.raises(ValueError):
            match_registration(bad, **options)
    for key, value in (("epoch", "DIFFERENT"), ("serial", "OTHER"),
                       ("downloaded_at", "2026-12-28T06:00:00Z"),
                       ("registered_at", "2026-12-29T08:00:00Z")):
        with pytest.raises(ValueError):
            match_registration(pairs, **{**options, key: value})
    counters[0]["count"] = 8
    counters[3]["subject_name"] = "conflict"
    assert not match_registration(pairs, **options).labels
