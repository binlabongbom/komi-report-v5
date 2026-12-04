"""Emit the five-day Account Track printer pilot expectation worksheet.

The output is an expectation sheet only. It does not contact any host, issue
print jobs, collect identifiable production data, or record an observed pass.
"""
from __future__ import annotations

import csv
import argparse
import sys
from typing import TextIO


def expected_jobs():
    for day in range(1, 6):
        for user in range(1, 11):
            group = "A" if user <= 5 else "B"
            sender = "primary" if (group == "A") == (day % 2 == 1) else "standby"
            yield (
                f"D{day:02d}-AT{user:02d}", day, f"AT{user}", group,
                sender, "A4", "mono", 1,
            )


def write_csv(stream: TextIO, *, smoke: bool = False) -> None:
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow((
        "job_id", "day", "expected_account_track", "group", "print_sender", "paper",
        "color", "expected_pages", "auth_type", "queue_driver_verified", "baseline_recorded",
        "actual_paper_pages", "printer_account_track_delta", "public_delta", "other_accounts_delta",
        "collector_owner", "report_account_track_pages", "excel_account_track_pages", "verdict",
    ))
    jobs = [("SMOKE-AT01", 0, "AT1", "A", "primary", "A4", "mono", 1)] if smoke else expected_jobs()
    for job in jobs:
        writer.writerow((*job, "account_track", *("" for _ in range(10))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="One-page pre-pilot expectation only")
    write_csv(sys.stdout, smoke=parser.parse_args().smoke)
