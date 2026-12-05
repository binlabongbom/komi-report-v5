"""Real fenced ledger -> restart-safe operator status, isolated LAB ONLY."""
from contextlib import contextmanager, closing
from dataclasses import replace
import hashlib
import json
from multiprocessing import get_context
import sqlite3

import pytest

import database
from i18n import set_language
from services import attribution_status as status
from services.network_activity import load_network_activity
from services.web_observations import WebObservationStore
from test_roaming_collector_adapter_lab import configured as configured, adapter, run_read
from test_roaming_mtls_lab import sample, check_report_and_workbook


# Independent fixture clock, not reading timestamps or a user-provided time flag.
CLOCK = {'start': '2026-09-18T23:54:00+07:00', 'first': '2026-09-18T23:55:00+07:00',
         'second': '2026-09-19T00:05:00+07:00', 'open': '2026-09-19T00:05:01+07:00',
         'reconnect': '2026-09-19T00:06:00+07:00', 'checkpoint': '2026-09-19T00:07:00+07:00',
         'review': '2026-09-19T00:08:00+07:00'}


def clock(scope, kind, member, request_id, data):
    return CLOCK.get(data.get('key') if kind == 'accepted' else request_id)


class Lab:
    def __init__(self, configured, tmp_path):
        self.directory, self.scope, self.target = configured
        self.tmp_path = tmp_path
        self.path = database.get_db_path()
        self.observer = tmp_path / 'observer.sqlite3'
        with closing(sqlite3.connect(self.path)) as src, closing(sqlite3.connect(self.observer)) as dst:
            src.backup(dst)
        self.authorized = [(m, self.scope.document()) for m in ('A', 'B')]

    @contextmanager
    def open(self, *, time_source=clock):
        from roaming_authority import open_authority
        with open_authority(self.directory, self.authorized, web_targets={self.scope.document(): self.target},
                            interval_clock=time_source) as authority:
            yield authority

    def command(self, authority, kind, member='A', **data):
        view = authority.request(member, {'op': 'interval_status', 'scope': self.scope.document()})
        return {'op': 'interval_' + kind, 'scope': self.scope.document(), 'request_id': kind,
                'expected_revision': view['revision'], 'term': view['term'], **data}

    def mutate(self, authority, kind, member='A', **data):
        return authority.request(member, self.command(authority, kind, member, **data))

    def runtime(self, authority, member, *, lose_ack=False, observer=False):
        from roaming_fencing import Unavailable
        def request(value):
            result = authority.request(member, value)
            if lose_ack and value['op'] == 'publish':
                raise Unavailable('Synthetic acknowledgement loss')
            return result
        return adapter(member, self.scope, self.target, request, self.observer if observer else self.path,
                       self.tmp_path / ('pending-' + member), ttl=30)

    def publish(self, authority, key, member='B', *, lose_ack=False, reading=None):
        authority.request(None, {'op': 'schedule', 'scope': self.scope.document(), 'id': key})
        return run_read(self.runtime(authority, member, lose_ack=lose_ack), key,
                        read=lambda: reading or sample(key))

    def accepted(self, authority):
        return authority.request(None, {'op': 'inspect'})['web_events'][self.scope.document()]

    def proof(self, authority):
        # The independent observer first rebuilds its real local projection.
        self.runtime(authority, 'A', observer=True).sync_accepted()
        page = WebObservationStore(self.observer).page()['events']
        work = authority.request(None, {'op': 'inspect'})['work'][self.scope.document()]
        by_id = {row[3]: row for row in work.values() if row is not None}
        return [{'event': e, 'receipt': by_id[e['id']]} for e in page if e['id'] in by_id]

    def row(self, authority, monkeypatch):
        from roaming_interval_witness import LabIntervalStatusAdapter
        lineage = authority.request(None, {'op': 'inspect'})['lineage']
        provider = LabIntervalStatusAdapter(request=lambda r: authority.request('A', r),
                                           scope=self.scope, lineage=lineage)
        monkeypatch.setattr(status, 'verified_interval_witnesses', provider)
        return load_network_activity(self.path, [])['attribution'][0]


@pytest.fixture
def pending(configured, tmp_path):
    from roaming_fencing import Unavailable
    lab = Lab(configured, tmp_path)
    with lab.open() as a:
        lab.mutate(a, 'start')
        lab.publish(a, 'first', 'A')
    with lab.open() as a:
        with pytest.raises(Unavailable):
            lab.publish(a, 'second', lose_ack=True)
        events = lab.accepted(a)
        lab.episode = lab.mutate(a, 'open', last_good=events[0]['id'], suspects={'second': events[1]['id']})['id']
    return lab


