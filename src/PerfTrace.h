#pragma once
#include <Windows.h>
#include <array>
#include <atomic>
#include <cstdint>

// Temporary cost trace for the performance audit. Each section accumulates
// time and calls; summary() logs and resets them at most every five seconds.
// Removed once the audit's measurements are done.
namespace rock_backpack::perf_trace
{
    enum class Section : unsigned
    {
        OnFrame, StorageRequests, RefreshWeight, Reconcile, Capture, CellScan, InventoryModel, SceneUpdate,
        RockFrame, StorageFrame, VisiblePull, Displays, Count
    };
    inline constexpr std::array<const char*, unsigned(Section::Count)> kNames{
        "onFrame", "storageRequests", "refreshWeight", "reconcile", "capture", "cellScan", "inventoryModel", "sceneUpdate",
        "rockFrame", "storageFrame", "visiblePull", "displays"};
    struct Slot { std::atomic<std::uint64_t> ticks{}, calls{}, max{}; };
    inline std::array<Slot, unsigned(Section::Count)> g_slots;
    inline std::atomic<std::uint64_t> g_nextSummary{};
    inline std::uint64_t now() noexcept { LARGE_INTEGER v; QueryPerformanceCounter(&v); return std::uint64_t(v.QuadPart); }
    inline std::uint64_t frequency() noexcept { LARGE_INTEGER v; QueryPerformanceFrequency(&v); return std::uint64_t(v.QuadPart); }
    struct Scope
    {
        Section section; std::uint64_t start{now()};
        explicit Scope(Section s) noexcept : section(s) {}
        ~Scope()
        {
            const auto elapsed = now() - start;
            auto& slot = g_slots[unsigned(section)];
            slot.ticks += elapsed; ++slot.calls;
            auto seen = slot.max.load();
            while (elapsed > seen && !slot.max.compare_exchange_weak(seen, elapsed)) {}
        }
    };
    inline void summary() noexcept
    {
        const auto current = now(), hz = frequency();
        auto next = g_nextSummary.load();
        if (current < next || !g_nextSummary.compare_exchange_strong(next, current + hz * 5)) return;
        if (!next) return;
        const double us = 1e6 / double(hz);
        for (unsigned i = 0; i < g_slots.size(); ++i) {
            auto& slot = g_slots[i];
            const auto calls = slot.calls.exchange(0), ticks = slot.ticks.exchange(0), max = slot.max.exchange(0);
            if (!calls) continue;
            logger::info("perf {:<16} calls={:>5} total={:>9.1f}us avg={:>8.2f}us max={:>8.1f}us", kNames[i], calls, ticks * us,
                ticks * us / double(calls), max * us);
        }
    }
}
#define BACKPACK_PERF_CONCAT2(a, b) a##b
#define BACKPACK_PERF_CONCAT(a, b) BACKPACK_PERF_CONCAT2(a, b)
#define BACKPACK_PERF(section) ::rock_backpack::perf_trace::Scope BACKPACK_PERF_CONCAT(perfScope, __LINE__)(::rock_backpack::perf_trace::Section::section)
