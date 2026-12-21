"""Synthetic package metadata and signed local approval. No real executable or printer."""

import hashlib
import io
import json
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event

import pytest
import test_reader_jobs
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_manual_peer_report import _reading
from test_peer_https import certificates  # noqa: F401
from test_peer_network import network  # noqa: F401,F811
from test_sidebar_updates import signed_package

import database
import web_api
from services import github_updates as gh
from services import update_service as updates
from services.device_config import DeviceConfigRepository
from services.report_export_job import export_report_selection
from services.web_observations import WebObservationStore
from tools import qa_prerelease as qa
from tools.private_windows_build import NAME, PATCH, SIGNER, TAG, VERSION
from tools.version_gate import assert_current_version_alignment

COMMIT = "b" * 40
DATA = b"not a Windows executable"


def sample(vmid):
    digest = hashlib.sha256(DATA).hexdigest()
    entry = dict(
        tag_name=TAG,
        target_commitish=COMMIT,
        prerelease=True,
        draft=False,
        assets=[dict(name=NAME, state="uploaded", digest="sha256:" + digest, size=len(DATA))],
        body="KOMI-SHA256-RSA: " + "abcd" * 128,
    )
    approval = dict(
        vmid=vmid,
        opt_in=True,
        reading_patch=PATCH,
        source_commit=COMMIT,
        publisher=SIGNER,
        tag=TAG,
        version=VERSION,
        artifact=NAME,
        bytes=len(DATA),
        artifact_sha256=digest,
        production_go=False,
        release_decision="HOLD",
    )
    return entry, approval


@pytest.mark.parametrize("vmid", [103, 105])
def test_github_qa_is_disjoint_from_stable(vmid, tmp_path, monkeypatch):
    row, record = sample(vmid)
    assert gh.latest_installer([row], "5.3.6") is None
    assert gh.latest_installer([dict(row, prerelease=False)], "5.3.6") is None

    def pick(rows, metadata=record):
        return qa.select(rows, metadata, current="5.3.6", commit=COMMIT, vmid=vmid)

    assert pick([]) is None
    item = pick([row])
    assert item.url == f"https://github.com/{gh.REPO}/releases/download/{TAG}/{NAME}"
    for patch in [
        dict(draft=True),
        dict(prerelease=False),
        dict(target_commitish="main"),
        dict(body=""),
        dict(assets=[]),
    ]:
        with pytest.raises(updates.UpdateBlocked):
            pick([dict(row, **patch)])
    for patch in [
        dict(opt_in=False),
        dict(vmid=111),
        dict(vmid=208 - vmid),
        dict(source_commit=PATCH),
        dict(bytes=0),
        dict(publisher="a" * 64),
        dict(artifact_sha256="0" * 64),
        dict(production_go=True),
    ]:
        with pytest.raises(updates.UpdateBlocked):
            pick([row], dict(record, **patch))
    with pytest.raises(updates.UpdateBlocked):
        qa.select([row], record, current=VERSION, commit=COMMIT, vmid=vmid)
    monkeypatch.setattr(gh, "_open", lambda url: io.BytesIO(b"!" * len(DATA)))
    with pytest.raises(updates.UpdateBlocked, match="artifact_digest_mismatch"):
        gh._download(item, tmp_path / NAME, lambda: False)
    assert not (tmp_path / NAME).exists()


def test_local_signed_fixture_rejects_bad_approval_and_unsigned_executable(tmp_path):
    policy = signed_package(tmp_path, VERSION)
    manager = updates.UpdateManager(Path(database.get_db_path()), policy, current="5.3.6")
    with pytest.raises(updates.UpdateBlocked, match="publisher_unavailable|untrusted_publisher"):
        manager.prepare()
    assert not manager.ready.exists()
    doc = json.loads(policy.manifest.read_bytes())
    doc["release"]["source_commit"] = "f" * 40
    policy.manifest.write_text(json.dumps(doc))
    with pytest.raises(updates.UpdateBlocked, match="invalid_approval"):
        manager.prepare()
    assert not manager.ready.exists()


def test_private_build_retains_version_and_contract_checks():
    assert_current_version_alignment()
    assert VERSION == "5.3.8"
    assert updates.TRUSTED_POLICY_SHA256 is None


