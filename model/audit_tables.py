"""Audit published ledgers independently of the simulator, router and slot code."""
from collections import Counter, defaultdict
from fractions import Fraction
import csv

GROUPS = {'A': 3, 'B': 316, 'M': 483, 'O': 527}
STORES = {'O', 'M', 'B', 'L', 'C', 'F', 'D', 'extF', 'extP', 'extD'}
EXTERIOR = {'extF', 'extP', 'extD'}
BASE_ARCS = {'O_L': ('O', 'L'), 'M_L': ('M', 'L'), 'L_C': ('L', 'C'), 'C_F': ('C', 'F'),
             'B_D': ('B', 'D'), 'D_exit': ('D', 'extD'),
             **{f'F{i}': ('F', 'extF') for i in range(5)},
             **{f'P{i}': ('C', 'extP') for i in range(4)}}
TRACED = {'center-open', 'center-single_F', 'center-single_P', 'in_run-single_F',
          'in_run-single_P', 'side_slow-open', 'access_unknown-open'}
STATES = ('not_started', 'walking', 'queued', 'awaiting_assistance', 'exited')
COUNT_FIELDS = ('remaining_strict', 'remaining_180', 'remaining_horizon', 'prompted', 'rerouted')
WAIT_FIELDS = ('queue_person_s', 'closed_door_wait_person_s')
DELTA_FIELDS = ('clearance_s', *COUNT_FIELDS[:3], *WAIT_FIELDS, 'peak_queue', 'rerouted')


def require(ok, context):
    if not ok:
        raise ValueError(f'Ledger audit: {context}')


def keyed(directory, name, *keys):
    indexed = {}
    with (directory / f'r2_{name}.csv').open(encoding='utf-8', newline='') as f:
        rows = csv.DictReader(f, strict=True)
        require(rows.fieldnames and len(set(rows.fieldnames)) == len(rows.fieldnames)
                and set(keys) <= set(rows.fieldnames), f'{name}: invalid header')
        for row in rows:
            require(None not in row and None not in row.values(), f'{name}: malformed row {rows.line_num}')
            parts = tuple(row[k] for k in keys)
            k = parts[0] if len(parts) == 1 else parts
            require(all(parts) and k not in indexed, f'{name}: blank/duplicate row key {k}')
            indexed[k] = row
    return indexed


def num(value):
    return None if value == '' else Fraction(value)


def count(row, field):
    n = int(row[field])
    require(n >= 0, f'negative {field}')
    return n


def audit_crossings(events, clock, blocked, close_s, group_rows):
    """Total the *increments*, not the cumulative values supplied by the producer."""
    bank = {'F0': 'F', 'F1': 'F', 'F2': 'F', 'F3': 'F', 'F4': 'F',
            'P0': 'P', 'P1': 'P', 'P2': 'P', 'P3': 'P', 'D_exit': 'D'}
    totals, at_strict, at_180, side_events, last = Counter(), Counter(), Counter(), Counter(), {}
    run_total, past = 0, Fraction(0)
    step, horizon = Fraction(1, int(clock['tps'])), Fraction(clock['horizon_s'])
    for row in events:
        s, arc, g = Fraction(row['seconds']), row['crossing_arc'], row['group']
        require(past <= s <= horizon and s >= step and s % step == 0, 'crossing off clock/order')
        # An end-of-tick crossing at t_close started just before the closure.
        require(not blocked or arc != blocked or s <= close_s, 'crossing a closed door')
        n = count(row, 'newly_exited')
        require(n > 0 and g in GROUPS and arc in bank, 'invalid crossing increment')
        run_total += n
        past = last[g] = s
        totals[g] += n
        if s < 180:
            at_strict[g] += n
            if bank[arc] == 'P':
                side_events['strict'] += n
        if s <= 180:
            at_180[g] += n
        side_events[bank[arc]] += n
        side_events[arc] += n
        require(totals[g] <= GROUPS[g] and count(row, 'group_cumulative') == totals[g]
                and count(row, 'all_cumulative') == run_total, 'crossing increment/cumulatives mismatch')
    for g, size in GROUPS.items():
        z = group_rows[g]
        require([totals[g], at_strict[g], at_180[g]] == [count(z, 'exited_' + x) for x in
                ('horizon', 'strict', '180')], f'{g}: crossing increments disagree with snapshots')
        require(num(z['clearance_s']) == (last[g] if totals[g] == size else None), f'{g}: last crossing')
    return side_events


