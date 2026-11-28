"""Publish a re-timed native event transcript after comparing real replay outcomes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import MODULES
from .store import connect, replay


def ticks(events):
    return sorted({event[key] for _, event in events for key in ('at', 'expires') if key in event})


def remap(events, mapping):
    result = []
    for module, event in events:
        values = {key: mapping[value] if key in ('at', 'expires') else value
                  for key, value in event.items()}
        result.append([module, values])
    return result


def run(path, events):
    db = connect(path)
    try:
        decisions = [MODULES[module].run(db, event) for module, event in events]
    finally:
        db.close()
    assert replay(path)['verified']
    return [row['decision'] for row in decisions]


def publish(path, events, mapping, cap):
    path = Path(path)
    rewritten = remap(events, mapping)
    with TemporaryDirectory(dir=path.parent) as directory:
        sandbox = Path(directory)
        original = run(sandbox / 'original.sqlite', events)
        observed = run(sandbox / 'rewritten.sqlite', rewritten)
        used = ticks(rewritten)
        if original != observed:
            return {'status': 'different-native-outcomes', 'tested': observed, 'ticks': used}
        if len(used) > cap:
            return {'status': 'clock-card-full', 'tested': observed, 'ticks': used}
        temporary = sandbox / 'release.json'
        temporary.write_text(json.dumps(rewritten), encoding='utf-8')
        cold = json.loads(temporary.read_text(encoding='utf-8'))
        assert run(sandbox / 'cold.sqlite', cold) == original
        temporary.replace(path)
    return {'status': 'issued', 'tested': original, 'ticks': used}


def ordinary(events, *, cap, ranks):
    source = ticks(events)
    if ranks:
        return {tick: rank for rank, tick in enumerate(source)}
    first, last = source[0], source[-1]
    return {tick: (cap - 1) * (tick - first) // (last - first) for tick in source}
