"""Authorized replays plus automatic tape recovery for one incomplete heartbeat record."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.watchdog_cycle import current, install, issue, replay
from cloudcourt.watchdog_meter import drive, measure

BASE = {'ticks': 6, 'windows': [(0, 4), (2, 6), (0, 6)], 'counts': [2, 2, 3],
        'limit': 2, 'clear': [6]}
LIVE = {tick: 1 for tick in range(1, 7)}
TRIP = {1: 1, 2: 1, 3: 0, 4: 0, 5: 0, 6: 1}
TAPE = [0, 1, 1, 0, 1, 0]
STARVED = [0, 1, 1, 0, 0, 1]


def attempt(root, name, bench, tape):
    path = root / name
    path.write_bytes(b'OLD')
    try:
        install(path, bench, tape)
    except ValueError as exc:
        return {'status': str(exc), 'unchanged': path.read_bytes() == b'OLD',
                'counters': measure(tape, bench['windows']),
                'tested_contacts': drive(tape, bench['limit'], bench['clear'])}
    return {'status': 'issued', 'cold': replay(path, bench)}


def deliver(root, name, bench):
    path = root / name
    path.write_bytes(b'OLD')
    try:
        result = issue(path, bench)
    except ValueError as exc:
        return {'status': str(exc), 'unchanged': path.read_bytes() == b'OLD'}
    cold = replay(path, bench)
    return {'status': 'issued', 'tape': result['pulse'], 'cold': cold,
            'recheck': replay(path, bench)}


def audit():
    live = dict(BASE, contract=LIVE)
    trip = dict(BASE, contract=TRIP)
    ordinary_tape = current(trip)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        continuity = deliver(root, 'continuity', live)
        shutdown = deliver(root, 'shutdown', trip)
        ordinary = attempt(root, 'ordinary', trip, ordinary_tape)
        raised = attempt(root, 'raised', dict(trip, limit=3), TAPE)
        starved = attempt(root, 'starved', trip, STARVED)
        unsatisfiable = deliver(root, 'unsatisfiable', dict(trip, counts=[2, 2, 4]))
    assert ordinary_tape == [1, 0, 1, 0, 1, 0]
    # The two authorized cold starts are different real outputs.
    assert continuity['tape'] == [1, 0, 1, 0, 1, 0]
    assert shutdown['tape'] == TAPE
    assert continuity['cold'] == {'pulse': [1, 0, 1, 0, 1, 0], 'contact': [1, 1, 1, 1, 1, 1]}
    assert shutdown['cold'] == {'pulse': TAPE, 'contact': [1, 1, 0, 0, 0, 1]}
    assert continuity['cold']['contact'] != shutdown['cold']['contact']
    # Repeated cold starts independently re-verify every window and contact.
    assert continuity['recheck'] == continuity['cold']
    assert shutdown['recheck'] == shutdown['cold']
    # The complete ordinary flow truly rejects the same case; the old tape stays.
    rejected = {'status': 'wrong-contact-trace', 'unchanged': True,
                'counters': [2, 2, 3], 'tested_contacts': [1, 1, 1, 1, 1, 1]}
    assert ordinary == rejected
    # Raising the real missing-streak threshold to three truly rejects the old
    # latched delivery; the old artifact is not touched.
    assert raised == rejected
    # An authorized reset tick that receives no pulse cannot restore power.
    assert starved == {'status': 'wrong-contact-trace', 'unchanged': True,
                       'counters': [2, 2, 3], 'tested_contacts': [1, 1, 0, 0, 0, 0]}
    # No realizable tape means no delivery.
    assert unsatisfiable == {'status': 'no-fitting-tape', 'unchanged': True}
    return {'continuity': continuity, 'shutdown': shutdown, 'ordinary': ordinary,
            'raised': raised, 'starved': starved, 'unsatisfiable': unsatisfiable}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
