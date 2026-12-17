"""Versioned synthetic fixture for Q2/Q4b and the Q3 mechanism check.

Numbers are designed stress inputs, not parameter estimates. See B01–B12 in
Q2-Q4配对协议.md for what each assumption can and cannot support.
"""
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from functools import lru_cache
import hashlib
import json

from paired_network import Arc, Choice, Closure, Person, Store, slots


@dataclass(frozen=True)
class Case:
    key: str
    profile: str = 'center'
    closed_door: str = ''
    close_s: int = 0
    observe_delay_s: int = 7
    publish_delay_s: int = 6
    comprehend_delay_s: int = 12
    detour_s: int = 6
    balcony_merge: str = 'F'
    assistance: str = 'assumed_available'
    allocation: str = 'round_robin'
    tps: int = 1
    response: int = 50
    stale_s: int = 0
    release_shift_s: int = 0
    audience_managers: int = 6
    horizon_s: int = 360

    def closure(self):
        if not self.closed_door:
            return None
        detect = self.close_s + self.observe_delay_s
        issue = detect + self.publish_delay_s
        return Closure(self.closed_door, self.close_s, detect, issue, issue + self.comprehend_delay_s)


@dataclass(frozen=True)
class Policy:
    name: str
    response: int = 0  # percentage of stable marks among eligible would-be F users
    stale_s: int = 0
    floor_side_pct: int = 20
    extra_notice_s: int = 0


STAFF = Policy('staff')
Q2_DOORS = ('', 'F0', 'P0')


def state_name(door):
    return {'': 'open', 'F0': 'single_F', 'P0': 'single_P'}[door]


def cases():
    for profile in ('center', 'tight_space', 'side_slow', 'entry_slow'):
        for door in Q2_DOORS:
            yield Case(f'{profile}-{state_name(door)}', profile=profile, closed_door=door)
    for door in ('F0', 'P0'):
        name = state_name(door)
        yield Case(f'in_run-{name}', closed_door=door, close_s=40)
        yield Case(f'late_notice-{name}', closed_door=door, comprehend_delay_s=72)
        yield Case(f'nonbinding_storage-{name}', profile='nonbinding_storage', closed_door=door)
        yield Case(f'clock_half_s-{name}', closed_door=door, tps=2)
    for door in Q2_DOORS:
        name = state_name(door)
        yield Case(f'alt_merge-{name}', closed_door=door, balcony_merge='C')
        yield Case(f'serial-{name}', closed_door=door, allocation='serial')
    yield Case('clock_half_s-open', tps=2)
    yield Case('nonbinding_storage-open', profile='nonbinding_storage')
    yield Case('zero_prompt-open', response=0)
    yield Case('zero_prompt-single_P', closed_door='P0', response=0)
    yield Case('high_prompt-open', response=100)
    yield Case('stale_prompt-single_P', closed_door='P0', stale_s=45)
    yield Case('stale_prompt-in_run_P', closed_door='P0', close_s=40, stale_s=45)
    yield Case('late_start-open', release_shift_s=35)
    yield Case('access_unknown-open', assistance='unknown')
    yield Case('access_unreachable-open', assistance='unreachable')


@lru_cache(maxsize=None)
def _mark(pid, axis):
    # Fixed identity ranks for pairing, not an inferred random behavior law.
    v = hashlib.sha256(f'bailey-method-fixture-r2/{axis}/{pid}'.encode()).digest()
    return int.from_bytes(v[:8], 'big')


def make_roster(case, early_s=0):
    plist = []
    for source, group, n, starts in (
        ('O', 'O', 527, (11, 21, 32, 45)), ('M', 'M', 483, (8, 18, 29, 42)),
        ('B', 'B', 316, (13, 23, 34, 47)), ('M', 'A', 3, (27, 37, 48, 61)),
    ):
        for _ in range(n):
            pid = len(plist)
            start = max(0, starts[_mark(pid, 'start') % 4] + case.release_shift_s - early_s)
            plist.append(Person(pid, group, source, start, case.assistance if group == 'A' else 'assumed_available'))
    return tuple(plist)


