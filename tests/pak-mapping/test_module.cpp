// tests/pak-mapping/test_module.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the pak-mapping module's entry points (modules/pak-mapping/module.cpp) against
//          a fake loader and a fake exe, with the REAL compiled-in table of the seven windows of each build: the descriptor; the claim of
//          the flag byte and one 4-byte exe patch when every window verifies; nothing registered for another build, a window that does not
//          verify, a refused claim or a loader without the data calls; the function the stub calls, over a fake application object; and
//          the `not-reached` line. The pages of the fake flag byte and ini object are READ-ONLY while the module runs: only the fake
//          `data_write` (and the fake lookup, standing for the engine) opens them, so a store of the module's own crashes the test.
//          Synthetic memory, fake thunks in place of stub.cpp's; nothing of the game.
// Authors: Matt Modene (@mattmodene)

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>

#include "modules/pak-mapping/core/pak_mapping.h"
#include "modules/pak-mapping/stub.h"
#include "vendor/loader/lib/sigtable/sigtable.h"
#include "vendor/loader/sdk/civml_sdk.h"
#include "vendor/loader/tests/native/testkit.h"

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* phase);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

namespace {

using namespace civ4cef::pak_mapping;

int32_t     g_ini_value = 1;
bool        g_has_section = true;
bool        g_has_key = true;
uint8_t*    g_flag = nullptr;          // when set, the key lookup changes the byte to g_flag_during
uint8_t     g_flag_during = 0;
int         g_lookups = 0;
uint8_t*    g_data = nullptr;          // the fake ini data object, whose group the section lookup changes
uint8_t*    g_flag_page = nullptr;     // the two pages that are read-only while the module runs
uint8_t*    g_data_page = nullptr;
uint32_t    g_section_fn = 0;
uint32_t    g_key_fn = 0;

// The thunks' stand-ins: they record which address the module called.
void protect(int prot) {
    if (g_flag_page != nullptr) {
        TK_CHECK(mprotect(g_flag_page, 0x1000, prot) == 0);
        TK_CHECK(mprotect(g_data_page, 0x1000, prot) == 0);
    }
}

}  // namespace

extern "C" void civ4cef_pakmap_stub(void) {}
extern "C" uint32_t civ4cef_pakmap_section(uint32_t function, const char*, void*) {
    g_section_fn = function;
    ++g_lookups;
    protect(PROT_READ | PROT_WRITE);
    const uint32_t group = 0xCAFEu;
    memcpy(g_data + civ4cef::pak_mapping::kGroupOffset, &group, 4);
    protect(PROT_READ);
    return g_has_section ? 1u : 0u;
}
extern "C" uint32_t civ4cef_pakmap_key(uint32_t function, void*, const char*, int32_t* out) {
    g_key_fn = function;
    ++g_lookups;
    if (g_flag != nullptr) {
        protect(PROT_READ | PROT_WRITE);
        *g_flag = g_flag_during;
        protect(PROT_READ);
    }
    if (!g_has_key) {
        return 0;
    }
    *out = g_ini_value;
    return 1;
}

