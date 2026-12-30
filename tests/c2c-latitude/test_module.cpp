// tests/c2c-latitude/test_module.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the Caveman2Cosmos latitude adapter's module
//          (adapters/c2c/latitude/module.cpp) against a fake loader, with the real compiled-in signature table and the
//          real library. What is proved: the descriptor (gamestate, derived, the pdb-map, session-gate and mod-adapter needs, no
//          mod scope, ABI 1.6); the module asks the map for exactly the names of its request list, verifies the PDB-symbol site
//          and places the one detour (CIVML_SITE_PDB_SYMBOL, the table's window at distance 0 from the symbol), whatever the mod
//          DLL's identity is, logs `coverage=read|unread` as context only, registers with the loader's map watch and announces
//          `latitude-rows/1`; each stand-down of the verified plan (`no-pdb-map`, `symbol-not-found`, `offset-miss`,
//          `type-mismatch` and the refusals that are none of those) registers nothing; the row is read at the offset and type the
//          map gives; and the session gate's verdict is followed through the detour's replacement function: inert at a new map or
//          a load reads nothing and every row passes through to the original (stock latitudes), active answers the
//          band on the signed-minutes formula. The field offset is synthetic.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "adapters/c2c/latitude/builds.h"
#include "lib/latitude/latitude.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "tests/fixkit/fakehost.h"
#include "tests/latitude/fake_bridge.h"
#include "vendor/loader/sdk/civml_thiscall.h"
#include "vendor/loader/tests/native/testkit.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

using namespace civ4cef;

namespace {

typedef int32_t(CIVML_THISCALL* MinutesFn)(void* plot);

// The fake exe's originals and the fake latitude function: the "original" the pass-through reaches.
uint32_t g_original_calls = 0;
constexpr int32_t kOriginalAnswer = 777;
int32_t CIVML_THISCALL fake_original_minutes(void*) {
    ++g_original_calls;
    return kOriginalAnswer;
}

// The stored bytes of a GUID text, by the Windows GUID structure's fields (a different route from the adapter's).
struct WinGuid {
    uint32_t d1;
    uint16_t d2;
    uint16_t d3;
    uint8_t  d4[8];
};
static_assert(sizeof(WinGuid) == 16, "the GUID structure has no padding");

void stored_bytes(const char* text, uint8_t out[16]) {
    unsigned d1 = 0, d2 = 0, d3 = 0, b[8] = {};
    const int n = sscanf(text, "%8x-%4x-%4x-%2x%2x-%2x%2x%2x%2x%2x%2x", &d1, &d2, &d3, &b[0], &b[1], &b[2], &b[3], &b[4], &b[5], &b[6], &b[7]);
    TK_CHECK_EQ(n, 11);
    WinGuid g = {};
    g.d1 = d1;
    g.d2 = static_cast<uint16_t>(d2);
    g.d3 = static_cast<uint16_t>(d3);
    for (unsigned i = 0; i < 8; ++i) {
        g.d4[i] = static_cast<uint8_t>(b[i]);
    }
    memcpy(out, &g, 16);
}

constexpr const char* kC2cGuid = "54ACA6CD-5547-4BD9-B332-2C9C23D82EEC";

// What the module asks the user's map for, written out here (the request list is compared with them below).
constexpr const char* kSymbol = "?getLatitudeMinutes@CvPlot@@QBEHXZ";
constexpr const char* kRowMember = "CvPlot::m_iY";
constexpr const char* kWindowLabel = "c2c-r11687-6af40fb9";
// Two synthetic member offsets: the fake map's, not any build's. Two, so that an offset compiled into the module fails.
constexpr uint32_t kRowOffset = 40;
constexpr uint32_t kOtherRowOffset = 74;

// The loader's side of the fake HostApi: the identity the DLL has, the detour record, the capability
// and the Python bridge's scripted answers.
struct C2cHost : FakeHost {
    ScriptedGame game;
    uint8_t      guid[16] = {};
    uint32_t     age = 1;
    char        capability[64] = {};
    uint32_t    capability_sets = 0;
    CivmlStatus identity_status = CIVML_OK;
    CivmlStatus capability_status = CIVML_OK;   // what capability_set answers
    // What the fake map's `field_info` answers, and what the module asked for.
    CivmlStatus field_status = CIVML_OK;
    uint32_t    field_offset = kRowOffset;
    uint32_t    field_size = 2;
    uint32_t    field_kind = CIVML_TYPE_INT;
    uint32_t    field_elem_kind = CIVML_TYPE_INT;   // what an array's element is
    uint32_t    field_flags = CIVML_TYPE_F_SIGNED;
    uint32_t    field_calls = 0;
    char        field_name[64] = {};

    C2cHost() {
        stored_bytes(kC2cGuid, guid);
        api.moddll_identity = &C2cHost::identity_fn;
        api.capability_set = &C2cHost::set_fn;
        api.capability_withdraw = &C2cHost::withdraw_fn;
        api.mapscript_call = &C2cHost::call_fn;
        api.map_info = &C2cHost::info_fn;
        api.session_gate = &C2cHost::gate_fn;
        api.field_info = &C2cHost::field_fn;
        mod_kind = CIVML_MOD_FOLDER;   // the mod this adapter is for: Caveman2Cosmos (CEF-003 item 5); the gate tests set others
        mod_name = "Caveman2Cosmos";
        detour_status = CIVML_OK;
        game.declare(0, 63);
        g_original_calls = 0;
    }

