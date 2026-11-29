#!/usr/bin/env python3
"""Dependency-free publication-friendly SVG charts from summary.csv."""
import argparse
import csv
import html
import math
from pathlib import Path

METRICS=[
  ('median_ms','Search time (ms)','runtime'),
  ('speedup_vs_sequential','Speedup vs Sequential A*','speedup_vs_sequential'),
  ('scaling_speedup','Same-algorithm scaling speedup','scaling_speedup'),
  ('scaling_efficiency','Same-algorithm scaling efficiency','parallel_efficiency'),
  ('median_expanded','Expanded nodes','expanded'),
  ('communication_overhead','Communication overhead (CO)','communication_overhead'),
  ('search_overhead','Search overhead (SO)','search_overhead'),
  ('load_balance','Owner work distribution (LB)','load_balance'),
  ('load_balance_expanded','Expansion imbalance','expansion_imbalance'),
  ('heuristic_calls','Heuristic calls','heuristic_calls'),
  ('heuristic_ms','Heuristic time, summed over threads (ms)','heuristic_time'),
  ('heuristic_share','Heuristic time / search time','heuristic_share'),
]

# y-axis definition shown under each chart title (per query first, then mean over queries).
FORMULAS={
  'median_ms':'y = T(P): wall-clock search time in ms',
  'speedup_vs_sequential':'y = T_seq / T_algo(P)',
  'scaling_speedup':'y = T_algo(1) / T_algo(P)',
  'scaling_efficiency':'y = T_algo(1) / (P × T_algo(P))',
  'median_expanded':'y = number of expanded nodes',
  'communication_overhead':'y = remote messages / generated nodes',
  'search_overhead':'y = expanded_algo / expanded_seq − 1',
  'load_balance':'y = max_i work_i / mean_i work_i   (HDA*: assigned nodes, others: expansions)',
  'load_balance_expanded':'y = max_i expanded_i / mean_i expanded_i',
  'heuristic_calls':'y = number of h(v) calls',
  'heuristic_ms':'y = Σ_threads time inside h(v) − timer overhead',
  'heuristic_share':'y = heuristic time / T(P)',
}

# Fixed color per series so every chart uses the same legend colors.
SERIES_COLORS={
  'sequential':'#222222','dijkstra':'#8c6d31','bidirectional':'#359268','shared':'#c46b28',
  'hda / abstract':'#1379b5','hda / azobrist':'#7b3fa0','hda / mixed':'#c0392b',
  'hda / zobrist':'#17a2b8','hda / mod':'#6a7a28',
  'bidir_hda / abstract':'#0b4f7a','bidir_hda / azobrist':'#4b1f66','bidir_hda / mixed':'#7a1e14',
  'bidir_hda / zobrist':'#0d6876','bidir_hda / mod':'#3d4717',
}
MISSING='#c4c4c4'
FONT='font-family="Helvetica, Arial, sans-serif"'

def label(row):
    a=row['algorithm']
    if a=='bidir_parallel':a='bidirectional'  # P=2 point of the bidirectional line
    return a+((' / '+row['hash']) if a in ('hda','bidir_hda') else '')

def nice_ticks(lo, hi, n=6):
    span=hi-lo
    raw=span/max(1,n-1); mag=10**math.floor(math.log10(raw))
    step=min((m*mag for m in (1,2,2.5,5,10) if m*mag>=raw), default=raw)
    start=math.floor(lo/step+1e-9)*step
    end=math.ceil(hi/step-1e-9)*step
    k=int(round((end-start)/step))
    return [round(start+i*step,12) for i in range(k+1)]

def fmt(y):
    if y==0:return '0'
    if abs(y)>=1e4:return f'{y/1e3:.0f}K' if abs(y)<1e6 else f'{y/1e6:.1f}M'
    return f'{y:.3g}'

