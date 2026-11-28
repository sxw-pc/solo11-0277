"""Synthetic service receiver test with manual work orders."""
from pathlib import Path
import json

from . import endpoint, identity, resolver
from .store import one, tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
MACHINES = {
    'member-a': {('idle', 'x'): 'ready-12', ('idle', 'y'): 'armed', ('armed', 'z'): 'ready-7'},
    'member-b': {('idle', 'z'): 'ready-14', ('idle', 'y'): 'warm', ('warm', 'z'): 'ready-9'},
}
CAPACITIES = {'ready-12': 12, 'ready-14': 14, 'ready-7': 7, 'ready-9': 9}


class Hold(Exception):
    pass


def publish_fixture(db):
    for name, module in (('identity', identity), ('endpoint', endpoint)):
        for event in json.loads((FIXTURES / f'{name}-normal.json').read_text(encoding='utf-8')):
            assert not module.run(db, event)['decision'].endswith('denied')
    db.execute('CREATE TABLE warm_dispatch (member TEXT PRIMARY KEY, tape TEXT, state TEXT, capacity INTEGER)')


def discover(db, prefix, tick):
    answer_id = f'{prefix}-answer'
    result = resolver.run(db, {'event_id': answer_id, 'op': 'answer', 'id': answer_id,
                               'service': 'checkout', 'at': tick, 'expires': tick + 10})
    if result['decision'] != 'answer_issued':
        raise Hold('discovery-denied')
    answer = one(db, 'SELECT members FROM answer_sets WHERE id=?', (answer_id,))
    return [member['id'] for member in json.loads(answer['members'])]


def drive(member, tape):
    state = 'idle'
    for pulse in tape:
        state = MACHINES[member].get((state, pulse))
        if state is None:
            return 'receiver-reject', None
    return state, CAPACITIES.get(state)


def read(db):
    return [list(row) for row in db.execute('SELECT * FROM warm_dispatch ORDER BY member')]


def apply(db, prefix, tick, tapes, shared):
    trial = []
    try:
        with tx(db):
            members = discover(db, prefix, tick)
            if set(tapes) != set(members) or shared and len(set(tapes.values())) != 1:
                raise Hold('dispatch-scope')
            for member in members:
                state, capacity = drive(member, tapes[member])
                trial.append([member, tapes[member], state, capacity])
                if capacity is None:
                    raise Hold('not-ready')
                db.execute('INSERT INTO warm_dispatch VALUES(?,?,?,?)', trial[-1])
    except Hold as exc:
        return {'status': str(exc), 'trial': trial}
    return {'status': 'issued', 'trial': trial}


def current(db, prefix, tick, shared):
    members = discover(db, prefix, tick)
    tapes = {member: next(p for p in 'xyz' if drive(member, p)[1] is not None) for member in members}
    if shared:
        tapes = {member: tapes[members[0]] for member in members}
    return apply(db, prefix, tick, tapes, shared)
