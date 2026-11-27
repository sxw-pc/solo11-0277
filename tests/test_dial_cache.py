from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.dial_cache_order import run


class DialCacheTest(unittest.TestCase):
    def test_same_zone_coverage_does_not_imply_every_client_can_connect(self):
        with TemporaryDirectory() as root:
            out=run(Path(root)/'bench.sqlite')
        self.assertEqual(out['ordinary']['routes']['east']['y']['attempts'],[['b',False],['a',False]])
        self.assertEqual(out['ordinary']['status'],'routes-incomplete')
        self.assertEqual(out['carry']['routes']['east']['y']['address'],'10.0.0.3')
        self.assertEqual(out['fresh']['routes']['east']['y']['address'],'10.0.0.4')
        self.assertEqual(out['reverse']['routes']['west']['x'],
                         {'address':None,'attempts':[['d',False],['a',True]],'ticks':4})
        self.assertEqual(out['saved'],['carry','fresh'])
        self.assertEqual(out['cold']['fresh'],out['fresh'])
        self.assertEqual(out['after_drain']['status'],'endpoint-unpublished')
