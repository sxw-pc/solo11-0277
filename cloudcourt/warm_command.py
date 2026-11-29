"""Synthetic service receiver test with manual work orders.

The bench only ever addresses receivers that the native service discovery
returns for the current round. A tape is a complete command strip: every
pulse is offered to every discovered receiver, a single receiver rejecting a
pulse makes the whole strip unsignable, and a rejected pulse is never treated
as an empty move. The automatic planner searches the shortest legal shared
strip (bounded by the granted pulse budget) and breaks equal-length ties by
operation word.
"""
from pathlib import Path
import json

from . import endpoint, identity, resolver
from .store import one, tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
MAX_RECEIVERS = 4
MAX_STATES = 8
MAX_PULSES = 6
PANEL = ('x', 'y', 'z')
MACHINES = {
    'member-a': {('idle', 'x'): 'ready-12', ('idle', 'y'): 'armed', ('armed', 'z'): 'ready-7'},
    'member-b': {('idle', 'z'): 'ready-14', ('idle', 'y'): 'warm', ('warm', 'z'): 'ready-9'},
    # member-c is only published in the blocked witness case: its bounded
    # table never reaches a release state, so no shared strip can be signed.
    'member-c': {('idle', 'x'): 'armed', ('armed', 'y'): 'armed', ('armed', 'z'): 'armed'},
}
CAPACITIES = {'ready-12': 12, 'ready-14': 14, 'ready-7': 7, 'ready-9': 9}


class Hold(Exception):
    pass


def publish_fixture(db):
    for name, module in (('identity', identity), ('endpoint', endpoint)):
        for event in json.loads((FIXTURES / f'{name}-normal.json').read_text(encoding='utf-8')):
            assert not module.run(db, event)['decision'].endswith('denied')
    db.execute('CREATE TABLE warm_dispatch (work_order TEXT, member TEXT, tape TEXT, '
               'state TEXT, capacity INTEGER, PRIMARY KEY(work_order, member))')


def discover(db, prefix, tick):
    # A fresh answer id per tick lets a reopened work order re-observe the
    # native discovery result instead of replaying a stale answer set.
    answer_id = f'{prefix}-answer-{tick}'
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


def validate(members):
    if len(members) > MAX_RECEIVERS:
        raise Hold('scope-too-large')
    for member in members:
        table = MACHINES.get(member)
        if table is None:
            raise Hold('receiver-unknown')
        if len({state for state, _ in table} | {'idle'}) > MAX_STATES:
            raise Hold('machine-too-large')


def shortest(member, limit=MAX_PULSES):
    """Shortest strip that releases this one receiver; None is unsignable."""
    if drive(member, '')[1] is not None:
        return ''
    frontier = ['']
    for _ in range(limit):
        nxt = []
        for tape in frontier:
            for pulse in PANEL:
                candidate = tape + pulse
                state, capacity = drive(member, candidate)
                if state == 'receiver-reject':
                    continue
                if capacity is not None:
                    return candidate
                nxt.append(candidate)
        frontier = nxt
    return None


def plan(members, limit=MAX_PULSES):
    """Shortest complete strip releasing every member together.

    BFS walks the tuple of per-receiver live states. Every expansion offers
    the same pulse to every receiver: any receiver without a transition for
    that pulse rejects it and the branch dies rather than skipping the
    receiver. Equal-length candidates are generated in operation-word order,
    so the first releasing strip wins the tie deterministically.
    """
    if not members:
        return None
    start = tuple('idle' for _ in members)
    if all(CAPACITIES.get(state) is not None for state in start):
        return ''
    seen = {start}
    frontier = [('', start)]
    for _ in range(limit):
        nxt = []
        for tape, states in frontier:
            for pulse in PANEL:
                stepped = []
                for member, state in zip(members, states):
                    new_state = MACHINES[member].get((state, pulse))
                    if new_state is None:
                        break
                    stepped.append(new_state)
                else:
                    stepped = tuple(stepped)
                    if stepped in seen:
                        continue
                    seen.add(stepped)
                    candidate = tape + pulse
                    if all(CAPACITIES.get(state) is not None for state in stepped):
                        return candidate
                    nxt.append((candidate, stepped))
        frontier = nxt
    return None


