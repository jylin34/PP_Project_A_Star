#!/usr/bin/env python3
"""Paired uninstrumented/instrumented HDA* runs, with exclusive worker timing.
Uses the same workload generators as benchmark.py; no external packages.
"""
import argparse
import csv
import datetime as dt
import html
import json
import os
import platform
import random
import statistics as st
import subprocess
from pathlib import Path
from collections import defaultdict
from benchmark import ROOT, EXE, grid_workloads, osm_workloads, sha256


def write_csv(path, rows):
    if not rows:
        raise ValueError(f'No rows for {path}')
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def git_info(*args):
    r = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def run(job, threads, policy, repeat, profiled, a):
    cmd = [str(EXE), '--algorithm', 'hda', '--threads', str(threads), '--hash', policy,
           '--start', str(job['start']), '--goal', str(job['goal']), '--verify', '1',
           '--profile-workflow', str(int(profiled)), '--profile-heuristic', '0',
           '--tile', str(a.tile), '--batch', str(a.batch), '--flush-interval', str(a.flush_interval),
           '--prune', str(int(not a.no_prune))] + job['graph_options']
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=a.timeout)
    if p.returncode:
        raise RuntimeError(f'{cmd}\n{p.stdout}\n{p.stderr}')
    r = json.loads(p.stdout)
    if not r['verified']:
        raise RuntimeError('Dijkstra verification missing')
    key = dict(dataset=job['dataset'], family=job['family'], grid_size=job['grid_size'], seed=job['seed'],
               query_id=job['query_id'], start=job['start'], goal=job['goal'], threads=threads, hash=policy, repeat=repeat)
    row = dict(key, mode='profiled' if profiled else 'baseline', **{k:r[k] for k in (
        'found','path_cost','verified','time_ms','expanded_nodes','generated_nodes','remote_messages','remote_batches',
        'inbox_received','heuristic_calls','communication_overhead','load_balance','load_balance_expanded','wait_ms_sum')})
    workers = []
    if profiled:
        for k in ('workflow_setup_ms','workflow_parallel_ms','workflow_finalize_ms'):
            row[k] = r[k]
        profiles = r['workflow_workers']
        if len(profiles) != threads: raise RuntimeError('incorrect worker count')
        for w in profiles:
            if sum(b['ns'] for b in w['blocks'].values()) != w['elapsed_ns']:
                raise RuntimeError('exclusive time accounting mismatch')
            for name, b in w['blocks'].items():
                workers.append(dict(key, worker=w['worker'], block=name, ns=b['ns'], calls=b['calls'], worker_elapsed_ns=w['elapsed_ns']))
        row['worker_elapsed_ns'] = sum(w['elapsed_ns'] for w in profiles)
        row['credit_atomic_ops'] = sum(w['blocks']['credit_atomic']['calls'] for w in profiles)
    else:
        for k in ('workflow_setup_ms','workflow_parallel_ms','workflow_finalize_ms','worker_elapsed_ns','credit_atomic_ops'):
            row[k] = ''
    return row, workers


