"""Two authorized replays of a single incomplete synthetic heartbeat record."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.watchdog_cycle import current, install, replay
from cloudcourt.watchdog_meter import drive, measure

BASE = {'ticks': 6, 'windows': [(0, 4), (2, 6), (0, 6)], 'counts': [2, 2, 3],
        'limit': 2, 'clear': [6]}
LIVE = {tick: 1 for tick in range(1, 7)}
TRIP = {1: 1, 2: 1, 3: 0, 4: 0, 5: 0, 6: 1}
TAPE = [0, 1, 1, 0, 1, 0]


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


def audit():
    live = dict(BASE, contract=LIVE)
    trip = dict(BASE, contract=TRIP)
    ordinary_tape = current(trip)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        continuity = attempt(root, 'continuity', live, ordinary_tape)
        shutdown = attempt(root, 'shutdown', trip, TAPE)
        ordinary = attempt(root, 'ordinary', trip, ordinary_tape)
        raised = attempt(root, 'raised', dict(trip, limit=3), TAPE)
    assert ordinary_tape == [1, 0, 1, 0, 1, 0]
    assert continuity['cold'] == {'pulse': ordinary_tape, 'contact': [1, 1, 1, 1, 1, 1]}
    assert shutdown['cold'] == {'pulse': TAPE, 'contact': [1, 1, 0, 0, 0, 1]}
    assert ordinary == raised == {'status': 'wrong-contact-trace', 'unchanged': True,
                                  'counters': [2, 2, 3], 'tested_contacts': [1, 1, 1, 1, 1, 1]}
    return {'continuity': continuity, 'shutdown': shutdown, 'ordinary': ordinary, 'raised': raised}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
