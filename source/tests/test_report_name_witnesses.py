from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from services import report_subject_names as names_module
from services.report_models import build_user_rows
from test_report_subject_names import raw, subject


@pytest.mark.parametrize("aggregate_name", ["", "7", "Old real name"])
def test_repeated_raw_name_witnesses_retain_latest_real_name_and_counter_pages(aggregate_name):
    subjects = (subject(name=aggregate_name, subject_id="007", usage=23),)
    records = (raw(name="Alice", subject_id="007", usage=2),
               raw(name="Alice", subject_id="007", usage=3),
               raw(2, name="Bob", subject_id="007", usage=5),
               raw(2, name="Bob", subject_id="007", usage=6),
               raw(3, name="7", subject_id="007", usage=7))
    rows = build_user_rows(subjects, records)
    assert len(rows) == 1
    assert (rows[0]["name"], rows[0]["usage"], rows[0]["print"]) == ("Bob", 23, 23)
    assert rows[0]["by_slot"][0]["print_a4_color"] == 23


def test_raw_name_ties_keep_source_order_including_return_to_a_previous_name():
    subjects = (subject(name="7", subject_id="007", usage=10),)
    records = tuple(raw(2, name=name, subject_id="007", usage=amount)
                    for name, amount in (("Alice", 1), ("Alice", 2), ("Bob", 3), ("Alice", 4)))
    row, = build_user_rows(subjects, records)
    assert (row["name"], row["usage"], row["print"]) == ("Alice", 10, 10)


def test_same_day_subject_name_wins_but_a_later_raw_name_can_replace_it():
    subjects = (subject(2, name="Aggregate name", subject_id="007", usage=12),)
    same_day = (raw(2, name="Raw name", subject_id="007"),
                raw(2, name="Raw name", subject_id="007", usage=7))
    assert build_user_rows(subjects, same_day)[0]["name"] == "Aggregate name"
    later = tuple(replace(record, record_date=date(2026, 8, 3)) for record in same_day)
    assert build_user_rows(subjects, later)[0]["name"] == "Raw name"


def test_physical_identity_cache_keeps_slot_only_ambiguity_subject_types_and_leading_zeroes():
    subjects = (subject(name="", subject_id="007", usage=5),
                subject(name="", subject_id="007", serial="B", usage=7),
                replace(subject(name="", subject_id="007", usage=11), subject_type="account"),
                replace(subject(name="", subject_id="007", usage=13),
                        device_identity="", device_serial_snapshot=""))
    records = (raw(name="007", subject_id="007", usage=5),
               raw(name="7", subject_id="007", serial="B", usage=7),
               replace(raw(name="", subject_id="007", usage=11), subject_type="account"),
               replace(raw(name="", subject_id="007", usage=13), device_serial_snapshot=""))
    rows = build_user_rows(subjects, records)
    assert sorted((row["type"], row["usage"], row["print"]) for row in rows) == [
        ("account", 11, 11), ("user", 5, 5), ("user", 7, 7), ("user", 13, 13)]
    assert all(row["name"] == "007" for row in rows)
    assert len({row["key"] for row in rows}) == 4


def test_equal_datetime_instants_do_not_hide_their_different_observed_local_days():
    def record(name, stamp):
        return SimpleNamespace(device_slot=0, device_serial_snapshot="A", subject_type="user",
                               subject_id="007", subject_name=name, latest_at=stamp)
    before_midnight = datetime(2026, 8, 1, 23, 30, tzinfo=UTC)
    same_instant = before_midnight.astimezone(timezone(timedelta(hours=7)))
    records = (record("Alice", before_midnight), record("Alice", same_instant),
               record("Bob", before_midnight + timedelta(minutes=10)))
    index = names_module.build_subject_name_index((), records)
    assert index.name(records[-1]) == "Alice"


def test_duplicate_name_evidence_still_checks_cancellation_at_every_original_boundary():
    repeated = raw(subject_id="007", name="Alice")
    checkpoints = []
    names_module.build_subject_name_index((), (repeated,) * 2050, checkpoint=checkpoints.append)
    assert checkpoints == [0, 1024, 2048]


def test_repeated_names_normalize_each_physical_description_once(monkeypatch):
    repeated = raw(subject_id="007", name="Alice")
    count = 0
    original = names_module.subject_device_identity

    def counted(record):
        nonlocal count
        count += 1
        return original(record)

    monkeypatch.setattr(names_module, "subject_device_identity", counted)
    records = (repeated,) * 128 + (replace(repeated, device_serial_snapshot=" B "),) * 128
    index = names_module.build_subject_name_index((), records)
    assert index.names == {(0, "serial:A", "user", "007"): "Alice",
                           (0, "serial:B", "user", "007"): "Alice"}
    assert count == 2
