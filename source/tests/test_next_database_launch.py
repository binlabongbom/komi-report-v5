"""Next-path bootstrap and actual entry rejection, with passive local owners.

No Collector/network is started: an existing QLocalServer/QLockFile test double
observes whether the old DB would be addressed. Failure cases execute app.py's
real __main__ entry, stopping before MainWindow/collection. This is not an
installed task, a cutover fence, or proof that collection stayed running on a VM.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PyQt6.QtCore import QLockFile
from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import QApplication

from services.background_agent import agent_lock_path, agent_server_name
from services.restore_coverage import review_restore
from services.side_by_side import owner_path
from test_restore_coverage import snapshots as snapshots
from test_restore_coverage_ui import restore


ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def old_owner(path):
    lock, server = QLockFile(str(agent_lock_path(path))), QLocalServer()
    assert lock.tryLock(0)
    assert server.listen(agent_server_name(path))
    try:
        yield lock, server
    finally:
        server.close()
        lock.unlock()


def intact(lock, server):
    QApplication.processEvents()
    assert lock.isLocked() and server.isListening() and not server.hasPendingConnections()


def environment(config):
    env = dict(os.environ)
    env["KOMI_V53_RUNTIME_CONFIG"] = str(config)
    for key in ("KOMI_V53_DB_PATH", "KOMI_CI_COLLECTION", "KOMI_CI_OUTCOMES"):
        env.pop(key, None)
    return env


def child(script, config, *args):
    return subprocess.run([sys.executable, "-c", script, *map(str, args)], cwd=ROOT,
                          env=environment(config), capture_output=True, text=True,
                          encoding="utf8", timeout=45)


def test_cancelled_settings_choice_never_addresses_old_live_owner(snapshots, monkeypatch, tmp_path):
    current, older, _, _ = snapshots
    before = current.read_bytes(), older.read_bytes()
    with old_owner(current) as (lock, server):
        page, _, config, original, target, _, warnings, _ = restore(monkeypatch, tmp_path, older, "keep")
        try:
            intact(lock, server)
            assert config.read_bytes() == original and not target.exists() and not warnings
            assert (current.read_bytes(), older.read_bytes()) == before
        finally:
            page.close()


PROBE = r'''
import json,sys
from datetime import date
from pathlib import Path
import database
from services.monthly_history import load_usage_history
from services.collector_activation import collection_permitted
from komi_snmp_profiler.credential_store import SessionCredentialStore
from services import device_config
device_config.platform_credential_store=lambda:SessionCredentialStore()
assert collection_permitted() is False
rows=load_usage_history([0],granularity='daily',period_start=date(2026,9,1),period_end=date(2026,9,3))
print(json.dumps({'selected':str(Path(database.get_db_path()).resolve()),'pages':sum(r.total for r in rows),'collection_enabled':False}))
'''


BOOT_REVIEW = r'''
import json,sys
from pathlib import Path
from services import background_agent,windows_boot_collector as boot
from services.collector_activation import collection_permitted
from database import get_db_path
assert collection_permitted() is False
# Identity only is synthetic; actual profile comparison and CLI gating run.
boot.current_user_sid=lambda:sys.argv[2]
def forbidden(**kwargs):
    raise AssertionError('A diagnostic or closed boot task started collection')
background_agent.main=forbidden
arguments=['--database',sys.argv[1],'--owner-sid',sys.argv[2]]
checked=boot.main(['--check',*arguments])
started=boot.main(['--run',*arguments])
print(json.dumps({'selected':str(Path(get_db_path()).resolve()),
                  'check_exit':checked,'run_exit':started}))
'''


def test_fresh_bootstrap_can_still_select_stale_copy_after_later_old_database_commit(snapshots, monkeypatch, tmp_path):
    from datetime import date, datetime
    current, _, same, writer = snapshots
    from xml.etree import ElementTree as ET
    from services import collector_activation, windows_boot_collector as boot
    sid = 'S-1-5-21-100-200-300-1001'
    # Pure, disabled task definition prepared for the original DB. No export,
    # registration, SID query, native vault or task execution takes place.
    with monkeypatch.context() as closed:
        closed.setattr(collector_activation, 'collection_permitted', lambda: False)
        definition = boot.task_xml(current, sid)
    task = ET.fromstring(definition)
    ns = {'t': boot.TASK_NAMESPACE}
    assert task.find('t:Settings/t:Enabled', ns).text == 'false'
    task_arguments = task.find('t:Actions/t:Exec/t:Arguments', ns).text
    assert str(current) in task_arguments
    with old_owner(current) as (lock, server):
        page, _, config, _, target, _, warnings, _ = restore(monkeypatch, tmp_path, same, "use")
        try:
            assert target.exists() and not warnings
            saved = config.read_bytes()
            writer.interval(3, 10, 12)  # AFTER final Settings recheck/path save.
            from test_historical_upgrade_baselines import baseline
            from services.reconciliation import reconcile_web_counters
            at = datetime(2026, 9, 4, 8, tzinfo=baseline.THAI)
            pending = baseline.meter_reading(0, 1012, 62, at)
            reconciled = reconcile_web_counters({c.canonical_field: c.count
                                                 for c in pending.counters if c.subject_type is None})
            writer.daily.update_reading(0, pending, at=at, reconciliation=reconciled)
            writer.subject.update_reading(0, pending, at=at)
            state = json.loads(writer.daily.path(0, date(2026, 9, 4)).read_text())
            assert state['opening']['counter.total.total'] == state['latest']['counter.total.total'] == 1012
            assert state['sample_count'] == 1  # Real unfinalized baseline, no extra posting.
            before = current.read_bytes(), target.read_bytes()
            cache_before = {p.relative_to(current.parent): p.read_bytes()
                            for p in (current.parent / 'runtime-cache').rglob('*.json')}
            assert cache_before  # Never accept a vacuous pending-cache preservation check.
            result = child(PROBE, config)
            assert result.returncode == 0, result.stdout + result.stderr
            proof = json.loads(result.stdout)
            assert Path(proof["selected"]) == target.resolve() and proof["pages"] == 10
            assert proof["collection_enabled"] is False
            review = review_restore(current, target)
            assert review.status == "missing_intervals" and any(i.closing-i.opening == 2 for i in review.missing)
            # The saved path does not retarget an existing boot definition.
            # Its real read-only CLI refuses the config/path mismatch, while
            # --run remains closed even before identity/vault/agent access.
            assert str(target) not in task_arguments
            checked = child(BOOT_REVIEW, config, current, sid)
            assert checked.returncode == 0, checked.stdout + checked.stderr
            assert json.loads(checked.stdout) == {
                'selected': str(target.resolve()), 'check_exit': 3, 'run_exit': 3}
            assert [json.loads(line) for line in checked.stderr.splitlines()] == [
                {'status': 'blocked', 'code': 'desktop_database_mismatch'},
                {'status': 'blocked', 'code': collector_activation.HOLD_REASON}]
            reopened = child(PROBE, config)
            assert reopened.returncode == 0, reopened.stdout + reopened.stderr
            assert json.loads(reopened.stdout) == proof  # No additive reading/replay.
            assert {p.relative_to(current.parent): p.read_bytes()
                    for p in (current.parent / 'runtime-cache').rglob('*.json')} == cache_before
            assert config.read_bytes() == saved and (current.read_bytes(), target.read_bytes()) == before
            intact(lock, server)
        finally:
            page.close()


ENTRY = r'''
import json,runpy,sys
from pathlib import Path
from PyQt6.QtWidgets import QMessageBox
import services.autostart as autostart
import services.background_agent as agent
from services.collector_activation import collection_permitted
from komi_snmp_profiler.credential_store import SessionCredentialStore
from services import device_config
assert collection_permitted() is False
device_config.platform_credential_store=lambda:SessionCredentialStore()
# No Windows task/registration mutation; all remaining entry code is real.
autostart.refresh_existing_autostart=lambda:None
QMessageBox.information=lambda *a,**k:None
calls=[]
real_stop=agent.stop_running_background_agent
def stop(path):
    calls.append(str(Path(path).resolve()))
    return real_stop(path,timeout_ms=50)
agent.stop_running_background_agent=stop
try:
    runpy.run_path(str(Path('source/app.py')),run_name='__main__')
except SystemExit as error:
    Path(sys.argv[1]).write_text(json.dumps({'exit':error.code,'stop_targets':calls}))
    raise
raise AssertionError('Entry unexpectedly reached MainWindow/runtime')
'''


@pytest.mark.parametrize("failure", ("owner", "maintenance", "drain"))
def test_actual_entry_rejection_never_stops_old_database_owner(snapshots, monkeypatch, tmp_path, failure):
    current, _, same, _ = snapshots
    page, _, config, _, target, _, warnings, _ = restore(monkeypatch, tmp_path, same, "use")
    page.close()
    assert target.exists() and not warnings
    selected_lock = None
    if failure == "owner":
        owner_path(target).write_text("{}")
    elif failure == "maintenance":
        pending = target.with_name(target.name + ".updates-v53") / "prepared"
        pending.mkdir(parents=True)
        (pending / "state.json").write_text(json.dumps({"status": "applying"}))
    else:
        selected_lock = QLockFile(str(agent_lock_path(target)))
        assert selected_lock.tryLock(0)
    saved, old_bytes, selected_bytes = config.read_bytes(), current.read_bytes(), target.read_bytes()
    output = tmp_path / "entry-result.json"
    try:
        with old_owner(current) as (lock, server):
            result = child(ENTRY, config, output)
            assert result.returncode == (1 if failure == "drain" else 3), result.stdout + result.stderr
            evidence = json.loads(output.read_text())
            assert evidence["stop_targets"] == ([str(target.resolve())] if failure == "drain" else [])
            assert str(current.resolve()) not in evidence["stop_targets"]
            assert agent_server_name(current) != agent_server_name(target)
            intact(lock, server)
            assert config.read_bytes() == saved and current.read_bytes() == old_bytes and target.read_bytes() == selected_bytes
    finally:
        if selected_lock:
            selected_lock.unlock()
