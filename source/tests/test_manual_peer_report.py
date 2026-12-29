"""กดอ่านในหน้ารับข้อมูลได้ทั้งเครื่องอ่านตามตารางและเครื่องรับข้อมูลในกลุ่ม"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import test_peer_https
import test_peer_network
import test_reader_jobs
from fastapi.testclient import TestClient
from test_manual_polling_coordination import wait_until

import database
import web_api
from app import MainWindow
from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
from services.background_polling import BackgroundPollingCoordinator
from services.daily_cache import DailyCacheStore
from services.peer_history_runtime import PeerHistoryRuntime
from services.report_source_consistency import ReportSourceAmbiguity, require_comparable_report_sources
from services.snmp_probe import SnmpProbeResult, SnmpTotalProbe
from services.subject_history import SubjectDailyCacheStore
from services.web_observations import WebObservationStore
from ui.pages.devices import PageImportV5

OBSERVED = datetime(2026, 9, 19, 7, tzinfo=UTC)
certificates = test_peer_https.certificates
network = test_peer_network.network


def _reading(at, total, blue, green, *, name="blue"):
    fields = {"total.total": total, "print.total": total, "copy.total": 0,
              "print.full_color_total": total, "print.bw_total": 0, "print.full_color.a4": total}
    counters = [WebCounterValue("counter." + k, k, v, "Meter", "fixture") for k, v in fields.items()]
    for sid, label, value in (("21", name, blue), ("22", "green", green)):
        counters.extend(WebCounterValue("counter.account." + k, k, value, "Account", k,
                        subject_type="account", subject_id=sid, subject_name=label)
                        for k in ("total.total", "print.full_color"))
    return MeterReading("192.0.2.10", at.isoformat(), tuple(counters), "fixture", WebAuthState.ADMIN)


@pytest.fixture(autouse=True)
def _group_baseline(monkeypatch, complete):
    # fixture เดิมบันทึกฐานด้วยเวลาที่รันเทสต์ ต้องใช้เวลาเดียวกับที่อ่านเพื่อไม่ให้ข้อมูลย้อนหลังล้ำฐาน
    class BaselineStore(WebObservationStore):
        def record(self, slot, reading, **kwargs):
            return super().record(slot, reading, at=datetime.fromisoformat(reading.collected_at), **kwargs)

    monkeypatch.setattr(test_reader_jobs, "WebObservationStore", BaselineStore)
    if complete:
        # กรณีฐานเดิมมีเพียงตัวนับผู้ใช้ จะไม่มีคู่มิเตอร์ตรวจผลรวม จึงต้องคงการกันยอดไว้
        monkeypatch.setattr(test_reader_jobs, "_reading",
                            lambda total, collected_at: _reading(collected_at, total, 1, 3, name="BLUE"))


def _report():
    day = OBSERVED.date()
    with closing(TestClient(web_api.app)) as client:
        result = client.get(f"/api/v1/reports/users?period_start={day}&period_end={day}")
        result.raise_for_status()
        accounts = [item for item in result.json()["items"] if item["subject_type"] == "account"]
        assert len(accounts) == 2
        return {item["subject_name"]: item for item in accounts}


@pytest.mark.parametrize("requester,other,complete", [("A", "B", True), ("B", "A", True), ("B", "A", False)],
                         ids=["reader", "receiver", "missing-meter-baseline"])
def test_manual_button_updates_group_account_report_on_commit(network, tmp_path, requester, other, complete):
    nodes, access, _, _ = network
    source, target = nodes[requester], nodes[other]
    scope = access["A"].current_scope(0)
    # วันก่อนมีการเปลี่ยนชื่อพร้อมเริ่มนับใหม่ วันนี้มีศูนย์จริงจากทั้งสองเครื่อง
    for side, reading in (
        ("A", _reading(OBSERVED - timedelta(days=1, hours=1), 103, 1, 3, name="BLUE")),
        ("B", _reading(OBSERVED - timedelta(days=1), 103, 0, 3)),
        ("A", _reading(OBSERVED - timedelta(hours=2), 103, 0, 3)),
        ("B", _reading(OBSERVED - timedelta(hours=1), 103, 0, 3)),
    ):
        WebObservationStore(nodes[side].path).record(0, reading, at=datetime.fromisoformat(reading.collected_at),
            serial=scope.serial, printer_name="Fixture", epoch_id=scope.epoch_id)
    assert nodes["A"].session("B").run().status == "complete"
    assert nodes["B"].session("A").run().status == "complete"
    assert nodes["A"].shared_reads.scheduled_owner(0)
    assert not nodes["B"].shared_reads.scheduled_owner(0)

    oid = SnmpTotalProbe.PRIMARY_TOTAL_OID
    probe = SnmpProbeResult(105, "Fixture", scope.serial, total_oid=oid, total_candidates=((oid, 105),))
    calls, saved = [], []

    def read(host):
        calls.append(host)
        return _reading(OBSERVED, 105, 1, 4)

    # Both PCs run in one test process. The desktop below uses its own
    # database. Give the reader a separate worker bound to A's real journal.
    pool = ThreadPoolExecutor(max_workers=1)
    queued = []
    def dispatched(request_scope, job_id):
        def serve():
            shared = nodes["A"].shared_reads
            grant = shared.queued_read(request_scope, job_id)
            assert grant is not None and grant.job["can_read"]
            return shared.collect(0, manual=True, prepared=grant, request_id=job_id,
                                  read=lambda: read("192.0.2.10"), printer_name="Fixture")
        queued.append(pool.submit(serve))
    nodes["A"].authority.queue_owner_read = dispatched
    def local_printer(host, result):
        if requester != "A":
            pytest.fail("The receiver must not contact the printer")
        return result(host)

    database.set_db_path(source.path)
    before = _report()
    assert before["blue"]["latest_total"] == 0 and before["green"]["latest_total"] == 3
    # ไม่ให้แคชของผู้กดกลายเป็นข้อมูลของอีกเครื่อง ทั้งคู่ต้องใช้หลักฐานที่ส่งผ่าน HTTPS
    worker = BackgroundPollingCoordinator(probe=SimpleNamespace(read=lambda host: local_printer(host, lambda _: probe)),
        reader=SimpleNamespace(read=lambda host: local_printer(host, read)),
        cache=DailyCacheStore(tmp_path / requester / "daily"),
        subject_cache=SubjectDailyCacheStore(tmp_path / requester / "subjects"),
        shared_reads=source.shared_reads, clock=lambda: OBSERVED)
    page = PageImportV5(defer_initial_refresh=True)
    window = SimpleNamespace(polling=worker, _registration_usage_eligibility=lambda: (True, ""),
                             _refresh_manual_read_feedback=lambda: None)
    page.sync_requested.connect(lambda: MainWindow._request_manual_poll(window))
    worker.reading_saved.connect(saved.append)
    # ACKs live in the original reader's outgoing journal. A fetched copy
    # must never create a second outgoing observation on the receiver.
    delivery = worker.peer_history if requester == "A" else PeerHistoryRuntime(path=nodes["A"].path)
    try:
        worker.peer_history.attach(source.session(other))
        worker.peer_history.start()
        if delivery is not worker.peer_history:
            delivery.attach(nodes["A"].session("B"))
            delivery.start()
        wait_until(lambda: not worker.peer_history.busy and not delivery.busy)
        page.sync_button.click()
        wait_until(lambda: saved)
        assert calls == ["192.0.2.10"] and saved == [0]
        assert not worker.timer.isActive()
        job, = source.shared_reads.snapshot()
        assert (job["authority"], job["reader"], job["phase"]) == ("A", "A", "complete")
        assert len(queued) == (requester != "A")
        if queued:
            assert queued[0].result(timeout=5).event["id"] == job["event_id"]
        if complete:
            local = _report()
        else:
            # ผู้กดมีประวัติดิบของรอบล่าสุด แต่ฐานเครื่องไม่มีคู่ตรวจผลรวม จึงห้ามนำยอดต่างแหล่งมารวม
            with pytest.raises(ReportSourceAmbiguity):
                require_comparable_report_sources([0], OBSERVED.date(), OBSERVED.date())
        wait_until(lambda: not worker.peer_history.busy and not delivery.busy)
        with database._open(commit=False) as conn:
            assert conn.execute("SELECT count(*) FROM billing_ledger").fetchone()[0] == 0
        with closing(sqlite3.connect(nodes["A"].path)) as conn:
            assert conn.execute("SELECT count(*) FROM web_observation_receipts WHERE peer_id=? AND event_id=?",
                                ("B", job["event_id"])).fetchone()[0] == 1
        with closing(sqlite3.connect(nodes["B"].path)) as conn:
            assert not conn.execute("SELECT 1 FROM web_observation_outbox WHERE event_id=?",
                                    (job["event_id"],)).fetchone()
    finally:
        if delivery is not worker.peer_history:
            delivery.stop(wait=True)
        worker.stop(wait=True)
        pool.shutdown(wait=True)
        page.close()

    # ตรวจปลายทางก่อนส่งคิวซ้ำ เพื่อไม่ให้การทดสอบไปกระตุ้นการซิงก์แทนโปรแกรม
    database.set_db_path(target.path)
    received = _report()
    if complete:
        assert received == local
    assert received["blue"]["latest_total"] == 1 and received["green"]["latest_total"] == 4
    assert received["green"]["usage"] == 1
    assert received["blue"]["needs_review"] and received["blue"]["warnings"]
    assert source.session(other).run().sent == 0
    for node in (source, target):
        events = WebObservationStore(node.path).page()["events"]
        assert len(events) == 6
        assert [e["id"] for e in events if e["payload"]["read_id"] == job["job_id"]] == [job["event_id"]]
    assert _report() == received
    assert received["blue"]["usage"] == (1 if complete else 0), received["blue"]["warnings"]