def svg_chart(rows, metric, ylabel, title, output, all_names):
    series={}
    for row in rows:
        try:y=float(row[metric]);x=int(row['threads'])
        except (ValueError,KeyError,TypeError):continue
        if not math.isfinite(y):continue
        series.setdefault(label(row),[]).append((x,y))
    if not series:return
    width,height=960,560;left,right,top,bottom=95,230,92,70
    plot_w=width-left-right;plot_h=height-top-bottom
    xvalues=sorted({x for values in series.values() for x,_ in values})
    yvalues=[y for values in series.values() for _,y in values]
    lo=min(0,min(yvalues));hi=max(yvalues)
    if abs(hi-lo)<1e-14:hi=lo+1
    ticks=nice_ticks(lo,hi)
    ymin,ymax=ticks[0],ticks[-1]
    def xx(x):return left+plot_w*(xvalues.index(x)/max(1,len(xvalues)-1))
    def yy(y):return top+plot_h*(ymax-y)/(ymax-ymin)
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
         '<rect width="100%" height="100%" fill="white"/>',
         f'<text x="{left}" y="34" font-size="20" font-weight="bold" {FONT} fill="#222">{html.escape(title)}</text>',
         f'<text x="{left}" y="60" font-size="14" {FONT} fill="#555">{html.escape(FORMULAS.get(metric,""))}</text>',
         f'<text x="{left+plot_w/2}" y="{height-20}" font-size="14" text-anchor="middle" {FONT} fill="#333">Number of worker threads (P)</text>',
         f'<text x="24" y="{top+plot_h/2}" font-size="14" transform="rotate(-90 24 {top+plot_h/2})" text-anchor="middle" {FONT} fill="#333">{html.escape(ylabel)}</text>']
    for y in ticks:
        py=yy(y)
        out.append(f'<line x1="{left}" y1="{py:.1f}" x2="{left+plot_w}" y2="{py:.1f}" stroke="{"#999" if y==0 else "#ececec"}"/>')
        out.append(f'<text x="{left-9}" y="{py+4:.1f}" font-size="12" text-anchor="end" {FONT} fill="#555">{fmt(y)}</text>')
    out.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top+plot_h}" stroke="#999"/>')
    for x in xvalues:
        out.append(f'<line x1="{xx(x):.1f}" y1="{top+plot_h}" x2="{xx(x):.1f}" y2="{top+plot_h+5}" stroke="#999"/>')
        out.append(f'<text x="{xx(x):.1f}" y="{top+plot_h+22}" font-size="13" text-anchor="middle" {FONT} fill="#333">{x}</text>')
    # Single-point series (sequential, dijkstra): dashed horizontal reference line.
    label_ys=[]
    for name,values in sorted(series.items(),key=lambda kv:-kv[1][0][1]):
        if len({x for x,_ in values})!=1:continue
        color=SERIES_COLORS.get(name,'#555');y=values[0][1];py=yy(y)
        out.append(f'<line x1="{left}" y1="{py:.2f}" x2="{left+plot_w}" y2="{py:.2f}" stroke="{color}" stroke-width="1.8" stroke-dasharray="7 5"/>')
        ty=py-6
        for prev in label_ys:  # keep reference labels from overlapping
            if abs(ty-prev)<15:ty=prev+15
        label_ys.append(ty)
        out.append(f'<text x="{left+8}" y="{ty:.2f}" font-size="12" {FONT} fill="{color}" stroke="white" stroke-width="3" paint-order="stroke">{html.escape(name)} = {fmt(y)}</text>')
    for name,values in sorted(series.items()):
        if len({x for x,_ in values})==1:continue
        color=SERIES_COLORS.get(name,'#555');values.sort()
        coords=' '.join(f'{xx(x):.2f},{yy(y):.2f}' for x,y in values)
        out.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2.5" stroke-linejoin="round"/>')
        for x,y in values:out.append(f'<circle cx="{xx(x):.2f}" cy="{yy(y):.2f}" r="4" fill="white" stroke="{color}" stroke-width="2.2"/>')
    # Legend lists every series of the dataset; ones without data here are greyed out.
    lx=width-right+22
    for i,name in enumerate(all_names):
        ly=top+10+i*26;present=name in series
        color=SERIES_COLORS.get(name,'#555') if present else MISSING
        single=present and len({x for x,_ in series[name]})==1
        dash=' stroke-dasharray="6 4"' if single else ''
        out.append(f'<line x1="{lx}" y1="{ly}" x2="{lx+24}" y2="{ly}" stroke="{color}" stroke-width="3"{dash}/>')
        text=name+('' if present else '  (n/a)')
        out.append(f'<text x="{lx+32}" y="{ly+4.5}" font-size="13" {FONT} fill="{"#222" if present else MISSING}">{html.escape(text)}</text>')
    out.append('</svg>')
    output.write_text('\n'.join(out),encoding='utf-8')

