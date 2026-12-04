from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import ssl
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest

from test_peer_https import context, make_certificates


@pytest.fixture(scope="module")
def identities(tmp_path_factory):
    return make_certificates(tmp_path_factory.mktemp("roaming-pki"), ("primary", "standby", "authority", "unknown"))


@pytest.fixture
def provisioned(tmp_path, monkeypatch, identities):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "tools" / "lab"))
    from roaming_authority import initialize
    from services.device_config import DeviceConfig, DeviceConfigRepository
    from services.reader_jobs import ReadScope
    from services.slot_epoch_store import SlotEpochStore
    from services.web_observations import WebObservationStore

    baseline = sample("baseline")
    serial, printer = "FIXTURE-ROAM", "Synthetic printer"
    DeviceConfigRepository().replace_all([DeviceConfig(0, printer, baseline.host, serial=serial)])
    anchor = WebObservationStore().record(0, baseline, serial=serial, printer_name=printer,
                                          at=datetime.fromisoformat(baseline.collected_at))
    epochs = SlotEpochStore()
    epoch = epochs.confirm(epochs.preview(0, anchor["id"], operation="initial", actor="lab",
                                          reason="Synthetic meter opening"))
    scope = ReadScope("fixture-company", 0, serial, "fixture-settings", epoch)

    directory = tmp_path / "authority"
    initialize(directory)
    approved = {identities[m]["fingerprint"]: m for m in ("primary", "standby")}
    target = {"host": baseline.host, "printer_name": printer,
              "origins": {member: str(uuid4()) for member in approved.values()}}
    return directory, scope, approved, {scope.document(): target}


@pytest.fixture
def lab(provisioned, identities):
    from roaming_authority import open_authority
    from roaming_mtls import endpoint

    directory, scope, approved, targets = provisioned
    with open_authority(directory, [(member, scope.document()) for member in approved.values()],
                        web_targets=targets) as authority:
        with endpoint(authority, context(identities, "authority", server=True), approved) as origin:
            yield authority, origin, scope, approved


def tls(identities, member):
    return {k: v for k, v in identities[member].items() if k != "fingerprint"}


def sample(key):
    from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue

    zone = timezone(timedelta(hours=7))
    day, hour, minute, indigo, saffron = {
        "baseline": (18, 23, 50, 100, 400),
        "first": (18, 23, 55, 102, 401),
        "second": (19, 0, 5, 103, 407),
    }[key]
    at = datetime(2026, 9, day, hour, minute, tzinfo=zone)
    counters = [WebCounterValue("counter.total.total", "Total", indigo + saffron,
                                "Total", "fixture.device.total")]
    accounts = [("001", "Fixture Indigo", indigo), ("007", "Fixture Saffron", saffron)]
    # A standby can enumerate the same accounts in a different row order.
    if key == "second":
        accounts.reverse()
    for identity, name, count in accounts:
        counters.append(WebCounterValue("counter.account.total.total", "Total", count, "Account Track",
                                        f"fixture.account.{identity}.total", subject_type="account",
                                        subject_id=identity, subject_name=name))
    return MeterReading("192.0.2.10", at.isoformat(), tuple(counters), "fixture", WebAuthState.ADMIN)


