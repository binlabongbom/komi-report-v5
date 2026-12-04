"""Repeat synthetic report/export workloads and verify their independent totals.

No customer data, network, running Collector or installed database is used.
Compare JSON output from the same command before and after a change; workbook
hashes cover values and cell formatting, excluding ZIP metadata timestamps.
"""

import argparse
from collections.abc import Mapping
from dataclasses import fields, is_dataclass, replace
from datetime import UTC, date, datetime
import gc
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "source"), str(ROOT / "source/tests")]

import database
from excel_export_fixture import report_for
from openpyxl import load_workbook
from services.report_excel_export import export_cloud_reports_xlsx
from services.report_models import build_legacy_raw_tables, build_user_rows


def reference_functions(ref):
    """Load only the three owned report modules from a local Git reference.

    Other helpers stay identical to the working version, so interleaved samples
    isolate these modules without checking out files or changing the index.
    """
    modules = {}
    for name in ("report_subject_names", "report_models", "report_excel_export"):
        path = f"source/services/{name}.py"
        content = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=ROOT,
                                 check=True, capture_output=True, text=True).stdout
        module = ModuleType(f"_benchmark_baseline_{name}")
        module.__file__ = str(ROOT / path)
        sys.modules[module.__name__] = module
        exec(compile(content, module.__file__, "exec"), module.__dict__)
        modules[name] = module
    names = modules["report_subject_names"].build_subject_name_index
    modules["report_models"].build_subject_name_index = names
    modules["report_excel_export"].build_subject_name_index = names
    return (modules["report_models"].build_user_rows,
            modules["report_models"].build_legacy_raw_tables,
            modules["report_excel_export"].export_cloud_reports_xlsx)


