"""Write an independently verifiable physical watchdog replay artifact."""
import json
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from .watchdog_meter import drive, measure

MAX_TICKS = 20
MAX_WINDOWS = 8
MAX_CLEARANCES = 2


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


def solve(bench):
    # Recover one physical tape from the counter ledger and the authorized
    # replay contacts, trying the lowest missing ticks first. The walk applies
    # the bench's real per-tick order: streak, latch, then authorized reset.
    ticks = bench['ticks']
    windows = bench['windows']
    counts = bench['counts']
    limit = bench['limit']
    clear = set(bench['clear'])
    contract = bench['contract']
    if ticks > MAX_TICKS or len(windows) > MAX_WINDOWS or len(clear) > MAX_CLEARANCES:
        raise ValueError('bench-too-large')
    if len(counts) != len(windows) or any(
            not 0 <= first < last <= ticks or not 0 <= count <= last - first
            for (first, last), count in zip(windows, counts)):
        raise ValueError('bad-ledger')
    if any(tick < 1 or tick > ticks or value not in (0, 1)
           for tick, value in contract.items()):
        raise ValueError('bad-contract')
    tape = [0] * ticks
    reads = [0] * len(windows)

    def fits(index, missing):
        for window, (first, last) in enumerate(windows):
            if first <= index < last:
                read = reads[window] + missing
                if read > counts[window] or read + last - index - 1 < counts[window]:
                    return False
        return True

    def walk(index, streak, held):
        if index == ticks:
            return True
        for missing in (1, 0):
            if not fits(index, missing):
                continue
            next_streak = streak + 1 if missing else 0
            next_held = held or next_streak >= limit
            if index + 1 in clear and not missing:
                next_held = False
            output = int(not next_held)
            if contract.get(index + 1, output) != output:
                continue
            tape[index] = missing
            for window, (first, last) in enumerate(windows):
                if first <= index < last:
                    reads[window] += missing
            if walk(index + 1, next_streak, next_held):
                return True
            for window, (first, last) in enumerate(windows):
                if first <= index < last:
                    reads[window] -= missing
        return False

    if walk(0, 0, False):
        return tape
    raise ValueError('no-fitting-tape')


def issue(path, bench):
    # New entry: recover the tape from the counter ledger and the authorized
    # replay contacts, then face the same physical acceptance and cold-start
    # confirmation as a hand-filed tape before the old tape is replaced.
    return install(path, bench, solve(bench))
