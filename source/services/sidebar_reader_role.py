"""Sidebar role from existing election decisions; rendering never elects/probes."""
import sqlite3

from i18n import tr
from services.reader_status import last_reader_decision, reader_runtime_ready, temporary_role


def reader_role_text(polling):
    pending = tr('กำลังตรวจสอบบทบาท', 'Checking role')
    primary = tr('กำลังเป็นผู้อ่านหลัก', 'Acting as primary reader')
    receiver = tr('กำลังเป็นผู้รับข้อมูล', 'Receiving shared data')
    repository = getattr(polling, 'repository', None)
    if repository is None:
        return pending, ''
    slots = [device.slot for device in repository.list(enabled_only=True)]
    if not slots:
        return tr('ยังไม่มีเครื่องพิมพ์ที่เปิดใช้งาน', 'No enabled printers'), ''
    shared = getattr(polling, 'shared_reads', None)
    runtime = getattr(polling, 'peer_network_runtime', None)
    if not reader_runtime_ready(runtime, shared):
        return pending, tr('กำลังตรวจการเชื่อมต่อสมาชิก', 'Checking member connections')
    if shared is None:
        return primary, tr('เครื่องนี้อ่านเครื่องพิมพ์โดยตรง', 'This computer reads printers directly')
    election = shared.router.election
    history = getattr(polling, 'peer_history', None)
    unavailable = {row['member'] for row in history.snapshot() if row.get('error')} if history else set()
    roles, details = [], []
    partial = False
    for slot in slots:
        try:
            owner, incomplete = last_reader_decision(shared, slot)
        except (ValueError, PermissionError, LookupError, sqlite3.Error):
            owner, incomplete = None, False
        if owner in unavailable:
            owner = None
        role = pending if owner is None else primary if owner == election.member_id else receiver
        roles.append(role)
        if owner is not None and incomplete:
            partial = True
            role = temporary_role(reading=role == primary, receiving=role == receiver)
        details.append(f'Slot {slot + 1}: {role}')
    if pending in roles:
        label = pending
    elif partial:
        label = temporary_role(reading=primary in roles, receiving=receiver in roles)
    elif all(role == primary for role in roles):
        label = primary
    elif all(role == receiver for role in roles):
        label = receiver
    else:
        label = tr('กำลังอ่านและรับข้อมูล', 'Reading and receiving data')
    if partial:
        details.append(tr('ติดต่อสมาชิกไม่ครบ อาจมีหลายเครื่องอ่านพร้อมกัน',
                          'Some members could not be reached. Multiple computers may read at the same time.'))
    details.append(tr('บทบาทล่าสุดที่ระบบเลือก อัปเดตตามรอบอ่านและการเชื่อมต่อ',
                      'Last selected role; updated by reading and connection activity'))
    return label, '\n'.join(details)