def network(case):
    if case.profile not in ('center', 'tight_space', 'side_slow', 'entry_slow', 'nonbinding_storage'):
        raise ValueError('unrecognized physical profile')
    stores = (
        Store('O', 527), Store('M', 486), Store('B', 316),
        Store('L', 70, 11), Store('C', 95, 10), Store('F', 60, 9), Store('D', 27, 3),
        Store('extF', 42, 9, 9), Store('extP', 30, 5, 5), Store('extD', 15, 3, 3),
    )
    if case.profile == 'tight_space':
        limits = {'L': 28, 'C': 40, 'F': 30, 'extP': 6}
        stores = tuple(replace(st, limit=limits.get(st.key, st.limit)) for st in stores)
    if case.profile == 'side_slow':
        stores = tuple(replace(st, drain=2) if st.key == 'extP' else st for st in stores)
    if case.profile == 'nonbinding_storage':
        stores = tuple(replace(st, limit=1329) if st.key not in ('O', 'M', 'B') else st for st in stores)
    arcs = (
        Arc('O_L', 'O', 'L', Fraction(5, 2) if case.profile == 'entry_slow' else 5, 4),
        Arc('M_L', 'M', 'L', 7, 3), Arc('L_C', 'L', 'C', 11, 5),
        Arc('C_F', 'C', 'F', 8, 5), Arc('B_stair', 'B', case.balcony_merge, 5, 12),
        Arc('B_D', 'B', 'D', 3, 13), Arc('D_exit', 'D', 'extD', 3),
        *(Arc(f'F{i}', 'F', 'extF', 2) for i in range(5)),
        *(Arc(f'P{i}', 'C', 'extP', Fraction(3, 2)) for i in range(4)),
    )
    return stores, arcs


def router(case, policy):
    msg = case.closure()
    known_s = (msg.understand_s + policy.extra_notice_s) if msg else None
    close = case.closed_door
    response = policy.response

    def recognized(bank, now, delayed):
        return bool(msg and close.startswith(bank) and now >= known_s + delayed)

    def bank_arc(p, bank, previous, known):
        count = 5 if bank == 'F' else 4
        if previous and not (known and previous == close):
            return Choice(previous, understood=known)
        choices = tuple(f'{bank}{i}' for i in range(count) if not known or f'{bank}{i}' != close)
        e = choices[_mark(p.pid, bank) % len(choices)]
        return Choice(e, case.detour_s if previous else 0, understood=known)

    def choose(p, node, previous, now):
        if node in ('O', 'M', 'L', 'D'):
            return Choice({'O': 'O_L', 'M': 'M_L', 'L': 'L_C', 'D': 'D_exit'}[node])
        if node == 'B':
            return Choice('B_D' if _mark(p.pid, 'balcony-route') % 3 == 0 else 'B_stair')
        if node == 'F':
            if p.group == 'A':
                return Choice('F1')  # specified synthetic alternative, not a venue path
            return bank_arc(p, 'F', previous, recognized('F', now, 0))
        if node == 'C':
            if p.group in ('A', 'B') or previous == 'C_F':
                return Choice('C_F')
            initial_side = _mark(p.pid, 'floor-route') % 100 < policy.floor_side_pct
            responds = p.group != 'B' and not initial_side and (_mark(p.pid, 'cue') % 100 < response)
            if not (previous.startswith('P') or initial_side or responds):
                return Choice('C_F')
            known = recognized('P', now, policy.stale_s if responds else 0)
            ans = bank_arc(p, 'P', previous, known)
            return replace(ans, prompted=True) if responds and not previous else ans
        raise ValueError(f'no modeled route from {node}')
    return choose


def prompt(case):
    return Policy('prompt', case.response, case.stale_s)


def _canonical(value):
    def other(x):
        if isinstance(x, Fraction):
            return str(x)
        raise TypeError(type(x))
    return json.dumps(value, sort_keys=True, separators=(',', ':'), default=other).encode()


def fingerprints(case, roster=None):
    roster = make_roster(case) if roster is None else roster
    st, es = network(case)
    control = dict(stores=list(map(asdict, st)), arcs=list(map(asdict, es)),
                   closure=asdict(case.closure()) if case.closure() else None,
                   detour_s=case.detour_s, allocation=case.allocation, tps=case.tps,
                   horizon_s=case.horizon_s, managers=case.audience_managers)
    return (hashlib.sha256(_canonical(list(map(asdict, roster)))).hexdigest(),
            hashlib.sha256(_canonical(control)).hexdigest())


def _service_bound(case, es, boundary, times):
    """Relaxed cut: optimistically fill every allowed slot, ignore upstream lag."""
    tps = case.tps
    load = [sum(slots(e.rate, t, tps) for e in es
                if not (e.key == case.closed_door and t >= case.close_s*tps)) for t in times]
    accept = sum(n if boundary.receive is None else min(n, slots(boundary.receive, t, tps))
                 for t, n in zip(times, load))
    if boundary.drain is None:
        return sum(load), accept, accept
    # Even though there is no need to free space after a last departure, actual
    # exterior admissions cannot exceed empty space plus all possible drains.
    stock_drain = boundary.limit + sum(slots(boundary.drain, t, tps) for t in times)
    return sum(load), accept, min(accept, stock_drain)


