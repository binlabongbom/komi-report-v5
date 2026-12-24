"""ช่วงเวลาเกิดอาการ รวมเฉพาะชนิดเหตุการณ์ ไม่ใช้ข้อความ log หรือ request เดิม."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from services.local_support_files import local_path
from services.support_evidence import numeric, stamp, within

_EVENTS = frozenset("""
startup_sync_requested polling_paused polling_stopped poll_deferred poll_finished
update_wait update_check_error registration_worker registration_operation registration_vault
api_request_failed raw_cache_warning
""".split())
_CODES = frozenset("""
device_read poll_failed_or_no_reading poll_skipped_meter_unchanged poll_skipped_by_role
registration_gate auth_cooldown web_auth_hold shutdown snmp_probe web_requested probe_no_web
authority_restart_or_scope_or_deadline update_blocked check_failed desktop_in_use update_not_idle
peer_not_ready no_ready_reader waiting_for_reader maintenance_vote_active maintenance_in_progress
reader_version_pending web_evidence_missing web_evidence_stale web_evidence_mismatch web_read_queued
web_read_pending handoff_verification_queued maintenance_clock_recheck maintenance_window_expired
verification_poll reader_check_failed storage_unavailable insufficient_space unsupported_or_sensitive
cleanup_incomplete unreadable_cache policy_unavailable invalid_size
compatible_standby_requested incompatible_standby handoff_receipt_timeout handoff_peer_changed
handoff_cancelled handoff_pending_confirmation verification_not_ready peer_runtime_changed
reader_paused reader_active_job peer_sync_busy scope_changed peer_runtime_pending peer_disconnected
local_membership_pending peer_roster_mismatch local_reader_not_ready no_active_slots elected_reader_not_ready
poll_skipped_inactive
""".split())


def _app(logs, at, missing, cancelled):
    # ชื่อไฟล์อิงวันเปิดแอป อาจเป็นไฟล์ของวันก่อนหน้า จึงคัดตามเวลาในแต่ละบรรทัด
    files = sorted((f for f in local_path(logs).iterdir() if re.fullmatch(
        r"app-\d{8}\.jsonl(?:\.[1-5])?", f.name) and f.name[4:12] <= at.strftime("%Y%m%d")),
        key=lambda f: (f.name[:12], not f.suffix[1:].isdigit(), -int(f.suffix[1:]) if f.suffix[1:].isdigit() else 0),
        reverse=True)
    for file in files[:12]:
        if cancelled.is_set():
            raise TimeoutError()
        try:
            with local_path(file).open("rb") as stream:
                for line in stream.read(2_100_000).splitlines():
                    if len(line) > 64_000:
                        continue
                    try:
                        item = json.loads(line)
                    except (ValueError, UnicodeError, RecursionError):
                        continue
                    if not isinstance(item, dict):
                        continue
                    when = stamp(item.get("timestamp"))
                    if not within(when, at):
                        continue
                    event = item.get("event")
                    if not isinstance(event, str) or event not in _EVENTS:
                        if item.get("level") not in ("ERROR", "WARNING", "CRITICAL"):
                            continue
                        event = "unclassified"
                    row = {"time": when.isoformat(), "event": event, "source": file.name}
                    for key, choices in (("operation", _CODES), ("level", ("INFO", "ERROR", "WARNING", "CRITICAL"))):
                        if isinstance(item.get(key), str) and item[key] in choices:
                            row[key] = item[key]
                    if type(item.get("device_slot")) is int and item["device_slot"] in range(3):
                        row["slot"] = item["device_slot"] + 1
                    if numeric(item.get("duration_ms")):
                        row["duration_ms"] = item["duration_ms"]
                    yield row
        except FileNotFoundError:
            continue
        except OSError:
            missing.append("app_log/part_unavailable")


def _updates(database, at):
    root = local_path(database.with_name(database.name + ".updates-v53") / "github")
    if not root.is_dir():
        return
    for version in root.iterdir():
        if re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", version.name):
            marker = local_path(version / "opened.json")
            if marker.is_file():
                when = datetime.fromtimestamp(marker.stat().st_mtime, at.tzinfo)
                if within(when, at):
                    # เวลาแก้ไข marker ไม่ใช่หลักฐานว่า Setup เสร็จแล้ว
                    yield dict(source="opened.json", event="marker_mtime", time=when.isoformat(), version=version.name)


def _peer(db, at):
    for slot, created, phase, reason in db.execute("""
           SELECT device_slot, created_at, phase, reason FROM reader_jobs
           WHERE abs(julianday(created_at)-julianday(?)) <= 0.5/24 ORDER BY created_at DESC LIMIT 501
           """, (at.isoformat(),)):
        when = stamp(created)
        if slot in range(3) and within(when, at) and phase in ("reading", "complete", "failed", "expired"):
            row = dict(source="reader_jobs", event="job_created", phase_at_snapshot=phase,
                       time=when.isoformat(), slot=slot+1)
            if reason in _CODES:
                row["operation"] = reason
            yield row
    for slot, event_id, observed, ack in db.execute("""
           SELECT w.device_slot,w.event_id,w.observed_at,r.acknowledged_at
           FROM web_observation_receipts r JOIN web_observations w ON w.event_id=r.event_id
           WHERE abs(julianday(r.acknowledged_at)-julianday(?)) <= 0.5/24
           ORDER BY r.acknowledged_at DESC LIMIT 501""", (at.isoformat(),)):
        read, acknowledged = stamp(observed), stamp(ack)
        if (slot in range(3) and read and within(acknowledged, at) and re.fullmatch(r"[a-f0-9]{64}", event_id)):
            yield dict(source="web_observation_receipts", event="ack", event_id=event_id,
                       time=acknowledged.isoformat(), observed_at=read.isoformat(), slot=slot+1)


def timeline(database: Path, logs: Path, db, at, missing, cancelled):
    rows = []
    try:
        for row in _app(logs, at, missing, cancelled):
            if len(rows) >= 1500:
                missing.append("app_log/limited")
                break
            rows.append(row)
    except OSError:
        missing.append("app_log/inaccessible")
    if not rows:
        missing.append("app_log/no_events_in_window")
    try:
        rows.extend(_updates(database, at))
    except OSError:
        missing.append("update_marker/inaccessible")
    if not any(r["event"].startswith("update_") or r["event"] == "marker_mtime" for r in rows):
        missing.append("update/no_events_in_window")
    if db is not None:
        peer = list(_peer(db, at))
        if len(peer) > 500:
            missing.append("reader_and_ack/limited")
        rows.extend(peer[:500])
        if not peer:
            missing.append("reader_and_ack/no_events_in_window")
    return sorted(rows, key=lambda item: stamp(item["time"]))
