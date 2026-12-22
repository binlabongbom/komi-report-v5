"""ทดสอบบันทึกเหตุรออัปเดตด้วยฐานทดสอบและสมาชิกจำลองเท่านั้น"""

import json
import logging
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_private_channel import meter
from test_reader_jobs import fixture as meter_fixture

from observability import JsonLogFormatter
from services.rolling_update import Maintenance, recent_origin
from services.update_service import UpdateBlocked
from services.web_observations import WebObservationStore


@pytest.fixture
def lab(caplog):
    caplog.set_level(logging.INFO, logger="services.rolling_update")
    jobs, clock, scopes, origins, args = meter_fixture()
    scope = scopes[0]
    partner = SimpleNamespace(
        member_id="B", scope=scope, ready=True, incumbent=False, boot_id=uuid4().hex
    )
    node = SimpleNamespace(
        path=jobs.path, member_id="A", jobs=jobs,
        current_scope=args["current_scope"], authorize_reader=args["authorize"],
        access=SimpleNamespace(
            members=lambda slot: ["B"],
            contacts=lambda: [{"document": {"member_id": m}} for m in ("A", "B")],
        ),
        election=SimpleNamespace(
            boot_id=uuid4().hex, presence=lambda member, requested: partner,
            owns=lambda requested: True, owner=lambda requested: "B",
        ),
        _probe=Mock(return_value=partner),
    )
    maintenance = Maintenance(node, clock=lambda: clock[0])
    # ประทับเวลาหลังจุดเริ่มต้นของฐานทดสอบ เพื่อให้การค้นหาครั้งล่าสุดได้เหตุการณ์ที่สร้าง
    baseline, = WebObservationStore().page()["events"]
    stamp = datetime.fromisoformat(baseline["payload"]["observed_at"]) + timedelta(seconds=1)
    maintenance.version = "5.3.11"
    maintenance.wall = lambda: stamp
    maintenance.started_at = stamp
    maintenance.request_read = Mock()
    packet = dict(maintenance._packet(scope, partner.boot_id, uuid4().hex),
                  target="5.3.11", purpose="prepare", previous=None)
    return SimpleNamespace(m=maintenance, node=node, peer=partner, clock=clock, stamp=stamp,
                           scope=scope, origins=origins, packet=packet)


def verify_log(caplog, *operations, error=False):
    # ตรวจทั้งโครงสร้างหลังจัดรูปแบบและข้อความจริง ไม่ให้ข้อมูลจากคำขอหลุดเข้า log
    records = [r for r in caplog.records if r.name == "services.rolling_update"]
    assert len(records) == len(operations)
    for record, code in zip(records, operations, strict=True):
        assert not record.args and record.exc_info is None
        data = json.loads(JsonLogFormatter().format(record))
        assert data.pop("timestamp")
        assert data == {
            "logger": "services.rolling_update",
            "level": "WARNING" if error else "INFO",
            "event": "update_check_error" if error else "update_wait",
            "message": "rolling update check failed" if error else "rolling update waiting",
            "operation": code,
        }


def test_active_vote_blocks_until_deadline_without_logging_identity(lab, caplog):
    m = lab.m
    m._grant(("B", lab.packet["sender"], lab.packet["token"]))
    until = m.promised_until
    lab.clock[0] = until - 1
    with pytest.raises(UpdateBlocked, match="^waiting_for_reader$"):
        m.begin([0])
    assert m.promised_until == until
    lab.clock[0] = until
    m._available()
    assert not m._marker.exists()
    verify_log(caplog, "maintenance_vote_active")


def test_missing_evidence_then_wait_for_already_queued_read(lab, caplog):
    for _ in range(2):
        assert lab.m.proof("B", lab.packet) == {"event": None}
    lab.m.request_read.assert_called_once_with(0)
    verify_log(caplog, "web_evidence_missing", "web_read_queued",
               "web_evidence_missing", "web_read_pending")


@pytest.mark.parametrize("case", ["expired", "before_startup", "same_as_before"])
def test_stale_evidence_requests_new_read_without_exposing_event_id(lab, caplog, case):
    reading = replace(meter(lab.stamp, 100, 60, 40), host="192.0.2.10")
    event = WebObservationStore().record(
        0, reading, serial=lab.scope.serial, printer_name="Fixture", at=lab.stamp, epoch_id=lab.scope.epoch_id
    )
    lab.origins["A"] = event["payload"]["origin"]
    assert recent_origin(lab.node, lab.scope, "A", lab.stamp + timedelta(seconds=600)) == event["id"]
    if case == "expired":
        lab.m.wall = lambda: lab.stamp + timedelta(seconds=601)
    elif case == "before_startup":
        lab.m.started_at = lab.stamp + timedelta(seconds=1)
    else:
        lab.packet["previous"] = event["id"]
    assert lab.m.proof("B", lab.packet) == {"event": None}
    lab.m.request_read.assert_called_once_with(0)
    verify_log(caplog, "web_evidence_stale", "web_read_queued")


def test_takeover_logs_queue_only_once_on_receiving_side(lab, caplog):
    lab.m._grant(("B", lab.packet["sender"], lab.packet["token"]))
    request = dict(lab.packet, purpose="takeover")
    assert lab.m.proof("B", request) == {"queued": True}
    assert lab.m.proof("B", request) == {"queued": True}
    lab.m.request_read.assert_called_once_with(0)
    verify_log(caplog, "handoff_verification_queued", "web_read_pending")


def test_peer_requires_target_version_for_prepare(lab, caplog):
    with pytest.raises(UpdateBlocked, match="^waiting_for_reader$"):
        lab.m.proof("B", dict(lab.packet, target="5.3.12"))
    lab.m.request_read.assert_not_called()
    verify_log(caplog, "reader_version_pending")


@pytest.mark.parametrize("offline", [True, False])
def test_no_ready_reader_does_not_release_owner(lab, caplog, offline):
    if offline:
        lab.node._probe.side_effect = ConnectionError("fixture-secret 192.0.2.61")
    else:
        lab.peer.ready = False
    with pytest.raises(UpdateBlocked, match="^waiting_for_reader$"):
        lab.m.handoff([0], "5.3.12", lambda: True)
    assert not lab.m.departing and not lab.m.yield_until
    verify_log(caplog, "peer_not_ready", "no_ready_reader")


def test_unexpected_error_has_constant_code_without_exception_text(lab, caplog):
    error = RuntimeError("fixture-secret 192.0.2.61 " + lab.packet["token"] + lab.scope.serial)
    lab.node._probe.side_effect = error
    with pytest.raises(UpdateBlocked, match="^waiting_for_reader$") as blocked:
        lab.m.begin([0])
    assert blocked.value.__cause__ is error
    assert not lab.m.reserving and not lab.m.departing
    verify_log(caplog, "reader_check_failed", error=True)


def test_peer_conflict_is_a_wait_without_guessing_remote_reason(lab, caplog):
    lab.peer.incumbent = True
    client = Mock()
    client.call.side_effect = ValueError("fixture-conflict " + lab.packet["token"])
    lab.node.client_for = lambda peer: client
    with pytest.raises(UpdateBlocked, match="^waiting_for_reader$"):
        lab.m.begin([0])
    client.call.assert_called_once()
    assert not lab.m.reserving and not lab.m.departing
    verify_log(caplog, "peer_not_ready")


def test_queue_failure_does_not_claim_new_web_read(lab, caplog):
    lab.m.request_read.side_effect = RuntimeError("fixture-secret")
    with pytest.raises(RuntimeError):
        lab.m.proof("B", lab.packet)
    verify_log(caplog, "web_evidence_missing")