    static C2cHost* of(CivmlModule* m) { return static_cast<C2cHost*>(reinterpret_cast<FakeHost*>(m)); }

    // What the loader does when everything is in place: hand the originals back.
    void settle() {
        if (detour_calls > 0 && detour_originals[0] != nullptr) {
            *detour_originals[0] = reinterpret_cast<void*>(fake_original_minutes);
        }
    }
    // The exe's three map calls as the loader's map watch delivers them to the registered handler (fakehost.h map_event).
    void exe_init(void* data) {
        map_event(CIVML_MAP_EV_INIT_BEGIN, data != nullptr);
        map_event(CIVML_MAP_EV_INIT_END, data != nullptr);
    }
    void exe_reset(void* data) { map_event(CIVML_MAP_EV_RESET, data != nullptr); }
    void exe_setup() { map_event(CIVML_MAP_EV_READY); }
    // The detour's replacement the module handed the loader, called with a fake plot whose row is `row`.
    int32_t ask(int16_t row) {
        uint8_t plot[256] = {};
        memcpy(plot + field_offset, &row, sizeof row);
        return reinterpret_cast<MinutesFn>(detour_replacements[0])(plot);
    }

    static CivmlStatus CIVML_CDECL field_fn(CivmlModule* self, const char* name, CivmlFieldInfo* out) {
        C2cHost* h = of(self);
        ++h->field_calls;
        strncpy(h->field_name, name, sizeof h->field_name - 1);
        if (h->field_status != CIVML_OK) {
            return h->field_status;
        }
        out->offset = h->field_offset;
        out->type.kind = h->field_kind;
        out->type.flags = h->field_flags;
        out->type.size = h->field_size;
        out->type.elem_size = h->field_size;
        out->type.elem_kind = h->field_kind == CIVML_TYPE_ARRAY ? h->field_elem_kind : h->field_kind;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL identity_fn(CivmlModule* self, CivmlModDllIdentity* out) {
        C2cHost* h = of(self);
        if (h->identity_status != CIVML_OK) {
            return h->identity_status;
        }
        memcpy(out->guid, h->guid, 16);
        out->age = h->age;
        out->identified = 1;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL set_fn(CivmlModule* self, const char* id, uint32_t flags, int32_t) {
        C2cHost* h = of(self);
        ++h->capability_sets;
        if (flags != 0 || h->capability_status != CIVML_OK) {
            return flags != 0 ? CIVML_ERR_ARGUMENT : h->capability_status;
        }
        strncpy(h->capability, id, sizeof h->capability - 1);
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL withdraw_fn(CivmlModule* self, const char*) {
        of(self)->capability[0] = '\0';
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL call_fn(CivmlModule* self, const char* fn, int32_t* r) {
        int32_t out = 0;
        const CivmlStatus s = ScriptedGame::call_fn(&of(self)->game, fn, &out);
        *r = out;
        return s;
    }
    static CivmlStatus CIVML_CDECL gate_fn(CivmlModule* self, uint32_t* verdict, uint32_t*) {
        return ScriptedGame::gate_fn(&of(self)->game, verdict);
    }
    static CivmlStatus CIVML_CDECL info_fn(CivmlModule* self, CivmlMapInfo* out) {
        return ScriptedGame::map_info_fn(&of(self)->game, out);
    }
};

// ---------------------------------------------------------------- the descriptor

// The loader's `gamedll-ready` delivery to a module that survived the plan commit (the capability is announced there).
CivmlStatus deliver_ready(C2cHost& h) {
    CivmlPhaseInfo info = {};
    info.struct_size = sizeof info;
    info.phase = CIVML_PHASE_GAMEDLL_READY;
    info.context = CIVML_CTX_C;
    return module_on_phase(h.handle(), &info);
}

void test_the_descriptor() {
    const CivmlModuleDescriptor* d = module_describe();
    TK_CHECK(d != nullptr);
    TK_CHECK(strcmp(d->name, "c2c-latitude") == 0);
    TK_CHECK_EQ(d->struct_size, static_cast<uint32_t>(sizeof(CivmlModuleDescriptor)));
    TK_CHECK_EQ(d->abi_required, 0x00010006u);   // ABI 1.6 (pdbgate::kAbiRequired: `field_info`), spelled out
    TK_CHECK(d->mod_scope == nullptr);           // no scope: exclusive with CIVML_NEEDS_MOD_ADAPTER
    TK_CHECK_EQ(d->target_kind, CIVML_TARGET_MOD_DLL);
    TK_CHECK_EQ(d->effect, CIVML_EFFECT_GAMESTATE);   // CEF-002: it changes a rule
    TK_CHECK_EQ(d->state, CIVML_STATE_DERIVED);
    // CEF-002 item 3 and CEF-003 item 1.
    TK_CHECK_EQ(d->needs, CIVML_NEEDS_GAMEDLL_READY | CIVML_NEEDS_PDB_MAP | CIVML_NEEDS_SESSION_GATE | CIVML_NEEDS_MOD_ADAPTER);
}

// ---------------------------------------------------------------- the module

void test_the_module_places_the_one_pdb_detour_and_announces() {
    C2cHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.field_calls, 1u);
    TK_CHECK(strcmp(h.field_name, kRowMember) == 0);
    // The site is verified once, read-only, and the same site is registered.
    TK_CHECK_EQ(h.verify_calls, 1u);
    TK_CHECK_EQ(h.detour_calls, 1u);
    const CivmlSite* both[2] = {&h.verified_sites[0], &h.detour_sites[0]};
    for (const CivmlSite* site : both) {
        TK_CHECK_EQ(site->kind, CIVML_SITE_PDB_SYMBOL);
        TK_CHECK_EQ(site->image, CIVML_IMAGE_MOD_DLL);
        TK_CHECK_EQ(site->offset, 0u);
        TK_CHECK(site->symbol != nullptr && strcmp(site->symbol, kSymbol) == 0);
    }
    TK_CHECK_EQ(h.map_watch_calls, 1u);
    // Nothing is announced before the loader has committed the plan; the capability comes with `gamedll-ready`, which only a
    // module that survived the commit receives.
    TK_CHECK_EQ(h.capability_sets, 0u);
    TK_CHECK_EQ(h.capability[0], '\0');
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);
    TK_CHECK_EQ(h.capability_sets, 1u);
    TK_CHECK(strcmp(h.capability, "latitude-rows/1") == 0);
    TK_CHECK(h.logged("coverage=read"));   // the shipped read build (log context)
    module_shutdown(h.handle());
    TK_CHECK_EQ(h.capability[0], '\0');
}

// The window the module passes is the committed one, moved to distance 0 from the symbol (the PDB-site rule). Checked at the
// verify call, while the module's own copy is alive.
struct WindowSeen {
    CivmlWindow window;
    uint32_t    calls;
};
WindowSeen g_seen = {};
CivmlStatus CIVML_CDECL seeing_verify(CivmlModule*, const CivmlSite* site, void** address) {
    g_seen.window = *site->window;
    ++g_seen.calls;
    *address = nullptr;
    return CIVML_OK;
}
void test_the_window_is_the_committed_one_at_the_symbol() {
    C2cHost h;
    g_seen = {};
    h.api.site_verify = &seeing_verify;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(g_seen.calls, 1u);
    const CivmlWindow* table = civml_sig_find(kWindowLabel, "latitude-minutes");
    TK_CHECK(table != nullptr);
    TK_CHECK_EQ(g_seen.window.rva, 0u);
    TK_CHECK_EQ(g_seen.window.length, table->length);
    TK_CHECK(g_seen.window.mask == table->mask);
    TK_CHECK_EQ(memcmp(g_seen.window.sha256, table->sha256, sizeof table->sha256), 0);
}

// The request list holds exactly the names the module asks the map for: the symbol and the member, no more.
void test_the_request_list_names_what_the_module_asks_for() {
    FILE* f = fopen("adapters/c2c/latitude/c2c-latitude.pdb-requests.txt", "r");
    TK_CHECK(f != nullptr);
    if (f == nullptr) {
        return;
    }
    char want_field[96];
    snprintf(want_field, sizeof want_field, "field %s", kRowMember);
    char line[256];
    uint32_t symbols = 0, fields = 0, others = 0;
    while (fgets(line, sizeof line, f) != nullptr) {
        line[strcspn(line, "\r\n")] = '\0';
        if (line[0] == '\0' || line[0] == '#') {
            continue;
        }
        if (strcmp(line, kSymbol) == 0) {
            ++symbols;
        } else if (strcmp(line, want_field) == 0) {
            ++fields;
        } else {
            ++others;
        }
    }
    fclose(f);
    TK_CHECK_EQ(symbols, 1u);
    TK_CHECK_EQ(fields, 1u);
    TK_CHECK_EQ(others, 0u);
}

// ---------------------------------------------------------------- the verified plan (CEF-003 item 5)

void check_refused(C2cHost& h, const char* reason);

// A stand-down of the plan: nothing is registered, and the one WARN line names the reason, what was asked for and the marker
// `notice=fix-not-applied`.
void check_stood_down(C2cHost& h, const char* reason, const char* what) {
    check_refused(h, reason);
    TK_CHECK_EQ(h.detour_calls + h.hook_calls, 0u);
    char line[160];
    snprintf(line, sizeof line, "disabling reason=%s detail=%s", reason, what);
    TK_CHECK(h.logged(line));
    TK_CHECK(h.logged("notice=fix-not-applied"));
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);
    TK_CHECK_EQ(h.capability_sets, 0u);
}

void test_no_pdb_map_stands_the_adapter_down() {
    const CivmlStatus none[2] = {CIVML_ERR_NO_PDB_MAP, CIVML_ERR_PDB_AGE};
    for (CivmlStatus st : none) {
        C2cHost h;
        h.field_status = st;
        check_stood_down(h, "no-pdb-map", kRowMember);
        TK_CHECK_EQ(h.verify_calls, 0u);
    }
}

void test_a_missing_entry_stands_the_adapter_down() {
    C2cHost member;
    member.field_status = CIVML_ERR_NOT_FOUND;
    check_stood_down(member, "symbol-not-found", kRowMember);
    C2cHost symbol;
    symbol.verify_status = CIVML_ERR_NOT_FOUND;
    check_stood_down(symbol, "symbol-not-found", kSymbol);
}

void test_a_window_that_does_not_verify_stands_the_adapter_down() {
    C2cHost h;
    h.verify_status = CIVML_ERR_MISMATCH;
    check_stood_down(h, "offset-miss", kSymbol);
}

void test_a_member_of_another_type_stands_the_adapter_down() {
    C2cHost wide;
    wide.field_size = 4;
    check_stood_down(wide, "type-mismatch", kRowMember);
    C2cHost unsigned_;
    unsigned_.field_flags = 0;
    check_stood_down(unsigned_, "type-mismatch", kRowMember);
    C2cHost real;
    real.field_kind = CIVML_TYPE_FLOAT;
    check_stood_down(real, "type-mismatch", kRowMember);
    C2cHost array;   // an array of 16-bit integers is not the row either
    array.field_kind = CIVML_TYPE_ARRAY;
    check_stood_down(array, "type-mismatch", kRowMember);
}

void test_any_other_refusal_of_the_plan_stands_the_adapter_down() {
    C2cHost absent;
    absent.api.field_info = nullptr;
    check_stood_down(absent, "field-info-absent", kRowMember);
    C2cHost older;   // a table that ends before `field_info`: what lies past its end is never called
    older.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, field_info));
    check_stood_down(older, "field-info-absent", kRowMember);
    TK_CHECK_EQ(older.field_calls, 0u);
    C2cHost phase;
    phase.field_status = CIVML_ERR_PHASE;
    check_stood_down(phase, "field-refused", kRowMember);
    TK_CHECK(phase.logged("status=3"));
    C2cHost site;
    site.verify_status = CIVML_ERR_NOT_PERMITTED;
    check_stood_down(site, "site-refused", kSymbol);
}

