#!/usr/bin/env python3
"""Paired 2x2 accounting/priority batching ablation + idle and tuned fixed controls."""
import argparse, copy, datetime as dt, json, os, platform, random
from collections import defaultdict
from pathlib import Path
from benchmark_batching import execute, FIELDS, KEYS, BLOCKS
from benchmark import ROOT, EXE, grid_workloads, osm_workloads, sha256
from profile_hda import write_csv, git_info
from benchmark_bwca import median, ratio

VARIANTS=('original','bwca','pamb','bwca-pamb','bwca-idle','bwca-tuned')
# Frozen from the user's preceding factorial study, not tuned on evaluation runs.
TUNED={('grid','azobrist',4):(8,32),('grid','azobrist',8):(8,32),
       ('grid','mixed',4):(8,32),('grid','mixed',8):(32,1),
       ('osm','azobrist',4):(8,8),('osm','azobrist',8):(32,8),
       ('osm','mixed',4):(32,1),('osm','mixed',8):(128,1)}
DIAG=('flush_capacity','flush_periodic','flush_sender_idle','flush_receiver_idle','flush_priority','residence_mean_ns','residence_max_ns')
METRICS=(*FIELDS,*DIAG,'adaptive_flush_share')

def setting(v,j,t,h,a):
    credit='baseline' if v in ('original','pamb') else 'batch-all'
    policy='priority-aware' if v in ('pamb','bwca-pamb') else 'idle-aware' if v=='bwca-idle' else 'fixed'
    b,f=TUNED.get((j['family'],h,t),(32,8)) if v=='bwca-tuned' else (a.batch,a.flush_interval)
    return credit,policy,b,f

