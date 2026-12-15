"""Integer-person, finite-receiving network used only for conditional model checks.

Each tick starts with an immutable receiving-space snapshot. A movement reserves
its destination immediately at tick end; a person cannot serve twice in a tick.
Unreleased and unassisted people still occupy their source store. External
queues reserve space but their members have already left the building. No model input in paired_cases is a measured venue value.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import Callable

Rate = int | Fraction


def _count(n):
    return type(n) is int and n >= 0


def _valid_rate(r):
    return (type(r) is int or isinstance(r, Fraction)) and r >= 0


def slots(rate: Rate, tick: int, ticks_per_s: int = 1) -> int:
    """Integral service opportunities (idle opportunities expire)."""
    n, d = rate.as_integer_ratio()
    d *= ticks_per_s
    return (tick + 1) * n // d - tick * n // d


def phased_slots(rate: Rate, tick: int, ticks_per_s: int, phase: Fraction) -> int:
    """Alternative calendar: same long-run rate, shifted fractional offset."""
    n, d = rate.as_integer_ratio()
    d *= ticks_per_s
    den = d * phase.denominator
    offset = d * phase.numerator
    step = n * phase.denominator
    return ((tick + 1) * step + offset) // den - (tick * step + offset) // den


@dataclass(frozen=True)
class Store:
    key: str
    limit: int
    receive: Rate | None = None
    drain: Rate | None = None  # None means inside the modeled building.

    def __post_init__(self):
        if not _count(self.limit):
            raise ValueError('store limit must be a nonnegative integer')
        for value in (self.receive, self.drain):
            if value is not None and not _valid_rate(value):
                raise ValueError('service rates must be nonnegative integers or Fractions')


@dataclass(frozen=True)
class Arc:
    key: str
    src: str
    dst: str
    rate: Rate
    walk_s: int = 0  # destination reservation before eligibility for next arc

    def __post_init__(self):
        if not _valid_rate(self.rate) or not _count(self.walk_s):
            raise ValueError('invalid rate or walk duration')


@dataclass(frozen=True)
class Person:
    pid: int
    group: str
    source: str
    start_s: int
    access: str = 'assumed_available'

    def __post_init__(self):
        if not _count(self.pid) or not _count(self.start_s):
            raise ValueError('IDs and scheduled starts must be nonnegative integers')
        if self.access not in ('assumed_available', 'unknown', 'unreachable'):
            raise ValueError('unrecognized access state')


@dataclass(frozen=True)
class Closure:
    arc: str
    close_s: int
    detect_s: int
    issue_s: int
    understand_s: int  # earliest time of understanding, not automatic receipt

    def __post_init__(self):
        times = (self.close_s, self.detect_s, self.issue_s, self.understand_s)
        if not all(map(_count, times)) or times != tuple(sorted(times)):
            raise ValueError('require causal nonnegative closure/message times')


@dataclass(frozen=True)
class Choice:
    arc: str
    detour_s: int = 0
    prompted: bool = False
    understood: bool = False


@dataclass
class Moving:
    person: Person
    ready: int
    arc: str = ''
    assigned_at: int = 0


Choose = Callable[[Person, str, str, Fraction], Choice]


def classify_interval(lo, hi, *, deadline=180):
    """Strict deadline for a singleton or a bracket (lo, hi]; None is open."""
    if lo is not None and hi is not None and lo > hi:
        raise ValueError('reversed interval')
    if hi is not None and hi < deadline:
        return 'under_180'
    if lo is not None and lo >= deadline:
        return 'not_under_180'
    return 'unresolved'


def _allocate(offers, available, order, allocation, tick):
    """Use one receiving budget, not one budget per feeding link."""
    allowed = {key: 0 for key in order}
    if allocation == 'serial':
        for key in order:
            n = min(available, offers.get(key, 0))
            allowed[key] = n
            available -= n
        return allowed
    cursor = tick % len(order)
    cycle = order[cursor:] + order[:cursor]
    while available:
        before = available
        for key in cycle:
            if allowed[key] < offers.get(key, 0):
                allowed[key] += 1
                available -= 1
                if not available:
                    break
        if available == before:
            break
    return allowed


def run(stores: tuple[Store, ...], arcs: tuple[Arc, ...], roster: tuple[Person, ...],
        choose: Choose, *, closure: Closure | None = None, allocation='round_robin',
        horizon_s=360, ticks_per_s=1, trace=False, audit=False,
        arc_phases=None, reuse_exterior_space=False):
    if not _count(horizon_s) or horizon_s == 0 or type(ticks_per_s) is not int or ticks_per_s not in (1, 2):
        raise ValueError('require a positive integer horizon and 1 or 2 ticks/s')
    if allocation not in ('round_robin', 'serial'):
        raise ValueError('invalid receiving allocation')
    zones = {s.key: s for s in stores}
    edges = {e.key: e for e in arcs}
    if len(zones) != len(stores) or len(edges) != len(arcs) or len({p.pid for p in roster}) != len(roster):
        raise ValueError('duplicate store, edge or person ID')
    if not roster:
        raise ValueError('empty roster')
    inside = {s.key: [] for s in stores if s.drain is None}
    exterior = {s.key: 0 for s in stores if s.drain is not None}
    if any(e.src not in inside or e.dst not in zones or e.src == e.dst or
           (e.dst in exterior and e.walk_s) for e in arcs):
        raise ValueError('invalid arc endpoints or after-boundary walking duration')
    phases = dict(arc_phases or {})
    if (type(reuse_exterior_space) is not bool or any(
            key not in edges or not isinstance(phase, Fraction) or not 0 <= phase < 1
            for key, phase in phases.items())):
        raise ValueError('invalid service calendar or exterior space convention')
    if closure and (closure.arc not in edges or edges[closure.arc].dst not in exterior):
        raise ValueError('closure must be exactly one declared boundary edge')
    if any(p.source not in inside for p in roster):
        raise ValueError('invalid roster source')
    seated = Counter(p.source for p in roster)
    if any(n > zones[key].limit for key, n in seated.items()):
        raise ValueError('initial population exceeds source holding capacity')
    initial_stock = {key: seated[key] for key in zones}
    scheduled = defaultdict(list)
    for p in sorted(roster, key=lambda p: p.pid):
        scheduled[p.start_s*ticks_per_s].append(p)
    inbound = {key: tuple(sorted(e.key for e in arcs if e.dst == key)) for key in zones}
    n_by_group = Counter(p.group for p in roster)
    received = Counter()
    finished = {}  # pid -> end tick; also prevents a duplicate crossing
    waiting_assist = {}
    g_last = {}
    g_stats = {g: Counter() for g in n_by_group}
    z_stats = {z: Counter() for z in zones}
    e_count = Counter()
    flow_trace = []
    first_understanding = {}
    route_trace = []
    before_tick = 180*ticks_per_s - 1
    deadline_tick = 180*ticks_per_s
    end_tick = horizon_s*ticks_per_s
    capture_at = {before_tick, deadline_tick, end_tick}
    snap = {}
    started = set()
    peak_waiting = 0

    def snapshot(now):
        counts = {g: Counter() for g in n_by_group}
        for p in roster:
            if p.pid in finished:
                counts[p.group]['exited'] += 1
            elif p.pid in waiting_assist:
                counts[p.group]['awaiting_assistance'] += 1
            elif p.pid not in started:
                counts[p.group]['not_started'] += 1
        for queue in inside.values():
            for u in queue:
                label = 'walking' if u.ready > now else 'queued'
                counts[u.person.group][label] += 1
        for g, n in n_by_group.items():
            assert sum(counts[g].values()) == n
        return counts

    for tick in range(end_tick):
        now = Fraction(tick, ticks_per_s)
        for p in scheduled.get(tick, ()):
            started.add(p.pid)
            if p.access == 'assumed_available':
                # Release is a change of state, not a new occupant of the zone.
                seated[p.source] -= 1
                inside[p.source].append(Moving(p, tick))
            else:
                waiting_assist[p.pid] = p

        sizes = {**{k: len(q) + seated[k] for k, q in inside.items()}, **exterior}
        requests = defaultdict(list)
        for key, queue in inside.items():
            z_stats[key]['peak_reserved'] = max(z_stats[key]['peak_reserved'], sizes[key])
            for u in queue:
                if u.ready > tick:
                    continue
                ans = choose(u.person, key, u.arc, now)
                e = edges.get(ans.arc)
                if e is None or e.src != key or not _count(ans.detour_s):
                    raise ValueError('policy chose illegal arc or negative detour')
                g = u.person.group
                if ans.prompted and not u.arc:
                    g_stats[g]['prompted'] += 1
                if ans.understood:
                    if closure is None or now < closure.understand_s:
                        raise ValueError('policy used closure information before earliest understanding')
                    first_understanding.setdefault(g, now)
                if u.arc != ans.arc:
                    if u.arc:
                        g_stats[g]['rerouted'] += 1
                        z_stats[key]['rerouted'] += 1
                    if trace:
                        route_trace.append((tick, u.person.pid, key, u.arc, ans.arc,
                                            ans.prompted, ans.understood))
                    u.arc = ans.arc
                    u.assigned_at = tick + ans.detour_s*ticks_per_s
                    u.ready = u.assigned_at
                if u.ready <= tick:
                    requests[u.arc].append(u)
        offered = {}
        for key, queue in requests.items():
            queue.sort(key=lambda u: (u.assigned_at, u.person.pid))
            e = edges[key]
            if closure and key == closure.arc and now >= closure.close_s:
                for u in queue:
                    g_stats[u.person.group]['closed_wait_ticks'] += 1
                z_stats[e.src]['closed_wait_ticks'] += len(queue)
                offered[key] = 0
            else:
                opportunity = (phased_slots(e.rate, tick, ticks_per_s, phases[key]) if key in phases
                               else slots(e.rate, tick, ticks_per_s))
                offered[key] = min(len(queue), opportunity)
            z_stats[e.src]['ready_count'] += len(queue)
        peak_waiting = max(peak_waiting, sum(map(len, requests.values())))
        for stats in z_stats.values():
            stats['peak_ready'] = max(stats['peak_ready'], stats.pop('ready_count', 0))

        accepted = {}
        before_ext = exterior.copy()
        drains = {key: min(q, slots(zones[key].drain, tick, ticks_per_s)) for key, q in exterior.items()}
        for key, st in zones.items():
            ins = inbound[key]
            if not ins:
                continue
            n = sum(offered.get(e, 0) for e in ins)
            receiver = n if st.receive is None else slots(st.receive, tick, ticks_per_s)
            # The sensitivity option drains already-exited people first. It
            # cannot relay a new admission through the exterior in the same tick.
            space = st.limit - sizes[key] + (drains.get(key, 0) if reuse_exterior_space else 0)
            pre_storage = min(n, receiver)
            budget = min(pre_storage, space)
            z_stats[key]['shared_denied_slots'] += n - pre_storage
            z_stats[key]['storage_denied_slots'] += pre_storage - budget
            z_stats[key]['storage_block_ticks'] += pre_storage > budget
            if budget:
                give = _allocate(offered, budget, ins, allocation, tick)
                assert sum(give.values()) == budget
                accepted.update(give)
        for key, drained in drains.items():
            exterior[key] -= drained
            z_stats[key]['drained'] += drained

        moving = []
        leaving = defaultdict(set)
        for key, units in sorted(requests.items()):
            e = edges[key]
            n = accepted.get(key, 0)
            assert 0 <= n <= offered[key]
            for u in units[n:]:
                g_stats[u.person.group]['wait_ticks'] += 1
            z_stats[e.src]['wait_ticks'] += len(units) - n
            if not n:
                continue
            e_count[key] += n
            z_stats[e.dst]['admitted'] += n
            z_stats[e.src]['departed'] += n
            people = units[:n]
            if trace:
                for g, ng in sorted(Counter(u.person.group for u in people).items()):
                    flow_trace.append((tick+1, key, g, ng))
            for u in people:
                p = u.person
                leaving[e.src].add(p.pid)
                if e.dst in exterior:
                    assert p.pid not in finished
                    finished[p.pid] = tick+1
                    exterior[e.dst] += 1
                    received[p.group] += 1
                    if received[p.group] == n_by_group[p.group]:
                        g_last[p.group] = tick+1
                else:
                    moving.append((e.dst, Moving(p, tick+1+e.walk_s*ticks_per_s)))
        for key, ids in leaving.items():
            inside[key] = [u for u in inside[key] if u.person.pid not in ids]
        for key, u in moving:
            inside[key].append(u)
        end_stock = {**{k: len(q) + seated[k] for k, q in inside.items()}, **exterior}
        for key, stock in end_stock.items():
            assert 0 <= stock <= zones[key].limit
            z_stats[key]['peak_reserved'] = max(z_stats[key]['peak_reserved'], stock)
        for key, old in before_ext.items():
            assert exterior[key] == old - drains[key] + sum(
                accepted.get(e, 0) for e in inbound[key])
        if audit:
            live = [u.person.pid for q in inside.values() for u in q]
            partitions = live + list(finished) + list(waiting_assist)
            assert len(partitions) == len(started) and set(partitions) == started
            snapshot(tick+1)
        if tick+1 in capture_at:
            snap[tick+1] = snapshot(tick+1)
        if len(finished) == len(roster):
            for target in sorted(capture_at):
                if target not in snap and target >= tick+1:
                    snap[target] = snapshot(target)
            break

    for key, st in zones.items():
        z = z_stats[key]
        z.update(initial_stock=initial_stock[key], end_stock=end_stock[key], capacity_slots=st.limit)
        assert z['initial_stock'] + z['admitted'] - z['departed'] - z['drained'] == z['end_stock']

    def remaining(g, tick):
        return None if tick not in snap else n_by_group[g] - snap[tick][g]['exited']

    groups = {g: dict(n=n, exited=received[g], remaining_strict=remaining(g, before_tick),
                      remaining_180=remaining(g, deadline_tick), remaining_horizon=remaining(g, end_tick),
                      clearance_tick=g_last.get(g), first_understanding=first_understanding.get(g), **g_stats[g])
              for g, n in n_by_group.items()}
    clearance = max(finished.values()) if len(finished) == len(roster) else None
    access = ('unreachable' if any(p.access == 'unreachable' for p in roster) else
              'unknown' if any(p.access == 'unknown' for p in roster) else 'assumed_available')
    missed_known = before_tick in snap and any(
        p.access == 'assumed_available' and finished.get(p.pid, end_tick+1) > before_tick for p in roster)
    verdict = ('not_under_180' if missed_known or access == 'unreachable' else
               'unresolved' if clearance is None else
               classify_interval(Fraction(clearance, ticks_per_s), Fraction(clearance, ticks_per_s)))
    status = ('observed' if clearance is not None else
              'unknown_access' if access == 'unknown' else
              'unreachable' if access == 'unreachable' else 'right_censored')
    return dict(ticks_per_s=ticks_per_s, horizon_s=horizon_s, clearance_tick=clearance,
                ledger_end_tick=tick+1,
                verdict=verdict, access=access, completion_status=status,
                right_censored=status == 'right_censored',
                groups=groups, zones=z_stats, edge_count=e_count, snapshots=snap,
                peak_waiting=peak_waiting, flows=flow_trace, route_events=route_trace, exit_ticks=finished)
