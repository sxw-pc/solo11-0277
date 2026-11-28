from unittest import TestCase

from tools.watchdog_cycle import audit


class WatchdogCycleTest(TestCase):
    def test_actual_tape_replay(self):
        audit()
