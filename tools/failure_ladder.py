"""Re-run both fault certificates and cold-read the same-input ordinary failure."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.failure_ladder import apply, current, prepare, read
from cloudcourt.store import connect


def example(root, label, contract, order=None, expires=12):
    path = root / label
    db = connect(path)
    prepare(db, expires)
    result = current(db) if order is None else apply(db, contract, order)
    db.close()
    cold = connect(path)
    result['cold'] = read(cold)
    cold.close()
    return result


def audit():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        calendar = example(root, 'calendar', 'calendar', ('observe', 'observe'))
        workshop = example(root, 'workshop', 'workshop', ('long', 'members'))
        ordinary = example(root, 'ordinary', 'workshop')
        extended = example(root, 'extended', 'calendar', ('observe', 'observe'), expires=18)
    assert calendar['cold'] == [[11, 'observe', 'no_healthy_endpoints'], [13, 'observe', 'answer_denied']]
    assert workshop['cold'] == [[13, 'long', 'no_healthy_endpoints'], [14, 'members', 'answer_issued']]
    assert calendar['status'] == workshop['status'] == 'issued'
    assert ordinary == {'status': 'wrong-cause-witness', 'cold': [],
                        'trials': [[13, 'short', 'no_healthy_endpoints'], [14, 'members', 'answer_denied']]}
    assert extended == {'status': 'wrong-cause-witness', 'cold': [],
                        'trials': [[11, 'observe', 'no_healthy_endpoints'], [13, 'observe', 'no_healthy_endpoints']]}
    return {'calendar': calendar, 'workshop': workshop, 'ordinary': ordinary, 'extended': extended}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
