"""Recount final crossings, check group trade-offs, reject incomplete ledgers."""
import unittest

from diagnostics_split_balcony import replay
from diagnostics_tail_wait import diagnostic_rows, summarize
from paired_cases import Case, STAFF, make_roster, network


class TailWaitChecks(unittest.TestCase):
    def test_paired_tail_and_wait_by_group(self):
        rows = list(diagnostic_rows())
        keyed = {(r['transit'], r['allocation'], r['policy'], r['group']): r for r in rows}
        self.assertEqual(len(rows), len(keyed))
        self.assertEqual(len(keyed), 40)
        for mode, rule, last, wait in (
            ('reserve', 'tick', [175, 164], [74559, 54547]),
            ('reserve', 'served', [175, 160], [74559, 54110]),
            ('split', 'tick', [154, 164], [52488, 48674]),
            ('split', 'served', [154, 160], [52488, 48303]),
        ):
            with self.subTest(mode=mode, rule=rule):
                totals = [keyed[mode, rule, p, 'all'] for p in ('staff', 'prompt')]
                self.assertEqual([r['people'] for r in totals], [1329, 1329])
                self.assertEqual([r['last_s'] for r in totals], last)
                self.assertEqual([r['queue_person_s'] for r in totals], wait)
        for group, seconds, waits in (
            ('O', [154, 160], [28516, 26766]), ('M', [141, 152], [21533, 19583]),
            ('B', [78, 72], [2290, 1852]), ('A', [112, 101], [149, 102]),
        ):
            with self.subTest(group=group):
                pair = [keyed['split', 'served', p, group] for p in ('staff', 'prompt')]
                self.assertEqual([r['last_s'] for r in pair], seconds)
                self.assertEqual([r['queue_person_s'] for r in pair], waits)
        self.assertEqual(keyed['split', 'served', 'staff', 'all']['last_crossings'], 'F1:1')
        self.assertEqual(keyed['split', 'served', 'prompt', 'all']['last_crossings'], 'P0:2')

    def test_missing_boundary_event_is_not_a_complete_replay(self):
        case = Case('missing-crossing')
        r = replay(case, STAFF, 'reserve')
        stores, arcs = network(case)
        exterior = {z.key for z in stores if z.drain is not None}
        boundary = {e.key for e in arcs if e.dst in exterior}
        i = next(i for i, event in enumerate(r['flows']) if event[1] in boundary)
        del r['flows'][i]
        with self.assertRaisesRegex(ValueError, 'boundary accounting'):
            list(summarize(r, make_roster(case), boundary))
