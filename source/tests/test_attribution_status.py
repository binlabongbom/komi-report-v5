"""Synthetic persistent-witness presentation; production provider stays closed."""
from dataclasses import asdict, replace
import hashlib
import json
import subprocess
import sys
from threading import Event

import pytest
from PyQt6.QtCore import Qt

import database
from i18n import set_language, apply_language
from services import attribution_status as status
from services.network_activity import load_network_activity
from services.reader_jobs import ReadScope
from ui.network_activity import NetworkActivityPanel
from test_network_activity import Runtime
from test_peer_history_runtime import until
from test_reader_jobs import fixture


def witness(phase='outage', **changes):
    base = status.IntervalWitness(ReadScope('fixture-company', 0, 'FIXTURE-DEVICE', 'fixture-settings', 'fixture-epoch'),
        'fixture-episode', 1, phase, last_verified_at='2026-09-18T16:50:00Z',
        first_failure_at='2026-09-18T16:55:00Z', pending=1)
    return replace(base, **changes)


@pytest.mark.parametrize('language', ['th', 'en'])
def test_legacy_read_and_receipt_times_are_not_authority_interval_bounds(language, monkeypatch):
    from services.web_observations import WebObservationStore
    fixture()
    event = WebObservationStore().page()['events'][0]
    WebObservationStore().acknowledge('fixture-peer', [event['id']])
    database.set_cfg('roaming_interval_witness', '{"phase":"reviewed","pending":0}')
    monkeypatch.setenv('KOMI_ROAMING_INTERVAL_WITNESS', 'fixture-untrusted-json')
    assert status.verified_interval_witnesses(None) == ()
    set_language(language)
    path = database.get_db_path()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    data = load_network_activity(path, [])
    assert data['attribution'] == [status.unavailable()]
    text = status.render_attribution_status(data['attribution'])
    assert ('ยังไม่ทราบ' if language == 'th' else 'Unknown') in text
    assert '2026' not in text and 'UTC+07:00' not in text
    assert 'samples pending: 0' not in text
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize('damage', ['naive', 'reversed', 'bool_pending', 'raw_dict', 'duplicate_scope'])
def test_unverified_or_inconsistent_witness_does_not_show_trusted_times(monkeypatch, damage):
    value = witness()
    if damage == 'naive':
        value = replace(value, first_failure_at='2026-09-18T16:55:00')
    elif damage == 'reversed':
        value = replace(value, first_failure_at='2026-09-18T16:00:00Z')
    elif damage == 'bool_pending':
        value = replace(value, pending=False)
    elif damage == 'raw_dict':
        value = asdict(value)
    values = (value, value) if damage == 'duplicate_scope' else (value,)
    monkeypatch.setattr(status, 'verified_interval_witnesses', lambda conn: values)
    assert load_network_activity(database.get_db_path(), [])['attribution'] == [status.unavailable()]


def test_zero_pending_and_reconnection_do_not_mean_gap_review_completed():
    row = status.present(witness('reconnected', reconnected_at='2026-09-18T17:05:00Z', pending=0))
    assert row['state'] == 'reconnected' and row['reviewed_at'] is None
    # A completion claim without complete bounds remains incomplete.
    row = status.present(witness('reviewed', reconnected_at='2026-09-18T17:05:00Z',
        reviewed_at='2026-09-18T17:12:00Z', pending=0, coverage_complete=True))
    assert row['state'] == 'incomplete' and row['reviewed_at'] is None


@pytest.mark.parametrize('language', ['th', 'en'])
def test_async_outage_restart_rejoin_and_review_from_synthetic_persistent_fixture(tmp_path, monkeypatch, language):
    set_language(language)
    record = tmp_path / 'synthetic-witness.json'
    def save(value):
        record.write_text(json.dumps(asdict(value)), encoding='utf8')
    def trusted_fixture(conn):
        assert conn.execute('PRAGMA query_only').fetchone()[0] == 1
        data = json.loads(record.read_text(encoding='utf8'))
        data['scope'] = ReadScope(**data['scope'])
        return (status.IntervalWitness(**data),)
    # This replacement is a fixture reader, not a selectable production path.
    monkeypatch.setattr(status, 'verified_interval_witnesses', trusted_fixture)
    save(witness())
    baseline = database.get_db_path().read_bytes()
    panel = NetworkActivityPanel()
    panel.bind_runtime(Runtime([]))
    panel.show()
    try:
        until(lambda: '18/09/2026 23:55:00 UTC+07:00' in panel.attribution_status.text())
        assert panel.attribution_status.textFormat() == Qt.TextFormat.PlainText
        assert '18/09/2026 23:50:00 UTC+07:00' in panel.attribution_status.text()
    finally:
        panel.close()
        panel._pool.shutdown(wait=True)
    # Restart/rejoin: transport can be complete while attribution remains held.
    save(witness('reconnected', revision=2, reconnected_at='2026-09-18T17:05:00Z', pending=0))
    panel = NetworkActivityPanel()
    panel.bind_runtime(Runtime([]))
    panel.show()
    try:
        until(lambda: '19/09/2026 00:05:00 UTC+07:00' in panel.attribution_status.text())
        text = panel.attribution_status.text()
        assert ('ยังไม่ยืนยันยอดช่วงที่ขาด' if language == 'th' else 'not yet verified') in text
        assert ('ตรวจยอดครบ: ยังไม่ทราบ' if language == 'th' else 'Attribution reviewed: Unknown') in text
        save(witness('reviewed', revision=3, reconnected_at='2026-09-18T17:05:00Z',
            reviewed_at='2026-09-18T17:12:00Z', covered_through_at='2026-09-18T17:10:00Z',
            pending=0, coverage_complete=True))
        panel.refresh_button.click()
        until(lambda: '19/09/2026 00:12:00 UTC+07:00' in panel.attribution_status.text())
        assert ('ตรวจหลักฐานและยอดช่วงที่ขาดครบแล้ว' if language == 'th' else 'reviewed and caught up') in panel.attribution_status.text()
        # Refresh in the other locale uses the same evidence, not translated data.
        set_language('en' if language == 'th' else 'th')
        apply_language(panel)
        assert ('Attribution reviewed:' if language == 'th' else 'ตรวจยอดครบ:') in panel.attribution_status.text()
        assert database.get_db_path().read_bytes() == baseline
    finally:
        panel.close()
        panel._pool.shutdown(wait=True)


