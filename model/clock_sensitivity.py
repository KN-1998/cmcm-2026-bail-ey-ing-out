"""Controlled numerical sensitivity; hold people, rates, timings and policy pair fixed.

Only a synthetic service calendar, exterior ordering or merge allocator varies.
Neither phase choice represents a measured crossing schedule.
"""
from dataclasses import replace
from fractions import Fraction
from itertools import product

from paired_cases import Case, STAFF, fingerprints, make_roster, network, prompt, router
from paired_network import phased_slots, run, slots

TABLE = 'r2_clock_sensitivity.csv'


def phase_map(arcs, phase):
    side = tuple(sorted(a.key for a in arcs if a.dst == 'extP'))
    return {key: Fraction(i, len(side)) for i, key in enumerate(side) if phase == 'staggered' and i}


def side_envelope(c, stores, arcs, phases):
    """At perpetual demand, ignore storage and closure as a phase diagnostic."""
    exterior = next(s for s in stores if s.key == 'extP')
    return sum(min(slots(exterior.receive, k, c.tps), sum(
        phased_slots(e.rate, k, c.tps, phases.get(e.key, Fraction(0)))
        for e in arcs if e.dst == 'extP')) for k in range(2*c.tps))


def rows(compare, describe):
    # Directly address the observed open-case sign change; two single doors and
    # two deliberately stressed receivers show where a mechanism does not transfer.
    fixtures = (Case('center-open'), Case('center-single_F', closed_door='F0'),
                Case('center-single_P', closed_door='P0'), Case('tight_space-open', profile='tight_space'),
                Case('side_slow-open', profile='side_slow'))
    for base in fixtures:
        roster = make_roster(base)
        for tps, phase, space, allocation in product((1, 2), ('aligned', 'staggered'),
                    ('next_tick', 'after_old_drain'), ('round_robin', 'serial')):
            c = replace(base, tps=tps, allocation=allocation)
            stores, arcs = network(c)
            phases = phase_map(arcs, phase)
            a, b = (run(stores, arcs, roster, router(c, p), closure=c.closure(), allocation=allocation,
                        horizon_s=c.horizon_s, ticks_per_s=tps, arc_phases=phases,
                        reuse_exterior_space=space == 'after_old_drain') for p in (STAFF, prompt(c)))
            aa, bb = map(describe, (a, b))
            a_hash, control_hash = fingerprints(c, roster)
            # controls_sha256 has the r2 base controls; the two optional
            # conventions are given explicitly in additional key fields.
            yield dict(case_id=base.key, ticks_per_s=tps, side_phase=phase, exterior_space=space,
                allocation=allocation, roster_sha256=a_hash, base_controls_sha256=control_hash,
                side_slots_if_all_open_saturated_in_2s=side_envelope(c, stores, arcs, phases),
                staff_clearance_s=aa['clearance_s'], prompt_clearance_s=bb['clearance_s'],
                staff_verdict=a['verdict'], prompt_verdict=b['verdict'],
                staff_remaining_180=aa['remaining_180'], prompt_remaining_180=bb['remaining_180'],
                staff_side_exits=aa['finished_P'], prompt_side_exits=bb['finished_P'],
                staff_side_storage_denied_slots=a['zones']['extP']['storage_denied_slots'],
                prompt_side_storage_denied_slots=b['zones']['extP']['storage_denied_slots'],
                staff_side_shared_denied_slots=a['zones']['extP']['shared_denied_slots'],
                prompt_side_shared_denied_slots=b['zones']['extP']['shared_denied_slots'], **compare(a, b))
