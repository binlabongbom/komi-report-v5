"""Read-only comparison of retained historical intervals, never billing repair.

The verified import-preview snapshot owns admission and lifetime. This adapter
uses exact historical serial/type/ID, report archive/revision precedence, the
ledger reader and the parser's counter difference after conservative guards.
It never reads a current meter or joins independent daily/epoch intervals.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from services.import_preview import PreviewBlocked, preview_import

THAI = timezone(timedelta(hours=7), "Asia/Bangkok")
LABELS = {"matched": "ตรงแล้ว", "recomputable": "คำนวณใหม่ได้", "insufficient": "ข้อมูลไม่พอ"}
KINDS = {"device", "user", "track", "account", "public"}


def inventory_digest(items):
    """Bind a preview to the checked file paths, sizes and bytes, not HTML."""
    encoded = json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def obj(value):
    result = json.loads(value or "{}")
    if not isinstance(result, dict):
        raise ValueError("object_required")
    return result


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) and 0 <= value <= 2**53 - 1 else None


def stamp(value):
    if not isinstance(value, str) or len(value) > 128:
        raise ValueError("timestamp_unavailable")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("timestamp_offset_unavailable")
    return result.astimezone(THAI)


def reference(row, table, origin):
    raw = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return {"table": table, "row_id": row.get("id"), "origin": origin,
            "row_sha256": hashlib.sha256(raw).hexdigest(), "source_path": row.get("source_path"),
            "source_name": row.get("source_name")}


def table_exists(conn, name):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def documents(conn, path, kind, slot, end):
    table = {"raw": "daily_raw_counter_records", "subject": "daily_subject_records", "device": "daily_meter_records"}[kind]
    cursor = conn.execute(f'SELECT * FROM "{table}" WHERE device_slot=? AND record_date<=? ORDER BY record_date,id LIMIT 10001', (slot, end.isoformat()))
    columns = [c[0] for c in cursor.description]
    items = [{"row": dict(zip(columns, row, strict=True)), "origin": "retained_hot_row", "period": None} for row in cursor]
    if kind in {"raw", "subject"} and table_exists(conn, "report_detail_archives"):
        count = conn.execute("SELECT COUNT(*) FROM report_detail_archives WHERE kind=? AND first_day<=?", (kind, end.isoformat())).fetchone()[0]
        if count > 32:
            raise PreviewBlocked("history_evidence_limit")
        from services.report_detail_archive import ReportDetailArchive
        for item in ReportDetailArchive(path).details(conn, kind, [slot], end=end):
            items.append({**item, "origin": "verified_report_detail_archive"})
            if len(items) > 10000:
                raise PreviewBlocked("history_evidence_limit")
    if len(items) > 10000:
        raise PreviewBlocked("history_evidence_limit")
    if kind in {"raw", "subject"} and table_exists(conn, "report_detail_revisions"):
        from services.report_detail_amendment import effective_documents
        items = effective_documents(conn, kind, items, [slot], end=end)
    return items


def captured(row):
    from services.monthly_history import _source_identity
    return _source_identity(row.get("source_json", "{}"), row["device_slot"])[2]


def _unsafe(row):
    if row.get("incomplete") or row.get("reset_count"):
        return "reset_or_incomplete_evidence"
    from services.raw_counter_history import _review_metadata
    if "counter_review_json" in row:
        if row.get("counter_review_json") is None or row.get("counter_resolutions_json") is None:
            return "raw_review_metadata_missing"
        if any(_review_metadata(row["counter_review_json"], row["counter_resolutions_json"])[:2]):
            return "counter_review_requires_original_events"
    source = obj(row.get("source_json"))
    for key in ("resets", "reset_detected", "counter_review", "counter_resolutions", "identity_conflict",
                "identity_baseline_mismatch", "replacement_candidate", "slot_replacements", "device_segments",
                "ordering_issues", "out_of_order", "cache_corruption", "normalization_rebaseline", "report_amendment"):
        if source.get(key):
            return "reset_identity_order_or_revision_review"
    reconciliation = source.get("reconciliation")
    if source.get("unsafe_reconciliation_seen") or (isinstance(reconciliation, dict) and reconciliation.get("billing_safe") is not True):
        return "counter_relationships_require_review"
    if source.get("slot_epoch") is not None:
        return "epoch_bound_original_events_required"
    return None


def unsafe(row):
    try:
        return _unsafe(row)
    except (ValueError, TypeError, KeyError):
        return "unreadable_evidence_metadata"


def compare_snapshot(conn, path, *, slot, serial, start, end, kind, subject_id, epoch):
    from database import report_read_database
    from komi_snmp_profiler.subject_identity import subject_name_is_placeholder
    from parser import compute_diff
    from services.monthly_history import _load_ledger_days
    field = "counter.total.total" if kind == "device" else f"counter.{kind}.total.total"
    raw_kind = "" if kind == "device" else kind
    raw = [item for item in documents(conn, path, "raw", slot, end)
           if (item["row"]["device_serial_snapshot"], item["row"]["subject_type"], item["row"]["subject_id"], item["row"]["canonical_field"])
           == (serial, raw_kind, subject_id, field)]
    source_kind = "device" if kind == "device" else "subject"
    source_documents = documents(conn, path, source_kind, slot, end)
    summaries = [item for item in source_documents
                 if captured(item["row"]) == serial
                 and (kind == "device" or (item["row"]["subject_type"], item["row"]["subject_id"]) == (kind, subject_id))]
    with report_read_database(path):
        ledger = _load_ledger_days([slot], period_start=start, period_end=end) if kind == "device" else {}
    epoch_present = False
    if table_exists(conn, "slot_meter_epochs"):
        columns = {r[1] for r in conn.execute("PRAGMA table_info(slot_meter_epochs)")}
        column = "device_slot" if "device_slot" in columns else "slot" if "slot" in columns else None
        epoch_present = bool(conn.execute(f'SELECT 1 FROM slot_meter_epochs WHERE "{column}"=? LIMIT 1', (slot,)).fetchone()) if column else bool(conn.execute("SELECT 1 FROM slot_meter_epochs LIMIT 1").fetchone())
    result = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        items = [i for i in raw if i["row"]["record_date"] == day.isoformat()]
        saved = [i for i in summaries if i["row"]["record_date"] == day.isoformat()]
        row = {"day": day.isoformat(), "slot": slot, "serial": serial, "subject_type": raw_kind,
               "subject_id": subject_id or None, "canonical_field": field, "requested_epoch": epoch,
               "old_value": None, "new_value": None, "name": None, "status": "insufficient",
               "reasons": [], "old_notes": [], "evidence": [], "full_calendar_day_proven": False,
               "scope": "retained_observed_interval_only", "apply_allowed": False}
        old_days = [v for v in ledger.values() if v.record_date == day and v.device_serial_snapshot == serial]
        if kind == "device" and len(old_days) == 1:
            old = old_days[0]
            ids = [r[0] for r in conn.execute("SELECT id FROM billing_ledger WHERE source_daily_record_id=? ORDER BY id", (old.source_daily_record_id,))]
            row["old_source"] = {"table": "billing_ledger", "row_ids": ids, "reader": "monthly_history._load_ledger_days", "latest_kind": old.latest_kind}
            audit = conn.execute("SELECT * FROM billing_ledger WHERE source_daily_record_id=? ORDER BY id", (old.source_daily_record_id,))
            columns = [r[0] for r in audit.description]
            row["old_source"]["evidence"] = [reference(dict(zip(columns, r, strict=True)), "billing_ledger", "canonical_old_report") for r in audit]
            if old.latest_kind in {"posting", "replacement"}:
                try:
                    row["old_value"] = number(obj(old.delta_json).get(field))
                except (ValueError, TypeError):
                    row["old_notes"].append("old_projection_unreadable")
            elif old.latest_kind == "reversal":
                row["reasons"].append("intentionally_reversed_report")
        elif kind != "device" and len(saved) == 1:
            row["old_value"] = number(saved[0]["row"].get("delta_total"))
            row["old_source"] = reference(saved[0]["row"], "daily_subject_records", saved[0].get("origin", "effective_report_revision"))
        if "old_source" not in row:
            row["old_source"] = None
            row["old_notes"].append("old_report_value_unavailable")
        if len(saved) > 1 or len(old_days) > 1:
            row["reasons"].append("ambiguous_saved_projection")
        if subject_id.startswith("name:"):
            row["reasons"].append("subject_identity_unverified")
        if any(i["row"]["record_date"] == day.isoformat() and not captured(i["row"])
               and (kind == "device" or (i["row"]["subject_type"], i["row"]["subject_id"]) == (kind, subject_id))
               for i in source_documents):
            row["reasons"].append("unattributed_historical_identity")
        candidates = []
        for item in items:
            record = item["row"]
            pair = {"opening": record.get("opening_value"), "closing": record.get("closing_value"),
                    "first": record.get("first_success"), "last": record.get("last_success"), "record": record}
            row["evidence"].append(reference(record, "daily_raw_counter_records", item.get("origin", "effective_report_revision")))
            # A carried opening must use its actual previous closing timestamp,
            # never the new day's first-success time or a current device value.
            prior = [i for i in raw if i["row"]["record_date"] < day.isoformat()]
            if prior:
                latest_day = max(i["row"]["record_date"] for i in prior)
                anchors = [i for i in prior if i["row"]["record_date"] == latest_day]
                anchor_saved = [i for i in summaries if i["row"]["record_date"] == latest_day]
                signatures = {(i["row"]["closing_value"], i["row"]["last_success"]) for i in anchors}
                if len(signatures) != 1 or any(unsafe(i["row"]) for i in (*anchors, *anchor_saved)):
                    row["reasons"].append("ambiguous_or_unsafe_opening_anchor")
                else:
                    value, at = next(iter(signatures))
                    if value != pair["opening"]:
                        row["reasons"].append("opening_does_not_match_previous_evidence")
                    else:
                        pair["first"] = at
                        row["evidence"].extend(reference(i["row"], "daily_raw_counter_records", "previous_captured_closing") for i in anchors)
            candidates.append(pair)
        if not candidates and len(saved) == 1:
            record = saved[0]["row"]
            if kind == "device":
                opening, closing = obj(record.get("opening_json")).get(field), obj(record.get("closing_json")).get(field)
            else:
                if obj(record.get("source_json")).get("canonical_field") != field:
                    row["reasons"].append("canonical_counter_unverified")
                opening, closing = record.get("opening_total"), record.get("closing_total")
            first = record.get("first_success")
            prior = [i for i in summaries if i["row"]["record_date"] < day.isoformat()]
            if prior:
                latest_day = max(i["row"]["record_date"] for i in prior)
                anchors = [i for i in prior if i["row"]["record_date"] == latest_day]
                if len(anchors) != 1 or unsafe(anchors[0]["row"]):
                    row["reasons"].append("ambiguous_or_unsafe_opening_anchor")
                else:
                    previous = anchors[0]["row"]
                    value = obj(previous.get("closing_json")).get(field) if kind == "device" else previous.get("closing_total")
                    if value != opening:
                        row["reasons"].append("opening_does_not_match_previous_evidence")
                    else:
                        first = previous.get("last_success")
                        row["evidence"].append(reference(previous, "daily_meter_records" if kind == "device" else "daily_subject_records", "previous_captured_closing"))
            candidates.append({"opening": opening, "closing": closing, "first": first,
                               "last": record.get("last_success"), "record": record})
            row["evidence"].append(reference(record, "daily_meter_records" if kind == "device" else "daily_subject_records", "retained_endpoint_pair"))
        for item in saved:
            reason = unsafe(item["row"])
            if reason:
                row["reasons"].append(reason)
            if kind != "device" and obj(item["row"].get("source_json")).get("canonical_field") != field:
                row["reasons"].append("canonical_counter_unverified")
        if epoch is not None or epoch_present:
            row["reasons"].append("epoch_bound_original_events_required")
        names = {str(i["row"].get("device_name_snapshot" if kind == "device" else "subject_name") or "").strip() for i in items}
        if kind != "device":
            names.update(str(i["row"].get("subject_name") or "").strip() for i in saved)
        names = {name for name in names if name and not subject_name_is_placeholder(subject_id, name)}
        if len(names) == 1:
            row["name"] = next(iter(names))
        if len(names) > 1:
            row["name_review"] = "conflicting_recorded_names_not_resolved"
        checked = []
        for pair in candidates:
            reason = unsafe(pair["record"])
            if reason:
                row["reasons"].append(reason)
            # A previous-day anchor cannot repair malformed timestamps on the
            # current record. Validate that record before substituting an anchor.
            try:
                recorded_first = stamp(pair["record"].get("first_success"))
                recorded_last = stamp(pair["record"].get("last_success"))
                if (recorded_first > recorded_last or recorded_first.date() != day
                        or recorded_last.date() != day):
                    raise ValueError()
            except (ValueError, TypeError):
                row["reasons"].append("recorded_observation_times_unverified")
            opening, closing = number(pair["opening"]), number(pair["closing"])
            if opening is None or closing is None:
                row["reasons"].append("opening_or_closing_unavailable")
                continue
            if closing < opening:
                row["reasons"].append("counter_decreased_reset_unconfirmed")
                continue
            if pair["record"].get("sample_count", 0) < 2:
                row["reasons"].append("first_cumulative_is_not_usage")
                continue
            try:
                first, last = stamp(pair["first"]), stamp(pair["last"])
                if first >= last or first < datetime.combine(start, time.min, THAI) or last >= datetime.combine(end + timedelta(days=1), time.min, THAI) or last.date() != day:
                    raise ValueError()
            except (ValueError, TypeError):
                row["reasons"].append("observed_interval_not_proven_within_selection")
                continue
            checked.append((opening, closing, first.isoformat(), last.isoformat()))
        if not checked:
            row["reasons"].append("no_verified_endpoint_pair")
        elif len(set(checked)) != 1:
            row["reasons"].append("conflicting_original_endpoints")
        elif not row["reasons"]:
            opening, closing, first, last = checked[0]
            # Only a prevalidated, physically scoped total enters compute_diff.
            # Its defaults/reset clamp/name-based account join are never used.
            row["new_value"] = compute_diff({"summary": {"total": opening}}, {"summary": {"total": closing}})["total"]
            row["opening"], row["closing"] = opening, closing
            row["observed_start"], row["observed_end"] = first, last
            row["status"] = "matched" if row["old_value"] is not None and row["old_value"] == row["new_value"] else "recomputable"
        row["reasons"] = sorted(set(row["reasons"]))
        row["status_label"] = LABELS[row["status"]]
        result.append(row)
    return {"format": 1, "title": "ตรวจยอดจากสำเนาฐานข้อมูล", "rows": result,
            "status_counts": dict(Counter(r["status"] for r in result)), "period_total": None,
            "monetary_recalculation": False, "full_selected_period_confirmed": False,
            "apply_allowed": False, "collector_started": False,
            "epoch_adapter": "legacy_retained_pairs_only; reviewed epoch journal adapter not enabled",
            "basis": "retained_canonical_counter_endpoints; not an original-export parser or billing approval"}


def historical_preview(source_root, database, provenance, output, *, slot, serial, start, end,
                       kind="device", subject_id="", epoch=None, sanitized_copy=False):
    try:
        start, end = date.fromisoformat(start), date.fromisoformat(end)
        if (type(slot) is not int or slot not in range(3) or kind not in KINDS or not serial.strip()
                or len(serial) > 256 or end < start or (end-start).days > 365
                or (kind == "device" and subject_id) or (kind != "device" and (not subject_id or subject_id.strip() != subject_id))
                or len(subject_id) > 128 or (epoch is not None and (not epoch or len(epoch) > 128))):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise PreviewBlocked("invalid_historical_selection") from None

    def inspect(conn, path):
        return compare_snapshot(conn, path, slot=slot, serial=serial, start=start, end=end,
                                kind=kind, subject_id=subject_id, epoch=epoch)

    report = preview_import(source_root, database, provenance, output, sanitized_copy=sanitized_copy, _inspect_snapshot=inspect)
    history = report.get("inspection", {"rows": [], "apply_allowed": False})
    history.update(status=report["status"], issues=report["issues"], source_unchanged=report["source_unchanged"],
                   snapshot=report.get("snapshot"), provenance=report.get("provenance"),
                   inventory_sha256=inventory_digest(report["inventory"]) if report["status"] == "preview_complete" else None)
    folder = Path(output)
    (folder / "history.json").write_text(json.dumps(history, ensure_ascii=False, indent=2)+"\n", encoding="utf8")

    def esc(value):
        return html.escape("—" if value is None else str(value))

    rows = "".join(f"<tr><td>{esc(r['day'])}</td><td>{esc(r['subject_type'] or 'device')}</td><td>{esc(r['subject_id'])}</td><td>{esc(r['name'])}</td><td>{esc(r['old_value'])}</td><td>{esc(r['new_value'])}</td><td>{esc(r['status_label'])}</td><td>{esc(', '.join(r['reasons']))}</td></tr>" for r in history["rows"])
    (folder / "history.html").write_text("<!doctype html><html lang='th'><meta charset='utf-8'><title>Historical comparison preview</title><h1>ตรวจยอดจากสำเนาฐานข้อมูล</h1>"
        "<p>Preview only · ยังไม่แก้ฐานหรือบัญชี ยอดเป็นช่วงที่มีหลักฐาน ไม่ใช่การยืนยันยอดเต็มวัน/ทั้งช่วง ไม่มีการคิดเงิน</p>"
        f"<p>เครื่อง / Printer: {esc(serial)} · Slot {slot} · {esc(start)}–{esc(end)} · {esc(report['status'])}</p>"
        "<p>Source: retained canonical endpoint records. Installed origin unverified. See history.json for each evidence fingerprint.</p>"
        f"<p>{esc(', '.join(report['issues']))}</p><table><tr><th>วัน</th><th>ประเภท</th><th>ID</th><th>ชื่อจากหลักฐาน</th><th>เดิม</th><th>คำนวณใหม่</th><th>สถานะ</th><th>เหตุผล</th></tr>{rows}</table></html>", encoding="utf8")
    return history