def _read_restarted(directory, scope, target, connection):
    # A fresh spawned authority process reads the same independently witnessed
    # ledger; no inherited Python witness object or local timestamp cache.
    from roaming_authority import open_authority
    with open_authority(directory, [('A', scope.document()), ('B', scope.document())],
                        web_targets={scope.document(): target}) as a:
        connection.send(a.request('A', {'op': 'interval_status', 'scope': scope.document()}))
    connection.close()


def restarted(lab):
    ctx = get_context('spawn')
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_read_restarted, args=(lab.directory, lab.scope, lab.target, child))
    proc.start()
    child.close()
    try:
        assert parent.poll(20), 'Synthetic authority restart timed out'
        value = parent.recv()
        proc.join(10)
        assert proc.exitcode == 0
        return value['witness']
    finally:
        if proc.is_alive():
            proc.terminate()
            proc.join(5)
        parent.close()


@pytest.mark.parametrize('language', ['th', 'en'])
def test_restart_reconnect_independent_review_native_status_and_no_second_delta(pending, monkeypatch, language):
    from ui.network_activity import NetworkActivityPanel
    from test_network_activity import Runtime
    from test_peer_history_runtime import until
    lab = pending
    set_language(language)
    before = restarted(lab)
    assert before['phase'] == 'outage' and before['pending'] == 1 and before['reviewed_at'] is None
    with lab.open() as a:
        assert lab.row(a, monkeypatch)['state'] == 'outage'
        panel = NetworkActivityPanel()
        panel.bind_runtime(Runtime([]))
        panel.show()
        try:
            until(lambda: '19/09/2026 00:05:01 UTC+07:00' in panel.attribution_status.text())
            lab.mutate(a, 'reconnect', episode=lab.episode)
            assert lab.row(a, monkeypatch)['state'] == 'reconnected'
            panel.refresh_button.click()
            until(lambda: '19/09/2026 00:06:00 UTC+07:00' in panel.attribution_status.text())
            assert ('ยังไม่ยืนยันยอดช่วงที่ขาด' if language == 'th' else 'not yet verified') in panel.attribution_status.text()
            # A newly fenced post-reconnection checkpoint has identical counters.
            checkpoint = replace(sample('second'), collected_at=CLOCK['checkpoint'])
            lab.publish(a, 'checkpoint', reading=checkpoint)
            events = lab.accepted(a)
            request = lab.command(a, 'review', episode=lab.episode, end_event=events[-1]['id'], evidence=lab.proof(a))
            check_report_and_workbook(lab.path)
            check_report_and_workbook(lab.observer)
            original = hashlib.sha256(lab.path.read_bytes()).hexdigest()
            reviewed = a.request('A', request)
            assert a.request('A', request) == reviewed  # Lost status ACK is idempotent.
            assert hashlib.sha256(lab.path.read_bytes()).hexdigest() == original
            panel.refresh_button.click()
            until(lambda: ('ตรวจหลักฐานและยอดช่วงที่ขาดครบแล้ว' if language == 'th' else 'reviewed and caught up') in panel.attribution_status.text())
            assert '19/09/2026 00:08:00 UTC+07:00' in panel.attribution_status.text()
            assert lab.runtime(a, 'A', observer=True).sync_accepted() == 3
            check_report_and_workbook(lab.observer)
            assert len(lab.accepted(a)) == 3  # Review wrote metadata, never another meter.
        finally:
            panel.close()
            panel._pool.shutdown(wait=True)
    closed = restarted(lab)
    assert closed['phase'] == 'reviewed' and closed['pending'] == 0 and closed['coverage_complete']
    assert closed['first_failure_at'] == before['first_failure_at']
    assert closed['covered_through_at'].startswith('2026-09-18T17:07:00')
    with lab.open() as a:
        before = a.request(None, {'op': 'inspect'})
        assert a.request('A', request) == reviewed  # Retry after process/term restart.
        assert a.request(None, {'op': 'inspect'}) == before
        from roaming_fencing import Fenced
        stale = lab.command(a, 'open', last_good=events[0]['id'], suspects={'second': events[1]['id']})
        stale['request_id'] = 'replayed-older-failure'
        with pytest.raises(Fenced, match='predates'):
            a.request('A', stale)


