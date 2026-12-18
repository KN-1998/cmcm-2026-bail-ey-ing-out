"""Isolated one-second mechanism check; does not rewrite published R2 tables."""
from dataclasses import replace
import csv
import sys

from paired_cases import Case, STAFF, make_roster, network, prompt, router
from paired_network import Arc, Choice, Store, run

BALCONY = ('B_stair', 'B_D')


def split_balcony(stores, arcs, choose, *, tps, nonbinding=False):
    """Keep one-second free-flow arrival times, but hold travellers on the link.

    Use the old edge key at the destination to preserve its receiving tie order.
    The handoff to the destination does not introduce a second edge-rate cap.
    """
    if tps != 1:
        raise ValueError('split diagnostic is defined only for one-second steps')
    ceiling = sum(z.limit for z in stores if z.key in ('O', 'M', 'B'))
    zones, edges, first, second = list(stores), [], {}, {}
    for edge in arcs:
        if edge.key not in BALCONY:
            edges.append(edge)
            continue
        if edge.src != 'B' or edge.walk_s < 1 or type(edge.rate) is not int:
            raise ValueError('expected a positive-time integer-rate balcony link')
        transit = f'transit_{edge.key}'
        entrance = f'enter_{edge.key}'
        cap = ceiling if nonbinding else edge.rate * (edge.walk_s + 1)
        zones.append(Store(transit, cap))
        edges.extend((Arc(entrance, edge.src, transit, edge.rate, edge.walk_s - 1),
                      Arc(edge.key, transit, edge.dst, ceiling)))
        first[edge.key] = entrance
        second[transit] = edge.key
    reverse = {v: k for k, v in first.items()}

    def choose_split(person, node, previous, now):
        if node in second:
            return Choice(second[node])
        answer = choose(person, node, reverse.get(previous, previous), now)
        return replace(answer, arc=first[answer.arc]) if answer.arc in first else answer

    return tuple(zones), tuple(edges), choose_split


def replay(case, policy, mode):
    if case.closed_door or case.tps != 1 or mode not in ('reserve', 'split', 'split_nonbinding'):
        raise ValueError('expected an all-open one-second comparison and a known mode')
    stores, arcs = network(case)
    choose = router(case, policy)
    if mode != 'reserve':
        stores, arcs, choose = split_balcony(stores, arcs, choose, tps=case.tps,
                                            nonbinding=mode == 'split_nonbinding')
    return run(stores, arcs, make_roster(case), choose, allocation=case.allocation,
               horizon_s=case.horizon_s, ticks_per_s=case.tps, trace=True, audit=True)


def diagnostic_rows():
    for profile in ('center', 'tight_space'):
        case = Case('split-audit', profile=profile)
        for policy in (STAFF, prompt(case)):
            for mode in ('reserve', 'split', 'split_nonbinding'):
                result = replay(case, policy, mode)
                groups, zones = result['groups'], result['zones']
                row = dict(profile=profile, policy=policy.name, mode=mode,
                           last_s=result['clearance_tick'],
                           remaining_strict=sum(g['remaining_strict'] for g in groups.values()),
                           last_B_s=groups['B']['clearance_tick'], last_A_s=groups['A']['clearance_tick'])
                for arc in BALCONY:
                    st = zones.get(f'transit_{arc}')
                    for key in ('capacity_slots', 'peak_reserved', 'wait_ticks', 'storage_block_ticks'):
                        row[f'{arc}_{key}'] = None if st is None else st[key]
                yield row


def main():
    rows = list(diagnostic_rows())
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)


if __name__ == '__main__':
    main()
