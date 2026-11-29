"""Run the actual discovery and command executors and inspect the cold database."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt import endpoint
from cloudcourt.store import connect
from cloudcourt.warm_command import (apply, current, dispatch, publish_fixture, read)


def open_case(root, name, drain=False, extra=()):
    path = root / name
    db = connect(path)
    publish_fixture(db)
    if drain:
        assert endpoint.run(db, {'event_id': 'drain-b', 'op': 'drain', 'member': 'member-b',
                                 'at': 8, 'until': 30})['decision'] == 'member_draining'
    for index, member in enumerate(extra):
        events = [
            {'event_id': f'{member}-m', 'op': 'member', 'id': member, 'slice': 'slice-a',
             'service': 'checkout', 'pod_uid': f'pod-{member}', 'address': f'10.0.0.{10 + index}',
             'port': 8080, 'at': 7 + index},
            {'event_id': f'{member}-h', 'op': 'health', 'id': f'health-{member}', 'member': member,
             'pod_uid': f'pod-{member}', 'at': 8 + index, 'healthy': True},
            {'event_id': f'{member}-p', 'op': 'publish', 'member': member},
        ]
        for event in events:
            assert endpoint.run(db, event)['decision'] in ('member_candidate', 'member_healthy',
                                                            'member_published')
    return path, db


def cold_read(path, work_order=None):
    cold = connect(path)
    rows = read(cold, work_order)
    cold.close()
    return rows


def run_case(root, name, shared=True, tapes=None, drain=False):
    path, db = open_case(root, name, drain=drain)
    result = current(db, name, 10, shared) if tapes is None else apply(
        db, name, 10, tapes, shared)
    db.close()
    result['cold'] = cold_read(path)
    return result


def run_planned(root, name):
    """Broadcast authorization: the planner must find the shared yz strip."""
    path, db = open_case(root, name)
    result = dispatch(db, name, 10)
    db.close()
    result['cold'] = cold_read(path)
    return result


def run_blocked(root, name):
    """A published receiver that can never release means no legal strip."""
    path, db = open_case(root, name, extra=('member-c',))
    result = dispatch(db, name, 10)
    db.close()
    result['cold'] = cold_read(path)
    return result


def run_bounded(root, name):
    """The same receivers are unsignable when only one pulse is granted."""
    path, db = open_case(root, name)
    first = dispatch(db, name, 10, limit=1)
    second = dispatch(db, name, 11, limit=6)
    db.close()
    return {'first': first, 'second': second, 'cold': cold_read(path)}


def run_reopen(root, name):
    """Reopening a work order re-checks members, the strip and live release."""
    path, db = open_case(root, name)
    first = dispatch(db, name, 10)
    reopened = dispatch(db, name, 11)
    assert endpoint.run(db, {'event_id': 'drain-b-2', 'op': 'drain', 'member': 'member-b',
                             'at': 12, 'until': 40})['decision'] == 'member_draining'
    drifted = dispatch(db, name, 13)
    db.close()
    return {'first': first, 'reopened': reopened, 'drifted': drifted,
            'cold': cold_read(path)}


def audit():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        line = run_case(root, 'line', tapes={'member-a': 'yz', 'member-b': 'yz'})
        bench = run_case(root, 'bench', shared=False)
        ordinary = run_case(root, 'ordinary')
        drained = run_case(root, 'drained', drain=True)
        planned = run_planned(root, 'planned')
        blocked = run_blocked(root, 'blocked')
        bounded = run_bounded(root, 'bounded')
        reopen = run_reopen(root, 'reopen')
    assert line['cold'] == [['member-a', 'yz', 'ready-7', 7], ['member-b', 'yz', 'ready-9', 9]]
    assert bench['cold'] == [['member-a', 'x', 'ready-12', 12], ['member-b', 'z', 'ready-14', 14]]
    assert ordinary == {'status': 'not-ready', 'trial': [['member-a', 'x', 'ready-12', 12],
                                                        ['member-b', 'x', 'receiver-reject', None]], 'cold': []}
    assert drained['cold'] == [['member-a', 'x', 'ready-12', 12]]
    assert line['status'] == bench['status'] == drained['status'] == 'issued'
    # The two authorizations genuinely deliver different capacities.
    assert bench['cold'] != line['cold']
    # Automatic planning signs the shared strip the conventional entry cannot.
    assert planned['status'] == 'issued' and planned['tape'] == 'yz'
    assert planned['cold'] == line['cold']
    # No legal strip opens cold with zero dispatch rows.
    assert blocked['status'] == 'no-legal-tape' and blocked['cold'] == []
    assert bounded['first']['status'] == 'no-legal-tape'
    assert bounded['second']['status'] == 'issued' and bounded['second']['tape'] == 'yz'
    assert bounded['cold'] == line['cold']
    # Reopened work orders re-verify membership, strip and live release state.
    assert reopen['first']['status'] == reopen['reopened']['status'] == 'issued'
    assert reopen['reopened']['tape'] == 'yz'
    assert reopen['drifted']['status'] == 'dispatch-scope'
    assert reopen['cold'] == line['cold']
    return {'line': line, 'bench': bench, 'ordinary': ordinary, 'drained': drained,
            'planned': planned, 'blocked': blocked, 'bounded': bounded, 'reopen': reopen}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
