"""Human-readable report timestamps and printer names. Stored identities stay unchanged."""
from collections import Counter
from datetime import datetime


def distinct_printer_labels(labels: dict[tuple[int, str], str]) -> dict[tuple[int, str], str]:
    """แยกชื่อจุดติดตั้งที่ใช้ซ้ำโดยแสดงท้าย Serial เช่นเดียวกับตารางมิเตอร์เดิม"""
    counts = Counter(label.strip().casefold() for label in labels.values())
    result = {}
    for key, name in labels.items():
        slot, identity = key
        if counts[name.strip().casefold()] > 1:
            serial = identity[7:].strip() if identity.startswith("serial:") else ""
            suffix = f"••••{serial[-4:]}" if serial else f"Slot {slot + 1}"
            name = f"{name} · {suffix}"
        result[key] = name
    # เครื่องที่ลงท้ายเหมือนกันต้องยังแยกแถวได้ โดยไม่ต้องเปิดเผย Serial เต็ม
    duplicates = Counter(name.casefold() for name in result.values())
    order = Counter()
    for key in sorted(result):
        label = result[key].casefold()
        if duplicates[label] > 1:
            order[label] += 1
            result[key] += f" · #{order[label]}"
    return result


def format_report_timestamp(value: str | None, *, keep_seconds: bool = False) -> str:
    if not value:
        return "—"
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return value
    if keep_seconds:
        return f"{stamp:%d/%m/%Y} {stamp.timetz().isoformat()}"
    return f"{stamp:%d/%m/%Y %H:%M}"