def audit_deltas(row, staff, alt, label):
    for field in DELTA_FIELDS:
        a, b = num(staff[field]), num(alt[field])
        require(num(row['delta_' + field]) == (None if a is None or b is None else b-a),
                f'{label}: delta {field}')


def verify_stock(label, case, end, zone_rows, arc_rows):
    """Close per-store inventories from a separate link ledger, including seated people."""
    require(case['balcony_merge'] in ('C', 'F'), f'{label}: balcony endpoint')
    topology = {**BASE_ARCS, 'B_stair': ('B', case['balcony_merge'])}
    into, out = Counter(), Counter()
    for key, (src, dst) in topology.items():
        row = arc_rows[key]
        rate = Fraction(row['nominal_rate_person_per_s'])
        active = min(end, Fraction(case['close_s'])) if key == case['closed_door'] else end
        moved = count(row, 'moved')
        require((row['source'], row['destination']) == (src, dst)
                and 0 <= moved <= rate * active
                and (count(row, 'walk_s') == 0 if dst in EXTERIOR else True),
                f'{label}/{key}: link endpoints or service')
        into[dst] += moved
        out[src] += moved
    initial = {'O': GROUPS['O'], 'M': GROUPS['M']+GROUPS['A'], 'B': GROUPS['B']}
    inside_final = 0
    for store, row in zone_rows.items():
        tag = f'{label}/{store}'
        opening, closing, peak, cap = (count(row, k) for k in
                                      ('initial_stock', 'end_stock', 'peak_reserved', 'capacity_slots'))
        drained = count(row, 'drained')
        receive = num(row['shared_receive_person_per_s'])
        drain = num(row['exterior_drain_person_per_s'])
        require(Fraction(row['ledger_end_s']) == end and opening == initial.get(store, 0)
                and max(opening, closing, count(row, 'peak_ready')) <= peak <= cap,
                f'{tag}: ledger clock, starting stock or capacity')
        require((store in EXTERIOR) == (drain is not None)
                and (drained == 0 if drain is None else 0 <= drained <= drain * end)
                and (receive is None or 0 <= into[store] <= receive * end),
                f'{tag}: shared receiving or exterior dispersal')
        require(into[store] == count(row, 'admitted') and out[store] == count(row, 'departed')
                and opening + into[store] - out[store] - drained == closing,
                f'{tag}: link/store stock accounting')
        if store not in EXTERIOR:
            inside_final += closing
    return inside_final


def slot_count(rate, tick, tps):
    """Calendar audit using rational arithmetic rather than the slot engine."""
    a = rate * Fraction(tick, tps)
    b = rate * Fraction(tick + 1, tps)
    return int(b) - int(a)


