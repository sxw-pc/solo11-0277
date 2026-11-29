import unittest
from tools.visit_bell import audit


class VisitBellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = audit()

    def test_native_published_targets_and_cold_pulses(self):
        self.assertEqual(self.result['ordinary']['cold']['pulses'], [])

    def test_two_authorizations_differ_in_readings_and_pulse_count(self):
        saving, bench = self.result['saving'], self.result['bench']
        self.assertEqual(saving['status'], bench['status'], 'issued')
        self.assertEqual(len(saving['cold']['pulses']), 2)
        self.assertEqual(len(bench['cold']['pulses']), 4)
        self.assertEqual(saving['cold']['pulses'], [[2, 'x'], [5, 'y']])
        self.assertEqual(bench['cold']['pulses'], [[1, 'x'], [3, 'y'], [4, 'x'], [5, 'y']])
        self.assertEqual([row[3] for row in saving['cold']['visits']], [12, 22, 33, 43])
        self.assertEqual([row[3] for row in bench['cold']['visits']], [12, 23, 32, 43])

    def test_conventional_refusal_repeats_and_ships_nothing(self):
        rerun = self.result['rerun_ordinary']
        self.assertEqual(rerun['first'], 'return-channel-unarmed')
        self.assertEqual(rerun['second'], 'return-channel-unarmed')
        self.assertEqual(rerun['cold'], {'pulses': [], 'visits': []})

    def test_native_drain_removes_target_before_any_read(self):
        self.assertEqual(self.result['drained']['status'], 'target-drained')
        self.assertEqual(self.result['drained']['cold'], {'pulses': [], 'visits': []})

    def test_no_compliant_combination_delivers_nothing(self):
        self.assertIsNone(self.result['no_fit'])
        self.assertEqual(self.result['ordinary']['cold'], {'pulses': [], 'visits': []})
        self.assertEqual(self.result['drained']['cold'], {'pulses': [], 'visits': []})

    def test_reopen_reviews_all_four_receipts_by_native_target_and_gear(self):
        for review in (self.result['saving_review'], self.result['bench_review']):
            self.assertEqual(review['audited'], 4)
            self.assertEqual(review['problems'], [])


if __name__ == '__main__':
    unittest.main()
