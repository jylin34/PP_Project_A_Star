# Batched Work Credit Accounting (BWCA)

## Motivation and scope

Workflow profiling of the team's HDA* identified an increasing measured cost of
updates to the shared `outstanding` counter as worker count grew. BWCA changes
only the work-credit accounting granularity in **single-direction HDA***. It
does not change the hash, heuristic, message threshold, pruning, ownership, or
algorithm selection. It is a project-specific optimization hypothesis, not a
claim of a previously unknown termination detection algorithm.

| `--credit-policy` | Child registration | Discarded inbox retirement |
|---|---|---|
| `baseline` (default) | per child | per message |
| `batch-register` | grouped within an expansion | per message |
| `batch-retire` | per child | grouped within one inbox drain |
| `batch-all` | grouped | grouped |

Heap entries (including stale/pruned entries and goals) still retire one at a
time in all policies. A remote flush triggered mid-expansion forces registration
of pending credits **before** publication; batching is not necessarily exactly
one RMW per expansion. Messages still flush at the original thresholds. The
policies are dispatched to compile-time specializations outside the worker loop.

## Safety invariant

Initially one credit represents the start entry (except the start==goal fast
path, which needs none). In the baseline the counter counts every registered
live heap entry, active expansion, buffered message and received message not yet
retired. An accepted inbox message transfers its existing credit to the heap.

With batched registration, unregistered children remain owner-private while an
active parent retains its registered credit. Before a message can become visible
in another owner's inbox, all pending registration is performed. Before retiring
the parent or entering the next worker-loop iteration, all pending children are
registered. No other thread can pop an unregistered local heap entry. Batched
retirement keeps each rejected message's credit live until the inbox drain has
finished processing that group. Thus temporarily delayed registration is guarded
by the active parent, and delayed retirement can only overcount, not falsely
signal termination. When the last registered credit retires, there is no work
capable of creating additional credits. The original acquire-release atomics and
inbox mutex/CV wakeup protocol are preserved.

The implementation checks counter zero, registered+1=retired and sent=received
after all workers join. These checks supplement, not replace, the safety argument
and Dijkstra/path validation. `start == goal` bypasses all accounting. No change
is made to bidirectional HDA*, shared queue, or other algorithms.

## Measurements

All four variants collect the same worker-local (non-atomic) counters:

- `credit_registered`, `credit_retired`: units; excludes the initial implicit
  registration, includes the final retirement.
- `credit_register_ops`, `credit_retire_ops`: actual RMW calls to `outstanding`.
- `credit_atomic_ops`: their sum. Excludes reads and other atomic variables,
  e.g. incumbent updates; it is **not** all atomic instructions in HDA*.
- `atomic_ops_per_expanded`: normalizes by search work, blank for zero expansions.
- `atomic_ops_per_credit`: divides RMW calls by registered + retired credit units
  within the same run (baseline = 1). Registration and retirement ratios are
  also reported separately; zero denominators produce blank values.
- Optional `credit_atomic_ns`: exclusive instrumented worker elapsed time for
  those RMW scopes, not wall-clock time; profiling changes the schedule.

The new counters, post-join check and compiled specializations mean the default
baseline is semantically equivalent, not bit-for-bit the old executable. Compare
all policies in the same new binary, rather than comparing to old timing CSVs.

```bash
./run_bwca.sh --dataset grid --sizes 64 --seeds 7 --max-grid-queries 2 \
  --threads 1 2 4 8 --hash-policies azobrist mixed --repeats 1 \
  --include-profile --out results/bwca_smoke

./run_bwca.sh --dataset grid --sizes 512 1024 --seeds 7 42 \
  --max-grid-queries 3 --density 0.1 --threads 1 2 4 8 \
  --hash-policies azobrist mixed --repeats 5 --out results/bwca_grid

./run_bwca.sh --dataset osm --threads 1 2 4 8 --hash-policies azobrist mixed \
  --max-queries 10 --repeats 5 --out results/bwca_osm
```

Use `--credit-policies baseline batch-all` for a smaller comparison; `baseline`
is required. Use `--include-profile` for separate instrumented diagnostics, not
for final speedup claims. All modes and policies run in randomized order within
the same dataset/query/thread/hash/repeat block. Every run verifies against
Dijkstra outside measured search time. The runner rejects duplicate parameter
values and refuses to overwrite nonempty output directories. It writes a JSONL
checkpoint for inspection, but does not yet resume automatically.

Outputs: `runs.csv`, `per_query_summary.csv`, `summary.csv`, `BWCA_REPORT.md`,
`speedup_vs_baseline.svg`, `atomic_reduction.svg`, `atomic_ops_per_credit.svg`,
`manifest.json`, `checkpoint.jsonl`.
`speedup_vs_baseline` is the median time for the per-item policy divided by the
median time for the candidate **on the same query, same thread count and hash**.
The summary takes the median of these paired query ratios. `scaling_speedup`
uses the same policy's one-thread runtime (when present). These are different
metrics. `atomic_reduction` and `expansion_ratio` compare per-query medians to
baseline, so a reduction can be negative when the optimized search explores more
nodes. Report expansion ratios and ops per expansion alongside total RMWs.

## Tests and limitations

`ctest --test-dir build --output-on-failure` includes `credit_accounting`, with
644 new verified searches: high-fanout directed graphs, mid-expansion flush,
unreachable and zero-length queries, pruning enabled/disabled, 1/2/4/8 workers,
several batch sizes and ownership policies, and exact RMW reduction checks on
controlled workloads. Profiling counts are checked against explicit counters.
Tests do not constitute a formal proof or ThreadSanitizer run. Benchmark on a
fixed CPU configuration, with adequate repetitions and stable load. Do not infer
hardware cache coherence traffic directly from instrumented time or operation
counts; measure hardware events separately if available.
