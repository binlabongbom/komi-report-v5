"""Read the most recent retained values per printer and source for Legacy review."""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from database import get_db_path
from services.account_print import latest_print_report, latest_synced_status, latest_synced_web
from services.pipeline_log import pipeline_log
from services.report_models import cooperate
from services.runtime_snapshots import runtime_snapshots
from services.usage import _identity, _source_identity, latest_counters
from services.web_observations import WebObservationStore


@dataclass(frozen=True)
class ReadingValue:
    device_slot: int
    device_name: str
    serial: str
    host: str
    kind: str
    label: str
    value: int | float | str
    observed_at: str
    key: str = ""
    source_path: str = ""
    source: str = ""
    subject_name: str = ""
    subject_id: str = ""
    subject_type: str = ""


@dataclass(frozen=True)
class LatestReadings:
    values: tuple[ReadingValue, ...] = ()
    failed_sources: tuple[tuple[int, str], ...] = ()


def _timestamp(value):
    return datetime.fromisoformat(value).astimezone()


def _newest(candidates):
    return max(candidates, key=lambda candidate: _timestamp(candidate[0]), default=None)


def _last_snmp_cache(cache, device, cancelled):
    expected = _identity(device.serial, device.host)
    if not expected:
        return None
    for index, path in enumerate(sorted(cache.path(device.slot, date.today()).parent.glob("*.json"), reverse=True)):
        cooperate(cancelled, index)
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        state = cache.load(device.slot, day) or {}
        if _source_identity(state) != expected:
            continue
        stamp = state.get("last_snmp_observed_at")
        if stamp and state.get("last_snmp_total") is not None:
            return stamp, "SNMP", dict(total=state["last_snmp_total"], toner=state.get("snmp_toner", {}),
                                      paper=state.get("snmp_paper", []), alerts=state.get("snmp_paper_alerts", []))
    return None


def load_latest_readings(devices, cache, *, cancelled=None):
    path = get_db_path()
    store = WebObservationStore(path)
    trace = pipeline_log.snapshot(newest_first=False)
    values, failed = [], []
    for index, device in enumerate(devices):
        cooperate(cancelled, index * 1024)
        identity = (device.slot, device.name, device.serial, device.host)

        def read(kind, load, *args, slot=device.slot):
            try:
                return load(*args)
            except (OSError, ValueError, sqlite3.Error):
                failed.append((slot, kind))
                return None

        snmp = read("snmp", _last_snmp_cache, cache, device, cancelled)
        manual = read("snmp", latest_synced_status, path, device) if device.serial else None
        if manual:
            snmp = _newest([candidate for candidate in (snmp, (manual[0], "SNMP · Sync", manual[1])) if candidate])
        if snmp:
            stamp, source, data = snmp
            fields = [("Total Meter", data.get("total"), "Printer-MIB / Total Meter")]
            fields.extend((f"Toner {color}", f"{value}%", "Printer-MIB / Supplies")
                          for color, value in (data.get("toner") or {}).items())
            for tray in data.get("paper") or ():
                name = tray.get("name") or "Tray"
                tray_path = "Printer-MIB / Input tray"
                if tray.get("input_index") is not None:
                    tray_path += f" {tray['input_index']}"
                fields.extend((f"{name} · {label}", tray.get(field), tray_path)
                              for field, label in (("level", "Level"), ("capacity", "Capacity"), ("status", "Status")))
            fields.extend(("Paper alert", alert, "Printer-MIB / Alert") for alert in data.get("alerts") or ())
            values.extend(ReadingValue(*identity, "snmp", label, value, stamp, source_path=target, source=source)
                          for label, value, target in fields if value is not None)
            if source == "SNMP":
                observed_second = _timestamp(stamp).replace(microsecond=0)
                values.extend(ReadingValue(*identity, "snmp", f"OID {event.target}", event.value, event.at,
                                           source_path=event.target, source="SNMP · OID")
                              for event in trace if event.stage == "SNMP" and event.action in {"OID response", "Total Meter response"}
                              and (event.device_slot, event.host) == (device.slot, device.host)
                              and _timestamp(event.at) == observed_second)

        ram = runtime_snapshots.get(device.slot)
        if not device.serial or (ram and (ram.serial, ram.host) != (device.serial, device.host)):
            ram = None
        for kind, load, ram_field in (("web", store.latest_device_reading, "web_rows"),
                                      ("subject", store.latest_subject_reading, "subject_rows")):
            candidates = []
            if ram and (ram_rows := getattr(ram, ram_field)):
                candidates.append((ram.collected_at, ram.source, ram_rows))
            if device.serial:
                saved = read(kind, load, device.slot, device.serial, device.host)
                if saved:
                    candidates.append((saved.collected_at, saved.source, saved.counters))
                if kind == "web" and (synced := read(kind, latest_synced_web, path, device)):
                    candidates.append((synced[0], "Web · Sync", synced[1]))
            latest = _newest(candidates)
            if latest:
                stamp, source, counters = latest
                values.extend(ReadingValue(*identity, kind, row.label or row.canonical_field, row.count, stamp,
                                           row.canonical_field, row.source_path, source, row.subject_name or "",
                                           row.subject_id or "", row.subject_type or "") for row in counters)
            elif kind == "web" and (stored := read(kind, latest_counters, device.slot)):
                values.extend(ReadingValue(*identity, kind, key, value, "", key, source="Meter cache")
                              for key, value in sorted(stored.items()))

        if device.serial and (manual_accounts := read("account", latest_print_report, path, device)):
            stamp, names, ids = manual_accounts
            for field, counts in (("name", names), ("id", ids)):
                values.extend(ReadingValue(*identity, "account", "Print", count, stamp,
                                           f"account_track.print.by_{field}", source="Account Track · Sync",
                                           subject_name=key if field == "name" else "",
                                           subject_id=key if field == "id" else "", subject_type="account")
                              for key, count in counts.items())
    return LatestReadings(tuple(values), tuple(dict.fromkeys(failed)))
