"""Publish a re-timed native event transcript after comparing real replay outcomes.

A clock card is a non-negative, non-decreasing relabelling of the native
``at``/``expires`` values.  Every occurrence of one native value maps to the
same public tick, so an event time and an expiry that originally coincide keep
coinciding.  Only clock fields are rewritten; event ids, order, module names
and every other payload field are copied verbatim.

``compile_card`` is the automatic card compiler.  It executes the *whole*
transcript at each candidate grouping; it never handles one observation in
isolation.  Groupings with fewer public ticks are tried first, so a short
clock receives the smallest card that still reproduces every native decision,
including the refusals that really happened.  ``publish_auto`` compiles and
publishes in one step and leaves an old packet untouched when no card fits.
"""
import itertools
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import MODULES
from .store import connect, replay

CLOCK_FIELDS = ('at', 'expires')

# A single card may carry at most this many input events and native values.
MAX_EVENTS = 16
MAX_NATIVE_TICKS = 14

# Only the event shapes shown by the native transcript are card-eligible.
EVENT_TYPES = {
    'identity': frozenset({'owner', 'service'}),
    'endpoint': frozenset({'slice', 'member', 'health', 'publish'}),
    'resolver': frozenset({'answer', 'pin', 'lookup'}),
}


def ticks(events):
    """Distinct native clock values, ascending, in first-appearance order."""
    return sorted({event[key] for _, event in events for key in CLOCK_FIELDS if key in event})


def remap(events, mapping):
    """Rewrite only clock fields; ids, order, modules and payloads are untouched."""
    result = []
    for module, event in events:
        values = {key: mapping[value] if key in CLOCK_FIELDS else value
                  for key, value in event.items()}
        result.append([module, values])
    return result


def transcript_problem(events):
    """Return why a transcript cannot be put on a card, or None."""
    if len(events) > MAX_EVENTS:
        return 'too-many-events'
    if len(ticks(events)) > MAX_NATIVE_TICKS:
        return 'too-many-native-ticks'
    for module, event in events:
        allowed = EVENT_TYPES.get(module)
        if allowed is None or event.get('op') not in allowed:
            return 'unsupported-event'
        if not isinstance(event.get('event_id'), str):
            return 'unsupported-event'
    return None


def card_problem(events, mapping):
    """Validate a card: every native value present, public ticks non-negative and ordered."""
    source = ticks(events)
    for tick in source:
        if tick not in mapping:
            return 'missing-native-tick'
        public = mapping[tick]
        if isinstance(public, bool) or not isinstance(public, int) or public < 0:
            return 'invalid-public-tick'
    ordered = [mapping[tick] for tick in source]
    if any(left > right for left, right in zip(ordered, ordered[1:])):
        return 'reversed-public-clock'
    return None


def execute(events):
    """Run a transcript in a fresh in-memory database and return full decisions."""
    db = connect(':memory:')
    try:
        return [MODULES[module].run(db, event) for module, event in events]
    finally:
        db.close()


def run(path, events):
    """Execute a transcript from an empty database and verify its own replay."""
    db = connect(path)
    try:
        decisions = [MODULES[module].run(db, event) for module, event in events]
    finally:
        db.close()
    assert replay(path)['verified']
    return [row['decision'] for row in decisions]


def clock_edges(events):
    """Classify each adjacent native boundary by whole-transcript replay.

    A ``strict`` boundary cannot share a public tick without changing at least
    one native decision; a ``mergeable`` boundary can.  The classification
    always executes the complete transcript, so equal-key coupling is kept.
    """
    if transcript_problem(events):
        return []
    source = ticks(events)
    baseline = execute(events)
    edges = []
    for position, (left, right) in enumerate(zip(source, source[1:])):
        mapping = {tick: index if index <= position else index - 1
                   for index, tick in enumerate(source)}
        kind = 'mergeable' if execute(remap(events, mapping)) == baseline else 'strict'
        edges.append({'left': left, 'right': right, 'kind': kind})
    return edges


def compile_card(events, cap):
    """Find the smallest safe clock card using at most ``cap`` public ticks.

    Returns ``{'mapping', 'groups', 'ticks', 'strict'}`` or ``None`` when the
    transcript violates the card format or no grouping fits the capacity.
    """
    if transcript_problem(events):
        return None
    source = ticks(events)
    if not source:
        return {'mapping': {}, 'groups': [], 'ticks': [], 'strict': []}
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        return None
    baseline = execute(events)
    for group_count in range(1, min(cap, len(source)) + 1):
        for cuts in itertools.combinations(range(1, len(source)), group_count - 1):
            bounds = (0,) + cuts + (len(source),)
            groups = [source[bounds[index]:bounds[index + 1]]
                      for index in range(group_count)]
            mapping = {tick: index for index, group in enumerate(groups) for tick in group}
            if execute(remap(events, mapping)) == baseline:
                return {'mapping': mapping, 'groups': groups,
                        'ticks': list(range(group_count)),
                        'strict': clock_edges(events)}
    return None


def publish(path, events, mapping, cap):
    """Rewrite, execute and cold-replay a transcript; replace the old packet only on success."""
    path = Path(path)
    problem = transcript_problem(events) or card_problem(events, mapping)
    if problem:
        return {'status': problem, 'tested': [], 'ticks': []}
    rewritten = remap(events, mapping)
    used = ticks(rewritten)
    with TemporaryDirectory(dir=path.parent) as directory:
        sandbox = Path(directory)
        original = run(sandbox / 'original.sqlite', events)
        observed = run(sandbox / 'rewritten.sqlite', rewritten)
        if original != observed:
            return {'status': 'different-native-outcomes', 'tested': observed, 'ticks': used}
        if len(used) > cap:
            return {'status': 'clock-card-full', 'tested': observed, 'ticks': used}
        temporary = sandbox / 'release.json'
        temporary.write_text(json.dumps(rewritten), encoding='utf-8')
        cold = json.loads(temporary.read_text(encoding='utf-8'))
        if run(sandbox / 'cold.sqlite', cold) != original:
            return {'status': 'cold-replay-mismatch', 'tested': observed, 'ticks': used}
        temporary.replace(path)
    return {'status': 'issued', 'tested': original, 'ticks': used}


def publish_auto(path, events, cap):
    """Automatic card entry point: compile the smallest card, then publish it."""
    card = compile_card(events, cap)
    if card is None:
        return {'status': 'no-clock-card', 'tested': [], 'ticks': []}
    result = publish(path, events, card['mapping'], cap)
    result['card'] = {'mapping': card['mapping'], 'groups': card['groups'],
                      'ticks': card['ticks'], 'strict': card['strict']}
    return result


def ordinary(events, *, cap, ranks):
    source = ticks(events)
    if ranks:
        return {tick: rank for rank, tick in enumerate(source)}
    first, last = source[0], source[-1]
    return {tick: (cap - 1) * (tick - first) // (last - first) for tick in source}
