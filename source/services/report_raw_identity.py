"""Physical printer keys shared by Legacy screen and Excel counter columns."""


def raw_device_identity(slot, serial, name):
    normalized_serial = str(serial or "").strip().casefold()
    if normalized_serial:
        return f"serial:{normalized_serial}"
    return f"unknown:{slot}:{str(name or '').strip().casefold()}"


def raw_device_key(record):
    slot = int(record.device_slot)
    return slot, raw_device_identity(slot, record.device_serial_snapshot, record.device_name_snapshot)