namespace {

constexpr uint32_t kImageSize = 0x300000u;

uint8_t* image() {
    static uint8_t* p = nullptr;
    if (p == nullptr) {
        void* m = mmap(nullptr, kImageSize, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
        TK_CHECK(m != MAP_FAILED);
        p = static_cast<uint8_t*>(m);
    }
    return p;
}
uint32_t base() { return static_cast<uint32_t>(reinterpret_cast<uintptr_t>(image())); }
void put32(uint32_t at, uint32_t v) { memcpy(image() + at, &v, 4); }

constexpr uint32_t kGroupBefore = 0x11223344u;
struct Build {
    const char* label;
    uint32_t    call_rva, store_rva, load_rva, target_rva, section_rva, key_rva;
};
const Build kSteam = {"steam-53869b61", 0x8927, 0x8c37, 0x2865d0, 0x135e0, 0x293d10, 0x293d90};
const Build kGog = {"gog-4a0c27e6", 0x84b7, 0x87c7, 0x285df0, 0x12f80, 0x293490, 0x293510};
// The flag byte and the ini data object on a page each, away from every window.
constexpr uint32_t kFlagRva = 0x1004, kAppRva = 0x2000, kDataRva = 0x3000;

struct Host {
    const char* label = "steam-53869b61";
    uint32_t    altered_rva = 0;   // the one window that does not verify (0: all verify)
    uint32_t    patches = 0;
    uint32_t    patch_address = 0;
    uint32_t    patch_length = 0;
    uint32_t    patch_value = 0;
    uint32_t    verifies = 0;
    CivmlStatus claim_status = CIVML_OK;
    CivmlStatus write_status = CIVML_OK;   // other than OK: every write is refused with it
    uint32_t    claims = 0;
    uint32_t    claim_rva = 0;
    uint32_t    claim_length = 0;
    uint32_t    writes = 0;
    uint32_t    lines = 0;
    char        line[176] = {};
    uint32_t    level = 0;
    CivmlHostApi api;

    Host() : api() {
        api.struct_size = sizeof(CivmlHostApi);
        api.abi_version = CIVML_ABI_VERSION;
        api.log = &log_fn;
        api.host_info = &info_fn;
        api.site_verify = &verify_fn;
        api.patch = &patch_fn;
        api.data_claim = &claim_fn;
        api.data_write = &write_fn;
    }
    static CivmlStatus CIVML_CDECL claim_fn(CivmlModule* m, void* address, uint32_t length) {
        Host* h = of(m);
        ++h->claims;
        h->claim_rva = static_cast<uint32_t>(static_cast<uint8_t*>(address) - image());
        h->claim_length = length;
        return h->claim_status;
    }
    static CivmlStatus CIVML_CDECL write_fn(CivmlModule* m, void* address, const void* expected, const void* value, uint32_t length) {
        Host* h = of(m);
        ++h->writes;
        if (h->write_status != CIVML_OK) {
            return h->write_status;
        }
        if (memcmp(address, expected, length) != 0) {
            return CIVML_ERR_MISMATCH;
        }
        protect(PROT_READ | PROT_WRITE);
        memcpy(address, value, length);
        protect(PROT_READ);
        return CIVML_OK;
    }
    CivmlModule* handle() { return reinterpret_cast<CivmlModule*>(this); }
    static Host* of(CivmlModule* m) { return reinterpret_cast<Host*>(m); }
    static void CIVML_CDECL log_fn(CivmlModule* m, uint32_t level, const char* text) {
        of(m)->level = level;
        ++of(m)->lines;
        strncpy(of(m)->line, text, sizeof of(m)->line - 1);
    }
    static CivmlStatus CIVML_CDECL info_fn(CivmlModule* m, CivmlHostInfo* out) {
        out->exe_base = image();
        out->exe_image_size = kImageSize;
        out->exe_build_label = of(m)->label;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL verify_fn(CivmlModule* m, const CivmlSite* site, void** address) {
        Host* h = of(m);
        ++h->verifies;
        TK_CHECK(site->image == CIVML_IMAGE_EXE && site->kind == CIVML_SITE_WINDOW && site->offset == 0);
        if (site->window->rva == h->altered_rva) {
            return CIVML_ERR_MISMATCH;
        }
        *address = image() + site->window->rva;
        return CIVML_OK;
    }
    static CivmlStatus CIVML_CDECL patch_fn(CivmlModule* m, const CivmlSite* site, const uint8_t* bytes, uint32_t length) {
        Host* h = of(m);
        ++h->patches;
        h->patch_address = site->window->rva + site->offset;
        h->patch_length = length;
        TK_CHECK(site->offset + length <= site->window->length);
        for (uint32_t i = 0; i < length; ++i) {
            TK_CHECK(site->window->mask[site->offset + i] == 0xFF);
        }
        memcpy(&h->patch_value, bytes, 4);
        return CIVML_OK;
    }
};

// The call's displacement and the two flag operands of the fake exe, and a fake application and ini object.
void build_image(const Build& b = kSteam) {
    g_flag_page = image() + (kFlagRva & ~0xFFFu);
    g_data_page = image() + kDataRva;
    protect(PROT_READ | PROT_WRITE);
    memset(image(), 0, 0x4000);
    put32(b.call_rva + kCallFieldOffset, b.target_rva - (b.call_rva + kCallFieldOffset + 4));
    put32(b.store_rva + kStoreFlagOffset, base() + kFlagRva);
    put32(b.load_rva + kLoadFlagOffset, base() + kFlagRva);
    image()[kFlagRva] = 1;
    g_data = image() + kDataRva;
    memcpy(image() + kAppRva + kDataOffset, &g_data, sizeof g_data);
    put32(kDataRva + kGroupOffset, kGroupBefore);
    protect(PROT_READ);
}

void poke(uint32_t rva, uint8_t byte) {
    protect(PROT_READ | PROT_WRITE);
    image()[rva] = byte;
    protect(PROT_READ);
}

uint32_t group() {
    uint32_t g = 0;
    memcpy(&g, image() + kDataRva + kGroupOffset, 4);
    return g;
}

void phase(Host& h, uint32_t id) {
    const CivmlPhaseInfo info = {sizeof(CivmlPhaseInfo), id, CIVML_CTX_C, 0};
    TK_CHECK_EQ(module_on_phase(h.handle(), &info), CIVML_OK);
}

void test_descriptor() {
    const CivmlModuleDescriptor* d = module_describe();
    TK_CHECK(strcmp(d->name, "pak-mapping") == 0);
    TK_CHECK_EQ(d->abi_required, (CIVML_ABI_MAJOR << 16) | 7u);
    TK_CHECK_EQ(d->needs, CIVML_NEEDS_AFTER_CODE_READY);
    TK_CHECK_EQ(d->target_kind, CIVML_TARGET_EXE);
    TK_CHECK(d->mod_scope == nullptr);
}

void test_the_table_holds_seven_windows_of_each_build() {
    uint32_t steam = 0, gog = 0;
    for (uint32_t i = 0; i < civml_sig_table_count; ++i) {
        steam += strcmp(civml_sig_table[i].build_label, kSteam.label) == 0 ? 1u : 0u;
        gog += strcmp(civml_sig_table[i].build_label, kGog.label) == 0 ? 1u : 0u;
    }
    TK_CHECK_EQ(steam, 7);
    TK_CHECK_EQ(gog, 7);
    TK_CHECK_EQ(civml_sig_table_count, 14);
}

void test_arms_and_logs_the_decision() {
    const Build* const builds[] = {&kSteam, &kGog};
    for (const Build* b : builds) {
        build_image(*b);
        Host h;
        h.label = b->label;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(h.verifies, 7);
        TK_CHECK_EQ(h.claims, 1);
        TK_CHECK_EQ(h.claim_rva, kFlagRva);
        TK_CHECK_EQ(h.claim_length, 1);
        TK_CHECK_EQ(h.patches, 1);
        TK_CHECK_EQ(h.patch_address, b->call_rva + 0x10);
        TK_CHECK_EQ(h.patch_length, 4);
        const uint32_t stub = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(&civ4cef_pakmap_stub));
        TK_CHECK_EQ(static_cast<uint32_t>(base() + b->call_rva + 0x14 + h.patch_value), stub);
        TK_CHECK_EQ(civ4cef_pakmap_target, base() + b->target_rva);

        g_ini_value = 1;
        civ4cef_pakmap_on_catalog_call(base() + kAppRva);
        TK_CHECK_EQ(g_section_fn, base() + b->section_rva);
        TK_CHECK_EQ(g_key_fn, base() + b->key_rva);
        TK_CHECK_EQ(image()[kFlagRva], 0);
        TK_CHECK_EQ(group(), kGroupBefore);
        module_shutdown(h.handle());
        build_image(*b);
        h.line[0] = '\0';
        h.writes = 0;
        civ4cef_pakmap_on_catalog_call(base() + kAppRva);
        TK_CHECK(h.line[0] == '\0');
        TK_CHECK_EQ(h.writes, 0);
        TK_CHECK_EQ(image()[kFlagRva], 1);
    }
}

// The flag is written in the one case that calls for it and in no other, and no other byte of the fake exe changes.
void test_the_write() {
    struct Row {
        const char* what;
        uint8_t     byte;
        bool        section, key;
        int32_t     value;
        int         during;    // -1, or the byte the key lookup leaves behind
        bool        null_app, null_data;
        CivmlStatus refuse;    // of every write
        uint8_t     after;
        const char* line;
    };
#define HEAD "catalog-call: byte-before="
    const CivmlStatus ok = CIVML_OK;
    const Row rows[] = {
        {"1", 1, true, true, 1, -1, false, false, ok, 0, HEAD "1 byte-after=0 section=found key=found value=1 wrote=0 reason=ini-disables group=restored"},
        {"-1", 1, true, true, -1, -1, false, false, ok, 0, HEAD "1 byte-after=0 section=found key=found value=-1 wrote=0 reason=ini-disables group=restored"},
        {"0", 1, true, true, 0, -1, false, false, ok, 1, HEAD "1 byte-after=1 section=found key=found value=0 wrote=nothing reason=ini-keeps-mapping group=restored"},
        {"no section", 1, false, true, 1, -1, false, false, ok, 1, HEAD "1 byte-after=1 section=absent key=unread value=none wrote=nothing reason=section-absent group=restored"},
        {"no key", 1, true, false, 1, -1, false, false, ok, 1, HEAD "1 byte-after=1 section=found key=absent value=none wrote=nothing reason=key-absent group=restored"},
        {"byte 0", 0, true, true, 1, -1, false, false, ok, 0, HEAD "0 byte-after=0 section=unread key=unread value=none wrote=nothing reason=unexpected-byte group=unread"},
        {"byte 255", 255, true, true, 1, -1, false, false, ok, 255, HEAD "255 byte-after=255 section=unread key=unread value=none wrote=nothing reason=unexpected-byte group=unread"},
        {"byte changes", 1, true, true, 1, 2, false, false, ok, 2, HEAD "1 byte-after=2 section=found key=found value=1 wrote=nothing reason=unexpected-byte group=restored"},
        {"null app", 1, true, true, 1, -1, true, false, ok, 1, HEAD "1 byte-after=1 section=unread key=unread value=none wrote=nothing reason=no-object group=unread"},
        {"null data", 1, true, true, 1, -1, false, true, ok, 1, HEAD "1 byte-after=1 section=unread key=unread value=none wrote=nothing reason=no-object group=unread"},
        {"writes refused", 1, true, true, 1, -1, false, false, CIVML_ERR_NOT_PERMITTED, 1,
         HEAD "1 byte-after=1 section=unread key=unread value=none wrote=nothing reason=group-refused group=probe-refused status=10"},
    };
#undef HEAD
    static uint8_t before[0x4000];
    for (const Row& r : rows) {
        build_image();
        Host h;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        h.write_status = r.refuse;
        poke(kFlagRva, r.byte);
        // Neighbours that are neither 0 nor 1: a wider or misplaced write would show.
        poke(kFlagRva - 1, 0xA5);
        poke(kFlagRva + 1, 0x5A);
        if (r.null_data) {
            memset(image() + kAppRva + kDataOffset, 0, sizeof(void*));
        }
        g_has_section = r.section;
        g_has_key = r.key;
        g_ini_value = r.value;
        g_flag = r.during < 0 ? nullptr : image() + kFlagRva;
        g_flag_during = static_cast<uint8_t>(r.during);
        g_lookups = 0;
        memcpy(before, image(), sizeof before);
        civ4cef_pakmap_on_catalog_call(r.null_app ? 0 : base() + kAppRva);
        before[kFlagRva] = r.after;
        const bool same = memcmp(before, image(), sizeof before) == 0;
        const bool line = strcmp(h.line, r.line) == 0;
        if (!same || !line) {
            printf("  row '%s': %s\n", r.what, h.line);
        }
        TK_CHECK(same);
        TK_CHECK(line);
        const bool warn = strstr(r.line, "reason=unexpected-byte") != nullptr || strstr(r.line, "reason=no-object") != nullptr ||
                          strstr(r.line, "-refused") != nullptr;
        TK_CHECK_EQ(h.level, warn ? CIVML_LOG_WARN : CIVML_LOG_INFO);
        // No lookup unless the objects are there, the byte reads 1 and the probe passed; no key lookup without the section.
        const bool asks = !r.null_app && !r.null_data && r.byte == 1 && r.refuse == CIVML_OK;
        TK_CHECK_EQ(g_lookups, !asks ? 0 : (r.section ? 2 : 1));
        module_shutdown(h.handle());
    }
    g_flag = nullptr;
    g_has_section = g_has_key = true;
    g_ini_value = 1;
}

void test_not_reached_is_logged_once() {
    build_image();
    Host h;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    const uint32_t armed = h.lines;
    phase(h, CIVML_PHASE_GAMEDLL_READY);
    TK_CHECK_EQ(h.lines, armed);
    phase(h, CIVML_PHASE_PYTHON_READY);
    TK_CHECK_EQ(h.lines, armed + 1);
    TK_CHECK_EQ(h.level, CIVML_LOG_WARN);
    TK_CHECK(strstr(h.line, "not-reached") != nullptr);
    phase(h, CIVML_PHASE_PYTHON_READY);
    TK_CHECK_EQ(h.lines, armed + 1);
    module_shutdown(h.handle());

    build_image();
    Host ran;
    TK_CHECK_EQ(module_init(ran.handle(), &ran.api), CIVML_OK);
    civ4cef_pakmap_on_catalog_call(base() + kAppRva);
    const uint32_t after = ran.lines;
    phase(ran, CIVML_PHASE_PYTHON_READY);
    TK_CHECK_EQ(ran.lines, after);
    module_shutdown(ran.handle());

    build_image();
    Host idle;
    idle.claim_status = CIVML_ERR_CONFLICT;
    TK_CHECK_EQ(module_init(idle.handle(), &idle.api), CIVML_OK);
    const uint32_t refused = idle.lines;
    phase(idle, CIVML_PHASE_PYTHON_READY);
    TK_CHECK_EQ(idle.lines, refused);
    module_shutdown(idle.handle());
}

void registers_nothing(Host& h, const char* line) {
    TK_CHECK_EQ(h.patches, 0);
    TK_CHECK(strstr(h.line, line) != nullptr);
    TK_CHECK_EQ(civ4cef_pakmap_target, 0);
}

void test_another_build_registers_nothing() {
    build_image();
    const char* const labels[] = {"gog-00000000", ""};
    for (const char* label : labels) {
        Host h;
        h.label = label;
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(h.verifies + h.claims, 0);
        registers_nothing(h, "reason=unknown-build");
        module_shutdown(h.handle());
    }
}

void test_a_refused_claim_registers_no_patch() {
    build_image();
    Host h;
    h.claim_status = CIVML_ERR_CONFLICT;
    TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
    TK_CHECK_EQ(h.level, CIVML_LOG_WARN);
    registers_nothing(h, "not armed: reason=claim-refused status=");
    module_shutdown(h.handle());
}

void test_a_table_without_the_data_calls_is_refused() {
    build_image();
    Host shorter;
    shorter.api.struct_size = offsetof(CivmlHostApi, data_write);
    Host no_claim;
    no_claim.api.data_claim = nullptr;
    Host no_write;
    no_write.api.data_write = nullptr;
    Host* const hosts[] = {&shorter, &no_claim, &no_write};
    for (Host* h : hosts) {
        TK_CHECK_EQ(module_init(h->handle(), &h->api), CIVML_ERR_UNSUPPORTED);
        TK_CHECK_EQ(h->verifies + h->claims, 0);
        TK_CHECK_EQ(h->level, CIVML_LOG_ERROR);
        registers_nothing(*h, "data_claim and data_write");
        module_shutdown(h->handle());
    }
}

void test_each_altered_window_registers_nothing() {
    build_image();
    for (uint32_t i = 0; i < civml_sig_table_count; ++i) {
        Host h;
        h.label = civml_sig_table[i].build_label;
        h.altered_rva = civml_sig_table[i].window.rva;
        build_image(strcmp(h.label, kGog.label) == 0 ? kGog : kSteam);
        TK_CHECK_EQ(module_init(h.handle(), &h.api), CIVML_OK);
        TK_CHECK_EQ(h.level, CIVML_LOG_WARN);
        TK_CHECK_EQ(h.claims, 0);
        registers_nothing(h, civml_sig_table[i].name);
        module_shutdown(h.handle());
    }
}

}  // namespace

int main() {
    TK_RUN(test_descriptor);
    TK_RUN(test_the_table_holds_seven_windows_of_each_build);
    TK_RUN(test_arms_and_logs_the_decision);
    TK_RUN(test_the_write);
    TK_RUN(test_not_reached_is_logged_once);
    TK_RUN(test_another_build_registers_nothing);
    TK_RUN(test_a_refused_claim_registers_no_patch);
    TK_RUN(test_a_table_without_the_data_calls_is_refused);
    TK_RUN(test_each_altered_window_registers_nothing);
    return tk_finish();
}
