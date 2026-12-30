// tests/fixkit/fakehost.h
//
// Purpose: a fake loader for the native tests of the fix modules: a CivmlHostApi whose functions record
//          what a module did (log lines, option reads, site verifications, disable requests) and answer as
//          the test says (an option's text, the build label, a verification outcome). `patch`, `detour` and
//          `interpose` count their calls and fail them, so a test can require that a module does not place
//          a hook it should not; a PDB-symbol detour whose window is not at distance 0 from the symbol is refused
//          with the loader's own CIVML_ERR_ARGUMENT. The map watch (ABI 1.3): `map_watch` records the handler and `map_state`
//          answers the state the test sets; `map_event` delivers an event the way the loader's classifier would (a READY is
//          NEW_MAP while an INIT_BEGIN is open, LOAD otherwise; civ4-mod-loader core/mapwatch.h), with its counters. The data calls
//          (ABI 1.7): `data_claim` records the range and refuses a bad shape and an overlap, `data_write` really compares and writes
//          the test's own memory and refuses an address inside [exe_base, exe_base + exe_image_size) that no claim holds; no page is
//          looked at and nothing is disabled (the loader's own tests cover both). The
//          handle a module is given is the FakeHost itself. Hosted test code, not part of any DLL (it uses the C library).
// Authors: Matt Modene (@mattmodene)

#ifndef CIVML_FIXKIT_FAKEHOST_H
#define CIVML_FIXKIT_FAKEHOST_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "sdk/civml_sdk.h"
#include "tests/native/testkit.h"

struct FakeHost {
    struct Line {
        uint32_t level;
        char     text[256];
    };

    // What the module did.
    static constexpr uint32_t kMaxLines = 32;
    Line     lines[kMaxLines] = {};
    uint32_t line_count = 0;           // every line logged; keeps counting past kMaxLines (only the first kMaxLines are stored)
    bool     allow_overflow = false;   // set only by a test of the overflow itself; any other test that logs more lines than are stored fails when it reads them
    uint32_t option_reads = 0;
    uint32_t host_info_calls = 0;
    uint32_t verify_calls = 0;
    CivmlSite verified_sites[8] = {};
    uint32_t disable_calls = 0;
    char     disable_reason[64] = {};
    uint32_t hook_calls = 0;  // patch, detour and interpose: never expected unless the test registers hooks
    uint32_t detour_calls = 0;
    CivmlSite detour_sites[4] = {};
    void*     detour_replacements[4] = {};
    void**    detour_originals[4] = {};
    uint32_t export_calls = 0;
    uint32_t mod_folder_calls = 0;
    uint32_t map_watch_calls = 0;
    uint32_t map_state_calls = 0;
    CivmlMapEventFn map_fn = nullptr;                 // the handler the module registered
    uint32_t data_claim_calls = 0;
    uint32_t data_write_calls = 0;
    struct DataRange {
        uintptr_t begin;
        uint32_t  length;
    };
    static constexpr uint32_t kMaxClaims = 32;
    DataRange data_claims[kMaxClaims] = {};           // the claims granted, in order (kept by reset_record: they are state, not a record)
    uint32_t  data_claim_count = 0;

