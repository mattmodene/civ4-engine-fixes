// tests/automation/test_direct_fill.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the direct terrain-fill commands' location, guards and call
//          (modules/automation/core/direct_fill.h) against the fake process of fake_fill.h, and of the module's real
//          compiled-in table of the two windows (mk/automation-sigtable.mk):
//          - the running build's own window is verified at its RVA and its entry called exactly once per run;
//          - another build (no window of its own) is scanned at 16-aligned rvas of `.text` only, and a single match is the
//            entry; no match is `window-missing`, two are `window-ambiguous`, a window in no table is `window-missing`; the
//            answer is kept (no second scan) and logged once;
//          - a located entry outside `.text` is `entry-outside-text`, a global outside the image `global-outside-image`;
//          - each null or implausible link of the chain refuses with `not-in-game` (the terrain graphics) or `no-create-fill`
//            (the texture and its pixel buffer) and calls nothing;
//          - an unknown exe is `text-unknown`; a run inside a running call is `nested` and calls nothing;
//          - the real table holds both windows for the GOG build at the RVAs the findings record, and none for Steam;
//          - (live-run fix, 2026-12-14) a command never locates: before `locate_all` it is `window-missing reason=not-scanned`
//            and asks nothing; a loader refusal (CIVML_ERR_PHASE, what a tick gets) stops the scan at its first candidate, is
//            logged with its status and leaves the routine unknown for the next locate; a refused table check starts no scan;
//          - with the REAL committed masks over a synthetic `.text` (generator bytes, no game byte): a copy whose every
//            wildcarded operand differs from the reference matches exactly once, a copy with one unmasked byte changed does not,
//            two aligned copies are ambiguous and an unaligned copy is never asked.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "fake_fill.h"
#include "vendor/loader/lib/fixkit/text.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "modules/automation/core/direct_fill.h"
#include "vendor/loader/tests/native/testkit.h"

namespace {

using namespace civ4cef::automation;
using namespace fakefill;
using civml::LogText;

struct Rig {
    Fake         fake;
    ExeInterface iface;
    DirectFill   fill;

    explicit Rig(bool known = true) {
        fake.healthy();
        if (known) {
            exe(&iface);
        }
        fake.fill = &fill;
        fill.attach(fake.port(), &iface);
    }
    // What the module does: locate at code-ready (its phase handler), then run on a command. Tests set the fake up first, so
    // the locate is made at the first run; it asks nothing again once each routine is known.
    FillRefusal run(FillRoutine which) {
        fill.locate_all();
        return fill.run(which);
    }
};

void test_this_builds_window_is_verified_at_its_rva_and_called_once() {
    Rig r;
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::None);
    TK_CHECK_EQ(r.fake.invoke_count, 1u);
    TK_CHECK_EQ(r.fake.invoked[0], kImageBegin + kLightRva);
    TK_CHECK_EQ(r.fake.hits_asked, 2u);   // each routine's table RVA only (both are located together): no scan
    TK_CHECK(r.fake.has("automation: window name=automation-fill-light located by=table matches=1 rva=0x00046a70"));
    TK_CHECK_EQ(r.fill.calls(), 1u);
    TK_CHECK(r.run(FillRoutine::Rebuild) == FillRefusal::None);
    TK_CHECK_EQ(r.fake.invoked[1], kImageBegin + kRebuildRva);
    TK_CHECK_EQ(r.fill.calls(), 2u);
}

void test_one_run_is_one_call_and_the_location_is_kept() {
    Rig r;
    for (int i = 0; i < 3; ++i) {
        TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::None);
    }
    TK_CHECK_EQ(r.fake.invoke_count, 3u);
    TK_CHECK_EQ(r.fake.hits_asked, 2u);
    TK_CHECK_EQ(r.fake.log_count, 2u);   // one located line per routine, once, nothing per call (the channel logs the command)
}

void test_another_build_is_scanned_at_aligned_rvas_and_one_match_is_the_entry() {
    Rig r;
    r.fake.this_build = false;
    const uint32_t steam_rva = 0x47C90;   // a different place, 16-aligned
    r.fake.matches_light[0] = steam_rva;
    r.fake.set(static_cast<uint32_t>(kImageBegin + steam_rva + kGlobalOperandOffset), kGlobal);
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::None);
    TK_CHECK_EQ(r.fake.invoked[0], kImageBegin + steam_rva);
    TK_CHECK_EQ(r.fake.misaligned_asked, 0u);
    TK_CHECK(r.fake.hits_asked > 1000u);   // the whole `.text`, every 16th rva
    TK_CHECK(r.fake.has("located by=scan matches=1 rva=0x00047c90"));
}

