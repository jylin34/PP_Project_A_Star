# HDA* workflow profiling

Base: `4cd6d9c` (`jylin-dev`). This change adds measurement, not a search optimization.
Only **unidirectional HDA*** is instrumented; shared queue, bidirectional HDA*,
and the existing benchmark interface are unchanged. No extra Python packages.

## Run

```bash
./run_profile.sh --dataset grid --sizes 64 --seeds 7 --max-grid-queries 2 \
  --density 0.1 --threads 1 2 4 8 --hash-policies azobrist mixed \
  --repeats 1 --out results/profile_smoke

./run_profile.sh --dataset grid --sizes 512 1024 --seeds 7 42 \
  --max-grid-queries 3 --density 0.1 --threads 1 2 4 8 \
  --hash-policies azobrist mixed --repeats 3 --out results/profile_grid

./run_profile.sh --dataset osm --threads 1 2 4 8 \
  --hash-policies azobrist mixed --max-queries 10 --repeats 3 \
  --out results/profile_osm
```

Use `--nodes`, `--edges`, `--queries`, `--osm-name` for another road dataset.
Grid job order and query generation are shared with `tools/benchmark.py`.
The wrapper builds Release, runs CTest, then profiles HDA* exclusively.
Each query/config/repeat is run twice in randomized order (profiling OFF/ON).
Both runs validate against Dijkstra and returned path validation. The normal
`./run_all.sh` benchmark remains the source for comparisons against other algorithms.
A nonempty output directory is rejected. Interrupted runs retain `checkpoint.jsonl`;
automatic resume of profiling jobs is not implemented.

Direct executable example:

```bash
build/parallel_astar --algorithm hda --grid 512 --seed 7 --density 0.1 \
  --threads 4 --hash azobrist --verify 1 --profile-workflow 1
```

`--profile-workflow 1` is mutually exclusive with `--profile-heuristic 1`
and valid only for `--algorithm hda`. Default is off. The two compile-time
HDA instantiations share the same algorithm logic; fine-grained timer reads
and counter updates are compiled out in the disabled instantiation. No new
lock, atomic, shared profile counter or changed termination logic is introduced.

## Workflow blocks

Each worker has a cache-line-aligned profile. Nested timed scopes pause their
parent, so the sum of blocks is exactly the measured worker elapsed time.
Timing is elapsed monotonic-clock time, **not CPU cycles or exclusive CPU time**.

| Block | Boundary |
|---|---|
| worker_init | worker outbox and bookkeeping initialization |
| inbox | inbox drain and received-message handling, excluding nested operations |
| heap | local priority queue push and combined top/pop |
| state_table | owner-only table find and update |
| expansion | expansion/control/pruning/edge traversal excluding nested blocks; includes stale-entry checks |
| heuristic | worker heuristic calls (initial root heuristic is in main setup) |
| hash_owner | worker successor ownership calculation |
| local_successor | local successor bookkeeping excluding nested operations |
| remote_buffer | sender outbox bookkeeping excluding nested operations |
| send_batch | destination inbox publication and notification, excluding mutex acquisition |
| mutex_wait | mutex acquisition elapsed time (includes uncontended cost and scheduling delay) |
| credit_atomic | each outstanding-work `fetch_add` / `fetch_sub`, including elapsed coherence delay |
| idle_wait | condition-variable wait including mutex reacquisition |
| termination_wake | termination flag and final notification, excluding mutex acquisition |
| other | remaining measured worker code including loop setup/control and timer transitions |

`credit_atomic` counts RMW operations on the outstanding counter, not every atomic
operation in the algorithm. Incumbent and done loads remain in their enclosing block.
`calls` counts scope entries, not expanded nodes. The main-thread setup,
thread launch-to-final-join span and finalization are separate wall-clock metrics;
thread creation overlaps worker computation, so the parallel span is not thread
creation cost. Search timing follows the existing function boundary (destructors
on function exit are not included). The trivial start==goal case has no worker time.

## Outputs and interpretation

- `runs.csv`: baseline and profiled runtime, expansions, CO/LB, setup/parallel/finalize.
- `worker_blocks.csv`: raw per-worker, per-block nanoseconds and scope counts.
- `query_summary.csv`: medians over repeats per query/config; slowdown is ratio
  of profiled to baseline medians, not a speedup; compare expanded counts too.
- `timing_summary.csv`: medians across queries within grid size or OSM dataset.
- `block_summary.csv`: per-run share = summed block time / summed worker elapsed
  time; arithmetic mean over repeats per query, then equal-weight mean over queries.
  Shares sum to one (apart from rounding); zero-worker runs have undefined shares
  and are excluded. Counts and total worker ns use the same averaging method.
- `workflow_breakdown.svg`: stacked shares; `PROFILE_REPORT.md`: ranked blocks.
- `manifest.json`: configuration, binary/input hashes, git state and platform.

Do NOT interpret sum of worker time as search wall time. Waiting and scheduling
are part of elapsed worker time. Fine-grained clock overhead is not subtracted:
short scopes can be timer dominated; instrumentation can change the expansion
order, communication and idle behavior. The paired run slowdown/expanded counts
are diagnostic. Use uninstrumented runs to establish optimization speedup.
For confirmation on Linux use sampling/hardware counters where permitted, e.g.
`perf stat` for whole process (includes graph loading and validation unless
separately scoped). Do not claim the atomic counter is the bottleneck from a
single instrumented measurement. If it is a plausible hotspot, verify by
isolated credit-batching ablation while preserving credit invariants.
