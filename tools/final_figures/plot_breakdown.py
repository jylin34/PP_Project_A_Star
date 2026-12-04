#!/usr/bin/env python3
"""Time breakdown + latency distribution for every method.

usage: plot_breakdown.py PROF_DIR FINAL_RUNS_CSV GRID_SIZE OUT_PREFIX "Title" [HASH]
  PROF_DIR        output of prof_bench.py (runs.csv, blocks.csv; --profile-workflow 1)
  FINAL_RUNS_CSV  uninstrumented runs (time_ms used as the real latency)
  GRID_SIZE       0 for Taiwan, else 512 / 1024 / 2048
  HASH            HDA* hash policy to show (default azobrist)

Shares come from the profiled run (timer calls slow it down 1.6-2.6x, so
absolute profiled times are not used). Each query's real latency (median of
repeats, uninstrumented) is split by those shares; then segments are averaged
over queries (mean, like the speedup charts). Queries with no path are dropped.
"""
import csv, sys, statistics as st
from collections import defaultdict
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

prof_dir, final_csv, size, prefix, title = sys.argv[1:6]
HASH = sys.argv[6] if len(sys.argv) > 6 else "azobrist"
size = str(size)

# 8 groups, fixed order = fixed categorical slots (reference palette, light)
GROUPS = [
    ("Expansion / loop",            "#257de0", {"expansion", "other", "local_successor", "worker_init"}),
    ("Open list (heap)",            "#f47230", {"heap"}),
    ("State table (g, parent)",     "#00b894", {"state_table"}),
    ("Heuristic",                   "#f2a600", {"heuristic"}),
    ("Communication",               "#ee7fac", {"inbox", "remote_buffer", "send_batch", "hash_owner"}),
    ("Sync: locks / atomics / meet", "#008a17", {"mutex_wait", "credit_atomic", "termination_wake", "meet_check"}),
    ("Idle wait",                   "#6a4ce2", {"idle_wait"}),
    ("Thread spawn/join + setup",   "#ec4647", set()),
]
GROUP_OF = {b: g for g, _, bs in GROUPS for b in bs}
NAMES = {"sequential": "Sequential A*", "dijkstra": "Dijkstra", "bidirectional": "Bidirectional A* (seq)",
         "bidir_parallel": "Bidir parallel", "shared": "Shared-queue A*", "original": "Original HDA*",
         "bwca": "BWCA", "bwca-tuned": "BWCA tuned", "bwca-pamb": "BWCA + PAMB", "pamb": "PAMB",
         "bidir_hda": "Bidir HDA*"}
ORDER = list(NAMES)
SINGLE = ["sequential", "dijkstra", "bidirectional", "bidir_parallel"]
THREADED = ["shared", "original", "bwca", "bwca-tuned", "bwca-pamb", "pamb", "bidir_hda"]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


def keep(r):
    return str(r.get("grid_size", "0")) == size and r["hash"] in ("-", HASH)


# ---- real latency per (variant, threads, query) ----
final = [r for r in csv.DictReader(open(final_csv)) if keep(r)]
bad = {(r["seed"], r["query_id"]) for r in final if r["variant"] == "sequential" and r["found"] != "True"}
lat = defaultdict(list)
for r in final:
    q = (r["seed"], r["query_id"])
    if q not in bad:
        lat[(r["variant"], int(r["threads"]), q)].append(float(r["time_ms"]))
lat = {k: st.median(v) for k, v in lat.items()}

# ---- shares per profiled run ----
pruns = {}
for r in csv.DictReader(open(f"{prof_dir}/runs.csv")):
    if keep(r) and (r["seed"], r["query_id"]) not in bad:
        pruns[(r["variant"], int(r["threads"]), (r["seed"], r["query_id"]))] = r
pblocks = defaultdict(lambda: defaultdict(float))
for r in csv.DictReader(open(f"{prof_dir}/blocks.csv")):
    k = (r["variant"], int(r["threads"]), (r["seed"], r["query_id"]))
    if k in pruns:
        pblocks[k][GROUP_OF.get(r["block"], "Expansion / loop")] += float(r["ns"])

