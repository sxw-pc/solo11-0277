from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.deferred_boot import audit


class DeferredBootTest(unittest.TestCase):
    def test_live_service_reads_are_bound_to_real_boot_material(self):
        with TemporaryDirectory() as tmp:
            audit(Path(tmp))