    // What the test makes it answer.
    const char* divider_text = nullptr;               // null: the option is absent
    CivmlStatus option_status = CIVML_OK;             // used only when divider_text is non-null
    const char* unconfirmed_text = nullptr;           // the `allow-unconfirmed-build` option's text; null: absent
    CivmlStatus detour_status = CIVML_ERR_NOT_PERMITTED;  // the answer of every detour call (tests that register hooks set OK)
    uint32_t    detour_fail_call = 0;                 // this detour call number (from 1) answers detour_fail_status instead
    CivmlStatus detour_fail_status = CIVML_ERR_CONFLICT;
    // The mod DLL's exports: name -> address (null name ends the list). Unlisted names answer NOT_FOUND.
    struct ExportEntry {
        const char* name;
        void*       address;
    };
    ExportEntry exports[8] = {};
    const char* build_label = "gog-4a0c27e6";
    CivmlStatus host_info_status = CIVML_OK;
    CivmlStatus verify_status = CIVML_OK;             // the answer of every site_verify call...
    uint32_t    verify_fail_call = 0;                 // ...unless this call number (from 1) answers verify_fail_status
    CivmlStatus verify_fail_status = CIVML_ERR_MISMATCH;
    CivmlStatus disable_status = CIVML_OK;
    // The active mod the host reports (HostApi.mod_folder, SDK-001 11.8): unknown unless a test says otherwise, as a real host with a
    // command line it cannot read; a test of a module that restricts `mods` sets its own.
    uint32_t    mod_kind = CIVML_MOD_UNKNOWN;
    const char* mod_name = "";
    CivmlStatus mod_status = CIVML_OK;                // not OK: the call fails and writes unknown and ""
    CivmlStatus map_watch_status = CIVML_OK;          // the answer of map_watch (OK records the handler)
    CivmlStatus map_state_status = CIVML_OK;          // not OK: map_state fails and writes nothing
    CivmlStatus data_claim_status = CIVML_OK;         // not OK: every data_claim answers it and records no claim
    CivmlStatus data_write_status = CIVML_OK;         // the answer of every data_write call (not OK: nothing is written)...
    uint32_t    data_write_fail_call = 0;             // ...and this call number (from 1) alone answers data_write_fail_status
    CivmlStatus data_write_fail_status = CIVML_ERR_MISMATCH;
    uint32_t    map_watch_state = CIVML_MAPWATCH_ON;  // map_state's `watch`
    // The classifier's state and counters, as map_event keeps them (map_state reports them too).
    bool        map_open = false;
    uint32_t    map_game = 0, map_new_maps = 0, map_loads = 0, map_resets = 0, map_missed = 0, map_last_origin = 0;
    void*       verify_addresses[8] = {};             // the address the Nth site_verify call (from 1) hands back; null by default
    const void* exe_base = nullptr;                   // host_info's exe image, for a module that checks an address against it
    uint32_t    exe_image_size = 0;

    CivmlHostApi api;

    FakeHost() : api() {
        api.struct_size = sizeof(CivmlHostApi);
        api.abi_version = CIVML_ABI_VERSION;
        api.log = &FakeHost::log_fn;
        api.option_get = &FakeHost::option_fn;
        api.host_info = &FakeHost::host_info_fn;
        api.moddll_identity = nullptr;
        api.export_find = &FakeHost::export_fn;
        api.site_verify = &FakeHost::verify_fn;
        api.patch = &FakeHost::patch_fn;
        api.detour = &FakeHost::detour_fn;
        api.interpose = &FakeHost::interpose_fn;
        api.request_disable = &FakeHost::disable_fn;
        api.mod_folder = &FakeHost::mod_folder_fn;
        api.map_watch = &FakeHost::map_watch_fn;
        api.map_state = &FakeHost::map_state_fn;
        api.data_claim = &FakeHost::data_claim_fn;
        api.data_write = &FakeHost::data_write_fn;
    }

    FakeHost(const FakeHost&) = delete;
    FakeHost& operator=(const FakeHost&) = delete;

    CivmlModule* handle() { return reinterpret_cast<CivmlModule*>(this); }

    // Clear the HostApi function pointers from byte offset `from` up to (not including) `mod_folder`: a core without those functions (the
    // table keeps its full length, because a module that reads the active mod requires ABI 1.1 and the loader refuses it on a shorter table).
    void drop_functions_from(size_t from) {
        memset(reinterpret_cast<uint8_t*>(&api) + from, 0, offsetof(CivmlHostApi, mod_folder) - from);
    }

    // The number of calls of any kind the module made, to check "nothing at all" in one comparison.
    uint32_t total_calls() const {
        return line_count + option_reads + host_info_calls + verify_calls + disable_calls + hook_calls + export_calls +
               map_watch_calls + map_state_calls + data_claim_calls + data_write_calls;
    }

