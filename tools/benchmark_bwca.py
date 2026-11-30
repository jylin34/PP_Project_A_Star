#!/usr/bin/env python3
"""Controlled HDA* credit-accounting ablation. Standard library only."""
import argparse
import datetime as dt
import html
import json
import os
import platform
import random
import statistics as st
import subprocess
from collections import defaultdict
from pathlib import Path
from benchmark import ROOT, EXE, grid_workloads, osm_workloads, sha256
from profile_hda import write_csv, git_info

POLICIES = ('baseline', 'batch-register', 'batch-retire', 'batch-all')
METRICS = ('time_ms','expanded_nodes','generated_nodes','remote_messages','remote_batches','inbox_received',
           'communication_overhead','load_balance','load_balance_expanded','credit_register_ops','credit_retire_ops',
           'credit_atomic_ops','credit_registered','credit_retired')


def run(job, threads, h, repeat, policy, prof, a):
    cmd = [str(EXE),'--algorithm','hda','--verify','1','--threads',str(threads),'--hash',h,
           '--credit-policy',policy,'--profile-workflow',str(int(prof)),'--profile-heuristic','0',
           '--start',str(job['start']),'--goal',str(job['goal']),'--tile',str(a.tile),'--batch',str(a.batch),
           '--flush-interval',str(a.flush_interval),'--prune',str(int(not a.no_prune))] + job['graph_options']
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=a.timeout)
    if proc.returncode: raise RuntimeError(f'{cmd}\n{proc.stdout}\n{proc.stderr}')
    r = json.loads(proc.stdout)
    if not r['verified'] or r['credit_policy'] != policy or r['remote_messages'] != r['inbox_received']:
        raise RuntimeError('verification, policy or remote credit mismatch')
    reg,ret=r['credit_registered'],r['credit_retired']
    ro,do=r['credit_register_ops'],r['credit_retire_ops']
    if ret != reg + int(job['start'] != job['goal']) or ro>reg or do>ret or r['credit_atomic_ops'] != ro+do:
        raise RuntimeError('credit conservation mismatch')
    if (policy in ('baseline','batch-retire') and ro!=reg) or (policy in ('baseline','batch-register') and do!=ret):
        raise RuntimeError('unexpected batching in per-item policy')
    row = {k:job[k] for k in ('family','grid_size','dataset','seed','query_id','start','goal')}
    row.update(threads=threads,hash=h,repeat=repeat,credit_policy=policy,mode='profiled' if prof else 'unprofiled',
               found=r['found'],path_cost=r['path_cost'],verified=r['verified'],**{k:r[k] for k in METRICS})
    row['atomic_ops_per_expanded'] = ratio(r['credit_atomic_ops'],r['expanded_nodes'])
    row['atomic_ops_per_credit'] = ratio(r['credit_atomic_ops'],reg+ret)
    row['register_ops_per_credit'] = ratio(ro,reg)
    row['retire_ops_per_credit'] = ratio(do,ret)
    row['credit_atomic_ns'] = row['worker_elapsed_ns'] = ''
    if prof:
        ws=r['workflow_workers']
        if len(ws)!=threads or any(sum(b['ns'] for b in w['blocks'].values())!=w['elapsed_ns'] for w in ws):
            raise RuntimeError('worker profiling mismatch')
        if sum(w['blocks']['credit_atomic']['calls'] for w in ws)!=r['credit_atomic_ops']:
            raise RuntimeError('atomic scope counter mismatch')
        row['credit_atomic_ns']=sum(w['blocks']['credit_atomic']['ns'] for w in ws)
        row['worker_elapsed_ns']=sum(w['elapsed_ns'] for w in ws)
    return row


def ratio(x,y): return x/y if y else ''
def median(vals):
    v=[x for x in vals if x!='']
    return st.median(v) if v else ''