def summarize(runs, workers, out):
    def query_key(r): return (r['family'], r['grid_size'], r['dataset'], r['query_id'], r['threads'], r['hash'])
    pairs = defaultdict(dict)
    for r in runs: pairs[query_key(r)+(r['repeat'],)][r['mode']] = r
    per_query = defaultdict(list)
    for key, pair in pairs.items():
        b,p = pair['baseline'],pair['profiled']
        if b['found'] != p['found'] or (b['found'] and abs(b['path_cost']-p['path_cost']) > 1e-7*max(1,b['path_cost'])):
            raise RuntimeError('profiled/baseline correctness differs')
        per_query[key[:-1]].append((b,p))
    qrows = []
    for key, data in sorted(per_query.items()):
        family,size,dataset,qid,threads,policy = key
        btime = st.median(b['time_ms'] for b,p in data); ptime = st.median(p['time_ms'] for b,p in data)
        qrows.append(dict(family=family,grid_size=size,dataset=dataset,query_id=qid,threads=threads,hash=policy,repeats=len(data),
            baseline_ms=btime,profiled_ms=ptime,profiling_slowdown=ptime/btime if btime else '',
            baseline_expanded=st.median(b['expanded_nodes'] for b,p in data),profiled_expanded=st.median(p['expanded_nodes'] for b,p in data),
            setup_ms=st.median(p['workflow_setup_ms'] for b,p in data),parallel_ms=st.median(p['workflow_parallel_ms'] for b,p in data),
            finalize_ms=st.median(p['workflow_finalize_ms'] for b,p in data),credit_atomic_ops=st.median(p['credit_atomic_ops'] for b,p in data)))
    write_csv(out/'query_summary.csv',qrows)
    timing = defaultdict(list)
    def config(r): return (r['family'],r['grid_size'],r['threads'],r['hash'])
    for r in qrows: timing[config(r)].append(r)
    trows=[]
    for k, rr in sorted(timing.items()):
        f,n,p,h=k
        trows.append(dict(family=f,grid_size=n,threads=p,hash=h,queries=len(rr), **{field: st.median(r[field] for r in rr if r[field]!='') for field in ('baseline_ms','profiled_ms','profiling_slowdown','baseline_expanded','profiled_expanded','setup_ms','parallel_ms','finalize_ms','credit_atomic_ops')}))
    write_csv(out/'timing_summary.csv',trows)
    # Sum exclusive elapsed time over workers within a run; then use equal weights
    # for repeats within query and equal weights for queries within configuration.
    # Unlike independent medians, mean shares preserve the sum-to-one identity.
    byrun=defaultdict(lambda: defaultdict(lambda: [0,0]))
    for r in workers:
        v=byrun[query_key(r)+(r['repeat'],)][r['block']];v[0]+=r['ns'];v[1]+=r['calls']
    byquery=defaultdict(list)
    for k, blocks in byrun.items():
        total=sum(v[0] for v in blocks.values())
        if total:
            for block,(ns,calls) in blocks.items(): byquery[k[:-1]+(block,)].append((ns/total,ns,calls))
    cross=defaultdict(list)
    for k, vals in byquery.items():
        f,n,_,_,p,h,block=k
        cross[f,n,p,h,block].append(tuple(st.fmean(x[i] for x in vals) for i in range(3)))
    brows=[]
    for k, vals in sorted(cross.items()):
        f,n,p,h,block=k
        brows.append(dict(family=f,grid_size=n,threads=p,hash=h,block=block,queries=len(vals),
             mean_worker_time_share=st.fmean(x[0] for x in vals),mean_total_worker_ns=st.fmean(x[1] for x in vals),mean_calls=st.fmean(x[2] for x in vals)))
    if brows: write_csv(out/'block_summary.csv',brows); plot(brows,out)
    lines=['# HDA* workflow profiling','', 'All runs verified against Dijkstra. Only baseline mode is suitable for runtime comparisons.',
           'Profiled shares are exclusive aggregate worker elapsed time (including wait and scheduling), not wall-clock fractions. Timing instrumentation perturbs search order and has overhead.', '',
           '| Family | Grid side | Threads | Hash | Baseline ms | Profiled ms | Median paired slowdown | Largest profiled blocks |','|---|---:|---:|---|---:|---:|---:|---|']
    for r in trows:
        b=sorted((x for x in brows if config(x)==config(r)),key=lambda x:x['mean_worker_time_share'],reverse=True)[:3]
        top=', '.join(f"{x['block']} {100*x['mean_worker_time_share']:.1f}%" for x in b) or 'No worker time'
        lines.append(f"| {r['family']} | {r['grid_size']} | {r['threads']} | {r['hash']} | {r['baseline_ms']:.3f} | {r['profiled_ms']:.3f} | {r['profiling_slowdown']:.2f}x | {top} |")
    (out/'PROFILE_REPORT.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def plot(rows,out):
    blocks=list(dict.fromkeys(r['block'] for r in rows))
    colors=['#506784','#2d9d8b','#f2b134','#7f69b1','#6e9aca','#d96c6c','#91a56b','#b9814b','#7296a0','#c77da4','#616d79','#41a5d7','#9a7f69','#a3a7ad','#b3cbdd']
    groups=defaultdict(dict)
    for r in rows: groups[(r['family'],r['grid_size'],r['hash'],r['threads'])][r['block']]=r['mean_worker_time_share']
    width=990; height=90+34*len(groups)+25*((len(blocks)+3)//4)+25
    s=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">','<rect width="100%" height="100%" fill="white"/>','<g font-family="sans-serif" font-size="12" fill="#263345">','<text x="20" y="26" font-size="18" font-weight="bold">HDA* exclusive worker elapsed time</text>','<text x="20" y="47">Equal-query mean of worker-time shares; instrumented runs, not wall-clock fractions.</text>']
    for i,(k,values) in enumerate(sorted(groups.items())):
        y=66+34*i; f,n,h,p=k; s.append(f'<text x="20" y="{y+16}">{html.escape(f"{f} {n or chr(45)} | {h} | {p}T")}</text>');x=235
        for j,b in enumerate(blocks):
            w=720*values.get(b,0);s.append(f'<rect x="{x:.3f}" y="{y}" width="{w:.3f}" height="22" fill="{colors[j%len(colors)]}"><title>{html.escape(b)}: {w/7.2:.2f}%</title></rect>');x+=w
    y=78+34*len(groups)
    for j,b in enumerate(blocks):
        x=20+240*(j%4);yy=y+25*(j//4);s.append(f'<rect x="{x}" y="{yy}" width="13" height="13" fill="{colors[j%len(colors)]}"/><text x="{x+19}" y="{yy+12}">{html.escape(b)}</text>')
    s.append('</g></svg>');(out/'workflow_breakdown.svg').write_text('\n'.join(s),encoding='utf-8')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset', choices=['grid','osm','both'],default='grid')
    p.add_argument('--sizes',type=int,nargs='+',default=[512,1024]);p.add_argument('--seeds',type=int,nargs='+',default=[7,42]);p.add_argument('--density',type=float,default=.1)
    p.add_argument('--threads',type=int,nargs='+',default=[1,2,4,8]);p.add_argument('--hash-policies',nargs='+',choices=['mod','mixed','zobrist','abstract','azobrist'],default=['azobrist','mixed'])
    p.add_argument('--repeats',type=int,default=3);p.add_argument('--max-grid-queries',type=int,default=3);p.add_argument('--max-queries',type=int,default=10)
    p.add_argument('--tile',type=int,default=8);p.add_argument('--batch',type=int,default=32);p.add_argument('--flush-interval',type=int,default=8);p.add_argument('--no-prune',action='store_true')
    p.add_argument('--nodes',type=Path,default=ROOT/'data/osm/nodes.csv');p.add_argument('--edges',type=Path,default=ROOT/'data/osm/edges.csv');p.add_argument('--queries',type=Path,default=ROOT/'data/osm/queries.csv');p.add_argument('--osm-name',default='hsinchu_osm')
    p.add_argument('--timeout',type=float,default=180);p.add_argument('--out',type=Path,default=ROOT/'results/workflow_profile');a=p.parse_args()
    if min(a.threads+a.sizes+[a.repeats,a.max_grid_queries,a.max_queries,a.tile,a.batch,a.flush_interval])<1 or max(a.threads)>128 or not 0<=a.density<1: p.error('invalid positive parameters or density')
    jobs=list(grid_workloads(a)) if a.dataset in ('grid','both') else []
    if a.dataset in ('osm','both'): jobs+=list(osm_workloads(a))
    matrix=[(j,t,h,r) for j in jobs for t in a.threads for h in a.hash_policies for r in range(a.repeats)]
    if not matrix: p.error('no jobs')
    if a.out.exists() and any(a.out.iterdir()): p.error('output directory is not empty; use a new --out')
    a.out.mkdir(parents=True,exist_ok=True)
    manifest=dict(status='running',timestamp_utc=dt.datetime.now(dt.timezone.utc).isoformat(),git_revision=git_info('rev-parse','HEAD'),git_status=git_info('status','--porcelain'),binary_sha256=sha256(EXE),platform=platform.platform(),cpu_count=os.cpu_count(),parameters={k:str(v) if isinstance(v,Path) else v for k,v in vars(a).items()},input_sha256={k:sha256(getattr(a,k)) for k in ('nodes','edges','queries')} if a.dataset!='grid' else {},expected_runs=2*len(matrix))
    mf=a.out/'manifest.json';mf.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    rng=random.Random(20261130);rng.shuffle(matrix);runs=[];workers=[]
    # Flush each finished record; if interrupted, raw JSONL remains for inspection.
    with (a.out/'checkpoint.jsonl').open('w',encoding='utf-8') as ck:
        for i,(j,t,h,r) in enumerate(matrix,1):
            order=[False,True];rng.shuffle(order)
            for prof in order:
                row,wr=run(j,t,h,r,prof,a);runs.append(row);workers.extend(wr)
                ck.write(json.dumps(dict(run=row,workers=wr))+'\n');ck.flush()
            print(f'[{i}/{len(matrix)} pairs] {j["dataset"]} q{j["query_id"]} {t}T {h} repeat={r}',flush=True)
    write_csv(a.out/'runs.csv',runs);write_csv(a.out/'worker_blocks.csv',workers);summarize(runs,workers,a.out)
    manifest.update(status='complete',verified_runs=len(runs));mf.write_text(json.dumps(manifest,indent=2),encoding='utf-8');print(f'SUCCESS: {len(runs)} verified runs -> {a.out}')

if __name__=='__main__': main()
