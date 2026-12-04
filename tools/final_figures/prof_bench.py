#!/usr/bin/env python3
"""Profiled runs (--profile-workflow 1) of every variant: per-block worker time.
Writes runs.csv (one row per run) and blocks.csv (one row per run x block, summed over workers)."""
import argparse, csv, json, math, random, subprocess, sys
from pathlib import Path
import os
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools'))
from benchmark import grid_workloads, osm_workloads
import benchmark_final as bf
# binary built from src/ + profile_instrumentation.patch (tools/final_analysis.py builds it)
EXE = Path(os.environ.get('PROF_EXE', REPO / 'build/prof-src/build/parallel_astar'))

p = argparse.ArgumentParser()
p.add_argument('--dataset', choices=['grid', 'osm'], default='grid')
p.add_argument('--sizes', nargs='+', type=int, default=[512, 1024, 2048])
p.add_argument('--seeds', nargs='+', type=int, default=[314, 2718, 4096])
p.add_argument('--density', type=float, default=.1)
p.add_argument('--threads', nargs='+', type=int, default=[1, 2, 4, 8])
p.add_argument('--hash-policies', nargs='+', default=['azobrist'])
p.add_argument('--variants', nargs='+', default=['dijkstra', 'sequential', 'bidirectional', 'bidir_parallel', 'shared',
               'bidir_hda', 'original', 'bwca', 'bwca-tuned', 'bwca-pamb', 'pamb'])
p.add_argument('--tile', type=int, default=8)
p.add_argument('--repeats', type=int, default=1)
p.add_argument('--max-grid-queries', type=int, default=3)
p.add_argument('--max-queries', type=int, default=10)
p.add_argument('--nodes', type=Path); p.add_argument('--edges', type=Path); p.add_argument('--queries', type=Path)
p.add_argument('--osm-name', default='taiwan_osm')
p.add_argument('--out', type=Path, required=True)
a = p.parse_args()
a.out.mkdir(parents=True, exist_ok=True)

jobs = list(grid_workloads(a) if a.dataset == 'grid' else osm_workloads(a))
rng = random.Random(20261204)
runs, blocks = [], []
total = sum(len(bf.settings(a, j)) for j in jobs) * a.repeats
k = 0
for rep in range(a.repeats):
    for j in jobs:
        ss = bf.settings(a, j); rng.shuffle(ss); costs = {}
        for s in ss:
            cmd = [str(EXE), '--algorithm', s['algorithm'], '--threads', str(s['threads']), '--start', str(j['start']),
                   '--goal', str(j['goal']), '--verify', '0', '--prune', '1', '--profile-workflow', '1',
                   '--profile-heuristic', '0', '--tile', str(a.tile), '--batch', str(s['batch']),
                   '--flush-interval', str(s['flush_interval']), '--credit-policy', s['credit_policy'],
                   '--message-policy', s['message_policy']] + j['graph_options']
            if s['hash'] != '-': cmd += ['--hash', s['hash']]
            r = json.loads(subprocess.run(cmd, text=True, capture_output=True, check=True).stdout)
            costs[s['variant'], s['threads']] = (r['found'], r['path_cost'])
            ws = r['workflow_workers']
            for w in ws:
                if sum(b['ns'] for b in w['blocks'].values()) != w['elapsed_ns']:
                    raise RuntimeError('block accounting mismatch')
            key = dict(dataset=j['dataset'], grid_size=j['grid_size'], seed=j['seed'], query_id=j['query_id'],
                       variant=s['variant'], threads=s['threads'], hash=s['hash'], repeat=rep)
            runs.append(dict(key, found=r['found'], path_cost=r['path_cost'], time_ms=r['time_ms'],
                             expanded_nodes=r['expanded_nodes'], setup_ms=r['workflow_setup_ms'],
                             parallel_ms=r['workflow_parallel_ms'], finalize_ms=r['workflow_finalize_ms'],
                             worker_ns=sum(w['elapsed_ns'] for w in ws)))
            for name in ws[0]['blocks']:
                blocks.append(dict(key, block=name, ns=sum(w['blocks'][name]['ns'] for w in ws),
                                   calls=sum(w['blocks'][name]['calls'] for w in ws)))
            k += 1
        f0, c0 = costs[('sequential', 1)]
        for v, (f, c) in costs.items():
            if f != f0 or (f and abs(c - c0) > 1e-7 * max(1, abs(c0))):
                raise RuntimeError(f'cost mismatch {j["dataset"]} q{j["query_id"]} {v}')
        print(f'[{k}/{total}] {j["dataset"]} q{j["query_id"]}', flush=True)
for name, rows in (('runs.csv', runs), ('blocks.csv', blocks)):
    with (a.out / name).open('w', newline='') as f:
        w = csv.DictWriter(f, rows[0].keys()); w.writeheader(); w.writerows(rows)
print('DONE', len(runs), 'runs')
