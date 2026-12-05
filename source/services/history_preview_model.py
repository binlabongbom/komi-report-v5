"""Native UI adapter over verified-copy previews; no Qt or external report loader.

Every operation revalidates the selected copy. The discovery receipt binds the
selection to the same DB, manifest and file inventory before any row is shown.
No path, HTML, rich content, command or callback from a report is interpreted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from services.history_preview import KINDS, captured, documents, historical_preview, inventory_digest, number
from services.import_preview import PreviewBlocked, preview_import


@dataclass(frozen=True)
class CopySelection:
    root: Path
    database: str
    provenance: str


@dataclass(frozen=True, order=True)
class HistoryScope:
    slot: int
    serial: str
    kind: str
    subject_id: str
    first: date
    last: date


@dataclass(frozen=True)
class CheckedCopy:
    source: CopySelection
    inventory_sha256: str
    snapshot_sha256: str
    provenance: tuple[str, str, str]
    scopes: tuple[HistoryScope, ...]

    @property
    def version(self):
        return self.provenance[0]


@dataclass(frozen=True)
class HistoryRow:
    day: date
    name: str | None
    old_value: int | float | None
    new_value: int | float | None
    status: str
    reasons: tuple[str, ...]
    evidence_text: str


@dataclass(frozen=True)
class HistoryView:
    rows: tuple[HistoryRow, ...]


def checked_header(report):
    if type(report) is not dict:
        raise PreviewBlocked("invalid_preview_model")
    if report.get("status") != "preview_complete" or report.get("source_unchanged") is not True:
        issues = report.get("issues", [])
        code = issues[0] if issues and re.fullmatch(r"[a-z_]{1,100}", str(issues[0])) else "copy_or_record_unavailable"
        raise PreviewBlocked(code)
    provenance = report.get("provenance", {})
    snapshot = report.get("snapshot", {})
    if type(provenance) is not dict or type(snapshot) is not dict:
        raise PreviewBlocked("invalid_preview_model")
    if (
        provenance.get("fixture_record_matches") is not True
        or provenance.get("installed_origin_verified") is not False
        or provenance.get("authority") != "catalogued-source-fixture-only"
        or snapshot.get("integrity") != "ok"
        or not re.fullmatch("[0-9a-f]{64}", str(snapshot.get("sha256", "")))
    ):
        raise PreviewBlocked("invalid_preview_model")
    return (
        str(provenance["declared_version"]),
        str(provenance["catalogued_source_ref"]),
        str(provenance["source_tree"]),
    )


def _scan(conn, path):
    scopes = {}

    def retain(slot, serial, kind, subject_id, day):
        if not serial:
            return
        if (
            type(slot) is not int
            or slot not in range(3)
            or not isinstance(serial, str)
            or len(serial) > 256
            or kind not in KINDS
            or not isinstance(subject_id, str)
            or len(subject_id) > 128
            or (kind != "device" and not subject_id)
        ):
            raise PreviewBlocked("historical_scope_unavailable")
        day = date.fromisoformat(day)
        key = slot, serial, kind, subject_id
        old = scopes.get(key, (day, day))
        scopes[key] = min(old[0], day), max(old[1], day)
        if len(scopes) > 1000:
            raise PreviewBlocked("history_evidence_limit")

    for slot in range(3):
        for item in documents(conn, path, "raw", slot, date.max):
            row = item["row"]
            kind = row["subject_type"] or "device"
            field = "counter.total.total" if kind == "device" else f"counter.{kind}.total.total"
            if kind in KINDS and row["canonical_field"] == field:
                retain(slot, row["device_serial_snapshot"], kind, row["subject_id"], row["record_date"])
        for family in ("device", "subject"):
            for item in documents(conn, path, family, slot, date.max):
                row = item["row"]
                kind = "device" if family == "device" else row["subject_type"]
                if kind in KINDS:
                    retain(
                        slot, captured(row), kind, "" if family == "device" else row["subject_id"], row["record_date"]
                    )
    ledger = conn.execute(
        "SELECT device_slot,device_serial_snapshot,record_date FROM billing_ledger WHERE source_daily_record_id IS NOT NULL LIMIT 10001"
    ).fetchall()
    if len(ledger) > 10000:
        raise PreviewBlocked("history_evidence_limit")
    for slot, serial, day in ledger:
        retain(slot, serial, "device", "", day)
    return [
        dict(slot=k[0], serial=k[1], kind=k[2], subject_id=k[3], first=v[0].isoformat(), last=v[1].isoformat())
        for k, v in sorted(scopes.items())
    ]


def inspect_copy(source: CopySelection, *, acknowledged: bool) -> CheckedCopy:
    with TemporaryDirectory(prefix="komi-history-ui-check-") as folder:
        report = preview_import(
            source.root,
            source.database,
            source.provenance,
            Path(folder) / "output",
            sanitized_copy=acknowledged,
            _inspect_snapshot=_scan,
        )
    provenance = checked_header(report)
    scopes = tuple(
        HistoryScope(**{**row, "first": date.fromisoformat(row["first"]), "last": date.fromisoformat(row["last"])})
        for row in report["inspection"]
    )
    return CheckedCopy(source, inventory_digest(report["inventory"]), report["snapshot"]["sha256"], provenance, scopes)


def validate_view(report, scope, start, end):
    checked_header(report)
    if not scope.first <= start <= end <= scope.last or (end - start).days > 365:
        raise PreviewBlocked("invalid_preview_model")
    if (
        report.get("apply_allowed") is not False
        or report.get("monetary_recalculation") is not False
        or report.get("collector_started") is not False
        or report.get("full_selected_period_confirmed") is not False
        or report.get("period_total") is not None
        or type(report.get("rows")) is not list
        or len(report["rows"]) != (end - start).days + 1
    ):
        raise PreviewBlocked("invalid_preview_model")
    rows = []
    for index, row in enumerate(report["rows"]):
        if type(row) is not dict or type(row.get("slot")) is not int:
            raise PreviewBlocked("invalid_preview_model")
        if (
            row.get("day") != date.fromordinal(start.toordinal() + index).isoformat()
            or (row.get("slot"), row.get("serial"), row.get("subject_type") or "device", row.get("subject_id") or "")
            != (scope.slot, scope.serial, scope.kind, scope.subject_id)
            or row.get("scope") != "retained_observed_interval_only"
            or row.get("apply_allowed") is not False
            or row.get("full_calendar_day_proven") is not False
            or row.get("requested_epoch") is not None
        ):
            raise PreviewBlocked("invalid_preview_model")
        old, new, status = row.get("old_value"), row.get("new_value"), row.get("status")
        if (
            any(value is not None and number(value) is None for value in (old, new))
            or status not in {"matched", "recomputable", "insufficient"}
            or (status == "insufficient" and new is not None)
            or (status != "insufficient" and new is None)
            or (status == "matched" and (old is None or old != new))
        ):
            raise PreviewBlocked("invalid_preview_model")
        name, reasons = row.get("name"), row.get("reasons")
        if (
            (name is not None and (not isinstance(name, str) or len(name) > 4096))
            or type(reasons) is not list
            or len(reasons) > 100
            or any(not isinstance(r, str) or not re.fullmatch("[a-z_]{1,100}", r) for r in reasons)
            or (status == "insufficient" and not reasons)
        ):
            raise PreviewBlocked("invalid_preview_model")
        refs = row.get("evidence")
        if type(refs) is not list or len(refs) > 10000:
            raise PreviewBlocked("invalid_preview_model")
        old_source = row.get("old_source")
        if old_source is not None and type(old_source) is not dict:
            raise PreviewBlocked("invalid_preview_model")
        all_refs = refs + (old_source.get("evidence", [old_source]) if isinstance(old_source, dict) else [])
        for ref in all_refs:
            if (
                type(ref) is not dict
                or ref.get("table")
                not in {"daily_raw_counter_records", "daily_meter_records", "daily_subject_records", "billing_ledger"}
                or not re.fullmatch("[0-9a-f]{64}", str(ref.get("row_sha256", "")))
            ):
                raise PreviewBlocked("invalid_preview_model")
        evidence = {
            key: row.get(key)
            for key in (
                "day",
                "serial",
                "subject_type",
                "subject_id",
                "name",
                "evidence",
                "old_source",
                "opening",
                "closing",
                "observed_start",
                "observed_end",
                "old_notes",
            )
        }
        # Only plain, bounded text reaches Qt. Embedded paths stay inert strings.
        try:
            encoded = json.dumps(evidence, ensure_ascii=False, indent=2, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            raise PreviewBlocked("invalid_preview_model") from None
        if len(encoded) > 256000:
            raise PreviewBlocked("history_evidence_limit")
        rows.append(HistoryRow(date.fromisoformat(row["day"]), name, old, new, status, tuple(reasons), encoded))
    return HistoryView(tuple(rows))


def open_preview(checked: CheckedCopy, scope: HistoryScope, start: date, end: date) -> HistoryView:
    if scope not in checked.scopes or not scope.first <= start <= end <= scope.last or (end - start).days > 365:
        raise PreviewBlocked("invalid_historical_selection")
    source = checked.source
    with TemporaryDirectory(prefix="komi-history-ui-preview-") as folder:
        report = historical_preview(
            source.root,
            source.database,
            source.provenance,
            Path(folder) / "output",
            sanitized_copy=True,
            slot=scope.slot,
            serial=scope.serial,
            kind=scope.kind,
            subject_id=scope.subject_id,
            start=start.isoformat(),
            end=end.isoformat(),
        )
    provenance = checked_header(report)
    if (
        provenance != checked.provenance
        or report.get("inventory_sha256") != checked.inventory_sha256
        or report["snapshot"]["sha256"] != checked.snapshot_sha256
    ):
        raise PreviewBlocked("source_changed_since_review")
    return validate_view(report, scope, start, end)
