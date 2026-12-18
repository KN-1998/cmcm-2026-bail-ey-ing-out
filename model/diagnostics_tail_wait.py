"""Separate ready-to-transfer waiting and the evacuation tail (synthetic R2)."""
from collections import Counter, defaultdict
import csv
import sys
from unittest.mock import patch

from diagnostics_r2_supplement import allocation
from diagnostics_split_balcony import replay
from paired_cases import Case, STAFF, make_roster, network, prompt


def summarize(result, roster, boundary):
    """Cross-check group tails and counts against timed boundary crossings."""
    counts = Counter(p.group for p in roster)
    finished = Counter()
    last = {}
    exit_edges = defaultdict(Counter)
    for tick, edge, group, number in result['flows']:
        if edge in boundary:
            if group not in counts or number <= 0:
                raise ValueError('invalid boundary crossing')
            finished[group] += number
            if group not in last or tick > last[group]:
                last[group] = tick
                exit_edges[group].clear()
            if tick == last[group]:
                exit_edges[group][edge] += number
    if finished != counts or set(result['groups']) != set(counts):
        raise ValueError('incomplete or duplicated boundary accounting')
    groups = result['groups']
    if any(groups[g]['n'] != n or groups[g]['clearance_tick'] != last[g]
           or groups[g]['remaining_strict'] != 0 for g, n in counts.items()):
        raise ValueError('unexpected group time, roster size or strict remainder')
    if max(last.values()) != result['clearance_tick']:
        raise ValueError('total tail does not match crossing times')
    group_waits = {g: groups[g].get('wait_ticks', 0) for g in counts}
    total_wait = sum(group_waits.values())
    if total_wait != sum(z.get('wait_ticks', 0) for z in result['zones'].values()):
        raise ValueError('zone and group wait totals differ')
    for group in sorted(counts):
        yield group, counts[group], last[group], group_waits[group], exit_edges[group]
    final = Counter()
    for group, tick in last.items():
        if tick == result['clearance_tick']:
            final.update(exit_edges[group])
    yield 'all', sum(counts.values()), result['clearance_tick'], total_wait, final


def diagnostic_rows():
    case = Case('center-tail-wait')
    roster = make_roster(case)
    stores, arcs = network(case)
    exterior = {z.key for z in stores if z.drain is not None}
    boundary = {e.key for e in arcs if e.dst in exterior}
    assert case.tps == 1
    for mode in ('reserve', 'split'):
        for rule in ('tick', 'served'):
            for policy in (STAFF, prompt(case)):
                with patch('paired_network._allocate', allocation(rule, 0)):
                    r = replay(case, policy, mode)
                for group, n, last, wait, edges in summarize(r, roster, boundary):
                    yield dict(transit=mode, allocation=rule, policy=policy.name,
                               group=group, people=n, last_s=last, queue_person_s=wait,
                               last_crossings=';'.join(f'{key}:{count}' for key, count in sorted(edges.items())))


if __name__ == '__main__':
    rows = list(diagnostic_rows())
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
