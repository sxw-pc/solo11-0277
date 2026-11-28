"""Run the actual discovery and command executors and inspect the cold database."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt import endpoint
from cloudcourt.store import connect
from cloudcourt.warm_command import apply, current, publish_fixture, read


def run_case(root, name, shared=True, tapes=None, drain=False):
    path = root / name
    db = connect(path)
    publish_fixture(db)
    if drain:
        assert endpoint.run(db, {'event_id': 'drain-b', 'op': 'drain', 'member': 'member-b',
                                 'at': 8, 'until': 30})['decision'] == 'member_draining'
    result = current(db, name, 10, shared) if tapes is None else apply(db, name, 10, tapes, shared)
    db.close()
    cold = connect(path)
    result['cold'] = read(cold)
    cold.close()
    return result


def audit():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        line = run_case(root, 'line', tapes={'member-a': 'yz', 'member-b': 'yz'})
        bench = run_case(root, 'bench', shared=False)
        ordinary = run_case(root, 'ordinary')
        drained = run_case(root, 'drained', drain=True)
    assert line['cold'] == [['member-a', 'yz', 'ready-7', 7], ['member-b', 'yz', 'ready-9', 9]]
    assert bench['cold'] == [['member-a', 'x', 'ready-12', 12], ['member-b', 'z', 'ready-14', 14]]
    assert ordinary == {'status': 'not-ready', 'trial': [['member-a', 'x', 'ready-12', 12],
                                                        ['member-b', 'x', 'receiver-reject', None]], 'cold': []}
    assert drained['cold'] == [['member-a', 'x', 'ready-12', 12]]
    assert line['status'] == bench['status'] == drained['status'] == 'issued'
    return {'line': line, 'bench': bench, 'ordinary': ordinary, 'drained': drained}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
