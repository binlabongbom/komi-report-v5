"""Display observed identities without manufacturing missing user totals.

This presentation-only projection never writes history or changes counters.
BW, paper, document and physical-print meters may overlap and are not aliases
for an explicit cumulative Total.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from komi_snmp_profiler.subject_identity import counter_name_is_placeholder, prefer_subject_name
from services.runtime_snapshots import RuntimeCounterRow


@dataclass(frozen=True)
class SubjectPreviewRow:
    subject_type: str
    subject_id: str
    subject_name: str
    total: int | float | None
    total_state: str
    counters: tuple[RuntimeCounterRow, ...]
    name_confirmed: bool = False

    def operation_total(self, operation: str) -> tuple[int | float | None, str]:
        kinds = (self.subject_type, "account") if self.subject_type == "track" else (self.subject_type,)
        suffixes = ("scan_fax.document_read_total", "scan_fax.scan_total", "scan.total") if operation == "scan" else (
            f"{operation}.total",
        )
        for suffix in suffixes:
            fields = {f"counter.{kind}.{suffix}" for kind in kinds}
            value, state = _observed_total([row for row in self.counters if row.canonical_field in fields])
            if state != "missing":
                return value, state
        return None, "missing"


def _observed_total(rows: list[RuntimeCounterRow]) -> tuple[int | float | None, str]:
    if not rows:
        return None, "missing"
    values = set()
    for row in rows:
        count = row.count
        if isinstance(count, bool) or not isinstance(count, (int, float)) or not isfinite(count) or count < 0:
            return None, "invalid"
        values.add(count)
    if len(values) != 1:
        return None, "conflicting"
    return values.pop(), "available"


def build_subject_preview_rows(rows: tuple[RuntimeCounterRow, ...]) -> tuple[SubjectPreviewRow, ...]:
    grouped: dict[tuple[str, str], list[RuntimeCounterRow]] = {}
    for index, row in enumerate(rows):
        kind = str(row.subject_type or "").strip().lower()
        if kind not in {"user", "account", "track"}:
            continue
        sid = str(row.subject_id or "").strip()
        name = str(row.subject_name or "").strip()
        # Equal names never merge different IDs. With no identity at all,
        # keep the observation separate rather than merging unknown accounts.
        identity = f"id:{sid}" if sid else (f"name:{name}" if name else f"unknown:{index}")
        grouped.setdefault((kind, identity), []).append(row)

    result = []
    for (kind, _identity), observations in grouped.items():
        sid = str(observations[0].subject_id or "").strip()
        name = ""
        reported = set()
        unique: dict[RuntimeCounterRow, None] = {}
        for row in observations:
            name = prefer_subject_name(sid, name, row.subject_name)
            if row.subject_name_source and not counter_name_is_placeholder(row):
                reported.add(str(row.subject_name).strip())
            unique.setdefault(row, None)
        if len(reported) == 1:
            name = next(iter(reported))
        elif reported:
            # ข้อมูลขัดแย้งกันในรอบเดียวกัน อย่าเลือกชื่อตามลำดับแถว
            name = sid
        counters = tuple(unique)
        total, state = _observed_total([row for row in counters if row.canonical_field == f"counter.{kind}.total.total"])
        result.append(SubjectPreviewRow(kind, sid, name or sid or "Unknown", total, state, counters,
                                        name_confirmed=len(reported) == 1))
    return tuple(result)
