# Priority-aware adaptive message batching (PAMB)

Scope: single-direction HDA*. Candidate implementation, not a claim of literature novelty or guaranteed speedup. Default `--message-policy fixed` preserves the old flush decisions; existing algorithms and BWCA credit policies remain available. The fixed version now also includes flush counters and the Owner hint storage, so compare all versions in the new binary rather than treating old timings as directly interchangeable.

## Algorithm

Each Owner has a separately aligned atomic double hint. INF means no local node selected / idle or not yet started. Otherwise it is the last heap entry's f at pop, including entries later found stale. It is an approximate, potentially stale priority signal, NOT an exact receiver frontier minimum or proof of work availability. Relaxed atomics suffice because the hint never guards state, pruning, or termination. Workers never inspect other workers' private heaps. The new hint is read only on a remote enqueue under adaptive policies. No hint updates for fixed policy. Additional cache coherence and notification costs may offset benefits.

On enqueue into the destination outbox:
1. Register child using the selected credit policy (pending registration under BWCA).
2. If buffer size reaches `--batch`, flush with reason `capacity`.
3. Otherwise, for `idle-aware` or `priority-aware`, read destination hint. If INF, flush with reason `receiver_idle`.
4. Otherwise, for `priority-aware`, if the new message's f + EPS is strictly less than destination hint, flush with reason `priority`.
5. Otherwise buffer. Existing periodic flush after `--flush-interval` successful expansions and sender-idle flush remain in all versions. This is not a wall-clock bound: stale pops, a long expansion or preemption can increase elapsed delay. Priority is only checked on new enqueue; it does not re-sort an inbox or guarantee global best-first order. Equal f does not trigger priority flush.

Every flush calls register_pending before publication. Parent credit is retained until the expansion has registered all children. Inbox processing and retirement are unchanged. No credits are skipped when sending early. At completion, the original credit and message conservation checks and the new flush-reason sum check run. Empty flushes are not counted. No additional global atomic counter or mutex. There is one advisory atomic per owner, with additional loads/stores on adaptive runs.

## Diagnostics

`flush_capacity`, `flush_periodic`, `flush_sender_idle`, `flush_receiver_idle`, `flush_priority` count nonempty destination flushes, mutually exclusive by precedence. `residence_messages`, `residence_sum_ns`, `residence_max_ns` only measure under `--profile-workflow 1`. Time is sender enqueue to publication attempt, after registering pending credits but before locking the target inbox; not end-to-end receipt latency. No extra per-message clock reads when profiling is off. Full 15-block timing remains available; diagnostic clock overhead can perturb schedules. Measure actual speedup with profiling off.

## Evaluation

`run_pamb.sh` builds Release, runs CTest, and compares six variants. The 2x2 uses identical batch=32, flush=8; BWCA-idle isolates the priority rule; BWCA-tuned uses the frozen previous study winners by family/hash/thread count (other configurations fall back to 32/8). The tuned settings also change the receiver drain cap. For 2048 grid these are transferred from the 1024 study, not claimed optimal. New grid seeds avoid tuning on evaluation grids; query geometry remains unchanged. Hsinchu OSM reuses the same queries and is a confirmation, not held-out testing. Use the team's Taiwan data for independent road-network evaluation. Results from the same binary are randomized within each graph/query/thread/hash/repetition block, and Dijkstra validated. Resume not implemented; nonempty output directory refused. `checkpoint.jsonl` is flushed per run.

```sh
./run_pamb.sh --sizes 64 --seeds 7 --max-grid-queries 2 --threads 2 4 --repeats 1 --include-profile --out results/pamb_smoke
./run_pamb.sh --sizes 1024 2048 --seeds 100 123 2026 --threads 4 8 --repeats 5 --out results/pamb_grid
./run_pamb.sh --dataset osm --threads 4 8 --max-queries 10 --repeats 5 --out results/pamb_osm
./run_pamb.sh --sizes 1024 --seeds 100 123 --threads 4 8 --repeats 3 --include-profile --out results/pamb_profile
```

Compare `speedup_vs_bwca`, `speedup_vs_tuned`, and `speedup_vs_idle`, not just vs original. If PAMB does not outperform tuned fixed or idle-aware, report that result; keep BWCA as the confirmed contribution. Do not choose a winning policy after seeing evaluation queries and report that as a held-out speedup. Compare residence, expansions, transfers and absolute mutex/idle time. Low residence is not itself a speedup. All tests are finite and do not prove freedom from races; TSAN has not been run.