    // Deliver one map event as the loader would (CIVML_MAP_EV_*; `init_data` for RESET, INIT_BEGIN and INIT_END), to the
    // registered handler; nothing when none is registered. The event is built and counted whether or not it is delivered.
    void map_event(uint32_t ev, bool init_data = false) {
        CivmlMapEvent e = {};
        e.struct_size = sizeof e;
        e.event = ev;
        if (ev == CIVML_MAP_EV_RESET) {
            map_open = false;
            ++map_resets;
        } else if (ev == CIVML_MAP_EV_INIT_BEGIN) {
            map_open = true;
            ++map_game;
            ++map_new_maps;
            e.origin = CIVML_MAP_ORIGIN_NEW_MAP;
        } else if (ev == CIVML_MAP_EV_INIT_END) {
            e.origin = CIVML_MAP_ORIGIN_NEW_MAP;
        } else if (ev == CIVML_MAP_EV_READY) {
            e.origin = map_open ? CIVML_MAP_ORIGIN_NEW_MAP : CIVML_MAP_ORIGIN_LOAD;
            if (!map_open) {
                ++map_game;
                ++map_loads;
            }
            map_open = false;
            map_last_origin = e.origin;
        }
        e.flags = init_data && ev != CIVML_MAP_EV_READY && ev != CIVML_MAP_EV_RESET ? CIVML_MAP_F_INIT_DATA : 0u;
        e.game = map_game;
        e.new_maps = map_new_maps;
        e.loads = map_loads;
        e.resets = map_resets;
        e.missed = map_missed;
        if (map_fn != nullptr) {
            map_fn(handle(), &e);
        }
    }

    // The number of stored lines (never more than kMaxLines), and whether more were logged than could be stored.
    // lines_at and logged read only the stored lines; when the log overflowed they fail the running test (an answer
    // from a truncated record would be a guess) unless the test set allow_overflow.
    uint32_t stored_lines() const { return line_count < kMaxLines ? line_count : kMaxLines; }
    bool lines_overflowed() const { return line_count > kMaxLines; }
    uint32_t lines_at(uint32_t level) const {
        fail_on_overflow("FakeHost::lines_at read an overflowed log");
        uint32_t n = 0;
        for (uint32_t i = 0; i < stored_lines(); ++i) {
            n += lines[i].level == level ? 1u : 0u;
        }
        return n;
    }
    bool logged(const char* needle) const {
        fail_on_overflow("FakeHost::logged read an overflowed log");
        for (uint32_t i = 0; i < stored_lines(); ++i) {
            if (strstr(lines[i].text, needle) != nullptr) {
                return true;
            }
        }
        return false;
    }
    // Forget what was recorded so far (after init, to look at one phase alone).
    void reset_record() {
        line_count = 0;
        option_reads = 0;
        host_info_calls = 0;
        verify_calls = 0;
        disable_calls = 0;
        hook_calls = 0;
        detour_calls = 0;
        export_calls = 0;
        map_watch_calls = 0;
        map_state_calls = 0;
        data_claim_calls = 0;
        data_write_calls = 0;
    }

private:
    void fail_on_overflow(const char* what) const {
        if (lines_overflowed() && !allow_overflow) {
            tk_fail(__FILE__, __LINE__, what);
        }
    }

    static FakeHost* of(CivmlModule* m) { return reinterpret_cast<FakeHost*>(m); }

    static void CIVML_CDECL log_fn(CivmlModule* self, uint32_t level, const char* message) {
        FakeHost* h = of(self);
        if (h->line_count < kMaxLines) {
            Line& l = h->lines[h->line_count];
            l.level = level;
            strncpy(l.text, message, sizeof l.text - 1);
            l.text[sizeof l.text - 1] = '\0';
        }
        ++h->line_count;
    }

    static CivmlStatus CIVML_CDECL option_fn(CivmlModule* self, const char* key, char* out, uint32_t cap,
                                             uint32_t* len) {
        FakeHost* h = of(self);
        ++h->option_reads;
        const char* text = nullptr;
        if (strcmp(key, "divider") == 0) {
            text = h->divider_text;
        } else if (strcmp(key, "allow-unconfirmed-build") == 0) {
            text = h->unconfirmed_text;
        }
        if (text == nullptr) {
            return CIVML_ERR_NOT_FOUND;
        }
        if (h->option_status != CIVML_OK) {
            return h->option_status;
        }
        const uint32_t n = static_cast<uint32_t>(strlen(text));
        *len = n;
        if (n + 1 > cap) {
            return CIVML_ERR_BUFFER;
        }
        memcpy(out, text, n + 1);
        return CIVML_OK;
    }