void test_a_table_without_the_session_gate_is_refused_before_anything_is_placed() {
    C2cHost h;
    h.drop_functions_from(offsetof(CivmlHostApi, session_gate));   // a core without `session_gate` and what follows: the bridge, no gate
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "python-bridge-absent") == 0);
    TK_CHECK_EQ(h.detour_calls + h.map_watch_calls + h.capability_sets, 0u);
    C2cHost n;
    n.api.session_gate = nullptr;
    TK_CHECK_EQ(module_init(n.handle(), &n.api), CIVML_OK);
    TK_CHECK(strcmp(n.disable_reason, "python-bridge-absent") == 0);
    TK_CHECK_EQ(n.detour_calls + n.map_watch_calls + n.capability_sets, 0u);
}

// ---------------------------------------------------------------- the disable paths (CEF-003 item 5 carry list)

// A refused module has placed nothing: no detour, no map-watch registration, no capability, one WARN line, one disable request.
void check_refused(C2cHost& h, const char* reason) {
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);   // the request was accepted by the fake loader
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, reason) == 0);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
    TK_CHECK_EQ(h.capability_sets, 0u);
    TK_CHECK_EQ(h.capability[0], '\0');
    TK_CHECK_EQ(h.map_watch_calls, 0u);
}

// No identity gates anything (owner, 2026-12-08: "It attempts to load if it's configured. Period."): a build the pair was not read
// on, one bit off, another age, an identity the loader cannot read and a table without the identity function all place the detour and
// announce, and differ only in the log context, `coverage=unread`.
void check_attempts_unread(C2cHost& h) {
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.detour_calls, 1u);
    TK_CHECK_EQ(h.map_watch_calls, 1u);
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);
    TK_CHECK(strcmp(h.capability, "latitude-rows/1") == 0);
    TK_CHECK(h.logged("coverage=unread"));
    TK_CHECK(!h.logged("coverage=read"));
    module_shutdown(h.handle());
}