def check_report_and_workbook(path):
    from openpyxl import load_workbook
    from database import report_read_database
    from services.device_config import DeviceConfigRepository
    from services.raw_counter_history import load_raw_counter_history
    from services.report_export_job import export_report_selection
    from services.report_snapshot import load_report_snapshot

    expected = {("Fixture Indigo", "001"): 3, ("Fixture Saffron", "007"): 7}
    start, end = date(2026, 9, 18), date(2026, 9, 19)
    snapshot = load_report_snapshot(1, (start.isoformat(), end.isoformat()), cache=None, subject_cache=None,
                                    repository=DeviceConfigRepository(), cancelled=Event(), database_path=path)
    with report_read_database(path):
        details = [r for r in load_raw_counter_history([0], period_start=start, period_end=end)
                   if r.canonical_field == "counter.account.total.total"]
    assert len(details) == 4
    assert {(r.record_date, r.subject_id, r.subject_name): r.delta_value for r in details} == {
        (start, "001", "Fixture Indigo"): 2, (end, "001", "Fixture Indigo"): 1,
        (start, "007", "Fixture Saffron"): 1, (end, "007", "Fixture Saffron"): 6,
    }
    subjects = snapshot.data["subjects"]
    assert len(subjects) == len(expected)
    assert {(s.subject_name, s.subject_id): s.period_usage for s in subjects} == expected
    model = snapshot.data["prepared_models"]["users"]
    assert len(model) == len(expected)
    assert {(r["name"], r["type"], r["usage"]) for r in model} == {
        (name, "account", amount) for (name, _), amount in expected.items()}
    workbook = export_report_selection(path.with_suffix(".xlsx"), start, end, database_path=path,
                                       devices=snapshot.data["devices"], sections=("users", "daily"),
                                       language="en", cancelled=Event(), progress=lambda *_: None)
    with closing(load_workbook(workbook, data_only=True)) as book:
        rows = list(book["Users"].iter_rows(min_row=5, values_only=True))
        assert len(rows) == len(expected)
        assert {(r[0], r[1], r[2], r[-2]) for r in rows} == {
            (name, "account", identity, amount) for (name, identity), amount in expected.items()}
        # The device total must conserve both account deltas after deduplication.
        daily = list(book["Daily usage"].iter_rows(min_row=5, values_only=True))
        assert book["Daily usage"].cell(4, book["Daily usage"].max_column - 1).value == "Pages"
        assert [(row[0].date(), row[-2]) for row in daily] == [(start, 3), (end, 7)]


def collect_after_fenced_check(origin, tls_config, pin, scope, done, ready):
    from roaming_fencing import Fenced
    from roaming_mtls import collect, connect, poll
    try:
        poll(connect(origin, tls_config, pin), "acquire", scope=scope, ttl=1)
    except Fenced:
        ready.set()
    else:
        raise AssertionError("standby acquired while the original writer was active")
    collect(origin, tls_config, pin, scope, sample, done, ttl=1, interval=0.05)


def wait_sample(authority, scope, key):
    deadline = monotonic() + 12
    while monotonic() < deadline:
        row = authority.request(None, {"op": "inspect"})["work"][scope][key]
        if row is not None:
            return row
        sleep(0.04)
    pytest.fail("no committed reading within the takeover budget")


@pytest.mark.parametrize("first,second", [("primary", "standby"), ("standby", "primary")])
def test_automatic_takeover_over_real_mutual_tls(lab, identities, first, second, tmp_path):
    from roaming_cluster_lab import stop
    from roaming_mtls import collect, connect
    from roaming_projection import replay
    from services.peer_web_view import latest_shared_views
    from services.web_observations import WebObservationStore
    from database import get_db_path

    authority, origin, definition, _ = lab
    scope = definition.document()
    ctx = get_context("spawn")
    signals = []
    pin = identities["authority"]["fingerprint"]
    workers = []
    try:
        for member in (first, second):
            done = ctx.Event()
            signals.append(done)
            args = (origin, tls(identities, member), pin, scope)
            if member == first:
                worker = ctx.Process(target=collect, args=(*args, sample, done),
                                     kwargs={"ttl": 1, "interval": 0.05})
            else:
                ready = ctx.Event()
                worker = ctx.Process(target=collect_after_fenced_check, args=(*args, done, ready))
            worker.start()
            workers.append(worker)
            if member == first:
                authority.request(None, {"op": "schedule", "scope": scope, "id": "first"})
                assert wait_sample(authority, scope, "first")[2] == first
            else:
                assert ready.wait(10), "standby did not observe the live writer's fence"
        # The test terminates the owner. The other collector must take over
        # via its own polling loop with no promote/reassign command.
        stop(workers[0])
        authority.request(None, {"op": "schedule", "scope": scope, "id": "second"})
        assert wait_sample(authority, scope, "second")[2] == second
        assert len(authority.request(None, {"op": "inspect"})["work"][scope]) == 2
        for member in (first, second):
            path = tmp_path / (member + ".db")
            with closing(sqlite3.connect(get_db_path())) as base, closing(sqlite3.connect(path)) as dest:
                base.backup(dest)
            store = WebObservationStore(path)
            client = connect(origin, tls(identities, member), pin)
            assert replay(client, definition, store) == replay(client, definition, store) == 2
            events = store.page()["events"]
            assert len(events) == 3  # Reviewed baseline and two accepted readings
            assert [e["payload"]["reading"]["collected_at"] for e in events[-2:]] == [
                sample(key).collected_at for key in ("first", "second")]
            assert latest_shared_views(path)[0]["reading"] == sample("second")
            check_report_and_workbook(path)
    finally:
        for worker, signal in zip(workers, signals):
            if worker.is_alive():
                signal.set()
            worker.join(3)
            stop(worker)


