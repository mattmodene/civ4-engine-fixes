// tests/minimap/bench_probe_scan.cpp
//
// Purpose: a benchmark, not a test (never part of `make test` or `make check`; `make bench-probe-scan LOADER_SRC=<checkout>
//          TEST_BUILD=1`). It times the Steam probe's hash scan (modules/minimap/core/probe.h) natively over a synthetic buffer the
//          size of the Steam exe's `.text` (0x65868f bytes, civ4-mod-loader docs/spike-targets.md, "the GOG .text is larger
//          (0x69a90f bytes against 0x65868f)"), for each of the nine real windows (the committed masks and hashes, from the
//          compiled-in table), through the same checks the loader's `site_verify` makes per offset (the window check, then
//          `civml_sig_verify`: one masked SHA-256 over the window). The buffer is a fixed pseudo-random fill (xorshift), so
//          no window matches and nothing of any exe is involved. Prints one line per window and the total, in milliseconds.
//          It does not include the loader's per-call entry checks or the game's thread, so it is a lower bound on the scan on
//          this machine's CPU, with the host compiler's code, not the i686 target's.
//          Arguments: a percentage of the offsets to scan (default 100), the time then scaled up to the whole scan; and the mode,
//          `full` (every offset of every window, the probe's `probe-scan = full`, default) or `default` (the probe's `true`: the
//          16-aligned offsets of each whole-function window, one asked rva for each of the two anchored in-function windows).
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include <vector>

#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/minimap/core/probe.h"
#include "core/sigmatch.h"

using namespace civ4cef::minimap;
using civml::TextRange;   // the shared `.text` finder's range (vendor/loader/lib/fixkit/pe_text.h)

namespace {

constexpr uint32_t kSteamTextBytes = 0x65868fu;
constexpr uint32_t kTextRva = 0x1000u;

struct Span {
    const uint8_t* bytes;
    uint32_t       size;
};

bool verify_at_rva(void* context, const CivmlWindow& window, uint32_t rva) {
    const Span* span = static_cast<const Span*>(context);
    CivmlSigWindow w;
    w.mask = window.mask;
    w.length = window.length;
    w.rva = rva - kTextRva;  // the span starts at the section's first byte
    for (unsigned i = 0; i < CIVML_SHA256_SIZE; ++i) {
        w.sha256[i] = window.sha256[i];
    }
    if (civml_sig_check_window(&w) != CIVML_SIG_OK) {  // check_window_site does this, then verify_at again inside verify
        return false;
    }
    CivmlSigVerify result = CIVML_SIG_VERIFY_MISS;
    return civml_sig_verify(span->bytes, span->size, 0, &w, &result) == CIVML_SIG_OK && result == CIVML_SIG_VERIFY_HIT;
}

double now_ms() {
    timespec t = {};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return static_cast<double>(t.tv_sec) * 1000.0 + static_cast<double>(t.tv_nsec) / 1e6;
}

}  // namespace

int main(int argc, char** argv) {
    const unsigned percent = argc > 1 ? static_cast<unsigned>(atoi(argv[1])) : 100u;
    if (percent == 0 || percent > 100) {
        fprintf(stderr, "bench-probe-scan: percent must be 1..100\n");
        return 2;
    }
    std::vector<uint8_t> buffer(kSteamTextBytes);
    uint32_t x = 0x9e3779b9u;
    for (uint8_t& b : buffer) {
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        b = static_cast<uint8_t>(x);
    }
    const bool   dflt = argc > 2 && argv[2][0] == 'd';
    const Span span = {buffer.data(), kSteamTextBytes};
    double total = 0;
    uint64_t hits = 0;
    for (uint32_t i = 0; i < kProbeWindows; ++i) {
        const CivmlWindow* w = civml_sig_find("gog-4a0c27e6", probe_window_name(i));
        if (w == nullptr) {
            fprintf(stderr, "bench-probe-scan: window %s is not in the table (the oracle's three need TEST_BUILD=1)\n",
                    probe_window_name(i));
            return 2;
        }
        const TextRange text = {kTextRva, static_cast<uint32_t>(static_cast<uint64_t>(kSteamTextBytes) * percent / 100u)};
        const ProbeMatch match = {&verify_at_rva, const_cast<Span*>(&span)};
        const double t0 = now_ms();
        ProbeHit h = {0, 0};
        if (dflt && probe_anchor_name(i) != nullptr) {
            h.count = verify_at_rva(const_cast<Span*>(&span), *w, kTextRva + 0x100u) ? 1u : 0u;   // one asked rva
        } else {
            h = probe_scan(match, *w, text, dflt ? kProbeFunctionAlign : 1u);
        }
        const double ms = (now_ms() - t0) * 100.0 / percent;
        total += ms;
        hits += h.count;
        printf("window=%s length=%u scan-ms=%.0f (whole scan, scaled from %u%%)\n", probe_window_name(i), w->length, ms, percent);
    }
    printf("total whole-scan-ms=%.0f seconds=%.1f offsets-per-window=%u windows=%u matches=%llu\n", total, total / 1000.0,
           kSteamTextBytes, kProbeWindows, static_cast<unsigned long long>(hits));
    return 0;
}
