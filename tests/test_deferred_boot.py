from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cloudcourt.deferred_boot import boot, plan, verify
from cloudcourt.store import connect
from tools.deferred_boot import audit, prepare


class DeferredBootTest(unittest.TestCase):
    def test_live_service_reads_are_bound_to_real_boot_material(self):
        with TemporaryDirectory() as tmp:
            audit(Path(tmp))


class PlannerTest(unittest.TestCase):
    def test_core_and_edge_plans_come_from_the_same_input(self):
        self.assertEqual(plan(permitted='abm',media=1),[('m','medium'),('a','live'),('b','live')])
        self.assertEqual(plan(permitted='ab',media=2),[('a','medium'),('b','medium'),('m','live')])

    def test_no_plan_when_authorization_cannot_cover_the_ring(self):
        self.assertIsNone(plan(permitted='ab',media=1))
        self.assertIsNone(plan(permitted='',media=0))
        self.assertIsNone(plan(permitted='a',media=3))

    def test_envelope_is_limited_to_six_processes_and_three_dependencies(self):
        seven={f'p{i}':() for i in range(7)}
        with self.assertRaises(ValueError):
            plan(permitted='',media=0,needs=seven,medium={})
        four_deps={'a':('b','c','d','e'),'b':(),'c':(),'d':(),'e':()}
        with self.assertRaises(ValueError):
            plan(permitted='',media=0,needs=four_deps,medium={})

    def test_every_medium_is_bound_to_complete_named_content(self):
        needs={'a':('b',),'b':()}
        with self.assertRaises(ValueError):
            plan(permitted='a',media=1,needs=needs,medium={'ghost':{'b':1}})
        with self.assertRaises(ValueError):
            plan(permitted='a',media=1,needs=needs,medium={'a':{'c':1}})
        with self.assertRaises(ValueError):
            plan(permitted='a',media=1,needs=needs,medium={'a':{}})

    def test_tampered_receipts_fail_verification(self):
        with TemporaryDirectory() as tmp:
            with closing(connect(Path(tmp)/'core.sqlite')) as db:
                prepare(db)
                self.assertEqual(boot(db,permitted='abm',media=1)['status'],'booted')
                self.assertTrue(verify(db,permitted='abm',media=1)['verified'])
                db.execute("UPDATE boot_receipts SET word=word+1 WHERE name='m'")
                self.assertIn('m:medium-word-mismatch',verify(db,permitted='abm',media=1)['problems'])
                db.execute("UPDATE boot_receipts SET word=word-1 WHERE name='m'")
                db.execute("UPDATE boot_receipts SET word=word+1 WHERE name='a'")
                self.assertIn('a:live-word-mismatch',verify(db,permitted='abm',media=1)['problems'])
                db.execute("UPDATE boot_receipts SET word=word-1 WHERE name='a'")
                db.execute("DELETE FROM answer_sets WHERE id='a-m-6'")
                check=verify(db,permitted='abm',media=1)
                self.assertIn('a:native-answer-missing',check['problems'])
                self.assertFalse(check['verified'])
