"""Dependency-free SVGs for final comparisons (points at actual measured P)."""
import html, math, re
from collections import defaultdict
from pathlib import Path
COLORS={'dijkstra':'#816a48','sequential':'#202020','bidirectional':'#29836e','bidir_parallel':'#5aa797','shared':'#b66a34','bidir_hda':'#8854aa','original':'#487cb6','bwca':'#bc5260','bwca-tuned':'#217842','bwca-pamb':'#b58c2d','pamb':'#7f7f7f','bwca-idle':'#3297a7'}
METRICS={'time_ms':'Search runtime (ms)','speedup_vs_sequential':'Speedup vs sequential A*','speedup_vs_original':'Speedup vs original HDA*','scaling_efficiency':'P=1 scaling efficiency','expanded_nodes':'Expanded nodes','atomic_ops_per_credit':'Atomic RMW per logical credit'}
def plot(rows,k,label,title,path):
    series=defaultdict(list)
    for r in rows:
        y=r.get(k)
        if y is not None and math.isfinite(y):series[r['variant']].append((r['threads'],y))
    if not series:return
    width,height=1000,550;left,top,pw,ph=86,80,670,390
    xs=sorted({x for points in series.values() for x,y in points});hi=max(y for points in series.values() for x,y in points)*1.12 or 1
    def xx(x):return left+pw*(x-min(xs))/max(1,max(xs)-min(xs))
    def yy(y):return top+ph*(1-y/hi)
    def txt(x,y,s,size=13,anchor='start',color='#27313a'):
        return f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" text-anchor="{anchor}" fill="{color}">{html.escape(str(s))}</text>'
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" font-family="Arial, sans-serif"><rect width="100%" height="100%" fill="white"/>',txt(left,29,title,20),txt(left,53,label,15)]
    for i in range(6):
        y=i*hi/5;v=yy(y);out.extend([f'<path d="M{left} {v:.2f}H{left+pw}" stroke="#dce1e5"/>',txt(left-10,v+4,f'{y:.3g}',12,'end')])
    for x in xs:out.append(txt(xx(x),top+ph+23,x,12,'middle'))
    out.append(txt(left+pw/2,height-22,'Worker threads (P)',14,'middle'))
    if k.startswith('speedup') and hi>=1:out.append(f'<path d="M{left} {yy(1):.2f}H{left+pw}" stroke="#7b8790" stroke-dasharray="5 5"/>')
    for i,(v,points) in enumerate(sorted(series.items())):
        c=COLORS[v];points.sort();coords=' '.join(f'{xx(x):.2f},{yy(y):.2f}' for x,y in points)
        if len(points)>1:out.append(f'<polyline points="{coords}" fill="none" stroke="{c}" stroke-width="2.5"/>')
        for x,y in points:out.append(f'<circle cx="{xx(x):.2f}" cy="{yy(y):.2f}" r="4" fill="white" stroke="{c}" stroke-width="2"/>')
        ly=top+10+i*26;out.extend([f'<path d="M780 {ly}h22" stroke="{c}" stroke-width="3"/>',txt(810,ly+4,v,12)])
    out.append('</svg>');path.write_text('\n'.join(out))
def plot_all(rows,out,hashes):
    for dataset,size in sorted({(r['dataset'],r['grid_size']) for r in rows}):
        name=re.sub(r'[^a-zA-Z0-9_.-]','_',f'{dataset}_{size}' if size else dataset)
        for h in hashes:
            subset=[r for r in rows if (r['dataset'],r['grid_size'])==(dataset,size) and r['hash'] in ('-',h)]
            for k,label in METRICS.items():plot(subset,k,label,f'{name} / {h}',out/f'{name}_{h}_{k}.svg')
