#!/usr/bin/env python3
"""Unified verified benchmarks. One randomized block per query/repetition."""
import argparse, csv, datetime as dt, hashlib, json, math, os, platform, random, statistics, subprocess
from collections import defaultdict
from pathlib import Path
from benchmark import ROOT, grid_workloads, osm_workloads, sha256
from benchmark_pamb import TUNED
from profile_hda import git_info

EXE=ROOT/'build-final/parallel_astar'
HDA={'original':('baseline','fixed'),'bwca':('batch-all','fixed'),
     'bwca-tuned':('batch-all','fixed'),'bwca-pamb':('batch-all','priority-aware'),
     'pamb':('baseline','priority-aware'),'bwca-idle':('batch-all','idle-aware')}
DEFAULT=('dijkstra','sequential','bidirectional','bidir_parallel','shared','bidir_hda','original','bwca','bwca-tuned','bwca-pamb')
METRICS=('time_ms','expanded_nodes','generated_nodes','remote_messages','remote_batches','communication_overhead','load_balance','load_balance_expanded','credit_atomic_ops','atomic_ops_per_credit','effective_batch','wait_ms_sum','forward_expanded','backward_expanded')
DERIVED=('speedup_vs_sequential','search_overhead','scaling_speedup','scaling_efficiency','speedup_vs_min_threads','speedup_vs_original','speedup_vs_bwca')

def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def ratio(a,b):return a/b if a is not None and b is not None and b>0 else None
def med(xs):
    v=[x for x in xs if x is not None];return statistics.median(v) if v else None
def csv_write(path,rows):
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)));w.writeheader();w.writerows(rows)
def save(path,x):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(x,indent=2,allow_nan=False)+'\n');tmp.replace(path)
def capture(*cmd):
    try:
        p=subprocess.run(cmd,text=True,capture_output=True,timeout=10);return p.stdout.strip() if p.returncode==0 else None
    except (OSError,subprocess.TimeoutExpired):return None

def settings(a,j):
    out=[]
    for v in a.variants:
        if v in ('dijkstra','sequential','bidirectional'):modes=[(1,'-')]
        elif v=='bidir_parallel':modes=[(2,'-')]
        elif v=='shared':modes=[(p,'-') for p in a.threads]
        else:modes=[(p,h) for p in a.threads for h in a.hash_policies if v!='bidir_hda' or p>=2]
        for p,h in modes:
            c,m=HDA.get(v,('baseline','fixed'));b,f=32,8;source='default'
            if v=='bwca-tuned':
                key=(j['family'],h,p)
                if key in TUNED:
                    b,f=TUNED[key];source='frozen_grid' if j['family']=='grid' else 'frozen_hsinchu_transfer'
                else:source='fallback_default'
            out.append(dict(variant=v,algorithm='hda' if v in HDA else v,threads=p,hash=h,credit_policy=c,message_policy=m,batch=b,flush_interval=f,tuning_source=source))
    return out

def run(a,j,s,rep):
    cmd=[str(EXE),'--algorithm',s['algorithm'],'--threads',str(s['threads']),'--start',str(j['start']),'--goal',str(j['goal']),'--verify','1','--prune','1','--profile-workflow','0','--profile-heuristic','0','--tile',str(a.tile),'--batch',str(s['batch']),'--flush-interval',str(s['flush_interval']),'--credit-policy',s['credit_policy'],'--message-policy',s['message_policy']]+j['graph_options']
    if s['hash']!='-':cmd+=['--hash',s['hash']]
    p=subprocess.run(cmd,text=True,capture_output=True,timeout=a.timeout)
    if p.returncode:raise RuntimeError(f'{cmd}\n{p.stdout}\n{p.stderr}')
    r=json.loads(p.stdout)
    if not r['verified'] or not math.isfinite(r['time_ms']) or r['time_ms']<=0 or any(r[k]!=s[k] for k in ('algorithm','threads','hash','batch','flush_interval')):raise RuntimeError(f'invalid run: {cmd}')
    if r['found'] and (r['path_cost'] is None or not math.isfinite(r['path_cost'])):raise RuntimeError('invalid cost')
    if s['algorithm']=='hda':
        reg,ret=r['credit_registered'],r['credit_retired'];ro,do=r['credit_register_ops'],r['credit_retire_ops']
        if (r['credit_policy']!=s['credit_policy'] or r['message_policy']!=s['message_policy'] or ret!=reg+int(j['start']!=j['goal']) or ro+do!=r['credit_atomic_ops'] or ro>reg or do>ret or (s['credit_policy']=='baseline' and (ro!=reg or do!=ret)) or r['remote_messages']!=r['inbox_received'] or r['residence_messages']!=0 or sum(r['flush_'+k] for k in ('capacity','periodic','sender_idle','receiver_idle','priority'))!=r['remote_batches']):raise RuntimeError('HDA accounting invariant failed')
        r['atomic_ops_per_credit']=ratio(ro+do,reg+ret)
    r['effective_batch']=ratio(r['remote_messages'],r['remote_batches']);r.pop('path',None)
    for k in ('per_worker_expanded','per_worker_generated','per_worker_assigned'):r[k]=json.dumps(r[k],separators=(',',':'))
    r.update({k:v for k,v in j.items() if k!='graph_options'},**s,repeat=rep)
    return r