void test_an_unread_build_is_attempted_and_logged_unread() {
    C2cHost age;
    age.age = 2;   // the read identity at another age
    check_attempts_unread(age);
    C2cHost bit;
    bit.guid[0] ^= 0x10;   // one bit of the stored GUID
    check_attempts_unread(bit);
    C2cHost other;
    stored_bytes("BBA3A4C9-FCBA-48CB-ABB6-5949D7A2F74F", other.guid);   // the latest tested build: not in the read list
    check_attempts_unread(other);
    C2cHost unreadable;
    unreadable.identity_status = CIVML_ERR_NOT_FOUND;
    check_attempts_unread(unreadable);
}

// A table without the identity function (null) still attempts the site. A struct cut before the field has neither `mod_folder` nor a
// disable function, so the module cannot read the active mod (fail closed), cannot say why, and only places nothing.
void test_a_table_without_the_identity_function_still_attempts_the_site() {
    C2cHost nul;
    nul.api.moddll_identity = nullptr;
    check_attempts_unread(nul);
    C2cHost shortened;
    shortened.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, moddll_identity));
    TK_CHECK(module_init(shortened.handle(), &shortened.api) != CIVML_OK);
    TK_CHECK_EQ(shortened.detour_calls + shortened.map_watch_calls + shortened.capability_sets, 0u);
}

void test_a_refused_detour_disables_and_places_nothing_else() {
    // The loader's immediate refusal of the registration itself (a bad argument, a module that is not an adapter, a phase): the
    // module has interposed nothing yet.
    const CivmlStatus answers[3] = {CIVML_ERR_NOT_FOUND, CIVML_ERR_MISMATCH, CIVML_ERR_NOT_PERMITTED};
    for (CivmlStatus a : answers) {
        C2cHost h;
        h.detour_status = a;
        check_refused(h, "detour-refused");
        TK_CHECK_EQ(h.detour_calls, 1u);
    }
}

// A refused capability at `gamedll-ready` disables the module with one request; other phases announce nothing.
void test_the_capability_is_announced_only_at_gamedll_ready_and_a_refusal_disables() {
    C2cHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    CivmlPhaseInfo other = {};
    other.struct_size = sizeof other;
    other.phase = CIVML_PHASE_PYTHON_READY;
    TK_CHECK_EQ(module_on_phase(h.handle(), &other), CIVML_OK);
    TK_CHECK_EQ(h.capability_sets, 0u);
    h.capability_status = CIVML_ERR_CONFLICT;
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);   // the disable request was accepted by the fake loader
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "capability-refused") == 0);
    TK_CHECK_EQ(h.capability[0], '\0');
}

