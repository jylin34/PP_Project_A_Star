// By 其龍
// V2: Shared-Queue A*
// V3: HDA*
// 2 threads bidirectional
// V4: Bidirectional HDA*

#include "astar.hpp"

#include <pthread.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <deque>
#include <memory>
#include <queue>
#include <stdexcept>
#include <unordered_map>
#include <utility>

namespace astar {
    namespace {

        constexpr double EPS = 1e-9;
        using Clock = std::chrono::steady_clock;

        double ms(Clock::duration d) {
            return std::chrono::duration<double, std::milli>(d).count();
        }

        // ---- Pthreads wrappers ----

        struct Mutex {
            pthread_mutex_t v{};

            Mutex() { pthread_mutex_init(&v, nullptr); }
            ~Mutex() { pthread_mutex_destroy(&v); }
            Mutex(const Mutex&) = delete;
            Mutex& operator=(const Mutex&) = delete;

            void lock() { pthread_mutex_lock(&v); }
            void unlock() { pthread_mutex_unlock(&v); }
        };

        struct Lock {
            Mutex& m;
            explicit Lock(Mutex& m) : m(m) { m.lock(); }
            ~Lock() { m.unlock(); }
        };

        template<bool Profile> struct ProfileLock {
            Mutex& m;
            ProfileLock(Mutex& mutex, WorkerProfile& p) : m(mutex) {
                measured<Profile>(p, Block::lock_wait, [&] { m.lock(); });
            }
            ~ProfileLock() { m.unlock(); }
        };

        struct Condition {
            pthread_cond_t v{};

            Condition() { pthread_cond_init(&v, nullptr); }
            ~Condition() { pthread_cond_destroy(&v); }

            void wait(Mutex& m) { pthread_cond_wait(&v, &m.v); }
            void one() { pthread_cond_signal(&v); }
            void all() { pthread_cond_broadcast(&v); }
        };

        // ---- Search data structures ----

        struct Entry {
            double f, g;
            Vertex v;
        };

        struct Greater {
            bool operator()(const Entry& a, const Entry& b) const {
                if (a.f != b.f) {
                    return a.f > b.f;
                }
                if (a.g != b.g) {
                    return a.g < b.g;
                }
                return a.v > b.v;
            }
        };

        using Heap = std::priority_queue<Entry, std::vector<Entry>, Greater>;

        struct State {
            double g = INF;
            Vertex parent = NONE;
        };

        // ---- Hashing ----

        uint64_t mix64(uint64_t x) {
            x += 0x9e3779b97f4a7c15ULL;
            x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
            x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
            return x ^ (x >> 31);
        }

        uint64_t coord_key(int64_t x, uint64_t salt) {
            return mix64(uint64_t(x) ^ salt);
        }

        // 4 種 hash function 寫在這
        int owner(const Graph& graph, Vertex v, const Config& conf) {
            if (conf.hash == "mod") {
                return int(v % uint32_t(conf.threads));
            }
            if (conf.hash == "mixed") {
                // mix64(v) 先把 vertex 編號打亂
                // mixed 會讓點分配的很平均，但完全不管位置，鄰居幾乎都在別的 thread，所以 Communication Overhead 最高
                return int(mix64(v) % uint64_t(conf.threads));
            }

            auto p = graph.point[v];
            int64_t x = p.x, y = p.y;
            if (conf.hash == "abstract" || conf.hash == "azobrist") {
                // Floor division supports negative coordinates too.
                // abstract 先把座標切成大約 100 m 的格子，再把格子的 x, y 混成一個 hash，同一格的點歸一的 thread，通訊量最少
                // azobrist 先切成格字，在用 zobrist 的 XOR，通訊量一一樣少
                // 這兩個都是同一格的 都在同一個 thread 做
                auto floordiv = [](int64_t value, int64_t div) {
                    return value >= 0 ? value / div : -((-value + div - 1) / div);
                };
                x = floordiv(x, conf.tile);
                y = floordiv(y, conf.tile);
            }

            uint64_t h = 0;
            if (conf.hash == "abstract") {
                // abstract 會在比 azobrist 多打散一次
                h = mix64(coord_key(x, 0x51ULL) ^ coord_key(y, 0x92ULL));
            } 
            else {
                // Zobrist 用每個點自己的座標 (hash(x) XOR hash(y)) % P
                // 用到座標，但每個點各自打散，鄰居仍常被分開，通訊中等
                h = coord_key(x, 0x85d6ULL) ^ coord_key(y, 0x721aULL);
            }
            return int(h % uint64_t(conf.threads));
        }

        // ---- Helpers ----

        void update_min(std::atomic<double>& incumbent, double cost) {
            double observed = incumbent.load(std::memory_order_relaxed);
            while (cost < observed && !incumbent.compare_exchange_weak(observed, cost, std::memory_order_relaxed)) {
            }
        }

        void aggregate(SearchResult& out, const std::vector<SearchStats>& workers) {
            for (const auto& x : workers) {
                out.stats.expanded += x.expanded;
                out.stats.generated += x.generated;
                out.stats.improved += x.improved;
                out.stats.stale += x.stale;
                out.stats.pruned += x.pruned;
                out.stats.remote += x.remote;
                out.stats.remote_batches += x.remote_batches;
                out.stats.flush_capacity += x.flush_capacity;
                out.stats.flush_periodic += x.flush_periodic;
                out.stats.flush_sender_idle += x.flush_sender_idle;
                out.stats.flush_receiver_idle += x.flush_receiver_idle;
                out.stats.flush_priority += x.flush_priority;
                out.stats.residence_sum_ns += x.residence_sum_ns;
                out.stats.residence_max_ns = std::max(out.stats.residence_max_ns, x.residence_max_ns);
                out.stats.residence_messages += x.residence_messages;
                out.stats.inbox_received += x.inbox_received;
                out.stats.assigned += x.assigned;
                out.stats.wait_ms += x.wait_ms;
                out.stats.credit_register_ops += x.credit_register_ops;
                out.stats.credit_retire_ops += x.credit_retire_ops;
                out.stats.credit_registered += x.credit_registered;
                out.stats.credit_retired += x.credit_retired;
                out.stats.heuristic_calls += x.heuristic_calls;
                out.stats.heuristic_ms += x.heuristic_ms;
                out.stats.per_worker_expanded.push_back(x.expanded);
                out.stats.per_worker_generated.push_back(x.generated);
                out.stats.per_worker_assigned.push_back(x.assigned);
            }
        }

