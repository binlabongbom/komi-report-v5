"""เตรียมไฟล์ Support Bundle ในหน่วยความจำ บันทึกเฉพาะชุดที่ผู้ใช้ตรวจแล้ว."""
from __future__ import annotations

import hashlib
import io
import json
import platform
import re
import secrets
import sqlite3
import sys
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from komi_version import APP_VERSION
from services import raw_meter_archive as raw
from services import support_evidence as evidence
from services.local_support_files import atomic_write, local_path
from services.support_timeline import timeline

MAX_FILES = 6
MAX_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, repr=False)
class Issue:
    title: str
    symptoms: str
    expected: str = ""
    when: datetime | None = None

    def sanitized(self):
        values = (self.title, self.symptoms, self.expected)
        if (not self.title.strip() or not self.symptoms.strip() or
                any(len(v) > n for v, n in zip(values, (160, 4000, 2000), strict=True)) or
                (self.when is not None and self.when.tzinfo is None)):
            raise ValueError("incomplete issue")
        return "\n".join((f"[Title]\n{evidence.redact(self.title)}",
                          f"[Symptoms]\n{evidence.redact(self.symptoms)}",
                          f"[Expected]\n{evidence.redact(self.expected)}",
                          "[When]\n" + (self.when.isoformat() if self.when else "unspecified")))


@dataclass(frozen=True)
class Choices:
    logs: bool = True
    identifiers: bool = False
    counters: bool = False
    snapshot: bool = False
    screens: bool = False
    originals: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, repr=False)
class Preview:
    data: bytes
    files: tuple[tuple[str, int], ...]
    issue: str
    identifiers: tuple[str, ...]
    missing: tuple[str, ...]
    generated_at: datetime


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False).encode("utf-8")


def _info(language, generated):
    return {
        "app": "KOMI Report", "version": APP_VERSION, "os": sys.platform,
        "os_release": platform.release(), "os_build": platform.version(),
        "language": "en" if language == "en" else "th", "timezone": generated.tzname(),
        "utc_offset": generated.strftime("%z"), "generated_at": generated.isoformat(),
    }


def _originals(database, selected, missing):
    if len(selected) > MAX_FILES or len({key for key, _ in selected}) != len(selected):
        raise ValueError("invalid raw selection")
    for i, (key, digest) in enumerate(selected, 1):
        try:
            info, data = raw.load_record(database, key)
        except (OSError, ValueError, TypeError, zipfile.BadZipFile, RuntimeError, KeyError, RecursionError):
            missing.append(f"original/{i}/unavailable_or_invalid")
            continue
        if info["sha256"] != digest:
            missing.append(f"original/{i}/changed_after_selection")
            continue
        hour = info["downloaded_at"][11:13]
        name = f"originals/{i:02d}-{info['report_day']}-{hour}h-slot{info['slot']}-{info['kind']}.txt"
        yield name, data, info