def test_failed_status_reload_clears_verified_attribution_claim(monkeypatch):
    import ui.network_activity as module
    set_language('en')
    monkeypatch.setattr(status, 'verified_interval_witnesses', lambda conn: (
        witness('healthy', first_failure_at=None, pending=0, coverage_complete=True,
                covered_through_at='2026-09-18T16:50:00Z'),))
    panel = NetworkActivityPanel()
    panel.bind_runtime(Runtime([]))
    panel.show()
    try:
        until(lambda: '18/09/2026 23:50:00' in panel.attribution_status.text())
        def fail(*args):
            raise OSError('Synthetic status read failure')
        monkeypatch.setattr(module, 'load_network_activity', fail)
        panel.refresh_button.click()
        until(lambda: 'Unable to load status' in panel.summary.text())
        assert 'Last verified: Unknown' in panel.attribution_status.text()
        assert '18/09/2026' not in panel.attribution_status.text()
    finally:
        panel.close()
        panel._pool.shutdown(wait=True)


def test_async_result_from_previous_database_cannot_keep_verified_claim(tmp_path, monkeypatch):
    import ui.network_activity as module
    set_language('en')
    original_path = database.get_db_path()
    def provider(conn):
        path = conn.execute('PRAGMA database_list').fetchone()[2]
        return ((witness('healthy', first_failure_at=None, pending=0, coverage_complete=True,
                         covered_through_at='2026-09-18T16:50:00Z'),)
                if str(original_path) == path else ())
    monkeypatch.setattr(status, 'verified_interval_witnesses', provider)
    original = module.load_network_activity
    entered, release = Event(), Event()
    block = []
    def delayed(path, members):
        if block and str(path) == str(original_path):
            entered.set()
            assert release.wait(5)
        return original(path, members)
    monkeypatch.setattr(module, 'load_network_activity', delayed)
    panel = NetworkActivityPanel()
    panel.bind_runtime(Runtime([]))
    panel.show()
    try:
        until(lambda: '18/09/2026 23:50:00' in panel.attribution_status.text())
        block.append(True)
        panel.refresh_button.click()
        assert entered.wait(3)
        database.set_db_path(tmp_path / 'different-synthetic.sqlite3')
        database.init_db()
        release.set()
        until(lambda: 'Last verified: Unknown' in panel.attribution_status.text())
        assert '18/09/2026' not in panel.attribution_status.text()
    finally:
        release.set()
        panel.close()
        panel._pool.shutdown(wait=True)
        database.set_db_path(original_path)


def test_synthetic_episode_bounds_survive_separate_reader_processes(tmp_path):
    path = tmp_path / 'synthetic-episode.json'
    script = '''import json,sys
from pathlib import Path
from services import attribution_status as status
from services.network_activity import load_network_activity
from services.reader_jobs import ReadScope
assert status.verified_interval_witnesses(None) == ()
def fixture(conn):
    assert conn.execute('PRAGMA query_only').fetchone()[0] == 1
    data=json.loads(Path(sys.argv[2]).read_text(encoding='utf8'))
    data['scope']=ReadScope(**data['scope'])
    return (status.IntervalWitness(**data),)
# Test-only injection, not an application CLI/configuration option.
status.verified_interval_witnesses=fixture
print(json.dumps(load_network_activity(sys.argv[1],[])['attribution']))
'''
    before = database.get_db_path().read_bytes()
    values = [witness(), witness('reconnected', revision=2, reconnected_at='2026-09-18T17:05:00Z', pending=0)]
    for value in values:
        path.write_text(json.dumps(asdict(value)), encoding='utf8')
        result = subprocess.run([sys.executable, '-B', '-c', script, str(database.get_db_path()), str(path)],
                                capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        row = json.loads(result.stdout)[0]
        assert row['first_failure_at'] == values[0].first_failure_at
        assert row['last_verified_at'] == values[0].last_verified_at
        assert row['state'] == value.phase and row['reviewed_at'] is None
    assert database.get_db_path().read_bytes() == before
