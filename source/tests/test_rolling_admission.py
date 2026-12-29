"""การอัปเดตต้องเหลือผู้อ่านที่ลงมืออ่านจริง และสำรองข้อมูลก่อนเปิด Setup"""

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from test_peer_https import certificates  # noqa: F401
from test_peer_network import network  # noqa: F401
from test_private_channel import friday, meter  # noqa: F401

from komi_version import APP_VERSION, RELEASE_LINE
from services.update_service import UpdateBlocked, _version
from ui.update_panel import ReleaseChecks

# รุ่นเป้าหมายต้องใหม่กว่ารุ่นที่กำลังทดสอบ มิฉะนั้นระบบจะกันไว้ก่อนขออ่าน Web
NEXT_VERSION = f"{RELEASE_LINE}.{_version(APP_VERSION)[2] + 1}"


def panel(node, path):
    polling = SimpleNamespace(
        peer_network=node,
        peer_network_runtime=SimpleNamespace(state="connected" if node else "not_enrolled"),
        active_slots=lambda: (),
        is_paused=False,
        peer_history=SimpleNamespace(busy=False),
        collectable_devices=lambda: [SimpleNamespace(slot=0)],
    )
    win = SimpleNamespace(polling=polling)
    return SimpleNamespace(parent=lambda: win, _idle_at_check=True,
                           database_path=lambda: path, cancel_github=Event())


def observe(nodes, stamp):
    # ตัวอย่างฐานแรกใช้เวลาของ fixture จึงแยกการอ่านใหม่ให้มีเวลาจริงภายหลัง
    stamp = stamp + timedelta(seconds=15)
    a, b = nodes["A"], nodes["B"]
    for node in nodes.values():
        node.maintenance.wall = lambda: stamp
        node.maintenance.started_at = stamp - timedelta(seconds=1)
    assert a.shared_reads.scheduled_owner(0)
    assert not b.shared_reads.scheduled_owner(0)
    a.shared_reads.collect(0, manual=False, request_id="qa-web",
                           read=lambda: meter(stamp, 2600, 1600, 1000), printer_name="Fixture")
    assert a.session("B").run().status == "complete"
    from services.rolling_update import recent_origin
    for node in (a, b):
        assert recent_origin(node, node.current_scope(0), "A", stamp, since=a.maintenance.started_at)


def test_two_idle_desktops_cannot_both_pass_real_setup_preflight(friday, network, monkeypatch):  # noqa: F811
    nodes, _, _, _ = network
    observe(nodes, friday)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    together = Barrier(2)
    def check(node):
        checks = panel(node, node.path)
        together.wait(5)
        try:
            release = ReleaseChecks._preflight(checks, SimpleNamespace(version=NEXT_VERSION))
        except UpdateBlocked as error:
            if node.member_id == "B":
                raise
            assert str(error) == "waiting_for_reader"
            return None
        return node.member_id, release
    with ThreadPoolExecutor(max_workers=2) as pool:
        allowed = [result for result in pool.map(check, nodes.values()) if result]
    assert [name for name, _ in allowed] == ["B"]
    allowed[0][1]()


def test_standalone_gui_transaction_rechecks_before_launch(tmp_path, monkeypatch):
    from pathlib import Path

    from PyQt6.QtWidgets import QWidget

    import database
    from ui import update_panel

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    path = Path(database.get_db_path())
    w = QWidget()
    w.polling = panel(None, path).parent().polling
    w._quitting = False
    w._settings_page_with_draft = lambda: None
    w._registration_usage_eligibility = lambda: (True, "")
    checks = ReleaseChecks(w, load_policy=lambda: None, database_path=lambda: path)
    checks.online = lambda: True
    checks._idle_at_check = True
    seen = []
    monkeypatch.setattr(update_panel, "subprocess", SimpleNamespace(Popen=lambda argv, **kw: seen.append(argv)))
    checks.install_requested.disconnect()
    checks.install_requested.connect(checks._launch)
    item = SimpleNamespace(version=NEXT_VERSION)
    for state in ("preparing", "unavailable", "connected"):
        w.polling.peer_network_runtime.state = state
        with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
            checks._preflight(item)
    w.polling.peer_network_runtime.state = "not_enrolled"
    release = checks._preflight(item)
    w.polling.peer_network_runtime.state = "preparing"
    with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
        checks._install(tmp_path / "setup.exe", item, tmp_path)
    release()
    assert not seen
    w.polling.peer_network_runtime.state = "not_enrolled"
    checks._preflight(item)
    checks._install(tmp_path / "setup.exe", item, tmp_path)
    assert len(seen) == 1 and "/NORESTART" in seen[0]