void test_a_table_rva_that_does_not_verify_falls_back_to_the_scan() {
    Rig r;
    const uint32_t moved = 0x46000;
    r.fake.matches_light[0] = moved;
    r.fake.set(static_cast<uint32_t>(kImageBegin + moved + kGlobalOperandOffset), kGlobal);
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::None);
    TK_CHECK_EQ(r.fake.invoked[0], kImageBegin + moved);
    TK_CHECK(r.fake.has("by=scan matches=1"));
}

void test_no_match_is_window_missing_kept_and_logged_once() {
    Rig r;
    r.fake.this_build = false;
    r.fake.matches_light[0] = 0;
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::WindowMissing);
    const uint32_t asked = r.fake.hits_asked;
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::WindowMissing);
    TK_CHECK_EQ(r.fake.hits_asked, asked);   // not scanned again
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
    TK_CHECK_EQ(r.fake.log_count, 2u);   // the light line and the rebuild's (located by its table), each once
    TK_CHECK(r.fake.has("automation: window name=automation-fill-light not-located by=scan matches=0"));
    TK_CHECK_EQ(r.fake.levels[0], CIVML_LOG_WARN);
}

void test_two_matches_are_window_ambiguous() {
    Rig r;
    r.fake.this_build = false;
    r.fake.matches_rebuild[0] = 0x43000;
    r.fake.matches_rebuild[1] = 0x50000;
    TK_CHECK(r.run(FillRoutine::Rebuild) == FillRefusal::WindowAmbiguous);
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
    TK_CHECK(r.fake.has("not-located by=scan matches=2"));
    TK_CHECK(strcmp(fill_word(FillRefusal::WindowAmbiguous), "window-ambiguous") == 0);
}

void test_a_window_in_no_table_is_window_missing() {
    Rig r;
    r.fake.no_window = true;
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::WindowMissing);
    TK_CHECK_EQ(r.fake.hits_asked, 0u);
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
    TK_CHECK(strcmp(fill_word(FillRefusal::WindowMissing), "window-missing") == 0);
}

void test_an_entry_outside_text_is_refused() {
    Rig r;
    const uint32_t outside = static_cast<uint32_t>(kTextEnd - kImageBegin) + 0x100;   // in the image, past `.text`
    r.fake.light.rva = outside;
    r.fake.matches_light[0] = outside;
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::EntryOutsideText);
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::EntryOutsideText);
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
    // The window must fit too: an entry whose window runs past the end of `.text`.
    Rig tail;
    const uint32_t last = static_cast<uint32_t>(kTextEnd - kImageBegin) - 16;
    tail.fake.light.rva = last;
    tail.fake.matches_light[0] = last;
    TK_CHECK(tail.run(FillRoutine::Light) == FillRefusal::EntryOutsideText);
    TK_CHECK_EQ(tail.fake.invoke_count, 0u);
}

void test_a_global_outside_the_image_is_refused() {
    Rig r;
    r.fake.set(static_cast<uint32_t>(kImageBegin + kLightRva + kGlobalOperandOffset), 0x30000000u);
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::GlobalOutsideImage);
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
}

// Each link of the chain, null, low and unaligned: the terrain graphics refuse `not-in-game`, the texture and its pixel buffer
// `no-create-fill`; nothing is called.
void test_every_link_of_the_chain_refuses_with_its_word() {
    struct Case { uint32_t address; FillRefusal want; };
    const Case cases[] = {
        {kGlobal, FillRefusal::NotInGame},
        {kP + kTerrainGraphicsField, FillRefusal::NotInGame},
        {kTG + kTerrainObjectField, FillRefusal::NotInGame},
        {kTG + kHolderField, FillRefusal::NotInGame},
        {kHolder + kHolderTextureField, FillRefusal::NoCreateFill},
        {kTexture + kTexturePixelsField, FillRefusal::NoCreateFill},
    };
    const uint32_t bad[] = {0u, 0x1000u, 0x20000002u};
    for (const Case& c : cases) {
        for (const uint32_t v : bad) {
            Rig r;
            r.fake.set(c.address, v);
            TK_CHECK(r.run(FillRoutine::Light) == c.want);
            TK_CHECK(r.run(FillRoutine::Rebuild) == c.want);
            TK_CHECK_EQ(r.fake.invoke_count, 0u);
            TK_CHECK_EQ(r.fill.calls(), 0u);
        }
    }
    TK_CHECK(strcmp(fill_word(FillRefusal::NotInGame), "not-in-game") == 0);
    TK_CHECK(strcmp(fill_word(FillRefusal::NoCreateFill), "no-create-fill") == 0);
    // A refusal is not kept: once the game is set up, the same routine is called.
    Rig later;
    later.fake.set(kHolder + kHolderTextureField, 0u);
    TK_CHECK(later.run(FillRoutine::Light) == FillRefusal::NoCreateFill);
    later.fake.set(kHolder + kHolderTextureField, kTexture);
    TK_CHECK(later.run(FillRoutine::Light) == FillRefusal::None);
    TK_CHECK_EQ(later.fake.invoke_count, 1u);
}

