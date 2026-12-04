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
    assert Counter(r[2] for r in rows) == {f"TEST{i:02d}": 5 for i in range(1, 11)}
    assert Counter((r[1], r[4]) for r in rows) == {
        (day, host): 5 for day in range(1, 6) for host in ("primary", "standby")
    }
    assert [r[4] for r in rows if r[2] == "TEST01"] == ["primary", "standby"] * 2 + ["primary"]
    assert [r[4] for r in rows if r[2] == "TEST10"] == ["standby", "primary"] * 2 + ["standby"]
    stream = StringIO()
    generate["write_csv"](stream)
    output = list(csv.DictReader(StringIO(stream.getvalue())))
    assert len(output) == 50 and all(not row["verdict"] for row in output)
