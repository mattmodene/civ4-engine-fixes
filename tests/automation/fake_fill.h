// tests/automation/fake_fill.h
//
// Purpose: a fake process for the direct-fill commands' native tests (modules/automation/core/direct_fill.h): the exe's
//          image and `.text` as synthetic 32-bit address ranges, a signature table of two windows, the loader's window
//          verification answering from a set of matching RVAs, the process's memory as a small map of 32-bit words, and a
//          routine call that only records its entry. Nothing here is a byte of any game image: the windows' masks and hashes
//          are synthetic and the "memory" is the shape of the reads the guards make (the offsets of direct_fill.h).
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_AUTOMATION_FAKE_FILL_H
#define CIV4CEF_TESTS_AUTOMATION_FAKE_FILL_H

#include <stdint.h>
#include <string.h>

#include "modules/automation/core/direct_fill.h"

namespace fakefill {

using namespace civ4cef::automation;

// The synthetic exe: image [0x400000, 0x1000000), `.text` [0x401000, 0x9F0000) (the GOG layout's shape, no more).
constexpr uintptr_t kImageBegin = 0x400000;
constexpr uintptr_t kImageEnd = 0x1000000;
constexpr uintptr_t kTextBegin = 0x401000;
constexpr uintptr_t kTextEnd = 0x9F0000;
constexpr uint32_t  kLightRva = 0x46A70;     // where the fake table puts each window: synthetic, 16-aligned, not the real build's RVAs
constexpr uint32_t  kRebuildRva = 0x44B10;
constexpr uint32_t  kGlobal = 0xC8733C;      // the terrain-graphics global's address, inside the image

// The healthy chain of pointers the guards read.
constexpr uint32_t kP = 0x20000000, kTG = 0x21000000, kT = 0x22000000, kHolder = 0x23000000, kTexture = 0x24000000,
                   kPixels = 0x25000000;

inline uint8_t g_mask[48];

struct Fake {
    CivmlWindow light = {g_mask, 48, kLightRva, {0}};
    CivmlWindow rebuild = {g_mask, 48, kRebuildRva, {0}};
    bool        this_build = true;     // the running build's own table holds the windows
    bool        no_window = false;     // no table holds them
    uint32_t    matches_light[4] = {}; // the rvas at which the light window verifies (0 ends the list)
    uint32_t    matches_rebuild[4] = {};
    CivmlStatus refuse = CIVML_OK;     // not OK: every verification answers this (the loader refusing the call)
    uint32_t    hits_asked = 0;
    uint32_t    misaligned_asked = 0;  // hit() asked at an rva that is not a multiple of 16 (outside the table's own)
    struct Word { uint32_t address; uint32_t value; };
    Word        words[16] = {};
    uint32_t    word_count = 0;
    uintptr_t   invoked[8] = {};
    uint32_t    invoke_count = 0;
    void      (*during_invoke)(Fake*) = nullptr;   // called inside the routine (a nested run, say)
    DirectFill* fill = nullptr;
    FillRefusal nested_result = FillRefusal::None;
    char        lines[8][176] = {};
    uint32_t    levels[8] = {};
    uint32_t    log_count = 0;

    void set(uint32_t address, uint32_t value) {
        for (uint32_t i = 0; i < word_count; ++i) {
            if (words[i].address == address) {
                words[i].value = value;
                return;
            }
        }
        if (word_count < 16) {
            words[word_count++] = {address, value};
        }
    }
    void unset(uint32_t address) {
        for (uint32_t i = 0; i < word_count; ++i) {
            if (words[i].address == address) {
                words[i] = words[--word_count];
                return;
            }
        }
    }
    // The global's operand in both windows at their table RVAs, and the healthy chain.
    void healthy() {
        set(static_cast<uint32_t>(kImageBegin + kLightRva + kGlobalOperandOffset), kGlobal);
        set(static_cast<uint32_t>(kImageBegin + kRebuildRva + kGlobalOperandOffset), kGlobal);
        set(kGlobal, kP);
        set(kP + kTerrainGraphicsField, kTG);
        set(kTG + kTerrainObjectField, kT);
        set(kTG + kHolderField, kHolder);
        set(kHolder + kHolderTextureField, kTexture);
        set(kTexture + kTexturePixelsField, kPixels);
        matches_light[0] = kLightRva;
        matches_rebuild[0] = kRebuildRva;
    }
    bool has(const char* needle) const {
        for (uint32_t i = 0; i < log_count && i < 8; ++i) {
            if (strstr(lines[i], needle) != nullptr) {
                return true;
            }
        }
        return false;
    }

    static const CivmlWindow* window(void* ctx, const char* name, bool* this_build) {
        Fake* f = static_cast<Fake*>(ctx);
        *this_build = f->this_build;
        if (f->no_window) {
            return nullptr;
        }
        return strcmp(name, kWindowFillLight) == 0 ? &f->light : strcmp(name, kWindowFillRebuild) == 0 ? &f->rebuild : nullptr;
    }
    static CivmlStatus verify(void* ctx, const CivmlWindow& w, uint32_t rva) {
        Fake* f = static_cast<Fake*>(ctx);
        ++f->hits_asked;
        if (rva % 16 != 0) {
            ++f->misaligned_asked;
        }
        if (f->refuse != CIVML_OK) {
            return f->refuse;   // what the loader answers outside one of its callbacks (CIVML_ERR_PHASE from a tick)
        }
        const uint32_t* list = &w == &f->light ? f->matches_light : f->matches_rebuild;
        for (uint32_t i = 0; i < 4 && list[i] != 0; ++i) {
            if (list[i] == rva) {
                return CIVML_OK;
            }
        }
        return CIVML_ERR_MISMATCH;
    }
    static bool read_u32(void* ctx, uintptr_t address, uint32_t* out) {
        Fake* f = static_cast<Fake*>(ctx);
        for (uint32_t i = 0; i < f->word_count; ++i) {
            if (f->words[i].address == address) {
                *out = f->words[i].value;
                return true;
            }
        }
        *out = 0;   // memory nobody set reads zero (an unset pointer field)
        return true;
    }
    static void invoke(void* ctx, uintptr_t entry) {
        Fake* f = static_cast<Fake*>(ctx);
        if (f->invoke_count < 8) {
            f->invoked[f->invoke_count] = entry;
        }
        ++f->invoke_count;
        if (f->during_invoke != nullptr) {
            f->during_invoke(f);
        }
    }
    static void log(void* ctx, uint32_t level, const char* text) {
        Fake* f = static_cast<Fake*>(ctx);
        if (f->log_count < 8) {
            strncpy(f->lines[f->log_count], text, sizeof f->lines[0] - 1);
            f->levels[f->log_count] = level;
        }
        ++f->log_count;
    }

    FillPort port() { return FillPort{this, &window, &verify, &read_u32, &invoke, &log}; }
};

inline void exe(ExeInterface* iface) {
    iface->set_exe(AddressRange{kImageBegin, kImageEnd}, AddressRange{kTextBegin, kTextEnd});
}

}  // namespace fakefill

#endif  // CIV4CEF_TESTS_AUTOMATION_FAKE_FILL_H