        void check_config(const Graph& g, Vertex s, Vertex t, const Config& config) {
            if (s >= g.size() || t >= g.size()) {
                throw std::runtime_error("start or goal outside graph");
            }
            if (config.threads < 1 || config.threads > 128) {
                throw std::runtime_error("threads must be in 1..128");
            }
            if (config.batch < 1 || config.batch > 100000) {
                throw std::runtime_error("batch must be in 1..100000");
            }
            if (config.tile < 1 || config.flush_interval < 1) {
                throw std::runtime_error("tile and flush_interval must be positive");
            }
            if (config.hash != "mixed" && config.hash != "mod" && config.hash != "zobrist" &&
                config.hash != "abstract" && config.hash != "azobrist") {
                throw std::runtime_error("unknown hash policy");
            }
        }

        // Rebuild s -> meeting (forward parents) + meeting -> t (backward parents).
        // Parent chains may have improved after U was recorded, so the reported
        // cost is recomputed from the real edges of the returned path.
        void build_bidirectional_path(const Graph& graph, Vertex s, Vertex t, Vertex meeting,
                                      const std::vector<Vertex>& forward_parent,
                                      const std::vector<Vertex>& backward_parent, SearchResult& result) {
            if (meeting == NONE) {
                return;
            }
            std::vector<Vertex> path;
            Vertex v = meeting;
            for (size_t i = 0; i <= graph.size() && v != NONE; ++i) {
                path.push_back(v);
                if (v == s) {
                    break;
                }
                v = forward_parent[v];
            }
            std::reverse(path.begin(), path.end());

            v = meeting;
            for (size_t i = 0; i <= graph.size() && v != t; ++i) {
                v = backward_parent[v];
                if (v == NONE) {
                    break;
                }
                path.push_back(v);
            }

            if (path.empty() || path.front() != s || path.back() != t) {
                return;
            }
            double cost = 0;
            for (size_t i = 1; i < path.size(); ++i) {
                double w = INF;
                for (const auto& edge : graph.adj[path[i - 1]]) {
                    if (edge.to == path[i]) {
                        w = std::min(w, edge.cost);
                    }
                }
                cost += w;
            }
            result.found = true;
            result.cost = cost;
            result.path = std::move(path);
        }

    }  // namespace

    // ============================================================================
    // V2: Shared-Queue A*
    // ============================================================================

    SearchResult shared_queue(const Graph& graph, Vertex s, Vertex t, const Config& config) {
        check_config(graph, s, t, config);
        const auto begin = Clock::now();
        begin_heuristic_profile();
        SearchResult result;

        if (s == t) {
            result.found = true;
            result.cost = 0;
            result.path = {s};
            result.stats.per_worker_expanded.assign(config.threads, 0);
            result.time_ms = ms(Clock::now() - begin);
            return result;
        }

        struct Context {
            const Graph& graph;
            Vertex goal;
            bool prune;

            Mutex scheduler;
            Condition cv;
            Heap open;
            uint64_t pending = 1;  // queued + currently executing entries

            std::vector<State> state;
            std::vector<std::unique_ptr<Mutex>> stripe;
            std::atomic<double> incumbent{INF};
            std::vector<SearchStats> counters;

            explicit Context(const Graph& g, Vertex t, const Config& c)
                : graph(g), goal(t), prune(c.prune), state(g.size()), counters(c.threads) {
                stripe.reserve(4096);
                for (int i = 0; i < 4096; ++i) {
                    stripe.emplace_back(std::make_unique<Mutex>());
                }
            }

            void add(Entry e) {
                Lock l(scheduler);
                open.push(e);
                ++pending;
                cv.one();
            }

            void finish() {
                Lock l(scheduler);
                if (--pending == 0) {
                    cv.all();
                }
            }
        } ctx(graph, t, config);

        ctx.state[s].g = 0;
        ctx.open.push({graph.heuristic(s, t), 0, s});

        struct Worker {
            Context* c;
            int id;

            static void* run(void* ptr) {
                auto& self = *static_cast<Worker*>(ptr);
                auto& c = *self.c;
                auto& stats = c.counters[self.id];
                begin_heuristic_profile();

                while (true) {
                    // Pop one entry from the shared queue.
                    Entry e{};
                    {
                        Lock l(c.scheduler);
                        while (c.open.empty() && c.pending > 0) {
                            auto before = Clock::now();
                            c.cv.wait(c.scheduler);
                            stats.wait_ms += ms(Clock::now() - before);
                        }
                        if (c.pending == 0) {
                            break;
                        }
                        e = c.open.top();
                        c.open.pop();
                        ++stats.assigned;
                    }

                    double best;
                    {
                        Lock l(*c.stripe[e.v % 4096]);
                        best = c.state[e.v].g;
                    }
                    if (e.g > best + EPS) {
                        ++stats.stale;
                        c.finish();
                        continue;
                    }
                    if (c.prune && e.f >= c.incumbent.load(std::memory_order_relaxed) - EPS) {
                        ++stats.pruned;
                        c.finish();
                        continue;
                    }
                    if (e.v == c.goal) {
                        update_min(c.incumbent, e.g);
                        c.finish();
                        continue;
                    }

                    // Expand.
                    ++stats.expanded;
                    for (const auto& edge : c.graph.adj[e.v]) {
                        ++stats.generated;
                        double ng = e.g + edge.cost;
                        double nf = ng + c.graph.heuristic(edge.to, c.goal);
                        if (c.prune && nf >= c.incumbent.load(std::memory_order_relaxed) - EPS) {
                            ++stats.pruned;
                            continue;
                        }

                        bool improved = false;
                        {
                            Lock l(*c.stripe[edge.to % 4096]);
                            State& rec = c.state[edge.to];
                            if (ng + EPS < rec.g) {
                                rec = {ng, e.v};
                                improved = true;
                            }
                        }
                        if (improved) {
                            ++stats.improved;
                            if (edge.to == c.goal) {
                                update_min(c.incumbent, ng);
                            }
                            c.add({nf, ng, edge.to});
                        }
                    }
                    c.finish();  // all generated work registered before current work completes
                }
                end_heuristic_profile(stats);
                return nullptr;
            }
        };

        std::vector<Worker> workers;
        workers.reserve(config.threads);
        for (int i = 0; i < config.threads; ++i) {
            workers.push_back({&ctx, i});
        }

        std::vector<pthread_t> threads(config.threads);
        for (int i = 0; i < config.threads; ++i) {
            if (int err = pthread_create(&threads[i], nullptr, Worker::run, &workers[i])) {
                throw std::runtime_error("pthread_create failed: " + std::to_string(err));
            }
        }
        for (auto& thread : threads) {
            pthread_join(thread, nullptr);
        }

        // Reconstruct path.
        auto& destination = ctx.state[t];
        if (std::isfinite(destination.g)) {
            result.found = true;
            result.cost = destination.g;
            Vertex v = t;
            for (size_t j = 0; j <= graph.size(); ++j) {
                result.path.push_back(v);
                if (v == s) {
                    break;
                }
                v = ctx.state[v].parent;
                if (v == NONE) {
                    break;
                }
            }
            if (result.path.back() != s) {
                result.path.clear();
            } 
            else {
                std::reverse(result.path.begin(), result.path.end());
            }
        }

        aggregate(result, ctx.counters);
        end_heuristic_profile(result.stats);
        result.time_ms = ms(Clock::now() - begin);
        return result;
    }

