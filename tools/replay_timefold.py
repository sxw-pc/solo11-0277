"""Actually execute and replay the native control plane at the remapped clock."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.replay_timefold import ordinary, publish, ticks


def event(module, op, number, **payload):
    return [module, dict(payload, op=op, event_id=f'q{number}')]


EVENTS = [
    event('identity', 'owner', 1, id='o', name='relay', tenant='lab', owner='crew', generation=1, at=10, expires=31),
    event('identity', 'service', 2, id='s', name='relay', uid='svc', tenant='lab', generation=1, port=8080, at=12),
    event('endpoint', 'slice', 3, id='sl', service='relay', service_uid='svc', generation=1),
    event('endpoint', 'member', 4, id='m', slice='sl', service='relay', pod_uid='pod', address='192.0.2.5', port=8080, at=13),
    event('endpoint', 'health', 5, id='h1', member='m', pod_uid='pod', healthy=True, at=17),
    event('endpoint', 'publish', 6, member='m'),
    event('endpoint', 'health', 7, id='h2', member='m', pod_uid='pod', healthy=True, at=18),
    event('resolver', 'answer', 8, id='answer', service='relay', at=23, expires=27),
    event('resolver', 'pin', 9, id='pin', answer='answer', client='lab', at=24),
    event('resolver', 'lookup', 10, id='l1', pin='pin', client='lab', at=26),
    event('resolver', 'lookup', 11, id='l2', pin='pin', client='lab', at=27),
]
COMPACT = {10: 0, 12: 0, 13: 1, 17: 1, 18: 2, 23: 2, 24: 2, 26: 3, 27: 4, 31: 5}


def run_case(root, key, mapping, cap):
    path = root / key
    path.write_bytes(b'OLD')
    result = publish(path, EVENTS, mapping, cap)
    if result['status'] != 'issued':
        result['unchanged'] = path.read_bytes() == b'OLD'
    else:
        packet = json.loads(path.read_text(encoding='utf-8'))
        result['health'] = [packet[i][1]['at'] for i in (4, 6)]
        result['cache'] = [packet[i][1]['at'] for i in (7, 9, 10)]
    return result


def audit():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        compressed = run_case(root, 'compressed', COMPACT, 6)
        exact = run_case(root, 'exact', {tick: tick - 10 for tick in ticks(EVENTS)}, 16)
        rank = run_case(root, 'rank', ordinary(EVENTS, cap=6, ranks=True), 6)
        binned = run_case(root, 'binned', ordinary(EVENTS, cap=6, ranks=False), 6)
        collide = run_case(root, 'collide', dict(COMPACT) | {18: 1}, 6)
    assert compressed['tested'] == exact['tested'] == rank['tested']
    assert compressed['tested'][6] == 'member_healthy'
    assert compressed['tested'][-2:] == ['cache_valid', 'cache_refresh_required']
    assert compressed['health'] == [1, 2] and compressed['cache'] == [2, 3, 4]
    assert exact['health'] == [7, 8] and exact['cache'] == [13, 16, 17]
    assert rank['status'] == 'clock-card-full' and rank['unchanged'] and len(rank['ticks']) == 10
    assert binned['status'] == collide['status'] == 'different-native-outcomes'
    assert binned['tested'][6] == collide['tested'][6] == 'health_denied'
    assert binned['unchanged'] and collide['unchanged']
    return {'compressed': compressed, 'exact': exact, 'rank': rank, 'binned': binned, 'collide': collide}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
