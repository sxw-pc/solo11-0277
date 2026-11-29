"""Offline synthetic endpoint visits driven by a stateful common bell.

A visit is a physical read taken at one tick and one gear.  Several visits on
the same tick/gear share one bell pulse.  Every visit must fall in a slot the
ticket permits AND its member must be natively published in the discovery
answer issued at that tick.  Back-route tickets (c and d) can only be read on
gear ``y`` when the *previous actual pulse* was ``x``.
"""
import itertools
import json
from pathlib import Path

from . import endpoint, identity, resolver
from .store import one, tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
VISITS = {
    'a': ('member-a', {1: 'x', 2: 'x', 3: 'y'}, (12, 13)),
    'b': ('member-b', {2: 'x', 3: 'y'}, (22, 23)),
    'c': ('member-a', {4: 'x', 5: 'y'}, (32, 33)),
    'd': ('member-b', {5: 'y'}, (42, 43)),
}
BENCH = ((1, 'x', 'a'), (3, 'y', 'b'), (4, 'x', 'c'), (5, 'y', 'd'))
BACK_ROUTE = frozenset('cd')

# Planning limits from the work order.
MAX_VISITS = 8
MAX_TICKS = 12


class Hold(Exception):
    pass


def prepare(db, drained):
    for name, module in (('identity', identity), ('endpoint', endpoint)):
        for event in json.loads((FIXTURES / f'{name}-normal.json').read_text(encoding='utf-8')):
            assert not module.run(db, event)['decision'].endswith('denied')
    if drained:
        assert endpoint.run(db, {'event_id': 'drain-b', 'op': 'drain', 'member': 'member-b',
                                 'at': 1, 'until': 30})['decision'] == 'member_draining'
    db.execute('CREATE TABLE bell_visits (visit TEXT PRIMARY KEY, tick INTEGER, gear TEXT, reading INTEGER)')
    db.execute('CREATE TABLE bell_pulses (tick INTEGER PRIMARY KEY, gear TEXT)')


def read(db):
    return {'visits': [list(row) for row in db.execute('SELECT * FROM bell_visits ORDER BY visit')],
            'pulses': [list(row) for row in db.execute('SELECT * FROM bell_pulses ORDER BY tick')]}


def visit_members(db, tick):
    label = f'visit-source-{tick}'
    result = resolver.run(db, {'op': 'answer', 'event_id': label, 'id': label, 'service': 'checkout',
                               'at': tick, 'expires': tick + 1})
    if result['decision'] != 'answer_issued':
        raise Hold('no-target')
    answer = one(db, 'SELECT members FROM answer_sets WHERE id=?', (label,))
    return {item['id'] for item in json.loads(answer['members'])}


# ---------------------------------------------------------------------------
# Planning


def _slots(visits):
    """Yield the legal (tick, gear) options for one visit.

    A slot is only legal when the ticket permits that gear *at* that tick; the
    planner never flips a visit onto a gear the ticket did not grant.
    """
    _, options, _ = visits
    return tuple(sorted((tick, gear) for tick, gear in options.items()))


def _schedule(chosen):
    """Fold explicit ``(letter, tick, gear)`` choices into pulse batches.

    Returns ``None`` when two visits on the same tick disagree on gear (one
    pulse has exactly one gear).
    """
    batches = {}
    for letter, tick, gear in chosen:
        if batches.setdefault(tick, (gear, []))[0] != gear:
            return None
        batches[tick][1].append(letter)
    return tuple((tick, gear, ''.join(sorted(letters)))
                 for tick, (gear, letters) in sorted(batches.items()))


def _legal(order, visits):
    """Pre-flight: ticks ascending/unique, every visit once, slots + channel."""
    ticks = [tick for tick, _, _ in order]
    if ticks != sorted(set(ticks)):
        return False
    seen = ''.join(letters for _, _, letters in order)
    if sorted(seen) != sorted(visits) or len(seen) != len(set(seen)):
        return False
    previous = 'idle'
    for tick, gear, letters in order:
        for letter in letters:
            if visits[letter][1].get(tick) != gear:
                return False
            if letter in BACK_ROUTE and gear == 'y' and previous != 'x':
                return False
        previous = gear
    return True


def plan(visits=None, limit=None):
    """Return the fewest-pulse legal order, or ``None`` when none exists.

    Candidate orders are enumerated by pulse count then lexicographically by
    their ``(tick, gear)`` sequence, so ties are stable.  Only genuine ticket
    slots are considered; a visit is never moved to another gear.
    """
    visits = VISITS if visits is None else visits
    if len(visits) > MAX_VISITS:
        return None
    # Orders carry ticket labels as a single joined string, so each label must
    # be exactly one character for the scope check to round-trip.
    if any(len(letter) != 1 for letter in visits):
        return None
    slot_map = {letter: _slots(options) for letter, options in visits.items()}
    ticks = sorted({tick for slots in slot_map.values() for tick, _ in slots})
    if len(ticks) > MAX_TICKS:
        return None
    upper = min(len(visits), MAX_TICKS) if limit is None else min(limit, MAX_TICKS)
    for count in range(1, upper + 1):
        for chosen in itertools.product(*(slot_map[letter] for letter in sorted(visits))):
            order = _schedule([(letter, tick, gear)
                               for letter, (tick, gear) in zip(sorted(visits), chosen)])
            if order is None or len(order) != count:
                continue
            if _legal(order, visits):
                return order
    return None


# ---------------------------------------------------------------------------
# Execution


def apply(db, order, limit, visits=None):
    """Execute an order transactionally; any hold rolls the whole batch back.

    ``order`` is a tuple of ``(tick, gear, letters)`` pulses.  Each pulse's
    tickets are checked against the discovery answer natively issued at that
    tick, so a ticket whose target is draining/removed is refused rather than
    read.  Nothing is persisted until every ticket in the batch has passed.
    """
    visits = VISITS if visits is None else visits
    attempted = []
    try:
        with tx(db):
            ticks = [tick for tick, _, _ in order]
            if ticks != sorted(set(ticks)) or len(ticks) > limit:
                raise Hold('bad-pulse-order')
            seen = ''.join(letters for _, _, letters in order)
            if sorted(seen) != sorted(visits) or len(seen) != len(set(seen)):
                raise Hold('bad-visit-scope')
            for tick, gear, letters in order:
                attempted.append([tick, gear])
                # The return channel is armed only by the *real* previous
                # pulse that landed -- read it back from the persisted bell,
                # never from this batch's gear or a local variable.
                prior = one(db, 'SELECT gear FROM bell_pulses ORDER BY tick DESC LIMIT 1')
                previous = prior['gear'] if prior else 'idle'
                members = visit_members(db, tick)
                for visit in letters:
                    member, options, values = visits[visit]
                    if member not in members:
                        raise Hold('target-drained')
                    if options.get(tick) != gear:
                        raise Hold('bad-visit-slot')
                    if visit in BACK_ROUTE and gear == 'y' and previous != 'x':
                        raise Hold('return-channel-unarmed')
                    db.execute('INSERT INTO bell_visits VALUES (?,?,?,?)',
                               (visit, tick, gear, values[gear == 'y']))
                db.execute('INSERT INTO bell_pulses VALUES (?,?)', (tick, gear))
    except Hold as exc:
        return {'status': str(exc), 'attempted': attempted}
    return {'status': 'issued', 'attempted': attempted}


def ordinary_order():
    latest = sorted((max(options), options[max(options)], name) for name, (_, options, _) in VISITS.items())
    return tuple((tick, gear, ''.join(name for _, _, name in run))
                 for (tick, gear), run in itertools.groupby(latest, lambda item: item[:2]))