def test_unknown_clock_remains_unknown_and_pending_after_restart(configured, tmp_path, monkeypatch):
    from roaming_fencing import Fenced, Unavailable
    lab = Lab(configured, tmp_path)
    with lab.open(time_source=None) as a:
        lab.mutate(a, 'start')
        lab.publish(a, 'first', 'A')
    with lab.open(time_source=None) as a:
        lab.publish(a, 'second')
        events = lab.accepted(a)
        lab.episode = lab.mutate(a, 'open', last_good=events[0]['id'], suspects={'second': events[1]['id']})['id']
        lab.mutate(a, 'reconnect', episode=lab.episode)
        assert lab.row(a, monkeypatch)['first_failure_at'] is None
        with pytest.raises(Fenced, match='already recorded'):
            req = lab.command(a, 'reconnect', episode=lab.episode)
            req['request_id'] = 'another-reconnect'
            a.request('A', req)
        with pytest.raises(Unavailable, match='time bounds'):
            lab.mutate(a, 'review', episode=lab.episode, end_event=events[-1]['id'], evidence=lab.proof(a))
    value = restarted(lab)
    assert value['pending'] == 1 and value['phase'] == 'reconnected' and not value['coverage_complete']
    assert all(value[k] is None for k in status.TIMES)


@pytest.mark.parametrize('damage', ['revision', 'term', 'request_conflict', 'episode', 'caller_time', 'member'])
def test_stale_or_unbound_observations_cannot_advance_durable_state(pending, damage):
    from roaming_fencing import Fenced
    lab = pending
    with lab.open() as a:
        req = lab.command(a, 'reconnect', episode=lab.episode)
        member = 'A'
        if damage == 'revision':
            req['expected_revision'] -= 1
        elif damage == 'term':
            req['term'] -= 1
        elif damage == 'request_conflict':
            req['request_id'] = 'open'
        elif damage == 'episode':
            req['episode'] = '0' * 64
        elif damage == 'caller_time':
            req['at'] = CLOCK['reconnect']
        else:
            member = 'unregistered-fixture'
        before = a.request(None, {'op': 'inspect'})
        with pytest.raises((Fenced, ValueError, PermissionError)):
            a.request(member, req)
        assert a.request(None, {'op': 'inspect'}) == before


@pytest.mark.parametrize('damage', ['same_writer', 'receipt', 'duplicate', 'missing', 'stale_end', 'pending_work', 'unknown_review_time', 'backward_clock'])
def test_review_requires_independent_exact_complete_current_evidence(pending, damage):
    from roaming_fencing import Fenced, Unavailable
    lab = pending
    with lab.open() as a:
        lab.mutate(a, 'reconnect', episode=lab.episode)
        lab.publish(a, 'checkpoint', reading=replace(sample('second'), collected_at=CLOCK['checkpoint']))
        events = lab.accepted(a)
        proof = lab.proof(a)
        req = lab.command(a, 'review', episode=lab.episode, end_event=events[-1]['id'], evidence=proof)
        member = 'A'
        if damage == 'same_writer':
            member = 'B'
        elif damage == 'receipt':
            proof[-1]['receipt'][0] += 1
        elif damage == 'duplicate':
            proof[-1] = proof[0]
        elif damage == 'missing':
            proof.pop()
        elif damage == 'stale_end':
            req['end_event'] = events[-2]['id']
        elif damage == 'pending_work':
            a.request(None, {'op': 'schedule', 'scope': lab.scope.document(), 'id': 'uncollected'})
        elif damage == 'unknown_review_time':
            a.interval_clock = None
        else:
            a.interval_clock = lambda *args: CLOCK['first']
        before = a.request(None, {'op': 'inspect'})
        with pytest.raises((Fenced, Unavailable, PermissionError)):
            a.request(member, req)
        assert a.request(None, {'op': 'inspect'}) == before


@pytest.mark.parametrize('damage', ['reset', 'missing_counter', 'old_sample'])
def test_reset_or_incomplete_counters_cannot_close_attribution(pending, damage):
    from roaming_fencing import Unavailable
    lab = pending
    with lab.open() as a:
        lab.mutate(a, 'reconnect', episode=lab.episode)
        reading = replace(sample('first' if damage == 'reset' else 'second'), collected_at=CLOCK['checkpoint'])
        if damage == 'missing_counter':
            reading = replace(reading, counters=reading.counters[:-1])
        if damage == 'old_sample':
            reading = replace(reading, collected_at=sample('second').collected_at)
        lab.publish(a, 'checkpoint', reading=reading)
        with pytest.raises(Unavailable, match='reset or changed|freshness'):
            lab.mutate(a, 'review', episode=lab.episode, end_event=lab.accepted(a)[-1]['id'], evidence=lab.proof(a))
        assert a.request('A', {'op': 'interval_status', 'scope': lab.scope.document()})['witness']['pending'] == 1


