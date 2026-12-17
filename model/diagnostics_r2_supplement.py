"""Extra paired diagnostics for CMCM r2. Python 3.10+ standard library.
Run: python -B model/diagnostics_r2_supplement.py . NEW_EMPTY_OUTPUT_OUTSIDE_REPO
Only a trusted local r2 checkout is needed. No downloaded code or changed sources.
"""
import csv
import hashlib
import sys
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

def inputs():
    """Validate the requested checkout before loading either model module."""
    if len(sys.argv) != 3 or not __debug__:
        raise SystemExit(__doc__)
    root, out = (Path(path).resolve() for path in sys.argv[1:])
    expected = {
        'paired_network': {'fd2a7e5f6fa5c4835b8e0a5c4d40efcfbe48aa364d2fc27569cba97085f39a0f'},
        'paired_cases': {
            'd3ad8d8180962a1da2335b22bc878e12a3bcc1dd2112a4d6cc39a22aed815015',  # 9294c62
            'ba34fea722371894866ccdfd8d9bfe83c193c3bb749054a021ce6b60ab5ccf49',  # B12 docstring only
        },
    }
    for name, digests in expected.items():
        data = (root / 'model' / (name+'.py')).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() not in digests:
            raise SystemExit('Unexpected R2 model source: '+name)
    if out.is_relative_to(root):
        raise SystemExit('Keep output outside the original checkout.')
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise SystemExit('Choose a new output directory to avoid replacing results.')
    return root, out


if __name__ == '__main__':
    root, out = inputs()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / 'model'))

import paired_cases as pc
import paired_network as pn

def rows(name):
    with (root/'results'/('r2_'+name+'.csv')).open(encoding='utf-8',newline='') as f:
        return list(csv.DictReader(f))

def write(name, data):
    with (out/(name+'.csv')).open('w',encoding='utf-8',newline='') as f:
        w = csv.DictWriter(f, list(data[0]), lineterminator='\n')
        w.writeheader()
        w.writerows(data)

P = ('P0','P1','P2','P3')
original = pn._allocate
mark = pc._mark

def allocation(mode, offset):
    """One fresh cursor per run. No changes to non-side-bank merges."""
    cursor = offset
    def allocate(offers, available, order, rule, tick):
        nonlocal cursor
        if order != P or rule != 'round_robin':
            return original(offers,available,order,rule,tick)
        if mode == 'tick':
            return original(offers,available,order,rule,tick+offset)
        assert mode == 'served'
        result = dict.fromkeys(P,0)
        assert 0 <= available <= sum(offers.get(k,0) for k in P)
        while available:
            key = P[cursor]
            cursor = (cursor+1)%len(P)
            if result[key] < offers.get(key,0):
                result[key] += 1
                available -= 1
        return result
    return allocate

def rank(pid, label):
    return hashlib.sha256(f'check-r2/{label}/{pid}'.encode()).digest()

def sim(c,policy,mode='tick',offset=0,tie='asc',cue_seed=0,keep=False):
    roster = pc.make_roster(c)
    people = {p.pid:p for p in roster}
    st, arc = pc.network(c)
    # Relabel for breaking ties only. Routing sees the ORIGINAL person's ID.
    ordered = [p.pid for p in roster]
    if tie=='desc':
        ordered.reverse()
    elif tie=='hash':
        ordered.sort(key=lambda pid:rank(pid,'tie'))
    else:
        assert tie=='asc'
    alias = {i:pid for i,pid in enumerate(ordered)}
    remapped = tuple(replace(people[pid],pid=i) for i,pid in alias.items())
    choose = pc.router(c,policy)
    def router(person,node,prev,now):
        orig=people[alias[person.pid]]
        ans=choose(orig,node,prev,now)
        if keep and not prev and ans.understood and ans.arc[0] in ('P','F'):
            bank=ans.arc[0]
            best=bank+str(mark(orig.pid,bank)%(5 if bank=='F' else 4))
            if best!=c.closed_door:
                ans=replace(ans,arc=best)
        return ans
    eligible = [p.pid for p in roster if p.group in ('M','O') and mark(p.pid,'floor-route')%100 >= 20]
    assert len(eligible)==806
    perm = sorted(eligible,key=lambda i:rank(i,'cue-'+str(cue_seed))) if cue_seed else eligible
    cue = {i:mark(j,'cue') for i,j in zip(eligible,perm)}
    def moved_mark(i,axis):
        return cue[i] if axis=='cue' and i in cue else mark(i,axis)
    with patch.object(pn,'_allocate',allocation(mode,offset)),patch.object(pc,'_mark',moved_mark):
        r=pn.run(st,arc,remapped,router,closure=c.closure(),allocation=c.allocation,
                 horizon_s=c.horizon_s,ticks_per_s=c.tps)
    g=r['groups'].values()
    responded=sum(a.get('prompted',0) for a in g)
    required=204+sum(v%100<policy.response for v in cue.values())
    assert len(roster)==sum(a['n'] for a in g)==1329
    assert r['clearance_tick'] is None or sum(r['edge_count'][k] for k in P)==required
    seconds = None if r['clearance_tick'] is None else r['clearance_tick']/c.tps
    assert seconds is None or (seconds<180)==(r['verdict']=='under_180')
    return dict(profile=c.profile,closed=c.closed_door or 'open',ticks_per_s=c.tps,policy=policy.name,
                response_pct=policy.response,prompted=responded,required_P=required,
                allocator=mode,offset=offset,tie=tie,cue_seed=cue_seed,keep_available_choice=int(keep),T_s=seconds,
                verdict=r['verdict'],status=r['completion_status'],
                left_strict=sum(a['remaining_strict'] for a in g),
                left_180=sum(a['remaining_180'] for a in g),
                left_horizon=sum(a['remaining_horizon'] for a in g),
                waiting_person_s=sum(a.get('wait_ticks',0) for a in g)/c.tps)

