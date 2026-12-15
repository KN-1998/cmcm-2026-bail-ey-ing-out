"""Independent checks on the coverage and interpretation of the scope table."""
from collections import Counter, defaultdict
import csv
from dataclasses import replace
from fractions import Fraction
from itertools import product
from pathlib import Path
import unittest

from paired_cases import Case, STAFF, make_roster, network, prompt, router
from paired_network import run

RESULTS = Path(__file__).resolve().parents[1] / 'results'


def load(name):
    with (RESULTS / name).open(encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


class DoorScopeChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table = load('r2_door_scope.csv')
        cls.rows = {(x['ticks_per_s'], x['close_s'], x['closed_door'], x['policy']): x
                    for x in cls.table}

    def test_scope_coverage_and_matched_pair_controls(self):
        doors = ['F0', 'F1', 'F2', 'F3', 'F4', 'P0', 'P1', 'P2', 'P3']
        combos = {('', 'open'), *product(('0', '40'), doors)}
        expected = {(tps, t, door, policy) for tps, policy in product(('1', '2'), ('staff', 'prompt'))
                    for t, door in combos}
        self.assertEqual(len(self.rows), len(self.table))
        self.assertEqual(self.rows.keys(), expected)
        self.assertEqual({x['profile'] for x in self.table}, {'center'})
        self.assertEqual(len({x['roster_sha256'] for x in self.table}), 1)
        for tps, (t, door) in product(('1', '2'), combos):
            self.assertEqual(self.rows[tps, t, door, 'staff']['controls_sha256'],
                             self.rows[tps, t, door, 'prompt']['controls_sha256'])

    def test_sole_modeled_assistance_exit_and_equality_at_deadline(self):
        for x in self.table:
            with self.subTest(key=(x['ticks_per_s'], x['close_s'], x['closed_door'], x['policy'])):
                self.assertEqual(x['modeled_A_exit'], 'F1')
                after = int(x['A_without_modeled_route_after_closure'])
                if x['closed_door'] == 'F1':
                    self.assertEqual(after, 3 - int(x['A_exited_at_or_before_close']))
                    self.assertEqual(int(x['A_remaining_horizon']), after)
                    self.assertEqual(x['clearance_s'], '')
                    self.assertEqual(x['deadline_verdict'], 'not_under_180')
                else:
                    self.assertEqual(after, 0)
                if x['clearance_s'] == '180':
                    self.assertEqual(x['remaining_180'], '0')
                    self.assertGreater(int(x['remaining_strict']), 0)
                    self.assertEqual(x['deadline_verdict'], 'not_under_180')

    def test_overlap_matches_frozen_representative_cases(self):
        prior = {(x['case_id'], x['policy']): x for x in load('r2_runs.csv')}
        for tps, prefix in (('1', 'center'), ('2', 'clock_half_s')):
            for t, door, suffix in (('', 'open', 'open'), ('0', 'F0', 'single_F'), ('0', 'P0', 'single_P')):
                for policy in ('staff', 'prompt'):
                    a = self.rows[tps, t, door, policy]
                    b = prior[f'{prefix}-{suffix}', policy]
                    self.assertDictEqual({f: a[f] for f in b if f != 'case_id'},
                                         {f: b[f] for f in b if f != 'case_id'})
        for door, code in (('F0', 'single_F'), ('P0', 'single_P')):
            for policy in ('staff', 'prompt'):
                a, b = self.rows['1', '40', door, policy], prior[f'in_run-{code}', policy]
                self.assertDictEqual({f: a[f] for f in b if f != 'case_id'},
                                     {f: b[f] for f in b if f != 'case_id'})

    def test_all_scope_rows_against_timed_boundary_crossings(self):
        """Recount time and stock without using simulator summary fields."""
        def service(rate, tick, speed):
            # The scope uses the zero-offset integer service calendar.
            q = Fraction(rate, speed)
            return int(tick*q) - int((tick-1)*q)

        coverage = set()
        for key, published in self.rows.items():
            with self.subTest(key=key):
                speed, close_s, door, policy = key
                speed = int(speed)
                base = Case('center-open', profile='center', tps=speed)
                c = (replace(base, closed_door=door, close_s=int(close_s))
                     if close_s else base)
                people = make_roster(c)
                stores, arcs = network(c)
                ext = {x.key: x for x in stores if x.drain is not None}
                boundary = {a.key: a for a in arcs if a.dst in ext}
                p = STAFF if policy == 'staff' else prompt(c)
                result = run(stores, arcs, people, router(c, p), closure=c.closure(),
                             horizon_s=c.horizon_s, allocation=c.allocation,
                             ticks_per_s=speed, trace=True)
                by_tick = defaultdict(Counter)
                by_arc = Counter()
                population = Counter(p.group for p in people)
                remaining = population.copy()
                closure_tick = int(close_s)*speed if close_s else None
                a_before = 0
                for tick, arc, group, size in result['flows']:
                    if arc not in boundary:
                        continue
                    self.assertGreater(size, 0)
                    self.assertLessEqual(tick, c.horizon_s*speed)
                    if arc == door:
                        self.assertLessEqual(tick, closure_tick)
                    if group == 'A':
                        self.assertEqual(arc, 'F1')
                        if closure_tick is not None and tick <= closure_tick:
                            a_before += size
                    by_tick[tick][arc] += size
                    by_arc[arc] += size
                    remaining[group] -= size
                self.assertTrue(all(n >= 0 for n in remaining.values()))
                all_done = sum(remaining.values()) == 0
                last_tick = max(by_tick, default=0) if all_done else None
                clearance = published['clearance_s']
                self.assertEqual(Fraction(clearance)*speed if clearance else None, last_tick)
                self.assertEqual(published['deadline_verdict'],
                                 'under_180' if all_done and last_tick < 180*speed else 'not_under_180')
                for prefix, bound in (('strict', 180*speed-1), ('180', 180*speed),
                                      ('horizon', c.horizon_s*speed)):
                    admitted = sum(sum(flow.values()) for t, flow in by_tick.items() if t <= bound)
                    self.assertEqual(int(published['remaining_' + prefix]), len(people)-admitted)
                for prefix in ('F', 'P', 'D'):
                    self.assertEqual(int(published['finished_' + prefix]),
                                     sum(n for a, n in by_arc.items() if a.startswith(prefix)))
                if closure_tick is not None:
                    self.assertEqual(int(published['A_exited_at_or_before_close']), a_before)
                    lacking = population['A'] - a_before if door == 'F1' else 0
                    self.assertEqual(int(published['A_without_modeled_route_after_closure']), lacking)
                stock = Counter()
                stop = last_tick if all_done else c.horizon_s*speed
                for tick in range(1, stop+1):
                    admitted = Counter()
                    for edge, n in by_tick.get(tick, {}).items():
                        arc = boundary[edge]
                        self.assertLessEqual(n, service(arc.rate, tick, speed))
                        admitted[arc.dst] += n
                    for label, x in ext.items():
                        self.assertLessEqual(admitted[label], x.limit - stock[label])
                        self.assertLessEqual(admitted[label], service(x.receive, tick, speed))
                        stock[label] += admitted[label] - min(stock[label], service(x.drain, tick, speed))
                self.assertEqual(dict(stock), {x: result['zones'][x]['end_stock'] for x in ext})
                coverage.add(key)
        self.assertEqual(coverage, self.rows.keys())