void test_an_unknown_exe_is_text_unknown_and_nothing_is_asked() {
    Rig r(false);
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::TextUnknown);
    TK_CHECK_EQ(r.fake.hits_asked, 0u);
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
    DirectFill unbound;
    TK_CHECK(unbound.run(FillRoutine::Rebuild) == FillRefusal::TextUnknown);
}

void nested_run(Fake* f) {
    f->nested_result = f->fill->run(FillRoutine::Rebuild);
}

void test_a_run_inside_a_running_call_is_nested_and_calls_nothing() {
    Rig r;
    r.fake.during_invoke = &nested_run;
    TK_CHECK(r.run(FillRoutine::Light) == FillRefusal::None);
    TK_CHECK(r.fake.nested_result == FillRefusal::Nested);
    TK_CHECK_EQ(r.fake.invoke_count, 1u);
    TK_CHECK_EQ(r.fill.calls(), 1u);
    r.fake.during_invoke = nullptr;
    TK_CHECK(r.run(FillRoutine::Rebuild) == FillRefusal::None);   // the flag is cleared after the call
    TK_CHECK(strcmp(fill_word(FillRefusal::Nested), "nested") == 0);
}

void test_scan_text_counts_only_rvas_where_the_window_fits() {
    Fake f;
    f.matches_light[0] = 0x1010;
    f.matches_light[1] = 0x1020;
    const FillPort port = f.port();
    CheckedScan s = scan_text(port, f.light, 0x1008, 0x100, 16);   // rounds up to 0x1010
    TK_CHECK_EQ(s.count, 2u);
    TK_CHECK_EQ(s.first_rva, 0x1010u);
    s = scan_text(port, f.light, 0x1000, 40, 16);   // shorter than the window: nothing asked
    TK_CHECK_EQ(s.count, 0u);
    const uint32_t asked = f.hits_asked;
    s = scan_text(port, f.light, 0x1000, 0x40, 0);   // stride 0 is 1: every rva up to 0x1010 (0x40 - 48 = 16 -> 17 rvas)
    TK_CHECK_EQ(f.hits_asked - asked, 17u);
    TK_CHECK_EQ(s.count, 1u);
}

// ---- the live-run fix (2026-12-14): the locate is made where the loader answers, never from a command

// A command before any locate (no code-ready reached the module) asks the loader nothing and is `window-missing`, with one line
// that says why.
void test_a_command_before_any_locate_asks_nothing_and_is_window_missing_not_scanned() {
    Fake         f;
    ExeInterface iface;
    DirectFill   fill;
    f.healthy();
    exe(&iface);
    fill.attach(f.port(), &iface);
    TK_CHECK(fill.run(FillRoutine::Light) == FillRefusal::WindowMissing);
    TK_CHECK_EQ(f.hits_asked, 0u);
    TK_CHECK_EQ(f.invoke_count, 0u);
    TK_CHECK(f.has("automation: window name=automation-fill-light not-located by=none matches=0 reason=not-scanned"));
    // Located afterwards (the phase handler), the same command is called.
    fill.locate_all();
    TK_CHECK(fill.run(FillRoutine::Light) == FillRefusal::None);
    TK_CHECK_EQ(f.invoke_count, 1u);
}

