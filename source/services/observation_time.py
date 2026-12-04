"""Precise future observations and conservative ordering of legacy timestamps."""
from datetime import datetime
import re


def observation_stamp(stamp: datetime) -> str:
    # Explicit .000000 distinguishes a new exact whole-second observation
    # from an old timestamp whose fractional precision may have been discarded.
    return stamp.isoformat(timespec="microseconds")


def compare_observation_time(stamp: datetime, previous: str) -> int:
    before = datetime.fromisoformat(previous.replace("Z", "+00:00"))
    current = stamp if stamp.tzinfo is not None else stamp.astimezone()
    if before.tzinfo is None:
        before = before.astimezone()
    if not re.search(r"[T ]\d{2}:\d{2}:\d{2}\.\d{1,6}", previous):
        # The old format cannot establish order within its stored second.
        # Keep the existing equal-time conflict/replay policy until an
        # unambiguous later second establishes a precise observation.
        if current.replace(microsecond=0) == before.replace(microsecond=0):
            return 0
    return (current > before) - (current < before)
