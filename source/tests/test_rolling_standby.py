"""การรับช่วงเมื่อเครื่องสำรองยังใช้รุ่นเดิม แต่ยังพร้อมอ่านเครื่องพิมพ์จริง."""
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_peer_https import certificates  # noqa: F401
from test_peer_network import network  # noqa: F401
from test_private_channel import friday, meter  # noqa: F401
from test_rolling_admission import observe, panel
from test_rolling_retry_logging import lab  # noqa: F401
from test_update_quorum import cluster  # noqa: F401

from services import signed_channel
from services.rolling_update import Schedule
from services.update_service import UpdateBlocked
from ui.update_panel import ReleaseChecks


def test_stable_interval_after_startup(monkeypatch):
    monkeypatch.setattr(signed_channel, "BUILD_CHANNEL", "stable")
    seconds = [0]
    schedule = Schedule(lambda: seconds[0])
    assert schedule.start()
    assert schedule.delay() == 1_800_000
    seconds[0] = 1799
    assert not schedule.start()
    seconds[0] = 1800
    assert schedule.start()


def setup_pair(nodes, start, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    elapsed, pending = [0], []
    for name, node in nodes.items():
        m = node.maintenance
        m.clock = lambda: elapsed[0]
        m.wall = lambda: start + timedelta(seconds=15 + elapsed[0])
        m.started_at = start
        m.version = "5.3.17"
        m.request_read = lambda slot, member=name: pending.append((member, slot))
    return elapsed, pending


def check(node, *, idle=True, target="5.3.18"):
    c = panel(node, node.path)
    c._idle_at_check = idle
    ReleaseChecks._preflight(c, SimpleNamespace(version=target))
    return c._ticket


def test_desktop_busy_does_not_prevent_verified_takeover_forever(network, friday, monkeypatch):  # noqa: F811
    nodes, _, _, _ = network
    observe(nodes, friday)
    a, b = nodes["A"], nodes["B"]
    elapsed, pending = setup_pair(nodes, friday, monkeypatch)
    with pytest.raises(UpdateBlocked, match="update_not_idle"):
        check(b, idle=False)
    for t in (0, 299, 300):
        elapsed[0] = t
        with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
            check(a)
        assert a.shared_reads.scheduled_owner(0) and not a.maintenance.departing
        if t < 300:
            assert not pending
    assert pending == [("B", 0)]

    # จำนวนหน้าไม่เปลี่ยน ไม่จำเป็นต้องพิมพ์เพื่อสร้างหลักฐานการรับงาน
    commits, completed = [], []

    def await_web(_):
        history = checks.parent().polling.peer_history
        if history.busy:
            # แถวเข้า SQLite ก่อนที่ Qt จะรับสัญญาณจบงานของ PeerHistoryRuntime
            assert not pending and not a.maintenance.departing
            history.busy = False
            completed.append(commits[-1])
            return False
        assert pending.pop(0) == ("B", 0)
        assert a.shared_reads.scheduled_owner(0) == (not commits)
        assert b.shared_reads.scheduled_owner(0) == bool(commits)
        elapsed[0] += 10
        observed = b.shared_reads.collect(
            0, manual=True, request_id=f"verify-{len(commits)}",
            read=lambda: meter(b.maintenance.wall(), 2600, 1600, 1000), printer_name="Fixture")
        commits.append(observed.event["id"])
        assert b.session("A").run().status == "complete"
        history.busy = True
        return False

    checks = panel(a, a.path)
    checks._automatic = True
    monkeypatch.setattr(checks.cancel_github, "wait", await_web)
    ReleaseChecks._preflight(checks, SimpleNamespace(version="5.3.18"))
    assert len(set(commits)) == 2 and completed == commits and not pending
    with pytest.raises(UpdateBlocked):
        check(b)
    assert b.shared_reads.scheduled_owner(0)
    assert not a.shared_reads.scheduled_owner(0)
    checks._ticket.revalidate()
    assert checks._ticket.valid()
    checks._ticket.release()


def test_incompatible_peer_cannot_offer_an_early_transfer(lab):  # noqa: F811
    with pytest.raises(UpdateBlocked):
        lab.m.proof("B", dict(lab.packet, target="5.3.18", handoff_v1_from="5.3.17"))
    lab.m.request_read.assert_not_called()
    assert not lab.m.departing and not lab.m.reserving


def test_offline_third_stale_receipt_and_expiry_keep_current_reader(cluster, friday, monkeypatch):  # noqa: F811
    from services import update_admission
    nodes, offline = cluster
    offline.add("B")
    a, c = nodes["A"], nodes["C"]
    elapsed, pending = setup_pair(nodes, friday, monkeypatch)
    monkeypatch.setattr(update_admission, "monotonic", lambda: elapsed[0])
    with pytest.raises(UpdateBlocked):
        check(a)
    elapsed[0] = 301
    waits = []

    def no_receipt(seconds):
        elapsed[0] += seconds
        waits.append(seconds)
        return False

    checks = panel(a, a.path)
    checks._automatic = True
    monkeypatch.setattr(checks.cancel_github, "wait", no_receipt)
    with pytest.raises(UpdateBlocked):
        ReleaseChecks._preflight(checks, SimpleNamespace(version="5.3.18"))
    assert pending == [("C", 0)] and sum(waits) == 120
    assert a.shared_reads.scheduled_owner(0) and not c.shared_reads.scheduled_owner(0)
    assert not a.maintenance.departing and not c.maintenance.departing
    offline.add("C")
    with pytest.raises(UpdateBlocked):
        check(a)
    assert a.shared_reads.scheduled_owner(0)
