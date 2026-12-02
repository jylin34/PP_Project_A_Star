#!/usr/bin/env python3
"""Exercise adaptive flush with all accounting modes and profile modes."""
import itertools,json,subprocess,sys,tempfile
from pathlib import Path
exe=sys.argv[1];count=0;totals={k:0 for k in ('flush_capacity','flush_periodic','flush_sender_idle','flush_receiver_idle','flush_priority')}
policies=('fixed','idle-aware','priority-aware')
credits=('baseline','batch-register','batch-retire','batch-all')
def run(args,m,c,prof):
    global count
    r=json.loads(subprocess.check_output([exe,'--algorithm','hda','--verify','1','--message-policy',m,'--credit-policy',c,'--profile-workflow',str(prof),*args],text=True,timeout=15));count+=1
    assert r['verified'] and r['message_policy']==m and r['credit_policy']==c
    assert r['remote_messages']==r['inbox_received'] and sum(r[k] for k in totals)==r['remote_batches']
    assert r['residence_messages']==(r['remote_messages'] if prof else 0)
    if r['residence_messages']:assert 0<=r['residence_sum_ns']/r['residence_messages']<=r['residence_max_ns']+1e-6
    if m=='fixed':assert not r['flush_receiver_idle'] and not r['flush_priority']
    if m=='idle-aware':assert not r['flush_priority']
    for k in totals:totals[k]+=r[k]
    assert r['credit_registered']+int(r['heuristic_calls']>0)==r['credit_retired']
    if prof:
        assert all(sum(b['ns'] for b in w['blocks'].values())==w['elapsed_ns'] for w in r['workflow_workers'])
        assert sum(w['blocks']['credit_atomic']['calls'] for w in r['workflow_workers'])==r['credit_atomic_ops']
    return r
with tempfile.TemporaryDirectory() as d:
    n,e=Path(d)/'n.csv',Path(d)/'e.csv'
    n.write_text('id,lat,lon\n'+''.join(f'{v},24.8,120.97\n' for v in range(14)))
    arcs=[(0,v,10+v) for v in range(1,12)]+[(v,12,20-v) for v in range(1,12)]+[(v,0,1) for v in range(1,12)]+[(v,v+1,1) for v in range(1,11)]
    e.write_text('from,to,weight\n'+''.join(f'{u},{v},{w}\n' for u,v,w in arcs))
    for t,b,prune,m,c in itertools.product((1,2,4,8),(1,32),(0,1),policies,credits):
        for goal in (0,12,13):
            run(['--nodes',str(n),'--edges',str(e),'--start','0','--goal',str(goal),'--threads',str(t),'--hash','mod','--batch',str(b),'--prune',str(prune)],m,c,0)
    for t,h,m,c,prof in itertools.product((2,4,8),('mixed','azobrist'),policies,('baseline','batch-all'),(0,1)):
        run(['--grid','64','--seed','7','--density','0.1','--threads',str(t),'--hash',h,'--batch','32','--flush-interval','32'],m,c,prof)
    assert totals['flush_receiver_idle']>0
    # Priority activation is schedule-dependent; report coverage, don't assert a race outcome.
print(f'PASS {count} message-policy regression runs; flush coverage {totals}')
