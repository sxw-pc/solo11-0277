import unittest

from cloudcourt.visit_bell import MAX_TICKS, MAX_VISITS, plan


def ticket(name, options):
    return (name, options, (0, 0))


class PlannerTests(unittest.TestCase):
    def test_fewest_pulses_wins_over_latest_slot(self):
        visits = {
            'a': ticket('member-a', {1: 'x', 2: 'x', 3: 'y'}),
            'b': ticket('member-b', {2: 'x', 3: 'y'}),
            'c': ticket('member-a', {4: 'x', 5: 'y'}),
            'd': ticket('member-b', {5: 'y'}),
        }
        self.assertEqual(plan(visits), ((2, 'x', 'ab'), (5, 'y', 'cd')))
        self.assertIsNone(plan(visits, 1))

    def test_ties_choose_stably_by_tick_then_gear(self):
        visits = {
            'p': ticket('member-a', {2: 'x', 1: 'x'}),
            'q': ticket('member-b', {2: 'x', 1: 'x'}),
        }
        # Both slots give a single merged pulse; the earlier tick is chosen,
        # and repeated planning is deterministic.
        self.assertEqual(plan(visits), ((1, 'x', 'pq'),))
        self.assertEqual(plan(visits), plan(visits))

    def test_return_channel_needs_a_real_prior_x(self):
        visits = {'p': ticket('member-a', {1: 'x'}),
                  'c': ticket('member-a', {5: 'y'})}
        self.assertEqual(plan(visits), ((1, 'x', 'p'), (5, 'y', 'c')))
        # Without any real x wake the back-route ticket cannot be read.
        self.assertIsNone(plan({'c': ticket('member-a', {5: 'y'})}))

    def test_never_moves_a_ticket_off_its_granted_gear(self):
        # Only slot is x at tick 2; a merged plan must not invent a y slot.
        visits = {'a': ticket('member-a', {2: 'x'}),
                  'b': ticket('member-b', {2: 'x'})}
        self.assertEqual(plan(visits), ((2, 'x', 'ab'),))

    def test_respects_ticket_and_tick_bounds(self):
        eight = {f'{i}': ticket('member-a', {1: 'x'}) for i in range(MAX_VISITS)}
        self.assertEqual(plan(eight), ((1, 'x', '01234567'),))
        nine = {f'{i}': ticket('member-a', {1: 'x'}) for i in range(MAX_VISITS + 1)}
        self.assertIsNone(plan(nine))
        self.assertIsNone(plan({'ab': ticket('member-a', {1: 'x'})}))

        wide = {'a': ticket('member-a', {tick: 'x' for tick in range(1, MAX_TICKS + 1)})}
        self.assertEqual(plan(wide), ((1, 'x', 'a'),))
        too_wide = {'a': ticket('member-a', {tick: 'x' for tick in range(1, MAX_TICKS + 2)})}
        self.assertIsNone(plan(too_wide))


if __name__ == '__main__':
    unittest.main()