ALGO_COLORS={'dijkstra':'#8c6d31','sequential':'#222222','bidirectional':'#359268','bidir_parallel':'#359268',
             'shared':'#c46b28','hda':'#1379b5','bidir_hda':'#4b1f66'}

def svg_runtime_bars(rows, title, output):
    """Horizontal bar chart: mean search time (ms) of every variant."""
    bars=[]
    for row in rows:
        try:y=float(row['median_ms'])
        except (ValueError,KeyError,TypeError):continue
        if not math.isfinite(y):continue
        a=row['algorithm']
        name=a+(' / '+row['hash'] if a in ('hda','bidir_hda') else '')+f"  (P={row['threads']})"
        bars.append((y,name,a))
    if not bars:return
    bars.sort()
    row_h=24;left,right,top,bottom=230,90,70,50
    width=900;plot_w=width-left-right;height=top+row_h*len(bars)+bottom
    ymax=max(y for y,_,_ in bars) or 1
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
         '<rect width="100%" height="100%" fill="white"/>',
         f'<text x="{width/2}" y="35" font-size="21" font-family="sans-serif" text-anchor="middle" fill="#222">{html.escape(title)}</text>',
         f'<text x="{left+plot_w/2}" y="{height-15}" font-size="14" text-anchor="middle" font-family="sans-serif">Mean search time (ms), lower is better</text>']
    for i,(y,name,a) in enumerate(bars):
        py=top+i*row_h;w=plot_w*y/ymax
        color=ALGO_COLORS.get(a,'#888')
        out.append(f'<text x="{left-8}" y="{py+row_h*0.68:.1f}" font-size="13" text-anchor="end" font-family="sans-serif">{html.escape(name)}</text>')
        out.append(f'<rect x="{left}" y="{py+3}" width="{max(w,1):.1f}" height="{row_h-6}" fill="{color}"/>')
        out.append(f'<text x="{left+w+6:.1f}" y="{py+row_h*0.68:.1f}" font-size="12" font-family="sans-serif" fill="#222">{y:.3g} ms</text>')
    seq=[y for y,_,a in bars if a=='sequential']
    if seq:
        px=left+plot_w*seq[0]/ymax
        out.append(f'<line x1="{px:.1f}" y1="{top-6}" x2="{px:.1f}" y2="{top+row_h*len(bars)}" stroke="#222" stroke-width="1.5" stroke-dasharray="6 4"/>')
        out.append(f'<text x="{px+4:.1f}" y="{top-10}" font-size="12" font-family="sans-serif" fill="#222">sequential = {seq[0]:.3g} ms</text>')
    out.append('</svg>')
    output.write_text('\n'.join(out),encoding='utf-8')

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--csv',type=Path,required=True);ap.add_argument('--out',type=Path,required=True)
    args=ap.parse_args();args.out.mkdir(exist_ok=True,parents=True)
    with args.csv.open(newline='',encoding='utf-8') as f:rows=list(csv.DictReader(f))
    by_dataset={}
    for r in rows:by_dataset.setdefault(r['dataset'],[]).append(r)
    count=0
    for dataset,data in by_dataset.items():
        order=list(SERIES_COLORS)
        all_names=sorted({label(r) for r in data},key=lambda n:(order.index(n) if n in order else len(order),n))
        profiled=any(float(r.get('heuristic_ms') or 0)>0 for r in data)
        for key,ylabel,suffix in METRICS:
            if key in ('heuristic_ms','heuristic_share') and not profiled:continue  # only with --profile-heuristic
            path=args.out / f'{dataset}_{suffix}.svg'
            svg_chart(data,key,ylabel,dataset+' / '+ylabel,path,all_names)
            count+=int(path.is_file())
        path=args.out / f'{dataset}_runtime_bars.svg'
        svg_runtime_bars(data,dataset+' / Search time per variant',path)
        count+=int(path.is_file())
    print(f'Generated {count} dependency-free SVG charts')
if __name__=='__main__':main()
