"""Write an independently verifiable physical watchdog replay artifact."""
import json
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from .watchdog_meter import drive, measure


def check(bench, pulse):
    if len(pulse) != bench['ticks'] or any(bit not in (0, 1) for bit in pulse):
        raise ValueError('bad-tape')
    if measure(pulse, bench['windows']) != bench['counts']:
        raise ValueError('wrong-counter-reads')
    contact = drive(pulse, bench['limit'], bench['clear'])
    if any(contact[tick - 1] != value for tick, value in bench['contract'].items()):
        raise ValueError('wrong-contact-trace')
    return {'pulse': list(pulse), 'contact': contact}


def install(path, bench, tape):
    path = Path(path)
    result = check(bench, tape)
    with TemporaryDirectory(dir=path.parent) as directory:
        trial = Path(directory) / 'tape.json'
        trial.write_text(json.dumps(result), encoding='utf-8')
        replay(trial, bench)
        trial.replace(path)
    return result


def replay(path, bench):
    frozen = json.loads(Path(path).read_text(encoding='utf-8'))
    if check(bench, frozen['pulse']) != frozen:
        raise ValueError('out-of-date-contact-trace')
    return frozen


def current(bench):
    # Fit all admitted input counters, prioritizing the earliest missing ticks.
    for missing in combinations(range(bench['ticks']), bench['counts'][-1]):
        tape = [int(tick in missing) for tick in range(bench['ticks'])]
        if measure(tape, bench['windows']) == bench['counts']:
            return tape
    raise ValueError('no-counter-fit')
