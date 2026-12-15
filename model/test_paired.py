"""Model-side contract tests; no venue measurements used."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
import unittest
from unittest.mock import patch

import reference
from paired_cases import (Case, STAFF, cut_checks, make_roster, network, prompt, router,
                          saturated_receiving_upper, side_policy_cut)
from paired_network import Arc, Choice, Closure, Person, Store, classify_interval, phased_slots, run, slots
from paired_results import compare


def direct(start=0, *, tps=1, horizon=190, access='assumed_available'):
    return run((Store('I', 1), Store('X', 1, 2, 2)), (Arc('A', 'I', 'X', 2),),
               (Person(0, 'g', 'I', start, access),), lambda *_: Choice('A'),
               ticks_per_s=tps, horizon_s=horizon, trace=True, audit=True)


class PairedChecks(unittest.TestCase):
    def test_saturated_envelope_matches_enumerated_tiny_receivers(self):
        from itertools import product
        for capacity in (0, 1, 2):
            for schedule in product(product(range(3), repeat=2), repeat=3):
                states = {(0, 0)}  # admitted_count, dispersed_count
                for offered, drained in schedule:
                    states = {(a+n, d+min(a-d, drained)) for a, d in states
                              for n in range(min(offered, capacity-a+d)+1)}
                self.assertEqual(saturated_receiving_upper(capacity, schedule), max(a for a, _ in states))

    def test_source_space_counts_seated_and_assistance_occupants(self):
        zones = (Store('S', 1), Store('R', 1), Store('X', 3, 3, 3))
        arcs = (Arc('join', 'S', 'R', 1), Arc('exit', 'R', 'X', 1))
        choose = lambda p, z, *_: Choice('join' if z == 'S' else 'exit')
        traveler = Person(0, 'S', 'S', 0)
        for state in ('assumed_available', 'unknown', 'unreachable'):
            with self.subTest(state=state):
                roster = (traveler, Person(1, 'R', 'R', 3, state))
                r = run(zones, arcs, roster, choose, horizon_s=8, trace=True, audit=True)
                self.assertEqual(r['zones']['R']['initial_stock'], 1)
                self.assertEqual(r['zones']['R']['peak_reserved'], 1)
                joins = [t for t, key, _, _ in r['flows'] if key == 'join']
                if state == 'assumed_available':
                    self.assertEqual((joins, r['exit_ticks']), ([5], {1: 4, 0: 6}))
                else:
                    self.assertEqual(joins, [])
                    self.assertEqual(r['zones']['R']['end_stock'], 1)
                    self.assertEqual(r['snapshots'][8]['R']['awaiting_assistance'], 1)

    def test_reject_infeasible_initial_stock(self):
        with self.assertRaisesRegex(ValueError, 'initial population exceeds'):
            run((Store('S', 0),), (), (Person(0, 'g', 'S', 999),), lambda *_: Choice(''))

    def test_exact_strict_clock_boundary(self):
        for t in (179, 180, 181):
            for tps in (1, 2):
                with self.subTest(t=t, tps=tps):
                    r = direct(t-1, tps=tps)
                    # Half-second grid can finish between displayed integers.
                    expected = Fraction(t-1) + Fraction(1, tps)
                    self.assertEqual(Fraction(r['clearance_tick'], tps), expected)
                    self.assertEqual(r['verdict'], 'under_180' if expected < 180 else 'not_under_180')
                    self.assertEqual(r['groups']['g']['remaining_strict'], int(expected >= 180))
                    self.assertEqual(r['groups']['g']['remaining_180'], int(expected > 180))
        self.assertEqual(classify_interval(175, 180), 'unresolved')
        self.assertEqual(classify_interval(180, 180), 'not_under_180')
        self.assertEqual(classify_interval(180, None), 'not_under_180')
        self.assertEqual(classify_interval(175, 179), 'under_180')

    def test_legacy_off_grid_loss_is_reproduced_but_new_engine_serves(self):
        altered = list(reference.GROUPS)
        altered[1] = (12, 442, 'general')
        with patch.object(reference, 'GROUPS', tuple(altered)):
            self.assertEqual(reference.study('staff', False, 0, 9, step=5)['remaining_at_horizon'], 442)
            self.assertEqual(reference.study('staff', False, 0, 9)['clearance_s'], 177)
        for tps in (1, 2):
            r = direct(22, tps=tps, horizon=30)
            self.assertEqual(r['exit_ticks'], {0: 22*tps+1})

    def test_legacy_fractional_people_are_not_an_admissible_new_result(self):
        r = reference.study('staff', False, 0, 2.5, horizon=185)
        self.assertEqual(r['remaining_at_horizon'], 891.5)
        with self.assertRaises(ValueError):
            Store('X', 3, 2.5, 1)
        with self.assertRaises(ValueError):
            Person(1.25, 'g', 'I', 0)
        self.assertEqual([slots(Fraction(5, 2), t) for t in range(4)], [2, 3, 2, 3])

    def test_old_counterexample_disappears_with_balanced_slots(self):
        self.assertEqual([reference.study(s, False, 0, 6)['clearance_s'] for s in ('staff', 'prompt')], [232, 238])
        totals = []
        for num, den in ((1, 3), (1, 2)):
            sample = []
            for t, n, group in reference.GROUPS:
                b = n*num//den if group == 'general' else 0
                sample.extend(Person(len(sample), group, 'B' if j < b else 'A', t+10) for j in range(n))
            r = run((Store('A', 1329), Store('B', 1329), Store('X', 1329, 6, 6)),
                    (Arc('a', 'A', 'X', 6), Arc('b', 'B', 'X', 5)), tuple(sample),
                    lambda p, z, old, t: Choice(z.lower()), audit=True)
            totals.append(r['clearance_tick'])
        self.assertEqual(totals, [232, 232])

    def test_one_closed_door_and_no_anticipation(self):
        roster = tuple(Person(p, 'g', 'I', 0) for p in range(3))
        es = (Arc('a', 'I', 'X', 1), Arc('b', 'I', 'X', 1))
        st = (Store('I', 3), Store('X', 3, 2, 2))
        msg = Closure('a', 1, 2, 3, 5)

        def policy(p, z, old, now):
            if p.pid == 2:
                return Choice('b')
            if now >= 5:
                return Choice('b', 2 if old == 'a' else 0, understood=True)
            return Choice('a')

        r = run(st, es, roster, policy, closure=msg, trace=True, audit=True)
        self.assertEqual(r['exit_ticks'], {0: 1, 2: 1, 1: 8})
        self.assertEqual(r['groups']['g']['rerouted'], 1)
        self.assertEqual(r['groups']['g']['first_understanding'], 5)
        self.assertEqual(r['groups']['g']['closed_wait_ticks'], 4)
        self.assertIn((5, 1, 'I', 'a', 'b', False, True), r['route_events'])
        with self.assertRaisesRegex(ValueError, 'before earliest'):
            run(st, es, roster, lambda *_: Choice('b', understood=True), closure=msg)

    def test_shared_receiver_and_finite_inventory_propagate(self):
        st = (Store('A', 2), Store('B', 2), Store('M', 1, 1), Store('X', 1, 3, 1))
        es = (Arc('a', 'A', 'M', 2, 2), Arc('b', 'B', 'M', 2, 2), Arc('out', 'M', 'X', 3))
        roster = tuple(Person(i, 'G' if i < 2 else 'B', 'A' if i < 2 else 'B', 0) for i in range(4))
        r = run(st, es, roster, lambda p, z, old, t: Choice({'A': 'a', 'B': 'b', 'M': 'out'}[z]),
                trace=True, audit=True, horizon_s=17)
        self.assertEqual(sorted(r['exit_ticks'].values()), [4, 8, 12, 16])
        self.assertEqual(r['zones']['M']['peak_reserved'], 1)
        self.assertGreater(r['zones']['M']['shared_denied_slots'], 0)
        self.assertGreater(r['zones']['M']['storage_block_ticks'], 0)
        self.assertEqual(r['zones']['M']['departed'], 4)
        self.assertEqual(set(r['exit_ticks']), {p.pid for p in roster})

    def test_exterior_order_reuses_only_old_occupancy(self):
        roster = tuple(Person(i, 'g', 'I', 0) for i in range(3))
        args = (Store('I', 3), Store('X', 1, 2, 2)), (Arc('a', 'I', 'X', 2),), roster, lambda *_: Choice('a')
        sealed = run(*args, audit=True)
        reuse = run(*args, audit=True, reuse_exterior_space=True)
        self.assertEqual(list(sealed['exit_ticks'].values()), [1, 3, 5])
        self.assertEqual(list(reuse['exit_ticks'].values()), [1, 2, 3])
        self.assertEqual(reuse['zones']['X']['peak_reserved'], 1)
        self.assertEqual(reuse['zones']['X']['drained'], 2)

    def test_slot_phase_handcheck(self):
        for tps, expected in ((1, (9, 10)), (2, (8, 10))):
            got = []
            for phases in ((Fraction(0),)*4, tuple(Fraction(i, 4) for i in range(4))):
                offers = [sum(phased_slots(Fraction(3, 2), t, tps, p) for p in phases) for t in range(2*tps)]
                self.assertEqual(sum(offers), 12)
                got.append(sum(min(x, slots(5, t, tps)) for t, x in enumerate(offers)))
            self.assertEqual(tuple(got), expected)

    def test_nonoverlapping_slots_survive_tick_refinement(self):
        # Same marginal rate and ample demand are not enough: a two-token
        # coincidence rule can permanently discard those opportunities.
        for tps in (2, 4, 8, 16):
            with self.subTest(ticks_per_second=tps):
                offered = [phased_slots(1, t, tps, Fraction(1, 2)) for t in range(3*tps)]
                capacity = [slots(1, t, tps) for t in range(3*tps)]
                self.assertEqual((sum(offered), sum(capacity)), (3, 3))
                self.assertEqual(sum(map(min, offered, capacity)), 0)

    def test_zero_response_keeps_identical_cohort_and_events(self):
        c = Case('zero', closed_door='P0', close_s=40, response=0)
        roster = make_roster(c)
        self.assertEqual({g: sum(p.group == g for p in roster) for g in 'OMBA'}, dict(O=527, M=483, B=316, A=3))
        args = (*network(c), roster)
        a, b = (run(*args, router(c, p), closure=c.closure(), trace=True) for p in (STAFF, prompt(c)))
        self.assertEqual(a, b)

    def test_unknown_unreachable_horizon_and_deadline_are_not_collapsed(self):
        for access, expected, verdict in (('unknown', 'unknown_access', 'unresolved'),
                                           ('unreachable', 'unreachable', 'not_under_180')):
            r = direct(0, access=access)
            self.assertEqual((r['completion_status'], r['verdict']), (expected, verdict))
            self.assertEqual(r['snapshots'][180]['g']['awaiting_assistance'], 1)
        r = direct(181, horizon=180)
        self.assertEqual((r['completion_status'], r['verdict']), ('right_censored', 'not_under_180'))
        r = direct(90, horizon=89)
        self.assertEqual((r['completion_status'], r['verdict']), ('right_censored', 'unresolved'))
        self.assertEqual(direct(189, horizon=190)['completion_status'], 'observed')

    def test_necessary_cut_keeps_units_and_strict_upper_bound(self):
        c = Case('entry', profile='entry_slow')
        first = cut_checks(c, make_roster(c))[0]
        self.assertEqual(first, ('O_access', 527, 420, 420, 420))
        center = replace(c, profile='center')
        self.assertGreater(cut_checks(center, make_roster(center))[0][-1], 527)

    def test_clock_free_side_cut_preserves_commitment_and_excludes_strict_target(self):
        c = Case('slow-side', profile='side_slow')
        roster = make_roster(c)
        a = side_policy_cut(c, roster, STAFF)
        self.assertEqual((a['required_side'], a['clock_free_excludes']), (204, 0))
        for tps in (1, 2):
            varied = replace(c, tps=tps, closed_door='P0', close_s=40, stale_s=45)
            b = side_policy_cut(varied, roster, prompt(varied))
            self.assertEqual((b['required_side'], b['exterior_space_count'], b['exterior_drain_per_s']), (615, 30, 2))
            self.assertEqual((b['clock_free_stock_drain_upper'], b['clock_free_unserved_lower'],
                              b['clock_free_excludes']), (390, 225, 1))
            choose = router(varied, prompt(varied))
            for p in roster:
                if p.source in ('O', 'M'):
                    self.assertEqual(choose(p, 'C', '', Fraction(0)).arc.startswith('P'),
                                     choose(p, 'C', '', Fraction(179)).arc.startswith('P'))
        r = run(*network(c), roster, router(c, prompt(c)))
        self.assertEqual(r['verdict'], 'not_under_180')
        self.assertGreaterEqual(sum(g['remaining_strict'] for g in r['groups'].values()), 225)
        self.assertEqual(r['zones']['extP']['admitted'], 615)

    def test_closed_wait_enters_screen_even_if_completion_same(self):
        c = Case('side', closed_door='P0')
        a = run(*network(c), make_roster(c), router(c, STAFF), closure=c.closure())
        b = deepcopy(a)
        b['groups']['O']['closed_wait_ticks'] += 1
        b['zones']['C']['closed_wait_ticks'] += 1
        d = compare(a, b)
        self.assertEqual(d['comparison'], 'same_time_with_tradeoff')
        self.assertEqual(d['groups_worse_on_any_check'], 'O')
        self.assertEqual(d['stores_worse_on_any_check'], 'C')


if __name__ == '__main__':
    unittest.main()
