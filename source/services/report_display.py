"""Formatting for human-readable report timestamps. Storage and wire formats stay ISO."""
from datetime import datetime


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
