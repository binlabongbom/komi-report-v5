"""Durable interval metadata for the existing isolated authority LAB ONLY.

Reuse its witnessed ledger and immutable work/Web receipts. No app DB, trusted
production provider, issuer, endpoint, wall-clock inference or new meter append.
"""
from dataclasses import asdict
from datetime import datetime, UTC
import hashlib
import json

from services.attribution_status import IntervalWitness
from services.reader_jobs import ReadScope
from services.web_observations import validate_event
from roaming_fencing import Fenced, Unavailable
from roaming_restore_witness import canonical


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            return None
        return stamp.astimezone(UTC).isoformat(timespec='microseconds')
    except (ValueError, OverflowError):
        return None


def _events(authority, scope):
    events = authority.state.get('interval_events', [])
    previous = None
    for sequence, event in enumerate(events, 1):
        payload = {k: v for k, v in event.items() if k != 'id'}
        if (event['sequence'] != sequence or event['previous'] != previous
                or hashlib.sha256(canonical(payload)).hexdigest() != event['id']):
            raise Fenced('interval metadata chain invalid')
        previous = event['id']
    return [e for e in events if e['scope'] == scope]


def _append(authority, member, scope, kind, request_id, data, fingerprint=None):
    events = authority.state.setdefault('interval_events', [])
    if len(events) >= 10000:
        raise Unavailable('lab interval event budget exceeded')
    at = None
    if authority.interval_clock is not None:
        try:
            # Protected fixture code binds time to exact event/request identity.
            # Request JSON never supplies a timestamp or a clock-trusted flag.
            at = _timestamp(authority.interval_clock(scope, kind, member, request_id, data))
        except (OSError, ValueError, TypeError):
            pass
    known = [e['at'] for e in _events(authority, scope) if e['at'] is not None]
    if at is not None and known and at < max(known):
        at = None  # Clock inconsistency cannot manufacture interval bounds.
    event = {'sequence': len(events) + 1, 'previous': events[-1]['id'] if events else None,
             'scope': scope, 'kind': kind, 'member': member, 'request_id': request_id,
             'term': authority.leases.term, 'at': at, 'data': json.loads(canonical(data)), 'fingerprint': fingerprint}
    event['id'] = hashlib.sha256(canonical(event)).hexdigest()
    events.append(event)
    return event


def accepted(authority, member, scope, key, event):
    """Called under the actual fenced publish lock, persisted with that append."""
    if not any(e['kind'] == 'start' for e in _events(authority, scope)):
        return  # Explicitly monitored scopes only; other lab readers unchanged.
    _append(authority, member, scope, 'accepted', event['id'], {'key': key, 'event_id': event['id']})


def _receipt(authority, scope, event_id):
    rows = authority.state['work'].get(scope, {})
    matches = [(key, row) for key, row in rows.items() if row is not None and row[3] == event_id]
    if len(matches) != 1:
        raise Fenced('evidence has no unique durable fenced receipt')
    key, row = matches[0]
    event = next((e for e in authority.state.get('web_events', {}).get(scope, []) if e['id'] == event_id), None)
    if event is None:
        raise Fenced('accepted raw evidence is missing')
    validate_event(event)
    return key, row, event


def _view(authority, scope):
    events = _events(authority, scope)
    failures = [e for e in events if e['kind'] == 'open']
    if not failures:
        return None
    failure = failures[-1]
    episode = failure['id']
    reconnect = next((e for e in reversed(events) if e['kind'] == 'reconnect' and e['data']['episode'] == episode), None)
    review = next((e for e in reversed(events) if e['kind'] == 'review' and e['data']['episode'] == episode), None)
    good = next((e for e in events if e['kind'] == 'accepted' and e['data']['event_id'] == failure['data']['last_good']), None)
    pending = len(failure['data']['suspects'])
    witness = IntervalWitness(ReadScope(**json.loads(scope)), episode, events[-1]['sequence'],
        'reviewed' if review else 'reconnected' if reconnect else 'outage',
        last_verified_at=good['at'] if good else None, first_failure_at=failure['at'],
        reconnected_at=reconnect['at'] if reconnect else None,
        reviewed_at=review['at'] if review else None,
        covered_through_at=review['data']['covered_through_at'] if review else None,
        pending=0 if review else pending, coverage_complete=bool(review))
    return asdict(witness)


