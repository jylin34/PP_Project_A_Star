#!/usr/bin/env python3
"""Randomized, paired fixed-batching factorial study for single-direction HDA*."""
import argparse
import datetime as dt
import json
import html
import math
import os
import platform
import random
import statistics as st
import subprocess
from collections import defaultdict
from pathlib import Path
from benchmark import ROOT, EXE, grid_workloads, osm_workloads, sha256
from profile_hda import write_csv, git_info
from benchmark_bwca import METRICS, POLICIES, median, ratio

BLOCKS = ('other','worker_init','inbox','heap','state_table','expansion','heuristic',
          'hash_owner','local_successor','remote_buffer','send_batch','mutex_wait',
          'credit_atomic','idle_wait','termination_wake')
KEYS = ('family','grid_size','dataset','seed','query_id','start','goal','threads','hash','mode')
PARAMS = ('batch','flush_interval')
REF = (32,8)
FIELDS = (*METRICS,'wait_ms_sum','effective_batch','batch_fill','batches_per_expanded',
          'atomic_ops_per_credit','worker_elapsed_ns',
          *(f'{b}_{s}' for b in BLOCKS for s in ('ns','calls','share')))


def execute(job,t,h,rep,b,f,prof,a,message_policy=None):
    cmd=[str(EXE),'--algorithm','hda','--verify','1','--threads',str(t),'--hash',h,
         '--credit-policy',a.credit_policy,'--profile-workflow',str(int(prof)),
         '--profile-heuristic','0','--start',str(job['start']),'--goal',str(job['goal']),
         '--tile',str(a.tile),'--batch',str(b),'--flush-interval',str(f),
         '--prune',str(int(not a.no_prune))]+job['graph_options']
    if message_policy is not None: cmd += ["--message-policy",message_policy]
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=a.timeout)
    if p.returncode: raise RuntimeError(f'{cmd}\n{p.stdout}\n{p.stderr}')
    r=json.loads(p.stdout)
    reg,ret=r['credit_registered'],r['credit_retired'];ro,do=r['credit_register_ops'],r['credit_retire_ops']
    if (not r['verified'] or r['credit_policy']!=a.credit_policy or r['remote_messages']!=r['inbox_received']
        or ret!=reg+int(job['start']!=job['goal']) or ro>reg or do>ret or ro+do!=r['credit_atomic_ops']
        or (a.credit_policy in ('baseline','batch-retire') and ro!=reg)
        or (a.credit_policy in ('baseline','batch-register') and do!=ret)):
        raise RuntimeError('verification / credit conservation failure')
    m,n=r['remote_messages'],r['remote_batches']
    if (m==0)!=(n==0) or n>m or m>b*n or not math.isfinite(r['time_ms']) or r['time_ms']<=0:
        raise RuntimeError('invalid batch counters or runtime')
    row={k:job[k] for k in KEYS if k in job}
    row.update(threads=t,hash=h,mode='profiled' if prof else 'unprofiled',batch=b,flush_interval=f,
               repeat=rep,credit_policy=a.credit_policy,found=r['found'],path_cost=r['path_cost'],verified=r['verified'])
    row.update({k:r[k] for k in METRICS})
    row.update(wait_ms_sum=r['wait_ms_sum'],effective_batch=ratio(m,n),batch_fill=ratio(m,b*n),
               batches_per_expanded=ratio(n,r['expanded_nodes']),atomic_ops_per_credit=ratio(ro+do,reg+ret))
    if message_policy is not None:
        reasons=('flush_capacity','flush_periodic','flush_sender_idle','flush_receiver_idle','flush_priority')
        if (r['message_policy']!=message_policy or sum(r[k] for k in reasons)!=n
            or r['residence_messages']!=(m if prof else 0)
            or (message_policy=='fixed' and (r['flush_receiver_idle'] or r['flush_priority']))
            or (message_policy=='idle-aware' and r['flush_priority'])):
            raise RuntimeError('message diagnostics mismatch')
        row.update(message_policy=message_policy,**{k:r[k] for k in reasons},
                   residence_mean_ns=ratio(r['residence_sum_ns'],m) if prof else '',
                   residence_max_ns=r['residence_max_ns'] if prof and m else '')
    for k in FIELDS: row.setdefault(k,'')
    workers=[]
    if prof:
        ws=r['workflow_workers']
        if len(ws)!=t or {w['worker'] for w in ws}!=set(range(t)): raise RuntimeError('worker count mismatch')
        elapsed=sum(w['elapsed_ns'] for w in ws);row['worker_elapsed_ns']=elapsed
        for w in ws:
            if set(w['blocks'])!=set(BLOCKS) or sum(v['ns'] for v in w['blocks'].values())!=w['elapsed_ns']:
                raise RuntimeError('exclusive timing mismatch')
            for name,v in w['blocks'].items():
                workers.append(dict(**{k:row[k] for k in (*KEYS,*PARAMS,'repeat','credit_policy')},
                                    worker=w['worker'],block=name,ns=v['ns'],calls=v['calls'],worker_elapsed_ns=w['elapsed_ns']))
        if sum(w['blocks']['credit_atomic']['calls'] for w in ws)!=ro+do: raise RuntimeError('atomic scope mismatch')
        for name in BLOCKS:
            ns=sum(w['blocks'][name]['ns'] for w in ws)
            row[f'{name}_ns']=ns;row[f'{name}_calls']=sum(w['blocks'][name]['calls'] for w in ws)
            row[f'{name}_share']=ratio(ns,elapsed)
    return row,workers


