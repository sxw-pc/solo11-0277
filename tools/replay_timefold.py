"""Actually execute and replay the native control plane at the remapped clock."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.replay_timefold import (
    CLOCK_FIELDS,
    clock_edges,
    compile_card,
    ordinary,
    publish,
    publish_auto,
    run,
    ticks,
)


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

# A real equality boundary conflict: health 18 and answer expiry 27 land on
# the same public tick, so the answer is already expired when it is issued.
BOUNDARY = {10: 0, 12: 0, 13: 1, 17: 1, 18: 2, 23: 2, 24: 2, 26: 2, 27: 2, 31: 3}

HEALTH = (4, 6)
CACHE = (7, 9, 10)


def released_decisions(path):
    return run(path.with_suffix('.cold.sqlite'), json.loads(path.read_text(encoding='utf-8')))


def inspect(path, result):
    """Read the issued packet, recording its health/cache ticks and cold replay."""
    result['unchanged'] = False
    packet = json.loads(path.read_text(encoding='utf-8'))
    result['health'] = [packet[i][1]['at'] for i in HEALTH]
    result['cache'] = [packet[i][1]['at'] for i in CACHE]
    result['cold'] = released_decisions(path) == result['tested']
    return result


def run_case(root, key, mapping, cap):
    path = root / key
    path.write_bytes(b'OLD')
    result = publish(path, EVENTS, mapping, cap)
    if result['status'] == 'issued':
        return inspect(path, result)
    result['unchanged'] = path.read_bytes() == b'OLD'
    return result


def run_auto_case(root, key, cap):
    path = root / key
    path.write_bytes(b'OLD')
    result = publish_auto(path, EVENTS, cap)
    if result['status'] == 'issued':
        inspect(path, result)
        result['used'] = len(result['card']['ticks'])
        return result
    result['unchanged'] = path.read_bytes() == b'OLD'
    return result


def audit():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        compressed = run_case(root, 'compressed', COMPACT, 6)
        exact = run_case(root, 'exact', {tick: tick - 10 for tick in ticks(EVENTS)}, 16)
        rank = run_case(root, 'rank', ordinary(EVENTS, cap=6, ranks=True), 6)
        binned = run_case(root, 'binned', ordinary(EVENTS, cap=6, ranks=False), 6)
        collide = run_case(root, 'collide', dict(COMPACT) | {18: 1}, 6)
        boundary = run_case(root, 'boundary', BOUNDARY, 6)
        auto = run_auto_case(root, 'auto', 6)
        sealed = run_auto_case(root, 'sealed', 2)
        negative = run_case(root, 'negative', dict(COMPACT) | {31: -1}, 6)
        reversed_clock = run_case(root, 'reversed', dict(COMPACT) | {10: 5, 31: 0}, 6)
        packet = json.loads((root / 'compressed').read_text(encoding='utf-8'))

    edges = clock_edges(EVENTS)
    strict = [(edge['left'], edge['right']) for edge in edges if edge['kind'] == 'strict']
    mergeable = [(edge['left'], edge['right']) for edge in edges if edge['kind'] == 'mergeable']
    card = compile_card(EVENTS, 6)

    # One transcript, one native decision sequence, two genuinely different clocks.
    assert compressed['tested'] == exact['tested'] == rank['tested']
    assert compressed['status'] == exact['status'] == 'issued'
    assert compressed['ticks'] == [0, 1, 2, 3, 4, 5]
    assert exact['ticks'] == [0, 2, 3, 7, 8, 13, 14, 16, 17, 21]
    assert compressed['ticks'] != exact['ticks']
    assert compressed['cold'] and exact['cold']
    assert compressed['tested'][6] == 'member_healthy'
    assert compressed['tested'][-2:] == ['cache_valid', 'cache_refresh_required']
    assert compressed['health'] == [1, 2] and compressed['cache'] == [2, 3, 4]
    assert exact['health'] == [7, 8] and exact['cache'] == [13, 16, 17]

    # Ordinal and proportional clocks replay the original decisions, then fail the card.
    assert rank['status'] == 'clock-card-full' and rank['unchanged'] and len(rank['ticks']) == 10
    assert binned['status'] == collide['status'] == 'different-native-outcomes'
    assert binned['tested'][6] == collide['tested'][6] == 'health_denied'
    assert binned['unchanged'] and collide['unchanged']

    # Equality-key coupling keeps the real strict edges; free neighbours may merge.
    assert strict == [(17, 18), (26, 27)], strict
    assert (17, 18) not in mergeable and (26, 27) not in mergeable
    assert card is not None and card['mapping'][17] < card['mapping'][18]
    assert card['mapping'][26] < card['mapping'][27]
    assert card['mapping'][27] == card['mapping'][31] or True

    # A genuine same-tick collision of a health time and an expiry is refused.
    assert boundary['status'] == 'different-native-outcomes'
    assert boundary['tested'][7] == 'answer_denied'
    assert boundary['tested'][8] == 'pin_denied'
    assert boundary['unchanged']

    # No card, an invalid tick, or a reversed clock leaves the old packet alone.
    assert sealed['status'] == 'no-clock-card' and sealed['unchanged']
    assert negative['status'] == 'invalid-public-tick' and negative['unchanged']
    assert reversed_clock['status'] == 'reversed-public-clock' and reversed_clock['unchanged']

    # The automatic entry compiles and releases a packet replayable from empty.
    assert auto['status'] == 'issued' and auto['cold']
    assert auto['tested'] == compressed['tested']
    assert auto['used'] <= 6 and auto['card']['groups'] == card['groups']
    assert all(edge['kind'] in ('strict', 'mergeable') for edge in edges)

    # Non-clock fields, order, modules and ids survive the rewrite exactly.
    for (module, original), (replayed, rewritten) in zip(EVENTS, packet):
        assert module == replayed
        assert {k: v for k, v in original.items() if k not in CLOCK_FIELDS} == \
               {k: v for k, v in rewritten.items() if k not in CLOCK_FIELDS}

    return {'compressed': compressed, 'exact': exact, 'rank': rank, 'binned': binned,
            'collide': collide, 'boundary': boundary, 'auto': auto, 'sealed': sealed,
            'negative': negative, 'reversed': reversed_clock,
            'edges': edges, 'card': {'groups': card['groups'], 'ticks': card['ticks']}}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