def handle(authority, member, request):
    """Serialized by authority.request; channels already bind the caller member."""
    scope, operation = request['scope'], request['op']
    if (member, scope) not in authority.leases.authorized or scope not in authority.web_targets:
        raise PermissionError('interval scope/member not enrolled in the lab')
    events = _events(authority, scope)
    revision = events[-1]['sequence'] if events else 0
    if operation == 'interval_status':
        if set(request) != {'op', 'scope'}:
            raise ValueError('invalid interval status request')
        return {'lineage': authority.state['lineage'], 'term': authority.leases.term,
                'revision': revision, 'witness': _view(authority, scope)}
    base = {'op', 'scope', 'request_id', 'expected_revision', 'term'}
    fields = {'interval_start': set(), 'interval_open': {'last_good', 'suspects'},
              'interval_reconnect': {'episode'}, 'interval_review': {'episode', 'end_event', 'evidence'}}
    if operation not in fields or set(request) != base | fields[operation]:
        raise ValueError('invalid interval operation')
    request_id = request['request_id']
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 256:
        raise ValueError('invalid interval observation identity')
    fingerprint = hashlib.sha256(canonical(request)).hexdigest()
    duplicate = next((e for e in events if e['member'] == member and e['request_id'] == request_id), None)
    if duplicate:
        if duplicate['fingerprint'] != fingerprint:
            raise Fenced('interval observation identity conflicts')
        return {'id': duplicate['id'], 'revision': duplicate['sequence']}
    if (type(request['expected_revision']) is not int or request['expected_revision'] != revision
            or type(request['term']) is not int or request['term'] != authority.leases.term):
        raise Fenced('stale interval revision or authority term')
    kind = operation.removeprefix('interval_')
    data = {k: v for k, v in request.items() if k not in base}
    current = _view(authority, scope)
    if kind == 'start':
        if events:
            raise Fenced('interval monitor already started')
    elif kind == 'open':
        if not events or current and current['phase'] != 'reviewed':
            raise Fenced('an unresolved interval already exists or monitor is absent')
        _receipt(authority, scope, data['last_good'])
        history = [e['id'] for e in authority.state['web_events'][scope]]
        good_index = history.index(data['last_good'])
        prior_review = next((e for e in reversed(events) if e['kind'] == 'review'), None)
        if prior_review and good_index < history.index(prior_review['data']['end_event']):
            raise Fenced('failure evidence predates the reviewed frontier')
        suspects = data['suspects']
        if not isinstance(suspects, dict) or not 1 <= len(suspects) <= 128:
            raise ValueError('bounded unresolved work is required')
        for key, event_id in suspects.items():
            if (key not in authority.state['work'].get(scope, {}) or not isinstance(event_id, str)
                    or len(event_id) != 64 or any(c not in '0123456789abcdef' for c in event_id)):
                raise ValueError('unknown scheduled work or invalid evidence hash')
            row = authority.state['work'][scope][key]
            if row is not None and row[3] != event_id:
                raise Fenced('pending evidence conflicts with durable receipt')
            if event_id in history and history.index(event_id) <= good_index:
                raise Fenced('failure evidence is already within the verified frontier')
    else:
        if current is None or current['episode'] != data['episode'] or current['phase'] == 'reviewed':
            raise Fenced('stale or closed interval')
        if kind == 'reconnect':
            if any(e['kind'] == 'reconnect' and e['data']['episode'] == data['episode'] for e in events):
                raise Fenced('reconnection already recorded')
        else:
            _review(authority, member, scope, data, current)
            # Keep only joins to the existing immutable ledger, not a second
            # raw counter archive. The request fingerprint binds the proof.
            data = {'episode': data['episode'], 'end_event': data['end_event'],
                    'evidence_ids': sorted(item['event']['id'] for item in data['evidence']),
                    'covered_through_at': data['covered_through_at']}
    event = _append(authority, member, scope, kind, request_id, data, fingerprint)
    if kind == 'review' and event['at'] is None:
        authority.state['interval_events'].pop()
        raise Unavailable('review time is not corroborated')
    authority.persist()
    return {'id': event['id'], 'revision': event['sequence']}