def test_unavailable_authority_never_serves_cached_good_status(pending, monkeypatch):
    lab = pending
    with lab.open() as a:
        assert lab.row(a, monkeypatch)['state'] == 'outage'
    # The same provider now sees an unavailable service rather than old bounds.
    assert load_network_activity(lab.path, [])['attribution'] == [status.unavailable()]


def test_metadata_and_receipts_share_restore_witness_and_fail_closed(pending, monkeypatch):
    from roaming_fencing import Fenced
    lab = pending
    old = (lab.directory / 'ledger.json').read_bytes()
    with lab.open() as a:
        lab.mutate(a, 'reconnect', episode=lab.episode)
    (lab.directory / 'ledger.json').write_bytes(old)
    with pytest.raises(Fenced):
        with lab.open():
            pytest.fail('Restoring earlier authentic bytes lost the outage revision')


def test_disconnected_uncommitted_read_stays_pending_after_restart(configured, tmp_path, monkeypatch):
    from roaming_fencing import Fenced, Unavailable
    from roaming_projection import web_event
    lab = Lab(configured, tmp_path)
    with lab.open() as a:
        lab.mutate(a, 'start')
        lab.publish(a, 'first', 'A')
    with lab.open() as a:
        a.request(None, {'op': 'schedule', 'scope': lab.scope.document(), 'id': 'second'})
        def disconnected(req):
            if req['op'] == 'publish':
                raise Unavailable('Synthetic worker partition before commit')
            return a.request('B', req)
        worker = adapter('B', lab.scope, lab.target, disconnected, lab.path, tmp_path / 'disconnected')
        with pytest.raises(Unavailable):
            run_read(worker, 'second')
        candidate = web_event(lab.scope.document(), lab.target, 'B', 'second',
                              json.loads(json.dumps(sample('second').to_dict())))
        lab.episode = lab.mutate(a, 'open', last_good=lab.accepted(a)[0]['id'],
                                suspects={'second': candidate['id']})['id']
    assert restarted(lab)['pending'] == 1
    with lab.open() as a:
        lab.mutate(a, 'reconnect', episode=lab.episode)
        lab.publish(a, 'checkpoint', reading=replace(sample('second'), collected_at=CLOCK['checkpoint']))
        # Empty local delivery queue / later cumulative total cannot reconstruct
        # the unsaved raw sample or transform a candidate into an accepted read.
        for path in (tmp_path / 'disconnected').glob('*.json'):
            path.unlink()
        with pytest.raises(Fenced, match='unresolved scheduled'):
            lab.mutate(a, 'review', episode=lab.episode, end_event=lab.accepted(a)[-1]['id'], evidence=lab.proof(a))
        assert lab.row(a, monkeypatch)['state'] == 'reconnected'
    assert restarted(lab)['pending'] == 1


def test_replayed_status_or_foreign_lineage_is_unknown(pending):
    from roaming_interval_witness import LabIntervalStatusAdapter
    lab = pending
    with lab.open() as a:
        get = lambda: a.request('A', {'op': 'interval_status', 'scope': lab.scope.document()})
        before = get()
        lab.mutate(a, 'reconnect', episode=lab.episode)
        after = get()
    replies = [after, before, {**after, 'lineage': 'foreign-fixture-lineage'}]
    provider = LabIntervalStatusAdapter(request=lambda _: replies.pop(0), scope=lab.scope, lineage=after['lineage'])
    with closing(sqlite3.connect(lab.path)) as conn:
        conn.execute('PRAGMA query_only=ON')
        assert provider(conn)[0].phase == 'reconnected'
        assert provider(conn) == provider(conn) == ()


def test_metadata_failure_cannot_leak_an_unpersisted_receipt(configured, tmp_path, monkeypatch):
    import roaming_interval_witness as module
    from roaming_fencing import Unavailable
    lab = Lab(configured, tmp_path)
    with lab.open() as a:
        lab.mutate(a, 'start')
        def fail(*args):
            raise OSError('Synthetic metadata persistence failure')
        monkeypatch.setattr(module, 'accepted', fail)
        with pytest.raises(OSError):
            lab.publish(a, 'first', 'A')
        with pytest.raises(Unavailable):
            a.request('A', {'op': 'interval_status', 'scope': lab.scope.document()})
        assert len(WebObservationStore(lab.path).page()['events']) == 1
    with lab.open() as a:
        state = a.request(None, {'op': 'inspect'})
        assert state['work'][lab.scope.document()]['first'] is None
        assert not state.get('web_events')
        assert [e['kind'] for e in state['interval_events']] == ['start']