    static CivmlStatus CIVML_CDECL mod_folder_fn(CivmlModule* self, uint32_t* kind, const char** name) {
        FakeHost* h = of(self);
        ++h->mod_folder_calls;
        if (kind == nullptr || name == nullptr) {
            return CIVML_ERR_ARGUMENT;
        }
        *kind = CIVML_MOD_UNKNOWN;
        *name = "";
        if (h->mod_status != CIVML_OK) {
            return h->mod_status;
        }
        *kind = h->mod_kind;
        *name = h->mod_name;
        return CIVML_OK;
    }

    static CivmlStatus CIVML_CDECL host_info_fn(CivmlModule* self, CivmlHostInfo* out) {
        FakeHost* h = of(self);
        ++h->host_info_calls;
        if (h->host_info_status != CIVML_OK) {
            return h->host_info_status;
        }
        out->abi_version = CIVML_ABI_VERSION;
        out->exe_build_label = h->build_label;
        out->exe_base = h->exe_base;
        out->exe_image_size = h->exe_image_size;
        out->loader_version = "fake";
        return CIVML_OK;
    }

    static CivmlStatus CIVML_CDECL verify_fn(CivmlModule* self, const CivmlSite* site, void** address) {
        FakeHost* h = of(self);
        ++h->verify_calls;
        if (h->verify_calls <= sizeof h->verified_sites / sizeof h->verified_sites[0]) {
            h->verified_sites[h->verify_calls - 1] = *site;
        }
        *address = h->verify_calls <= sizeof h->verify_addresses / sizeof h->verify_addresses[0]
                       ? h->verify_addresses[h->verify_calls - 1]
                       : nullptr;
        return h->verify_calls == h->verify_fail_call ? h->verify_fail_status : h->verify_status;
    }

    static CivmlStatus CIVML_CDECL patch_fn(CivmlModule* self, const CivmlSite*, const uint8_t*, uint32_t) {
        ++of(self)->hook_calls;
        return CIVML_ERR_NOT_PERMITTED;
    }
    static CivmlStatus CIVML_CDECL detour_fn(CivmlModule* self, const CivmlSite* site, void* replacement, void** original) {
        FakeHost* h = of(self);
        ++h->hook_calls;
        ++h->detour_calls;
        if (h->detour_calls <= 4) {
            h->detour_sites[h->detour_calls - 1] = *site;
            h->detour_replacements[h->detour_calls - 1] = replacement;
            h->detour_originals[h->detour_calls - 1] = original;
        }
        // The loader's own argument rule for a PDB-symbol site (core/modhost.cpp api_detour, SDK-001 11.12), whatever the
        // test asked for: a symbol and a window are required, and the window's rva is its distance from the symbol, which
        // v1 allows only as 0. A window passed on in the compiled-in table's image-RVA form is refused here as in game.
        constexpr uint32_t kSiteV11Size = 28u;  // the loader's name for the v1.1 site size (core/modhost.cpp kSiteV11Size)
        if (site->kind == CIVML_SITE_PDB_SYMBOL &&
            (site->struct_size < kSiteV11Size || site->symbol == nullptr || site->window == nullptr || site->window->rva != 0)) {
            return CIVML_ERR_ARGUMENT;
        }
        // And for a scan site (SDK-001 11.9): a window, no symbol, an offset inside the window.
        if (site->kind == CIVML_SITE_SCAN && (site->window == nullptr || site->symbol != nullptr || site->offset >= site->window->length)) {
            return CIVML_ERR_ARGUMENT;
        }
        return h->detour_calls == h->detour_fail_call ? h->detour_fail_status : h->detour_status;
    }

    static CivmlStatus CIVML_CDECL export_fn(CivmlModule* self, uint32_t image, const char* name, void** address) {
        FakeHost* h = of(self);
        ++h->export_calls;
        if (image != CIVML_IMAGE_MOD_DLL) {
            return CIVML_ERR_NOT_FOUND;
        }
        for (const ExportEntry& e : h->exports) {
            if (e.name != nullptr && strcmp(e.name, name) == 0) {
                *address = e.address;
                return CIVML_OK;
            }
        }
        return CIVML_ERR_NOT_FOUND;
    }
    static CivmlStatus CIVML_CDECL interpose_fn(CivmlModule* self, const char*, void*, void**) {
        ++of(self)->hook_calls;
        return CIVML_ERR_NOT_PERMITTED;
    }