// The defect of the first Steam run: every verification refused (CIVML_ERR_PHASE, as the loader answers a tick). The scan stops at
// the first refusal, says so with the loader's status, and keeps the routine unknown, so the next locate (a later phase) retries.
void test_a_refused_scan_stops_at_once_is_logged_with_its_status_and_is_retried() {
    Rig r;
    r.fake.this_build = false;
    const uint32_t steam_rva = 0x47C90;
    r.fake.matches_light[0] = steam_rva;
    r.fake.set(static_cast<uint32_t>(kImageBegin + steam_rva + kGlobalOperandOffset), kGlobal);
    r.fake.refuse = CIVML_ERR_PHASE;
    r.fill.locate_all();
    TK_CHECK_EQ(r.fake.hits_asked, 2u);   // one candidate per routine, then stopped: not the whole `.text`
    LogText want;
    want.put_u32("automation: window name=automation-fill-light not-located by=scan matches=0 stride=16 asked=1 refused=",
                 CIVML_ERR_PHASE);
    TK_CHECK(r.fake.has(want.buf));
    TK_CHECK(r.fill.run(FillRoutine::Light) == FillRefusal::WindowMissing);
    TK_CHECK(r.fake.has("not-located by=none matches=0 reason=not-scanned"));
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
    r.fake.refuse = CIVML_OK;   // the next context-C phase: the loader answers
    r.fill.locate_all();
    TK_CHECK(r.fake.has("located by=scan matches=1 rva=0x00047c90"));
    TK_CHECK(r.fill.run(FillRoutine::Light) == FillRefusal::None);
    TK_CHECK_EQ(r.fake.invoked[0], kImageBegin + steam_rva);
}

// The same on a build whose table holds the window: the refused table check is not taken for a miss (no scan follows it).
void test_a_refused_table_check_is_not_a_miss_and_starts_no_scan() {
    Rig r;
    r.fake.refuse = CIVML_ERR_PHASE;
    r.fill.locate_all();
    TK_CHECK_EQ(r.fake.hits_asked, 2u);
    TK_CHECK(r.fake.has("automation: window name=automation-fill-rebuild not-located by=table matches=0 stride=16 asked=0 refused="));
    r.fake.refuse = CIVML_OK;
    r.fill.locate_all();
    TK_CHECK(r.fake.has("located by=table matches=1 rva=0x00046a70"));
    TK_CHECK(r.fill.run(FillRoutine::Rebuild) == FillRefusal::None);
}

// A located answer is kept: a second locate (a later phase) asks nothing.
void test_a_second_locate_asks_nothing() {
    Rig r;
    r.fake.this_build = false;
    r.fake.matches_light[0] = 0;
    r.fill.locate_all();
    const uint32_t asked = r.fake.hits_asked;
    TK_CHECK(asked > 1000u);
    r.fill.locate_all();
    TK_CHECK_EQ(r.fake.hits_asked, asked);
    TK_CHECK(r.fake.has("automation: window name=automation-fill-light not-located by=scan matches=0 stride=16 asked="));
}

// ---- the committed masks over a synthetic image (no byte of any game image here: the bytes are a generator's)
//
// The fake's verification here is a masked compare against a synthetic "reference" copy of each routine (what the table's hash
// stands for); the loader-hosted test (tests/loader-hosted/test_automation_fill.cpp) does the same with the loader's real hash.
// The masks are the module's REAL compiled-in ones, so what is proved is that every wildcard run of the committed windows covers
// an operand that may differ between builds: a planted copy whose operands all differ from the reference still matches, once.

constexpr uintptr_t kSynImage = 0x400000;
constexpr uintptr_t kSynText = 0x401000;
constexpr uint32_t  kSynTextSize = 0x10000;
uint8_t             g_text[kSynTextSize];
uint8_t             g_reference[2][64];   // the reference copy of each routine (light, rebuild), operands = reference values
const CivmlWindow*  g_real[2] = {nullptr, nullptr};

uint32_t g_lcg = 1;
uint8_t  noise() {
    g_lcg = g_lcg * 1103515245u + 12345u;
    return static_cast<uint8_t>(g_lcg >> 16);
}

// A copy of routine `k` at `rva` of the synthetic `.text`: the reference bytes, every masked byte replaced by `operand_xor` applied
// to the reference's (so each operand differs whenever `operand_xor` is not 0).
void plant(uint32_t k, uint32_t rva, uint8_t operand_xor) {
    const CivmlWindow& w = *g_real[k];
    for (uint32_t i = 0; i < w.length; ++i) {
        const uint8_t b = g_reference[k][i];
        g_text[rva - (kSynText - kSynImage) + i] = w.mask[i] != 0 ? b : static_cast<uint8_t>(b ^ operand_xor);
    }
}