def prepare(database: Path, logs: Path, issue: Issue, choices: Choices, *, language="th", images=(),
            skipped_screens=(), snapshots=None, now=None, cancelled=None) -> Preview:
    """ห้ามใช้ path, log, ตัวแปรแวดล้อม, ตาราง หรือภาพอื่นนอกเหนือจากรายการที่ระบุ."""
    generated = now or datetime.now().astimezone()
    if generated.tzinfo is None:
        raise ValueError("timezone required")
    when = issue.when or generated
    cancelled = cancelled or threading.Event()
    description = issue.sanitized()
    environment = _info(language, generated)
    missing, entries, files = [], [], {}
    excluded = [key for key in ("logs", "identifiers", "counters", "snapshot", "screens", "originals")
                if not getattr(choices, key)]
    database = Path(database)
    snapshot_at = None

    def include(name, data, source, **details):
        if cancelled.is_set():
            raise InterruptedError()
        if name in files or sum(map(len, files.values())) + len(data) > MAX_BYTES:
            raise ValueError("unexpected size or duplicate file")
        files[name] = data
        entries.append(dict(path=name, source=source, bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                            **details))

    include("issue.txt", description.encode(), "user_reviewed_text")
    if choices.counters and snapshots is None:
        from services.runtime_snapshots import runtime_snapshots
        snapshots = {n: runtime_snapshots.get(n) for n in range(3)}
    activity = None
    try:
        with evidence.consistent_copy(local_path(database), cancelled) as db:
            snapshot_at = datetime.now().astimezone().isoformat()
            environment.update(evidence.context(db, choices.identifiers))
            if choices.identifiers:
                missing.extend(f"identity/{k}/unavailable" for k in ("company_name", "installation_id")
                               if not environment.get(k))
            if choices.counters:
                observations = evidence.web_and_ram(db, snapshots, when, issue.when is not None, missing)
                if observations:
                    include("counters.json", _encode(observations), "normalized_web_and_ram")
            if choices.snapshot:
                projected, limited, count = evidence.snapshot_bytes(db, environment, when)
                if limited:
                    missing.append("snapshot/filtered_or_limited_rows")
                if not count:
                    missing.append("snapshot/no_matching_daily_meter")
                include("snapshot.sqlite3", projected, "sqlite_backup_allowlisted_projection",
                        scope="aggregate_meter_only_incident_date_plus_minus_one_day", meter_rows=count)
            if choices.logs:
                activity = timeline(database, Path(logs), db, when, missing, cancelled)
    except (sqlite3.Error, OSError, OverflowError):
        if cancelled.is_set():
            raise InterruptedError() from None
        missing.append("database/unavailable_incomplete_or_too_large")
    if choices.logs:
        if activity is None:
            activity = timeline(database, Path(logs), None, when, missing, cancelled)
        if activity:
            include("timeline.json", _encode(activity), "app_log_codes_update_marker_reader_jobs_receipts")
    if choices.screens:
        for name, png, captured in images:
            if (re.fullmatch(r"(overview|reports|settings|device-[123])", name)
                    and png.startswith(b"\x89PNG\r\n\x1a\n") and isinstance(captured, datetime)
                    and captured.tzinfo is not None and len(png) <= 4 * 1024 * 1024):
                include(f"views/{name}.png", png, "rendered_komi_widget", captured_at=captured.isoformat())
            else:
                missing.append("views/omitted")
        missing.extend("views/" + code for code in skipped_screens
                       if re.fullmatch(r"[a-z0-9_-]+", code))
        if not images:
            missing.append("views/no_safe_view_loaded")

    days = raw.retention_days(database)
    environment["raw_retention_days"] = days
    records = raw.available(database, at=issue.when, latest=True)
    if raw.warning(database):
        missing.append("raw_cache/" + raw.warning(database))
    if not records:
        missing.append("original/no_txt_in_incident_hour" if issue.when else "original/no_local_meter_txt")
    originals = list(_originals(database, choices.originals, missing))
    for filename, data, receipt in originals:
        if issue.when:
            instant = datetime.fromisoformat(receipt["downloaded_at"])
            if issue.when.astimezone(instant.tzinfo).strftime("%Y%m%d%H") != instant.strftime("%Y%m%d%H"):
                raise ValueError("original hour changed")
        include(filename, data, "original_meter_count_txt", receipt=receipt)
    include("environment.json", _encode(environment), "application_os_and_safe_settings")
    manifest = dict(format="komi.support.v1", version=APP_VERSION, generated_at=generated.isoformat(),
                    incident_at=issue.when.isoformat() if issue.when else None,
                    diagnostic_window_center=when.isoformat(), diagnostic_window_minutes_each_side=30,
                    snapshot_completed_at=snapshot_at, files=entries, excluded=excluded,
                    original_online_export="included" if originals else (
                        "unavailable" if not records or choices.originals else "excluded"),
                    original_policy="first_available_download_per_device_kind_report_hour",
                    legacy_imports="excluded", unavailable=sorted(set(missing)))
    files["manifest.json"] = _encode(manifest)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            if cancelled.is_set():
                raise InterruptedError()
            archive.writestr(name, data)
    return Preview(buf.getvalue(), tuple((name, len(data)) for name, data in files.items()), description,
                   tuple(environment[key] for key in ("company_name", "installation_id") if environment.get(key)),
                   tuple(manifest["unavailable"]), generated)


def save(preview: Preview, downloads: Path) -> Path:
    folder = local_path(downloads)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"KOMI-Support-{preview.generated_at:%Y%m%d-%H%M%S}-{secrets.token_hex(4)}.zip"
    path = folder / name
    atomic_write(path, preview.data)
    return path