def read(db, work_order=None):
    query = 'SELECT member, tape, state, capacity FROM warm_dispatch'
    args = ()
    if work_order is not None:
        query += ' WHERE work_order=?'
        args = (work_order,)
    return [list(row) for row in db.execute(query + ' ORDER BY member', args)]


def _existing(db, work_order):
    return {row['member']: row for row in db.execute(
        'SELECT member FROM warm_dispatch WHERE work_order=?', (work_order,))}


def apply(db, prefix, tick, tapes, shared, work_order=None, limit=MAX_PULSES):
    work_order = prefix if work_order is None else work_order
    trial = []
    try:
        with tx(db):
            members = discover(db, prefix, tick)
            validate(members)
            if set(tapes) != set(members) or shared and len(set(tapes.values())) != 1:
                raise Hold('dispatch-scope')
            if any(len(tape) > limit for tape in tapes.values()):
                raise Hold('tape-too-long')
            existing = _existing(db, work_order)
            if existing and set(existing) != set(members):
                raise Hold('dispatch-scope')
            for member in members:
                state, capacity = drive(member, tapes[member])
                trial.append([member, tapes[member], state, capacity])
                if capacity is None:
                    raise Hold('not-ready')
                db.execute('INSERT INTO warm_dispatch VALUES(?,?,?,?,?) '
                           'ON CONFLICT(work_order, member) DO UPDATE SET '
                           'tape=excluded.tape, state=excluded.state, capacity=excluded.capacity',
                           (work_order, member, tapes[member], state, capacity))
    except Hold as exc:
        return {'status': str(exc), 'trial': trial}
    return {'status': 'issued', 'trial': trial}


def current(db, prefix, tick, shared, work_order=None, limit=MAX_PULSES):
    """Conventional entry: per-receiver shortest strip, shared mode forces
    the first discovered receiver's choice onto every receiver."""
    members = discover(db, prefix, tick)
    tapes = {member: shortest(member, limit) or PANEL[0] for member in members}
    if shared:
        first = members[0]
        tapes = {member: tapes[first] for member in members}
    return apply(db, prefix, tick, tapes, shared, work_order, limit)


def dispatch(db, prefix, tick, work_order=None, limit=MAX_PULSES):
    """Automatic tape-writing entry.

    Members come from native discovery only. A joint shortest strip is
    planned over their actual live-state tables; if no legal strip fits the
    granted pulse budget the round opens cold with zero dispatches. A legal
    strip is played to every member in one transaction: readiness is checked
    on the driven live state and capacity receipts come from that state.
    Reopening a work order re-runs discovery, planning and driving, and is
    refused when the discovered membership has drifted.
    """
    work_order = prefix if work_order is None else work_order
    trial = []
    try:
        with tx(db):
            members = discover(db, prefix, tick)
            validate(members)
            existing = _existing(db, work_order)
            if existing and set(existing) != set(members):
                raise Hold('dispatch-scope')
            tape = plan(members, limit)
            if tape is None:
                return {'status': 'no-legal-tape', 'members': members, 'trial': []}
            for member in members:
                state, capacity = drive(member, tape)
                trial.append([member, tape, state, capacity])
                if capacity is None:
                    raise Hold('not-ready')
                db.execute('INSERT INTO warm_dispatch VALUES(?,?,?,?,?) '
                           'ON CONFLICT(work_order, member) DO UPDATE SET '
                           'tape=excluded.tape, state=excluded.state, capacity=excluded.capacity',
                           (work_order, member, tape, state, capacity))
    except Hold as exc:
        return {'status': str(exc), 'trial': trial}
    return {'status': 'issued', 'tape': tape, 'trial': trial}