CivmlStatus syn_verify(void* ctx, const CivmlWindow& w, uint32_t rva) {
    Fake* f = static_cast<Fake*>(ctx);
    ++f->hits_asked;
    const uint32_t k = w.length == g_real[0]->length ? 0u : 1u;
    const uint32_t off = rva - static_cast<uint32_t>(kSynText - kSynImage);
    if (rva < kSynText - kSynImage || off > kSynTextSize - w.length) {
        return CIVML_ERR_MISMATCH;
    }
    for (uint32_t i = 0; i < w.length; ++i) {
        if (w.mask[i] != 0 && g_text[off + i] != g_reference[k][i]) {
            return CIVML_ERR_MISMATCH;
        }
    }
    return CIVML_OK;
}

const CivmlWindow* syn_window(void*, const char* name, bool* this_build) {
    *this_build = false;   // a build with no window of its own (Steam): the reference build's, scanned
    return strcmp(name, kWindowFillLight) == 0 ? g_real[0] : strcmp(name, kWindowFillRebuild) == 0 ? g_real[1] : nullptr;
}

struct SynRig {
    Fake         fake;
    ExeInterface iface;
    DirectFill   fill;
    SynRig() {
        g_real[0] = civml_sig_find(kReferenceBuild, kWindowFillLight);
        g_real[1] = civml_sig_find(kReferenceBuild, kWindowFillRebuild);
        TK_CHECK(g_real[0] != nullptr && g_real[1] != nullptr && g_real[0]->length != g_real[1]->length);
        g_lcg = 0x5eed;
        for (uint32_t i = 0; i < kSynTextSize; ++i) {
            g_text[i] = noise();
        }
        for (uint32_t k = 0; k < 2; ++k) {
            for (uint32_t i = 0; i < 64; ++i) {
                g_reference[k][i] = noise();
            }
        }
        iface.set_exe(AddressRange{kSynImage, kSynImage + 0x80000}, AddressRange{kSynText, kSynText + kSynTextSize});
        FillPort p = fake.port();
        p.window = &syn_window;
        p.verify = &syn_verify;
        fill.attach(p, &iface);
    }
    uint32_t text_rva(uint32_t off) const { return static_cast<uint32_t>(kSynText - kSynImage) + off; }
};

void test_a_copy_with_every_operand_different_matches_exactly_once_through_the_real_masks() {
    SynRig r;
    const uint32_t light = r.text_rva(0x2340), rebuild = r.text_rva(0x9a10);   // 16-aligned, unlike the reference's RVAs
    plant(0, light, 0x5A);
    plant(1, rebuild, 0xA5);
    r.fill.locate_all();
    LogText a, b;
    a.put_hex("automation: window name=automation-fill-light located by=scan matches=1 rva=", light);
    b.put_hex("automation: window name=automation-fill-rebuild located by=scan matches=1 rva=", rebuild);
    TK_CHECK(r.fake.has(a.buf));
    TK_CHECK(r.fake.has(b.buf));
    // Every masked byte differs from the reference, and at least one wildcard run exists in each window.
    for (uint32_t k = 0; k < 2; ++k) {
        uint32_t wild = 0;
        for (uint32_t i = 0; i < g_real[k]->length; ++i) {
            wild += g_real[k]->mask[i] == 0 ? 1u : 0u;
        }
        TK_CHECK(wild >= 8u);
    }
}

void test_a_copy_that_differs_in_one_unmasked_byte_does_not_match() {
    SynRig r;
    const uint32_t light = r.text_rva(0x2340);
    plant(0, light, 0x5A);
    uint32_t first_kept = 0;
    while (g_real[0]->mask[first_kept] == 0) {
        ++first_kept;
    }
    g_text[light - r.text_rva(0) + first_kept] ^= 1u;
    r.fill.locate_all();
    TK_CHECK(r.fake.has("automation: window name=automation-fill-light not-located by=scan matches=0 stride=16 asked="));
    TK_CHECK(r.fill.run(FillRoutine::Light) == FillRefusal::WindowMissing);
}

void test_two_aligned_copies_are_ambiguous_and_an_unaligned_copy_is_not_seen() {
    SynRig r;
    plant(1, r.text_rva(0x1000), 0x11);
    plant(1, r.text_rva(0x7000), 0x22);
    plant(0, r.text_rva(0x3004), 0x33);   // not 16-aligned: the scan never asks there (the alignment the GOG entries have)
    r.fill.locate_all();
    TK_CHECK(r.fake.has("automation: window name=automation-fill-rebuild not-located by=scan matches=2"));
    TK_CHECK(r.fill.run(FillRoutine::Rebuild) == FillRefusal::WindowAmbiguous);
    TK_CHECK(r.fake.has("automation: window name=automation-fill-light not-located by=scan matches=0"));
}

