import csv, statistics as st
from collections import defaultdict
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
d = defaultdict(list)
import sys
SRC = sys.argv[1] if len(sys.argv) > 1 else "../taiwan_lab2/runs.csv"
PFX = sys.argv[2] if len(sys.argv) > 2 else "bidir"
SIZE = sys.argv[3] if len(sys.argv) > 3 else None          # grid size filter (None = all rows)
NAME = sys.argv[4] if len(sys.argv) > 4 else "Taiwan OSM"
rows = [r for r in csv.DictReader(open(SRC)) if SIZE is None or r.get("grid_size") == SIZE]
# drop queries with no path (they only time setup)
bad = {(r.get("seed", "0"), r["query_id"]) for r in rows if r["algorithm"] == "sequential" and r["found"] != "True"}
for r in rows:
    q = (r.get("seed", "0"), r["query_id"])
    if r["algorithm"] in ("sequential", "bidir_parallel", "bidirectional") and q not in bad:
        d[(r["algorithm"], q)].append(r)
def m(a, q, k): return st.median(float(x[k]) for x in d[(a, q)])
Q = sorted({k[1] for k in d}, key=lambda q: m("sequential", q, "expanded_nodes"))
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, AQUA, GRAY = "#257de0", "#f47230", "#00b894", "#9c9c9c"
plt.rcParams.update({"font.family": ["Noto Sans", "DejaVu Sans"], "font.size": 11,
                     "axes.edgecolor": AXIS, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "text.color": INK})
def style(ax, axis="y"):
    for s in ("top", "right", "left"): ax.spines[s].set_visible(False)
    getattr(ax, f"{axis}axis").grid(True, color=GRID, lw=0.8); ax.set_axisbelow(True); ax.tick_params(length=0)
def save(fig, name):
    for ext in ("png", "svg"):
        fig.savefig(f"{name}.{ext}", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
GRIDDED = SIZE not in (None, "0")
qname = lambda q: f"s{q[0]} q{q[1]}" if GRIDDED else f"q{q[1]}"
labels = [f"{qname(q)}\n{m('sequential', q, 'expanded_nodes')/1000:.0f}K" for q in Q]
x = range(len(Q))

# ---- 1. per-query speedup ----
sp_bp = [m("sequential", q, "time_ms") / m("bidir_parallel", q, "time_ms") for q in Q]
sp_bd = [m("sequential", q, "time_ms") / m("bidirectional", q, "time_ms") for q in Q]
fig, ax = plt.subplots(figsize=(13, 4.8))
w = 0.38
ax.bar([i - w/2 for i in x], sp_bd, w, color=ORANGE, edgecolor="white", lw=1.5, label=f"Bidirectional A* (1 thread)  mean {st.mean(sp_bd):.2f}×")
ax.bar([i + w/2 for i in x], sp_bp, w, color=BLUE, edgecolor="white", lw=1.5, label=f"Bidir parallel (2 threads)  mean {st.mean(sp_bp):.2f}×")
for i, v in enumerate(sp_bp):
    if v > 1.3: ax.text(i + w/2, v + 0.05, f"{v:.1f}×", ha="center", fontsize=9.5)
ax.axhline(1, color=INK, ls="--", lw=1.3, label="Sequential A* (= 1.0)")
ax.set_xticks(list(x)); ax.set_xticklabels(labels, fontsize=8.5)
ax.set_xlabel("Query (sorted by sequential A* expansions)"); ax.set_ylabel("Speedup vs sequential A*")
ax.set_title(f"{NAME} ({len(Q)} queries) — bidirectional A* speedup per query", loc="left", fontsize=13, pad=10)
style(ax)
if GRIDDED: ax.legend(frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.2), fontsize=10)
else: ax.legend(frameon=False, ncol=3, loc="upper left", fontsize=10)
if max(sp_bp) > 5:
    ax.set_yscale("log"); ax.set_ylim(min(sp_bd + sp_bp) * 0.7, max(sp_bp) * 1.6)
    ax.set_ylabel("Speedup vs sequential A* (log scale)")
else:
    ax.set_ylim(0, max(1.8, max(sp_bp) * 1.15))
save(fig, f"{PFX}_1_speedup_per_query")

