"""Native offline service-outage diagnosis with persisted evidence and sandbox repairs."""
import json
from pathlib import Path

from . import endpoint, identity, resolver
from .store import one, tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
MEMBERS = (('member-a', 'pod-a'), ('member-b', 'pod-b'))
RENEWALS = {'short': 14, 'long': 20}
EXPECTED = {'calendar': ('no_healthy_endpoints', 'answer_denied'),
            'workshop': ('no_healthy_endpoints', 'answer_issued')}

ACTIONS = ('observe', 'short', 'long', 'members')
REPAIRS = ('short', 'long', 'members')
ALIASES = {'history': 'calendar', 'repair': 'workshop'}
MAX_STEPS = 6
MAX_TICKS = 4


class Hold(Exception):
    """A work order that may not be sealed; the enclosing transaction rolls back."""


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
    db.execute('CREATE TABLE IF NOT EXISTS diagnosis '
               '(step INTEGER PRIMARY KEY, tick INTEGER, operation TEXT, symptom TEXT)')


def read(db):
    return [list(row) for row in db.execute('SELECT tick, operation, symptom FROM diagnosis ORDER BY step')]


def probe(db, tick, step):
    return resolver.run(db, {'event_id': f'probe-{tick}-{step}', 'op': 'answer', 'id': f'answer-{tick}-{step}',
                             'service': 'checkout', 'at': tick, 'expires': tick + 1})['decision']


def correct(db, tick, operation):
    """Apply one named, borrowed repair artifact, or nothing for a read-only observation."""
    if operation in RENEWALS:
        decision = identity.run(db, {'event_id': 'test-tenant-renewal', 'op': 'owner', 'id': 'test-tenant-owner',
                                     'name': 'checkout', 'tenant': 'tenant-a', 'owner': 'team-a', 'generation': 2,
                                     'at': tick, 'expires': RENEWALS[operation]})['decision']
        if decision != 'owner_accepted':
            raise Hold(f'repair-denied-{decision}')
    elif operation == 'members':
        for member, pod in MEMBERS:
            decision = endpoint.run(db, {'event_id': f'good-{member}', 'op': 'health', 'id': f'good-{member}',
                                         'member': member, 'pod_uid': pod, 'at': tick,
                                         'healthy': True})['decision']
            if decision != 'member_healthy':
                raise Hold(f'repair-denied-{decision}')
            decision = endpoint.run(db, {'event_id': f'pub-{member}', 'op': 'publish',
                                         'member': member})['decision']
            if decision != 'member_published':
                raise Hold(f'repair-denied-{decision}')


def _steps(steps):
    """Normalise ``(tick, action)`` pairs or ``{'tick': .., 'action': ..}`` mappings."""
    normalised = []
    for step in steps:
        if isinstance(step, dict):
            normalised.append((int(step['tick']), str(step['action'])))
        else:
            tick, action = step
            normalised.append((int(tick), str(action)))
    return normalised


def validate(steps, contract=None):
    """Bound and scope a work order before any native state is touched.

    At most six named diagnosis actions spread over at most four ordered observation
    ticks, strictly one real resolution receipt per step, and no borrowed repair
    artifact used twice. A history review may only observe native evidence; a repair
    trial uses exactly one named renewal coupon and exactly one named member
    reactivation.
    """
    steps = _steps(steps)
    if not steps:
        raise Hold('empty-work-order')
    if len(steps) > MAX_STEPS:
        raise Hold('work-order-too-long')
    ticks = [tick for tick, _ in steps]
    if len(set(ticks)) > MAX_TICKS:
        raise Hold('too-many-observation-ticks')
    if any(earlier > later for earlier, later in zip(ticks, ticks[1:])):
        raise Hold('observations-not-in-order')
    for _, action in steps:
        if action not in ACTIONS:
            raise Hold('unknown-diagnosis-action')
    used = [action for _, action in steps if action in REPAIRS]
    if len(used) != len(set(used)):
        raise Hold('repair-artifact-reused')
    if contract in ('calendar', 'history'):
        if steps != [(11, 'observe'), (13, 'observe')]:
            raise Hold('calendar-read-only')
    if contract in ('workshop', 'repair'):
        if len(steps) != 2 or steps[0][0] != 13 or steps[1][0] != 14 \
                or steps[0][1] not in RENEWALS or steps[1][1] != 'members':
            raise Hold('repair-scope')
    return steps


def _record(db, step, trial):
    """Persist one diagnosis receipt, or verify the original one on a reopen."""
    row = one(db, 'SELECT * FROM diagnosis WHERE step=?', (step,))
    if row:
        if (row['tick'], row['operation'], row['symptom']) != tuple(trial):
            raise Hold('reopened-evidence-conflict')
        return True
    db.execute('INSERT INTO diagnosis(step, tick, operation, symptom) VALUES(?,?,?,?)', (step, *trial))
    return False


