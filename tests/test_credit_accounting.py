#!/usr/bin/env python3
"""Conservation, exact operation counts, Dijkstra and boundary regression."""
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

POLICIES = ('baseline', 'batch-register', 'batch-retire', 'batch-all')
EXE = sys.argv[1]
count = 0

def run(args, policy, profile):
    global count
    r = json.loads(subprocess.check_output([EXE, '--algorithm', 'hda', '--verify', '1',
        '--credit-policy', policy, '--profile-workflow', str(profile), *args], text=True, timeout=10))
    count += 1
    assert r['verified'] and r['credit_policy'] == policy
    assert r['remote_messages'] == r['inbox_received']
    reg, ret = r['credit_registered'], r['credit_retired']
    ro, do = r['credit_register_ops'], r['credit_retire_ops']
    assert ro <= reg and do <= ret and r['credit_atomic_ops'] == ro + do
    if r['expanded_nodes'] or r['heuristic_calls']:
        assert ret == reg + 1
    else:
        assert reg == ret == ro == do == 0
    if policy in ('baseline', 'batch-retire'): assert ro == reg
    if policy in ('baseline', 'batch-register'): assert do == ret
    if profile:
        ws = r['workflow_workers']
        assert sum(w['blocks']['credit_atomic']['calls'] for w in ws) == ro+do
        assert all(sum(b['ns'] for b in w['blocks'].values()) == w['elapsed_ns'] for w in ws)
    return r

with tempfile.TemporaryDirectory() as d:
    nodes, edges = Path(d)/'nodes.csv', Path(d)/'edges.csv'
    # High fan-out crosses a buffer threshold mid-expansion. Back edges and
    # competing paths force duplicate rejection; vertex 13 is isolated.
    nodes.write_text('id,lat,lon\n' + ''.join(f'{v},24.8,120.97\n' for v in range(14)))
    arcs = [(0,v,10+v) for v in range(1,12)] + [(v,12,20-v) for v in range(1,12)]
    arcs += [(v,0,1) for v in range(1,12)] + [(v,v+1,1) for v in range(1,11)]
    edges.write_text('from,to,weight\n' + ''.join(f'{u},{v},{w}\n' for u,v,w in arcs))
    for p,h,batch,prune in itertools.product((1,2,4,8), ('mod','mixed'), (1,4,32), (0,1)):
        for s,t in ((0,12),(0,13),(0,0)):
            args=['--nodes',str(nodes),'--edges',str(edges),'--start',str(s),'--goal',str(t),
                  '--threads',str(p),'--hash',h,'--batch',str(batch),'--flush-interval','8','--prune',str(prune)]
            results=[run(args,k,0) for k in POLICIES]
            assert len({(r['found'],r['path_cost']) for r in results})==1
    for p,h,prune in itertools.product((1,2,4,8),('azobrist','mixed'),(0,1)):
        args=['--grid','64','--seed','7','--density','0.1','--threads',str(p),'--hash',h,'--prune',str(prune)]
        for k in POLICIES:
            run(args,k,1)
    # Single-worker deterministic work: registration batching must reduce RMWs.
    args=['--nodes',str(nodes),'--edges',str(edges),'--start','0','--goal','13','--threads','1','--prune','0']
    b=run(args,'baseline',0); opt=run(args,'batch-all',0)
    assert b['expanded_nodes']==opt['expanded_nodes'] and b['credit_registered']==opt['credit_registered']
    assert opt['credit_register_ops'] < b['credit_register_ops']
    # Deterministic duplicate inbox rejection: only one remote owner and no
    # pruning; many duplicate messages arrive in a single sender-side batch.
    # Validate actual retire reduction on a graph with parallel arcs and a
    # large batch (all 24 copies sent together).
    edges.write_text('from,to,weight\n' + '0,1,1\n'*24)
    args=['--nodes',str(nodes),'--edges',str(edges),'--start','0','--goal','13','--threads','2','--hash','mod','--batch','32','--prune','0']
    b=run(args,'baseline',0); opt=run(args,'batch-retire',0)
    assert b['credit_registered']==opt['credit_registered'] and opt['credit_retire_ops']<b['credit_retire_ops']
print(f'PASS {count} credit policy regression runs')
