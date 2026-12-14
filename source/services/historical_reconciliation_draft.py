"""Deterministic review-only drafts over the existing native preview model.

No billing/apply/approval adapter. Only catalogued disposable source fixtures are
admitted by the unchanged preview path. The Excel file is a draft, not a report
replacement. Canonical scope groups never have a cross-machine/account total.
"""

import hashlib
import json
import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import CancelledError
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

from services import history_preview_model as model
from services.copy_import import _new_destination, publish_new_directory, source_state
from services.history_preview import stamp
from services.import_preview import PreviewBlocked, ordinary, read_file, unique_object

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "komi.historical.reconciliation-draft.v1"
FILES = ("draft.json", "draft.xlsx", "SHA256SUMS")


def encoded(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf8")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


@dataclass(frozen=True, order=True)
class Selection:
    slot: int
    serial: str
    kind: str
    subject_id: str
    start: date
    end: date

    def record(self):
        return {
            **{k: getattr(self, k) for k in ("slot", "serial", "kind", "subject_id")},
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }


def selections(value):
    if type(value) is not list or not 1 <= len(value) <= 32:
        raise PreviewBlocked("draft_selection_limit")
    result = set()
    for row in value:
        if type(row) is not dict or set(row) != {"slot", "serial", "kind", "subject_id", "start", "end"}:
            raise PreviewBlocked("draft_selection_invalid")
        if (
            type(row["slot"]) is not int
            or row["slot"] not in range(3)
            or not isinstance(row["serial"], str)
            or not row["serial"].strip()
            or len(row["serial"]) > 256
            or row["kind"] not in model.KINDS
            or not isinstance(row["subject_id"], str)
            or len(row["subject_id"]) > 128
            or row["subject_id"].strip() != row["subject_id"]
            or (row["kind"] == "device") != (row["subject_id"] == "")
        ):
            raise PreviewBlocked("draft_selection_invalid")
        start, end = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
        if row["start"] != start.isoformat() or row["end"] != end.isoformat() or not 0 <= (end - start).days <= 365:
            raise PreviewBlocked("draft_selection_invalid")
        result.add(Selection(**{**row, "start": start, "end": end}))
    result = sorted(result)
    if sum((s.end - s.start).days + 1 for s in result) > 5000:
        raise PreviewBlocked("draft_selection_limit")
    for a, b in zip(result, result[1:], strict=False):
        if (a.slot, a.serial, a.kind, a.subject_id) == (b.slot, b.serial, b.kind, b.subject_id) and b.start <= a.end:
            raise PreviewBlocked("draft_overlapping_selection")
    return tuple(result)


def contract():
    names = (
        "services/history_preview.py",
        "services/history_preview_model.py",
        "services/import_preview.py",
        "services/upgrade_baseline_catalog.json",
        "parser.py",
        "database.py",
        "migrations.py",
    )
    return digest(
        {
            **{n: hashlib.sha256((ROOT / "source" / n).read_bytes()).hexdigest() for n in names},
            "engine": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "openpyxl": openpyxl.__version__,
        }
    )


def binding(checked):
    root = Path(checked.source.root).absolute()
    info = ordinary(root, directory=True)
    return {
        "inventory_sha256": checked.inventory_sha256,
        "snapshot_sha256": checked.snapshot_sha256,
        "source_state_sha256": source_state(checked.source),
        "provenance": list(checked.provenance),
        "location_sha256": digest(
            [
                os.path.normcase(str(root.resolve())),
                info.st_dev,
                info.st_ino,
                checked.source.database,
                checked.source.provenance,
            ]
        ),
        "runtime_sha256": contract(),
    }


def current(checked, expected):
    try:
        fresh = model.inspect_copy(checked.source, acknowledged=True)
        valid = fresh == checked and binding(fresh) == expected
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        valid = False
    if not valid:
        raise PreviewBlocked("draft_source_changed_recreate_required")


def integer(value):
    return type(value) in (int, float) and 0 <= value <= 2**53 - 1 and int(value) == value


def checkpoint(cancelled):
    if cancelled is not None and cancelled.is_set():
        raise CancelledError()


def build(checked, chosen, *, cancelled=None, expected_view=None):
    checkpoint(cancelled)
    chosen = selections(chosen)
    if expected_view is not None and (len(chosen) != 1 or not isinstance(expected_view, model.HistoryView)):
        raise PreviewBlocked("draft_preview_changed_reload_required")
    try:
        fingerprint = binding(checked)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        raise PreviewBlocked("draft_source_changed_recreate_required") from None
    current(checked, fingerprint)
    checkpoint(cancelled)
    items, groups = [], []
    evidence_bytes = 0
    for selection in chosen:
        checkpoint(cancelled)
        scope = next(
            (
                s
                for s in checked.scopes
                if (s.slot, s.serial, s.kind, s.subject_id)
                == (selection.slot, selection.serial, selection.kind, selection.subject_id)
            ),
            None,
        )
        if scope is None:
            raise PreviewBlocked("draft_scope_not_in_checked_copy")
        if not scope.first <= selection.start <= selection.end <= scope.last:
            raise PreviewBlocked("invalid_historical_selection")
        try:
            view = model.open_preview(checked, scope, selection.start, selection.end)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            raise PreviewBlocked("draft_source_changed_recreate_required") from None
        checkpoint(cancelled)
        if expected_view is not None and view != expected_view:
            raise PreviewBlocked("draft_preview_changed_reload_required")
        group = {
            "selection": selection.record(),
            "canonical_field": "counter.total.total" if scope.kind == "device" else f"counter.{scope.kind}.total.total",
            "epoch_id": None,
            "changes": 0,
            "matched": 0,
            "excluded": 0,
            "candidate_old_total": 0,
            "candidate_new_total": 0,
            "candidate_delta_total": 0,
            "full_period_total": None,
        }
        group_key = digest(group["selection"])
        for row in view.rows:
            checkpoint(cancelled)
            evidence_bytes += len(row.evidence_text.encode("utf8"))
            if evidence_bytes > 8 * 1024**2:
                raise PreviewBlocked("draft_evidence_limit")
            evidence = json.loads(row.evidence_text, object_pairs_hook=unique_object)
            reasons = list(row.reasons)
            if scope.kind == "public":
                reasons.append("public_requires_separate_review")
            if row.status == "insufficient":
                reasons.append("preview_evidence_insufficient")
            if row.old_value is None:
                reasons.append("old_value_unavailable")
            if not integer(row.old_value) or not integer(row.new_value):
                reasons.append("draft_integer_usage_unverified")
            if not evidence.get("old_source") or not evidence.get("evidence"):
                reasons.append("draft_original_references_missing")
            if row.status != "insufficient":
                opening, closing = evidence.get("opening"), evidence.get("closing")
                if (
                    not integer(opening)
                    or not integer(closing)
                    or closing < opening
                    or closing - opening != row.new_value
                ):
                    reasons.append("draft_endpoint_delta_unverified")
                try:
                    first, last = stamp(evidence["observed_start"]), stamp(evidence["observed_end"])
                    if first >= last:
                        raise ValueError()
                except (ValueError, TypeError, KeyError):
                    reasons.append("draft_observed_interval_unverified")
            category = "excluded" if reasons else "matched" if row.old_value == row.new_value else "changes"
            delta = int(row.new_value) - int(row.old_value) if category != "excluded" else None
            item = {
                "key": digest(
                    [
                        scope.slot,
                        scope.serial,
                        scope.kind,
                        scope.subject_id,
                        group["canonical_field"],
                        row.day.isoformat(),
                    ]
                ),
                "group_key": group_key,
                "slot": scope.slot,
                "serial": scope.serial,
                "subject_type": scope.kind,
                "subject_id": scope.subject_id,
                "canonical_field": group["canonical_field"],
                "epoch_id": None,
                "day": row.day.isoformat(),
                "name": row.name,
                "old_value": row.old_value,
                "new_value": row.new_value,
                "delta": delta,
                "preview_status": row.status,
                "category": category,
                "reasons": sorted(set(reasons)),
                "evidence": evidence,
                "apply_allowed": False,
                "full_calendar_day_proven": False,
                "basis": "retained_observed_interval_only",
            }
            items.append(item)
            group[category] += 1
            if category == "changes":
                group["candidate_old_total"] += int(row.old_value)
                group["candidate_new_total"] += int(row.new_value)
                group["candidate_delta_total"] += delta
        groups.append({"key": group_key, **group})
    current(checked, fingerprint)
    checkpoint(cancelled)
    body = {
        "format": FORMAT,
        "review_only": True,
        "apply_allowed": False,
        "approval_evidence": False,
        "installed_origin_verified": False,
        "monetary_recalculation": False,
        "grand_total": None,
        "full_period_total": None,
        "basis": "retained_observed_interval_only; changes-only subtotals within each canonical selection",
        "fingerprint": fingerprint,
        "selections": [s.record() for s in chosen],
        "groups": groups,
        "items": items,
    }
    if len(encoded(body)) > 16 * 1024**2 - 256:
        raise PreviewBlocked("draft_evidence_limit")
    return {**body, "draft_sha256": digest(body)}


def workbook_bytes(document, *, cancelled=None):
    checkpoint(cancelled)
    book = openpyxl.Workbook()
    book.remove(book.active)

    def sheet(name, headers, rows):
        ws = book.create_sheet(name)
        ws.append(["ร่างตรวจทานเท่านั้น / REVIEW ONLY · ไม่มี apply · observed intervals, no billing or full-day total"])
        ws.append(["Draft SHA-256", document["draft_sha256"]])
        ws.append([])
        ws.append(headers)
        for values in rows:
            checkpoint(cancelled)
            for value in values:
                if isinstance(value, str) and any(
                    not (
                        ord(c) in (9, 10, 13)
                        or 0x20 <= ord(c) <= 0xD7FF
                        or 0xE000 <= ord(c) <= 0xFFFD
                        or 0x10000 <= ord(c) <= 0x10FFFF
                    )
                    for c in value
                ):
                    raise PreviewBlocked("draft_text_not_exportable")
            ws.append(values)
        for row in ws:
            checkpoint(cancelled)
            for cell in row:
                cell.font = Font(name="Prompt", size=11)
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                    cell.number_format = "@"
                elif type(cell.value) in (int, float) and abs(cell.value) > 999999999999999:
                    cell.value = str(int(cell.value))
                    cell.data_type = "s"
                    cell.number_format = "@"
        ws.freeze_panes = "A5"
        if ws.max_row >= 5:
            ws.auto_filter.ref = f"A4:{ws.cell(4, len(headers)).column_letter}{ws.max_row}"
        for column in ws.columns:
            ws.column_dimensions[column[0].column_letter].width = 22

    headers = [
        "Key",
        "Slot",
        "Serial / เครื่อง",
        "Type / ประเภท",
        "ID",
        "Date / วันที่",
        "Name from evidence",
        "Old / เดิม",
        "New / ใหม่",
        "Delta / ผลต่าง",
        "Preview status",
        "Reason codes",
        "Basis",
    ]
    for category, title in (("changes", "Changes"), ("excluded", "Excluded"), ("matched", "Matched")):
        sheet(
            title,
            headers,
            [
                [
                    r["key"],
                    r["slot"],
                    r["serial"],
                    r["subject_type"],
                    r["subject_id"],
                    r["day"],
                    r["name"],
                    r["old_value"],
                    r["new_value"],
                    r["delta"],
                    r["preview_status"],
                    ", ".join(r["reasons"]),
                    r["basis"],
                ]
                for r in document["items"]
                if r["category"] == category
            ],
        )
    sheet(
        "Scopes",
        [
            "Group key",
            "Slot",
            "Serial",
            "Type",
            "ID",
            "Start",
            "End",
            "Changes",
            "Matched",
            "Excluded",
            "Changes old only",
            "Changes new only",
            "Changes delta only",
            "Full period (unproven)",
        ],
        [
            [
                g["key"],
                *[g["selection"][k] for k in ("slot", "serial", "kind", "subject_id", "start", "end")],
                *[
                    g[k]
                    for k in (
                        "changes",
                        "matched",
                        "excluded",
                        "candidate_old_total",
                        "candidate_new_total",
                        "candidate_delta_total",
                        "full_period_total",
                    )
                ],
            ]
            for g in document["groups"]
        ],
    )
    evidence = []
    for row in document["items"]:
        text = encoded(row["evidence"]).decode("utf8")
        evidence.extend([row["key"], i // 30000 + 1, text[i : i + 30000]] for i in range(0, len(text), 30000))
    sheet("Evidence", ["Item key", "Part", "Inert evidence JSON / not commands"], evidence)
    raw = BytesIO()
    checkpoint(cancelled)
    book.save(raw)
    book.close()
    checkpoint(cancelled)
    # Normalize generated ZIP/core-property timestamps; never parse an input XLSX.
    normalized = BytesIO()
    with (
        zipfile.ZipFile(raw) as source,
        zipfile.ZipFile(normalized, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as dest,
    ):
        for name in sorted(source.namelist()):
            checkpoint(cancelled)
            value = source.read(name)
            if name == "docProps/core.xml":
                tree = ET.fromstring(value)
                for tag in ("created", "modified"):
                    for node in tree.iter("{http://purl.org/dc/terms/}" + tag):
                        node.text = "2000-01-01T00:00:00Z"
                value = ET.tostring(tree, encoding="utf-8")
            entry = zipfile.ZipInfo(name, (2000, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            dest.writestr(entry, value, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return normalized.getvalue()


def export(checked, chosen, destination, *, cancelled=None, expected_view=None):
    checkpoint(cancelled)
    destination = _new_destination(destination, (checked.source.root, ROOT))
    document = build(checked, chosen, cancelled=cancelled, expected_view=expected_view)
    workbook = workbook_bytes(document) if cancelled is None else workbook_bytes(document, cancelled=cancelled)
    checkpoint(cancelled)
    content = {"draft.json": encoded(document), "draft.xlsx": workbook}
    content["SHA256SUMS"] = "".join(
        hashlib.sha256(value).hexdigest() + "  " + name + "\n" for name, value in content.items()
    ).encode()
    with tempfile.TemporaryDirectory(prefix=".komi-review-draft-", dir=destination.parent) as temp:
        work = Path(temp) / "package"
        work.mkdir()
        for name, value in content.items():
            checkpoint(cancelled)
            with (work / name).open("xb") as f:
                f.write(value)
                f.flush()
                os.fsync(f.fileno())
        current(checked, document["fingerprint"])
        # Cancellation is cooperative until publication. Once publication wins,
        # return success; never remove a completed package on a late request.
        checkpoint(cancelled)
        publish_new_directory(work, destination)
    return document


def read_json(path):
    path = Path(path).absolute()
    ordinary(path)
    if path.stat().st_size > 16 * 1024**2:
        raise PreviewBlocked("draft_file_limit")
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique_object)


def recheck(source, folder, *, acknowledged=False):
    folder = Path(folder).absolute()
    ordinary(folder, directory=True)
    if set(p.name for p in folder.iterdir()) != set(FILES):
        raise PreviewBlocked("draft_package_file_set_changed")
    before = {n: read_file(folder / n) for n in FILES}
    saved = read_json(folder / "draft.json")
    if type(saved) is not dict or saved.get("format") != FORMAT:
        raise PreviewBlocked("invalid_review_draft")
    checked = model.inspect_copy(source, acknowledged=acknowledged)
    rebuilt = build(checked, saved["selections"])
    if saved != rebuilt:
        raise PreviewBlocked("draft_stale_or_modified_recreate_required")
    expected = {"draft.json": encoded(rebuilt), "draft.xlsx": workbook_bytes(rebuilt)}
    expected["SHA256SUMS"] = "".join(
        hashlib.sha256(v).hexdigest() + "  " + n + "\n" for n, v in expected.items()
    ).encode()
    if any(before[n]["sha256"] != hashlib.sha256(v).hexdigest() for n, v in expected.items()) or before != {
        n: read_file(folder / n) for n in FILES
    }:
        raise PreviewBlocked("draft_stale_or_modified_recreate_required")
    current(checked, rebuilt["fingerprint"])
    return {
        "status": "current_for_review_only",
        "draft_sha256": rebuilt["draft_sha256"],
        "apply_allowed": False,
        "approval_evidence": False,
    }
