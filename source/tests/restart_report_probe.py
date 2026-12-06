"""Fresh, read-only report instance for the existing disk-backed boot scenario."""
from datetime import date
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event

import database
from komi_snmp_profiler.credential_store import SessionCredentialStore
from services.collector_activation import collection_permitted
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfigRepository
from services.report_snapshot import load_report_snapshot
from services.subject_history import SubjectDailyCacheStore


def main(path):
    # Reading saved reports needs no collector activation or printer vault.
    assert collection_permitted() is False
    database.set_db_path(Path(path))
    with sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True) as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 35
    repository = DeviceConfigRepository(credential_store=SessionCredentialStore())
    cache, subjects = DailyCacheStore(), SubjectDailyCacheStore()
    period = ('2026-12-04', '2026-12-06')
    expected = [('2026-12-04', 4), ('2026-12-05', 5), ('2026-12-06', 6)]
    results = []
    for _ in range(2):
        users = load_report_snapshot(1, period, cache=cache, subject_cache=subjects,
            repository=repository, cancelled=Event(), database_path=path)
        legacy = load_report_snapshot(4, period, cache=cache, subject_cache=subjects,
            repository=repository, cancelled=Event(), database_path=path)
        daily = sorted((str(r.period_start), r.total) for r in users.data['daily_records'])
        assert daily == expected, (daily, [(r.held_days, r.held_evidence, r.remarks) for r in users.data['daily_records']])
        user, = users.data['prepared_models']['users']
        assert user['usage'] == 15 and user['name'] == 'User 1'
        raw = legacy.data['raw_counter_records']
        for kind, field in (('', 'counter.total.total'), ('user', 'counter.user.total.total')):
            rows = sorted((str(r.record_date), r.delta_value) for r in raw
                          if r.subject_type == kind and r.canonical_field == field)
            assert rows == expected, (kind, rows)
        assert len({(r.record_date, r.canonical_field, r.source_path, r.subject_type,
                     r.subject_id, r.device_serial_snapshot) for r in raw}) == len(raw)
        assert all(date(2026, 12, 4) <= r.record_date <= date(2026, 12, 6) for r in raw)
        results.append(dict(daily=daily, user_pages=user['usage'], raw_records=len(raw)))
    assert results[0] == results[1]
    assert collection_permitted() is False
    print(json.dumps(results[0]))


if __name__ == '__main__':
    main(sys.argv[1])