def test_grant_lost_on_crash_clock_or_restart_and_recovers(friday, network, monkeypatch):  # noqa: F811
    from services.rolling_update import Maintenance
    from services.update_admission import prepare_update

    nodes, _, _, _ = network
    a, b = nodes["A"], nodes["B"]
    observe(nodes, friday)
    # ห้ามย้อนกลับไปอัปเดตแบบเครื่องเดี่ยวเมื่อฐานยังมีกลุ่ม
    with pytest.raises(UpdateBlocked):
        prepare_update(panel(None, a.path).parent().polling, a.path, NEXT_VERSION, lambda: True)
    w = panel(b, b.path).parent()
    old = a.maintenance
    clock = [100.]
    old.clock = b.maintenance.clock = lambda: clock[0]
    ticket = prepare_update(w.polling, b.path, NEXT_VERSION, lambda: True)
    ticket.revalidate()
    assert ticket.valid()
    clock[0] = 99.
    with pytest.raises(UpdateBlocked):
        ticket.revalidate()
    assert not ticket.valid()
    clock[0] = 101.
    a.maintenance = Maintenance(a, clock=lambda: clock[0])
    a.maintenance.wall = old.wall
    a.maintenance.started_at = old.started_at
    with pytest.raises(UpdateBlocked):
        ticket.revalidate()
    ticket.release()
    with pytest.raises(UpdateBlocked):
        prepare_update(w.polling, b.path, NEXT_VERSION, lambda: True)
    clock[0] += 601
    # นาฬิกาที่เห็นเวลาอ่านจากอนาคตหรือเกินอายุห้ามอนุมัติ
    for shift in (-1, 601):
        b.maintenance.wall = lambda delta=shift: old.wall() + timedelta(seconds=delta)
        with pytest.raises(UpdateBlocked):
            prepare_update(w.polling, b.path, NEXT_VERSION, lambda: True)
    b.maintenance.wall = old.wall
    second = prepare_update(w.polling, b.path, NEXT_VERSION, lambda: True)
    second.revalidate()
    assert second.valid()
    monkeypatch.setattr(a.election, "boot_id", "c" * 32)
    with pytest.raises(UpdateBlocked):
        second.revalidate()
    assert not second.valid()
    second.release()
    assert not b.maintenance.departing


@pytest.mark.parametrize("installed,target", [("5.3.11", "5.3.12"), ("5.3.12", "5.3.13"), ("5.3.13", "5.3.14"), ("5.3.14", "5.3.15"), ("5.3.15", "5.3.16"), ("5.3.16", "5.3.17"), ("5.3.17", "5.3.18"), ("5.3.18", "5.3.19"), ("5.3.19", "5.3.20"), ("5.3.20", "5.3.21"), ("5.3.21", "5.3.22"), ("5.3.22", "5.3.23"), ("5.3.23", "5.3.24"), ("5.3.24", "5.3.25"), ("5.3.19", "5.3.22"), ("5.3.20", "5.3.22"), (APP_VERSION, NEXT_VERSION)])
def test_rolling_setup_order_requires_fresh_web_after_each_transfer(friday, network, monkeypatch, installed, target):  # noqa: F811
    """ตรวจครบจากจุดตัดสินใจของแอปถึงการขอเปิด Setup โดยแทนที่เฉพาะตัวติดตั้ง"""
    _exercise_rolling(friday, network, monkeypatch, installed, target)


@pytest.mark.parametrize("installed,target", [("5.3.14", "5.3.15"), ("5.3.15", "5.3.16"), ("5.3.16", "5.3.17"), ("5.3.17", "5.3.18"), ("5.3.18", "5.3.19"), ("5.3.19", "5.3.20"), ("5.3.20", "5.3.21"), ("5.3.21", "5.3.22"), ("5.3.22", "5.3.23"), ("5.3.23", "5.3.24"), ("5.3.24", "5.3.25"), ("5.3.19", "5.3.22"), ("5.3.20", "5.3.22")])
def test_rolling_after_lost_publish_ack_preserves_one_read_and_install_order(
    friday, network, monkeypatch, installed, target  # noqa: F811
):
    """เครื่องรับบันทึกหลักฐานแล้ว แต่ใบตอบรับหายขณะส่งต่อหน้าที่หลังเปิดใหม่"""
    _exercise_rolling(friday, network, monkeypatch, installed, target, lose_ack=True)