def summarize(a,runs):
    keys=('dataset','query_id','variant','threads','hash');groups=defaultdict(list)
    for r in runs:groups[tuple(r[k] for k in keys)].append(r)
    per=[];lookup={};minimum={}
    for key,rr in sorted(groups.items()):
        r={k:rr[0][k] for k in (*keys,'family','grid_size','seed','start','goal','batch','flush_interval','credit_policy','message_policy','tuning_source')}
        if len(rr)!=a.repeats:raise RuntimeError('missing repetitions')
        r.update({k:med(x.get(k) for x in rr) for k in METRICS});r['repeats']=len(rr);r['runtime_max_min']=max(x['time_ms'] for x in rr)/min(x['time_ms'] for x in rr)
        lookup[key]=r;per.append(r);d,q,v,p,h=key;k=(d,q,v,h);minimum[k]=min(p,minimum.get(k,p))
    for r in per:
        d,q,v,p,h=(r[k] for k in keys);ref=lookup[(d,q,'sequential',1,'-')];t=r['time_ms']
        r['speedup_vs_sequential']=ratio(ref['time_ms'],t);so=ratio(r['expanded_nodes'],ref['expanded_nodes']);r['search_overhead']=None if so is None else so-1
        base=lookup.get((d,q,v,1,h));m=minimum[(d,q,v,h)]
        r['scaling_speedup']=ratio(base['time_ms'],t) if base and v!='bwca-tuned' else None
        r['scaling_efficiency']=ratio(r['scaling_speedup'],p);r['min_threads']=m;r['speedup_vs_min_threads']=ratio(lookup[(d,q,v,m,h)]['time_ms'],t)
        for refv in ('original','bwca'):
            b=lookup.get((d,q,refv,p,h)) if v in HDA else None;r['speedup_vs_'+refv]=ratio(b['time_ms'],t) if b else None
    csv_write(a.out/'per_query_summary.csv',per);groups=defaultdict(list)
    sk=('family','grid_size','variant','threads','hash','batch','flush_interval','credit_policy','message_policy','tuning_source')
    for r in per:groups[tuple(r[k] for k in sk)+(r['dataset'] if r['family']=='osm' else 'grid',)].append(r)
    summary=[]
    for key,rr in sorted(groups.items()):
        r=dict(zip((*sk,'dataset'),key));r['queries']=len(rr);r['min_threads']=rr[0]['min_threads'];r.update({k:med(x[k] for x in rr) for k in (*METRICS,*DERIVED,'runtime_max_min')});r['wins_vs_original']=sum(x['speedup_vs_original']>1 for x in rr if x['speedup_vs_original'] is not None);summary.append(r)
    csv_write(a.out/'summary.csv',summary)
    report=['# Unified final benchmark','','Profiling OFF. Median of repetitions, then median across matched queries. Tuning transferred from prior experiments; no retuning. P=1 scaling is blank when unavailable or when tuned parameters change with P.','','| Dataset | Size | Variant | P | Hash | B/F | Queries | ms | vs Seq | vs HDA | Scaling |','|---|---:|---|---:|---|---|---:|---:|---:|---:|---:|']
    def fmt(x):return 'N/A' if x is None else f'{x:.3f}'
    for r in summary:report.append(f"| {r['dataset']} | {r['grid_size']} | {r['variant']} | {r['threads']} | {r['hash']} | {r['batch']}/{r['flush_interval']} | {r['queries']} | "+' | '.join(fmt(r[k]) for k in ('time_ms','speedup_vs_sequential','speedup_vs_original','scaling_speedup'))+' |')
    (a.out/'FINAL_REPORT.md').write_text('\n'.join(report)+'\n')
    from plot_final import plot_all
    plot_all(summary,a.out,a.hash_policies)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',choices=['grid','osm'],default='grid');p.add_argument('--sizes',nargs='+',type=int,default=[512,1024,2048]);p.add_argument('--seeds',nargs='+',type=int,default=[314,2718,4096]);p.add_argument('--density',type=float,default=.1);p.add_argument('--threads',nargs='+',type=int,default=[1,2,4,8]);p.add_argument('--hash-policies',nargs='+',choices=['mod','mixed','zobrist','abstract','azobrist'],default=['azobrist','mixed']);p.add_argument('--variants',nargs='+',choices=(*DEFAULT,'pamb','bwca-idle'),default=list(DEFAULT));p.add_argument('--tile',type=int,default=8);p.add_argument('--repeats',type=int,default=5);p.add_argument('--max-grid-queries',type=int,default=3);p.add_argument('--max-queries',type=int,default=20);p.add_argument('--nodes',type=Path,default=ROOT/'data/osm/nodes.csv');p.add_argument('--edges',type=Path,default=ROOT/'data/osm/edges.csv');p.add_argument('--queries',type=Path,default=ROOT/'data/osm/queries.csv');p.add_argument('--osm-name',default='hsinchu_osm');p.add_argument('--timeout',type=float,default=600);p.add_argument('--order-seed',type=int,default=20261202);p.add_argument('--out',type=Path,default=ROOT/'results/final_grid');p.add_argument('--resume',action='store_true');a=p.parse_args()
    if min(a.sizes+a.threads+[a.repeats,a.tile,a.max_grid_queries,a.max_queries])<1 or max(a.threads)>128 or not 0<=a.density<1 or not math.isfinite(a.timeout) or a.timeout<=0:p.error('invalid parameter')
    if 'sequential' not in a.variants:p.error('include sequential reference')
    for k in ('sizes','seeds','threads','hash_policies','variants'):
        v=getattr(a,k)
        if len(v)!=len(set(v)):p.error('duplicate '+k)
    jobs=list(grid_workloads(a) if a.dataset=='grid' else osm_workloads(a));blocks=[(i,r) for i in range(len(jobs)) for r in range(a.repeats)];rng=random.Random(a.order_seed);rng.shuffle(blocks);orders={}
    for i,r in blocks:
        ss=settings(a,jobs[i]);rng.shuffle(ss);orders[(i,r)]=ss
    expected=sum(map(len,orders.values()))
    params={k:str(v.resolve()) if isinstance(v,Path) else v for k,v in vars(a).items() if k not in ('resume','out')}
    prov=dict(parameters=params,git_revision=git_info('rev-parse','HEAD'),binary_sha256=sha256(EXE),helper_sha256={x:sha256(ROOT/'tools'/x) for x in ('benchmark_final.py','benchmark.py','benchmark_pamb.py','benchmark_batching.py','benchmark_bwca.py','profile_hda.py','plot_final.py')},platform=platform.platform(),host=platform.node(),cpu_affinity=sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None,cpu_count=os.cpu_count(),compiler=capture('c++','--version'),input_sha256={k:sha256(getattr(a,k)) for k in ('nodes','edges','queries')} if a.dataset=='osm' else {},expected_runs=expected,expected_blocks=len(blocks),tuned_fixed={str(k):v for k,v in TUNED.items()})
    signature=hashlib.sha256(json.dumps(prov,sort_keys=True).encode()).hexdigest();a.out.mkdir(parents=True,exist_ok=True);mf=a.out/'manifest.json';ck=a.out/'checkpoint.jsonl';runs=[];done=set()
    if a.resume:
        manifest=json.loads(mf.read_text())
        if manifest['signature']!=signature:raise RuntimeError('resume refused: parameters, inputs, binary or environment changed')
        raw=ck.read_bytes() if ck.exists() else b'';valid=0
        for line in raw.splitlines(keepends=True):
            if not line.endswith(b'\n'):break
            x=json.loads(line);k=tuple(x['block']);rr=x['runs'];ss=orders.get(k)
            if ss is None or k in done or len(rr)!=len(ss) or any(any(r[f]!=s[f] for f in s) or not r['verified'] or r['repeat']!=k[1] or any(r[f]!=jobs[k[0]][f] for f in ('dataset','query_id','start','goal')) for r,s in zip(rr,ss)):raise RuntimeError('invalid checkpoint block')
            done.add(k);runs.extend(rr);valid+=len(line)
        if valid!=len(raw):
            with ck.open('r+b') as f:f.truncate(valid)
        manifest.setdefault('resume_sessions',[]).append(now())
    else:
        if any(a.out.iterdir()):p.error('output not empty; use --resume or new --out')
        manifest=dict(**prov,signature=signature,started_utc=now(),git_status=git_info('status','--porcelain'),cpu_info=capture('lscpu'))
    manifest.update(status='running',verified_runs=len(runs));save(mf,manifest);print(f'{expected} total searches; {len(runs)} already checkpointed',flush=True)
    with ck.open('a',encoding='utf-8') as f:
        for i,rep in blocks:
            if (i,rep) in done:continue
            j=jobs[i];rr=[run(a,j,s,rep) for s in orders[(i,rep)]];ref=rr[0]
            if any(x['found']!=ref['found'] or (x['found'] and abs(x['path_cost']-ref['path_cost'])>1e-7*max(1,abs(ref['path_cost']))) for x in rr):raise RuntimeError('path cost disagreement')
            f.write(json.dumps(dict(block=[i,rep],runs=rr),allow_nan=False)+'\n');f.flush();os.fsync(f.fileno());runs.extend(rr);print(f'[{len(runs)}/{expected}] {j["dataset"]} q{j["query_id"]} repeat={rep}',flush=True)
    if len(runs)!=expected:raise RuntimeError('incomplete matrix')
    csv_write(a.out/'runs.csv',runs);summarize(a,runs);manifest.update(status='complete',verified_runs=len(runs),completed_utc=now());save(mf,manifest);print(f'SUCCESS: {len(runs)} verified runs -> {a.out}')
if __name__=='__main__':main()
