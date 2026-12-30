// tests/native/hotbudget.h
//
// Purpose: the per-call budget helper of the hot-path detour pattern (HOOK-005 item 5): runs a replacement over a
//          synthetic input a fixed number of times and reports the mean cost of one call, so a module's test can fail
//          when the pass-through case costs more than the module's stated ceiling. An off-game test kit function:
//          hosted, native, never linked into a DLL. A module's budget test is written like the examples in
//          tests/native/test_hotpath.cpp: state the ceiling, measure, check.
// Authors: Matt Modene (@mattmodene)
//
// How it measures. The replacement is called through a volatile function pointer (the detour reaches it through a
// jump, so the call is never inlined), with a changing argument, and every result is folded into a sink that is
// returned (so no call is removed). The calls run in `batches` batches of `iterations` calls; the figure is the mean
// per call of the FASTEST batch, which discards a batch a scheduler interruption slowed. It is the replacement's own
// cost with the loop overhead included (a few nanoseconds), under the build's flags: the native tests are ASan and
// UBSan builds, so the ceiling a module states is for that build, and the pass-through case is what is measured.
// A test that compares replacements with one another measures them in one call, hot_measure_alternating: each takes one
// batch in turn, so a change of the host's load falls on all of them alike, and best is compared with best
// (hot_no_slower). Many short batches serve such a comparison better than a few long ones: a short batch is more likely
// to run uninterrupted on a busy host. Where another thread shares the core all through a measurement, shapes slow down
// by unlike amounts, so hot_measure_until_no_slower measures the whole set again, a fixed number of times at most.
// This is the module's own cost, the part that can be measured and fixed off-game; it says nothing about the game's
// own cost on a player's machine.

#ifndef CIVML_TESTS_NATIVE_HOTBUDGET_H
#define CIVML_TESTS_NATIVE_HOTBUDGET_H

#include <stdint.h>
#include <stdio.h>
#include <time.h>

#include "tests/native/testkit.h"

// The shape of a replacement as the budget helper calls it: a plain function of the object pointer and one argument
// (a plot index, say). A module's test wraps its real replacement in a function of this shape.
typedef uintptr_t (*HotFn)(void* self, uintptr_t arg);

struct HotBudgetResult {
    double mean_ns;       // fastest batch, per call
    uint64_t iterations;  // calls per batch
    unsigned batches;
    uintptr_t sink;       // the folded results (a test may check it is the expected one)
};

inline uint64_t hot_now_ns() {
    timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<uint64_t>(ts.tv_sec) * 1000000000ull + static_cast<uint64_t>(ts.tv_nsec);
}

// One replacement of a measurement: the function and the object pointer it is called with.
struct HotShape {
    HotFn fn;
    void* self;
};

// Measures `n` shapes into `out[0..n)`, one batch of each in turn; the shape that goes first moves on by one each round, so
// none always runs in the same place. `arg_mask` keeps the changing argument inside the synthetic input's range (a power
// of two minus one, say 0xFFFF for a 64K-plot table); the argument of call i is i & arg_mask.
inline void hot_measure_alternating(const HotShape* shapes, HotBudgetResult* out, unsigned n, uint64_t iterations,
                                    unsigned batches, uintptr_t arg_mask) {
    for (unsigned s = 0; s < n; ++s) {
        out[s].mean_ns = 1e18;
        out[s].iterations = iterations;
        out[s].batches = batches;
        out[s].sink = 0;
    }
    for (unsigned b = 0; b < batches; ++b) {
        for (unsigned k = 0; k < n; ++k) {
            const unsigned s = (b + k) % n;
            HotFn volatile call = shapes[s].fn;
            void* const self = shapes[s].self;
            uintptr_t sink = 0;
            const uint64_t t0 = hot_now_ns();
            for (uint64_t i = 0; i < iterations; ++i) {
                sink += call(self, static_cast<uintptr_t>(i) & arg_mask);
            }
            const uint64_t t1 = hot_now_ns();
            const double mean = static_cast<double>(t1 - t0) / static_cast<double>(iterations);
            if (mean < out[s].mean_ns) out[s].mean_ns = mean;
            out[s].sink += sink;
        }
    }
}

inline HotBudgetResult hot_measure(HotFn fn, void* self, uint64_t iterations, unsigned batches, uintptr_t arg_mask) {
    const HotShape shape = {fn, self};
    HotBudgetResult r;
    hot_measure_alternating(&shape, &r, 1, iterations, batches, arg_mask);
    return r;
}

// True when `candidate` costs no more than `base`, with the measurement's own noise on a shared sanitizer host allowed for:
// 5 percent and a nanosecond. Both figures come from one hot_measure_alternating call.
inline bool hot_no_slower(const HotBudgetResult& candidate, const HotBudgetResult& base) {
    return candidate.mean_ns <= base.mean_ns + (base.mean_ns * 0.05 + 1.0);
}

// Measures the set (hot_measure_alternating) up to `sets` times and stops at the first in which every shape named in
// `candidates` (bit i: shapes[i]) is no slower than shapes[base]: true for that one, false when no set was. `out` holds the
// last set measured. A read that is slower by more than the slack is slower in every set.
inline bool hot_measure_until_no_slower(const HotShape* shapes, HotBudgetResult* out, unsigned n, unsigned base,
                                        uint32_t candidates, uint64_t iterations, unsigned batches, uintptr_t arg_mask,
                                        unsigned sets) {
    for (unsigned set = 0; set < sets; ++set) {
        hot_measure_alternating(shapes, out, n, iterations, batches, arg_mask);
        bool met = true;
        for (unsigned s = 0; s < n; ++s) {
            met = met && ((candidates >> s & 1u) == 0 || hot_no_slower(out[s], out[base]));
        }
        if (met) return true;
    }
    return false;
}

// Prints the figure either way (so the number is in the test log) and fails when the mean exceeds the ceiling.
#define TK_CHECK_HOT_BUDGET(result, ceiling_ns, what)                                                                \
    do {                                                                                                             \
        printf("  budget %s: mean %.2f ns/call over %u x %llu calls, ceiling %.0f ns\n", what, (result).mean_ns,      \
               (result).batches, static_cast<unsigned long long>((result).iterations), static_cast<double>(ceiling_ns)); \
        TK_CHECK((result).mean_ns <= static_cast<double>(ceiling_ns));                                               \
    } while (0)

#endif  // CIVML_TESTS_NATIVE_HOTBUDGET_H