void test_a_refused_map_watch_registration_disables_and_announces_nothing() {
    C2cHost h;
    h.map_watch_status = CIVML_ERR_PHASE;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_ERR_PHASE);   // the detour is registered by then: only a failure keeps it out
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK(strcmp(h.disable_reason, "map-watch-refused") == 0);
    TK_CHECK(h.logged("status=3"));
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);   // a module that stood down announces nothing at gamedll-ready either
    TK_CHECK_EQ(h.capability_sets, 0u);   // nothing announced for a module that does not run
    TK_CHECK_EQ(h.capability[0], '\0');
    TK_CHECK_EQ(h.detour_calls, 1u);      // registered; the loader never applies it, since module_init failed
}

// The watch not ON at gamedll-ready: the capability is withheld with one WARN line and the module stays loaded (no disable), and
// every row passes through to the original.
void test_a_watch_that_is_not_on_withholds_the_capability_and_passes_through() {
    C2cHost h;
    h.map_watch_state = CIVML_MAPWATCH_UNAVAILABLE;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.capability_sets, 0u);
    TK_CHECK(h.logged("latitude-rows map-watch=unavailable capability=withheld treated=pass-through"));
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK_EQ(h.game.calls(), 0u);
    module_shutdown(h.handle());
}

void test_an_absent_python_bridge_is_refused_before_anything_is_placed() {
    C2cHost old;
    old.drop_functions_from(offsetof(CivmlHostApi, capability_set));   // a core without `capability_set` and what follows: no bridge at all
    check_refused(old, "python-bridge-absent");
    TK_CHECK_EQ(old.detour_calls, 0u);
    // Each function the adapter needs, missing in turn from an otherwise complete table.
    for (uint32_t which = 0; which < 7; ++which) {
        C2cHost h;
        switch (which) {
        case 0: h.api.map_watch = nullptr; break;
        case 1: h.api.capability_set = nullptr; break;
        case 2: h.api.capability_withdraw = nullptr; break;
        case 3: h.api.mapscript_call = nullptr; break;
        case 4: h.api.map_info = nullptr; break;
        case 5: h.api.map_state = nullptr; break;
        default: h.api.session_gate = nullptr; break;
        }
        check_refused(h, "python-bridge-absent");
        TK_CHECK_EQ(h.detour_calls, 0u);
    }
}

// ---------------------------------------------------------------- the active mod (SDK-001 11.8, SDK-004 item 4, CEF-003 item 5)

// Only Caveman2Cosmos is supported (the sidecar's `mods`): on any other mod, on the unmodded game and on an active mod the host cannot
// name, the adapter applies nothing and asks to be disabled with `mod-not-supported`, before it registers or reads anything else.
void check_mod_refused(C2cHost& h, const char* said) {
    check_refused(h, "mod-not-supported");
    TK_CHECK_EQ(h.mod_folder_calls, 1u);
    TK_CHECK(h.logged(said));
    TK_CHECK_EQ(h.detour_calls + h.hook_calls, 0u);
    TK_CHECK_EQ(h.host_info_calls + h.option_reads + h.export_calls + h.verify_calls, 0u);
}

void test_the_matching_mod_behaves_as_before() {
    C2cHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.mod_folder_calls, 1u);
    TK_CHECK_EQ(h.disable_calls, 0u);
    TK_CHECK_EQ(h.detour_calls, 1u);
    TK_CHECK_EQ(h.map_watch_calls, 1u);
    C2cHost lower;
    lower.mod_name = "caveman2cosmos";   // a folder name compares without regard to case
    TK_CHECK_EQ(module_init(lower.handle(), &lower.api), CIVML_OK);
    TK_CHECK_EQ(lower.disable_calls, 0u);
    TK_CHECK_EQ(lower.detour_calls, 1u);
}

void test_another_mod_stands_the_adapter_down() {
    C2cHost h;
    h.mod_name = "Other";
    check_mod_refused(h, "active-mod=folder name=Other");
    C2cHost near;
    near.mod_name = "Caveman2Cosmos2";   // a longer name is another mod
    check_mod_refused(near, "active-mod=folder name=Caveman2Cosmos2");
    C2cHost prefix;
    prefix.mod_name = "Caveman2Cosmo";
    check_mod_refused(prefix, "active-mod=folder name=Caveman2Cosmo");
}

void test_the_unmodded_game_stands_the_adapter_down() {
    C2cHost h;
    h.mod_kind = CIVML_MOD_BASE;
    h.mod_name = "base";
    check_mod_refused(h, "active-mod=base");
}

void test_an_unknown_active_mod_stands_the_adapter_down() {
    C2cHost h;
    h.mod_kind = CIVML_MOD_UNKNOWN;
    h.mod_name = "";
    check_mod_refused(h, "active-mod=unknown");
    C2cHost odd;   // a kind the SDK does not define reads as not supported too
    odd.mod_kind = 7;
    check_mod_refused(odd, "active-mod=unreadable");
    C2cHost named;   // an unknown that carries a matching name is still unknown
    named.mod_kind = CIVML_MOD_UNKNOWN;
    named.mod_name = "Caveman2Cosmos";
    check_mod_refused(named, "active-mod=unknown");
}

