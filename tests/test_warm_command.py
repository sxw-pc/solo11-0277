import unittest
from tools.warm_command import audit


class WarmCommandTests(unittest.TestCase):
    def test_native_discovery_receiver_and_cold_read(self):
        self.assertEqual(audit()['ordinary']['cold'], [])