seg = defaultdict(lambda: defaultdict(list))   # (variant, threads) -> group -> [ms per query]
for k, r in pruns.items():
    if k not in lat:
        continue
    T = lat[k]
    workers = int(r["threads"])
    par = float(r["parallel_ms"])
    spawn = max(par - float(r["worker_ns"]) / workers / 1e6, 0.0)
    outside = min(float(r["setup_ms"]) + float(r["finalize_ms"]) + spawn, T)
    inside = T - outside
    tot = sum(pblocks[k].values()) or 1.0
    for g, _, _ in GROUPS[:-1]:
        seg[k[:2]][g].append(inside * pblocks[k][g] / tot)
    seg[k[:2]][GROUPS[-1][0]].append(outside)
mean_seg = {k: {g: st.mean(v) for g, v in d.items()} for k, d in seg.items()}
threads_all = sorted({t for _, t in mean_seg})

# table view of every bar (values behind the charts)
with open(f"{prefix}_breakdown.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["variant", "threads", "queries", "total_ms"] + [f"{g} (ms)" for g, _, _ in GROUPS] + [f"{g} (%)" for g, _, _ in GROUPS])
    for (v, t) in sorted(mean_seg, key=lambda k: (ORDER.index(k[0]), k[1])):
        d = mean_seg[(v, t)]
        tot = sum(d.values())
        w.writerow([v, t, len(seg[(v, t)][GROUPS[0][0]]), f"{tot:.3f}"] + [f"{d.get(g, 0):.3f}" for g, _, _ in GROUPS]
                   + [f"{100 * d.get(g, 0) / tot:.1f}" for g, _, _ in GROUPS])


def label(v, t):
    return NAMES[v] if v in ("sequential", "dijkstra", "bidirectional") else f"{NAMES[v]}  P={t}"


def draw(ax, rows, pct, xmax=None):
    """rows: list of (label, (variant, threads)); drawn top to bottom."""
    for i, (lab, key) in enumerate(rows):
        d = mean_seg[key]
        total = sum(d.values())
        left = 0.0
        for g, color, _ in GROUPS:
            w = d.get(g, 0.0) / total * 100 if pct else d.get(g, 0.0)
            if w > 0:
                ax.barh(i, w, left=left, height=0.68, color=color, edgecolor="white", linewidth=1.2)
            left += w
        if not pct:
            ax.text(left + (xmax or left) * 0.01, i, f"{total:.1f} ms", va="center", ha="left", fontsize=8.5, color=INK2)
    ax.set_yticks(range(len(rows)), [lab for lab, _ in rows], fontsize=9.5, color=INK)
    ax.set_ylim(len(rows) - 0.5, -0.5)
    if pct:
        ax.set_xlim(0, 100)
        ax.set_xlabel("Share of latency (%)", fontsize=9.5, color=INK2)
    else:
        ax.set_xlim(0, (xmax or ax.get_xlim()[1]) * 1.16)
        ax.set_xlabel("Latency (ms, mean over queries)", fontsize=9.5, color=INK2)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#bdbdbd")
    ax.tick_params(axis="x", colors=INK2, labelsize=9)
    ax.tick_params(axis="y", length=0)


def finish(fig, sub, out):
    handles = [Patch(facecolor=c, edgecolor="white", label=g) for g, c, _ in GROUPS]
    fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False, fontsize=10, bbox_to_anchor=(0.5, -0.01))
    fig.suptitle(f"{title} — {sub}", x=0.02, ha="left", fontsize=13.5, color=INK)
    fig.text(0.02, 0.955, "Shares from a profiled run, applied to real (uninstrumented) latency; mean over queries. "
             f"HDA* hash = {HASH}.", fontsize=9.5, color=INK2, ha="left")
    for ext in ("png", "svg"):
        fig.savefig(f"{out}.{ext}", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("wrote", out)


def grid_of(n, cols):
    rows = (n + cols - 1) // cols
    return rows, cols


# ---- A: one panel per method, rows = threads ----
panels = [("Single-configuration baselines", [(label(v, t), (v, t)) for v in SINGLE for t in threads_all if (v, t) in mean_seg])]
for v in THREADED:
    rws = [(f"P = {t}", (v, t)) for t in threads_all if (v, t) in mean_seg]
    if rws:
        panels.append((NAMES[v], rws))
for pct in (True, False):
    nr, nc = grid_of(len(panels), 2)
    fig, axes = plt.subplots(nr, nc, figsize=(15, 2.0 + nr * (0.42 * len(threads_all) + 1.3)), squeeze=False)
    for ax, (name, rws) in zip(axes.flat, panels):
        xmax = max(sum(mean_seg[k].values()) for _, k in rws)
        draw(ax, rws, pct, xmax)
        ax.set_title(name, loc="left", fontsize=11.5, color=INK, pad=6)
    for ax in list(axes.flat)[len(panels):]:
        ax.axis("off")
    fig.tight_layout(rect=(0, 0.05, 1, 0.94), h_pad=2.2, w_pad=3)
    finish(fig, "time breakdown per method as threads grow" + (" (%)" if pct else " (ms)"),
           f"{prefix}_breakdown_by_method_{'pct' if pct else 'ms'}")

# ---- B: one panel per thread count, rows = methods (sequential A* as reference in every panel) ----
for pct in (True, False):
    nr, nc = grid_of(len(threads_all), 2)
    fig, axes = plt.subplots(nr, nc, figsize=(15, 2.0 + nr * 5.0), squeeze=False)
    for ax, t in zip(axes.flat, threads_all):
        rws = [("Sequential A*  (reference)", ("sequential", 1))] if t != 1 else []
        rws += [(label(v, t), (v, t)) for v in ORDER if (v, t) in mean_seg]
        xmax = max(sum(mean_seg[k].values()) for _, k in rws)
        draw(ax, rws, pct, xmax)
        ax.set_title(f"P = {t}", loc="left", fontsize=11.5, color=INK, pad=6)
    for ax in list(axes.flat)[len(threads_all):]:
        ax.axis("off")
    fig.tight_layout(rect=(0, 0.05, 1, 0.94), h_pad=2.2, w_pad=3)
    finish(fig, "time breakdown of every method at the same thread count" + (" (%)" if pct else " (ms)"),
           f"{prefix}_breakdown_by_threads_{'pct' if pct else 'ms'}")

# ---- C: latency distribution over queries (uninstrumented), one panel per method ----
meths = [v for v in ORDER if any(k[0] == v for k in lat)]
nr, nc = grid_of(len(meths), 4)
fig, axes = plt.subplots(nr, nc, figsize=(16, 3.4 * nr), sharey=True, squeeze=False)
for ax, v in zip(axes.flat, meths):
    ts = sorted({k[1] for k in lat if k[0] == v})
    data = [[lat[k] for k in lat if k[0] == v and k[1] == t] for t in ts]
    ax.boxplot(data, positions=range(len(ts)), widths=0.5, showfliers=False,
               medianprops=dict(color=INK, linewidth=1.6), boxprops=dict(color="#9c9c9c"),
               whiskerprops=dict(color="#9c9c9c"), capprops=dict(color="#9c9c9c"))
    for i, d in enumerate(data):
        ax.scatter([i] * len(d), d, s=14, color="#257de0", alpha=0.65, zorder=3, linewidths=0)
        ax.scatter([i], [st.mean(d)], marker="D", s=30, color="#f47230", zorder=4, edgecolor="white", linewidth=0.8)
    ax.set_xticks(range(len(ts)), [str(t) for t in ts])
    ax.set_yscale("log")
    ax.set_title(NAMES[v], loc="left", fontsize=11, color=INK)
    ax.set_xlabel("Threads", fontsize=9, color=INK2)
    ax.grid(axis="y", color=GRID, linewidth=0.8, which="both")
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
for ax in list(axes.flat)[len(meths):]:
    ax.axis("off")
for r in range(nr):
    axes[r][0].set_ylabel("Latency per query (ms, log)", fontsize=9.5, color=INK2)
handles = [plt.Line2D([], [], color=INK, linewidth=1.6, label="Median"),
           plt.Line2D([], [], marker="D", linestyle="", color="#f47230", markeredgecolor="white", label="Mean"),
           plt.Line2D([], [], marker="o", linestyle="", color="#257de0", alpha=0.65, label="One query"),
           Patch(facecolor="white", edgecolor="#9c9c9c", label="IQR box, whiskers 1.5×IQR")]
fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False, fontsize=10, bbox_to_anchor=(0.5, -0.01))
fig.suptitle(f"{title} — latency distribution over queries (uninstrumented, HDA* hash = {HASH})",
             x=0.02, ha="left", fontsize=13.5, color=INK)
fig.tight_layout(rect=(0, 0.04, 1, 0.96))
for ext in ("png", "svg"):
    fig.savefig(f"{prefix}_latency_distribution.{ext}", dpi=200, bbox_inches="tight", facecolor="white")
print("wrote", f"{prefix}_latency_distribution")