void test_an_unreadable_report_stands_the_adapter_down() {
    C2cHost failed;
    failed.mod_status = CIVML_ERR_PHASE;   // the call is refused: both outputs are unknown and ""
    check_mod_refused(failed, "active-mod=unreadable status=");
    C2cHost nul;
    nul.api.mod_folder = nullptr;
    check_refused(nul, "mod-not-supported");
    TK_CHECK_EQ(nul.detour_calls, 0u);
    C2cHost shorter;   // a table of ABI 1.0 (76 bytes) has no mod_folder: fail closed, and it can still ask to be disabled
    shorter.api.struct_size = static_cast<uint32_t>(offsetof(CivmlHostApi, mod_folder));
    check_refused(shorter, "mod-not-supported");
    TK_CHECK_EQ(shorter.mod_folder_calls, 0u);
    TK_CHECK_EQ(shorter.detour_calls, 0u);
}

void test_the_mod_is_checked_before_anything_else() {
    C2cHost h;   // another mod and no bridge: the reason is the mod, and nothing else was looked at
    h.mod_name = "Other";
    h.drop_functions_from(offsetof(CivmlHostApi, capability_set));
    check_mod_refused(h, "active-mod=folder name=Other");
}

void test_a_stood_down_adapter_announces_nothing_at_gamedll_ready() {
    C2cHost h;   // `gamedll-ready` can be delivered before the loader settles the request: the adapter placed nothing and says nothing
    h.mod_name = "Other";
    check_mod_refused(h, "active-mod=folder name=Other");
    TK_CHECK_EQ(deliver_ready(h), CIVML_OK);
    TK_CHECK_EQ(h.capability_sets, 0u);
    TK_CHECK_EQ(h.capability[0], '\0');
    TK_CHECK_EQ(h.disable_calls, 1u);
    TK_CHECK_EQ(h.lines_at(CIVML_LOG_WARN), 1u);
}

// ---------------------------------------------------------------- the session gate (FIX-002 item 8)

void test_an_active_verdict_answers_the_band_on_the_signed_minutes_formula() {
    C2cHost h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    TK_CHECK_EQ(h.ask(10), kOriginalAnswer);   // before any game start: whole grid, the original answers
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    g_original_calls = 0;
    TK_CHECK_EQ(h.ask(0), -5400);   // the band's bottom row: -90 degrees in minutes
    TK_CHECK_EQ(h.ask(63), 5400);   // the band's top row: +90 degrees (hand-worked; tests/latitude/golden.inc agrees)
    TK_CHECK_EQ(h.ask(31), -86);    // pos 31 of 64 rows over 180 degrees
    TK_CHECK_EQ(g_original_calls, 0u);
    TK_CHECK_EQ(h.game.gate_calls, 1u);   // the detour does not ask
    module_shutdown(h.handle());
}

void test_an_inert_verdict_passes_every_row_through_to_the_original_and_reads_nothing() {
    C2cHost h;
    h.game.gate_verdict = CIVML_GATE_INERT;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    h.exe_init(nullptr);   // a new map of a network game
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 1u);
    TK_CHECK_EQ(h.game.calls(), 0u);   // no map_info, no row function
    TK_CHECK(!latitude::process_core().cache.has_band);
    g_original_calls = 0;
    uint32_t asked = 0;
    for (int32_t row = -3; row < 140; ++row) {
        TK_CHECK_EQ(h.ask(static_cast<int16_t>(row)), kOriginalAnswer);   // stock latitudes
        ++asked;
    }
    TK_CHECK_EQ(g_original_calls, asked);
    int init_data = 0;
    h.exe_reset(&init_data);   // a warm load of a network game (the teardown, then the load's setupGraphical): the same
    h.exe_setup();
    TK_CHECK_EQ(h.game.gate_calls, 2u);
    TK_CHECK_EQ(h.game.calls(), 0u);
    TK_CHECK_EQ(h.ask(31), kOriginalAnswer);
    TK_CHECK(h.logged("latitude-rows inert origin=new-map"));
    TK_CHECK(h.logged("latitude-rows inert origin=load"));
    module_shutdown(h.handle());
}

// A cold load (launched straight into Load Game): the exe's first map call is the load's setupGraphical, with no init
// and no reset before it. Active: the band is read and served. Network (inert): asked, nothing read, stock answers, and
// the inert line logged.
void test_a_cold_load_asks_the_gate_at_its_setup_graphical() {
    {
        C2cHost h;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_setup();
        TK_CHECK_EQ(h.game.gate_calls, 1u);
        TK_CHECK(h.game.info_calls >= 1u);
        TK_CHECK(h.logged("latitude-rows read origin=load outcome=band rows=0..63"));
        g_original_calls = 0;
        TK_CHECK_EQ(h.ask(31), -86);
        TK_CHECK_EQ(g_original_calls, 0u);
        module_shutdown(h.handle());
    }
    {
        C2cHost h;
        h.game.gate_verdict = CIVML_GATE_INERT;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_setup();
        TK_CHECK_EQ(h.game.gate_calls, 1u);
        TK_CHECK_EQ(h.game.calls(), 0u);   // no map_info, no row function
        TK_CHECK(h.logged("latitude-rows inert origin=load pending-lookups=0"));
        TK_CHECK(!h.logged("read origin=load"));
        g_original_calls = 0;
        TK_CHECK_EQ(h.ask(0), kOriginalAnswer);   // stock latitudes
        TK_CHECK_EQ(h.ask(31), kOriginalAnswer);
        TK_CHECK_EQ(h.ask(63), kOriginalAnswer);
        TK_CHECK_EQ(g_original_calls, 3u);
        module_shutdown(h.handle());
    }
}