def test_tls_peer_identity_scope_and_revocation_at_ingress(lab, identities):
    from roaming_mtls import connect, poll

    authority, origin, definition, approved = lab
    scope = definition.document()
    pin = identities["authority"]["fingerprint"]
    primary = connect(origin, tls(identities, "primary"), pin)
    standby = connect(origin, tls(identities, "standby"), pin)
    rogue = connect(origin, tls(identities, "unknown"), pin)
    authority.request(None, {"op": "schedule", "scope": scope, "id": "first"})
    with pytest.raises(PermissionError):
        poll(rogue, "acquire", scope=scope, ttl=30)
    with pytest.raises(PermissionError):
        poll(primary, "acquire", member="standby", scope=scope, ttl=30)
    with pytest.raises(PermissionError):
        poll(primary, "acquire", scope=scope + "-foreign", ttl=30)
    with pytest.raises(PermissionError):
        poll(connect(origin, tls(identities, "primary"), identities["standby"]["fingerprint"]),
             "acquire", scope=scope, ttl=30)
    with pytest.raises(ssl.SSLCertVerificationError):
        poll(connect(origin.replace("127.0.0.1", "localhost"), tls(identities, "primary"), pin),
             "acquire", scope=scope, ttl=30)
    old = poll(primary, "acquire", scope=scope, ttl=30)
    with pytest.raises(PermissionError):
        poll(standby, "publish", lease=old, id="first", reading=sample("first").to_dict())
    del approved[identities["primary"]["fingerprint"]]
    with pytest.raises(PermissionError):
        poll(primary, "publish", lease=old, id="first", reading=sample("first").to_dict())
    assert authority.request(None, {"op": "inspect"})["work"][scope] == {"first": None}


def test_full_observation_survives_authority_restart(provisioned, identities):
    from roaming_authority import open_authority
    from roaming_fencing import Fenced
    from roaming_mtls import connect, endpoint, poll

    directory, definition, approved, targets = provisioned
    scope = definition.document()
    members = [(member, scope) for member in approved.values()]
    with open_authority(directory, members, web_targets=targets) as authority:
        with endpoint(authority, context(identities, "authority", server=True), approved) as origin:
            primary = connect(origin, tls(identities, "primary"), identities["authority"]["fingerprint"])
            authority.request(None, {"op": "schedule", "scope": scope, "id": "first"})
            grant = poll(primary, "acquire", scope=scope, ttl=30)
            receipt = poll(primary, "publish", lease=grant, id="first", reading=sample("first").to_dict())
            original = poll(primary, "page", scope=scope, after=0)["event"]
    evidence = original["payload"]["reading"]
    with open_authority(directory, members, web_targets=targets) as reopened:
        with pytest.raises(Fenced):
            reopened.request("primary", {"op": "publish", "lease": grant, "id": "first", "reading": evidence})
        fresh = reopened.request("standby", {"op": "acquire", "scope": scope, "ttl": 30})
        retained = reopened.request("standby", {"op": "publish", "lease": fresh, "id": "first",
                                               "reading": original["payload"]["reading"]})
        assert list(retained) == receipt
        changed = {**original["payload"]["reading"], "collected_at": sample("second").collected_at}
        with pytest.raises(Fenced):
            reopened.request("standby", {"op": "publish", "lease": fresh, "id": "first", "reading": changed})
        assert reopened.request("standby", {"op": "page", "scope": scope, "after": 0}) == {"event": original}
        assert reopened.request("standby", {"op": "page", "scope": scope, "after": 1}) == {"event": None}
