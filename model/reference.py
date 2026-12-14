"""Synthetic matched Q2--Q4 modeling reference; not a venue simulation."""
import csv
from collections import Counter, deque
from itertools import product
from pathlib import Path

HORIZON = 240
# Group: ready time, head count, behavior stratum. Synthetic only.
GROUPS = ((0, 442, 'general'), (15, 442, 'general'), (35, 442, 'general'),
          (35, 3, 'assisted'))
POLICIES = {'staff': (1, 3), 'prompt': (1, 2), 'self': (1, 4), 'self_familiar': (2, 5)}  # Share initially assigned B

def study(policy, closed, notice, shared, assisted='available', step=1, horizon=HORIZON, familiar=False, *, earlier_start=None, changed_split=None):
    """Service slots use integral people; output (declaration-relative) seconds."""
    if (policy not in POLICIES or step not in (1, 5) or notice % step
            or horizon % step or horizon < 180 or shared < 0 or notice < 0
            or assisted not in ('available','unknown','unreachable')):
        raise ValueError('invalid synthetic case')
    earlier_start = familiar if earlier_start is None else earlier_start
    changed_split = familiar if changed_split is None else changed_split
    num, den = POLICIES['self_familiar' if policy == 'self' and changed_split else policy]
    ids = ('A','B')
    arrivals = {e: {} for e in ids}
    queues = {e: deque() for e in ids}
    roster = Counter()
    assigned_b = 0
    # general/assisted only; synthetic accessibility assumptions, never inferred from a map.
    for ready, count, group in GROUPS:
        roster[group] += count
        if earlier_start and group == 'general':
            ready = max(0, ready - 5)
        if group == 'assisted' and assisted != 'available':
            continue
        b = (count*num)//den if group == 'general' and not (closed and ready >= notice) else 0
        assigned_b += b
        for e, n in zip(ids, (count-b, b)):
            if n:
                arrivals[e].setdefault(ready+10, []).append([group,n])
    total = sum(roster.values())
    finished = Counter()
    clearance = None
    peak = 0
    remaining_180 = None
    assisted_at_180 = None
    group_clearance = {}
    peak_by_channel = Counter()
    queued_step_seconds = 0
    blocked = 0
    strict_less_180 = None
    for t in range(0,horizon,step):
        for e in ids:
            queues[e].extend(arrivals[e].pop(t,()))
        if closed and t >= notice:
            if queues['B']:
                blocked += sum(n for _,n in queues['B'])
                arrivals['A'].setdefault(t+10,[]).extend(queues['B'])
                queues['B'].clear()
        queued = {e: sum(n for _, n in q) for e, q in queues.items()}
        peak = max(peak, sum(queued.values()))
        for e, n in queued.items():
            peak_by_channel[e] = max(peak_by_channel[e], n)
        queued_step_seconds += step * bool(sum(queued.values()))
        before = sum(finished.values())
        if t+step == 180:
            strict_less_180 = total-before
        # Synchronous service, stable one-second alternating priority;
        # coarse steps aggregate capacity but never borrow future arrivals.
        for sec in range(t,t+step):
            budget=shared
            for e in (ids if sec%2==0 else ids[::-1]):
                lim=min(6 if e=='A' else (0 if closed else 5),budget)
                q=queues[e]
                while lim and q:
                    g,n=q[0]; x=min(n,lim)
                    finished[g]+=x; lim-=x; budget-=x
                    if x==n: q.popleft()
                    else: q[0][1]-=x
        done=sum(finished.values())
        pending=Counter()
        for e in ids:
            for g,n in queues[e]: pending[g]+=n
            for future in arrivals[e].values():
                for g,n in future: pending[g]+=n
        if assisted!='available': pending['assisted']+=roster['assisted']
        assert all(finished[g]+pending[g]==n for g,n in roster.items())
        assert done-before<=step*shared
        if done==total and clearance is None: clearance=t+step
        for g, n in roster.items():
            if finished[g] == n:
                group_clearance.setdefault(g, t+step)
        if t+step==180:
            remaining_180=total-done
            assisted_at_180=roster['assisted']-finished['assisted']
    if assisted == 'unknown': status='unknown_access'
    elif assisted == 'unreachable': status='unreachable'
    elif clearance is None: status='right_censored'
    elif clearance < 180: status='under_180'
    else: status='not_under_180'
    return dict(status=status,clearance_s=clearance,remaining_at_180=remaining_180,
                remaining_strictly_before_180=strict_less_180 if step==1 else None,remaining_at_horizon=total-sum(finished.values()),
                assisted_remaining=roster['assisted']-finished['assisted'],
                general_remaining_at_180=remaining_180-assisted_at_180,
                assisted_remaining_at_180=assisted_at_180,
                general_clearance_s=group_clearance.get('general'),
                assisted_clearance_s=group_clearance.get('assisted'),
                peak_terminal_queue=peak, peak_A=peak_by_channel['A'], peak_B=peak_by_channel['B'],
                positive_queue_step_seconds=queued_step_seconds, initial_B=assigned_b, rerouted_from_B=blocked)


def rows():
    for (closed,notice),shared,step in product(((False,0),(True,0),(True,30),(True,90)),(6,9,12),(1,5)):
        a=study('staff',closed,notice,shared,step=step)
        b=study('prompt',closed,notice,shared,step=step)
        ca,cb=a['clearance_s'],b['clearance_s']
        yield dict(closed=int(closed),notice_s=notice,shared_per_s=shared,step_s=step,
                   **{'staff_'+k:v for k,v in a.items()},**{'prompt_'+k:v for k,v in b.items()},
                   delta_s=None if ca is None or cb is None else cb-ca)

def write_results(directory):
    directory.mkdir(parents=True, exist_ok=True)
    factorial = []
    for closed, notice in ((False, 0), (True, 30)):
        for policy, early, split in product(('staff', 'self'), (False, True), (False, True)):
            if policy == 'staff' and split:
                continue  # staff assignment never changes with familiarity in this reference
            factorial.append(dict(closed=int(closed), notice_s=notice, policy=policy,
                earlier_start=int(early), changed_split=int(split),
                **study(policy, closed, notice, 9, earlier_start=early, changed_split=split)))
    for name, data in (('synthetic_pairs.csv', list(rows())), ('synthetic_q3_factorial.csv', factorial)):
        with (directory / name).open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=data[0], lineterminator='\n')
            w.writeheader()
            w.writerows(data)


if __name__ == '__main__':
    write_results(Path(__file__).resolve().parents[1] / 'results')