# End-to-end rehearsal across local TLS peers. Only the metadata, printer and
# readiness during installation are synthetic. No process or VM is restarted.
def meter(at, total, at1, at2):
    sample_reading = _reading(at, total, at1, at2, name="AT1")
    return replace(
        sample_reading,
        counters=tuple(
            replace(c, subject_name="AT2") if c.subject_name == "green" else c for c in sample_reading.counters
        ),
    )


@pytest.fixture
def friday(monkeypatch):
    start = datetime(2027, 1, 29, 22, tzinfo=timezone(timedelta(hours=7)))

    class Anchor(WebObservationStore):
        def record(self, slot, reading, **kwargs):
            return super().record(slot, reading, at=start, **kwargs)

    monkeypatch.setattr(test_reader_jobs, "WebObservationStore", Anchor)
    monkeypatch.setattr(test_reader_jobs, "_reading", lambda *args, **kwargs: meter(start, 2600, 1600, 1000))
    return start


def test_weekend_rolling_rehearsal(friday, network, tmp_path, monkeypatch):  # noqa: F811
    nodes, _, _, ready = network
    first = friday + timedelta(hours=58)
    calls = []
    stamp = [first]
    for node in nodes.values():
        node.maintenance.started_at = friday
        node.maintenance.wall = lambda: stamp[0]
        node.maintenance.clock = lambda: stamp[0].timestamp()

    def owner(name):
        other = "B" if name == "A" else "A"
        assert nodes[name].shared_reads.scheduled_owner(0)
        assert not nodes[other].shared_reads.scheduled_owner(0)

    def collect(name, other, when, counts):
        stamp[0] = when

        def read():
            calls.append((name, counts[0]))
            return meter(when, *counts)

        event = nodes[name].shared_reads.collect(
            0, manual=False, request_id=f"qa-{counts[0]}", read=read, printer_name="Fixture"
        )
        assert event.local
        assert nodes[name].session(other).run().status == "complete"
        assert nodes[name].session(other).run().sent == 0
        return event.event["id"]

    def rehearse(standby, vmid, reader):
        owner(reader)
        row, record = sample(vmid)
        assert qa.select([row], record, current="5.3.6", commit=COMMIT, vmid=vmid).version == VERSION
        # Authenticate the standby-to-reader reservation over real loopback TLS.
        guard = nodes[standby].maintenance
        guard.begin([0])
        guard.revalidate([0])
        with monkeypatch.context() as changed:
            changed.setattr(nodes[standby].access, "members", lambda slot: ("A", "B", "EXTRA"))
            with pytest.raises(updates.UpdateBlocked):
                guard.revalidate([0])
        with monkeypatch.context() as changed:
            changed.setattr(
                nodes[standby],
                "_probe",
                lambda peer, scope: replace(nodes[reader].election.presence(standby, scope), boot_id="replacement"),
            )
            with pytest.raises(updates.UpdateBlocked):
                guard.revalidate([0])
        old_clock = guard.clock
        guard.clock = lambda: old_clock() + 61
        with pytest.raises(updates.UpdateBlocked):
            guard.revalidate([0])
        guard.clock = old_clock
        with pytest.raises(updates.UpdateBlocked):
            nodes[reader].maintenance.begin([0])
        ready.remove(standby)
        assert nodes[reader].shared_reads.scheduled_owner(0)
        nodes[standby].maintenance.abort()
        ready.add(standby)
        owner(reader)
        ready.remove(reader)
        nodes[reader].election.invalidate(0)
        assert nodes[standby].shared_reads.scheduled_owner(0)
        ready.add(reader)
        owner(standby)

    owner("A")
    ids = [collect("A", "B", first, (2701, 1661, 1040))]
    rehearse("B", 105, "A")
    ids.append(collect("B", "A", first + timedelta(hours=1), (2704, 1664, 1040)))
    rehearse("A", 103, "B")
    ids.append(collect("A", "B", first + timedelta(hours=2), (2711, 1664, 1047)))
    assert calls == [("A", 2701), ("B", 2704), ("A", 2711)]
    assert len(set(ids)) == 3
    for name, node in nodes.items():
        database.set_db_path(node.path)
        evidence = WebObservationStore(node.path).page()["events"]
        assert len(evidence) == 4 and set(ids) <= {e["id"] for e in evidence}
        with closing(TestClient(web_api.app)) as client:
            response = client.get(
                "/api/v1/reports/users", params={"period_start": friday.date(), "period_end": first.date()}
            )
            assert response.status_code == 200
            rows = response.json()["items"]
            assert {r["subject_name"]: (r["usage"], r["latest_total"]) for r in rows} == {
                "AT1": (3, 1664),
                "AT2": (7, 1047),
            }
        path = tmp_path / f"{name}.xlsx"
        export_report_selection(
            path,
            friday.date(),
            first.date(),
            database_path=node.path,
            devices=tuple(DeviceConfigRepository().list()),
            cancelled=Event(),
            progress=lambda *args: None,
            language="th",
        )
        book = load_workbook(path, data_only=True)
        try:
            assert {r[0]: r[-2] for r in list(book["มุมมองผู้ใช้"].values)[4:6]} == {"AT1": 3, "AT2": 7}
            assert {r[4]: r[-1] for r in list(book["ยอดช่วงขาดการอ่าน"].values)[1:]} == {"AT1": 61, "AT2": 40}
        finally:
            book.close()


