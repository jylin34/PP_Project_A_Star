#!/usr/bin/env python3
"""Per-query speedup vs sequential A* for every method, as a heatmap.

usage: plot_per_query_all.py RUNS_CSV GRID_SIZE OUT_PREFIX "Title"
  GRID_SIZE 0 = Taiwan. One figure per thread count P. Rows = methods (single-thread
  baselines and the 2-thread bidir parallel are repeated in every figure as reference),
  columns = queries sorted by sequential A* expansions, last column = mean over queries.
  Per query: median of repeats. HDA* hash = azobrist. Queries with no path are dropped.
"""
import csv, math, sys, statistics as st
from collections import defaultdict
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm

src, size, prefix, title = sys.argv[1], str(sys.argv[2]), sys.argv[3], sys.argv[4]
NAMES = {"dijkstra": "Dijkstra", "bidirectional": "Bidirectional A*", "bidir_parallel": "Bidir parallel",
         "shared": "Shared-queue A*", "original": "Original HDA*", "bwca": "BWCA", "bwca-tuned": "BWCA tuned",
         "bwca-pamb": "BWCA + PAMB", "pamb": "PAMB", "bidir_hda": "Bidir HDA*"}
FIXED = {"dijkstra": 1, "bidirectional": 1, "bidir_parallel": 2}
INK, INK2 = "#191919", "#666666"
# diverging: blue = faster, gray = same as sequential, red = slower
CMAP = LinearSegmentedColormap.from_list("div", ["#c93a3b", "#f2a3a0", "#efefef", "#84b9f3", "#1757ac"])

rows = [r for r in csv.DictReader(open(src)) if str(r.get("grid_size", "0")) == size
        and r["hash"] in ("-", "azobrist")]
bad = {(r["seed"], r["query_id"]) for r in rows if r["variant"] == "sequential" and r["found"] != "True"}
t = defaultdict(list)
exp = {}
for r in rows:
    q = (r["seed"], r["query_id"])
    if q in bad:
        continue
    t[(r["variant"], int(r["threads"]), q)].append(float(r["time_ms"]))
    if r["variant"] == "sequential":
        exp[q] = int(r["expanded_nodes"])
t = {k: st.median(v) for k, v in t.items()}
Q = sorted(exp, key=lambda q: exp[q])
seq = {q: t[("sequential", 1, q)] for q in Q}
threads = sorted({k[1] for k in t if k[0] not in FIXED and k[0] != "sequential"})
grid = size != "0"
qlab = [(f"s{q[0]} q{q[1]}" if grid else f"q{q[1]}") + f"\n{seq[q]:.1f} ms" for q in Q]

# one symmetric colour range for all figures of this dataset (log2 scale)
allsp = [seq[k[2]] / v for k, v in t.items() if k[0] != "sequential"]
L = max(abs(math.log2(x)) for x in allsp)
norm = TwoSlopeNorm(vmin=-L, vcenter=0, vmax=L)

for P in threads:
    meth = [(v, FIXED.get(v, P)) for v in NAMES if (v, FIXED.get(v, P), Q[0]) in t]
    M = [[seq[q] / t[(v, p, q)] for q in Q] for v, p in meth]
    for row in M:
        row.append(st.mean(row))
    fig, ax = plt.subplots(figsize=(1.0 * len(Q) + 4.2, 0.52 * len(meth) + 2.2))
    ax.imshow([[math.log2(x) for x in row] for row in M], cmap=CMAP, norm=norm, aspect="auto")
    for i, row in enumerate(M):
        for j, x in enumerate(row):
            strong = abs(math.log2(x)) > 0.55 * L
            ax.text(j, i, f"{x:.2f}" if x < 10 else f"{x:.1f}", ha="center", va="center", fontsize=9,
                    color="white" if strong else INK, fontweight="bold" if j == len(Q) else "normal")
    ax.axvline(len(Q) - 0.5, color="white", linewidth=4)
    ax.set_xticks(range(len(Q) + 1), qlab + ["Mean"], fontsize=8.5, color=INK2)
    ax.set_yticks(range(len(meth)), [f"{NAMES[v]}  (P={p})" for v, p in meth], fontsize=10, color=INK)
    ax.tick_params(length=0)
    ax.xaxis.tick_top()
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_xticks([x - 0.5 for x in range(1, len(Q) + 1)], minor=True)
    ax.set_yticks([y - 0.5 for y in range(1, len(meth))], minor=True)
    ax.grid(which="minor", color="white", linewidth=1.5)
    ax.tick_params(which="minor", length=0)
    ax.set_title(f"{title} — per-query speedup vs sequential A*, P = {P}", loc="left", fontsize=13,
                 color=INK, pad=42)
    fig.text(0.01, 0.01, "Cell = T_sequential / T_method for that query (median of repeats).  Blue = faster, "
             "red = slower, gray ≈ 1.  Columns sorted by sequential A* work; label = sequential time.  "
             "HDA* hash = azobrist.", fontsize=8.5, color=INK2)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    for ext in ("png", "svg"):
        fig.savefig(f"{prefix}_P{P}.{ext}", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("wrote", f"{prefix}_P{P}")
