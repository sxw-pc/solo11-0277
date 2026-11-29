"""Execute the visit booklets and regress the full work order.

Four booklets share the same published A/B board and empty gear history:

* ``bench``   -- four independent wakes, each flipped by the calibration loop.
* ``saving``  -- the fewest-pulse merged plan found by :func:`plan`.
* ``ordinary``-- the conventional "latest legal slot" plan, which merges by
                 tick but ignores what the previous wake must leave behind.
* ``drained`` -- the saving plan against a board where B was natively drained.

The tool also reopens each persisted booklet and re-audits every receipt
against the natively published target and the gear actually used.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.store import connect, one
from cloudcourt.visit_bell import (BACK_ROUTE, BENCH, VISITS, apply,
                                   ordinary_order, plan, prepare, read)

SAVING = ((2, 'x', 'ab'), (5, 'y', 'cd'))

EXPECTED = {
    'saving': {'pulses': [[2, 'x'], [5, 'y']],
               'visits': [['a', 2, 'x', 12], ['b', 2, 'x', 22],
                          ['c', 5, 'y', 33], ['d', 5, 'y', 43]]},
    'bench': {'pulses': [[1, 'x'], [3, 'y'], [4, 'x'], [5, 'y']],
              'visits': [['a', 1, 'x', 12], ['b', 3, 'y', 23],
                         ['c', 4, 'x', 32], ['d', 5, 'y', 43]]},
}
EMPTY = {'pulses': [], 'visits': []}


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


def rerun(root, label, order, limit):
    """Run one order twice against the same board; a refusal must repeat."""
    path = root / label
    db = connect(path)
    prepare(db, False)
    first = apply(db, order, limit)
    second = apply(db, order, limit)
    persisted = read(db)
    db.close()
    return {'first': first['status'], 'second': second['status'], 'cold': persisted}


def review(path):
    """Reopen a persisted booklet and re-audit every receipt.

    For each ticket we require that (1) the tick is one the ticket permits,
    (2) the gear is the slot the ticket grants at that tick, (3) the member was
    natively published in the discovery answer issued at that tick, and (4) the
    stored reading matches the real gear value.
    """
    db = connect(path)
    receipts = read(db)
    problems = []
    for visit, tick, gear, reading in receipts['visits']:
        member, options, values = VISITS[visit]
        expected = values[gear == 'y']
        answer = one(db, 'SELECT members FROM answer_sets WHERE id=?', (f'visit-source-{tick}',))
        published = bool(answer) and member in {m['id'] for m in json.loads(answer['members'])}
        if options.get(tick) != gear:
            problems.append({'visit': visit, 'reason': 'slot-not-permitted'})
        if not published:
            problems.append({'visit': visit, 'reason': 'target-not-published'})
        if reading != expected:
            problems.append({'visit': visit, 'reason': 'reading-mismatch'})
    # Back-route tickets must have read from a channel armed by the actual
    # previous pulse persisted on the bell, not by a value invented locally.
    for visit, tick, gear, _ in receipts['visits']:
        if visit in BACK_ROUTE and gear == 'y':
            pulses = [list(row) for row in receipts['pulses'] if row[0] < tick]
            if not pulses or pulses[-1][1] != 'x':
                problems.append({'visit': visit, 'reason': 'return-channel-unarmed'})
    db.close()
    return {'receipts': receipts, 'problems': problems, 'audited': len(receipts['visits'])}


def audit():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        bench = example(root, 'bench', BENCH, 4)
        saving = example(root, 'saving', SAVING, 2)
        ordinary = example(root, 'ordinary', ordinary_order(), 2)
        drained = example(root, 'drained', SAVING, 2, True)
        rerun_ordinary = rerun(root, 'ordinary-rerun', ordinary_order(), 2)
        saving_review = review(root / 'saving')
        bench_review = review(root / 'bench')
        drained_member = None
        check = connect(root / 'drained')
        drained_member = one(check, 'SELECT status FROM endpoint_members WHERE id=?',
                             ('member-b',))['status']
        check.close()

    # The planner's own fewest-pulse answer must be the shipped saving order.
    assert plan() == SAVING, plan()

    # Two authorizations: different real readings and different real pulse counts.
    assert saving['cold'] == EXPECTED['saving'] and saving['status'] == 'issued'
    assert bench['cold'] == EXPECTED['bench'] and bench['status'] == 'issued'
    assert len(saving['cold']['pulses']) == 2
    assert len(bench['cold']['pulses']) == 4
    assert saving['cold']['visits'] != bench['cold']['visits']
    changed = [s[0] for s, b in zip(saving['cold']['visits'], bench['cold']['visits'])
               if s[3] != b[3]]
    assert changed == ['b', 'c']

    # The conventional merged plan is genuinely refused, and repeats cleanly.
    assert ordinary == {'status': 'return-channel-unarmed', 'attempted': [[3, 'y'], [5, 'y']],
                        'cold': EMPTY}
    assert rerun_ordinary == {'first': 'return-channel-unarmed',
                              'second': 'return-channel-unarmed', 'cold': EMPTY}

    # A native drain really removes B from the published board.
    assert drained == {'status': 'target-drained', 'attempted': [[2, 'x']], 'cold': EMPTY}
    assert drained_member == 'draining'

    # No compliant combination: a pulse budget below the minimum ships nothing.
    no_fit = plan(VISITS, 1)
    assert no_fit is None
    passes = all(not item['problems'] for item in (saving_review, bench_review))
    assert passes and saving_review['audited'] == bench_review['audited'] == 4

    return {'bench': bench, 'saving': saving, 'ordinary': ordinary, 'drained': drained,
            'rerun_ordinary': rerun_ordinary, 'no_fit': no_fit,
            'saving_review': saving_review, 'bench_review': bench_review}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
