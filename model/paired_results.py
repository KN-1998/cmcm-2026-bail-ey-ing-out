"""Rebuild the modeling handoff tables using only the synthetic input manifest."""
from collections import Counter
from dataclasses import asdict
from fractions import Fraction
from itertools import product
from pathlib import Path
import csv

import clock_sensitivity
import door_sensitivity
from paired_cases import Case, Policy, STAFF, cases, cut_checks, fingerprints, make_roster, network, prompt, router, side_policy_cut, state_name
from paired_network import run

ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    'r2_cases.csv', 'r2_runs.csv', 'r2_groups.csv', 'r2_stores.csv', 'r2_q2_blocking.csv',
    'r2_q4_pairs.csv', 'r2_necessary_cuts.csv', 'r2_q3_mechanisms.csv', 'r2_boundary_trace.csv',
    clock_sensitivity.TABLE, 'r2_side_policy_cut.csv', 'r2_links.csv', door_sensitivity.TABLE,
)
STATE_KEYS = ('not_started', 'walking', 'queued', 'awaiting_assistance', 'exited')


def seconds(tick, tps):
    if tick is None:
        return None
    return tick//tps if tick % tps == 0 else float(Fraction(tick, tps))


def number(q):
    return None if q is None else seconds(q.numerator, q.denominator)


def total(result, field):
    vals = [g.get(field) for g in result['groups'].values()]
    return None if any(v is None for v in vals) else sum(vals)


def describe(result):
    tps = result['ticks_per_s']
    return dict(clearance_s=seconds(result['clearance_tick'], tps),
                completion_status=result['completion_status'], deadline_verdict=result['verdict'],
                audience_access=result['access'], workers_clearance_s=None,
                remaining_strict=total(result, 'remaining_strict'),
                remaining_180=total(result, 'remaining_180'), remaining_horizon=total(result, 'remaining_horizon'),
                peak_queue=result['peak_waiting'],
                queue_person_s=seconds(sum(g.get('wait_ticks', 0) for g in result['groups'].values()), tps),
                closed_door_wait_person_s=seconds(sum(g.get('closed_wait_ticks', 0) for g in result['groups'].values()), tps),
                rerouted=sum(g.get('rerouted', 0) for g in result['groups'].values()),
                prompted=sum(g.get('prompted', 0) for g in result['groups'].values()),
                finished_F=sum(result['edge_count'][f'F{i}'] for i in range(5)),
                finished_P=sum(result['edge_count'][f'P{i}'] for i in range(4)),
                finished_D=result['edge_count']['D_exit'])


def compare(base, alt):
    a, b = describe(base), describe(alt)
    changes = {k: b[k]-a[k] if a[k] is not None and b[k] is not None else None
               for k in ('clearance_s', 'remaining_strict', 'remaining_180', 'remaining_horizon',
                         'queue_person_s', 'closed_door_wait_person_s', 'peak_queue', 'rerouted')}
    t = changes['clearance_s']
    harm_fields = ('remaining_strict', 'remaining_180', 'remaining_horizon',
                   'queue_person_s', 'closed_door_wait_person_s', 'peak_queue')
    worse_total = [f for f in harm_fields if changes[f] is not None and changes[f] > 0]
    worse_groups = []
    for g, aa in base['groups'].items():
        bb = alt['groups'][g]
        if (any(aa[f] is not None and bb[f] is not None and bb[f] > aa[f]
                for f in ('clearance_tick', 'remaining_strict', 'remaining_180', 'remaining_horizon'))
                or any(bb.get(f, 0) > aa.get(f, 0) for f in ('wait_ticks', 'closed_wait_ticks'))):
            worse_groups.append(g)
    worse_stores = [k for k, aa in base['zones'].items()
                    if any(alt['zones'][k][f] > aa[f] for f in (
                        'peak_ready', 'peak_reserved', 'shared_denied_slots', 'storage_denied_slots',
                        'storage_block_ticks', 'wait_ticks', 'closed_wait_ticks'))]
    increase = bool(worse_total or worse_groups or worse_stores)
    if t is None:
        tag = 'unresolved_clearance_comparison'
    elif t > 0:
        tag = 'slower'
    elif t < 0:
        tag = 'faster_with_tradeoff' if increase else 'faster_no_increase_in_screen'
    else:
        tag = 'same_time_with_tradeoff' if increase else 'same_time_no_increase_in_screen'
    return {**{f'delta_{k}': v for k, v in changes.items()}, 'comparison': tag,
            'totals_worse_on_any_check': ';'.join(sorted(worse_total)),
            'groups_worse_on_any_check': ';'.join(sorted(worse_groups)),
            'stores_worse_on_any_check': ';'.join(sorted(worse_stores))}