void test_a_gate_error_is_inert_and_a_new_game_gets_its_own_verdict() {
    C2cHost h;
    h.game.gate_status = CIVML_ERR_LOADER_LOCK;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    h.settle();
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK_EQ(h.game.calls(), 0u);
    TK_CHECK_EQ(h.ask(31), kOriginalAnswer);
    h.game.gate_status = CIVML_OK;   // the next game
    h.exe_init(nullptr);
    h.exe_setup();
    TK_CHECK(latitude::process_core().cache.has_band);
    TK_CHECK(h.ask(31) != kOriginalAnswer);
    h.game.gate_verdict = CIVML_GATE_INERT;   // and the next one is a network game
    h.exe_init(nullptr);
    TK_CHECK_EQ(h.ask(31), kOriginalAnswer);
    module_shutdown(h.handle());
}

// ---------------------------------------------------------------- toroidal and tilted maps, forgetting the last game

// Every row from before the band to past the grid answers the original's value, and the original was asked each time.
void check_every_row_passes_through(C2cHost& h) {
    g_original_calls = 0;
    uint32_t asked = 0;
    for (int32_t row = -3; row < 140; ++row) {
        TK_CHECK_EQ(h.ask(static_cast<int16_t>(row)), kOriginalAnswer);
        ++asked;
    }
    TK_CHECK_EQ(g_original_calls, asked);
}

// The cache is the "whole grid" it is cleared to, in every field (a clear that forgets one field leaves a stale value).
void check_cache_is_cleared() {
    const latitude::Core& core = latitude::process_core();
    TK_CHECK(!core.cache.has_band);
    TK_CHECK_EQ(static_cast<uint32_t>(core.cache.outcome), 0u);
    TK_CHECK_EQ(core.cache.grid_width, 0);
    TK_CHECK_EQ(core.cache.grid_height, 0);
    TK_CHECK_EQ(core.cache.wrap_x, 0);
    TK_CHECK_EQ(core.cache.wrap_y, 0);
    TK_CHECK_EQ(core.cache.top_latitude, 0);
    TK_CHECK_EQ(core.cache.bottom_latitude, 0);
    TK_CHECK_EQ(core.cache.bottom_row, 0);
    TK_CHECK_EQ(core.cache.top_row, 0);
    TK_CHECK_EQ(core.pending_lookups, 0u);
    TK_CHECK(!core.active);
}

// FIX-002 item 5: a map that wraps in Y (a toroidal map wraps in X and Y, a tilted-axis map in Y alone) has no poles, so the
// rows are not even asked and the original answers every row. A map that wraps in X only keeps its band.
void test_a_toroidal_or_tilted_map_passes_every_row_through_and_asks_no_row() {
    const int32_t wraps[2][2] = {{1, 1}, {0, 1}};   // {wrap_x, wrap_y}: toroidal, tilted axis
    for (const auto& w : wraps) {
        C2cHost h;
        h.game.info.wrap_x = w[0];
        h.game.info.wrap_y = w[1];
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_init(nullptr);
        h.exe_setup();
        TK_CHECK_EQ(h.game.gate_calls, 1u);
        TK_CHECK(h.game.info_calls >= 1u);      // the map's own description was read
        TK_CHECK_EQ(h.game.bottom_calls + h.game.top_calls, 0u);   // and the rows were not
        TK_CHECK(!latitude::process_core().cache.has_band);
        TK_CHECK(latitude::process_core().cache.outcome == latitude::kWholeWrapped);
        check_every_row_passes_through(h);
        module_shutdown(h.handle());
    }
    C2cHost x;   // the control: wrapping in X alone keeps the band (and answers the signed-minutes formula)
    x.game.info.wrap_x = 1;
    TK_CHECK_EQ(module_init(x.handle(), &x.api), CIVML_OK);
    x.settle();
    x.exe_init(nullptr);
    x.exe_setup();
    TK_CHECK(latitude::process_core().cache.has_band);
    g_original_calls = 0;
    TK_CHECK_EQ(x.ask(31), -86);
    TK_CHECK_EQ(g_original_calls, 0u);
    module_shutdown(x.handle());
}

// A game after a banded one starts from "whole grid": whatever the new game is (a network game, a gate error, a start path
// that carries init data, a map with no declared rows, a map that wraps, a network load with no exe teardown before it),
// none of the last game's band, rows, latitudes or wrap flags survives, and the original answers every row.
void test_a_new_game_forgets_the_band_of_the_one_before() {
    enum Next : uint32_t {
        kInertNewMap, kGateErrorNewMap, kInertLoad, kInitWithData, kNoRowsDeclared, kWrappedMap, kInertLoadNoTeardown, kNextCount
    };
    for (uint32_t next = 0; next < kNextCount; ++next) {
        C2cHost h;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_init(nullptr);   // the game before: an active new map with a band
        h.exe_setup();
        TK_CHECK(latitude::process_core().cache.has_band);
        TK_CHECK_EQ(h.ask(31), -86);
        int init_data = 0;
        switch (next) {
        case kInertNewMap:
            h.game.gate_verdict = CIVML_GATE_INERT;
            h.exe_init(nullptr);
            check_cache_is_cleared();
            break;
        case kGateErrorNewMap:
            h.game.gate_status = CIVML_ERR_LOADER_LOCK;
            h.exe_init(nullptr);
            check_cache_is_cleared();
            break;
        case kInertLoad:
            h.game.gate_verdict = CIVML_GATE_INERT;
            h.exe_reset(&init_data);
            check_cache_is_cleared();
            break;
        case kInitWithData:
            h.exe_init(&init_data);
            check_cache_is_cleared();
            break;
        case kNoRowsDeclared:
            h.game.declare(-1, -1);
            h.exe_init(nullptr);
            break;
        case kWrappedMap:
            h.game.info.wrap_y = 1;
            h.exe_init(nullptr);
            break;
        default:   // kInertLoadNoTeardown: the next exe call is the load's setupGraphical itself
            h.game.gate_verdict = CIVML_GATE_INERT;
            break;
        }
        h.exe_setup();
        TK_CHECK(!latitude::process_core().cache.has_band);
        if (next == kInertLoadNoTeardown || next == kInertLoad || next == kInitWithData) {
            check_cache_is_cleared();
        }
        check_every_row_passes_through(h);
        module_shutdown(h.handle());
    }
}

