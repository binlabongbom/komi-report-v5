"""Forget transient physical-meter state after a reviewed Slot boundary."""

from services.error_codes import ERROR_CODES


def serial_issue(error):
    """อ่านสถานะยืนยันเครื่องเฉพาะจากผลตรวจ SNMP ที่โปรแกรมบันทึกไว้"""
    for part in (error or '').split('\n\n'):
        lines = part.splitlines()
        if len(lines) < 6 or lines[0] != 'KOMI Diagnostic v1' or lines[5] != 'ขั้นตอน: SNMP / Probe':
            continue
        key = lines[4].removeprefix('Code: ')
        if (key in {'snmp_serial_changed', 'snmp_serial_missing'}
                and lines[3] == 'Error Code: ' + ERROR_CODES[key]):
            return key
    return ''


def usable_serial(value):
    serial = str(value or '').strip()
    return '' if serial.upper() in {'-', '—', 'UNKNOWN', 'N/A'} else serial


def invalidate_device_runtime(conn, slot):
    # Keep credentials and immutable history. A raw total from the previous
    # epoch must not suppress the first Web read after a same-serial reset.
    conn.execute('''UPDATE devices SET connection_status='pending',last_checked_at=NULL,
        last_success_at=NULL,last_error='',last_total=NULL WHERE slot=?''', (slot,))


def polling_scope(device):
    from database import _open
    with _open(commit=False) as conn:
        # รุ่นก่อนหน้าอาจเคยบันทึก Serial ที่ตอบ SNMP ทับค่าอุปกรณ์ก่อนผู้ใช้ยืนยัน
        row = conn.execute('''SELECT h.epoch_id,
            json_extract(e.document_json, '$.document.baseline_event.payload.serial')
            FROM slot_meter_heads h JOIN slot_meter_epochs e ON e.id=h.epoch_id
            WHERE h.device_slot=?''', (device.slot,)).fetchone()
    return device.host, device.serial, row[0] if row else None, row[1] if row else None