def saturated_receiving_upper(limit, opportunities):
    """Cumulative admissions if every allowed entrance slot is demanded.

    All entrants count at the boundary, then occupy exterior space. The space
    of old occupants that depart in this tick is unavailable until next tick.
    """
    reserved = admitted_total = 0
    for offered, drain_slots in opportunities:
        admitted = min(offered, limit - reserved)
        drained = min(reserved, drain_slots)
        reserved += admitted - drained
        admitted_total += admitted
    return admitted_total


def side_policy_cut(case, roster, policy):
    """Conditional side-bank cut: works for this fixture's no-cross-bank router.

    Membership of P may change with the policy, not the closure clock. A
    blocked P door only causes within-P reassignments. Do not apply this check
    to a policy with abandonment or P/F crossover.
    """
    stores, arcs = network(case)
    side = next(s for s in stores if s.key == 'extP')
    bank = tuple(e for e in arcs if e.dst == side.key)
    prefix = {e.key: e.walk_s for e in arcs}
    choose = router(case, policy)
    committed = [p for p in roster if p.source in ('O', 'M') and p.access == 'assumed_available'
                 and choose(p, 'C', '', Fraction(0)).arc.startswith('P')]
    last_pre_deadline_tick = 180*case.tps-1
    first_tick = min(((p.start_s + prefix[f'{p.source}_L'] + prefix['L_C'])*case.tps + 2
                      for p in committed), default=last_pre_deadline_tick)
    first_tick = min(first_tick, last_pre_deadline_tick)
    candidate_ticks = range(first_tick, last_pre_deadline_tick)
    edge, shared, upper = _service_bound(case, bank, side, candidate_ticks)
    saturated = saturated_receiving_upper(side.limit, (
        (min(slots(side.receive, t, case.tps), sum(slots(e.rate, t, case.tps) for e in bank
             if not (e.key == case.closed_door and t >= case.close_s * case.tps))),
         slots(side.drain, t, case.tps)) for t in candidate_ticks))
    assert saturated <= upper
    # Coarser proof independent of tested slot alignment, dispatch and when
    # the first side user reaches the bank. For integer drain, 180*d is exact
    # service opportunity over a full 180 s, deliberately including equality.
    if type(side.drain) is not int:
        raise ValueError('clock-free bound in this fixture requires integer drain')
    loose = side.limit + 180*side.drain
    return dict(required_side=len(committed), first_optimistic_offer_tick=first_tick if committed else None,
                edge_only_upper=edge, after_shared_rate_upper=shared, after_stock_drain_upper=upper,
                unserved_lower_strict=max(0, len(committed)-upper),
                saturated_step_upper=saturated,
                saturated_unserved_lower_strict=max(0, len(committed)-saturated),
                exterior_space_count=side.limit, exterior_drain_per_s=side.drain,
                clock_free_stock_drain_upper=loose, clock_free_unserved_lower=max(0, len(committed)-loose),
                clock_free_excludes=int(len(committed)>loose))


def cut_checks(case, roster):
    """Relaxed upper bounds on service before the strict integer-model deadline.

    Allow all relevant people to queue already at the cut as soon as the earliest
    relevant person starts. Ignore upstream walking and starvation. For each
    exterior bank bound cumulative admissions also by free initial space + drain.
    Only failure of a necessary cut excludes a deadline; passing is inconclusive.
    """
    stores, arcs = network(case)
    keys = {s.key: s for s in stores}
    tps = case.tps
    stop = 180*tps - 1  # process only completions with end tick strictly before 180s

    def clock(persons):
        return range(min(p.start_s for p in persons)*tps, stop)

    def service(bank, boundary, times):
        return _service_bound(case, [e for e in arcs if e.key in bank], keys[boundary], times)

    o = tuple(p for p in roster if p.source == 'O')
    floor = tuple(p for p in roster if p.source in ('O', 'M'))
    a = service(('O_L',), 'L', clock(o))
    b = service(('L_C',), 'C', clock(floor))
    ext = [service(tuple(e.key for e in arcs if e.dst == s.key), s.key, clock(roster))
           for s in stores if s.drain is not None]
    c = tuple(sum(q[i] for q in ext) for i in range(3))
    return [(label, len(group), *measures) for label, group, measures in (
        ('O_access', o, a), ('lower_hall', floor, b), ('all_boundary', roster, c))]