def build_tables():
    tables = {name: [] for name in TABLES}
    by_case = {}
    cache = {}

    def sim(c, p, roster, sig, *, trace=False):
        key = (*sig, p, trace)
        if key not in cache:
            st, es = network(c)
            cache[key] = run(st, es, roster, router(c, p), closure=c.closure(), allocation=c.allocation,
                             ticks_per_s=c.tps, horizon_s=c.horizon_s, trace=trace)
        return cache[key]

    for c in cases():
        rs = make_roster(c)
        sig = fingerprints(c, rs)
        n = len(rs)
        clot = c.closure()
        trace = c.key in ('center-open', 'center-single_F', 'center-single_P',
                          'in_run-single_F', 'in_run-single_P', 'side_slow-open', 'access_unknown-open')
        tables['r2_cases.csv'].append(dict(**asdict(c), physical_state=state_name(c.closed_door),
            scheduled_detect_s=clot.detect_s if clot else None,
            scheduled_issue_s=clot.issue_s if clot else None,
            earliest_understand_clock_s=clot.understand_s if clot else None,
            strict_clock_s=seconds(180*c.tps-1, c.tps),
            audience_n=n, roster_sha256=sig[0], controls_sha256=sig[1]))
        st, arcs = network(c)
        by_store = {z.key: z for z in st}
        a, b = (sim(c, p, rs, sig, trace=trace) for p in (STAFF, prompt(c)))
        by_case[c.key] = (c, a)
        for p, r in (('staff', a), ('prompt', b)):
            run_key = dict(case_id=c.key, policy=p)
            tables['r2_runs.csv'].append(dict(**run_key, **describe(r)))
            for k, g in sorted(r['groups'].items()):
                row = dict(**run_key, group=k, group_n=g['n'],
                    clearance_s=seconds(g['clearance_tick'], c.tps),
                    first_understood_at_decision_s=number(g['first_understanding']),
                    queue_person_s=seconds(g.get('wait_ticks', 0), c.tps),
                    closed_door_wait_person_s=seconds(g.get('closed_wait_ticks', 0), c.tps),
                    prompted=g.get('prompted', 0), rerouted=g.get('rerouted', 0),
                    remaining_strict=g['remaining_strict'], remaining_180=g['remaining_180'],
                    remaining_horizon=g['remaining_horizon'])
                for suffix, t in zip(('strict', '180', 'horizon'), (180*c.tps-1, 180*c.tps, c.horizon_s*c.tps)):
                    counts = r['snapshots'].get(t, {}).get(k)
                    row.update({f'{s}_{suffix}': None if counts is None else counts[s] for s in STATE_KEYS})
                tables['r2_groups.csv'].append(row)
            for k, z in sorted(r['zones'].items()):
                tables['r2_stores.csv'].append(dict(**run_key, store=k,
                    ledger_end_s=seconds(r['ledger_end_tick'], c.tps),
                    shared_receive_person_per_s=by_store[k].receive,
                    exterior_drain_person_per_s=by_store[k].drain,
                    **{f: z[f] for f in ('capacity_slots', 'initial_stock', 'end_stock',
                                          'peak_ready', 'peak_reserved', 'storage_denied_slots',
                                          'shared_denied_slots', 'admitted', 'departed', 'drained', 'rerouted')},
                    storage_block_s=seconds(z['storage_block_ticks'], c.tps),
                    queue_person_s=seconds(z['wait_ticks'], c.tps),
                    closed_door_wait_person_s=seconds(z['closed_wait_ticks'], c.tps)))
            for e in sorted(arcs, key=lambda e: e.key):
                tables['r2_links.csv'].append(dict(**run_key, arc=e.key, source=e.src, destination=e.dst,
                    nominal_rate_person_per_s=e.rate, walk_s=e.walk_s,
                    moved=r['edge_count'][e.key]))
            if trace:
                boundary = {e.key for e in arcs if e.dst.startswith('ext')}
                cum = Counter()
                for t, e, g, ng in r['flows']:
                    if e not in boundary:
                        continue
                    cum[g] += ng
                    tables['r2_boundary_trace.csv'].append(dict(**run_key, seconds=seconds(t, c.tps),
                        crossing_arc=e, group=g, newly_exited=ng, group_cumulative=cum[g],
                        all_cumulative=sum(cum.values())))
        for policy, measured in ((STAFF, a), (prompt(c), b)):
            side_cut = side_policy_cut(c, rs, policy)
            side_before = measured['zones']['extP']['admitted']
            # Check the eventual completed side volume in observed runs. It
            # verifies static bank commitment has not silently changed.
            if measured['completion_status'] == 'observed':
                assert side_before == side_cut['required_side']
            tables['r2_side_policy_cut.csv'].append(dict(case_id=c.key, policy=policy.name,
                ticks_per_s=c.tps, **side_cut, side_completed_through_horizon=side_before))
        tables['r2_q4_pairs.csv'].append(dict(case_id=c.key, physical_state=state_name(c.closed_door),
            roster_sha256=sig[0], controls_sha256=sig[1],
            staff_clearance_s=seconds(a['clearance_tick'], c.tps),
            prompt_clearance_s=seconds(b['clearance_tick'], c.tps),
            staff_verdict=a['verdict'], prompt_verdict=b['verdict'], **compare(a, b)))
        for cut, required, naive, common, top in cut_checks(c, rs):
            tables['r2_necessary_cuts.csv'].append(dict(case_id=c.key, cut_id=cut, required_count=required,
                edge_only_upper=naive, after_shared_rate_upper=common, after_exterior_stock_drain_upper=top,
                margin_count=top-required, excludes_strict_deadline=int(top < required)))

    for profile in ('center', 'tight_space', 'side_slow', 'entry_slow', 'alt_merge', 'serial',
                    'clock_half_s', 'nonbinding_storage', 'in_run', 'late_notice'):
        open_key = 'center-open' if profile in ('in_run', 'late_notice') else f'{profile}-open'
        c0, a = by_case[open_key]
        for label in ('single_F', 'single_P'):
            case_id = f'{profile}-{label}'
            c1, b = by_case[case_id]
            # Identical source populations and network. Only one closure/message schedule differs.
            assert fingerprints(c0)[0] == fingerprints(c1)[0]
            assert network(c0) == network(c1) and c0.tps == c1.tps and c0.allocation == c1.allocation
            tables['r2_q2_blocking.csv'].append(dict(open_case=open_key, blocked_case=case_id,
                closed_door=c1.closed_door, close_s=c1.close_s,
                baseline_clearance_s=seconds(a['clearance_tick'], c0.tps),
                blocked_clearance_s=seconds(b['clearance_tick'], c1.tps),
                baseline_remaining_180=total(a, 'remaining_180'), blocked_remaining_180=total(b, 'remaining_180'),
                **compare(a, b)))

    # Mechanisms, not an empirical identity comparison. Aid is held fixed.
    for door in ('', 'P0'):
        c = Case('q3', closed_door=door)
        base_roster = make_roster(c)
        base_sig = fingerprints(c, base_roster)
        a = sim(c, STAFF, base_roster, base_sig)
        for early, spread, notice in product((0, 5), (20, 40), (0, 20)):
            p = Policy('q3', floor_side_pct=spread, extra_notice_s=notice)
            rs = make_roster(c, early_s=early)
            sig = fingerprints(c, rs)
            b = sim(c, p, rs, sig)
            tables['r2_q3_mechanisms.csv'].append(dict(physical_state=state_name(door), earlier_by_s=early,
                side_initial_pct=spread, extra_notice_s=notice, **describe(b), **compare(a, b)))
    tables[clock_sensitivity.TABLE].extend(clock_sensitivity.rows(compare, describe))
    tables[door_sensitivity.TABLE] = list(door_sensitivity.rows(describe))
    return tables


def write_results(directory: Path):
    tables = build_tables()
    directory.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        with (directory / name).open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
    return {name: len(rows) for name, rows in tables.items()}


if __name__ == '__main__':
    print(write_results(ROOT / 'results'))
