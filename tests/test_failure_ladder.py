import unittest
from tools.failure_ladder import audit


class FailureLadderTests(unittest.TestCase):
    def test_native_masking_and_certification(self):
        self.assertEqual(audit()['workshop']['cold'][1][-1], 'answer_issued')