def summarize(runs,out):
    keys=('family','grid_size','dataset','seed','query_id','start','goal','threads','hash','mode')
    groups=defaultdict(list)
    for r in runs: groups[tuple(r[k] for k in keys)+(r['credit_policy'],)].append(r)
    q=[]; lookup={}
    for k,rr in sorted(groups.items()):
        row=dict(zip(keys+('credit_policy',),k));row['repeats']=len(rr)
        for field in (*METRICS,'atomic_ops_per_expanded','atomic_ops_per_credit','register_ops_per_credit','retire_ops_per_credit','credit_atomic_ns','worker_elapsed_ns'):
            row[field]=median(r[field] for r in rr)
        lookup[k]=row;q.append(row)
    for row in q:
        k=tuple(row[x] for x in keys)
        b=lookup[k+('baseline',)]
        one=lookup.get(tuple(1 if x=='threads' else row[x] for x in keys)+(row['credit_policy'],))
        row['speedup_vs_baseline']=ratio(b['time_ms'],row['time_ms'])
        row['atomic_reduction']=1-row['credit_atomic_ops']/b['credit_atomic_ops'] if b['credit_atomic_ops'] else ''
        row['expansion_ratio']=ratio(row['expanded_nodes'],b['expanded_nodes'])
        row['scaling_speedup']=ratio(one['time_ms'],row['time_ms']) if one else ''
        row['scaling_efficiency']=row['scaling_speedup']/row['threads'] if one else ''
        row['atomic_ns_per_op']=ratio(row['credit_atomic_ns'],row['credit_atomic_ops']) if row['credit_atomic_ns']!='' else ''
        # Compare independent policy medians on the same query, not ratios of pooled medians.
    write_csv(out/'per_query_summary.csv',q)
    fields=('family','grid_size','threads','hash','mode','credit_policy')
    agg=defaultdict(list)
    for r in q: agg[tuple(r[x] for x in fields)].append(r)
    rows=[]
    for k,rr in sorted(agg.items()):
        row=dict(zip(fields,k));row['queries']=len(rr)
        for field in (*METRICS,'atomic_ops_per_expanded','atomic_ops_per_credit','register_ops_per_credit','retire_ops_per_credit','credit_atomic_ns','worker_elapsed_ns','speedup_vs_baseline',
                      'atomic_reduction','expansion_ratio','scaling_speedup','scaling_efficiency','atomic_ns_per_op'):
            row[field]=median(r[field] for r in rr)
        row['queries_faster']=sum(r['speedup_vs_baseline']!='' and r['speedup_vs_baseline']>1 for r in rr)
        row['speedup_min']=min(r['speedup_vs_baseline'] for r in rr)
        row['speedup_max']=max(r['speedup_vs_baseline'] for r in rr)
        rows.append(row)
    write_csv(out/'summary.csv',rows)
    report=['# BWCA ablation','', 'All runs verified against Dijkstra; baseline means per-item HDA* (same hash and thread count).',
            'Runtime comparisons below use unprofiled runs only. Counters are worker-local and enabled in all variants.',
            'Each query is summarized by repeat median; ratios are computed within query and then summarized by median.',
            'Search schedule is nondeterministic; reduced RMW count and reduced runtime need not be proportional. atomic_ops_per_credit normalizes RMWs by logical credit updates in the same run (baseline = 1).', '',
            '| Dataset | Side | Threads | Hash | Policy | Time ms | Speedup vs baseline | Atomic reduction | RMWs / credit | Expansion ratio | Wins |',
            '|---|---:|---:|---|---|---:|---:|---:|---:|---:|---:|']
    def fmt(v,fmt):return format(v,fmt) if v!='' else 'N/A'
    for r in rows:
        if r['mode']!='unprofiled':continue
        report.append(f"| {r['family']} | {r['grid_size']} | {r['threads']} | {r['hash']} | {r['credit_policy']} | {r['time_ms']:.4f} | {r['speedup_vs_baseline']:.3f} | {fmt(r['atomic_reduction'],'.1%')} | {fmt(r['atomic_ops_per_credit'],'.3f')} | {fmt(r['expansion_ratio'],'.3f')} | {r['queries_faster']}/{r['queries']} |")
    (out/'BWCA_REPORT.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    plot(rows,out,'speedup_vs_baseline','Speedup vs per-item baseline (higher is better)',1)
    plot(rows,out,'atomic_reduction','Atomic RMW reduction (higher is better)',0)
    plot(rows,out,'atomic_ops_per_credit','RMW calls per logical credit update (lower is better)',1)


def plot(rows,out,metric,title,reference):
    data=[r for r in rows if r['mode']=='unprofiled' and r[metric]!='']
    if not data:return
    # Each horizontal row is an explicit dataset/hash/thread configuration.
    groups=defaultdict(dict)
    for r in data:groups[(r['family'],r['grid_size'],r['hash'],r['threads'])][r['credit_policy']]=r[metric]
    lo=min(0,reference,min(r[metric] for r in data));hi=max(reference, max(r[metric] for r in data),0.01)
    if hi==lo:hi=lo+1
    def x(v):return 255+650*(v-lo)/(hi-lo)
    height=110+64*len(groups)
    s=[f'<svg xmlns="http://www.w3.org/2000/svg" width="990" height="{height}" viewBox="0 0 990 {height}">','<rect width="100%" height="100%" fill="white"/>','<g font-family="sans-serif" font-size="12" fill="#263345">',f'<text x="20" y="25" font-size="17" font-weight="bold">{html.escape(title)}</text>']
    colors=['#8996a8','#4777ad','#bf884c','#16805d']
    for j,p in enumerate(POLICIES):s.append(f'<rect x="{20+j*220}" y="39" width="12" height="12" fill="{colors[j]}"/><text x="{38+j*220}" y="50">{p}</text>')
    s.append(f'<path d="M{x(reference)} 65 V{height-20}" stroke="#747474" stroke-dasharray="4 4"/>')
    for i,(k,vals) in enumerate(sorted(groups.items())):
        y=72+64*i;f,n,h,p=k;s.append(f'<text x="20" y="{y+23}">{html.escape(f"{f} {n or chr(45)} | {h} | {p}T")}</text>')
        for j,policy in enumerate(POLICIES):
            if policy not in vals:continue
            v=vals[policy];yy=y+13*j;label=f'{v:.3f}x' if metric=='speedup_vs_baseline' else f'{v:.1%}'
            s.append(f'<rect x="{min(x(v),x(0)):.2f}" y="{yy}" width="{max(1,abs(x(v)-x(0))):.2f}" height="10" fill="{colors[j]}"/><text x="{x(max(0,v))+4:.2f}" y="{yy+9}">{label}</text>')
    s.append('</g></svg>');(out/f'{metric}.svg').write_text('\n'.join(s),encoding='utf-8')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',choices=['grid','osm','both'],default='grid')
    p.add_argument('--sizes',type=int,nargs='+',default=[512,1024]);p.add_argument('--seeds',type=int,nargs='+',default=[7,42]);p.add_argument('--density',type=float,default=.1)
    p.add_argument('--threads',type=int,nargs='+',default=[1,2,4,8]);p.add_argument('--hash-policies',nargs='+',choices=['mod','mixed','zobrist','abstract','azobrist'],default=['azobrist','mixed'])
    p.add_argument('--credit-policies',nargs='+',choices=POLICIES,default=list(POLICIES));p.add_argument('--repeats',type=int,default=3)
    p.add_argument('--max-grid-queries',type=int,default=3);p.add_argument('--max-queries',type=int,default=10)
    p.add_argument('--tile',type=int,default=8);p.add_argument('--batch',type=int,default=32);p.add_argument('--flush-interval',type=int,default=8);p.add_argument('--no-prune',action='store_true')
    p.add_argument('--nodes',type=Path,default=ROOT/'data/osm/nodes.csv');p.add_argument('--edges',type=Path,default=ROOT/'data/osm/edges.csv');p.add_argument('--queries',type=Path,default=ROOT/'data/osm/queries.csv');p.add_argument('--osm-name',default='hsinchu_osm')
    p.add_argument('--include-profile',action='store_true',help='Add separate instrumented diagnostics (doubles runs)')
    p.add_argument('--timeout',type=float,default=180);p.add_argument('--out',type=Path,default=ROOT/'results/bwca');a=p.parse_args()
    if min(a.threads+a.sizes+[a.repeats,a.max_grid_queries,a.max_queries,a.tile,a.batch,a.flush_interval])<1 or max(a.threads)>128 or not 0<=a.density<1 or a.timeout<=0:p.error('invalid numeric parameter')
    if 'baseline' not in a.credit_policies:p.error('include baseline for paired comparisons')
    for name in ('sizes','seeds','threads','hash_policies','credit_policies'):
        v=getattr(a,name)
        if len(set(v))!=len(v):p.error(f'duplicate {name}')
    jobs=list(grid_workloads(a)) if a.dataset in ('grid','both') else []
    if a.dataset in ('osm','both'):jobs+=list(osm_workloads(a))
    matrix=[(j,t,h,r) for j in jobs for t in a.threads for h in a.hash_policies for r in range(a.repeats)]
    if not matrix:p.error('no jobs')
    if a.out.exists() and any(a.out.iterdir()):p.error('output directory not empty; choose a new --out')
    a.out.mkdir(parents=True,exist_ok=True)
    modes=[False,True] if a.include_profile else [False]
    expected=len(matrix)*len(a.credit_policies)*len(modes)
    manifest=dict(status='running',timestamp_utc=dt.datetime.now(dt.timezone.utc).isoformat(),git_revision=git_info('rev-parse','HEAD'),git_status=git_info('status','--porcelain'),binary_sha256=sha256(EXE),platform=platform.platform(),cpu_count=os.cpu_count(),parameters={k:str(v) if isinstance(v,Path) else v for k,v in vars(a).items()},input_sha256={k:sha256(getattr(a,k)) for k in ('nodes','edges','queries')} if a.dataset!='grid' else {},expected_runs=expected)
    mf=a.out/'manifest.json';mf.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    rng=random.Random(20261130);rng.shuffle(matrix);runs=[]
    with (a.out/'checkpoint.jsonl').open('w',encoding='utf-8') as ck:
        for i,(j,t,h,r) in enumerate(matrix,1):
            order=[(k,prof) for k in a.credit_policies for prof in modes];rng.shuffle(order)
            trial=[]
            for k,prof in order:
                row=run(j,t,h,r,k,prof,a);runs.append(row);trial.append(row)
                ck.write(json.dumps(row)+'\n');ck.flush()
            b=trial[0]
            if any(x['found']!=b['found'] or (x['found'] and abs(x['path_cost']-b['path_cost'])>1e-7*max(1,b['path_cost'])) for x in trial):raise RuntimeError('policy path-cost disagreement')
            print(f'[{i}/{len(matrix)}] {j["dataset"]} q{j["query_id"]} {t}T {h} repeat={r}',flush=True)
    write_csv(a.out/'runs.csv',runs);summarize(runs,a.out)
    manifest.update(status='complete',verified_runs=len(runs));mf.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(f'SUCCESS: {len(runs)} verified runs -> {a.out}')

if __name__=='__main__':main()