// The module's real table (compiled from the committed .sighash files): both windows for GOG, at the RVAs of the findings,
// with the lengths cut; none for the Steam build, which is therefore scanned.
void test_the_real_table_holds_both_windows_for_gog_only() {
    const CivmlWindow* light = civml_sig_find(kReferenceBuild, kWindowFillLight);
    const CivmlWindow* rebuild = civml_sig_find(kReferenceBuild, kWindowFillRebuild);
    TK_CHECK(light != nullptr && rebuild != nullptr);
    if (light != nullptr && rebuild != nullptr) {
        // The RVAs themselves are the committed windows' (published in hashed form only); the test holds their shape: inside the
        // image's `.text`, 16-aligned (the scan's stride) and two different routines.
        TK_CHECK(light->rva >= kTextBegin - kImageBegin && light->rva < kTextEnd - kImageBegin && light->rva % 16u == 0u);
        TK_CHECK(rebuild->rva >= kTextBegin - kImageBegin && rebuild->rva < kTextEnd - kImageBegin && rebuild->rva % 16u == 0u);
        TK_CHECK(light->rva != rebuild->rva);
        TK_CHECK_EQ(light->length, 48u);
        TK_CHECK_EQ(rebuild->length, 55u);
        // The global's operand is a wildcard run in both masks (direct_fill.h reads it from memory, never from the table).
        for (uint32_t k = 0; k < 4; ++k) {
            TK_CHECK_EQ(light->mask[kGlobalOperandOffset + k], 0u);
            TK_CHECK_EQ(rebuild->mask[kGlobalOperandOffset + k], 0u);
        }
    }
    TK_CHECK(civml_sig_find("steam-53869b61", kWindowFillLight) == nullptr);
    TK_CHECK(civml_sig_find("steam-53869b61", kWindowFillRebuild) == nullptr);
    TK_CHECK(civml_sig_find(kReferenceBuild, "minimap-fill") == nullptr);   // the module's table holds its own windows only
    TK_CHECK(strcmp(fill_window_name(FillRoutine::Light), "automation-fill-light") == 0);
    TK_CHECK(strcmp(fill_window_name(FillRoutine::Rebuild), "automation-fill-rebuild") == 0);
}

}  // namespace

int main() {
    TK_RUN(test_this_builds_window_is_verified_at_its_rva_and_called_once);
    TK_RUN(test_one_run_is_one_call_and_the_location_is_kept);
    TK_RUN(test_another_build_is_scanned_at_aligned_rvas_and_one_match_is_the_entry);
    TK_RUN(test_a_table_rva_that_does_not_verify_falls_back_to_the_scan);
    TK_RUN(test_no_match_is_window_missing_kept_and_logged_once);
    TK_RUN(test_two_matches_are_window_ambiguous);
    TK_RUN(test_a_window_in_no_table_is_window_missing);
    TK_RUN(test_an_entry_outside_text_is_refused);
    TK_RUN(test_a_global_outside_the_image_is_refused);
    TK_RUN(test_every_link_of_the_chain_refuses_with_its_word);
    TK_RUN(test_an_unknown_exe_is_text_unknown_and_nothing_is_asked);
    TK_RUN(test_a_run_inside_a_running_call_is_nested_and_calls_nothing);
    TK_RUN(test_scan_text_counts_only_rvas_where_the_window_fits);
    TK_RUN(test_a_command_before_any_locate_asks_nothing_and_is_window_missing_not_scanned);
    TK_RUN(test_a_refused_scan_stops_at_once_is_logged_with_its_status_and_is_retried);
    TK_RUN(test_a_refused_table_check_is_not_a_miss_and_starts_no_scan);
    TK_RUN(test_a_second_locate_asks_nothing);
    TK_RUN(test_a_copy_with_every_operand_different_matches_exactly_once_through_the_real_masks);
    TK_RUN(test_a_copy_that_differs_in_one_unmasked_byte_does_not_match);
    TK_RUN(test_two_aligned_copies_are_ambiguous_and_an_unaligned_copy_is_not_seen);
    TK_RUN(test_the_real_table_holds_both_windows_for_gog_only);
    return tk_finish();
}