# ---- 2. expanded nodes per query (normalised to sequential A*) ----
f_ = [m("bidir_parallel", q, "forward_expanded") / m("sequential", q, "expanded_nodes") for q in Q]
b_ = [m("bidir_parallel", q, "backward_expanded") / m("sequential", q, "expanded_nodes") for q in Q]
bd = [m("bidirectional", q, "expanded_nodes") / m("sequential", q, "expanded_nodes") for q in Q]
fig, ax = plt.subplots(figsize=(13, 4.8))
ax.bar(x, f_, 0.62, color=BLUE, edgecolor="white", lw=1.5, label="Bidir parallel: forward thread")
ax.bar(x, b_, 0.62, bottom=f_, color="#84b9f3", edgecolor="white", lw=1.5, label="Bidir parallel: backward thread")
ax.plot(list(x), bd, ls="none", marker="D", ms=8, color=ORANGE, mec="white", mew=1.2, label="Bidirectional A* (1 thread) total")
ax.axhline(1, color=INK, ls="--", lw=1.3, label="Sequential A* work (= 1.0)")
ax.set_xticks(list(x)); ax.set_xticklabels(labels, fontsize=8.5)
ax.set_xlabel("Query (sorted by sequential A* expansions)")
ax.set_ylabel("Expanded nodes / sequential A*")
ax.set_title(f"{NAME} — expanded nodes per query (forward + backward thread)", loc="left", fontsize=13, pad=10)
style(ax); ax.legend(frameon=False, ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.2), fontsize=10); ax.set_ylim(0, max(3.0, max(bd) * 1.08))
save(fig, f"{PFX}_2_expanded_per_query")

# ---- 3. median overhead factors ----
ns = lambda a, k: sum(m(a, q, "time_ms") for q in Q) / sum(m(a, q, k) for q in Q) * 1e6
seq_ns = ns("sequential", "expanded_nodes")
bd_ns = ns("bidirectional", "expanded_nodes")
bp_ns = sum(m("bidir_parallel", q, "time_ms") for q in Q) / sum(max(m("bidir_parallel", q, "forward_expanded"), m("bidir_parallel", q, "backward_expanded")) for q in Q) * 1e6
work_total = {a: st.mean(m(a, q, "expanded_nodes") / m("sequential", q, "expanded_nodes") for q in Q)
              for a in ("sequential", "bidirectional", "bidir_parallel")}
crit = st.mean(max(a, b) for a, b in zip(f_, b_))
fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
ax = axes[0]
names = ["Sequential A*", "Bidirectional A*\n(1 thread)", "Bidir parallel\n(total, 2 thr)", "Bidir parallel\n(busier thread)"]
vals = [1.0, work_total["bidirectional"], work_total["bidir_parallel"], crit]
cols = [GRAY, ORANGE, "#84b9f3", BLUE]
ax.bar(range(4), vals, 0.6, color=cols, edgecolor="white", lw=2)
for i, v in enumerate(vals): ax.text(i, v + 0.04, f"{v:.2f}×", ha="center", fontsize=10.5)
ax.axhline(0.5, color=AQUA, ls=":", lw=1.8, label="ideal per thread with 2 threads = 0.5×"); ax.legend(frameon=False, loc="upper right", fontsize=9.5)
ax.set_xticks(range(4)); ax.set_xticklabels(names, fontsize=9.5)
ax.set_ylabel("Expanded nodes / sequential A* (mean)"); ax.set_ylim(0, max(vals) * 1.25)
ax.set_title("Work: how many nodes", loc="left", fontsize=12); style(ax)
ax = axes[1]
names = ["Sequential A*", "Bidirectional A*\n(1 thread)", "Bidir parallel\n(per thread)"]
vals = [seq_ns, bd_ns, bp_ns]
ax.bar(range(3), vals, 0.55, color=[GRAY, ORANGE, BLUE], edgecolor="white", lw=2)
for i, v in enumerate(vals): ax.text(i, v + max(vals) * 0.02, f"{v:.0f} ns  ({v/seq_ns:.2f}×)", ha="center", fontsize=10.5)
ax.set_xticks(range(3)); ax.set_xticklabels(names, fontsize=9.5)
ax.set_ylabel("ns per node (Σ time ÷ Σ nodes)"); ax.set_ylim(0, max(vals) * 1.25)
ax.set_title("Cost: how expensive each node is", loc="left", fontsize=12); style(ax)
fig.suptitle(f"{NAME} — bidirectional A*: time ≈ work × cost per node",
             x=0.04, ha="left", fontsize=13)
fig.tight_layout()
save(fig, f"{PFX}_3_overhead_breakdown")
print("mean", seq_ns, bd_ns, bp_ns, work_total, crit, st.mean(sp_bp), st.mean(sp_bd))
