"""Non-destructive reads of a synthetic watchdog tape at two overlapping counters."""


def measure(tape, windows):
    return [sum(tape[first:last]) for first, last in windows]


def drive(tape, limit, clear):
    streak = 0
    held = False
    output = []
    for tick, missing in enumerate(tape, 1):
        streak = streak + 1 if missing else 0
        if streak >= limit:
            held = True
        if tick in clear and not missing:
            held = False
        output.append(int(not held))
    return output
