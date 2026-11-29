import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cloudcourt.replay_timefold import (
    MAX_EVENTS,
    MAX_NATIVE_TICKS,
    clock_edges,
    compile_card,
    publish,
    publish_auto,
    ticks,
    transcript_problem,
)
from tools.replay_timefold import COMPACT, EVENTS, audit


def extra_events(count, start=40):
    return [['resolver', {'op': 'lookup', 'event_id': f'x{index}', 'id': f'x{index}',
                          'pin': 'pin', 'client': 'lab', 'at': start + index}]
            for index in range(count)]


_REPORT = None


def report():
    global _REPORT
    if _REPORT is None:
        _REPORT = audit()
    return _REPORT


class ReplayTimefoldTest(TestCase):
    def test_native_decisions_survive_the_clock_card(self):
        result = report()
        self.assertEqual(result['compressed']['status'], 'issued')
        self.assertEqual(result['exact']['status'], 'issued')
        self.assertNotEqual(result['compressed']['ticks'], result['exact']['ticks'])
        self.assertEqual(result['compressed']['tested'], result['exact']['tested'])
        self.assertTrue(result['compressed']['cold'] and result['exact']['cold'])

    def test_ordinal_and_proportional_clocks_are_refused_after_replay(self):
        result = report()
        self.assertEqual(result['rank']['status'], 'clock-card-full')
        self.assertEqual(result['binned']['status'], 'different-native-outcomes')
        self.assertTrue(result['rank']['unchanged'] and result['binned']['unchanged'])
    def test_health_fold_changes_native_outcome(self):
        result = report()
        self.assertEqual(result['collide']['status'], 'different-native-outcomes')
        self.assertEqual(result['collide']['tested'][6], 'health_denied')
        self.assertTrue(result['collide']['unchanged'])

    def test_same_public_tick_across_health_and_expiry_is_a_real_conflict(self):
        result = report()
        self.assertEqual(result['boundary']['status'], 'different-native-outcomes')
        self.assertEqual(result['boundary']['tested'][7], 'answer_denied')
        self.assertEqual(result['boundary']['tested'][8], 'pin_denied')
        self.assertTrue(result['boundary']['unchanged'])

    def test_unsatisfiable_card_keeps_the_old_packet(self):
        result = report()
        for key in ('sealed', 'negative', 'reversed'):
            self.assertTrue(result[key]['unchanged'], key)
        self.assertEqual(result['sealed']['status'], 'no-clock-card')
        self.assertEqual(result['negative']['status'], 'invalid-public-tick')
        self.assertEqual(result['reversed']['status'], 'reversed-public-clock')

    def test_strict_and_mergeable_edges_come_from_whole_replay(self):
        edges = clock_edges(EVENTS)
        strict = [(edge['left'], edge['right']) for edge in edges if edge['kind'] == 'strict']
        self.assertEqual(strict, [(17, 18), (26, 27)])

    def test_automatic_card_is_small_safe_and_replayable(self):
        card = compile_card(EVENTS, 6)
        self.assertIsNotNone(card)
        self.assertLessEqual(len(card['ticks']), 6)
        self.assertLess(card['mapping'][17], card['mapping'][18])
        self.assertLess(card['mapping'][26], card['mapping'][27])
        self.assertEqual(card['mapping'], {10: 0, 12: 0, 13: 0, 17: 0,
                                           18: 1, 23: 1, 24: 1, 26: 1, 27: 2, 31: 2})
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'auto'
            path.write_bytes(b'OLD')
            result = publish_auto(path, EVENTS, 6)
            self.assertEqual(result['status'], 'issued')
            packet = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(len(packet), len(EVENTS))
            distinct = sorted({event[key] for _, event in packet
                               for key in ('at', 'expires') if key in event})
            self.assertLessEqual(len(distinct), 6)
        self.assertIsNone(compile_card(EVENTS, 2))

    def test_card_format_limits_and_event_types(self):
        self.assertEqual(transcript_problem(EVENTS), None)
        self.assertEqual(transcript_problem(EVENTS + extra_events(6)), 'too-many-events')
        many_ticks = EVENTS + extra_events(5)
        self.assertLessEqual(len(many_ticks), MAX_EVENTS)
        self.assertGreater(len(ticks(many_ticks)), MAX_NATIVE_TICKS)
        self.assertEqual(transcript_problem(many_ticks), 'too-many-native-ticks')
        unsupported = EVENTS + [['endpoint', {'op': 'drain', 'event_id': 'd1',
                                              'member': 'm', 'at': 40, 'until': 41}]]
        self.assertEqual(transcript_problem(unsupported), 'unsupported-event')
        self.assertIsNone(compile_card(EVENTS + extra_events(6), 16))

    def test_manual_card_preserves_every_non_clock_field_and_order(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'packet'
            result = publish(path, EVENTS, COMPACT, 6)
            self.assertEqual(result['status'], 'issued')
            packet = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual([module for module, _ in packet], [module for module, _ in EVENTS])
        for (_, original), (_, rewritten) in zip(EVENTS, packet):
            self.assertEqual({key: value for key, value in original.items()
                              if key not in ('at', 'expires')},
                             {key: value for key, value in rewritten.items()
                              if key not in ('at', 'expires')})
