"""All methods vs sequential A* from a benchmark_final summary.csv.
usage: plot_all_methods.py summary.csv out_prefix "Title" """
import csv, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
src, prefix, title = sys.argv[1], sys.argv[2], sys.argv[3]
rows = list(csv.DictReader(open(src)))
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
plt.rcParams.update({"font.family": ["Noto Sans", "DejaVu Sans"], "font.size": 11,
                     "axes.edgecolor": AXIS, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "text.color": INK})
# line series (multi-thread) ; fixed colour per method across every figure
LINES = [("original", "Original HDA*", "#9c9c9c", "o"),
         ("bwca", "BWCA", "#257de0", "s"),
         ("bwca-tuned", "BWCA tuned", "#ee7fac", "v"),
         ("bwca-pamb", "BWCA + PAMB", "#00b894", "^"),
         ("pamb", "PAMB", "#f47230", "D"),
         ("bidir_hda", "Bidir HDA*", "#6a4ce2", "P"),
         ("shared", "Shared-queue A*", "#ec4647", "X")]
POINTS = [("bidir_parallel", "Bidir parallel (2 thr)", "#008a17", "*"),
          ("bidirectional", "Bidirectional A* (seq)", "#f2a600", "h"),
          ("dijkstra", "Dijkstra", "#505050", "p")]
sizes = sorted({r.get("grid_size", "0") for r in rows}, key=int)
for h in ["azobrist", "mixed"]:
    fig, axes = plt.subplots(1, len(sizes), figsize=(max(6.4 * len(sizes), 10.5), 5.2), squeeze=False)
    for ax, sz in zip(axes[0], sizes):
        R = [r for r in rows if r.get("grid_size", "0") == sz]
        P = sorted({int(r["threads"]) for r in R}); X = {p: i for i, p in enumerate(P)}
        def get(v, p):
            for r in R:
                if r["variant"] == v and int(r["threads"]) == p and r["hash"] in (h, "-") and r["speedup_vs_sequential"]:
                    return float(r["speedup_vs_sequential"])
        ax.axhline(1.0, color=INK, lw=1.4, ls="--", zorder=1, label="Sequential A* (= 1.0)")
        for v, name, c, m in LINES:
            pts = [(X[p], get(v, p)) for p in P if get(v, p) is not None]
            if pts:
                ax.plot(*zip(*pts), color=c, lw=2.6 if v.startswith("bwca") and v == "bwca" else 2,
                        marker=m, ms=7, mec="white", mew=1.2, label=name, zorder=3)
        for v, name, c, m in POINTS:
            pts = [(X[p], get(v, p)) for p in P if get(v, p) is not None]
            if pts:
                ax.plot(*zip(*pts), color=c, marker=m, ms=15 if m == "*" else 10, ls="none",
                        mec="white", mew=1.2, label=name, zorder=4)
        ax.set_xticks(range(len(P))); ax.set_xticklabels([str(p) for p in P]); ax.set_xlabel("Threads")
        ax.set_title(f"{sz}×{sz} grid" if sz != "0" else "", loc="left", fontsize=12)
        for s in ("top", "right", "left"): ax.spines[s].set_visible(False)
        ax.yaxis.grid(True, color=GRID, lw=0.8); ax.set_axisbelow(True); ax.tick_params(length=0)
        ys = [l.get_ydata() for l in ax.get_lines()]
        top = max(max(y) for y in ys if len(y)); ax.set_ylim(0, max(1.2, top * 1.08))
    axes[0][0].set_ylabel("Speedup vs sequential A*")
    hd, lb = axes[0][0].get_legend_handles_labels()
    fig.legend(hd, lb, frameon=False, ncol=4, loc="lower center", bbox_to_anchor=(0.5, -0.13), fontsize=10)
    fig.suptitle(f"{title} — all methods vs sequential A* — mean over queries (HDA* hash = {h})", x=0.04, ha="left", fontsize=13)
    fig.tight_layout()
    for ext in ("png", "svg"):
        fig.savefig(f"{prefix}_{h}.{ext}", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
