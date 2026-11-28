"""Offline synthetic endpoint visits driven by a stateful common bell."""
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


def apply(db, order, limit):
    attempted = []
    try:
        with tx(db):
            ticks = [tick for tick, _, _ in order]
            if ticks != sorted(set(ticks)) or len(ticks) > limit:
                raise Hold('bad-pulse-order')
            seen = ''.join(letters for _, _, letters in order)
            if sorted(seen) != sorted(VISITS):
                raise Hold('bad-visit-scope')
            previous = 'idle'
            for tick, gear, letters in order:
                attempted.append([tick, gear])
                members = visit_members(db, tick)
                for visit in letters:
                    member, options, values = VISITS[visit]
                    if member not in members:
                        raise Hold('target-drained')
                    if options.get(tick) != gear:
                        raise Hold('bad-visit-slot')
                    if visit in 'cd' and gear == 'y' and previous != 'x':
                        raise Hold('return-channel-unarmed')
                    db.execute('INSERT INTO bell_visits VALUES (?,?,?,?)',
                               (visit, tick, gear, values[gear == 'y']))
                db.execute('INSERT INTO bell_pulses VALUES (?,?)', (tick, gear))
                previous = gear
    except Hold as exc:
        return {'status': str(exc), 'attempted': attempted}
    return {'status': 'issued', 'attempted': attempted}


def ordinary_order():
    latest = sorted((max(options), options[max(options)], name) for name, (_, options, _) in VISITS.items())
    return tuple((tick, gear, ''.join(name for _, _, name in run))
                 for (tick, gear), run in itertools.groupby(latest, lambda item: item[:2]))
