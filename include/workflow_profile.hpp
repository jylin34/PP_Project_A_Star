#pragma once
#include <array>
#include <chrono>
#include <cstdint>
#include <utility>

namespace astar {
// Exclusive elapsed worker time: nested scopes pause their parent. Only the
// profiled template instantiation reads the clock or updates counters.
enum class Block : unsigned { other, init, inbox, heap, state, expand, heuristic,
    hash, local, remote, send, lock_wait, credit, idle, wake, count };
inline constexpr std::array<const char*, static_cast<unsigned>(Block::count)> block_names{
    "other", "worker_init", "inbox", "heap", "state_table", "expansion", "heuristic",
    "hash_owner", "local_successor", "remote_buffer", "send_batch", "mutex_wait",
    "credit_atomic", "idle_wait", "termination_wake"};
struct alignas(64) WorkerProfile {
    using Clock = std::chrono::steady_clock;
    std::array<uint64_t, block_names.size()> ns{}, calls{};
    uint64_t elapsed_ns = 0;
    Block active = Block::other;
    Clock::time_point last{}, start{};
    void begin() { start = last = Clock::now(); active = Block::other; }
    void charge(Clock::time_point now) {
        ns[static_cast<unsigned>(active)] += std::chrono::duration_cast<std::chrono::nanoseconds>(now-last).count();
        last = now;
    }
    void enter(Block b) { charge(Clock::now()); active = b; ++calls[static_cast<unsigned>(b)]; }
    void leave(Block b) { charge(Clock::now()); active = b; }
    void end() { auto now = Clock::now(); charge(now); elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(now-start).count(); }
};
template<bool Enabled> struct Phase {
    WorkerProfile& p;
    Block previous{};
    Phase(WorkerProfile& profile, Block b) : p(profile) {
        if constexpr (Enabled) { previous = p.active; p.enter(b); }
    }
    ~Phase() { if constexpr (Enabled) p.leave(previous); }
};
template<bool Enabled, class F> decltype(auto) measured(WorkerProfile& p, Block b, F&& f) {
    Phase<Enabled> scope(p,b);
    return std::forward<F>(f)();
}
} // namespace astar
