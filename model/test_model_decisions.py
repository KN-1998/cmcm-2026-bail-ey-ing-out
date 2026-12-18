"""Check strict-clock cuts and the isolated walking/storage adaptation."""
from dataclasses import replace
from fractions import Fraction
import unittest
from unittest.mock import patch

from diagnostics_r2_supplement import allocation
from diagnostics_split_balcony import diagnostic_rows, replay, split_balcony
from paired_cases import Case, STAFF, cut_checks, make_roster, prompt, side_policy_cut
from paired_network import Arc, Choice, Person, Store, run


class ModelDecisionChecks(unittest.TestCase):
    def test_last_strict_cut_slot_is_included_but_equality_is_not(self):
        for tps, shift, tick, offers, shared, o_start, o_slot in (
            (1, 160, 178, 4, 4, 178, 5),
            (2, 162, 358, 4, 2, 179, 2),
        ):
            with self.subTest(tps=tps):
                case = Case('cut-last', profile='side_slow', tps=tps, release_shift_s=shift)
                side = side_policy_cut(case, make_roster(case), prompt(case))
                self.assertEqual((side['first_optimistic_offer_tick'], side['edge_only_upper'],
                                  side['saturated_step_upper']), (tick, offers, shared))
                too_late = replace(case, release_shift_s=shift + 1)
                # Integer release times advance by two half-second ticks when tps=2.
                late = side_policy_cut(too_late, make_roster(too_late), prompt(too_late))
                self.assertEqual(late['edge_only_upper'], 0)
                for start, slots_expected in ((o_start, o_slot), (180 if tps == 2 else 179, 0)):
                    cut = cut_checks(case, (Person(0, 'O', 'O', start),))[0]
                    self.assertEqual(cut, ('O_access', 1, slots_expected, slots_expected, slots_expected))

    def test_three_side_bounds_use_same_fixed_roster(self):
        for tps, first, shared, stock, tight in ((1, 18, 724, 352, 348), (2, 34, 650, 355, 353)):
            with self.subTest(tps=tps):
                case = Case('side-bound', profile='side_slow', tps=tps)
                result = side_policy_cut(case, make_roster(case), prompt(case))
                self.assertEqual(result['required_side'], 615)
                self.assertEqual(result['first_optimistic_offer_tick'], first)
                self.assertEqual(result['after_shared_rate_upper'], shared)
                self.assertEqual((result['clock_free_stock_drain_upper'], result['after_stock_drain_upper'],
                                  result['saturated_step_upper']), (390, stock, tight))
                self.assertEqual((result['clock_free_unserved_lower'], result['unserved_lower_strict'],
                                  result['saturated_unserved_lower_strict']), (225, 615-stock, 615-tight))

    def test_strict_side_capacity_by_inventory_enumeration(self):
        # Independent of slot helpers and the greedy saturated recurrence.
        # Calendar begins at global tick 0. A step ending at 180 s is excluded.
        for tps, first, calendar, target in ((1, 18, (4, 5), 348), (2, 34, (0, 3, 2, 3), 353)):
            best = {0: 0}  # starting stock -> maximum cumulative admissions
            for tick in range(first, 180 * tps - 1):
                following = {}
                for stock, total in best.items():
                    space = 30 - stock
                    drain = min(stock, 2 // tps)
                    for admitted in range(min(space, calendar[tick % len(calendar)]) + 1):
                        new = stock - drain + admitted
                        following[new] = max(following.get(new, 0), total + admitted)
                best = following
            self.assertEqual(max(best.values()), target)

    def test_replay_respects_allocation(self):
        case = Case('serial', allocation='serial')
        self.assertEqual(replay(case, STAFF, 'reserve')['clearance_tick'], 203)
        self.assertEqual(replay(case, STAFF, 'split')['clearance_tick'], 184)

    def test_replay_respects_short_observation_window(self):
        case = Case('truncated', horizon_s=50)
        for mode in ('reserve', 'split', 'split_nonbinding'):
            with self.subTest(mode=mode):
                result = replay(case, STAFF, mode)
                self.assertEqual(result['ledger_end_tick'], 50)
                self.assertIsNone(result['clearance_tick'])
                self.assertTrue(result['right_censored'])

    def test_isolate_balcony_links_under_original_rotation(self):
        # Change only one route, leaving the other on R2 reservation.
        for profile, stair, direct in (('center', [154, 164], [175, 164]),
                                       ('tight_space', [238, 232], [310, 267])):
            case = Case('single-link', profile=profile)
            for edge, times in (('B_stair', stair), ('B_D', direct)):
                with self.subTest(profile=profile, edge=edge):
                    with patch('diagnostics_split_balcony.BALCONY', (edge,)):
                        runs = [replay(case, p, 'split') for p in (STAFF, prompt(case))]
                    self.assertEqual([r['clearance_tick'] for r in runs], times)

    def test_served_rotation_separates_last_exit_and_total_wait(self):
        case = Case('center')
        for mode, times in (('reserve', [175, 160]), ('split', [154, 160])):
            runs = []
            for policy in (STAFF, prompt(case)):
                # A fresh cursor for every policy. Only P0-P3 change.
                with patch('paired_network._allocate', allocation('served', 0)):
                    runs.append(replay(case, policy, mode))
            self.assertEqual([r['clearance_tick'] for r in runs], times)
            if mode == 'split':
                waits = [sum(g.get('wait_ticks', 0) for g in r['groups'].values()) for r in runs]
                self.assertEqual(waits, [52488, 48303])

    def test_split_preserves_free_flow_time_and_sends_full_link_backpressure_upstream(self):
        for n, rate, expected_exits in ((1, 1, [4]), (5, Fraction(1, 5), [5, 10, 15, 20, 25])):
            with self.subTest(n=n):
                stores = (Store('B', n), Store('D', 1, 1), Store('X', n, n, n))
                arcs = (Arc('B_D', 'B', 'D', 1, 2), Arc('D_exit', 'D', 'X', rate))
                roster = tuple(Person(i, 'B', 'B', 0) for i in range(n))

                def choose(person, node, prev, now):
                    return Choice('B_D' if node == 'B' else 'D_exit')

                a = run(stores, arcs, roster, choose, trace=True, audit=True)
                st, es, ch = split_balcony(stores, arcs, choose, tps=1)
                b = run(st, es, roster, ch, trace=True, audit=True)
                self.assertEqual(sorted(a['exit_ticks'].values()), expected_exits)
                self.assertEqual(b['exit_ticks'], a['exit_ticks'])
                self.assertEqual(b['flows'][0][:2], (1, 'enter_B_D'))
                self.assertEqual(next(t for t, edge, *_ in b['flows'] if edge == 'B_D'), 3)
                buffer = b['zones']['transit_B_D']
                self.assertEqual(buffer['end_stock'], 0)
                if n == 5:
                    # The full link blocks entries on ticks 4 and 5. At tick 5
                    # it frees space, but entry must wait for the next snapshot.
                    self.assertEqual(buffer['peak_reserved'], 3)
                    self.assertEqual(buffer['storage_block_ticks'], 2)
                    self.assertEqual([t for t, edge, *_ in b['flows'] if edge == 'enter_B_D'], [1, 2, 3, 4, 7])
                with self.assertRaisesRegex(ValueError, 'one-second'):
                    split_balcony(stores, arcs, choose, tps=2)

    def test_split_comparison_keeps_counterexamples_and_separates_outcomes(self):
        rows = {(r['profile'], r['policy'], r['mode']): r for r in diagnostic_rows()}
        for profile, policy, expected in (
            ('center', 'staff', [175, 154, 154]), ('center', 'prompt', [164, 164, 164]),
            ('tight_space', 'staff', [310, 238, 238]), ('tight_space', 'prompt', [267, 232, 232]),
        ):
            modes = [rows[profile, policy, m] for m in ('reserve', 'split', 'split_nonbinding')]
            self.assertEqual([row['last_s'] for row in modes], expected)
            self.assertGreater(modes[1]['B_stair_storage_block_ticks'], 0)
            self.assertEqual(modes[2]['B_stair_storage_block_ticks'], 0)
            self.assertEqual(modes[1]['B_D_wait_ticks'], 0)
        self.assertEqual([rows['tight_space', 'staff', m]['remaining_strict']
                          for m in ('reserve', 'split', 'split_nonbinding')], [652, 287, 286])