// The row is read at the offset the map gave, as a signed 16-bit integer: every other pair of bytes holds another row.
void check_row_at_the_offset(C2cHost& h, int16_t row, int16_t decoy, int32_t expected_minutes) {
    uint8_t plot[256];
    for (size_t off = 0; off + 2 <= sizeof plot; off += 2) {
        memcpy(plot + off, &decoy, sizeof decoy);
    }
    memcpy(plot + h.field_offset, &row, sizeof row);
    TK_CHECK_EQ(reinterpret_cast<MinutesFn>(h.detour_replacements[0])(plot), expected_minutes);
}

void test_the_row_is_read_at_the_mapped_offset_and_not_at_a_neighbour() {
    const uint32_t offsets[2] = {kRowOffset, kOtherRowOffset};
    for (uint32_t offset : offsets) {
        C2cHost h;
        h.field_offset = offset;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.settle();
        h.exe_init(nullptr);   // band rows 0..63 on latitudes -90..90: minutes = row * 180 * 60 / 63 - 5400, truncated
        h.exe_setup();
        g_original_calls = 0;
        check_row_at_the_offset(h, 5, 31, -4543);    // 5*10800/63 = 857 (857.1), 857 - 5400
        check_row_at_the_offset(h, 40, 5, 1457);     // 40*10800/63 = 6857 (6857.1), 6857 - 5400: and the decoys are now the first case's row
        check_row_at_the_offset(h, 0, 63, -5400);
        check_row_at_the_offset(h, -1, 63, -5400);   // signed: a row below the band clamps to its bottom, not to its top
        TK_CHECK_EQ(g_original_calls, 0u);
        module_shutdown(h.handle());
    }
}

}  // namespace

int main() {
    TK_RUN(test_the_descriptor);
    TK_RUN(test_the_matching_mod_behaves_as_before);
    TK_RUN(test_another_mod_stands_the_adapter_down);
    TK_RUN(test_the_unmodded_game_stands_the_adapter_down);
    TK_RUN(test_an_unknown_active_mod_stands_the_adapter_down);
    TK_RUN(test_an_unreadable_report_stands_the_adapter_down);
    TK_RUN(test_the_mod_is_checked_before_anything_else);
    TK_RUN(test_a_stood_down_adapter_announces_nothing_at_gamedll_ready);
    TK_RUN(test_the_module_places_the_one_pdb_detour_and_announces);
    TK_RUN(test_the_window_is_the_committed_one_at_the_symbol);
    TK_RUN(test_the_request_list_names_what_the_module_asks_for);
    TK_RUN(test_no_pdb_map_stands_the_adapter_down);
    TK_RUN(test_a_missing_entry_stands_the_adapter_down);
    TK_RUN(test_a_window_that_does_not_verify_stands_the_adapter_down);
    TK_RUN(test_a_member_of_another_type_stands_the_adapter_down);
    TK_RUN(test_any_other_refusal_of_the_plan_stands_the_adapter_down);
    TK_RUN(test_a_table_without_the_session_gate_is_refused_before_anything_is_placed);
    TK_RUN(test_an_unread_build_is_attempted_and_logged_unread);
    TK_RUN(test_a_table_without_the_identity_function_still_attempts_the_site);
    TK_RUN(test_a_refused_detour_disables_and_places_nothing_else);
    TK_RUN(test_the_capability_is_announced_only_at_gamedll_ready_and_a_refusal_disables);
    TK_RUN(test_a_refused_map_watch_registration_disables_and_announces_nothing);
    TK_RUN(test_a_watch_that_is_not_on_withholds_the_capability_and_passes_through);
    TK_RUN(test_an_absent_python_bridge_is_refused_before_anything_is_placed);
    TK_RUN(test_an_active_verdict_answers_the_band_on_the_signed_minutes_formula);
    TK_RUN(test_an_inert_verdict_passes_every_row_through_to_the_original_and_reads_nothing);
    TK_RUN(test_a_cold_load_asks_the_gate_at_its_setup_graphical);
    TK_RUN(test_a_gate_error_is_inert_and_a_new_game_gets_its_own_verdict);
    TK_RUN(test_a_toroidal_or_tilted_map_passes_every_row_through_and_asks_no_row);
    TK_RUN(test_a_new_game_forgets_the_band_of_the_one_before);
    TK_RUN(test_the_row_is_read_at_the_mapped_offset_and_not_at_a_neighbour);
    return tk_finish();
}
