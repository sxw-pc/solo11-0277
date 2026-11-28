"""Run the signed cache-order bench and the older zone-first planner."""
from contextlib import closing
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import dial_cache, endpoint, identity, resolver
from cloudcourt.dial_cache import MAX_SLOTS, ZONE, candidate_members, play
from cloudcourt.store import connect, one, tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
AT = 10
EXPIRES = 100


def prepare(db):
    for module, name in ((identity, 'identity'), (endpoint, 'endpoint')):
        for row in json.loads((FIXTURES / f'{name}-normal.json').read_text(encoding='utf-8')):
            module.run(db, row)
    for i, letter in enumerate('cd', 3):
        member = f'member-{letter}'
        pod = f'pod-{letter}'
        endpoint.run(db, {'event_id': f'add-{letter}', 'op': 'member', 'id': member, 'slice': 'slice-a',
                          'service': 'checkout', 'pod_uid': pod, 'address': f'10.0.0.{i}', 'port': 8080, 'at': 7})
        endpoint.run(db, {'event_id': f'up-{letter}', 'op': 'health', 'id': f'health-{letter}',
                          'member': member, 'pod_uid': pod, 'at': 8, 'healthy': True})
        endpoint.run(db, {'event_id': f'pub-{letter}', 'op': 'publish', 'member': member})


def authorize(db, contract, **extra):
    payload = {'event_id': f'auth-{contract}', 'op': 'authorize', 'contract': contract,
               'service': 'checkout', 'at': AT, 'expires': EXPIRES, **extra}
    return dial_cache.run(db, payload)


def issue(db, contract, at=AT, expires=EXPIRES):
    return dial_cache.run(db, {'event_id': f'issue-{contract}', 'op': 'issue', 'contract': contract,
                               'answer': f'{contract}-answer', 'at': at, 'expires': expires})


def readback(db, contract, at, tag='read'):
    return resolver.run(db, {'event_id': f'{tag}-{contract}', 'op': 'signed', 'contract': contract, 'at': at})


def stamp(db, label, order, contract):
    result = play(db, order, contract)
    if result['status'] == 'issued':
        with tx(db):
            db.execute('INSERT INTO trial VALUES (?,?,?)', (label, contract, json.dumps(list(order))))
    return result


def ordinary(db):
    """The old planner: earliest member per zone, then dial every ordering.

    Pinning one representative per zone and permuting them still cannot make
    client ``y`` connect when it starts from a west slot whose address it
    cannot reach -- membership choice and dial position have to be verified
    together.  Even replacing the west representative with ``d`` does not fix
    it, and comparing address sets alone would accept the timed-out ``d,a``.
    """
    by_zone = {}
    for member in candidate_members(db):
        by_zone.setdefault(ZONE[member], member)
    pinned = tuple(by_zone.values())
    tried = []
    for length in range(2, min(MAX_SLOTS, len(pinned)) + 1):
        for order in permutations(pinned, length):
            result = play(db, order, 'fresh')
            tried.append({'order': list(order), 'status': result['status']})
            if result['status'] == 'issued':
                result['selection'] = list(order)
                result['tried'] = tried
                return stamp(db, 'ordinary', order, 'fresh') | {'selection': list(order), 'tried': tried}
    with_west_replaced = tuple('d' if ZONE[m] == 'west' else m for m in pinned)
    replaced = play(db, with_west_replaced, 'fresh')
    reversed_replaced = play(db, tuple(reversed(with_west_replaced)), 'fresh')
    result = play(db, tuple(by_zone.values()), 'fresh')
    result['selection'] = list(by_zone.values())
    result['tried'] = tried
    result['west_replaced'] = {'order': list(with_west_replaced), 'status': replaced['status'],
                               'east_y': replaced['routes']['east']['y'],
                               'same_set_reverse': {'order': list(reversed(with_west_replaced)),
                                                    'west_x': reversed_replaced['routes']['west']['x'],
                                                    'status': reversed_replaced['status']}}
    return result


def run(path):
    with closing(connect(path)) as db:
        prepare(db)
        db.execute('CREATE TABLE trial (label TEXT PRIMARY KEY, contract TEXT, list TEXT)')
        out = {
            'authorize': {'carry': authorize(db, 'carry'),
                          'fresh': authorize(db, 'fresh')},
            'carry': stamp(db, 'carry', ('a', 'b', 'c'), 'carry'),
            'fresh': stamp(db, 'fresh', ('a', 'd'), 'fresh'),
            'ordinary': ordinary(db),
            'reverse': play(db, ('d', 'a'), 'fresh'),
        }
        out['signed'] = {'carry': issue(db, 'carry'),
                         'fresh': issue(db, 'fresh')}
    with closing(connect(path)) as db:
        out['saved'] = [name for name, in db.execute('SELECT label FROM trial ORDER BY label')]
        out['cold'] = {label: play(db, tuple(json.loads(order)), contract)
                       for label, contract, order in db.execute('SELECT * FROM trial ORDER BY label')}
        out['cold_signed'] = {name: readback(db, name, 12, 'cold') for name in ('carry', 'fresh')}
        out['cold_contracts'] = {
            name: {'members': json.loads(row['members']), 'dial_facts': json.loads(row['dial_facts']),
                   'generation': row['generation'], 'service_uid': row['service_uid']}
            for name, row in ((row['contract'], row) for row in db.execute('SELECT * FROM dial_contracts ORDER BY contract'))}
        before = one(db, "SELECT id FROM dial_answers WHERE contract='fresh' AND status='active'")
        endpoint.run(db, {'event_id': 'drain-d', 'op': 'drain', 'member': 'member-d', 'at': 20, 'until': 40})
        out['after_drain'] = play(db, ('a', 'd'), 'fresh')
        out['after_drain_signed'] = {
            'carry': readback(db, 'carry', 21, 'drain'),
            'fresh': readback(db, 'fresh', 21, 'drain'),
            'issue_fresh': dial_cache.run(db, {'event_id': 'issue-fresh-after-drain', 'op': 'issue',
                                               'contract': 'fresh', 'answer': 'fresh-replacement',
                                               'at': 21, 'expires': 100}),
        }
        after = one(db, "SELECT id FROM dial_answers WHERE contract='fresh' AND status='active'")
        out['after_drain_signed']['fresh_answer_preserved'] = bool(before and after and before['id'] == after['id'])
    return out


if __name__ == '__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp) / 'bench.sqlite'), sort_keys=True))