def verify_receiving_trace(events, case, stop, zones, arcs):
    """Replay exterior occupancy using only boundary counts and declared rates."""
    tps = int(case['tps'])
    arrivals = Counter()
    for row in events:
        clock = Fraction(row['seconds']) * tps
        require(clock.denominator == 1 and clock <= stop * tps, 'boundary beyond ledger stop')
        arrivals[int(clock)-1, row['crossing_arc']] += count(row, 'newly_exited')
    for name in sorted(EXTERIOR):
        z = zones[name]
        arc_rates = {key: Fraction(row['nominal_rate_person_per_s']) for key, row in arcs.items()
                     if row['destination'] == name}
        space = count(z, 'capacity_slots')
        receive, drain = (Fraction(z[k]) for k in ('shared_receive_person_per_s', 'exterior_drain_person_per_s'))
        stock = peak = count(z, 'initial_stock')
        sum_drain = 0
        for tick in range(int(stop*tps)):
            moved = sum(arrivals[tick, key] for key in arc_rates)
            require(all(arrivals[tick, key] <= slot_count(rate, tick, tps) for key, rate in arc_rates.items()),
                    f'{name}/{tick}: boundary door slot')
            require(moved <= min(slot_count(receive, tick, tps), space-stock),
                    f'{name}/{tick}: boundary shared receiver or start-of-tick space')
            dispersed = min(stock, slot_count(drain, tick, tps))
            stock += moved - dispersed
            peak = max(peak, stock)
            sum_drain += dispersed
        require((stock, peak, sum_drain) == tuple(count(z, k) for k in ('end_stock', 'peak_reserved', 'drained')),
                f'{name}: exterior stock replay')


def independent_side_envelope(case, side, arcs, first_tick):
    """Cumulative admissions and drains dominate by monotonicity; see model report."""
    tps = int(case['tps'])
    cap = count(side, 'capacity_slots')
    receive, drain = (Fraction(side[k]) for k in ('shared_receive_person_per_s', 'exterior_drain_person_per_s'))
    interior_rates = {e: Fraction(arc['nominal_rate_person_per_s']) for e, arc in arcs.items()
                      if arc['destination'] == 'extP'}
    admitted = dispersed = 0
    for tick in range(first_tick, 180*tps-1):
        possible = min(slot_count(receive, tick, tps), sum(slot_count(rate, tick, tps)
                       for e, rate in interior_rates.items()
                       if e != case['closed_door'] or tick < int(case['close_s'])*tps))
        admitted, dispersed = (min(admitted + possible, cap + dispersed),
                               min(admitted, dispersed + slot_count(drain, tick, tps)))
    return admitted


