"""Execute the two visit booklets and the full conventional failed booklet."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.store import connect
from cloudcourt.visit_bell import BENCH, apply, ordinary_order, prepare, read

SAVING = ((2, 'x', 'ab'), (5, 'y', 'cd'))


def example(root, label, order, limit, drained=False):
    path = root / label
    db = connect(path)
    prepare(db, drained)
    result = apply(db, order, limit)
    db.close()
    cold = connect(path)
    result['cold'] = read(cold)
    cold.close()
    return result


def audit():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        bench = example(root, 'bench', BENCH, 4)
        saving = example(root, 'saving', SAVING, 2)
        ordinary = example(root, 'ordinary', ordinary_order(), 2)
        drained = example(root, 'drained', SAVING, 2, True)
    assert saving['cold'] == {'pulses': [[2, 'x'], [5, 'y']],
                              'visits': [['a', 2, 'x', 12], ['b', 2, 'x', 22], ['c', 5, 'y', 33], ['d', 5, 'y', 43]]}
    assert bench['cold'] == {'pulses': [[1, 'x'], [3, 'y'], [4, 'x'], [5, 'y']],
                             'visits': [['a', 1, 'x', 12], ['b', 3, 'y', 23], ['c', 4, 'x', 32], ['d', 5, 'y', 43]]}
    assert saving['status'] == bench['status'] == 'issued'
    empty = {'pulses': [], 'visits': []}
    assert ordinary == {'status': 'return-channel-unarmed', 'attempted': [[3, 'y'], [5, 'y']], 'cold': empty}
    assert drained == {'status': 'target-drained', 'attempted': [[2, 'x']], 'cold': empty}
    return {'bench': bench, 'saving': saving, 'ordinary': ordinary, 'drained': drained}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
