"""Regression checks for conditional R2 examples. Never change the frozen policy."""
from collections import Counter
from dataclasses import replace
import unittest

from diagnostics_r2_supplement import P, sim
from paired_cases import Case, STAFF, make_roster, network, prompt, router
from paired_network import run


def replay(profile, policy=STAFF, relax=None, closed=''):
    case = Case('review', profile=profile, closed_door=closed)
    stores, arcs = network(case)
    if relax:
        stores = tuple(replace(z, limit=1329) if z.key == relax else z for z in stores)
    return run(stores, arcs, make_roster(case), router(case, policy),
               closure=case.closure(), trace=True, audit=True)


class ReviewChecks(unittest.TestCase):
    def test_allocator_and_preserving_open_first_choice_interact(self):
        # Same aligned schedule, ascending ties, cursor zero and immutable IDs.
        for speed, keep, expected in ((1, False, [176, 177, 179, 177]),
                                      (1, True, [177, 181, 181, 176]),
                                      (2, True, [176, 180, 180, 175.5])):
            with self.subTest(speed=speed, keep=keep):
                cases = [Case('probe', closed_door=d, tps=speed) for d in P]
                rows = [sim(c, prompt(c), mode='served', keep=keep) for c in cases]
                self.assertEqual([d['T_s'] for d in rows], expected)
                self.assertEqual([d['verdict'] == 'under_180' for d in rows],
                                 [t < 180 for t in expected])
                self.assertTrue(all(d['required_P'] == 615 for d in rows))

    def test_reservations_are_not_queues(self):
        # At one tick/s, an incoming transfer ending at t walks on [t, t+w).
        for profile, peaks in (('center', (60, 16, 77, 247)),
                               ('tight_space', (30, 7, 185, 941))):
            result = replay(profile)
            arcs = {e.key: e for e in network(Case('review', profile=profile))[1]}
            for zone, expected in (('D', (27, 3, 24, 71)), ('F', peaks)):
                walking = Counter()
                for t, edge, _, n in result['flows']:
                    if arcs[edge].dst == zone:
                        for k in range(t, t + arcs[edge].walk_s):
                            walking[k] += n
                z = result['zones'][zone]
                self.assertEqual((max(walking.values()), z['peak_ready'],
                                  z['storage_block_ticks'], z['storage_denied_slots']), expected)
            self.assertEqual(result['zones']['D']['wait_ticks'], 0)

    def test_relax_only_foyer_budget(self):
        for profile, expected in (('center', [147, 166]), ('tight_space', [224, 232])):
            times = [replay(profile, p, relax='F')['clearance_tick']
                     for p in (STAFF, prompt(Case('review')))]
            self.assertEqual(times, expected)

    def test_side_congestion_and_assisted_group(self):
        for relax, expected in ((None, [133, 174]), ('C', [134, 103]), ('extP', [133, 104])):
            runs = [replay('side_slow', p, relax=relax) for p in (STAFF, prompt(Case('review')))]
            self.assertEqual([r['groups']['A']['clearance_tick'] for r in runs], expected)
            if relax is None:
                self.assertEqual([r['zones']['C']['peak_reserved'] for r in runs], [93, 93])
                self.assertEqual([r['zones']['extP']['storage_block_ticks'] for r in runs], [0, 277])

    def test_information_need_not_cause_rerouting(self):
        for policy, expected in ((STAFF, (33, 25, 26)), (prompt(Case('review')), (28, 25, 26))):
            groups = replay('center', policy, closed='F0')['groups']
            for name, t in zip('OMB', expected):
                group = groups[name]
                self.assertEqual(group['first_understanding'], t)
                self.assertEqual(group.get('rerouted', 0), 0)
                self.assertEqual(group.get('closed_wait_ticks', 0), 0)