def summarize(runs,out):
    groups=defaultdict(list)
    for r in runs: groups[tuple(r[k] for k in KEYS)+(r['variant'],)].append(r)
    per=[];lookup={}
    for key,rr in sorted(groups.items()):
        row=dict(zip((*KEYS,'variant'),key));row.update({k:rr[0][k] for k in ('credit_policy','message_policy','batch','flush_interval')})
        row.update({k:median(r[k] for r in rr) for k in METRICS});row['repeats']=len(rr)
        times=[r['time_ms'] for r in rr];row['runtime_max_min']=max(times)/min(times)
        lookup[key]=row;per.append(row)
    comparisons=('speedup_vs_original','speedup_vs_bwca','speedup_vs_tuned','speedup_vs_idle','expansion_ratio_vs_bwca','transfer_ratio_vs_bwca')
    for r in per:
        key=tuple(r[k] for k in KEYS)
        for name,v in [('original','original'),('bwca','bwca'),('tuned','bwca-tuned'),('idle','bwca-idle')]:
            ref=lookup.get(key+(v,));r['speedup_vs_'+name]=ratio(ref['time_ms'],r['time_ms']) if ref else ''
        ref=lookup[key+('bwca',)]
        r['expansion_ratio_vs_bwca']=ratio(r['expanded_nodes'],ref['expanded_nodes'])
        r['transfer_ratio_vs_bwca']=ratio(r['remote_batches'],ref['remote_batches'])
    write_csv(out/'per_query_summary.csv',per)
    keys=('family','grid_size','dataset','threads','hash','mode','variant','credit_policy','message_policy','batch','flush_interval')
    # Aggregate across seeds, but keep road dataset identity.
    keys=tuple(k for k in keys if k!='dataset')
    groups=defaultdict(list)
    for r in per: groups[tuple(r[k] for k in keys)].append(r)
    summary=[]
    for key,rr in sorted(groups.items()):
        r=dict(zip(keys,key));r['queries']=len(rr)
        r.update({k:median(x[k] for x in rr) for k in (*METRICS,*comparisons,'runtime_max_min')})
        for metric in comparisons[:4]: r['wins_'+metric]=sum(x[metric]!='' and x[metric]>1 for x in rr)
        summary.append(r)
    write_csv(out/'summary.csv',summary)
    blocks=[dict(**{k:r[k] for k in keys},block=b,median_worker_sum_ns=r[b+'_ns'],median_worker_share=r[b+'_share']) for r in summary if r['mode']=='profiled' for b in BLOCKS]
    if blocks:write_csv(out/'block_summary.csv',blocks)
    report=['# PAMB ablation','', 'Runtime from unprofiled runs. Paired medians per query then median across queries. Tuned fixed controls are frozen from the preceding study; unknown hash/thread combinations fall back to 32/8.', '', '| Family | Size | Hash | Threads | Variant | B/F | ms | vs original | vs BWCA | vs tuned | vs idle |','|---|---:|---|---:|---|---|---:|---:|---:|---:|---:|']
    for r in summary:
        if r['mode']!='unprofiled':continue
        vals=[f'{r[k]:.3f}' if r[k]!='' else 'N/A' for k in comparisons[:4]]
        report.append(f"| {r['family']} | {r['grid_size']} | {r['hash']} | {r['threads']} | {r['variant']} | {r['batch']}/{r['flush_interval']} | {r['time_ms']:.4f} | "+' | '.join(vals)+' |')
    (out/'PAMB_REPORT.md').write_text('\n'.join(report)+'\n')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',choices=['grid','osm'],default='grid');p.add_argument('--sizes',type=int,nargs='+',default=[1024,2048]);p.add_argument('--seeds',type=int,nargs='+',default=[100,123,2026]);p.add_argument('--density',type=float,default=.1)
    p.add_argument('--threads',type=int,nargs='+',default=[4,8]);p.add_argument('--hash-policies',nargs='+',choices=['mod','mixed','zobrist','abstract','azobrist'],default=['azobrist','mixed']);p.add_argument('--variants',nargs='+',choices=VARIANTS,default=list(VARIANTS))
    p.add_argument('--batch',type=int,default=32);p.add_argument('--flush-interval',type=int,default=8);p.add_argument('--tile',type=int,default=8);p.add_argument('--no-prune',action='store_true');p.add_argument('--repeats',type=int,default=5);p.add_argument('--max-grid-queries',type=int,default=3);p.add_argument('--max-queries',type=int,default=10)
    p.add_argument('--nodes',type=Path,default=ROOT/'data/osm/nodes.csv');p.add_argument('--edges',type=Path,default=ROOT/'data/osm/edges.csv');p.add_argument('--queries',type=Path,default=ROOT/'data/osm/queries.csv');p.add_argument('--osm-name',default='hsinchu_osm');p.add_argument('--include-profile',action='store_true');p.add_argument('--timeout',type=float,default=180);p.add_argument('--order-seed',type=int,default=20261202);p.add_argument('--out',type=Path,default=ROOT/'results/pamb');a=p.parse_args()
    if min(a.sizes+a.threads+[a.batch,a.flush_interval,a.tile,a.repeats,a.max_queries,a.max_grid_queries])<1 or max(a.threads)>128 or a.batch>100000 or not 0<=a.density<1 or a.timeout<=0:p.error('invalid numerical parameter')
    if not {'original','bwca'}.issubset(a.variants):p.error('include original and bwca references')
    for n in ('sizes','seeds','threads','hash_policies','variants'):
        v=getattr(a,n)
        if len(v)!=len(set(v)):p.error('duplicate '+n)
    jobs=list(grid_workloads(a) if a.dataset=='grid' else osm_workloads(a));matrix=[(j,t,h,r) for j in jobs for t in a.threads for h in a.hash_policies for r in range(a.repeats)]
    if not matrix:p.error('no jobs')
    if a.out.exists() and any(a.out.iterdir()):p.error('output not empty; use a new --out')
    a.out.mkdir(parents=True,exist_ok=True)
    variants=[(v,prof) for v in a.variants for prof in ([False,True] if a.include_profile else [False])]
    expected=len(matrix)*len(variants);rng=random.Random(a.order_seed);rng.shuffle(matrix)
    manifest=dict(status='running',timestamp_utc=dt.datetime.now(dt.timezone.utc).isoformat(),git_revision=git_info('rev-parse','HEAD'),git_status=git_info('status','--porcelain'),binary_sha256=sha256(EXE),runner_sha256=sha256(Path(__file__)),helper_sha256=sha256(Path(__file__).with_name('benchmark_batching.py')),platform=platform.platform(),cpu_count=os.cpu_count(),cpu_affinity=sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None,parameters={k:str(v) if isinstance(v,Path) else v for k,v in vars(a).items()},tuned_fixed={str(k):v for k,v in TUNED.items()},input_sha256={k:sha256(getattr(a,k)) for k in ('nodes','edges','queries')} if a.dataset=='osm' else {},expected_runs=expected)
    mf=a.out/'manifest.json';mf.write_text(json.dumps(manifest,indent=2));runs=[];workers=[]
    with (a.out/'checkpoint.jsonl').open('w') as ck:
        for i,(j,t,h,r) in enumerate(matrix,1):
            order=variants.copy();rng.shuffle(order);trial=[]
            for v,prof in order:
                credit,policy,b,f=setting(v,j,t,h,a);args=copy.copy(a);args.credit_policy=credit
                row,wr=execute(j,t,h,r,b,f,prof,args,policy);row['variant']=v
                row['adaptive_flush_share']=ratio(row['flush_receiver_idle']+row['flush_priority'],row['remote_batches'])
                for w in wr:w.update(variant=v,message_policy=policy)
                runs.append(row);workers.extend(wr);trial.append(row)
                ck.write(json.dumps(dict(run=row,workers=wr),allow_nan=False)+'\n');ck.flush()
            ref=trial[0]
            if any(x['found']!=ref['found'] or (x['found'] and abs(x['path_cost']-ref['path_cost'])>1e-7*max(1,ref['path_cost'])) for x in trial):raise RuntimeError('path-cost disagreement')
            print(f'[{i}/{len(matrix)}] {j["dataset"]} q{j["query_id"]} {t}T {h} repeat={r}',flush=True)
    if len(runs)!=expected:raise RuntimeError('incomplete matrix')
    write_csv(a.out/'runs.csv',runs)
    if workers:write_csv(a.out/'worker_blocks.csv',workers)
    summarize(runs,a.out);manifest.update(status='complete',verified_runs=len(runs));mf.write_text(json.dumps(manifest,indent=2));print(f'SUCCESS: {len(runs)} verified runs -> {a.out}')
if __name__=='__main__':main()
