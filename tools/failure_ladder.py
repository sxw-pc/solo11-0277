"""Re-run both fault certificates and cold-read the same-input ordinary failure."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.failure_ladder import (EXPECTED, apply, current, prepare, read,
                                       reopen, work_order)
from cloudcourt.store import connect


def example(root, label, contract, order=None, expires=12, steps=None, expected=None):
    path = root / label
    db = connect(path)
    prepare(db, expires)
    if steps is not None:
        result = work_order(db, steps, expected, contract)
    else:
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

        # 1. Two authorised cold reads produce genuinely different fault trajectories.
        history = example(root, 'history', 'history', steps=[(11, 'observe'), (13, 'observe')],
                         expected=EXPECTED['calendar'])
        assert history['cold'] == [[11, 'observe', 'no_healthy_endpoints'],
                                   [13, 'observe', 'answer_denied']]
        assert workshop['cold'] == [[13, 'long', 'no_healthy_endpoints'],
                                    [14, 'members', 'answer_issued']]
        assert history['cold'] != workshop['cold']
        assert history['status'] == workshop['status'] == 'issued'

        # 2. The ordinary short coupon still really rolls back the whole same-input order.
        assert ordinary == {'status': 'wrong-cause-witness', 'cold': [],
                            'trials': [[13, 'short', 'no_healthy_endpoints'],
                                       [14, 'members', 'answer_denied']]}

        # 3. Replaying against an altered native ownership deadline cannot seal the old
        #    timing hypothesis; the first-hand evidence no longer reproduces.
        assert extended == {'status': 'wrong-cause-witness', 'cold': [],
                            'trials': [[11, 'observe', 'no_healthy_endpoints'],
                                       [13, 'observe', 'no_healthy_endpoints']]}

        # 4. A failure on an independent database leaves zero diagnosis receipts and
        #    backs out the sandbox repair, confirmed by a cold read of native state.
        rollback = example(root, 'rollback', 'workshop',
                           steps=[(13, 'long'), (14, 'members')],
                           expected=('no_healthy_endpoints', 'no_healthy_endpoints'))
        assert rollback['status'] == 'wrong-cause-witness' and rollback['cold'] == []
        assert rollback['trials'] == [[13, 'long', 'no_healthy_endpoints'],
                                      [14, 'members', 'answer_issued']]
        cold = connect(root / 'rollback')
        assert cold.execute("SELECT COUNT(*) FROM service_owners WHERE generation=2").fetchone()[0] == 0
        assert cold.execute("SELECT COUNT(*) FROM endpoint_members WHERE status='published'").fetchone()[0] == 0
        assert cold.execute("SELECT COUNT(*) FROM health_receipts WHERE id='good-member-a'").fetchone()[0] == 0
        cold.close()

        # 5. Reopening a repeated work order rechecks operation identity and the
        #    original native resolution receipts.
        reopened = example(root, 'reopen', 'workshop', steps=[(13, 'long'), (14, 'members')],
                           expected=EXPECTED['workshop'])
        assert reopened['status'] == 'issued' and reopened['reopened'] is False
        assert reopened['cold'] == workshop['cold']
        again = connect(root / 'reopen')
        repeat = reopen(again, [(13, 'long'), (14, 'members')], EXPECTED['workshop'], 'workshop')
        again.close()
        assert repeat['status'] == 'reopened' and repeat['reopened'] is True and repeat['verified'] is True
        assert repeat['trials'] == [[13, 'long', 'no_healthy_endpoints'],
                                    [14, 'members', 'answer_issued']]
    return {'calendar': calendar, 'workshop': workshop, 'ordinary': ordinary,
            'extended': extended, 'history': history, 'rollback': rollback,
            'reopened': reopened, 'repeat': repeat}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