def _exercise_rolling(start_time, peers, monkeypatch, installed, target, *, lose_ack=False):
    from PyQt6.QtWidgets import QWidget

    from services.rolling_update import Maintenance
    from ui import update_panel

    nodes, _, _, _ = peers
    observe(nodes, start_time)
    a, b = nodes["A"], nodes["B"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    a.maintenance.version = b.maintenance.version = installed
    assert _version(target) > _version(installed)
    launched, owners, pending = [], [], []
    clock = [0.]
    def configure(node):
        node.maintenance.clock = lambda: clock[0]
        node.maintenance.wall = lambda: start_time + timedelta(seconds=15 + clock[0])
        node.maintenance.started_at = node.maintenance.wall()
        node.maintenance.request_read = lambda slot: pending.append((node.member_id, slot))
    for node in (a, b):
        configure(node)

    def apply(node):
        w = QWidget()
        w.polling = panel(node, node.path).parent().polling
        w._quitting = False
        w._settings_page_with_draft = lambda: None
        w._registration_usage_eligibility = lambda: (True, "")
        c = ReleaseChecks(w, load_policy=lambda: None, database_path=lambda: node.path)
        c.online = lambda: True
        c._idle_at_check = True
        c.install_requested.disconnect()
        c.install_requested.connect(c._launch)
        item = SimpleNamespace(version=target)
        def launch(argv, **kwargs):
            assert "/KOMI_ROLLING=1" in argv
            launched.append(node.member_id)
            owners.append([m for m,n in nodes.items() if n.election.owns(n.current_scope(0))])
        monkeypatch.setattr(update_panel, "subprocess", SimpleNamespace(Popen=launch))
        c._preflight(item)
        c._install(node.path.parent / "fixture.exe", item, node.path.parent)
        assert c._installing

    def read(tag):
        assert pending.pop(0) == ("B", 0)
        def collect():
            return b.shared_reads.collect(
                0, manual=True, request_id=tag, read=read_once, printer_name="Fixture"
            )

        reads = []
        def read_once():
            reads.append(tag)
            assert reads == [tag]
            return meter(b.maintenance.wall(), 2600, 1600, 1000)

        if lose_ack and tag == "after-reboot":
            original = b.shared_reads.publish
            observed = []

            def lose_reply(member, event, scope):
                assert tuple(original(member, event, scope)) == (event["id"],)
                observed.append(event["id"])
                raise TimeoutError("simulated lost reply after commit")

            with monkeypatch.context() as failure:
                failure.setattr(b.shared_reads, "publish", lose_reply)
                with pytest.raises(TimeoutError, match="simulated lost reply"):
                    collect()
            assert launched == ["B"] and reads == [tag]
            assert len(observed) == 1
            assert collect().event["id"] == observed[0]
            for node in (a, b):
                events = node.shared_reads.observations.page()["events"]
                assert sum(event["id"] == observed[0] for event in events) == 1
        else:
            collect()
        assert reads == [tag]
        assert b.session("A").run().status == "complete"

    apply(b)
    assert launched == ["B"]
    with pytest.raises(UpdateBlocked):
        apply(a)
    clock[0] = 75
    b.election.invalidate()
    b.election.boot_id = "b" * 32
    b.maintenance = Maintenance(b)
    configure(b)
    b.maintenance.version = target
    clock[0] = 601
    # เครื่องที่เพิ่งกลับมายังไม่มีหลักฐานหลังเปิดโปรแกรม
    with pytest.raises(UpdateBlocked):
        apply(a)
    read("after-reboot")
    clock[0] += 300
    with pytest.raises(UpdateBlocked):
        apply(a)
    assert b.shared_reads.scheduled_owner(0)
    assert not a.shared_reads.scheduled_owner(0)
    assert launched == ["B"]
    read("after-takeover")
    clock[0] += 300
    apply(a)
    assert launched == ["B", "A"] and owners == [["A"], ["B"]] and not pending
