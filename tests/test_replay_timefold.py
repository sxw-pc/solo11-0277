from unittest import TestCase

from tools.replay_timefold import audit


class ReplayTimefoldTest(TestCase):
    def test_native_decisions_survive_the_clock_card(self):
        audit()