def main():
    pairs=rows('q4_pairs')
    faster=[r for r in pairs if r['comparison'].startswith('faster')]
    assert len(pairs)==36 and len(faster)==14
    assert all('extP' in r['stores_worse_on_any_check'].split(';') for r in faster)
    print('q4',Counter(r['comparison'] for r in pairs),'faster_with_group_flag',
          sum(bool(r['groups_worse_on_any_check']) for r in faster))
    scope=rows('door_scope')
    gaps=[r for r in scope if int(r['A_without_modeled_route_after_closure'])]
    assert len(gaps)==8 and all(r['closed_door']=='F1' and r['A_remaining_horizon']=='3' for r in gaps)
    write('access_check',[dict(tps=r['ticks_per_s'],door=r['closed_door'],close_s=r['close_s'],
          policy=r['policy'],original_status=r['completion_status'],initial_access=r['audience_access'],
          post_closure_A_access='no_modeled_alternative' if int(r['A_without_modeled_route_after_closure'])
                                else 'sole_edge_not_lost_for_remaining_A',
          A_missing_route=r['A_without_modeled_route_after_closure'],A_remaining_horizon=r['A_remaining_horizon'])
          for r in scope])
    loaded=[]
    for tps in (1,2):
        for mode in ('tick','served'):
            for offset in range(4):
                give=allocation(mode,offset)
                counts=Counter()
                for k in range(8):
                    offers={key:pn.slots(Fraction(3,2),k,tps) for key in P}
                    budget=min(sum(offers.values()),pn.slots(5,k,tps))
                    counts.update(give(offers,budget,P,'round_robin',k))
                loaded.append(dict(ticks_per_s=tps,allocator=mode,offset=offset,**dict(counts)))
    write('saturation',loaded)
    alloc=[]
    for tps in (1,2):
        for door in ('','P0','P1','P2','P3'):
            c=pc.Case('test',closed_door=door,tps=tps)
            for mode in ('tick','served'):
                for offset in range(4):
                    for policy in (pc.STAFF,pc.prompt(c)):
                        d=sim(c,policy,mode=mode,offset=offset)
                        if mode=='tick' and offset==0:
                            base,=[a for a in scope if a['closed_door']==(door or 'open') and a['close_s'] in ('','0')
                                   and a['ticks_per_s']==str(tps) and a['policy']==policy.name]
                            assert d['T_s']==float(base['clearance_s'])
                            assert d['left_strict']==int(base['remaining_strict'])
                        alloc.append(d)
    write('allocator',alloc)
    ties=[]
    for door in ('','P0','P1','P2','P3','F0'):
        c=pc.Case('test',closed_door=door)
        for order in ('asc','desc','hash'):
            for policy in (pc.STAFF,pc.prompt(c)):
                ties.append(sim(c,policy,tie=order))
    write('tie_order',ties)
    preferences=[]
    for door in ('P0','P1','P2','P3','F0','F2','F3','F4'):
        c=pc.Case('test',closed_door=door)
        for pol in (pc.STAFF,pc.prompt(c)):
            for keep in (False,True):
                preferences.append(sim(c,pol,keep=keep))
    write('preferences',preferences)
    scan=[]
    sensitivity=[]
    for profile,pct in (('center',58),('side_slow',13)):
        c=pc.Case('test',profile=profile)
        ref=sim(c,pc.STAFF)
        data=[sim(c,replace(pc.prompt(c),response=n)) for n in range(101)]
        assert data[0]['T_s']==ref['T_s'] and data[0]['waiting_person_s']==ref['waiting_person_s']
        scan.extend(data)
        assert [d['response_pct'] for d in data if d['verdict']=='under_180']==list(range(pct))
        permuted=[sim(c,replace(pc.prompt(c),response=pct),cue_seed=i) for i in range(21)]
        assert len({r['required_P'] for r in permuted})==1
        sensitivity.extend(permuted)
        print(profile,'first_failure',pct,'required',data[pct]['required_P'],'T',data[pct]['T_s'],
              'min/max and seeds', min((d['T_s'],d['cue_seed']) for d in permuted),
              max((d['T_s'],d['cue_seed']) for d in permuted))
    c=pc.Case('test',closed_door='P0')
    p50=[sim(c,pc.prompt(c),cue_seed=i) for i in range(21)]
    assert {r['required_P'] for r in p50}=={615} and {r['prompted'] for r in p50}=={411}
    sensitivity.extend(p50)
    print('P0 50% min, max (T, seed, remaining_180)',
          min((d['T_s'],d['cue_seed'],d['left_180']) for d in p50),
          max((d['T_s'],d['cue_seed'],d['left_180']) for d in p50))
    write('response_scan',scan)
    write('same_count',sensitivity)
    probes=[]
    for managers in (0,6,12):  # code dependency probe only
        c=pc.Case('managers',closed_door='F0',audience_managers=managers)
        probes.append(dict(managers_input=managers,**sim(c,pc.STAFF)))
    assert {(d['T_s'],d['waiting_person_s']) for d in probes}=={(178,77535)}
    write('manager_input',probes)
    side=pc.Case('bounds',profile='side_slow')
    for n in (12,13,50):
        b=pc.side_policy_cut(side,pc.make_roster(side),replace(pc.prompt(side),response=n))
        assert b['saturated_step_upper']==348
        assert b['clock_free_stock_drain_upper']==390
    print('Synthetic diagnostics OK')
if __name__=='__main__':
    main()
