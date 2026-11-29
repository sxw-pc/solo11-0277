from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cloudcourt.watchdog_cycle import install, issue, replay, solve
from cloudcourt.watchdog_meter import drive, measure
from tools.watchdog_cycle import BASE, LIVE, STARVED, TAPE, TRIP, audit


class WatchdogCycleTest(TestCase):
    def test_actual_tape_replay(self):
        audit()

    def test_solver_recovers_each_authorized_tape(self):
        self.assertEqual(solve(dict(BASE, contract=LIVE)), [1, 0, 1, 0, 1, 0])
        self.assertEqual(solve(dict(BASE, contract=TRIP)), TAPE)

    def test_solver_replays_physical_rules_instead_of_painting_states(self):
        trip = dict(BASE, contract=TRIP)
        tape = solve(trip)
        self.assertEqual(measure(tape, trip['windows']), [2, 2, 3])
        self.assertEqual(drive(tape, trip['limit'], trip['clear']), [1, 1, 0, 0, 0, 1])

    def test_reset_tick_without_pulse_cannot_restore_power(self):
        self.assertEqual(measure(STARVED, BASE['windows']), [2, 2, 3])
        self.assertEqual(drive(STARVED, BASE['limit'], BASE['clear']), [1, 1, 0, 0, 0, 0])

    def test_unsatisfiable_ledger_is_refused(self):
        with self.assertRaises(ValueError):
            solve(dict(BASE, contract=TRIP, counts=[2, 2, 4]))

    def test_oversized_bench_is_refused(self):
        benches = [dict(BASE, ticks=21, contract=LIVE),
                   dict(BASE, windows=BASE['windows'] * 3,
                        counts=BASE['counts'] * 3, contract=LIVE),
                   dict(BASE, clear=[2, 4, 6], contract=LIVE)]
        for bench in benches:
            with self.subTest(bench=bench):
                with self.assertRaises(ValueError):
                    solve(bench)

    def test_failed_delivery_keeps_old_tape(self):
        trip = dict(BASE, contract=TRIP)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'tape.json'
            path.write_bytes(b'OLD')
            with self.assertRaises(ValueError):
                install(path, trip, STARVED)
            self.assertEqual(path.read_bytes(), b'OLD')
            with self.assertRaises(ValueError):
                issue(path, dict(trip, counts=[2, 2, 4]))
            self.assertEqual(path.read_bytes(), b'OLD')

    def test_repeated_cold_start_reverifies_artifact(self):
        trip = dict(BASE, contract=TRIP)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'tape.json'
            result = issue(path, trip)
            self.assertEqual(result, {'pulse': TAPE, 'contact': [1, 1, 0, 0, 0, 1]})
            self.assertEqual(replay(path, trip), result)
            self.assertEqual(replay(path, trip), result)
