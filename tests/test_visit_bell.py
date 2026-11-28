import unittest
from tools.visit_bell import audit


class VisitBellTests(unittest.TestCase):
    def test_native_published_targets_and_cold_pulses(self):
        self.assertEqual(audit()['ordinary']['cold']['pulses'], [])
