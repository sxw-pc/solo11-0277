"""Native offline service-outage diagnosis with persisted evidence and sandbox repairs."""
import json
from pathlib import Path

from . import endpoint, identity, resolver
from .store import tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
MEMBERS = (('member-a', 'pod-a'), ('member-b', 'pod-b'))
RENEWALS = {'short': 14, 'long': 20}
EXPECTED = {'calendar': ('no_healthy_endpoints', 'answer_denied'),
            'workshop': ('no_healthy_endpoints', 'answer_issued')}


class Hold(Exception):
    pass


def prepare(db, expires=12):
    for name, module in (('identity', identity), ('endpoint', endpoint)):
        for event in json.loads((FIXTURES / f'{name}-normal.json').read_text(encoding='utf-8')):
            if event['op'] == 'owner':
                event['expires'] = expires
            assert not module.run(db, event)['decision'].endswith('denied')
    for member, pod in MEMBERS:
        assert endpoint.run(db, {'event_id': f'isolate-{member}', 'op': 'health', 'id': f'bad-{member}',
                                 'member': member, 'pod_uid': pod, 'at': 8,
                                 'healthy': False})['decision'] == 'member_isolated'
    db.execute('CREATE TABLE diagnosis (tick INTEGER PRIMARY KEY, operation TEXT, symptom TEXT)')


def read(db):
    return [list(row) for row in db.execute('SELECT * FROM diagnosis ORDER BY tick')]


def probe(db, tick):
    return resolver.run(db, {'event_id': f'probe-{tick}', 'op': 'answer', 'id': f'answer-{tick}',
                             'service': 'checkout', 'at': tick, 'expires': tick + 1})['decision']


def correct(db, tick, operation):
    if operation in RENEWALS:
        assert identity.run(db, {'event_id': 'test-tenant-renewal', 'op': 'owner', 'id': 'test-tenant-owner',
                                 'name': 'checkout', 'tenant': 'tenant-a', 'owner': 'team-a', 'generation': 2,
                                 'at': tick, 'expires': RENEWALS[operation]})['decision'] == 'owner_accepted'
    if operation == 'members':
        for member, pod in MEMBERS:
            assert endpoint.run(db, {'event_id': f'good-{member}', 'op': 'health', 'id': f'good-{member}',
                                     'member': member, 'pod_uid': pod, 'at': tick,
                                     'healthy': True})['decision'] == 'member_healthy'
            assert endpoint.run(db, {'event_id': f'pub-{member}', 'op': 'publish',
                                     'member': member})['decision'] == 'member_published'


def apply(db, contract, order):
    trials = []
    try:
        with tx(db):
            ticks = (11, 13) if contract == 'calendar' else (13, 14)
            if contract == 'calendar' and order != ('observe', 'observe'):
                raise Hold('calendar-read-only')
            if contract == 'workshop' and (len(order) != 2 or 'members' not in order
                                            or not set(order) & RENEWALS.keys()):
                raise Hold('repair-scope')
            for tick, operation in zip(ticks, order):
                correct(db, tick, operation)
                symptom = probe(db, tick)
                trials.append([tick, operation, symptom])
                db.execute('INSERT INTO diagnosis VALUES (?,?,?)', trials[-1])
            if tuple(row[2] for row in trials) != EXPECTED[contract]:
                raise Hold('wrong-cause-witness')
    except Hold as exc:
        return {'status': str(exc), 'trials': trials}
    return {'status': 'issued', 'trials': trials}


def current(db):
    renewal = min(RENEWALS, key=RENEWALS.get)
    return apply(db, 'workshop', (renewal, 'members'))