    static CivmlStatus CIVML_CDECL map_watch_fn(CivmlModule* self, CivmlMapEventFn fn, uint32_t flags) {
        FakeHost* h = of(self);
        ++h->map_watch_calls;
        if (fn == nullptr || flags != 0) {
            return CIVML_ERR_ARGUMENT;
        }
        if (h->map_watch_status == CIVML_OK) {
            if (h->map_fn != nullptr) {
                return CIVML_ERR_CONFLICT;   // one handler a module
            }
            h->map_fn = fn;
        }
        return h->map_watch_status;
    }
    static CivmlStatus CIVML_CDECL map_state_fn(CivmlModule* self, CivmlMapState* out) {
        FakeHost* h = of(self);
        ++h->map_state_calls;
        if (out == nullptr || out->struct_size < sizeof(CivmlMapState)) {
            return CIVML_ERR_ARGUMENT;
        }
        if (h->map_state_status != CIVML_OK) {
            return h->map_state_status;
        }
        out->watch = h->map_watch_state;
        out->origin = h->map_last_origin;
        out->game = h->map_game;
        out->new_maps = h->map_new_maps;
        out->loads = h->map_loads;
        out->resets = h->map_resets;
        out->missed = h->map_missed;
        return CIVML_OK;
    }

    static bool data_shape_ok(uintptr_t at, uint32_t length) {
        return at != 0 && (length == 1 || length == 2 || length == 4) && at % length == 0;
    }
    static CivmlStatus CIVML_CDECL data_claim_fn(CivmlModule* self, void* address, uint32_t length) {
        FakeHost* h = of(self);
        ++h->data_claim_calls;
        const uintptr_t at = reinterpret_cast<uintptr_t>(address);
        if (!data_shape_ok(at, length)) {
            return CIVML_ERR_ARGUMENT;
        }
        if (h->data_claim_status != CIVML_OK) {
            return h->data_claim_status;
        }
        for (uint32_t i = 0; i < h->data_claim_count; ++i) {
            if (at < h->data_claims[i].begin + h->data_claims[i].length && h->data_claims[i].begin < at + length) {
                return CIVML_ERR_CONFLICT;
            }
        }
        if (h->data_claim_count == kMaxClaims) {
            return CIVML_ERR_LIMIT;
        }
        h->data_claims[h->data_claim_count++] = DataRange{at, length};
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL data_write_fn(CivmlModule* self, void* address, const void* expected, const void* value, uint32_t length) {
        FakeHost* h = of(self);
        ++h->data_write_calls;
        const uintptr_t at = reinterpret_cast<uintptr_t>(address);
        if (expected == nullptr || value == nullptr || !data_shape_ok(at, length)) {
            return CIVML_ERR_ARGUMENT;
        }
        const CivmlStatus say = h->data_write_calls == h->data_write_fail_call ? h->data_write_fail_status : h->data_write_status;
        if (say != CIVML_OK) {
            return say;
        }
        const uintptr_t exe = reinterpret_cast<uintptr_t>(h->exe_base);
        bool allowed = exe == 0 || at < exe || at - exe >= h->exe_image_size;
        for (uint32_t i = 0; i < h->data_claim_count && !allowed; ++i) {
            allowed = at >= h->data_claims[i].begin && at + length <= h->data_claims[i].begin + h->data_claims[i].length;
        }
        if (!allowed) {
            return CIVML_ERR_NOT_PERMITTED;
        }
        if (memcmp(address, expected, length) != 0) {
            return CIVML_ERR_MISMATCH;
        }
        memcpy(address, value, length);
        return CIVML_OK;
    }

    static CivmlStatus CIVML_CDECL disable_fn(CivmlModule* self, const char* reason) {
        FakeHost* h = of(self);
        ++h->disable_calls;
        strncpy(h->disable_reason, reason != nullptr ? reason : "", sizeof h->disable_reason - 1);
        return h->disable_status;
    }
};

#endif  // CIVML_FIXKIT_FAKEHOST_H
