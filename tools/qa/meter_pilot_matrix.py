"""Emit the five-day Account Track printer pilot expectation worksheet.

The output is an expectation sheet only. It does not contact any host, issue
print jobs, collect identifiable production data, or record an observed pass.
"""
from __future__ import annotations

import csv
import argparse
import sys
import uuid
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


def write_csv(stream: TextIO, *, smoke: bool = False, pilot_id: str = "") -> None:
    pilot_id = pilot_id or uuid.uuid4().hex[:12]
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow((
        "job_id", "day", "expected_account_track", "group", "print_sender", "paper",
        "color", "expected_pages", "auth_type", "pilot_id", "sheet_job_token",
        "queue_driver_verified", "account_track_input_method", "baseline_recorded",
        "actual_paper_pages", "printer_account_track_delta", "public_delta", "other_accounts_delta",
        "matched_per_job_evidence", "collector_owner", "report_account_track_pages", "excel_account_track_pages", "verdict",
    ))
    jobs = expected_jobs()
    for job in jobs:
        if smoke and not (job[1] == 1 and job[2] in {"AT1", "AT2", "AT6", "AT7"}):
            continue
        writer.writerow((*job, "account_track", pilot_id, f"KOMI-{pilot_id}-{job[0]}", *("" for _ in range(12))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="Four distinct planned Day 1 jobs; two serial jobs per sender")
    parser.add_argument("--pilot-id", default="", help="Reuse the same nonsecret pilot ID for full and smoke worksheets")
    options = parser.parse_args()
    write_csv(sys.stdout, smoke=options.smoke, pilot_id=options.pilot_id)
