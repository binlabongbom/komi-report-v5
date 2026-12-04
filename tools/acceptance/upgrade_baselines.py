"""Generate disposable historical-source data, never a replacement installer.

Only exact catalogued Git objects are run, with the current test interpreter.
The generated DB is not evidence for bundled SQLite or an installed upgrade.
No executable is fetched, built or launched; no customer data is accepted.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import sys

REPO = Path(__file__).resolve().parents[2]
CATALOG = Path(__file__).with_name("upgrade_baseline_catalog.json")
TABLES = ("devices", "readings", "price_snapshot", "price_history", "daily_meter_records",
          "daily_subject_records", "daily_raw_counter_records", "billing_ledger")
THAI = timezone(timedelta(hours=7), "Asia/Bangkok")
DAYS = (date(2026, 8, 31), date(2026, 9, 1))
FIELDS = ("total.total", "print.total", "print.full_color_total", "print.full_color_large",
          "print.bw_total", "print.bw_large", "copy.total", "copy.full_color_total", "copy.full_color_large",
          "copy.bw_total", "copy.bw_large", "scan_fax.document_read_total", "duplex.total",
          "paper.bw.a4", "paper.bw.a3", "paper.full_color.a4", "paper.full_color.a3")
NAMES = ("ผู้ใช้ทดสอบ", "Fixture User")
DEVICE_NAMES = ("เครื่องทดสอบ", "Fixture Printer")


class BaselineBlocked(ValueError):
    pass


def git(*args, input_bytes=None):
    result = subprocess.run(["git", "-C", str(REPO), *args], input=input_bytes, capture_output=True, timeout=60)
    if result.returncode:
        raise BaselineBlocked("historical_source_unavailable")
    return result.stdout


def selection(version):
    value = json.loads(CATALOG.read_text())["versions"].get(version)
    if value is None:
        raise BaselineBlocked("unsupported_baseline")
    ref = value["source_ref"]
    if git("rev-parse", ref + "^{tree}").decode().strip() != value["source_commit_tree"]:
        raise BaselineBlocked("historical_tree_mismatch")
    return value


def source_entries(ref):
    selected = {}
    for line in git("ls-tree", "-r", ref, "--", "source").decode().splitlines():
        metadata, path = line.split("\t", 1)
        mode, kind, sha = metadata.split()
        parts = Path(path).parts
        if Path(path).suffix not in {".py", ".qss"} or "tests" in parts:
            continue
        if kind != "blob" or mode not in {"100644", "100755"} or ".." in parts:
            raise BaselineBlocked("ordinary_source_files_required")
        selected[path] = sha
    return selected


def blob_sha(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def extract_raw_blobs(root, entries):
    # Git archive can apply checkout conversions on Windows. Read object bytes,
    # not a working-tree/archive representation, and check every object hash.
    request = b"".join(sha.encode("ascii") + b"\n" for sha in entries.values())
    raw = git("cat-file", "--batch", input_bytes=request)
    offset = 0
    for path, sha in entries.items():
        end = raw.find(b"\n", offset)
        if end < 0:
            raise BaselineBlocked("incomplete_historical_objects")
        header = raw[offset:end].decode("ascii").split()
        if len(header) != 3 or header[0] != sha or header[1] != "blob":
            raise BaselineBlocked("historical_object_mismatch")
        size = int(header[2])
        if not 0 <= size <= 4 * 1024 * 1024:
            raise BaselineBlocked("bounded_source_files_required")
        offset = end + 1
        data = raw[offset:offset + size]
        if len(data) != size or raw[offset + size:offset + size + 1] != b"\n" or blob_sha(data) != sha:
            raise BaselineBlocked("pinned_source_bytes_mismatch")
        offset += size + 1
        target = root / "_source" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    if offset != len(raw):
        raise BaselineBlocked("unexpected_historical_objects")


def verify_source(root, version):
    ref = selection(version)["source_ref"]
    entries = source_entries(ref)
    for path, sha in entries.items():
        target = root / "_source" / path
        if target.is_symlink() or not target.is_file() or blob_sha(target.read_bytes()) != sha:
            raise BaselineBlocked("pinned_source_bytes_mismatch")
    return entries


def runtime_identity():
    with closing(sqlite3.connect(":memory:")) as conn:
        options = sorted(row[0] for row in conn.execute("PRAGMA compile_options"))
        source_id = conn.execute("SELECT sqlite_source_id()").fetchone()[0]
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "system": platform.system(), "machine": platform.machine(), "sqlite_version": sqlite3.sqlite_version,
            "sqlite_source_id": source_id, "sqlite_compile_options": options,
            "matches_shipped_sqlite_build": None, "bundled_runtime_executed": False}


def imported_snapshot(data_root):
    """Inventory historical imported files separately from the SQLite backup."""
    return {path.relative_to(data_root).as_posix(): {
        "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    } for path in sorted((data_root / "imported").rglob("*")) if path.is_file()}


def child_environment(root):
    env = {key: value for key, value in os.environ.items() if not key.startswith("KOMI_")}
    env.update(KOMI_PROJECT_ROOT=str(root / "_source"), KOMI_SOURCE_ROOT=str(root / "_source/source"),
        KOMI_APP_HOME=str(root / "home"), KOMI_DB_PATH=str(root / "data/baseline.sqlite3"),
        KOMI_RUNTIME_CONFIG=str(root / "runtime.toml"), KOMI_LOG_DIR=str(root / "logs"),
        KOMI_V46_DATABASE=str(root / "absent-legacy.sqlite3"),
        KOMI_DISCOVERY_DISABLED="1", KOMI_CI_NETWORK="loopback", PYTHONPATH=str(REPO / "tools/ci"),
        PYTHONDONTWRITEBYTECODE="1", QT_QPA_PLATFORM="offscreen")
    return env


def table_snapshot(path, columns_from=None):
    """Hashes of synthetic rows; column projection permits additive migration."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        result = {}
        for table in TABLES:
            columns = columns_from[table]["columns"] if columns_from else [row[1] for row in conn.execute('PRAGMA table_info("' + table + '")')]
            if not columns or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in columns):
                raise BaselineBlocked("baseline_columns_unavailable")
            query = 'SELECT ' + ','.join('"' + name + '"' for name in columns) + ' FROM "' + table + '" ORDER BY rowid'
            rows = conn.execute(query).fetchall()
            raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
            result[table] = {"columns": columns, "count": len(rows), "rows_sha256": hashlib.sha256(raw).hexdigest()}
        return result