    // ============================================================================
    // V3: Hash-Distributed A* (HDA*)
    // ============================================================================

    template<bool Profile, bool BatchRegister, bool BatchRetire>
    SearchResult hda_impl(const Graph& graph, Vertex s, Vertex t, const Config& config) {
        check_config(graph, s, t, config);
        const auto begin = Clock::now();
        begin_heuristic_profile();
        SearchResult result;

        if (s == t) {
            result.found = true;
            result.cost = 0;
            result.path = {s};
            result.stats.per_worker_expanded.assign(config.threads, 0);
            result.time_ms = ms(Clock::now() - begin);
            if constexpr (Profile) {
                result.workflow_workers.resize(config.threads);
                result.workflow_setup_ms = result.time_ms;
            }
            return result;
        }

        struct Message {
            Vertex v, parent;
            double g;
        };

        enum class FlushReason { capacity, periodic, sender_idle, receiver_idle, priority };
        // Advisory only: INF denotes idle/not started; finite is last selected f.
        struct alignas(64) FrontierHint { std::atomic<double> f{INF}; };
        struct Owner {
            FrontierHint hint;
            Mutex inbox_lock;
            Condition inbox_cv;
            std::deque<Message> inbox;
            Heap open;                                // accessible only by this worker
            std::unordered_map<Vertex, State> table;  // accessible only by this worker
        };

        struct Context {
            const Graph& graph;
            Vertex start, goal;
            Config config;
            std::vector<std::unique_ptr<Owner>> workers;
            std::vector<SearchStats> counters;
            std::vector<WorkerProfile> profiles;
            std::atomic<uint64_t> outstanding{1};
            std::atomic<bool> done{false};
            std::atomic<double> incumbent{INF};

            Context(const Graph& g, Vertex s, Vertex t, const Config& c)
                : graph(g), start(s), goal(t), config(c), counters(c.threads) {
                if constexpr (Profile) profiles.resize(c.threads);
                for (int i = 0; i < c.threads; ++i) {
                    workers.emplace_back(std::make_unique<Owner>());
                }
            }

            int who(Vertex v) const { return owner(graph, v, config); }

            // IMPORTANT: count credits before publishing under the destination inbox lock.
            void send_batch(int target, const std::vector<Message>& batch, WorkerProfile& p) {
                if (batch.empty()) {
                    return;
                }
                Phase<Profile> phase(p, Block::send);
                // Message credits were already reserved when entering sender-side outbox.
                Owner& dest = *workers[target];
                {
                    ProfileLock<Profile> guard(dest.inbox_lock, p);
                    for (const auto& msg : batch) {
                        dest.inbox.push_back(msg);
                    }
                    dest.inbox_cv.one();
                }
            }

            void register_work(WorkerProfile& p, SearchStats& stats, uint64_t n) {
                if (!n) return;
                measured<Profile>(p, Block::credit, [&] { outstanding.fetch_add(n, std::memory_order_acq_rel); });
                ++stats.credit_register_ops;
                stats.credit_registered += n;
            }

            void finish(WorkerProfile& p, SearchStats& stats, uint64_t n = 1) {
                if (!n) return;
                ++stats.credit_retire_ops;
                stats.credit_retired += n;
                uint64_t old = measured<Profile>(p, Block::credit, [&] { return outstanding.fetch_sub(n, std::memory_order_acq_rel); });
                if (old < n) {
                    std::abort();
                }
                if (old == n) {
                    Phase<Profile> phase(p, Block::wake);
                    done.store(true, std::memory_order_release);
                    // Locking each inbox when waking prevents a lost wakeup between
                    // checking `done` and entering pthread_cond_wait.
                    for (auto& w : workers) {
                        ProfileLock<Profile> guard(w->inbox_lock, p);
                        w->inbox_cv.all();
                    }
                }
            }
        } ctx(graph, s, t, config);

        int first = ctx.who(s);
        ctx.workers[first]->table.emplace(s, State{0, NONE});
        ctx.workers[first]->open.push({graph.heuristic(s, t), 0, s});
        ctx.counters[first].assigned = 1;

        struct Worker {
            Context* c;
            int id;

            static void* run(void* ptr) {
                auto& self = *static_cast<Worker*>(ptr);
                auto& c = *self.c;
                Owner& own = *c.workers[self.id];
                SearchStats& stats = c.counters[self.id];
                WorkerProfile unused;
                WorkerProfile& p = Profile ? c.profiles[self.id] : unused;
                if constexpr (Profile) p.begin();
                begin_heuristic_profile();

                if constexpr (Profile) p.enter(Block::init);
                std::vector<std::vector<Message>> outbox(c.config.threads);
                std::vector<int> touched;
                touched.reserve(c.config.threads);
                std::vector<uint8_t> ever_touched(c.config.threads, 0);
                int expanded_since_flush = 0;
                const bool adaptive = c.config.message_policy != MessagePolicy::fixed;
                const bool priority = c.config.message_policy == MessagePolicy::priority_aware;
                struct Residence { double sum=0, first=0; };
                std::vector<Residence> residence;
                Clock::time_point residence_origin{};
                if constexpr (Profile) {
                    residence.resize(c.config.threads);
                    residence_origin = Clock::now();
                }
                auto now_ns = [&]() {
                    return std::chrono::duration<double, std::nano>(Clock::now()-residence_origin).count();
                };

                if constexpr (Profile) p.leave(Block::other);
                // Unregistered children stay owner-private while the active parent
                // retains its credit. Publish only after registering all pending work.
                uint64_t pending_registration = 0;
                auto register_child = [&]() {
                    if constexpr (BatchRegister) ++pending_registration;
                    else c.register_work(p, stats, 1);
                };
                auto register_pending = [&]() {
                    if constexpr (BatchRegister) {
                        c.register_work(p, stats, pending_registration);
                        pending_registration = 0;
                    }
                };
                auto flush = [&](int dst, FlushReason reason) {
                    if (outbox[dst].empty()) {
                        return;
                    }
                    register_pending();
                    ++ stats.remote_batches;
                    switch (reason) {
                        case FlushReason::capacity: ++stats.flush_capacity; break;
                        case FlushReason::periodic: ++stats.flush_periodic; break;
                        case FlushReason::sender_idle: ++stats.flush_sender_idle; break;
                        case FlushReason::receiver_idle: ++stats.flush_receiver_idle; break;
                        case FlushReason::priority: ++stats.flush_priority; break;
                    }
                    if constexpr (Profile) {
                        const auto n = outbox[dst].size();
                        const double now = now_ns();
                        // Enqueue to publication attempt; excludes destination lock wait.
                        stats.residence_sum_ns += std::max(0.0, now*n-residence[dst].sum);
                        stats.residence_max_ns = std::max(stats.residence_max_ns, now-residence[dst].first);
                        stats.residence_messages += n;
                        residence[dst] = {};
                    }
                    c.send_batch(dst, outbox[dst], p);
                    outbox[dst].clear();
                };
                auto flush_all = [&](FlushReason reason) {
                    for (int dst : touched) {
                        flush(dst, reason);
                    }
                    expanded_since_flush = 0;
                };

                while (true) {
                    // ---- 1. Drain a bounded batch from the inbox ----
                    std::vector<Message> received;
                    {
                        Phase<Profile> phase(p, Block::inbox);
                        ProfileLock<Profile> lock(own.inbox_lock, p);
                        int n = std::min(int(own.inbox.size()), c.config.batch);
                        received.reserve(n);
                        for (int i = 0; i < n; ++i) {
                            received.push_back(own.inbox.front());
                            own.inbox.pop_front();
                        }
                    }

                    uint64_t rejected = 0;
                    for (const auto& msg : received) {
                        Phase<Profile> phase(p, Block::inbox);
                        ++ stats.inbox_received;
                        ++ stats.assigned;
                        auto it = measured<Profile>(p, Block::state, [&] { return own.table.find(msg.v); });
                        if (it == own.table.end() || msg.g + EPS < it->second.g) {
                            measured<Profile>(p, Block::state, [&] { own.table[msg.v] = {msg.g, msg.parent}; });
                            ++ stats.improved;
                            if (msg.v == c.goal) {
                                update_min(c.incumbent, msg.g);
                            }
                            double f = msg.g + measured<Profile>(p, Block::heuristic, [&] { return c.graph.heuristic(msg.v, c.goal); });
                            if (!c.config.prune || f < c.incumbent.load(std::memory_order_relaxed) - EPS) {
                                // Inbox credit transfers to local heap entry: no count change.
                                measured<Profile>(p, Block::heap, [&] { own.open.push({f, msg.g, msg.v}); });
                                continue;
                            }
                            ++ stats.pruned;
                        } 
                        else {
                            ++ stats.stale;
                        }
                        // Discarded inbox credit must be completed exactly once.
                        if constexpr (BatchRetire) ++rejected;
                        else c.finish(p, stats);
                    }
                    // Each discarded message retains its credit until this point;
                    // accepted messages transfer their existing credit to the heap.
                    if constexpr (BatchRetire) c.finish(p, stats, rejected);

                    // ---- 2. Expand one node from the local heap ----
                    if (!own.open.empty()) {
                        Phase<Profile> phase(p, Block::expand);
                        Entry e = measured<Profile>(p, Block::heap, [&] { Entry entry = own.open.top(); own.open.pop(); return entry; });

                        if (adaptive) own.hint.f.store(e.f, std::memory_order_relaxed);
                        auto it = measured<Profile>(p, Block::state, [&] { return own.table.find(e.v); });
                        if (it == own.table.end() || e.g > it->second.g + EPS) {
                            ++stats.stale;
                            c.finish(p, stats);
                            continue;
                        }
                        if (c.config.prune && e.f >= c.incumbent.load(std::memory_order_relaxed) - EPS) {
                            ++stats.pruned;
                            c.finish(p, stats);
                            continue;
                        }
                        if (e.v == c.goal) {
                            update_min(c.incumbent, e.g);
                            c.finish(p, stats);
                            continue;
                        }

                        ++stats.expanded;
                        for (const auto& edge : c.graph.adj[e.v]) {
                            ++stats.generated;
                            double ng = e.g + edge.cost;
                            double nf = ng + measured<Profile>(p, Block::heuristic, [&] { return c.graph.heuristic(edge.to, c.goal); });
                            if (c.config.prune && nf >= c.incumbent.load(std::memory_order_relaxed) - EPS) {
                                ++stats.pruned;
                                continue;
                            }

                            int dst = measured<Profile>(p, Block::hash, [&] { return c.who(edge.to); });
                            if (dst == self.id) {
                                Phase<Profile> local(p, Block::local);
                                // Local successor.
                                ++stats.assigned;
                                auto jt = measured<Profile>(p, Block::state, [&] { return own.table.find(edge.to); });
                                if (jt == own.table.end() || ng + EPS < jt->second.g) {
                                    measured<Profile>(p, Block::state, [&] { own.table[edge.to] = {ng, e.v}; });
                                    ++stats.improved;
                                    if (edge.to == c.goal) {
                                        update_min(c.incumbent, ng);
                                    }
                                    // Local heap is owner-private; batched registration precedes parent retirement.
                                    register_child();
                                    measured<Profile>(p, Block::heap, [&] { own.open.push({nf, ng, edge.to}); });
                                }
                            } else {
                                Phase<Profile> remote(p, Block::remote);
                                // Remote successor.
                                ++stats.remote;
                                auto& buffer = outbox[dst];
                                if (!ever_touched[dst]) {
                                    ever_touched[dst] = 1;
                                    touched.push_back(dst);
                                }
                                // Reserve a credit now (baseline) or before publication/parent retirement.
                                register_child();
                                if constexpr (Profile) {
                                    double now = now_ns();
                                    if (buffer.empty()) residence[dst].first = now;
                                    residence[dst].sum += now;
                                }
                                buffer.push_back({edge.to, e.v, ng});
                                if (int(buffer.size()) >= c.config.batch) {
                                    flush(dst, FlushReason::capacity);
                                } else if (adaptive) {
                                    const double hint = c.workers[dst]->hint.f.load(std::memory_order_relaxed);
                                    if (hint == INF) flush(dst, FlushReason::receiver_idle);
                                    else if (priority && nf + EPS < hint) flush(dst, FlushReason::priority);
                                }
                            }
                        }

                        register_pending();
                        // Periodically flush persistent sender-side buffers so receivers
                        // are not starved; all buffered messages already own credits.
                        if (++expanded_since_flush >= c.config.flush_interval) {
                            flush_all(FlushReason::periodic);
                        }
                        c.finish(p, stats);
                        continue;
                    }

                    // ---- 3. Idle: flush and wait on own inbox ----
                    // Flush any remaining sender-side buffers before becoming idle.
                    // All buffered work was already counted, so done cannot race this.
                    if (adaptive) own.hint.f.store(INF, std::memory_order_relaxed);
                    flush_all(FlushReason::sender_idle);

                    // A completely idle owner waits only on its OWN inbox mutex/CV.
                    // No global scheduler mutex is acquired on the hot path.
                    {
                        ProfileLock<Profile> lock(own.inbox_lock, p);
                        while (own.inbox.empty() && !c.done.load(std::memory_order_acquire)) {
                            auto before = Clock::now();
                            measured<Profile>(p, Block::idle, [&] { own.inbox_cv.wait(own.inbox_lock); });
                            stats.wait_ms += ms(Clock::now() - before);
                        }
                        if (c.done.load(std::memory_order_acquire) && own.inbox.empty()) {
                            break;
                        }
                    }
                }
                end_heuristic_profile(stats);
                if constexpr (Profile) p.end();
                return nullptr;
            }
        };

        std::vector<Worker> worker;
        worker.reserve(config.threads);
        for (int i = 0; i < config.threads; ++i) {
            worker.push_back({&ctx, i});
        }

        std::vector<pthread_t> threads(config.threads);
        Clock::time_point parallel_begin{}, parallel_end{};
        if constexpr (Profile) parallel_begin = Clock::now();
        for (int i = 0; i < config.threads; ++i) {
            if (int err = pthread_create(&threads[i], nullptr, Worker::run, &worker[i])) {
                throw std::runtime_error("pthread_create failed: " + std::to_string(err));
            }
        }
        for (auto& thread : threads) {
            pthread_join(thread, nullptr);
        }

        if constexpr (Profile) parallel_end = Clock::now();

        // Reconstruct path by following parents across owner tables.
        auto it = ctx.workers[ctx.who(t)]->table.find(t);
        if (it != ctx.workers[ctx.who(t)]->table.end()) {
            result.found = true;
            result.cost = it->second.g;
            Vertex v = t;
            for (size_t i = 0; i <= graph.size(); ++i) {
                result.path.push_back(v);
                if (v == s) {
                    break;
                }
                auto& tab = ctx.workers[ctx.who(v)]->table;
                auto jt = tab.find(v);
                if (jt == tab.end() || jt->second.parent == NONE) {
                    break;
                }
                v = jt->second.parent;
            }
            if (result.path.back() != s) {
                result.path.clear();
            } 
            else {
                std::reverse(result.path.begin(), result.path.end());
            }
        }

        aggregate(result, ctx.counters);
        // The root starts with one implicit credit; no atomic registration for it.
        if (ctx.outstanding.load(std::memory_order_acquire) != 0 ||
            result.stats.credit_registered + 1 != result.stats.credit_retired ||
            result.stats.remote != result.stats.inbox_received) {
            throw std::runtime_error("HDA work credit conservation failure");
        }
        if (result.stats.remote_batches != result.stats.flush_capacity + result.stats.flush_periodic +
            result.stats.flush_sender_idle + result.stats.flush_receiver_idle + result.stats.flush_priority ||
            (Profile && result.stats.residence_messages != result.stats.remote)) {
            throw std::runtime_error("HDA message diagnostics conservation failure");
        }
        end_heuristic_profile(result.stats);
        if constexpr (Profile) {
            result.workflow_workers = std::move(ctx.profiles);
            result.workflow_setup_ms = ms(parallel_begin - begin);
            result.workflow_parallel_ms = ms(parallel_end - parallel_begin);
            result.workflow_finalize_ms = ms(Clock::now() - parallel_end);
            result.time_ms = result.workflow_setup_ms + result.workflow_parallel_ms + result.workflow_finalize_ms;
        } else result.time_ms = ms(Clock::now() - begin);
        return result;
    }

