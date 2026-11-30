#!/usr/bin/env python3
"""Test exact exclusive accounting, correctness, and unchanged unprofiled schema."""
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

exe = sys.argv[1]

def check(cmd, p, profile):
    r = json.loads(subprocess.check_output([exe, '--algorithm','hda','--verify','1','--threads',str(p),
         '--profile-workflow',str(int(profile)),*cmd],text=True,timeout=10))
    assert r['verified']
    if profile:
        ws=r['workflow_workers']; assert len(ws)==p
        for w in ws:
            assert sum(b['ns'] for b in w['blocks'].values())==w['elapsed_ns']
            assert all(b['ns']>=0 and b['calls']>=0 for b in w['blocks'].values())
        assert abs(sum(r[k] for k in ('workflow_setup_ms','workflow_parallel_ms','workflow_finalize_ms'))-r['time_ms'])<1e-6
        assert r['remote_messages']==r['inbox_received']
        credit=sum(w['blocks']['credit_atomic']['calls'] for w in ws)
        if sum(w['elapsed_ns'] for w in ws):
            assert credit%2==1 and credit>=2*r['remote_messages']+1
            assert sum(w['blocks']['heuristic']['calls'] for w in ws)+1==r['heuristic_calls']
        else: assert credit==0
    else: assert 'workflow_workers' not in r
    return r['found'],r['path_cost']

count=0
with tempfile.TemporaryDirectory() as tmp:
    nodes=Path(tmp)/'nodes.csv';edges=Path(tmp)/'edges.csv'
    nodes.write_text('id,lat,lon\n0,24.8,120.97\n1,24.8001,120.97\n2,24.8002,120.97\n3,24.8003,120.97\n')
    edges.write_text('from,to,weight\n0,1,20\n1,2,20\n0,2,100\n')
    for p in (1,2,4,8):
        for h in ('mixed','mod','zobrist','abstract','azobrist'):
            for batch,flush in ((1,1),(4,8),(32,32)):
                for s,t in ((0,2),(2,0),(0,3),(0,0)):
                    cmd=['--nodes',str(nodes),'--edges',str(edges),'--start',str(s),'--goal',str(t),
                         '--hash',h,'--batch',str(batch),'--flush-interval',str(flush)]
                    assert check(cmd,p,False)==check(cmd,p,True)
                    count+=2
    for p in (1,2,4,8):
        for prune in ('0','1'):
            cmd=['--grid','64','--seed','7','--density','0.1','--hash','azobrist','--prune',prune]
            assert check(cmd,p,False)==check(cmd,p,True);count+=2
print(f'PASS {count} baseline/profiled HDA* correctness and accounting checks')