def meter_reading(slot, total, subject_total, at):
    from komi_snmp_profiler.models import MeterReading, WebAuthState, WebCounterValue
    nonzero = {"total.total", "print.total", "print.bw_total", "paper.bw.a4"}
    counters = []
    for kind, value in (("", total), ("track", subject_total)):
        for field in FIELDS:
            canonical = "counter." + (kind + "." if kind else "") + field
            counters.append(WebCounterValue(canonical, field, value if field in nonzero else 0,
                "synthetic", "fixture." + canonical, subject_type=kind or None,
                subject_id="007" if kind else None, subject_name=NAMES[slot] if kind else None))
    return MeterReading(f"fixture-{slot}.invalid", at.isoformat(), tuple(counters), "historical-source-fixture", WebAuthState.ADMIN)


def seed(root, version):
    """Run only after revalidating every extracted historical runtime source blob."""
    entries = verify_source(root, version)
    selected = selection(version)
    if json.loads((root / "workspace.json").read_text()) != {"kind": "disposable_historical_source_fixture", "version": version}:
        raise BaselineBlocked("disposable_workspace_required")
    for key in tuple(os.environ):
        if key.startswith("KOMI_"):
            del os.environ[key]
    os.environ.update(child_environment(root))
    source = (root / "_source/source").resolve()
    current_source = (REPO / "source").resolve()
    sys.path[:] = [str(source)] + [p for p in sys.path if p and Path(p).resolve() not in {current_source, REPO}]
    import database
    import migrations
    from komi_version import APP_VERSION
    from komi_snmp_profiler.credential_store import SessionCredentialStore
    from services.daily_cache import DailyCacheStore
    from services.device_config import DeviceConfig, DeviceConfigRepository
    from services.pricing import PriceList, PricingRepository
    from services.monthly_history import load_usage_history
    from services.raw_counter_history import RawCounterHistoryStore
    from services.reconciliation import reconcile_web_counters
    from services.subject_history import SubjectDailyCacheStore
    if APP_VERSION != version or migrations.CURRENT_SCHEMA_VERSION != selected["expected_schema"]:
        raise BaselineBlocked("historical_version_mismatch")
    path = (root / "data/baseline.sqlite3").resolve()
    if path.exists():
        raise BaselineBlocked("new_database_required")
    database.set_db_path(path)
    database.init_db()
    database.set_cfg("company_name", "บริษัทตัวอย่างทดสอบ / Fixture Company")
    database.set_cfg("ui_language", "th")
    database.set_cfg("waste_paper_pct", "0")
    repo = DeviceConfigRepository(credential_store=SessionCredentialStore())
    repo.replace_all([DeviceConfig(slot, DEVICE_NAMES[slot], f"fixture-{slot}.invalid", serial=f"FIXTURE-{slot}") for slot in (0, 1)])
    cache, subjects, raw = DailyCacheStore(), SubjectDailyCacheStore(), RawCounterHistoryStore()
    prices = PricingRepository()
    for slot in (0, 1):
        prices.set_prices(slot, date(2026, 8, 1), PriceList(a3_color=8, a3_bw=2, a4_color=4, a4_bw=1))
        device_total, subject_total = ((1000, 50), (2000, 80))[slot]
        for day, amount in zip(DAYS, ((5, 3), (7, 4))[slot]):
            for hour, extra in ((8, 0), (9, amount)):
                at = datetime(day.year, day.month, day.day, hour, tzinfo=THAI)
                reading = meter_reading(slot, device_total + extra, subject_total + extra, at)
                proof = reconcile_web_counters({counter.canonical_field: counter.count for counter in reading.counters
                                                if counter.subject_type is None})
                if not proof.billing_safe:
                    raise BaselineBlocked("fixture_reconciliation_failed")
                cache.update_reading(slot, reading, at=at, reconciliation=proof)
                subjects.update_reading(slot, reading, at=at)
                raw.update_reading(slot, reading, at=at)
            device_total += amount
            subject_total += amount
            parsed = {"machine_name": DEVICE_NAMES[slot], "serial": f"FIXTURE-{slot}",
                "date": day.strftime("%Y/%m/%d" if slot == 0 else "%d/%m/%Y"),
                "mode": "Account Track", "total_counter": device_total, "parser_name": "synthetic-source-baseline",
                "users": [{"id": "007", "name": NAMES[slot], "total": subject_total}]}
            if version == "5.2.4":
                # Same post-parse persistence entry point used by ImportWorker.
                # This is synthetic input, not a claimed printer/parser export.
                from services.import_service import save_import
                incoming = root / "synthetic-fixture.csv"
                incoming.write_text(f"fixture,slot,date,id,total\n5.2.4,{slot},{parsed['date']},007,{subject_total}\n", encoding="utf8")
                saved = save_import(slot, parsed, str(incoming))
                if not saved.archived_path or saved.archived_path.read_bytes() != incoming.read_bytes():
                    raise BaselineBlocked("historical_import_archive_failed")
            else:
                database.save_reading(slot, parsed, "synthetic-fixture.csv")
            cache.finalize(slot, day)
            subjects.finalize(slot, day)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        schema = conn.execute("PRAGMA user_version").fetchone()[0]
        dates = conn.execute("SELECT slot,read_date_iso FROM readings ORDER BY slot,id").fetchall()
        deltas = [(slot, day, json.loads(raw)["counter.total.total"]) for slot, day, raw in conn.execute(
            "SELECT device_slot,record_date,delta_json FROM daily_meter_records ORDER BY device_slot,record_date")]
    if deltas != [(0, "2026-08-31", 5), (0, "2026-09-01", 3), (1, "2026-08-31", 7), (1, "2026-09-01", 4)]:
        raise BaselineBlocked("fixture_counter_expectation_failed")
    imported = imported_snapshot(root / "data")
    if version == "5.2.4" and len(imported) != 4:
        raise BaselineBlocked("historical_import_archive_expectation_failed")
    historical_report = load_usage_history([0, 1], granularity="daily", today=date(2026, 9, 2), cache=cache)
    if sum(row.total for row in historical_report) != 19 or sum(row.net_cost for row in historical_report) != 19:
        raise BaselineBlocked("historical_report_expectation_failed")
    loaded = {}
    for name, module in tuple(sys.modules.items()):
        filename = getattr(module, "__file__", None)
        if filename and Path(filename).resolve().is_relative_to(source):
            relative = "source/" + str(Path(filename).resolve().relative_to(source)).replace("\\", "/")
            if relative in entries:
                loaded[name] = entries[relative]
    required = {"database", "migrations", "komi_version", "services.daily_cache", "services.subject_history", "services.raw_counter_history"}
    if not required.issubset(loaded):
        raise BaselineBlocked("historical_module_origin_unverified")
    result = {"kind": "synthetic_exact_source_fixture", "version": APP_VERSION, "source_ref": selected["source_ref"],
        "schema": schema, "runtime": runtime_identity(), "loaded_module_blobs": loaded,
        "snapshot": table_snapshot(path), "read_date_iso": dates, "historical_device_daily": deltas,
        "imported_files": imported,
        "expected": {"rows": {"devices": 2, "readings": 4, "price_snapshot": 4, "price_history": 2,
            "daily_meter_records": 4, "daily_subject_records": 4, "daily_raw_counter_records": 136, "billing_ledger": 4},
            "days": ["2026-08-31", "2026-09-01"], "device_pages": [8, 11], "daily_pages": [12, 7],
            "total_pages": 19, "total_cost_thb": 19, "subject_id": "007", "subject_names": list(NAMES)},
        "installed_upgrade_proven": False, "installer_executed": False, "customer_data_used": False,
        "network_policy": "existing CI loopback-only guard; discovery disabled", "credential_store": "empty in-memory fixture store"}
    for table, count in result["expected"]["rows"].items():
        if result["snapshot"][table]["count"] != count:
            raise BaselineBlocked("fixture_row_expectation_failed:" + table)
    (root / "baseline.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "historical_fixture_created", "version": APP_VERSION, "schema": schema, "installed_upgrade_proven": False}))


def generate(root, version):
    selected = selection(version)
    root = root.absolute()
    if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in root.parents):
        raise BaselineBlocked("ordinary_disposable_directory_required")
    root.mkdir(exist_ok=False)
    (root / "workspace.json").write_text(json.dumps({"kind": "disposable_historical_source_fixture", "version": version}))
    (root / "data").mkdir()
    (root / "runtime.toml").write_text("# Disposable historical-source fixture only\n")
    entries = source_entries(selected["source_ref"])
    extract_raw_blobs(root, entries)
    verify_source(root, version)
    env = child_environment(root)
    child = subprocess.run([sys.executable, str(Path(__file__).resolve()), "_seed", "--version", version,
                            "--output", str(root)], env=env, capture_output=True, text=True, timeout=120)
    (root / "generation.log").write_text(child.stdout + child.stderr, encoding="utf-8")
    if child.returncode:
        raise BaselineBlocked("historical_fixture_generation_failed")
    return json.loads((root / "baseline.json").read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("generate", "_seed"))
    parser.add_argument("--version", choices=("5.2.4", "5.2.12", "5.2.17"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "_seed":
            seed(args.output, args.version)
        else:
            result = generate(args.output, args.version)
            print(json.dumps({"status": "historical_fixture_created", "version": result["version"],
                              "schema": result["schema"], "installed_upgrade_proven": False}))
        return 0
    except (BaselineBlocked, OSError, ValueError, subprocess.SubprocessError) as error:
        code = str(error) if isinstance(error, BaselineBlocked) else "fixture_unavailable"
        print(json.dumps({"status": "blocked", "code": code, "installed_upgrade_proven": False}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
