import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from cloudcourt import dial_cache, endpoint, resolver
from cloudcourt.store import connect, one, replay
from tools.dial_cache_order import prepare, run


class SignedAnswerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'bench.sqlite'
        self.db = connect(str(self.path))
        prepare(self.db)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def authorize(self, contract, **extra):
        payload = {'event_id': f'auth-{contract}', 'op': 'authorize', 'contract': contract,
                   'at': 10, 'expires': 100, **extra}
        return dial_cache.run(self.db, payload)

    def issue(self, contract, at=10, expires=100, event=None):
        return dial_cache.run(self.db, {'event_id': event or f'issue-{contract}', 'op': 'issue',
                                        'contract': contract, 'answer': f'{contract}-answer',
                                        'at': at, 'expires': expires})

    def readback(self, contract, at=12, tag='read'):
        return resolver.run(self.db, {'event_id': f'{tag}-{contract}', 'op': 'signed',
                                      'contract': contract, 'at': at})

    def publish_member(self, letter, address, at=7):
        member, pod = f'member-{letter}', f'pod-{letter}'
        endpoint.run(self.db, {'event_id': f'add-{letter}', 'op': 'member', 'id': member,
                               'slice': 'slice-a', 'service': 'checkout', 'pod_uid': pod,
                               'address': address, 'port': 8080, 'at': at})
        endpoint.run(self.db, {'event_id': f'up-{letter}', 'op': 'health', 'id': f'health-{letter}',
                               'member': member, 'pod_uid': pod, 'at': at + 1, 'healthy': True})
        endpoint.run(self.db, {'event_id': f'pub-{letter}', 'op': 'publish', 'member': member})

    def test_fresh_contract_signs_a_d_and_east_y_lands_on_plain_west(self):
        self.assertEqual(self.authorize('fresh')['decision'], 'contract_authorized')
        signed = self.issue('fresh')
        self.assertEqual(signed['decision'], 'answer_signed')
        self.assertEqual(signed['order'], ['a', 'd'])
        self.assertEqual(signed['addresses'], ['10.0.0.1', '10.0.0.4'])
        self.assertEqual(signed['routes']['east']['y'],
                         {'address': '10.0.0.4', 'attempts': [['d', True]], 'ticks': 1})
        self.assertEqual(self.readback('fresh')['decision'], 'signed_valid')

    def test_carry_contract_signs_a_b_c_and_east_y_reaches_plain_west_after_b(self):
        self.assertEqual(self.authorize('carry')['decision'], 'contract_authorized')
        signed = self.issue('carry')
        self.assertEqual(signed['order'], ['a', 'b', 'c'])
        self.assertEqual(signed['addresses'], ['10.0.0.1', '10.0.0.2', '10.0.0.3'])
        self.assertEqual(signed['routes']['east']['y'],
                         {'address': '10.0.0.3', 'attempts': [['b', False], ['c', True]], 'ticks': 2})
        self.assertEqual(signed['routes']['west']['y'],
                         {'address': '10.0.0.1', 'attempts': [['b', False], ['c', False], ['a', True]], 'ticks': 3})
        self.assertEqual(self.readback('carry')['decision'], 'signed_valid')

    def test_same_address_set_in_reverse_times_out_and_is_not_signed(self):
        self.authorize('fresh')
        result = dial_cache.play(self.db, ('d', 'a'), 'fresh')
        self.assertEqual(result['status'], 'routes-incomplete')
        self.assertEqual(result['routes']['west']['x'],
                         {'address': None, 'attempts': [['d', False], ['a', True]], 'ticks': 4})
        self.assertEqual(self.issue('fresh')['order'], ['a', 'd'])

    def test_shortest_then_list_numbering_tie_break(self):
        self.authorize('carry')
        orders = dial_cache.candidate_orders(self.db, 'carry')
        self.assertTrue(all(order[:2] == ('a', 'b') for order in orders))
        self.assertEqual(orders[0], ('a', 'b', 'c'))
        self.assertEqual(self.issue('carry')['order'], ['a', 'b', 'c'])

    def test_layout_enforces_slot_prefix_and_unique_attempts(self):
        self.authorize('carry')
        self.assertEqual(dial_cache.play(self.db, ('a', 'c', 'b'), 'carry')['status'], 'layout-blocked')
        self.assertEqual(dial_cache.play(self.db, ('a', 'b'), 'carry')['status'], 'layout-blocked')
        self.authorize('fresh', slots=3)
        self.assertEqual(dial_cache.play(self.db, ('a', 'a'), 'fresh')['status'], 'layout-blocked')
        self.assertEqual(dial_cache.play(self.db, ('a', 'b', 'c', 'd'), 'fresh')['status'], 'layout-blocked')

    def test_at_most_eight_candidates(self):
        for i, letter in enumerate('efghijkl', start=5):
            self.publish_member(letter, f'10.0.0.{i}')
        self.assertEqual(len(dial_cache.published(self.db)), 12)
        self.assertEqual(dial_cache.candidate_members(self.db), ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'])
        self.authorize('fresh')
        self.assertEqual(self.issue('fresh')['order'], ['a', 'd'])

    def test_issue_reruns_identity_generation_owner_and_ttl_checks(self):
        self.authorize('fresh')
        # Raising the service generation leaves the authorised contract stale.
        from cloudcourt import identity
        identity.run(self.db, {'event_id': 'bump', 'op': 'service', 'id': 'revision-2', 'name': 'checkout',
                               'uid': 'svc-a', 'tenant': 'tenant-a', 'generation': 2, 'port': 8080, 'at': 11})
        self.assertEqual(self.issue('fresh', at=12)['decision'], 'no_signable_answer')
        self.assertEqual(self.issue('fresh', at=12)['reason'], 'stale-service-generation')
        self.assertEqual(self.issue('fresh', at=101, event='late-issue')['decision'], 'invalid_ttl')

    def test_contract_ttl_bounds_issuance(self):
        self.authorize('fresh')
        expired = self.issue('fresh', at=150, expires=300, event='expired-issue')
        self.assertEqual(expired['decision'], 'no_signable_answer')
        self.assertEqual(expired['reason'], 'contract-expired')

    def test_failed_issue_does_not_replace_previous_answer(self):
        self.authorize('fresh')
        self.assertEqual(self.issue('fresh')['decision'], 'answer_signed')
        before = one(self.db, "SELECT * FROM dial_answers WHERE id='fresh-answer'")
        endpoint.run(self.db, {'event_id': 'drain-d', 'op': 'drain', 'member': 'member-d', 'at': 20, 'until': 40})
        failed = self.issue('fresh', at=21, event='issue-again')
        self.assertEqual(failed['decision'], 'no_signable_answer')
        after = one(self.db, "SELECT * FROM dial_answers WHERE id='fresh-answer'")
        self.assertEqual(before, after)
        self.assertEqual(after['status'], 'active')

    def test_east_stop_keeps_west_signed_answer_valid_but_fresh_unpublished(self):
        self.authorize('carry')
        self.authorize('fresh')
        self.issue('carry')
        self.issue('fresh')
        # Take east 'a' down: the carry answer cannot be dialled and is not
        # required to remain valid, but published-set membership is unchanged.
        endpoint.run(self.db, {'event_id': 'drain-d', 'op': 'drain', 'member': 'member-d', 'at': 20, 'until': 40})
        self.assertEqual(self.readback('fresh', at=21)['reason'], 'endpoint-unpublished')
        self.assertEqual(self.readback('carry', at=21)['decision'], 'signed_valid')
        self.assertEqual(self.issue('carry', at=21, event='carry-again')['decision'], 'no_signable_answer')
        self.assertEqual(self.issue('fresh', at=21, event='fresh-again')['decision'], 'no_signable_answer')

    def test_event_replay_keeps_signature_lists_and_decisions(self):
        self.authorize('carry')
        self.authorize('fresh')
        self.issue('carry')
        self.issue('fresh')
        self.readback('carry')
        self.readback('fresh')
        check = replay(str(self.path))
        self.assertTrue(check['verified'], check['mismatch'])
        self.assertGreaterEqual(check['decisions'], 6)

    def test_workbench_reports_both_signed_answers_and_preserves_cold_signature(self):
        with tempfile.TemporaryDirectory() as root:
            out = run(Path(root) / 'bench.sqlite')
        self.assertEqual(out['signed']['carry']['order'], ['a', 'b', 'c'])
        self.assertEqual(out['signed']['carry']['routes']['east']['y']['address'], '10.0.0.3')
        self.assertEqual(out['signed']['fresh']['order'], ['a', 'd'])
        self.assertEqual(out['signed']['fresh']['routes']['east']['y']['address'], '10.0.0.4')
        self.assertEqual(out['reverse']['routes']['west']['x']['address'], None)
        self.assertEqual(out['reverse']['routes']['west']['x']['ticks'], 4)
        self.assertEqual(out['saved'], ['carry', 'fresh'])
        self.assertEqual(out['cold_signed']['carry']['decision'], 'signed_valid')
        self.assertEqual(out['cold_signed']['fresh']['decision'], 'signed_valid')
        self.assertEqual(out['cold']['fresh'], out['fresh'])
        self.assertEqual(out['after_drain']['status'], 'endpoint-unpublished')
        self.assertEqual(out['after_drain_signed']['carry']['decision'], 'signed_valid')
        self.assertEqual(out['after_drain_signed']['fresh']['reason'], 'endpoint-unpublished')
        self.assertEqual(out['after_drain_signed']['issue_fresh']['decision'], 'no_signable_answer')
        self.assertTrue(out['after_drain_signed']['fresh_answer_preserved'])
        self.assertEqual(out['ordinary']['status'], 'routes-incomplete')
        self.assertEqual(out['ordinary']['west_replaced']['same_set_reverse']['west_x']['ticks'], 4)


class SignedCliTest(unittest.TestCase):
    def run_cli(self, *args):
        from cloudcourt.__main__ import main
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as raised:
                main(['signed', '--db', str(self.path), *args])
        self.assertEqual(raised.exception.code, 0)
        return json.loads(out.getvalue())

    def test_cli_authorize_issue_readback(self):
        with tempfile.TemporaryDirectory() as root:
            self.path = Path(root) / 'cli.sqlite'
            db = connect(str(self.path))
            prepare(db)
            db.close()
            auth = self.run_cli('authorize', '--contract', 'fresh', '--at', '10',
                                '--expires', '100', '--event-id', 'a')
            issued = self.run_cli('issue', '--contract', 'fresh', '--at', '10',
                                  '--expires', '100', '--event-id', 'i', '--answer-id', 'fresh-cli')
            read = self.run_cli('readback', '--contract', 'fresh', '--at', '12', '--event-id', 'r')
            self.assertEqual(auth['decision'], 'contract_authorized')
            self.assertEqual(issued['order'], ['a', 'd'])
            self.assertEqual(issued['addresses'], ['10.0.0.1', '10.0.0.4'])
            self.assertEqual(read['decision'], 'signed_valid')


if __name__ == '__main__':
    unittest.main()
