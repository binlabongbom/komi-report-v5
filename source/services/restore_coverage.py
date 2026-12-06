"""Read-only, bounded comparison of committed observed intervals before restore.

This is a local operator warning, not backup provenance, writer exclusion or
billing approval. Reuse the conservative historical endpoint reader; no file
timestamp, filename, row count or current device configuration proves age.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from services.history_preview import compare_snapshot, stamp
from services.history_preview_model import _scan
from services.side_by_side import require_owned_database
from tools.db_recovery import backup_database


@dataclass(frozen=True)
class Interval:
    slot: int
    serial: str
    kind: str
    subject_id: str
    first: str
    last: str
    opening: int | float
    closing: int | float

    @property
    def stream(self):
        # Slot is retained conservatively; no inferred cross-slot/epoch remap.
        return self.slot, self.serial, self.kind, self.subject_id


@dataclass(frozen=True)
class CoverageReview:
    status: str
    missing: tuple[Interval, ...]
    current_digest: str
    selected_digest: str
    selectable: bool
    partial: bool


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _read(source, destination):
    # Existing SQLite backup path respects committed WAL data and validates
    # referenced archives. All inspection happens on this disposable snapshot.
    require_owned_database(source)
    backup_database(Path(source), destination)
    facts, checked = [], []
    partial = False
    with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA user_version").fetchone()[0] != 35:
            raise ValueError("unsupported_coverage_schema")
        scopes = _scan(conn, destination)
        if len(scopes) > 32:
            raise ValueError("coverage_limit")
        for scope in scopes:
            first, last = date.fromisoformat(scope["first"]), date.fromisoformat(scope["last"])
            if (last - first).days > 365:
                raise ValueError("coverage_limit")
            report = compare_snapshot(conn, destination, slot=scope["slot"], serial=scope["serial"],
                                      start=first, end=last, kind=scope["kind"],
                                      subject_id=scope["subject_id"], epoch=None)
            checked.append((scope, report))
            for row in report["rows"]:
                # Public, resets, unknown epochs, ambiguous/missing endpoints,
                # and report/proof disagreement never establish comparability.
                if scope["kind"] == "public" or row["status"] != "matched":
                    partial = True
                    continue
                facts.append(Interval(scope["slot"], scope["serial"], scope["kind"], scope["subject_id"],
                                      row["observed_start"], row["observed_end"],
                                      row["opening"], row["closing"]))
    return tuple(facts), _digest(checked), partial


def _covers(selected, current):
    if selected.stream != current.stream:
        return False
    # Require an exact original opening anchor. A broader numerical envelope
    # without that anchor is not evidence for this interval or epoch.
    return (stamp(selected.first) == stamp(current.first) and selected.opening == current.opening
            and stamp(selected.last) >= stamp(current.last) and selected.closing >= current.closing
            and (stamp(selected.last) != stamp(current.last) or selected.closing == current.closing))


def review_restore(current, selected):
    """Return bounded facts; errors are static and never expose SQL/private data."""
    with TemporaryDirectory(prefix="komi-restore-coverage-") as folder:
        root = Path(folder)
        try:
            active, current_digest, active_partial = _read(current, root / "current/database.sqlite3")
            candidate, selected_digest, selected_partial = _read(selected, root / "selected/database.sqlite3")
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError, sqlite3.Error):
            return CoverageReview("unreadable", (), "", "", False, True)
    shared = {r.stream for r in active} & {r.stream for r in candidate}
    # No conclusion about age for a different printer, account, epoch or a
    # legacy/manual database with no trustworthy original observation pair.
    conflicts = {r.stream for r in active for c in candidate if r.stream == c.stream
                 and ((stamp(r.first) == stamp(c.first) and r.opening != c.opening)
                      or (stamp(r.last) == stamp(c.last) and r.closing != c.closing)
                      or (stamp(c.last) > stamp(r.last) and c.closing < r.closing
                          and stamp(c.first) == stamp(r.first)))}
    missing = tuple(r for r in active if r.stream in shared - conflicts
                    and not any(_covers(c, r) for c in candidate))
    partial = active_partial or selected_partial or {r.stream for r in active} != {r.stream for r in candidate}
    if conflicts:
        status = "incomparable"
        missing = ()
        partial = True
    elif missing:
        status = "missing_intervals"
    elif shared and not partial:
        status = "covered"
    else:
        status = "incomparable"
    return CoverageReview(status, missing, current_digest, selected_digest, True, partial)


def review_still_matches(review, current, copied):
    latest = review_restore(current, copied)
    return (latest.selectable and latest.current_digest == review.current_digest
            and latest.selected_digest == review.selected_digest)