def normalized(value):
    if is_dataclass(value):
        return {field.name: normalized(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): normalized(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [normalized(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(normalized(item) for item in value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def digest(value):
    payload = json.dumps(normalized(value), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify_users(rows, *, users, days, printers):
    assert len(rows) == users
    assert {row["name"] for row in rows} == {f"User {number:03d}" for number in range(users)}
    assert sum(row["usage"] for row in rows) == users * days * 8 * printers
    for row in rows:
        assert row["usage"] == days * 8 * printers
        assert row["print"] == row["copy"] == days * 4 * printers
        assert len(row["by_slot"]) == printers
        for slot in row["by_slot"].values():
            assert slot["total"] == days * 8
            assert slot["cost_available"] and slot["cost"] == days * 16
            for operation in ("print", "copy"):
                for size in ("a3", "a4"):
                    for color in ("color", "bw"):
                        assert slot[f"{operation}_{size}_{color}"] == days


def verify_legacy(tables, *, users, days, printers):
    machine, subjects, daily = tables
    assert len(machine.rows) == 8 and len(machine.headers) == printers + 2
    assert all(cell.total == users * days and not cell.needs_review
               for row in machine.rows for cell in row[2:])
    assert len(subjects.rows) == users and len(subjects.headers) == 1 + 8 * printers
    assert all(cell.total == days and not cell.needs_review
               for row in subjects.rows for cell in row[1:])
    assert sum(cell.total for row in subjects.rows for cell in row[1:]) == users * days * 8 * printers
    assert len(daily.rows) == days and len(daily.headers) == 1 + 8 * printers
    assert all(cell.total == users and not cell.needs_review
               for row in daily.rows for cell in row[1:])


def verify_workbook(path, *, users, days, printers):
    book = load_workbook(path)
    try:
        user_rows = list(book["มุมมองผู้ใช้"].iter_rows(min_row=5, values_only=True))
        assert len(user_rows) == users
        assert all(row[-2] == days * 8 * printers for row in user_rows)
        assert sum(row[-2] for row in user_rows) == users * days * 8 * printers
        # Three fixed columns followed by 25 columns per physical printer.
        assert all(row[27 + slot * 25] == days * 16
                   for row in user_rows for slot in range(printers))
        legacy_rows = list(book["Legacy-ผู้ใช้"].iter_rows(min_row=5, values_only=True))
        assert len(legacy_rows) == users
        assert all(len(row) == 1 + 8 * printers and all(value == days for value in row[1:])
                   for row in legacy_rows)
        payload = []
        for sheet in book:
            payload.append({
                "name": sheet.title,
                "cells": [[(cell.value, cell.data_type, cell.number_format, cell.style_id)
                           for cell in row] for row in sheet],
                "merged": sorted(str(item) for item in sheet.merged_cells),
                "freeze": sheet.freeze_panes,
                "filter": sheet.auto_filter.ref,
                "widths": {key: item.width for key, item in sheet.column_dimensions.items()},
            })
        return digest(payload)
    finally:
        book.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--users", type=int, default=90)
    parser.add_argument("--printers", type=int, default=3)
    parser.add_argument("--compare-ref", help="Interleave the working files with a local Git reference")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if min(args.runs, args.days, args.users, args.printers) < 1:
        parser.error("Workload dimensions and runs must be positive")
    workload = {key: getattr(args, key) for key in ("users", "days", "printers")}
    previous_db = database.DB_PATH
    with tempfile.TemporaryDirectory(prefix="komi-synthetic-report-") as directory:
        folder = Path(directory)
        database.set_db_path(folder / "synthetic.db")
        try:
            database.init_db()
            report = replace(report_for(**workload), generated_at=datetime(2026, 8, 1, tzinfo=UTC))
            versions = {"current": (build_user_rows, build_legacy_raw_tables, export_cloud_reports_xlsx)}
            if args.compare_ref:
                versions["baseline"] = reference_functions(args.compare_ref)
            operations = {}
            for version, (users_builder, legacy_builder, exporter) in versions.items():
                operations[version] = {
                    "users": lambda builder=users_builder: builder(
                        report.subjects, report.raw_counter_records, category_costs=report.category_costs),
                    "legacy": lambda builder=legacy_builder: builder(report.raw_counter_records, report.devices),
                    "excel": lambda exporter=exporter, version=version: exporter(folder / f"{version}.xlsx", report),
                }
            phases = ("users", "legacy", "excel")
            samples = {version: {key: [] for key in phases} for version in versions}
            hashes = {version: {key: set() for key in phases} for version in versions}
            # Warm all paths before measurement without keeping their outputs.
            for version in versions:
                for operation in operations[version].values():
                    operation()
            for run in range(args.runs):
                order = list(versions)
                if run % 2:
                    order.reverse()
                for phase in phases:
                    for version in order:
                        gc.collect()
                        started = perf_counter()
                        result = operations[version][phase]()
                        samples[version][phase].append(perf_counter() - started)
                        if phase == "users":
                            verify_users(result, **workload)
                            signature = digest(result)
                        elif phase == "legacy":
                            verify_legacy(result, **workload)
                            signature = digest(result)
                        else:
                            signature = verify_workbook(result, **workload)
                        hashes[version][phase].add(signature)
            assert all(len(items) == 1 for values in hashes.values() for items in values.values()), \
                "Outputs changed between identical runs"
            signatures = {version: {key: next(iter(values)) for key, values in phases.items()}
                          for version, phases in hashes.items()}
            assert all(values == signatures["current"] for values in signatures.values()), \
                "Current output differs from the reference"
            summary = {
                "synthetic": True,
                "workload": {**workload, "raw_rows": len(report.raw_counter_records)},
                "runs": args.runs,
                "comparison_ref": args.compare_ref,
                "seconds": samples,
                "median_seconds": {version: {key: statistics.median(values) for key, values in phases.items()}
                                   for version, phases in samples.items()},
                "semantic_sha256": signatures,
                "independent_totals_verified": True,
            }
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(summary))
        finally:
            database.set_db_path(previous_db)


if __name__ == "__main__":
    main()
