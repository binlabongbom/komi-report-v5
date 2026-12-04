"""Emit a synthetic five-day User Authentication printer pilot worksheet.

The output is an expectation sheet only. It does not contact any host, issue
print jobs, collect identifiable production data, or record an observed pass.
"""
from __future__ import annotations

import csv
import sys
from typing import TextIO


def expected_jobs():
    for day in range(1, 6):
        for user in range(1, 11):
            group = "A" if user <= 5 else "B"
            sender = "primary" if (group == "A") == (day % 2 == 1) else "standby"
            yield (
                f"D{day:02d}-U{user:02d}", day, f"TEST{user:02d}", group,
                sender, "A4", "mono", 1,
            )


def write_csv(stream: TextIO) -> None:
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow((
        "job_id", "day", "expected_user", "group", "print_sender", "paper",
        "color", "expected_pages", "actual_paper_pages", "printer_user_delta",
        "collector_owner", "report_user_pages", "excel_user_pages", "verdict",
    ))
    for job in expected_jobs():
        writer.writerow((*job, "", "", "", "", "", ""))


if __name__ == "__main__":
    write_csv(sys.stdout)