def verify_ledgers(directory):
    cases = keyed(directory, 'cases', 'key')
    runs = keyed(directory, 'runs', 'case_id', 'policy')
    groups = keyed(directory, 'groups', 'case_id', 'policy', 'group')
    stores = keyed(directory, 'stores', 'case_id', 'policy', 'store')
    links = keyed(directory, 'links', 'case_id', 'policy', 'arc')
    side = keyed(directory, 'side_policy_cut', 'case_id', 'policy')
    q2 = keyed(directory, 'q2_blocking', 'open_case', 'blocked_case')
    q4 = keyed(directory, 'q4_pairs', 'case_id')
    cuts = keyed(directory, 'necessary_cuts', 'case_id', 'cut_id')
    trace_rows = keyed(directory, 'boundary_trace', 'case_id', 'policy', 'seconds', 'crossing_arc', 'group')
    trace = defaultdict(list)
    for (case, policy, *_), row in trace_rows.items():
        trace[case, policy].append(row)
    policies = ('staff', 'prompt')
    audiences = {g: n for g, n in GROUPS.items()}
    expected = {(case, p) for case in cases for p in policies}
    require(len(cases) == 36 and runs.keys() == side.keys() == expected, 'run/side/case keys')
    require(groups.keys() == {(*k, g) for k in expected for g in audiences}, 'group keys')
    require(stores.keys() == {(*k, s) for k in expected for s in STORES}, 'holding-area keys')
    require(links.keys() == {(*k, e) for k in expected for e in (*BASE_ARCS, 'B_stair')}, 'link keys')
    require(trace.keys() == {(c, p) for c in TRACED for p in policies}, 'traced-run keys')
    require(q4.keys() == cases.keys() and len(q2) == 20, 'comparison keys')
    require(cuts.keys() == {(c, k) for c in cases for k in ('O_access', 'lower_hall', 'all_boundary')},
            'necessary-cut keys')

    for (case, p), rr in runs.items():
        lab = f'{case}/{p}'
        c = cases[case]
        require(count(c, 'audience_n') == sum(audiences.values()), f'{lab}: audience denominator')
        require(not rr['workers_clearance_s'] and rr['audience_access'] == c['assistance'],
                f'{lab}: staffing/accommodation scope')
        horizon = Fraction(c['horizon_s'])
        require(horizon >= 180 and Fraction(c['strict_clock_s']) == 180-Fraction(1, int(c['tps'])),
                f'{lab}: wrong strict clock')
        by_group = {g: groups[case, p, g] for g in audiences}
        for g, n in audiences.items():
            z = by_group[g]
            require(count(z, 'group_n') == n, f'{lab}/{g}: population')
            previous = 0
            tt = num(z['clearance_s'])
            if tt is not None:
                require(0 < tt <= horizon, f'{lab}/{g}: clearance outside horizon')
            for suffix, clock in [('strict', Fraction(c['strict_clock_s'])), ('180', 180), ('horizon', horizon)]:
                state = {s: count(z, s + '_' + suffix) for s in STATES}
                out = state['exited']
                require(sum(state.values()) == n and n-out == count(z, 'remaining_' + suffix)
                        and previous <= out and (out == n) == (tt is not None and tt <= clock),
                        f'{lab}/{g}: {suffix} volume, timing or conservation')
                require(state['awaiting_assistance'] == (n if g == 'A' and c['assistance'] != 'assumed_available' else 0),
                        f'{lab}/{g}: missing assistance remains on roster')
                previous = out
            require(0 <= Fraction(z[WAIT_FIELDS[1]]) <= Fraction(z[WAIT_FIELDS[0]]), f'{lab}/{g}: wait subset')
            learned = num(z['first_understood_at_decision_s'])
            lead = num(c['earliest_understand_clock_s'])
            require(learned is None or (lead is not None and lead <= learned < horizon), f'{lab}/{g}: foresight')
        for field in COUNT_FIELDS + WAIT_FIELDS:
            require(Fraction(rr[field]) == sum(Fraction(z[field]) for z in by_group.values()), f'{lab}: sum {field}')
        t = num(rr['clearance_s'])
        completions = [num(z['clearance_s']) for z in by_group.values()]
        require(t == (max(completions) if None not in completions else None), f'{lab}: audience last crossing')
        access = rr['audience_access']
        status = ('observed' if t is not None else 'unknown_access' if access == 'unknown' else
                  'unreachable' if access == 'unreachable' else 'right_censored')
        known_late = any(count(z, 'remaining_strict') for g, z in by_group.items()
                         if g != 'A' or access == 'assumed_available')
        verdict = ('not_under_180' if access == 'unreachable' or known_late else
                   'unresolved' if status != 'observed' else 'under_180')
        require(rr['completion_status'] == status and rr['deadline_verdict'] == verdict,
                f'{lab}: completion/strict verdict')
        by_zone = {s: stores[case, p, s] for s in STORES}
        by_arc = {e: links[case, p, e] for e in (*BASE_ARCS, 'B_stair')}
        stop = t if t is not None else horizon
        require((stop * int(c['tps'])).denominator == 1, f'{lab}: ledger clock off grid')
        live = verify_stock(lab, c, stop, by_zone, by_arc)
        require(live == count(rr, 'remaining_horizon'), f'{lab}: building inventory')
        crossed = 0
        for b in ('F', 'P', 'D'):
            z = stores[case, p, 'ext' + b]
            n = count(rr, 'finished_' + b)
            require(count(z, 'admitted') == n and 0 <= n-count(z, 'drained') <= count(z, 'peak_reserved'),
                    f'{lab}: exterior inventory {b}')
            crossed += n
        require(sum(audiences.values())-crossed == count(rr, 'remaining_horizon'), f'{lab}: boundary total')
        for field in WAIT_FIELDS + ('rerouted',):
            require(sum(Fraction(stores[case, p, s][field]) for s in STORES) == Fraction(rr[field]),
                    f'{lab}: holding-area sum {field}')
        x = side[case, p]
        need, loose, tight = (count(x, field) for field in ('required_side',
                              'clock_free_stock_drain_upper', 'after_stock_drain_upper'))
        require(loose == count(x, 'exterior_space_count')+180*count(x, 'exterior_drain_per_s')
                and count(x, 'exterior_space_count') >= count(stores[case, p, 'extP'], 'peak_reserved')
                and count(x, 'edge_only_upper') >= count(x, 'after_shared_rate_upper') >= tight
                and tight <= loose
                and count(x, 'unserved_lower_strict') == max(0, need-tight)
                and count(x, 'clock_free_unserved_lower') == max(0, need-loose)
                and count(x, 'clock_free_excludes') == int(need > loose), f'{lab}: side-cut accounting')
        step = count(x, 'saturated_step_upper')
        first = count(x, 'first_optimistic_offer_tick') if need else 180*int(c['tps'])-1
        require(0 <= first < 180*int(c['tps']) and step <= tight
                and step == independent_side_envelope(c, by_zone['extP'], by_arc, first)
                and count(x, 'saturated_unserved_lower_strict') == max(0, need-step),
                f'{lab}: saturated side-receiver envelope')
        nside = count(x, 'side_completed_through_horizon')
        require(nside == count(rr, 'finished_P') <= need and (t is None or nside == need)
                and (step >= need or verdict != 'under_180'), f'{lab}: side-cut scope')
        if case in TRACED:
            totals = audit_crossings(trace[case, p], c, c['closed_door'], int(c['close_s']), by_group)
            require(all(totals[b] == count(rr, 'finished_' + b) for b in ('F', 'P', 'D'))
                    and totals['strict'] <= step, f'{lab}: crossing totals / cut')
            require(all(totals[e] == count(by_arc[e], 'moved') for e, (_, dst) in BASE_ARCS.items()
                        if dst in EXTERIOR), f'{lab}: crossing totals by boundary arc')
            verify_receiving_trace(trace[case, p], c, stop, by_zone, by_arc)

    for (c, k), row in cuts.items():
        need = {'O_access': audiences['O'], 'lower_hall': audiences['O']+audiences['M']+audiences['A'],
                'all_boundary': sum(audiences.values())}[k]
        top = count(row, 'after_exterior_stock_drain_upper')
        require(count(row, 'required_count') == need
                and count(row, 'edge_only_upper') >= count(row, 'after_shared_rate_upper') >= top
                and int(row['margin_count']) == top-need and count(row, 'excludes_strict_deadline') == int(top < need)
                and (top >= need or all(runs[c, p]['deadline_verdict'] != 'under_180' for p in policies)),
                f'{c}/{k}: capacity-cut accounting')
    for c, row in q4.items():
        a, b = (runs[c, p] for p in policies)
        audit_deltas(row, a, b, c)
        require(all(cases[c][k] == row[k] for k in ('roster_sha256', 'controls_sha256', 'physical_state'))
                and all((row[p+'_clearance_s'], row[p+'_verdict']) == (r['clearance_s'], r['deadline_verdict'])
                        for p, r in zip(policies, (a, b))), f'{c}: Q4 join')
    for (c, d), row in q2.items():
        a, b = runs[c, 'staff'], runs[d, 'staff']
        audit_deltas(row, a, b, d)
        require(cases[c]['roster_sha256'] == cases[d]['roster_sha256'] and not cases[c]['closed_door']
                and row['closed_door'] == cases[d]['closed_door'] and row['close_s'] == cases[d]['close_s']
                and all(row[p+'_'+k] == r[k] for p, r in [('baseline', a), ('blocked', b)]
                        for k in ('clearance_s', 'remaining_180')), f'{d}: Q2 join')
    return dict(runs=len(runs), store_rows=len(stores), link_rows=len(links),
                traced_runs=len(trace), crossing_rows=len(trace_rows),
                q2_pairs=len(q2), q4_pairs=len(q4))
