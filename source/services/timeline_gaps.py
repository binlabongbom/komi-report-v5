"""Project gaps onto the same local wall-clock axis as the schedule and the UI."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import datetime, time
from math import inf

# The scheduler checks every 30 s. Allow for a timer tick and printer/DB latency.
GRACE_MINUTES = 1.0


@dataclass(frozen=True)
class Gap:
    lane: str
    start: float
    end: float
    identity: tuple[int, str]
    printer: str


def minute_of_day(day, stamp):
    return (stamp.astimezone().replace(tzinfo=None) - datetime.combine(day, time())).total_seconds() / 60


def _next(times, at):
    index = bisect_left(times, at)
    return times[index] if index < len(times) else inf


def _interval_gaps(start, end, minutes, successes, now, *, probes=None, cadence=0):
    """Use actual cadence, not fixed five-minute buckets which drift after startup."""
    index = bisect_left(successes, start)
    due = max(start, successes[index - 1] + minutes) if index else start
    while due < end:
        # Periodic Web is evaluated on an SNMP poll, not on a separate timer.
        if probes is not None:
            pos = bisect_left(probes, due - .5)
            opportunity = probes[pos] if pos < len(probes) else inf
            expected = probes[pos - 1] + cadence if pos else due
            due = max(due, min(opportunity, expected))
        if due >= end:
            return
        resume = successes[index] if index < len(successes) else inf
        if min(resume, now) >= due + GRACE_MINUTES:
            yield due, min(resume, end)
        if resume >= end:
            return
        index += 1
        due = resume + minutes


def find_gaps(day, bands, *, now, first, enabled, fleet_edits, events, saved):
    """Compare only eligible printers. A DB receipt must match the exact read instant."""
    if not first or now < first:
        return ()
    clock = minute_of_day(day, now)
    left, right = max(0, minute_of_day(day, first)), min(clock, 1440)
    if right <= left:
        return ()
    spans = []

    def add(lane, start, end, key, name):
        if end > start:
            spans.append(Gap(lane, start, end, key, name))

    # Walk setup revisions backwards so a new printer never inherits an old
    # one's downtime, even when both were configured in the same slot.
    windows = []
    until = right
    for stamp, previous in sorted(fleet_edits, key=lambda item: item[0], reverse=True):
        boundary = max(left, min(until, minute_of_day(day, stamp)))
        if boundary < until:
            windows.append((boundary, until, enabled))
        until, enabled = boundary, previous
    if left < until:
        windows.append((left, until, enabled))

    for begin, finish, fleet in windows:
        for key, name in fleet.items():
            evidence = events.get(key, {})
            probes = evidence.get("snmp", [])
            reports = evidence.get("web", [])
            for band in bands:
                start, end = max(begin, band.start), min(finish, band.end)
                if start >= end or not band.snmp_minutes:
                    continue
                for low, high in _interval_gaps(start, end, band.snmp_minutes, probes, clock):
                    add("snmp", low, high, key, name)
                if band.periodic_web_minutes:
                    for low, high in _interval_gaps(start, end, band.periodic_web_minutes, reports,
                                                    clock, probes=probes, cadence=band.snmp_minutes):
                        add("web", low, high, key, name)
                # The polling policy decides whether a change, calibration or
                # retry warrants Web. Stable meters need no matching Web read.
                for due in evidence.get("web_due", []):
                    if start <= due < end:
                        resume = _next(reports, due)
                        if min(resume, clock) >= due + GRACE_MINUTES:
                            add("web", due, min(resume, end), key, name)

    for key, evidence in events.items():
        receipts = sorted(saved.get(key, ()))
        for at, name in evidence.get("readings", {}).items():
            if at in saved.get(key, ()):
                continue
            start = minute_of_day(day, at)
            if not left <= start < right or clock < start + GRACE_MINUTES:
                continue
            idx = bisect_right(receipts, at)
            end = minute_of_day(day, receipts[idx]) if idx < len(receipts) else right
            add("db", start, min(end, right), key, name)

    # Collapse consecutive missed rounds per printer and lane, never across
    # an inactive interval or two different physical printers.
    merged = []
    for gap in sorted(spans, key=lambda g: (g.identity, g.lane, g.start)):
        prior = merged[-1] if merged else None
        if prior and (prior.identity, prior.lane) == (gap.identity, gap.lane) and gap.start <= prior.end:
            merged[-1] = Gap(gap.lane, prior.start, max(gap.end, prior.end), gap.identity, gap.printer)
        else:
            merged.append(gap)
    return tuple(merged)
