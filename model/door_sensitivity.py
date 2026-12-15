"""Post-review scope check: each *represented* single foyer/side door only.

The direct balcony branch in the main fixture is an aggregate. Its one-edge
shutdown would be a two-route failure, so it is deliberately not swept here.
"""
from dataclasses import replace
from fractions import Fraction

from paired_cases import Case, STAFF, fingerprints, make_roster, network, prompt, router
from paired_network import run

TABLE = 'r2_door_scope.csv'
PROFILES = ('center',)
TICKS_PER_S = (1, 2)
CLOSURE_TIMES = (0, 40)


def door_cases(base, arcs):
    if base.closed_door or base.close_s:
        raise ValueError('door scope needs an all-open base')
    doors = tuple(e.key for e in arcs if e.dst in ('extF', 'extP'))
    yield base
    for close_s in CLOSURE_TIMES:
        for door in doors:
            yield replace(base, key=f'{base.key}-{door}-{close_s}',
                          closed_door=door, close_s=close_s)


def represented_assistance_exit(case, policy, roster):
    """A model statement, not an assessment of venue accessibility."""
    selected = {router(case, policy)(p, 'F', '', Fraction(0)).arc
                for p in roster if p.group == 'A'}
    if len(selected) != 1:
        raise ValueError('single-assistance-edge certificate no longer applies')
    return next(iter(selected))


def metrics(base, *, describe):
    stores, arcs = network(base)
    roster = make_roster(base)
    for c in door_cases(base, arcs):
        pop_digest, control_digest = fingerprints(c, roster)
        policy_results = []
        for policy in (STAFF, prompt(c)):
            result = run(stores, arcs, roster, router(c, policy), closure=c.closure(),
                         horizon_s=c.horizon_s, allocation=c.allocation, ticks_per_s=c.tps)
            d = describe(result)
            aid = represented_assistance_exit(c, policy, roster)
            group_a = result['groups']['A']
            a_before = sum(result['exit_ticks'].get(p.pid, c.horizon_s*c.tps+1) <= c.close_s*c.tps
                           for p in roster if p.group == 'A') if c.closed_door else None
            # At the closure step no new transfer may start; all earlier
            # transfers ending exactly at the boundary time remain counted.
            lacking_after = group_a['n'] - a_before if aid == c.closed_door else 0
            if lacking_after and (d['clearance_s'] is not None or
                                  group_a['remaining_horizon'] != lacking_after):
                raise AssertionError('closed sole assistance edge cannot clear its remaining occupants')
            policy_results.append(dict(profile=c.profile, ticks_per_s=c.tps, closed_door=c.closed_door or 'open',
                        close_s=c.close_s if c.closed_door else None, policy=policy.name,
                        roster_sha256=pop_digest, controls_sha256=control_digest,
                        modeled_A_exit=aid, A_exited_at_or_before_close=a_before,
                        A_without_modeled_route_after_closure=lacking_after,
                        A_remaining_strict=group_a['remaining_strict'], A_remaining_180=group_a['remaining_180'],
                        A_remaining_horizon=group_a['remaining_horizon'], **d))
        yield tuple(policy_results)


def rows(describe):
    for profile in PROFILES:
        for tps in TICKS_PER_S:
            base = Case(f'{profile}-open', profile=profile, tps=tps)
            for pair in metrics(base, describe=describe):
                yield from pair