    template<bool Profile>
    SearchResult dispatch_credit(const Graph& graph, Vertex s, Vertex t, const Config& config) {
        switch (config.credit_policy) {
            case CreditPolicy::baseline: return hda_impl<Profile, false, false>(graph,s,t,config);
            case CreditPolicy::batch_register: return hda_impl<Profile, true, false>(graph,s,t,config);
            case CreditPolicy::batch_retire: return hda_impl<Profile, false, true>(graph,s,t,config);
            case CreditPolicy::batch_all: return hda_impl<Profile, true, true>(graph,s,t,config);
        }
        throw std::runtime_error("invalid credit policy");
    }

    SearchResult hda(const Graph& graph, Vertex s, Vertex t, const Config& config) {
        return config.profile_workflow ? dispatch_credit<true>(graph,s,t,config) : dispatch_credit<false>(graph,s,t,config);
    }

    // ============================================================================
    // V1-P: Parallel Bidirectional A* (2 threads: forward + backward)
    // ============================================================================
    //
    // Each direction runs its own A* in its own thread, and exclusively owns its
    // queue and parent table. The threads only share:
    //   - g values (atomic): written by the owner, read by the other side in meet()
    //   - U / meeting (mutex): best complete path found so far
    //   - bound (atomic copy of U) and stop flag: lock-free reads in the hot loop
    //
    // Stopping rule is the same as the sequential V1: a direction stops everything
    // once its own min f >= U (its frontier can no longer improve U), or when its
    // queue is exhausted.

