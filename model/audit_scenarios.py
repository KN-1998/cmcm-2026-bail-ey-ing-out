"""Read-only checks on R2 design grids and summary identities.

These CSVs lack individual trajectories. They support consistency checks,
not reconstruction of each movement, nor validation against venue data.
"""
import csv
from fractions import Fraction
from itertools import product
from pathlib import Path

from audit_tables import (DELTA_FIELDS, GROUPS, STORES, audit_deltas, count,
                          keyed, num, require)

SPEEDS = ('1', '2')
POLICIES = ('staff', 'prompt')
POPULATION = sum(GROUPS.values())


def _comparison(row, key):
    """Check signed changes and the reported harm screen where observable."""
    changes = {k: Fraction(row['delta_' + k]) for k in DELTA_FIELDS}
    worse = sorted(k for k in DELTA_FIELDS[1:-1] if changes[k] > 0)
    require(row['totals_worse_on_any_check'] == ';'.join(worse), f'{key}: totals screen')
    for label, allowed in (('groups', GROUPS), ('stores', STORES)):
        value = row[label + '_worse_on_any_check']
        names = value.split(';') if value else []
        require(names == sorted(set(names)) and set(names) <= set(allowed), f'{key}: {label}')
        worse.extend(names)
    delta = changes['clearance_s']
    tag = 'slower'
    if delta <= 0:
        tag = ('faster' if delta < 0 else 'same_time') + (
            '_with_tradeoff' if worse else '_no_increase_in_screen')
    require(row['comparison'] == tag, f'{key}: comparison')


def _deadline(t, speed, left, verdict, key):
    require(t is None or (0 < t <= 360 and (t * int(speed)).denominator == 1),
            f'{key}: clearance time grid')
    require(left <= POPULATION and (left == 0) == (t is not None and t <= 180),
            f'{key}: remaining at 180')
    passed = t is not None and t < 180
    require(verdict == ('under_180' if passed else 'not_under_180'), f'{key}: strict deadline')
    return passed


def _summary(row, speed, key):
    t = num(row['clearance_s'])
    strict, left, end = (count(row, 'remaining_' + k) for k in ('strict', '180', 'horizon'))
    passed = _deadline(t, speed, left, row['deadline_verdict'], key)
    require(POPULATION >= strict >= left >= end and (strict == 0) == passed
            and (end == 0) == (t is not None), f'{key}: remaining counts')
    require(sum(count(row, 'finished_' + b) for b in 'FPD') + end == POPULATION,
            f'{key}: boundary balance')
    require(row['completion_status'] == ('observed' if end == 0 else 'right_censored')
            and row['audience_access'] == 'assumed_available' and not row['workers_clearance_s'],
            f'{key}: initial access / observation status')
    require(0 <= Fraction(row['closed_door_wait_person_s']) <= Fraction(row['queue_person_s'])
            and count(row, 'peak_queue') <= POPULATION, f'{key}: queue metrics')


def _clock(results, cases, runs):
    rows = keyed(results, 'clock_sensitivity', 'case_id', 'ticks_per_s', 'side_phase',
                 'exterior_space', 'allocation')
    fixtures = ('center-open', 'center-single_F', 'center-single_P', 'tight_space-open', 'side_slow-open')
    expected = product(fixtures, SPEEDS, ('aligned', 'staggered'), ('next_tick', 'after_old_drain'),
                       ('round_robin', 'serial'))
    require(rows.keys() == set(expected), 'clock grid')
    pairs = keyed(results, 'q4_pairs', 'case_id')
    stores = keyed(results, 'stores', 'case_id', 'policy', 'store')
    controls = {(c['profile'] + '-' + c['physical_state'], c['tps'], c['allocation']): k
                for k, c in cases.items() if k in fixtures or k.startswith(('serial-', 'clock_half_s-'))}
    signatures = {}
    for key, row in rows.items():
        case, speed, phase, space, mode = key
        control = row['base_controls_sha256']
        require(row['roster_sha256'] == cases[case]['roster_sha256']
                and signatures.setdefault((case, speed, mode), control) == control,
                f'{key}: clock controls')
        # Four 1.5/s doors sharing 5/s. Aligned per-tick minima are
        # [4, 5] or [0, 3, 2, 3]. Quarter offsets fill the shared 10 slots.
        slots = 10 if phase == 'staggered' else (9 if speed == '1' else 8)
        require(count(row, 'side_slots_if_all_open_saturated_in_2s') == slots,
                f'{key}: saturated slots')
        for p in POLICIES:
            _deadline(Fraction(row[p+'_clearance_s']), speed, count(row, p+'_remaining_180'),
                      row[p+'_verdict'], key)
            require(row[p+'_side_exits'] == runs[case, p]['finished_P'], f'{key}: side totals')
        for field in ('clearance_s', 'remaining_180'):
            require(Fraction(row['delta_'+field]) ==
                    Fraction(row['prompt_'+field]) - Fraction(row['staff_'+field]),
                    f'{key}: clock delta {field}')
        require(int(row['delta_remaining_horizon']) == 0, f'{key}: clock completion')
        _comparison(row, key)
        ref = controls.get((case, speed, mode))
        if phase == 'aligned' and space == 'next_tick' and ref is not None:
            pair = pairs[ref]
            require(control == pair['controls_sha256']
                    and all(row[f] == pair[f] for f in (pair.keys() & row.keys()) - {'case_id'}),
                    f'{key}: Q4 agreement')
            for p in POLICIES:
                z = stores[ref, p, 'extP']
                require(all(row[p+'_side_'+f] == z[f] for f in ('storage_denied_slots', 'shared_denied_slots'))
                        and row[p+'_remaining_180'] == runs[ref, p]['remaining_180'], f'{key}: extP join')
    require(len(set(signatures.values())) == len(signatures), 'clock controls coverage')
    return len(rows)


