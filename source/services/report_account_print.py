"""Join printer-local cumulative observations to the selected Users report."""
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from database import get_db_path
from services.account_print import latest_print_report
from services.observation_time import compare_observation_time
from services.web_observations import WebObservationStore


@dataclass
class PrintColumn:
    printer: str
    observed_at: str
    by_key: dict
    unmatched: list


def _account_owners(device, period_rows):
    owners = defaultdict(set)
    for row in period_rows:
        for slot, identity, kind, sid in row.get("source_accounts", ()):
            if slot == device.slot and identity == f"serial:{device.serial}" and kind in {"account", "track"}:
                owners[sid].add((row["key"], row["name"]))
    return owners


def build_print_column(device, reading, period_rows):
    stamp, names, counters = reading
    owners = _account_owners(device, period_rows)
    ids_by_name = defaultdict(set)
    for sid, matches in owners.items():
        for _, name in matches:
            ids_by_name[name].add(sid)
    by_key, unmatched, linked_names = {}, [], set()
    for sid, count in counters.items():
        if len(owners[sid]) == 1:
            key, name = next(iter(owners[sid]))
            if ids_by_name[name] == {sid} and names.get(name) == count:
                by_key[key] = count
                linked_names.add(name)
                continue
        unmatched.append((None, sid, count))
    unmatched.extend((name, None, count) for name, count in names.items() if name not in linked_names)
    return PrintColumn(device.name, stamp, by_key, unmatched)


def _observed_print_column(device, reading, rows):
    owners = _account_owners(device, rows)
    # Multiple paths can report the same absolute meter. Count each identity
    # once and withhold conflicts rather than picking a path or adding totals.
    accounts = defaultdict(set)
    for counter in reading.counters:
        name = (counter.subject_name or "").strip()
        sid = (counter.subject_id or "").strip()
        if sid or name:
            accounts[sid, "" if sid else name.casefold()].add((name, counter.count))
    by_key, unmatched = {}, []
    for (sid, name_key), values in accounts.items():
        counts = {count for _, count in values}
        if len(counts) != 1:
            continue
        count = counts.pop()
        matches = owners[sid or f"name:{name_key}"]
        if len(matches) == 1:
            key, _ = next(iter(matches))
            by_key[key] = by_key.get(key, 0) + count
        else:
            names = {name for name, _ in values if name}
            unmatched.append((names.pop() if len(names) == 1 else None, sid or None, count))
    return PrintColumn(device.name, reading.collected_at, by_key, unmatched)


def print_columns(devices, rows, period):
    columns = []
    if period is None:
        return columns
    store = WebObservationStore()
    for device in devices:
        if not device.serial:
            continue
        try:
            reading = latest_print_report(get_db_path(), device, period=period)
        except (sqlite3.Error, OSError, ValueError):
            reading = None
        try:
            observed = store.latest_account_print_reading(device.slot, device.serial, device.host, period)
        except (sqlite3.Error, OSError, ValueError):
            observed = None
        if observed and (not reading or compare_observation_time(datetime.fromisoformat(observed.collected_at), reading[0]) > 0):
            columns.append(_observed_print_column(device, observed, rows))
        elif reading:
            columns.append(build_print_column(device, reading, rows))
    return columns
