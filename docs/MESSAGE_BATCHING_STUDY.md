# Fixed message batching study (before AMB)

**Scope:** single-direction HDA*; no changes to C++ or credit accounting. Use the
same executable for all candidates, keeping `batch-all`, tile, pruning, graph,
query, hash, and thread count fixed within each paired comparison.

`--batch` currently controls BOTH the sender threshold and the maximum number
of messages drained from the receiver inbox per loop. `--flush-interval` is a
count of successful expansions, not a time deadline. An idle sender also flushes
all remaining messages. Low fill can result from either periodic/idle flushing
or destinations splitting messages; this study does not measure flush causes.
The reference is (32,8); every sweep must include it.

```sh
./run_batching.sh --sizes 64 --seeds 7 --max-grid-queries 2 --threads 2 4 --batches 8 32 --flush-intervals 1 8 --repeats 1 --include-profile --out results/batching_smoke
./run_batching.sh --sizes 1024 --seeds 7 42 --max-grid-queries 3 --threads 4 8 --batches 8 32 128 --flush-intervals 1 8 32 --repeats 5 --out results/batching_grid
./run_batching.sh --dataset osm --threads 4 8 --batches 8 32 128 --flush-intervals 1 8 32 --max-queries 10 --repeats 5 --out results/batching_osm
```

The default is 648 unprofiled runs (1024, 2 seeds, 3 queries, 2 threads, 2
hashes, 9 settings, 3 repetitions). `--include-profile` adds a separate
instrumented run for every setting. All runs are verified against Dijkstra.
Randomized order is reproducible using `--order-seed`. Checkpoint is written
per run; no automatic resume. Output directories must be empty.

## Metrics

- `speedup_vs_reference`: ratio of repeat-median runtimes on the same query,
  hash, thread count and profiling mode; aggregate by median across queries.
  Use only `unprofiled` for speedup claims.
- `effective_batch`: remote messages / nonempty remote transfers.
- `batch_fill`: effective batch / configured maximum. Both undefined if there
  are no transfers (blank CSV and N/A in plots).
- `remote_batch_ratio`, `remote_message_ratio`, `expansion_ratio`: ratio of
  repeat-median counts relative to (32,8), not direct measures of latency.
- `block_summary.csv` and `worker_blocks.csv` contain all 15 exclusive elapsed
  worker-time categories when profiling is enabled. Compare absolute times,
  counts and shares; summed worker time is not wall time. `mutex_wait` includes
  acquisition overhead and scheduler delays. `idle_wait` is not necessarily
  wasted time caused by batching. Medians of shares need not sum to 100%.
- `runtime_max_min` helps spot unstable timing. Profiled runs may perturb the
  search order. Do not infer a causal speedup from their breakdown alone.

## Decision for adaptive batching

First compare smaller/larger fixed thresholds and intervals against (32,8).
A good adaptive policy must also beat a tuned fixed setting on held-out queries,
not just the default. Only proceed if the data reveal a meaningful trade-off
between communication frequency and work availability. A possible future
policy uses a receiver idle hint, a bounded interval and mandatory flush before
sender sleep. Credits must be registered before publication. This is a proposal,
not an implementation in this patch.