def _mechanisms(results, runs):
    rows = keyed(results, 'q3_mechanisms', 'physical_state', 'earlier_by_s', 'side_initial_pct', 'extra_notice_s')
    require(rows.keys() == set(product(('open', 'single_P'), ('0', '5'), ('20', '40'), ('0', '20'))),
            'Q3 grid')
    for key, row in rows.items():
        state, early, share, notice = key
        base = runs['center-' + state, 'staff']
        _summary(row, '1', key)
        audit_deltas(row, base, row, key)
        _comparison(row, key)
        require(row['prompted'] == '0' and row['finished_D'] == base['finished_D'], f'{key}: Q3 scope')
        if state == 'open' and notice == '20':
            require(dict(row, extra_notice_s='0') == rows[state, early, share, '0'],
                    f'{key}: notice without closure')
        if (early, share, notice) == ('0', '20', '0'):
            require(all(row[f] == base[f] for f in base.keys() & row.keys()), f'{key}: Q3 baseline')
    return len(rows)


def _door_rows(path, speed_field, door_field):
    # The all-open case intentionally has an empty close_s in both files.
    with path.open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f, strict=True)
        rows = {}
        for r in reader:
            key = r[speed_field], r[door_field], r['close_s'], r['policy']
            require(key not in rows and None not in r and None not in r.values(), f'{path.name}: {key}')
            rows[key] = r
        return rows


def _doors(results, cases, runs):
    rows = _door_rows(results/'r2_door_scope.csv', 'ticks_per_s', 'closed_door')
    access = _door_rows(results/'r2_supplement_access_check.csv', 'tps', 'door')
    doors = ('F0', 'F1', 'F2', 'F3', 'F4', 'P0', 'P1', 'P2', 'P3')
    events = [('open', ''), *product(doors, ('0', '40'))]
    expected = {(s, d, t, p) for s, p in product(SPEEDS, POLICIES) for d, t in events}
    require(rows.keys() == access.keys() == expected, 'door/access grid')
    losses = 0
    for key, row in rows.items():
        speed, door, close, policy = key
        _summary(row, speed, key)
        require(row['profile'] == 'center' and row['roster_sha256'] == cases['center-open']['roster_sha256']
                and row['controls_sha256'] == rows[speed, door, close, 'staff']['controls_sha256'],
                f'{key}: paired controls')
        require(row['modeled_A_exit'] == 'F1' and row['A_exited_at_or_before_close'] == ('0' if close else ''),
                f'{key}: assistance at closure')
        missing = GROUPS['A'] if door == 'F1' else 0
        losses += int(missing > 0)
        require(GROUPS['A'] >= count(row, 'A_remaining_strict') >= count(row, 'A_remaining_180') >= missing
                and all(count(row, 'A_remaining_'+k) <= count(row, 'remaining_'+k) for k in ('strict', '180')),
                f'{key}: A snapshots')
        require(count(row, 'A_without_modeled_route_after_closure') == missing
                and count(row, 'A_remaining_horizon') == missing == count(row, 'remaining_horizon'),
                f'{key}: remaining A')
        a = access[key]
        label = 'no_modeled_alternative' if missing else 'sole_edge_not_lost_for_remaining_A'
        require(a['post_closure_A_access'] == label and count(a, 'A_missing_route') == missing
                and count(a, 'A_remaining_horizon') == missing and a['initial_access'] == row['audience_access']
                and a['original_status'] == row['completion_status'], f'{key}: access supplement')
        base = runs['center-open', policy]
        require(all(row[f] == base[f] for f in ('finished_D', 'finished_P', 'prompted')),
                f'{key}: committed routes')
    return len(rows), losses


def verify_scenarios(results: Path):
    cases = keyed(results, 'cases', 'key')
    runs = keyed(results, 'runs', 'case_id', 'policy')
    doors, losses = _doors(results, cases, runs)
    return dict(clock_pairs=_clock(results, cases, runs), q3_rows=_mechanisms(results, runs),
                door_rows=doors, no_modeled_alternative=losses)