def test_private_seed_real_check_entry(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from services import qa_channel as channel

    row, record = sample(103)
    record.update(hosts={"103": "1" * 64, "105": "2" * 64})
    raw = json.dumps(record).encode()
    monkeypatch.setattr(channel, "APPROVAL_SHA256", hashlib.sha256(raw).hexdigest())
    for machine in ("1" * 64, "2" * 64):
        assert channel.select([row], raw, machine=machine, current="5.3.7").url.endswith(f"{TAG}/{NAME}")
    for doc, host, current in [(raw + b" ", "1" * 64, "5.3.7"), (raw, "3" * 64, "5.3.7"), (raw, "1" * 64, VERSION)]:
        with pytest.raises(updates.UpdateBlocked):
            channel.select([row], doc, machine=host, current=current)
    monkeypatch.setattr(channel, "approved", lambda rows: channel.select(rows, raw, machine="1" * 64, current="5.3.7"))
    monkeypatch.setattr(gh, "_releases", lambda: [row])
    events = []

    @contextmanager
    def locked(item, path, cancel):
        events.append("download")
        path.write_bytes(DATA)
        yield

    monkeypatch.setattr(gh, "_installer_file", locked)
    monkeypatch.setattr(gh, "_windows_signature", lambda *a, **kw: SIGNER)
    monkeypatch.setattr(gh, "_windows_system_folder", lambda: tmp_path)
    db = Path(database.get_db_path())

    def install(*args):
        assert list(args[0].parent.glob("backups/*/database.sqlite3"))
        events.append("launch")

    def blocked(item):
        raise updates.UpdateBlocked("waiting_for_reader")

    assert gh.check(db, automatic=False, private_seed=True).status == "available"
    assert not events
    with pytest.raises(updates.UpdateBlocked, match="waiting_for_reader"):
        gh.check(db, automatic=True, private_seed=True, preflight=blocked, auto_install=install)
    assert events == ["download"]
    options = dict(
        automatic=True, private_seed=True, preflight=lambda item: events.append("ready"), auto_install=install
    )
    with monkeypatch.context() as changed:
        changed.setattr(gh, "_windows_signature", lambda *args, **kw: SIGNER if kw else "untrusted")
        with pytest.raises(updates.UpdateBlocked, match="untrusted_publisher"):
            gh.check(db, **options)
    cancel = Event()
    released = Event()

    def reserve(item):
        cancel.set()
        return released.set

    with pytest.raises(updates.UpdateBlocked, match="github_deferred"):
        gh.check(db, **dict(options, preflight=reserve, cancelled=cancel.is_set))
    assert released.is_set() and "launch" not in events
    events.clear()
    assert gh.check(db, **options).status == "installing"
    assert gh.check(db, **options).status == "already_opened"
    assert events == ["download", "ready", "launch"]


def test_authenticated_idle_transfer_only_after_peer_evidence(friday, network):  # noqa: F811
    nodes, _, _, ready = network
    a, b = nodes["A"], nodes["B"]
    for node in nodes.values():
        node.maintenance.started_at = friday
        node.maintenance.wall = lambda: friday
    a.maintenance.version = "5.3.7"
    ready.remove("A")
    assert b.shared_reads.scheduled_owner(0)
    b.shared_reads.collect(
        0, manual=False, request_id="handoff", read=lambda: meter(friday, 2600, 1600, 1000), printer_name="Fixture"
    )
    assert b.session("A").run().status == "complete"
    ready.remove("B")
    ready.add("A")
    b.election.invalidate(0)
    assert a.shared_reads.scheduled_owner(0)
    ready.add("B")
    assert not b.shared_reads.scheduled_owner(0)
    with pytest.raises(updates.UpdateBlocked):
        a.maintenance.handoff([0], VERSION, lambda: False)
    assert a.shared_reads.scheduled_owner(0)
    a.maintenance.wall = lambda: friday + timedelta(minutes=11)
    with pytest.raises(updates.UpdateBlocked):
        a.maintenance.handoff([0], VERSION, lambda: True)
    assert a.shared_reads.scheduled_owner(0)
    a.maintenance.wall = lambda: friday
    b.maintenance.started_at = friday + timedelta(seconds=1)
    with pytest.raises(ValueError, match="Peer rejected the request or its evidence"):
        a.maintenance.handoff([0], VERSION, lambda: True)
    assert a.shared_reads.scheduled_owner(0)
    b.maintenance.started_at = friday
    a.maintenance.handoff([0], VERSION, lambda: True)
    assert b.shared_reads.scheduled_owner(0)
    assert not a.shared_reads.scheduled_owner(0)
    # The pre-transfer proof alone cannot authorize a restart.
    with pytest.raises(updates.UpdateBlocked):
        a.maintenance.begin([0])
    b.shared_reads.collect(
        0,
        manual=False,
        request_id="after-transfer",
        read=lambda: meter(friday + timedelta(seconds=1), 2601, 1601, 1000),
        printer_name="Fixture",
    )
    assert b.session("A").run().status == "complete"
    for node in nodes.values():
        node.maintenance.wall = lambda: friday + timedelta(seconds=2)
    a.maintenance.begin([0])
    assert a.maintenance.departing
    a.maintenance.abort()


@pytest.mark.parametrize("vmid", [103, 105])
def test_single_target_fast_check_has_no_reader_dependency(vmid, monkeypatch, tmp_path):
    import sys
    from unittest.mock import Mock

    from PyQt6.QtTest import QSignalSpy
    from PyQt6.QtWidgets import QWidget

    from services import qa_channel as channel
    from ui.update_panel import ReleaseChecks

    row, record = sample(vmid)
    hosts = {"103": "1" * 64, "105": "2" * 64}
    record.update(hosts=hosts, lab_target=vmid)
    raw = json.dumps(record).encode()
    monkeypatch.setattr(channel, "APPROVAL_SHA256", hashlib.sha256(raw).hexdigest())
    pins = tuple(hashlib.sha256(json.dumps(dict(record, lab_target=v)).encode()).hexdigest() for v in (103, 105))
    monkeypatch.setattr(channel, "APPROVAL_SHA256", pins[::-1])
    with pytest.raises(updates.UpdateBlocked):
        channel.select([row], raw, machine=hosts[str(vmid)], current="5.3.7")
    monkeypatch.setattr(channel, "APPROVAL_SHA256", pins)
    item = channel.select([row], raw, machine=hosts[str(vmid)], current="5.3.7")
    assert item.lab_vmid == vmid
    with pytest.raises(updates.UpdateBlocked):
        channel.select([row], raw, machine=hosts[str(208 - vmid)], current="5.3.7")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    w = QWidget()
    w.polling = Mock(peer_network=None, is_paused=False)
    w.polling.active_slots.return_value = ()
    w.polling.peer_history.busy = False
    w.polling.repository.list.return_value = []
    w._quitting = False
    w._settings_page_with_draft = lambda: None
    w._registration_usage_eligibility = lambda: (True, "")
    checks = ReleaseChecks(w, load_policy=lambda: None, database_path=lambda: tmp_path / "qa.db")
    monkeypatch.setattr(checks, "uses_github", lambda: True)
    calls = []

    def check(db, *, automatic, private_seed, cancelled, **options):
        assert private_seed and not cancelled()
        calls.append(automatic)
        if automatic:
            options["preflight"](item)
        return gh.CheckResult("available", item.version)

    monkeypatch.setattr(gh, "check", check)
    results = QSignalSpy(checks.completed)
    checks.submit()
    assert results.wait(5000) and results[-1][1]
    assert checks._lab_candidate is item
    checks.set_enabled(False)
    checks.submit()
    assert results.wait(5000) and results[-1][1]
    assert calls == [True, False]
    w.close()
