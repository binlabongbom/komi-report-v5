"""ประสานงานในเธรดอัปเดต ตรวจซ้ำหลังสำรองข้อมูล แล้วส่งสิทธิ์สั้น ๆ ให้ UI"""

import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic

from services.rolling_update import need
from services.update_service import UpdateBlocked


def local_roster(path):
    # ตอนเปิดแอป runtime อาจยังระบุว่าไม่มีสมาชิก ต้องยืนยันกับฐานเดิมด้วย
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "lan_peer_group" not in tables and "lan_peer_members" not in tables:
            return None, ()
        group = db.execute("SELECT document FROM lan_peer_group").fetchone()
        roster = tuple(row[0] for row in db.execute(
            "SELECT member_id FROM lan_peer_members WHERE revoked=0 ORDER BY member_id"))
        need(bool(group) == bool(roster))
        return group, roster


class UpdateAdmission:
    def __init__(self, polling, path):
        self.polling = polling
        self.path = Path(path).resolve()
        self.node = polling.peer_network
        self.runtime = polling.peer_network_runtime
        self.slots = self._slots()
        self.group = local_roster(self.path)
        self.guard = None
        self.deadline = 0

    def _slots(self):
        return tuple(sorted(d.slot for d in self.polling.collectable_devices()))

    def _check_local(self):
        need(self.node is self.polling.peer_network and self.runtime is self.polling.peer_network_runtime)
        need(not self.polling.is_paused and not self.polling.active_slots() and not self.polling.peer_history.busy)
        need(self._slots() == self.slots and self.group == local_roster(self.path))
        group, members = self.group
        if self.node is None:
            need(not group and self.runtime.state == "not_enrolled")
        else:
            need(self.runtime.state == "connected" and self.node.path == self.path)
            need(self.node.member_id in members)
            for slot in self.slots:
                need(tuple(self.node.maintenance.roster(slot)) == members)
                need(self.node.ready(slot))

    def reserve(self, target, idle):
        self._check_local()
        if not self.node or len(self.group[1]) == 1:
            return
        need(self.slots)
        node = self.node
        holders = {}
        for slot in self.slots:
            scope = node.current_scope(slot)
            holder = node.election.select(scope)
            need(holder.ready and holder.scope == scope)
            holders[slot] = holder.member_id
        self._check_local()
        need(idle())
        own = [s for s in self.slots if holders[s] == node.member_id]
        if own:
            # ผู้ถือหน้าที่ไม่แข่งขอจองกับเครื่องสำรอง ต้องมีหลักฐานใหม่หลังส่งมอบอีกรอบ
            node.maintenance.handoff(own, target, idle)
            raise UpdateBlocked("waiting_for_reader")
        node.maintenance.begin(self.slots, target)
        self.guard = node.maintenance

    def revalidate(self):
        self.deadline = 0
        try:
            self._check_local()
            if self.guard:
                self.guard.revalidate(self.slots)
            self._check_local()
            self.deadline = monotonic() + 8
        except Exception as exc:
            raise UpdateBlocked("waiting_for_reader") from exc

    def valid(self):
        # ไม่รอเครือข่ายบน UI และไม่รับผลที่มาช้าหรือมาจาก runtime ที่ถูกแทนที่
        return (0 < self.deadline - monotonic() <= 8 and self.node is self.polling.peer_network
                and self.runtime is self.polling.peer_network_runtime
                and self.runtime.state == ("connected" if self.node else "not_enrolled")
                and (not self.guard or self.guard.valid()))

    def release(self):
        self.deadline = 0
        if self.guard:
            self.guard.abort()


def prepare_update(polling, path, target, idle):
    try:
        ticket = UpdateAdmission(polling, path)
        ticket.reserve(target, idle)
        return ticket
    except Exception as exc:
        raise UpdateBlocked("waiting_for_reader") from exc
