"""Check the expected physical test schedule, not printer behavior."""
from collections import Counter
import csv
from io import StringIO
from pathlib import Path
import runpy

_SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "qa" / "meter_pilot_matrix.py"


def test_pilot_matrix_assignments():
    generate = runpy.run_path(str(_SCRIPT))
    rows = list(generate["expected_jobs"]())
    assert len(rows) == len({r[0] for r in rows}) == 50
    assert Counter(r[2] for r in rows) == {f"AT{i}": 5 for i in range(1, 11)}
    assert Counter((r[1], r[4]) for r in rows) == {
        (day, host): 5 for day in range(1, 6) for host in ("primary", "standby")
    }
    assert [r[4] for r in rows if r[2] == "AT1"] == ["primary", "standby"] * 2 + ["primary"]
    assert [r[4] for r in rows if r[2] == "AT10"] == ["standby", "primary"] * 2 + ["standby"]
    stream = StringIO()
    generate["write_csv"](stream, pilot_id="SYNTHETIC")
    output = list(csv.DictReader(StringIO(stream.getvalue())))
    assert len(output) == 50 and all(not row["verdict"] for row in output)
    assert all(row["auth_type"] == "account_track" for row in output)
    assert all(not row["baseline_recorded"] and not row["queue_driver_verified"] for row in output)
    assert all(not row["public_delta"] and not row["other_accounts_delta"] for row in output)
    smoke = StringIO()
    generate["write_csv"](smoke, smoke=True, pilot_id="SYNTHETIC")
    smoke_rows = list(csv.DictReader(StringIO(smoke.getvalue())))
    assert len(smoke_rows) == 4
    assert all(row["day"] == "1" and row["expected_pages"] == "1" and not row["verdict"] for row in smoke_rows)
    assert {row["expected_account_track"] for row in smoke_rows} == {"AT1", "AT2", "AT6", "AT7"}
    assert Counter(row["print_sender"] for row in smoke_rows) == {"primary": 2, "standby": 2}
    assert all(row in output for row in smoke_rows), "smoke successes must already belong to the 50 planned jobs"
    assert len({row["sheet_job_token"] for row in output}) == 50
    assert all(not row["matched_per_job_evidence"] and not row["account_track_input_method"] for row in output)