def _review(authority, member, scope, data, current):
    events = _events(authority, scope)
    failure = next(e for e in events if e['id'] == current['episode'])
    reconnects = [e for e in events if e['kind'] == 'reconnect' and e['data']['episode'] == current['episode']]
    if not reconnects or not all((current['last_verified_at'], current['first_failure_at'], current['reconnected_at'])):
        raise Unavailable('interval time bounds are unproven')
    _, receipt, end = _receipt(authority, scope, data['end_event'])
    if receipt[2] == member:
        raise PermissionError('a different enrolled observer must corroborate the closing writer')
    ending = next((e for e in events if e['kind'] == 'accepted' and e['data']['event_id'] == end['id']), None)
    if ending is None or ending['at'] is None or ending['at'] < current['reconnected_at']:
        raise Unavailable('closing sample time does not establish recovered coverage')
    if _timestamp(end['payload']['observed_at']) != ending['at']:
        raise Unavailable('closing sample freshness is not independently corroborated')
    accepted_events = authority.state['web_events'][scope]
    good_index = next(i for i, e in enumerate(accepted_events) if e['id'] == failure['data']['last_good'])
    if end['id'] != accepted_events[-1]['id']:
        raise Fenced('closing evidence is stale')
    required = {e['id'] for e in accepted_events[good_index:]}
    for key, expected in failure['data']['suspects'].items():
        row = authority.state['work'][scope][key]
        if row is None or row[3] != expected:
            raise Fenced('unresolved scheduled evidence cannot be closed')
        required.add(expected)
    if any(row is None for row in authority.state['work'][scope].values()):
        raise Fenced('the declared work frontier remains incomplete')
    evidence = data['evidence']
    if not isinstance(evidence, list) or len(evidence) > 128 or len(evidence) != len(required):
        raise Fenced('exact independently observed evidence is required')
    seen = set()
    for item in evidence:
        if not isinstance(item, dict) or set(item) != {'event', 'receipt'}:
            raise ValueError('invalid observer evidence')
        event = item['event']
        validate_event(event)
        _, durable, original = _receipt(authority, scope, event['id'])
        if event != original or item['receipt'] != list(durable) or event['id'] in seen:
            raise Fenced('observer evidence differs, duplicates or lacks the fenced receipt')
        seen.add(event['id'])
    if seen != required:
        raise Fenced('observer evidence does not cover the declared range')
    # This deliberately bounded lab contract cannot certify a reset, changed
    # identity set or missing counter. Do not infer attribution from a total.
    prior = None
    prior_time = None
    for event in accepted_events[good_index:]:
        observed = _timestamp(event['payload']['observed_at'])
        if observed is None or prior_time is not None and observed <= prior_time:
            raise Unavailable('out-of-order sample evidence leaves attribution incomplete')
        prior_time = observed
        counters = {}
        for counter in event['payload']['reading']['counters']:
            identity = tuple(counter[k] for k in ('canonical_field', 'source_path', 'subject_type', 'subject_id'))
            if identity in counters or type(counter['count']) is not int:
                raise Unavailable('ambiguous or missing counters leave attribution incomplete')
            counters[identity] = counter['count']
        if prior is not None and (prior.keys() != counters.keys()
                or any(counters[k] < prior[k] for k in prior)):
            raise Unavailable('reset or changed counters leave attribution incomplete')
        prior = counters
    data['covered_through_at'] = ending['at']


class LabIntervalStatusAdapter:
    """Test double for the read-only UI provider; no production registration."""
    def __init__(self, *, request, scope, lineage):
        self.request, self.scope, self.lineage = request, scope, lineage
        self._revision = 0

    def __call__(self, conn):
        if conn.execute('PRAGMA query_only').fetchone()[0] != 1:
            raise PermissionError('status needs the normal read-only path')
        try:
            response = self.request({'op': 'interval_status', 'scope': self.scope.document()})
            if response['lineage'] != self.lineage or response['witness'] is None:
                return ()
            data = dict(response['witness'])
            data['scope'] = ReadScope(**data['scope'])
            if data['scope'].document() != self.scope.document() or data['revision'] != response['revision']:
                return ()
            if type(response['revision']) is not int or response['revision'] < self._revision:
                return ()
            self._revision = response['revision']
            return (IntervalWitness(**data),)
        except (OSError, Fenced, ValueError, TypeError, KeyError):
            return ()