def summarize(runs,out):
    groups=defaultdict(list)
    for r in runs: groups[tuple(r[k] for k in (*KEYS,*PARAMS))].append(r)
    per=[];lookup={}
    for key,rr in sorted(groups.items()):
        row=dict(zip((*KEYS,*PARAMS),key));row.update(credit_policy=rr[0]['credit_policy'],repeats=len(rr))
        row.update({k:median(r[k] for r in rr) for k in FIELDS})
        times=[r['time_ms'] for r in rr];row['runtime_max_min']=max(times)/min(times)
        lookup[key]=row;per.append(row)
    comparisons=('speedup_vs_reference','expansion_ratio','remote_batch_ratio','remote_message_ratio','profile_slowdown')
    for row in per:
        key=tuple(row[k] for k in KEYS);ref=lookup[key+REF]
        row['speedup_vs_reference']=ref['time_ms']/row['time_ms']
        for field,metric in [('expansion_ratio','expanded_nodes'),('remote_batch_ratio','remote_batches'),('remote_message_ratio','remote_messages')]:
            row[field]=ratio(row[metric],ref[metric])
        off=lookup.get(tuple('unprofiled' if k=='mode' else row[k] for k in (*KEYS,*PARAMS)))
        row['profile_slowdown']=row['time_ms']/off['time_ms'] if row['mode']=='profiled' and off else ''
    write_csv(out/'per_query_summary.csv',per)
    config=('family','grid_size','threads','hash','mode',*PARAMS)
    groups=defaultdict(list)
    for r in per: groups[tuple(r[k] for k in config)].append(r)
    summary=[]
    for key,rr in sorted(groups.items()):
        row=dict(zip(config,key));row.update(credit_policy=rr[0]['credit_policy'],queries=len(rr))
        row.update({k:median(r[k] for r in rr) for k in (*FIELDS,*comparisons,'runtime_max_min')})
        row['queries_faster']=sum(r['speedup_vs_reference']>1 for r in rr)
        row['speedup_min']=min(r['speedup_vs_reference'] for r in rr);row['speedup_max']=max(r['speedup_vs_reference'] for r in rr)
        summary.append(row)
    write_csv(out/'summary.csv',summary)
    blocks=[dict(**{k:r[k] for k in config},block=name,queries=r['queries'],median_worker_sum_ns=r[f'{name}_ns'],
                 median_calls=r[f'{name}_calls'],median_worker_share=r[f'{name}_share'])
            for r in summary if r['mode']=='profiled' for name in BLOCKS]
    if blocks: write_csv(out/'block_summary.csv',blocks)
    report=['# Fixed batching parameter study','',
      'Reference: batch=32, flush_interval=8, same credit policy and hash. Batch controls both sender threshold and receiver drain cap.',
      'Interval is in expansions, not time. Runtime uses only unprofiled runs; medians per query then across queries.',
      'Effective batch is messages/transfers (undefined when no transfers). Profile shares are aggregate worker elapsed-time fractions; medians need not sum to 100%.','',
      '| Dataset | Size | Hash | Threads | Batch | Interval | ms | Speedup | Wins | Messages/transfer | Fill | Transfer ratio | Expansion ratio |',
      '|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    def fmt(v,s): return format(v,s) if v!='' else 'N/A'
    for r in summary:
        if r['mode']!='unprofiled':continue
        report.append(f"| {r['family']} | {r['grid_size']} | {r['hash']} | {r['threads']} | {r['batch']} | {r['flush_interval']} | {r['time_ms']:.4f} | {r['speedup_vs_reference']:.3f} | {r['queries_faster']}/{r['queries']} | {fmt(r['effective_batch'],'.2f')} | {fmt(r['batch_fill'],'.1%')} | {fmt(r['remote_batch_ratio'],'.3f')} | {fmt(r['expansion_ratio'],'.3f')} |")
    (out/'BATCHING_REPORT.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    heatmap(summary,out,'speedup_vs_reference','Speedup vs reference (32,8)')
    heatmap(summary,out,'effective_batch','Messages per remote transfer')
    if blocks:
        heatmap(summary,out,'idle_wait_share','Profiled idle share',True)
        heatmap(summary,out,'mutex_wait_share','Profiled mutex acquisition share',True)


def heatmap(rows,out,metric,title,profiled=False):
    groups=defaultdict(dict)
    for r in rows:
        if r['mode']==('profiled' if profiled else 'unprofiled'):
            groups[(r['family'],r['grid_size'],r['hash'],r['threads'])][(r['batch'],r['flush_interval'])]=r[metric]
    batches=sorted({k[0] for g in groups.values() for k in g})
    intervals=sorted({k[1] for g in groups.values() for k in g})
    width=max(470,130+90*len(intervals));panel=70+35*len(batches);height=45+panel*len(groups)
    values=[v for g in groups.values() for v in g.values() if v!='']
    lo=min(values,default=0);hi=max(values,default=1)
    s=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
       '<rect width="100%" height="100%" fill="white"/>','<g font-family="sans-serif" font-size="12" fill="#263345">',
       f'<text x="15" y="25" font-size="17" font-weight="bold">{html.escape(title)}</text>']
    for i,(key,g) in enumerate(sorted(groups.items())):
        y=43+i*panel
        s.append(f'<text x="15" y="{y+12}" font-weight="bold">{html.escape(f"{key[0]} {key[1]} / {key[2]} / {key[3]}T")}</text>')
        for j,f in enumerate(intervals): s.append(f'<text x="{150+90*j}" y="{y+32}" text-anchor="middle">F={f}</text>')
        for k,b in enumerate(batches):
            yy=y+38+35*k;s.append(f'<text x="15" y="{yy+19}">B={b}</text>')
            for j,f in enumerate(intervals):
                v=g.get((b,f),'');x=108+90*j
                strength=(v-lo)/(hi-lo) if v!='' and hi!=lo else 0
                color='#eeeeee' if v=='' else f'rgb({int(237-85*strength)},{int(243-45*strength)},{int(251-15*strength)})'
                stroke='#263345' if (b,f)==REF else '#ffffff'
                label='N/A' if v=='' else (f'{v:.1%}' if profiled else f'{v:.2f}')
                s.append(f'<rect x="{x}" y="{yy}" width="84" height="30" rx="3" fill="{color}" stroke="{stroke}"/><text x="{x+42}" y="{yy+19}" text-anchor="middle">{label}</text>')
    s.append('</g></svg>');(out/f'{metric}.svg').write_text('\n'.join(s),encoding='utf-8')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',choices=['grid','osm','both'],default='grid')
    p.add_argument('--sizes',type=int,nargs='+',default=[1024]);p.add_argument('--seeds',type=int,nargs='+',default=[7,42]);p.add_argument('--density',type=float,default=.1)
    p.add_argument('--threads',type=int,nargs='+',default=[4,8]);p.add_argument('--hash-policies',nargs='+',choices=['mod','mixed','zobrist','abstract','azobrist'],default=['azobrist','mixed'])
    p.add_argument('--credit-policy',choices=POLICIES,default='batch-all')
    p.add_argument('--batches',type=int,nargs='+',default=[8,32,128]);p.add_argument('--flush-intervals',type=int,nargs='+',default=[1,8,32])
    p.add_argument('--repeats',type=int,default=3);p.add_argument('--max-grid-queries',type=int,default=3);p.add_argument('--max-queries',type=int,default=10)
    p.add_argument('--tile',type=int,default=8);p.add_argument('--no-prune',action='store_true')
    p.add_argument('--nodes',type=Path,default=ROOT/'data/osm/nodes.csv');p.add_argument('--edges',type=Path,default=ROOT/'data/osm/edges.csv');p.add_argument('--queries',type=Path,default=ROOT/'data/osm/queries.csv');p.add_argument('--osm-name',default='hsinchu_osm')
    p.add_argument('--include-profile',action='store_true');p.add_argument('--timeout',type=float,default=180)
    p.add_argument('--order-seed',type=int,default=20261130);p.add_argument('--out',type=Path,default=ROOT/'results/batching');a=p.parse_args()
    if min(a.threads+a.sizes+a.batches+a.flush_intervals+[a.repeats,a.max_grid_queries,a.max_queries,a.tile])<1 or max(a.threads)>128 or max(a.batches)>100000 or not 0<=a.density<1 or a.timeout<=0:p.error('invalid numeric parameter')
    if 32 not in a.batches or 8 not in a.flush_intervals:p.error('include reference batch=32 and interval=8')
    for name in ('sizes','seeds','threads','hash_policies','batches','flush_intervals'):
        v=getattr(a,name)
        if len(set(v))!=len(v):p.error(f'duplicate {name}')
    jobs=list(grid_workloads(a)) if a.dataset in ('grid','both') else []
    if a.dataset in ('osm','both'):jobs+=list(osm_workloads(a))
    matrix=[(j,t,h,r) for j in jobs for t in a.threads for h in a.hash_policies for r in range(a.repeats)]
    if not matrix:p.error('no jobs')
    if a.out.exists() and any(a.out.iterdir()):p.error('output directory not empty; choose a new --out')
    a.out.mkdir(parents=True,exist_ok=True)
    modes=[False,True] if a.include_profile else [False]
    variants=[(b,f,prof) for b in a.batches for f in a.flush_intervals for prof in modes]
    expected=len(matrix)*len(variants)
    manifest=dict(status='running',timestamp_utc=dt.datetime.now(dt.timezone.utc).isoformat(),git_revision=git_info('rev-parse','HEAD'),git_status=git_info('status','--porcelain'),binary_sha256=sha256(EXE),runner_sha256=sha256(Path(__file__)),platform=platform.platform(),cpu_count=os.cpu_count(),cpu_affinity=sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None,parameters={k:str(v) if isinstance(v,Path) else v for k,v in vars(a).items()},input_sha256={k:sha256(getattr(a,k)) for k in ('nodes','edges','queries')} if a.dataset!='grid' else {},expected_runs=expected)
    mf=a.out/'manifest.json';mf.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    rng=random.Random(a.order_seed);rng.shuffle(matrix);runs=[];workers=[]
    with (a.out/'checkpoint.jsonl').open('w',encoding='utf-8') as ck:
        for i,(j,t,h,r) in enumerate(matrix,1):
            order=variants.copy();rng.shuffle(order);trial=[]
            for b,f,prof in order:
                row,wr=execute(j,t,h,r,b,f,prof,a);runs.append(row);workers.extend(wr);trial.append(row)
                ck.write(json.dumps(dict(run=row,workers=wr),allow_nan=False)+'\n');ck.flush()
            ref=trial[0]
            if any(x['found']!=ref['found'] or (x['found'] and abs(x['path_cost']-ref['path_cost'])>1e-7*max(1,ref['path_cost'])) for x in trial):raise RuntimeError('batching path-cost disagreement')
            print(f'[{i}/{len(matrix)}] {j["dataset"]} q{j["query_id"]} {t}T {h} repeat={r}',flush=True)
    if len(runs)!=expected:raise RuntimeError('incomplete matrix')
    write_csv(a.out/'runs.csv',runs)
    if workers:write_csv(a.out/'worker_blocks.csv',workers)
    summarize(runs,a.out)
    manifest.update(status='complete',verified_runs=len(runs));mf.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(f'SUCCESS: {len(runs)} verified runs -> {a.out}')

if __name__=='__main__':main()
