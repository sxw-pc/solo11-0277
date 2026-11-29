import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from cloudcourt.failure_ladder import (EXPECTED, apply, current, prepare, read,
                                       reopen, validate, verify, work_order)
from cloudcourt.store import connect
from tools.failure_ladder import audit, example


class FailureLadderTests(unittest.TestCase):
    def test_native_masking_and_certification(self):
        self.assertEqual(audit()['workshop']['cold'][1][-1], 'answer_issued')

    def test_authorised_cold_reads_really_differ(self):
        result = audit()
        self.assertEqual(result['history']['cold'],
                         [[11, 'observe', 'no_healthy_endpoints'], [13, 'observe', 'answer_denied']])
        self.assertEqual(result['workshop']['cold'],
                         [[13, 'long', 'no_healthy_endpoints'], [14, 'members', 'answer_issued']])
        self.assertNotEqual(result['history']['cold'], result['workshop']['cold'])

    def test_ordinary_short_coupon_still_rolls_back(self):
        result = audit()
        self.assertEqual(result['ordinary']['status'], 'wrong-cause-witness')
        self.assertEqual(result['ordinary']['cold'], [])
        self.assertEqual(result['ordinary']['trials'],
                         [[13, 'short', 'no_healthy_endpoints'], [14, 'members', 'answer_denied']])

    def test_altered_native_deadline_blocks_old_hypothesis(self):
        result = audit()
        self.assertEqual(result['extended']['status'], 'wrong-cause-witness')
        self.assertEqual(result['extended']['cold'], [])
        self.assertEqual(result['extended']['trials'],
                         [[11, 'observe', 'no_healthy_endpoints'], [13, 'observe', 'no_healthy_endpoints']])

    def test_failed_order_rolls_back_and_leaves_zero_receipts(self):
        result = audit()
        self.assertEqual(result['rollback']['status'], 'wrong-cause-witness')
        self.assertEqual(result['rollback']['cold'], [])
        # A real second-step answer was observed but the chain is still refused.
        self.assertEqual(result['rollback']['trials'][-1][-1], 'answer_issued')

    def test_repeated_work_order_reopens_and_verifies_identity(self):
        result = audit()
        self.assertEqual(result['repeat']['status'], 'reopened')
        self.assertTrue(result['repeat']['reopened'])
        self.assertTrue(result['repeat']['verified'])
        self.assertEqual(result['repeat']['trials'], result['workshop']['cold'])

    def test_bounds_at_most_six_actions_and_four_ticks(self):
        self.assertEqual(validate([(1, 'observe')] * 6), [(1, 'observe')] * 6)
        with self.assertRaises(Exception):
            validate([(tick, 'observe') for tick in range(1, 6)])
        with self.assertRaises(Exception):
            validate([(1, 'observe')] * 7)

    def test_repair_artifacts_are_single_use(self):
        for duplicated in ([(13, 'long'), (14, 'long')], [(13, 'members'), (14, 'members')]):
            with self.assertRaises(Exception) as caught:
                validate(duplicated, 'workshop')
            self.assertEqual(str(caught.exception), 'repair-artifact-reused')

    def test_calendar_rejects_repairs_and_repair_needs_both(self):
        with self.assertRaises(Exception) as caught:
            validate([(11, 'observe'), (13, 'long')], 'calendar')
        self.assertEqual(str(caught.exception), 'calendar-read-only')
        with self.assertRaises(Exception) as caught:
            validate([(13, 'long'), (14, 'observe')], 'workshop')
        self.assertEqual(str(caught.exception), 'repair-scope')

    def test_contract_needs_full_replayable_chain(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'chain.sqlite'
            db = connect(path)
            prepare(db)
            result = work_order(db, [(13, 'long'), (14, 'members')],
                                ('no_healthy_endpoints',), 'workshop')
            db.close()
            self.assertEqual(result['status'], 'incomplete-diagnosis-chain')
            self.assertEqual(result['trials'], [])
            cold = connect(path)
            self.assertEqual(read(cold), [])
            cold.close()

    def test_duplicate_action_not_persisted_on_failure(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'dup.sqlite'
            db = connect(path)
            prepare(db)
            result = work_order(db, [(13, 'long'), (14, 'members')],
                                ('no_healthy_endpoints', 'no_healthy_endpoints'), 'workshop')
            db.close()
            self.assertEqual(result['status'], 'wrong-cause-witness')
            self.assertEqual(result['trials'][-1][-1], 'answer_issued')
            cold = connect(path)
            self.assertEqual(read(cold), [])
            # The sandbox repairs were backed out with the failed transaction.
            self.assertEqual(cold.execute("SELECT COUNT(*) FROM service_owners WHERE generation=2").fetchone()[0], 0)
            self.assertEqual(cold.execute("SELECT COUNT(*) FROM health_receipts WHERE id='good-member-a'").fetchone()[0], 0)
            cold.close()

    def test_verify_detects_altered_receipt(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'verify.sqlite'
            db = connect(path)
            prepare(db)
            work_order(db, [(13, 'long'), (14, 'members')], EXPECTED['workshop'], 'workshop')
            self.assertTrue(verify(db, [(13, 'long'), (14, 'members')])['verified'])
            db.execute("UPDATE diagnosis SET operation='short' WHERE tick=13")
            check = verify(db, [(13, 'long'), (14, 'members')])
            self.assertFalse(check['verified'])
            self.assertIn('operation', {item['reason'] for item in check['mismatch']})
            db.close()

    def test_sandbox_repair_persists_across_connection(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'persist.sqlite'
            db = connect(path)
            prepare(db)
            result = work_order(db, [(13, 'long'), (14, 'members')], EXPECTED['workshop'], 'workshop')
            db.close()
            cold = connect(path)
            self.assertEqual(read(cold), [[13, 'long', 'no_healthy_endpoints'],
                                          [14, 'members', 'answer_issued']])
            self.assertEqual(cold.execute("SELECT generation, expires FROM service_owners WHERE status='active'").fetchone()[:], (2, 20))
            self.assertEqual(cold.execute("SELECT COUNT(*) FROM endpoint_members WHERE status='published'").fetchone()[0], 2)
            cold.close()
            self.assertEqual(result['status'], 'issued')


if __name__ == '__main__':
    unittest.main()