    SearchResult bidirectional_parallel(const Graph& graph, Vertex s, Vertex t) {
        if (s >= graph.size() || t >= graph.size()) {
            throw std::runtime_error("start or goal outside graph");
        }
        const auto begin = Clock::now();
        begin_heuristic_profile();
        SearchResult result;

        if (s == t) {
            result.found = true;
            result.cost = 0;
            result.path = {s};
            result.stats.per_worker_expanded.assign(2, 0);
            result.time_ms = ms(Clock::now() - begin);
            return result;
        }

        struct Side {
            // g[v] uses seq_cst store/load so that when both sides reach v at the
            // same time, at least one of them sees the other's g (no missed meeting).
            std::vector<std::atomic<double>> g;
            std::vector<Vertex> parent;  // owner only; read by main thread after join
            Heap open;                   // owner only
            SearchStats stats;           // owner only

            explicit Side(size_t n) : g(n), parent(n, NONE) {
                for (auto& x : g) {
                    x.store(INF, std::memory_order_relaxed);
                }
            }
        };

        struct Shared {
            const Graph& graph;
            Side forward, backward;

            Mutex best_lock;
            double U = INF;          // guarded by best_lock
            Vertex meeting = NONE;   // guarded by best_lock
            std::atomic<double> bound{INF};  // latest U, for lock-free reads
            std::atomic<bool> stop{false};

            Shared(const Graph& g) : graph(g), forward(g.size()), backward(g.size()) {}

            // `mine` has just been stored into own.g[v]; check if the other side reached v.
            void meet(Vertex v, double mine, const Side& other) {
                double theirs = other.g[v].load();
                if (!std::isfinite(theirs)) {
                    return;
                }
                double cand = mine + theirs;
                if (cand + EPS >= bound.load(std::memory_order_relaxed)) {
                    return;
                }
                Lock l(best_lock);
                if (cand + EPS < U) {
                    U = cand;
                    meeting = v;
                    bound.store(cand, std::memory_order_relaxed);
                }
            }
        } shared(graph);

        shared.forward.g[s].store(0);
        shared.backward.g[t].store(0);
        shared.forward.open.push({graph.heuristic(s, t), 0, s});
        shared.backward.open.push({graph.heuristic(t, s), 0, t});

        struct Worker {
            Shared* sh;
            bool is_forward;
            Vertex destination;

            static void* run(void* ptr) {
                auto& self = *static_cast<Worker*>(ptr);
                auto& sh = *self.sh;
                Side& own = self.is_forward ? sh.forward : sh.backward;
                const Side& other = self.is_forward ? sh.backward : sh.forward;
                const auto& adjacency = self.is_forward ? sh.graph.adj : sh.graph.reverse;
                const Vertex destination = self.destination;  // forward -> goal, backward -> start
                auto& stats = own.stats;
                begin_heuristic_profile();

                while (!sh.stop.load(std::memory_order_relaxed)) {
                    // Drop stale entries so top() is a valid lower bound.
                    while (!own.open.empty() &&
                           own.open.top().g > own.g[own.open.top().v].load(std::memory_order_relaxed) + EPS) {
                        own.open.pop();
                        ++stats.stale;
                    }

                    // This direction is exhausted, or cannot improve U anymore: stop both.
                    if (own.open.empty() ||
                        own.open.top().f >= sh.bound.load(std::memory_order_relaxed) - EPS) {
                        sh.stop.store(true, std::memory_order_relaxed);
                        break;
                    }

                    Entry e = own.open.top();
                    own.open.pop();
                    sh.meet(e.v, e.g, other);

                    ++stats.expanded;
                    for (const auto& edge : adjacency[e.v]) {
                        ++stats.generated;
                        double ng = e.g + edge.cost;
                        // Only this thread writes own.g, so a relaxed read is enough here.
                        if (ng + EPS < own.g[edge.to].load(std::memory_order_relaxed)) {
                            own.g[edge.to].store(ng);  // seq_cst, pairs with load in meet()
                            own.parent[edge.to] = e.v;
                            ++stats.improved;
                            own.open.push({ng + sh.graph.heuristic(edge.to, destination), ng, edge.to});
                            sh.meet(edge.to, ng, other);
                        }
                    }
                }
                end_heuristic_profile(stats);
                return nullptr;
            }
        };

        Worker workers[2] = {{&shared, true, t}, {&shared, false, s}};
        pthread_t threads[2];
        for (int i = 0; i < 2; ++i) {
            if (int err = pthread_create(&threads[i], nullptr, Worker::run, &workers[i])) {
                throw std::runtime_error("pthread_create failed: " + std::to_string(err));
            }
        }
        for (auto& thread : threads) {
            pthread_join(thread, nullptr);
        }

        build_bidirectional_path(graph, s, t, shared.meeting, shared.forward.parent, shared.backward.parent, result);

        aggregate(result, {shared.forward.stats, shared.backward.stats});
        result.stats.forward_expanded = shared.forward.stats.expanded;
        result.stats.backward_expanded = shared.backward.stats.expanded;
        end_heuristic_profile(result.stats);
        result.time_ms = ms(Clock::now() - begin);
        return result;
    }