def _run(db, steps, expected):
    """Execute every step with a real native probe inside one sealed transaction."""
    trials = []
    reopened = False
    normalised = _steps(steps)
    try:
        with tx(db):
            for step, (tick, operation) in enumerate(normalised):
                correct(db, tick, operation)
                symptom = probe(db, tick, step)
                trial = [tick, operation, symptom]
                trials.append(trial)
                reopened = _record(db, step, trial) or reopened
            if expected is not None and tuple(trial[2] for trial in trials) != tuple(expected):
                raise Hold('wrong-cause-witness')
    except Hold as exc:
        return str(exc), trials, False
    return None, trials, reopened


def work_order(db, steps, expected=None, contract=None):
    """Run an automatic, authorised diagnosis work order.

    ``steps`` is an ordered sequence of ``(tick, action)`` pairs. ``action`` is
    ``observe`` (read native evidence only) or one borrowed repair: ``short`` /
    ``long`` renewal coupons and one ``members`` reactivation. Every step binds its
    own real resolver decision. Any denied repair, mismatched actual observation or
    broken chain rolls the whole order back to the incident base sheet and leaves
    zero diagnosis receipts. Re-running the same order verifies the stored operation
    identity and original native resolution receipts instead of re-sealing.
    """
    try:
        steps = validate(steps, contract)
    except Hold as exc:
        return {'status': str(exc), 'trials': [], 'reopened': False}
    if expected is None and ALIASES.get(contract, contract) in EXPECTED:
        expected = EXPECTED[ALIASES.get(contract, contract)]
    if expected is not None:
        expected = tuple(expected)
        if len(expected) != len(steps):
            return {'status': 'incomplete-diagnosis-chain', 'trials': [], 'reopened': False}
    status, trials, reopened = _run(db, steps, expected)
    return {'status': status or ('reopened' if reopened else 'issued'),
            'trials': trials, 'reopened': reopened}


def verify(db, steps):
    """Re-open a sealed order and recheck operation identity and native receipts."""
    steps = _steps(steps)
    rows = read(db)
    mismatch = []
    if len(rows) != len(steps):
        mismatch.append({'reason': 'chain-length', 'expected': len(steps), 'observed': len(rows)})
    for step, ((tick, action), row) in enumerate(zip(steps, rows)):
        if row[0] != tick:
            mismatch.append({'reason': 'tick', 'step': step, 'expected': tick, 'observed': row[0]})
        if row[1] != action:
            mismatch.append({'reason': 'operation', 'step': step, 'expected': action, 'observed': row[1]})
        event = one(db, 'SELECT * FROM events WHERE event_id=?', (f'probe-{tick}-{step}',))
        if not event:
            mismatch.append({'reason': 'missing-probe', 'step': step})
        else:
            payload, result = json.loads(event['payload']), json.loads(event['result'])
            if payload.get('at') != tick or payload.get('service') != 'checkout' \
                    or result.get('decision') != row[2]:
                mismatch.append({'reason': 'probe-receipt', 'step': step})
        if action in RENEWALS:
            event = one(db, 'SELECT * FROM events WHERE event_id=?', ('test-tenant-renewal',))
            if not event:
                mismatch.append({'reason': 'missing-renewal', 'step': step})
            else:
                payload = json.loads(event['payload'])
                if payload.get('at') != tick or payload.get('expires') != RENEWALS[action]:
                    mismatch.append({'reason': 'renewal-identity', 'step': step})
        elif action == 'members':
            for member, _ in MEMBERS:
                health = one(db, 'SELECT * FROM events WHERE event_id=?', (f'good-{member}',))
                published = one(db, 'SELECT * FROM events WHERE event_id=?', (f'pub-{member}',))
                if not health or not published:
                    mismatch.append({'reason': 'missing-reactivation', 'step': step, 'member': member})
                elif json.loads(health['payload']).get('at') != tick:
                    mismatch.append({'reason': 'reactivation-identity', 'step': step, 'member': member})
    return {'verified': not mismatch, 'trials': rows, 'mismatch': mismatch}


def reopen(db, steps, expected=None, contract=None):
    """Re-open a previously sealed work order and verify it idempotently."""
    result = work_order(db, steps, expected, contract)
    if result['status'] in ('issued', 'reopened'):
        result['verified'] = verify(db, steps)['verified']
    return result


def apply(db, contract, order):
    """Backwards-compatible sealed two-tick order used by the original bench."""
    ticks = (11, 13) if contract == 'calendar' else (13, 14)
    if contract == 'calendar' and tuple(order) != ('observe', 'observe'):
        return {'status': 'calendar-read-only', 'trials': []}
    if contract == 'workshop' and (len(order) != 2 or 'members' not in order
                                   or not set(order) & set(RENEWALS)):
        return {'status': 'repair-scope', 'trials': []}
    status, trials, _ = _run(db, list(zip(ticks, order)), EXPECTED[contract])
    return {'status': status or 'issued', 'trials': trials}


def current(db):
    """Ordinary planner: pick the shortest renewal covering only the first observation."""
    renewal = min(RENEWALS, key=RENEWALS.get)
    return apply(db, 'workshop', (renewal, 'members'))
