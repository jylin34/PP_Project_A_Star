# Unified final evaluation

Base: `b39bb5b`. No search algorithm or policy implementation changed in this integration.

## Frozen experimental design

Original HDA = baseline/fixed (B=32,F=8). BWCA = batch-all/fixed at 32/8. BWCA-tuned = batch-all/fixed using the table in `benchmark_pamb.TUNED` frozen before the PAMB evaluation. Unknown thread/hash pairs use 32/8 and are labelled `fallback_default`; Hsinchu parameters transferred to Taiwan are labelled `frozen_hsinchu_transfer` (not Taiwan-optimal). BWCA-PAMB = batch-all/priority-aware at 32/8. The seven base modes include Dijkstra, sequential, bidirectional, 2-thread bidirectional, shared, HDA and bidirectional HDA. BWCA/PAMB only affect unidirectional HDA; no claim of a corresponding bidirectional optimization. Optional `pamb`, `bwca-idle` retain the full earlier ablation.

## Run on one dedicated native Linux machine

Inspect topology (`lscpu -e=CPU,CORE,SOCKET,ONLINE`), record CPU model, physical cores, P/E-core/SMT configuration, compiler, RAM, OS, power mode. Avoid competing workloads. Do not mix WSL and native Linux runtime results. If using `taskset`, use the same verified affinity across all experiments; threads above P-core count must be labelled hybrid/SMT rather than equivalent physical cores.

```bash
# 70 searches; verify end-to-end workflow, not performance.
./run_final.sh --sizes 32 --seeds 314 --max-grid-queries 2 --threads 1 2 4 --repeats 1 --out results/final_smoke
# 6,210 searches (27 queries x 5 repeats x 46 configurations).
# New seeds not used in preceding batching/PAMB selection.
./run_final.sh --out results/final_grid
# Up to 4,600 searches if 20 queries available.
./run_final.sh --dataset osm --max-queries 20 --out results/final_hsinchu
# 1,380 searches if 10 queries available. Start with this smaller Taiwan evaluation.
./run_final.sh --dataset osm --osm-name taiwan \
  --nodes data/taiwan/nodes.csv --edges data/taiwan/edges.csv --queries data/taiwan/queries.csv \
  --max-queries 10 --repeats 3 --out results/final_taiwan
```

Taiwan CSVs are not in the supplied snapshot; obtain the exact dataset from the teammate, do not substitute Hsinchu. `tools/gr_to_csv.py` supports the existing UTM .gr format (numpy + pyproj required only for conversion). Each search starts a new process and loads/generates the graph and runs Dijkstra verification outside the reported search time; therefore a large road experiment may take substantially longer than the sum of `time_ms`. Do not use wall-clock script time as search runtime. Run experiments serially. If resources are tight, first reduce repeats/queries or restrict hashes, and record the design before starting.

## Output and resume

`manifest.json` includes parameters, Git commit/status, binary and helper SHA256, road input SHA256, platform, host, affinity, compiler and `lscpu` information. `checkpoint.jsonl` stores one complete randomized block per query/repeat, fsync after each block. `runs.csv`, `per_query_summary.csv`, `summary.csv`, `FINAL_REPORT.md` and SVGs are produced at completion. An interrupted block is rerun, not partially reused. Repeat exactly the original command plus `--resume`. Resume rejects changes in signature; preserve commit, input paths, binary, helpers, host and affinity. Never run two processes writing one output directory. Resume across sessions can still introduce temporal variability, so note it in the report. A complete run may be resumed to regenerate summaries without rerunning searches. Non-resume refuses nonempty directories.

## Metric definitions

All final comparisons use workflow/heuristic profiling OFF and Dijkstra path/cost verification. Search wall time includes thread startup/join. Repeats: median per query, then median of paired query ratios across seeds within a grid size, or across queries in a named road graph. `speedup_vs_sequential = T_seq/T_variant`; `speedup_vs_original = T_original(P,hash)/T_variant(P,hash)` only for unidirectional HDA variants. `scaling_speedup = T_variant(1)/T_variant(P)` and efficiency /P only when same variant has a P=1 baseline; no cross-algorithm baseline and no fixed-policy scaling claim for tuned configurations. `speedup_vs_min_threads` is a separate within-family ratio (may use changing tuned settings). CO=remote/generated, SO=expanded/expanded_seq−1, LB=assigned imbalance for hashed algorithms; use expansion imbalance for cross-algorithm comparisons. `atomic_ops_per_credit` is available only for single-direction HDA. Missing metrics are blank, not zero. Asynchronous search work can vary with execution order; inspect expanded nodes and timing dispersion rather than interpreting superlinear speedup as pure hardware efficiency. Grid seeds are new evaluation seeds, not proof of generalization across platforms; Hsinchu reuses earlier query population. Taiwan is a transfer experiment.

## Concurrency check (separate from performance)

```bash
cmake -S . -B build-tsan -DCMAKE_BUILD_TYPE=Debug \
  -DCMAKE_CXX_FLAGS='-fsanitize=thread -fno-omit-frame-pointer -g -O1' \
  -DCMAKE_EXE_LINKER_FLAGS='-fsanitize=thread'
cmake --build build-tsan -j2
TSAN_OPTIONS=halt_on_error=1 ctest --test-dir build-tsan --output-on-failure
```

TSan can be unsupported on some virtualized systems. A runtime initialization failure is not a clean race check. Even a successful finite test is not a proof of absence of races. Never benchmark the sanitizer binary.