    // ============================================================================
    // V4: Bidirectional HDA*
    // ============================================================================
    //
    // Threads are split into two groups: a forward group searching s -> t on
    // graph.adj and a backward group searching t -> s on graph.reverse. Inside a
    // group, vertices are distributed exactly like HDA* (owner = hash(v) mod group
    // size), with per-worker inboxes, sender-side batching and work credits.
    //
    // Shared between the groups:
    //   - g values (atomic): gF[v] / gB[v] are written only by v's owner in that
    //     direction, read by the other direction to detect meetings
    //   - U / meeting (mutex) and bound (atomic copy of U)
    //
    // Pruning: entries with f >= U are discarded. Termination: once EITHER group
    // has no outstanding work, every vertex that could still improve U in that
    // direction has been processed, so U is optimal and all workers stop.

    SearchResult bidirectional_hda(const Graph& graph, Vertex s, Vertex t, const Config& config) {
        check_config(graph, s, t, config);
        if (config.threads < 2) {
            throw std::runtime_error("bidir_hda needs at least 2 threads");
        }
        const auto begin = Clock::now();
        begin_heuristic_profile();
        SearchResult result;

        if (s == t) {
            result.found = true;
            result.cost = 0;
            result.path = {s};
            result.stats.per_worker_expanded.assign(config.threads, 0);
            result.time_ms = ms(Clock::now() - begin);
            return result;
        }

        struct Message {
            Vertex v, parent;
            double g;
        };

        struct Owner {
            Mutex inbox_lock;
            Condition inbox_cv;
            std::deque<Message> inbox;
            Heap open;  // accessible only by this worker
        };

        struct Direction {
            // g[v] uses seq_cst store/load (like bidir_parallel) so a meeting is never missed.
            std::vector<std::atomic<double>> g;
            std::vector<Vertex> parent;  // written only by v's owner; read after join
            Config config;               // threads = size of this group, used by owner()
            int base;                    // global worker id of this group's first worker
            Vertex destination;          // forward -> t, backward -> s
            std::atomic<uint64_t> outstanding{1};

            Direction(size_t n, const Config& c, int threads, int first, Vertex dest)
                : g(n), parent(n, NONE), config(c), base(first), destination(dest) {
                config.threads = threads;
                for (auto& x : g) {
                    x.store(INF, std::memory_order_relaxed);
                }
            }
        };

        const int forward_threads = (config.threads + 1) / 2;
        const int backward_threads = config.threads - forward_threads;

        struct Context {
            const Graph& graph;
            Config config;
            Direction forward, backward;
            std::vector<std::unique_ptr<Owner>> workers;
            std::vector<SearchStats> counters;
            std::atomic<bool> done{false};

            Mutex best_lock;
            double U = INF;                  // guarded by best_lock
            Vertex meeting = NONE;           // guarded by best_lock
            std::atomic<double> bound{INF};  // latest U, for lock-free reads

            Context(const Graph& g, Vertex s, Vertex t, const Config& c, int nf, int nb)
                : graph(g), config(c),
                  forward(g.size(), c, nf, 0, t), backward(g.size(), c, nb, nf, s),
                  counters(c.threads) {
                for (int i = 0; i < c.threads; ++i) {
                    workers.emplace_back(std::make_unique<Owner>());
                }
            }

            Direction& side(bool is_forward) { return is_forward ? forward : backward; }

            // `mine` has just been stored into own.g[v]; check if the other side reached v.
            void meet(Vertex v, double mine, const Direction& other) {
                double theirs = other.g[v].load();
                if (!std::isfinite(theirs)) {
                    return;
                }
                double cand = mine + theirs;
                if (cand + EPS >= bound.load(std::memory_order_relaxed)) {
                    return;
                }
                Lock l(best_lock);
                if (cand + EPS < U) {
                    U = cand;
                    meeting = v;
                    bound.store(cand, std::memory_order_relaxed);
                }
            }

            void send_batch(int target, const std::vector<Message>& batch) {
                if (batch.empty()) {
                    return;
                }
                Owner& dest = *workers[target];
                Lock guard(dest.inbox_lock);
                for (const auto& msg : batch) {
                    dest.inbox.push_back(msg);
                }
                dest.inbox_cv.one();
            }

            // One unit of work of direction `d` is complete. When a direction runs
            // out of work, the whole search is finished.
            void finish(Direction& d, uint64_t n = 1) {
                uint64_t old = d.outstanding.fetch_sub(n, std::memory_order_acq_rel);
                if (old < n) {
                    std::abort();
                }
                if (old == n) {
                    done.store(true, std::memory_order_release);
                    for (auto& w : workers) {
                        Lock guard(w->inbox_lock);
                        w->inbox_cv.all();
                    }
                }
            }
        } ctx(graph, s, t, config, forward_threads, backward_threads);

        // Seed both directions.
        ctx.forward.g[s].store(0);
        ctx.backward.g[t].store(0);
        {
            int fo = ctx.forward.base + owner(graph, s, ctx.forward.config);
            int bo = ctx.backward.base + owner(graph, t, ctx.backward.config);
            ctx.workers[fo]->open.push({graph.heuristic(s, t), 0, s});
            ctx.workers[bo]->open.push({graph.heuristic(t, s), 0, t});
            ctx.counters[fo].assigned += 1;
            ctx.counters[bo].assigned += 1;
        }

        struct Worker {
            Context* c;
            int id;           // global worker id
            bool is_forward;

            static void* run(void* ptr) {
                auto& self = *static_cast<Worker*>(ptr);
                auto& c = *self.c;
                Direction& d = c.side(self.is_forward);
                const Direction& other = c.side(!self.is_forward);
                const auto& adjacency = self.is_forward ? c.graph.adj : c.graph.reverse;
                const int group = d.config.threads;
                const int local_id = self.id - d.base;
                const bool prune = c.config.prune;
                Owner& own = *c.workers[self.id];
                SearchStats& stats = c.counters[self.id];
                begin_heuristic_profile();

                auto pruned = [&](double f) {
                    return prune && f >= c.bound.load(std::memory_order_relaxed) - EPS;
                };
                // Owner-only update of g/parent; returns true when the path improved.
                auto relax = [&](Vertex v, Vertex parent, double ng) {
                    if (!(ng + EPS < d.g[v].load(std::memory_order_relaxed))) {
                        return false;
                    }
                    d.g[v].store(ng);  // seq_cst, pairs with the load in meet()
                    d.parent[v] = parent;
                    ++stats.improved;
                    c.meet(v, ng, other);
                    return true;
                };

                std::vector<std::vector<Message>> outbox(group);
                std::vector<int> touched;
                std::vector<uint8_t> ever_touched(group, 0);
                int expanded_since_flush = 0;

                auto flush = [&](int dst) {
                    if (outbox[dst].empty()) {
                        return;
                    }
                    ++stats.remote_batches;
                    c.send_batch(d.base + dst, outbox[dst]);
                    outbox[dst].clear();
                };
                auto flush_all = [&]() {
                    for (int dst : touched) {
                        flush(dst);
                    }
                    expanded_since_flush = 0;
                };

                while (!c.done.load(std::memory_order_acquire)) {
                    // ---- 1. Drain a bounded batch from the inbox ----
                    std::vector<Message> received;
                    {
                        Lock lock(own.inbox_lock);
                        int n = std::min(int(own.inbox.size()), c.config.batch);
                        received.reserve(n);
                        for (int i = 0; i < n; ++i) {
                            received.push_back(own.inbox.front());
                            own.inbox.pop_front();
                        }
                    }
                    for (const auto& msg : received) {
                        ++stats.inbox_received;
                        ++stats.assigned;
                        if (relax(msg.v, msg.parent, msg.g)) {
                            double f = msg.g + c.graph.heuristic(msg.v, d.destination);
                            if (!pruned(f)) {
                                own.open.push({f, msg.g, msg.v});  // credit moves to the heap entry
                                continue;
                            }
                            ++stats.pruned;
                        } else {
                            ++stats.stale;
                        }
                        c.finish(d);
                    }

                    // ---- 2. Expand one node from the local heap ----
                    if (!own.open.empty()) {
                        Entry e = own.open.top();
                        own.open.pop();
                        if (e.g > d.g[e.v].load(std::memory_order_relaxed) + EPS) {
                            ++stats.stale;
                            c.finish(d);
                            continue;
                        }
                        if (pruned(e.f)) {
                            ++stats.pruned;
                            c.finish(d);
                            continue;
                        }

                        ++stats.expanded;
                        for (const auto& edge : adjacency[e.v]) {
                            ++stats.generated;
                            double ng = e.g + edge.cost;
                            double nf = ng + c.graph.heuristic(edge.to, d.destination);
                            if (pruned(nf)) {
                                ++stats.pruned;
                                continue;
                            }
                            int dst = owner(c.graph, edge.to, d.config);
                            if (dst == local_id) {
                                ++stats.assigned;
                                if (relax(edge.to, e.v, ng)) {
                                    d.outstanding.fetch_add(1, std::memory_order_acq_rel);
                                    own.open.push({nf, ng, edge.to});
                                }
                            } else {
                                ++stats.remote;
                                if (!ever_touched[dst]) {
                                    ever_touched[dst] = 1;
                                    touched.push_back(dst);
                                }
                                // Credit taken before buffering, so the group cannot look idle.
                                d.outstanding.fetch_add(1, std::memory_order_acq_rel);
                                outbox[dst].push_back({edge.to, e.v, ng});
                                if (int(outbox[dst].size()) >= c.config.batch) {
                                    flush(dst);
                                }
                            }
                        }
                        if (++expanded_since_flush >= c.config.flush_interval) {
                            flush_all();
                        }
                        c.finish(d);
                        continue;
                    }

                    // ---- 3. Idle: flush and wait on own inbox ----
                    flush_all();
                    {
                        Lock lock(own.inbox_lock);
                        while (own.inbox.empty() && !c.done.load(std::memory_order_acquire)) {
                            auto before = Clock::now();
                            own.inbox_cv.wait(own.inbox_lock);
                            stats.wait_ms += ms(Clock::now() - before);
                        }
                    }
                }
                end_heuristic_profile(stats);
                return nullptr;
            }
        };

        std::vector<Worker> worker;
        worker.reserve(config.threads);
        for (int i = 0; i < config.threads; ++i) {
            worker.push_back({&ctx, i, i < forward_threads});
        }
        std::vector<pthread_t> threads(config.threads);
        for (int i = 0; i < config.threads; ++i) {
            if (int err = pthread_create(&threads[i], nullptr, Worker::run, &worker[i])) {
                throw std::runtime_error("pthread_create failed: " + std::to_string(err));
            }
        }
        for (auto& thread : threads) {
            pthread_join(thread, nullptr);
        }

        build_bidirectional_path(graph, s, t, ctx.meeting, ctx.forward.parent, ctx.backward.parent, result);

        aggregate(result, ctx.counters);
        for (int i = 0; i < config.threads; ++i) {
            (i < forward_threads ? result.stats.forward_expanded : result.stats.backward_expanded) += ctx.counters[i].expanded;
        }
        end_heuristic_profile(result.stats);
        result.time_ms = ms(Clock::now() - begin);
        return result;
    }

}  // namespace astar
