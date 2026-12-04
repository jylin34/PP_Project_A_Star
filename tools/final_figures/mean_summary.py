"""Build a summary with speedup_vs_sequential = arithmetic MEAN over queries of
(T_seq / T_variant), where each T is the median over repeats of that query.
usage: mean_summary.py runs.csv out_summary.csv"""
import csv, sys, statistics as st
from collections import defaultdict
src, out = sys.argv[1], sys.argv[2]
t = defaultdict(list)
rows = list(csv.DictReader(open(src)))
# drop queries with no path: they only time setup, not search
bad = {(r.get("grid_size", "0"), r.get("seed", "0"), r["query_id"]) for r in rows
       if r["variant"] == "sequential" and r["found"] != "True"}
if bad: print("excluded unreachable queries:", sorted(bad))
for r in rows:
    q = (r.get("grid_size", "0"), r.get("seed", "0"), r["query_id"])
    if q in bad: continue
    t[(r.get("grid_size", "0"), r["variant"], int(r["threads"]), r["hash"], q)].append(float(r["time_ms"]))
t = {k: st.median(v) for k, v in t.items()}
groups = defaultdict(list)
for (gs, v, p, h, q), ms in t.items():
    seq = t.get((gs, "sequential", 1, "-", q))
    if seq: groups[(gs, v, p, h)].append(seq / ms)
with open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["grid_size", "variant", "threads", "hash", "queries", "speedup_vs_sequential", "median", "min", "max"])
    for (gs, v, p, h), xs in sorted(groups.items(), key=lambda kv: (int(kv[0][0]), kv[0][1], kv[0][2], kv[0][3])):
        w.writerow([gs, v, p, h, len(xs), f"{st.mean(xs):.4f}", f"{st.median(xs):.4f}", f"{min(xs):.4f}", f"{max(xs):.4f}"])
