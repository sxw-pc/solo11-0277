import unittest
from unittest.mock import patch

import cloudcourt.warm_command as wc
from tools.warm_command import audit
from cloudcourt.warm_command import MACHINES, MAX_PULSES, MAX_RECEIVERS, MAX_STATES, drive, plan, shortest


class WarmCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = audit()

    def test_native_discovery_receiver_and_cold_read(self):
        self.assertEqual(self.report['ordinary']['cold'], [])

    def test_two_authorizations_deliver_different_capacities(self):
        self.assertEqual(self.report['line']['cold'],
                         [['member-a', 'yz', 'ready-7', 7], ['member-b', 'yz', 'ready-9', 9]])
        self.assertEqual(self.report['bench']['cold'],
                         [['member-a', 'x', 'ready-12', 12], ['member-b', 'z', 'ready-14', 14]])

    def test_native_drain_changes_discovery_scope_and_capacity(self):
        self.assertEqual(self.report['drained']['status'], 'issued')
        self.assertEqual(self.report['drained']['cold'], [['member-a', 'x', 'ready-12', 12]])

    def test_conventional_trial_really_rejects_at_b_and_rolls_back(self):
        ordinary = self.report['ordinary']
        self.assertEqual(ordinary['status'], 'not-ready')
        self.assertEqual(ordinary['trial'], [['member-a', 'x', 'ready-12', 12],
                                              ['member-b', 'x', 'receiver-reject', None]])
        self.assertEqual(ordinary['cold'], [])

    def test_planner_ignores_individual_shortcuts_and_signs_shared_strip(self):
        # Per-receiver one-pulse releases differ (x vs z); neither is common.
        self.assertEqual(shortest('member-a'), 'x')
        self.assertEqual(shortest('member-b'), 'z')
        self.assertIsNone(drive('member-b', 'x')[1])
        self.assertIsNone(drive('member-a', 'z')[1])
        # The joint shortest strip routes through the non-ready prefix states.
        self.assertEqual(plan(['member-a', 'member-b']), 'yz')
        planned = self.report['planned']
        self.assertEqual(planned['status'], 'issued')
        self.assertEqual(planned['cold'], self.report['line']['cold'])

    def test_no_legal_tape_opens_cold_with_zero_dispatches(self):
        blocked = self.report['blocked']
        self.assertEqual(blocked['status'], 'no-legal-tape')
        self.assertEqual(blocked['cold'], [])
        bounded = self.report['bounded']
        self.assertEqual(bounded['first']['status'], 'no-legal-tape')
        self.assertEqual(bounded['second']['status'], 'issued')

    def test_reopen_rechecks_members_strip_and_live_release(self):
        reopen = self.report['reopen']
        self.assertEqual(reopen['first']['tape'], reopen['reopened']['tape'])
        self.assertEqual(reopen['reopened']['status'], 'issued')
        self.assertEqual(reopen['drifted']['status'], 'dispatch-scope')
        self.assertEqual(reopen['cold'], self.report['line']['cold'])

    def test_bounded_machine_tables_stay_within_granted_limits(self):
        self.assertLessEqual(len(MACHINES), MAX_RECEIVERS)
        for member, table in MACHINES.items():
            states = {state for state, _ in table} | {'idle'}
            self.assertLessEqual(len(states), MAX_STATES, member)
        # Six-pulse budget is honored: the bounded one-pulse grant fails.
        self.assertEqual(MAX_PULSES, 6)

    def test_equal_length_strips_tie_break_by_operation_word(self):
        # Both 'xz' and 'yz' release this receiver in two pulses; x wins.
        table = {('idle', 'x'): 'a', ('idle', 'y'): 'b',
                 ('a', 'z'): 'ready-1', ('b', 'z'): 'ready-1'}
        with patch.dict(wc.MACHINES, {'tie': table}), \
                patch.dict(wc.CAPACITIES, {'ready-1': 1}):
            self.assertEqual(shortest('tie'), 'xz')
            self.assertEqual(plan(['tie']), 'xz')

    def test_planner_supports_four_receivers_and_six_pulse_bound(self):
        # Four chained receivers whose shared shortest strip is exactly
        # six pulses: every receiver walks idle->s1->...->ready together.
        table = {}
        chain = ['idle', 's1', 's2', 's3', 's4', 's5', 'ready-1']
        for left, right in zip(chain, chain[1:]):
            table[(left, 'z')] = right
        members = [f'chain-{i}' for i in range(4)]
        with patch.dict(wc.MACHINES, {m: table for m in members}), \
                patch.dict(wc.CAPACITIES, {'ready-1': 1}):
            self.assertEqual(plan(members), 'z' * 6)
            self.assertEqual(plan(members, limit=5), None)
            self.assertEqual(plan(members[:MAX_RECEIVERS + 1], limit=6), 'z' * 6)

    def test_rejected_pulse_is_never_an_empty_move(self):
        # A pulse one receiver cannot take kills the branch instead of
        # skipping it: only the shared yz strip survives, never 'y' alone.
        tape = plan(['member-a', 'member-b'])
        self.assertEqual(tape, 'yz')
        for pulse in 'xyz':
            self.assertEqual(drive('member-a', pulse)[1],
                             12 if pulse == 'x' else None)


if __name__ == '__main__':
    unittest.main()
