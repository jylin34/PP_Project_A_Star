#!/usr/bin/env python3
"""Analysis figures for one finished benchmark_final.py run.

usage: final_analysis.py RUN_DIR [--no-breakdown] [--breakdown-hash H ...] [--profile-dir DIR] [--title NAME]

Reads RUN_DIR/runs.csv and RUN_DIR/manifest.json and writes:
  RUN_DIR/summary_mean.csv               speedup = mean over queries of T_seq/T_variant
                                         (each T = median of repeats; queries with no path dropped)
  RUN_DIR/figures/all_methods_mean_*     every method vs sequential A*, per thread count
  RUN_DIR/figures/bidir_<ds>_{1,2,3}_*   bidirectional A*: per-query speedup, work, cost per node
  RUN_DIR/figures/per_query/*            per-query speedup heatmap of every method, one per P
  RUN_DIR/figures/breakdown[_<hash>]/*   time breakdown (% and ms, by method and by threads)
                                         + latency distribution

The breakdown needs profiled runs. Unless --no-breakdown, the script builds an instrumented
copy of src/ (tools/final_figures/profile_instrumentation.patch) in build/prof-src and runs
tools/final_figures/prof_bench.py with the same parameters as the benchmark (1 repeat, one
profile per --breakdown-hash, default azobrist) into RUN_DIR/breakdown_profile[_<hash>].
Azobrist keeps the plain names (breakdown_profile, figures/breakdown). An existing profile
dir is reused. Profiled runs are
1.6-2.6x slower, so only their time *shares* are used, scaled by the real latency in runs.csv.
"""
import argparse, csv, json, os, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
T = ROOT / 'tools/final_figures'
PATCH = T / 'profile_instrumentation.patch'


def py(script, *args, cwd):
    subprocess.run([sys.executable, str(T / script), *map(str, args)], cwd=cwd, check=True)


def build_profiler():
    src = ROOT / 'build/prof-src'
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    for x in ('CMakeLists.txt', 'src', 'include', 'tests'):
        (shutil.copytree if (ROOT / x).is_dir() else shutil.copy)(ROOT / x, src / x)
    subprocess.run(['git', 'apply', f'--directory={src.relative_to(ROOT)}', '--unsafe-paths', str(PATCH)],
                   cwd=ROOT, check=True)
    subprocess.run(['cmake', '-S', src, '-B', src / 'build', '-DCMAKE_BUILD_TYPE=Release'], check=True,
                   stdout=subprocess.DEVNULL)
    subprocess.run(['cmake', '--build', src / 'build', '-j', os.environ.get('BUILD_JOBS', '2'),
                    '--target', 'parallel_astar'], check=True)
    return src / 'build/parallel_astar'


def run_profiler(p, out, h, exe):
    cmd = [sys.executable, str(T / 'prof_bench.py'), '--dataset', p['dataset'],
           '--threads', *map(str, p['threads']), '--variants', *p['variants'],
           '--hash-policies', h, '--tile', str(p['tile']), '--repeats', '1', '--out', str(out)]
    if p['dataset'] == 'grid':
        cmd += ['--sizes', *map(str, p['sizes']), '--seeds', *map(str, p['seeds']),
                '--density', str(p['density']), '--max-grid-queries', str(p['max_grid_queries'])]
    else:
        cmd += ['--nodes', p['nodes'], '--edges', p['edges'], '--queries', p['queries'],
                '--max-queries', str(p['max_queries']), '--osm-name', p['osm_name']]
    subprocess.run(cmd, check=True, env={**os.environ, 'PROF_EXE': str(exe)})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run_dir', type=Path)
    ap.add_argument('--no-breakdown', action='store_true', help='skip profiled runs and breakdown figures')
    ap.add_argument('--breakdown-hash', nargs='+', default=['azobrist'],
                    choices=['mod', 'mixed', 'zobrist', 'abstract', 'azobrist'],
                    help='HDA* hash policies to profile (default azobrist)')
    ap.add_argument('--profile-dir', type=Path,
                    help='existing prof_bench output; only with a single --breakdown-hash')
    ap.add_argument('--title', help='dataset name in titles (default from manifest)')
    a = ap.parse_args()

    R = a.run_dir.resolve()
    runs_csv = R / 'runs.csv'
    p = json.loads((R / 'manifest.json').read_text())['parameters']
    rows = list(csv.DictReader(runs_csv.open()))
    variants = {r['variant'] for r in rows}
    osm = p['dataset'] == 'osm'
    name = a.title or (('Taiwan OSM' if 'taiwan' in p['osm_name'] else p['osm_name']) if osm else 'Synthetic grid')
    sizes = sorted({r['grid_size'] for r in rows}, key=int)
    nq = {s: len({(r['seed'], r['query_id']) for r in rows if r['grid_size'] == s
                  and r['variant'] == 'sequential' and r['found'] == 'True'}) for s in sizes}
    fig = R / 'figures'
    (fig / 'per_query').mkdir(parents=True, exist_ok=True)

    py('mean_summary.py', runs_csv, R / 'summary_mean.csv', cwd=fig)
    py('plot_all_methods.py', R / 'summary_mean.csv', 'all_methods_mean', name, cwd=fig)
    for s in sizes:
        tag, t = ('osm', name) if s == '0' else (f'grid{s}', f'Grid {s}×{s}')
        if {'sequential', 'bidirectional', 'bidir_parallel'} <= variants:
            py('plot_bidir_overhead_mean.py', runs_csv, f'bidir_{tag}', s, t, cwd=fig)
        py('plot_per_query_all.py', runs_csv, s, f'per_query/{tag}_per_query', t, cwd=fig)

    if a.no_breakdown:
        return
    if a.profile_dir and len(a.breakdown_hash) > 1:
        ap.error('--profile-dir needs a single --breakdown-hash')
    exe = None
    for h in a.breakdown_hash:
        sfx = '' if h == 'azobrist' else f'_{h}'
        pd = (a.profile_dir or R / f'breakdown_profile{sfx}').resolve()
        if not (pd / 'blocks.csv').exists():
            exe = exe or build_profiler()
            run_profiler(p, pd, h, exe)
        out = fig / f'breakdown{sfx}'
        out.mkdir(exist_ok=True)
        for s in sizes:
            tag, t = ('osm', name) if s == '0' else (f'grid{s}', f'Grid {s}×{s}')
            py('plot_breakdown.py', pd, runs_csv, s, tag, f'{t} ({nq[s]} queries)', h, cwd=out)
    print('figures ->', fig)


if __name__ == '__main__':
    main()
