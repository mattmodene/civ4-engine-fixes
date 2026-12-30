// tests/pak-mapping/test_pak_mapping.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the pak-mapping module's portable logic (modules/pak-mapping/core/): what is
//          done when the patched call is reached, over fake lookups and a fake `data_write` through which alone the fake flag and group
//          change (null pointers, the flag byte, section and key absent, the values and the text cases of section 1.2 as lookup results,
//          the probe and the restore of the current group and each refusal of them and of the flag write), the log lines, and the site
//          resolution for both builds: every window altered or missing, flag addresses that differ, another build, a refused claim and a
//          refused patch each register no patch, and the claim comes before the patch. Fake loader; nothing of the game.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "modules/pak-mapping/core/pak_mapping.h"
#include "vendor/loader/tests/native/testkit.h"

namespace {

using namespace civ4cef::pak_mapping;

#define TK_CHECK_STR(a, b) TK_CHECK(strcmp((a), (b)) == 0)

constexpr uint32_t kGroupBefore = 0x11223344u;
constexpr uint32_t kFlagAddress = 0x00B73440u;   // where the fake says the flag byte is

struct Write {
    uint32_t address;
    uint32_t expected;
    uint32_t value;
    uint32_t length;
};

// A fake application object and ini data object, and lookups that behave as design 1.1 and 1.2 say.
struct Ini {
    uint8_t app[0x100];
    uint8_t data[0x40];
    bool    has_section = true;
    bool    has_key = true;
    int32_t stored = 1;
    int     section_calls = 0;
    int     key_calls = 0;
    bool    names_ok = true;
    bool    section_moves_group = true;
    uint8_t* flag = nullptr;
    Write   writes[4] = {};
    int     write_calls = 0;
    int     fail_call = 0;   // 1-based: that write is refused with fail_status and changes nothing
    CivmlStatus fail_status = CIVML_ERR_NOT_PERMITTED;

    Ini() {
        memset(app, 0xAA, sizeof app);
        memset(data, 0x55, sizeof data);
        uint8_t* p = data;
        memcpy(app + kDataOffset, &p, sizeof p);
        memcpy(data + kGroupOffset, &kGroupBefore, 4);
    }
    uint32_t group() const {
        uint32_t g = 0;
        memcpy(&g, data + kGroupOffset, 4);
        return g;
    }
    static bool section(void* ctx, const char* name, void* d) {
        Ini* s = static_cast<Ini*>(ctx);
        ++s->section_calls;
        s->names_ok = s->names_ok && strcmp(name, "CONFIG") == 0 && d == s->data;
        const uint32_t g = s->has_section ? 0xCAFEu : 0u;
        if (s->section_moves_group) {
            memcpy(s->data + kGroupOffset, &g, 4);
        }
        return s->has_section;
    }
    static bool key(void* ctx, void* d, const char* name, int32_t* out) {
        Ini* s = static_cast<Ini*>(ctx);
        ++s->key_calls;
        s->names_ok = s->names_ok && strcmp(name, "DisablePAKMemoryMapping") == 0 && d == s->data;
        if (s->has_key) {
            *out = s->stored;
        }
        return s->has_key;
    }
    static uint32_t low(const void* p) { return static_cast<uint32_t>(reinterpret_cast<uintptr_t>(p)); }
    // The loader's compare-and-swap, over the group word and the flag byte and nothing else.
    static CivmlStatus write(void* ctx, uint32_t address, const void* expected, const void* value, uint32_t length) {
        Ini* s = static_cast<Ini*>(ctx);
        TK_CHECK(s->write_calls < 4 && length <= 4);
        Write& w = s->writes[s->write_calls++];
        w = Write{address, 0, 0, length};
        memcpy(&w.expected, expected, length);
        memcpy(&w.value, value, length);
        if (s->write_calls == s->fail_call) {
            return s->fail_status;
        }
        uint8_t* target = nullptr;
        if (address == low(s->data + kGroupOffset) && length == 4) {
            target = s->data + kGroupOffset;
        } else if (address == kFlagAddress && length == 1) {
            target = s->flag;
        }
        TK_CHECK(target != nullptr);
        if (target == nullptr) {
            return CIVML_ERR_ARGUMENT;
        }
        if (memcmp(target, expected, length) != 0) {
            return CIVML_ERR_MISMATCH;
        }
        memcpy(target, value, length);
        return CIVML_OK;
    }
    Engine engine() { return Engine{this, &section, &key, &write}; }
};

const char* line_of(const Outcome& o) {
    static char line[176];
    format_catalog_call(o, line, sizeof line);
    return line;
}

// Runs one row. Nothing of the application object changes, the data object changes only when the restore was refused, and the flag
// only when the outcome says it was written.
Outcome run(Ini& ini, const uint8_t* app, uint8_t* flag) {
    uint8_t app_before[sizeof ini.app];
    uint8_t data_before[sizeof ini.data];
    memcpy(app_before, ini.app, sizeof ini.app);
    memcpy(data_before, ini.data, sizeof ini.data);
    const uint8_t flag_before = flag != nullptr ? *flag : 0;
    ini.flag = flag;
    const Outcome o = on_catalog_call(app, flag, kFlagAddress, ini.engine());
    TK_CHECK(memcmp(app_before, ini.app, sizeof ini.app) == 0);
    if (o.group != Group::refused) {
        TK_CHECK(memcmp(data_before, ini.data, sizeof ini.data) == 0);
    }
    TK_CHECK(flag == nullptr || *flag == (o.stored ? 0 : flag_before));
    TK_CHECK(ini.names_ok);
    return o;
}

#define HEAD "catalog-call: byte-before="

void test_null_pointers() {
    Ini     ini;
    uint8_t flag = 1;
    Outcome o = run(ini, nullptr, &flag);
    TK_CHECK(o.reason == Reason::no_object && !o.stored && is_refusal(o));
    o = run(ini, ini.app, nullptr);
    TK_CHECK(o.reason == Reason::no_object && !o.stored && o.byte_before == -1);
    TK_CHECK_STR(line_of(o), HEAD "none byte-after=none section=unread key=unread value=none wrote=nothing reason=no-object group=unread");
    memset(ini.app + kDataOffset, 0, sizeof(void*));
    o = run(ini, ini.app, &flag);
    TK_CHECK(o.reason == Reason::no_object && o.byte_before == 1);
    TK_CHECK_EQ(ini.section_calls + ini.key_calls + ini.write_calls, 0);
}

void test_byte_not_one() {
    const uint8_t bytes[] = {0, 2, 255};
    for (uint8_t b : bytes) {
        Ini           ini;
        uint8_t       flag = b;
        const Outcome o = run(ini, ini.app, &flag);
        TK_CHECK(o.reason == Reason::unexpected_byte && !o.stored && is_refusal(o));
        TK_CHECK_EQ(o.byte_before, b);
        TK_CHECK_EQ(o.byte_after, b);
        TK_CHECK_EQ(ini.section_calls + ini.key_calls + ini.write_calls, 0);
    }
}

void test_absent() {
    uint8_t flag = 1;
    Ini     no_section;
    no_section.has_section = false;
    Outcome o = run(no_section, no_section.app, &flag);
    TK_CHECK(o.reason == Reason::section_absent && !o.stored && !is_refusal(o));
    TK_CHECK_EQ(no_section.key_calls, 0);
    TK_CHECK_EQ(no_section.group(), kGroupBefore);
    TK_CHECK_STR(line_of(o), HEAD "1 byte-after=1 section=absent key=unread value=none wrote=nothing reason=section-absent group=restored");
    Ini no_key;   // also an empty value that made no entry
    no_key.has_key = false;
    o = run(no_key, no_key.app, &flag);
    TK_CHECK(o.reason == Reason::key_absent && !o.stored && !is_refusal(o));
    TK_CHECK_EQ(no_key.group(), kGroupBefore);
    TK_CHECK_STR(line_of(o), HEAD "1 byte-after=1 section=found key=absent value=none wrote=nothing reason=key-absent group=restored");
}

void test_values() {
    // The lookup results of the ini texts of design 1.2: `1`, `0`, `true` and an empty entry (both found 0), `-1`, and 2.
    struct Row {
        int32_t     stored;
        bool        write;
        const char* line;
    };
    const Row rows[] = {
        {1, true, HEAD "1 byte-after=0 section=found key=found value=1 wrote=0 reason=ini-disables group=restored"},
        {0, false, HEAD "1 byte-after=1 section=found key=found value=0 wrote=nothing reason=ini-keeps-mapping group=restored"},
        {-1, true, HEAD "1 byte-after=0 section=found key=found value=-1 wrote=0 reason=ini-disables group=restored"},
        {2, true, HEAD "1 byte-after=0 section=found key=found value=2 wrote=0 reason=ini-disables group=restored"},
        {INT32_MIN, true, HEAD "1 byte-after=0 section=found key=found value=-2147483648 wrote=0 reason=ini-disables group=restored"},
    };
    for (const Row& r : rows) {
        Ini ini;
        ini.stored = r.stored;
        uint8_t       flag = 1;
        const Outcome o = run(ini, ini.app, &flag);
        TK_CHECK(o.stored == r.write && !is_refusal(o) && o.status == CIVML_OK);
        TK_CHECK_EQ(ini.group(), kGroupBefore);
        TK_CHECK_STR(line_of(o), r.line);
    }
}

// The probe writes the group's own value, the restore the saved one over what the lookup left, the flag write 0 over 1.
void test_the_writes() {
    Ini           ini;
    uint8_t       flag = 1;
    const Outcome o = run(ini, ini.app, &flag);
    const uint32_t group = Ini::low(ini.data + kGroupOffset);
    TK_CHECK(o.stored);
    TK_CHECK_EQ(ini.write_calls, 3);
    const Write want[3] = {{group, kGroupBefore, kGroupBefore, 4}, {group, 0xCAFEu, kGroupBefore, 4}, {kFlagAddress, 1, 0, 1}};
    for (int i = 0; i < 3; ++i) {
        TK_CHECK_EQ(ini.writes[i].address, want[i].address);
        TK_CHECK_EQ(ini.writes[i].expected, want[i].expected);
        TK_CHECK_EQ(ini.writes[i].value, want[i].value);
        TK_CHECK_EQ(ini.writes[i].length, want[i].length);
    }
    char cut[8];
    format_catalog_call(o, cut, sizeof cut);
    TK_CHECK_STR(cut, "catalog");
    Ini still;   // the group already as it was: no restore
    still.section_moves_group = false;
    still.stored = 0;
    const Outcome u = run(still, still.app, &(flag = 1));
    TK_CHECK(u.group == Group::unchanged);
    TK_CHECK_EQ(still.write_calls, 1);
    TK_CHECK_STR(line_of(u), HEAD "1 byte-after=1 section=found key=found value=0 wrote=nothing reason=ini-keeps-mapping group=unchanged");
}

constexpr CivmlStatus kRefusals[] = {CIVML_ERR_NOT_PERMITTED, CIVML_ERR_ARGUMENT, CIVML_ERR_DISABLED, CIVML_ERR_MISMATCH};

void test_a_refused_probe_does_nothing() {
    for (CivmlStatus status : kRefusals) {
        Ini ini;
        ini.fail_call = 1;
        ini.fail_status = status;
        uint8_t       flag = 1;
        const Outcome o = run(ini, ini.app, &flag);
        TK_CHECK(o.group == Group::probe_refused && o.reason == Reason::group_refused && is_refusal(o));
        TK_CHECK_EQ(o.status, status);
        TK_CHECK_EQ(ini.section_calls + ini.key_calls, 0);
        TK_CHECK_EQ(ini.write_calls, 1);
        TK_CHECK_EQ(flag, 1);
    }
    Ini ini;
    ini.fail_call = 1;
    uint8_t flag = 1;
    TK_CHECK_STR(line_of(run(ini, ini.app, &flag)),
                 HEAD "1 byte-after=1 section=unread key=unread value=none wrote=nothing reason=group-refused group=probe-refused status=10");
}

void test_a_refused_restore_leaves_the_flag_alone() {
    for (CivmlStatus status : kRefusals) {
        Ini ini;
        ini.fail_call = 2;
        ini.fail_status = status;
        uint8_t       flag = 1;
        const Outcome o = run(ini, ini.app, &flag);
        TK_CHECK(o.group == Group::refused && o.reason == Reason::group_refused && is_refusal(o) && !o.stored);
        TK_CHECK_EQ(o.status, status);
        TK_CHECK_EQ(ini.write_calls, 2);
        TK_CHECK_EQ(ini.group(), 0xCAFEu);
        TK_CHECK_EQ(flag, 1);
        TK_CHECK(strstr(line_of(o), "section=found key=found value=1 wrote=nothing reason=group-refused group=refused status=") != nullptr);
    }
}

void test_a_refused_flag_write() {
    for (CivmlStatus status : kRefusals) {
        Ini ini;
        ini.fail_call = 3;
        ini.fail_status = status;
        uint8_t       flag = 1;
        const Outcome o = run(ini, ini.app, &flag);
        TK_CHECK(!o.stored && is_refusal(o) && o.group == Group::restored);
        TK_CHECK_EQ(flag, 1);
        const bool changed = status == CIVML_ERR_MISMATCH;
        TK_CHECK(o.reason == (changed ? Reason::unexpected_byte : Reason::write_refused));
        TK_CHECK_EQ(o.status, changed ? CIVML_OK : status);
        TK_CHECK(strstr(line_of(o), changed ? "wrote=nothing reason=unexpected-byte group=restored"
                                            : "wrote=nothing reason=write-refused group=restored status=") != nullptr);
    }
}

#undef HEAD

// ---- Sites ----

struct Build {
    const char* label;
    uint32_t    rvas[7];      // in the order of the names below
    uint32_t    target_rva;   // where the unpatched call goes
    uint32_t    flag;
};
constexpr uint32_t kExeBase = 0x00400000u;
const Build kSteam = {kBuildLabelSteam, {0x8927, 0x8bbb, 0x8c37, 0x2865d0, 0x293d10, 0x293d90, 0x28962b}, 0x135e0, 0x00B73440u};
const Build kGog = {kBuildLabelGog, {0x84b7, 0x874b, 0x87c7, 0x285df0, 0x293490, 0x293510, 0x288ddb}, 0x12f80, 0x00BBCF90u};

struct Loader {
    Build       build;
    CivmlWindow windows[7] = {};
    const char* names[7] = {kWindowCatalogCall,   kWindowKeyRead,   kWindowFlagStore, kWindowFlagLoad,
                            kWindowSectionLookup, kWindowKeyLookup, kWindowMapGate};
    int         missing = -1;
    int         altered = -1;
    uint32_t    store_flag;
    uint32_t    load_flag;
    CivmlStatus claim_status = CIVML_OK;
    CivmlStatus patch_status = CIVML_OK;
    int         calls = 0;       // claims and patches, in order
    int         claim_at = 0;
    int         patch_at = 0;
    int         claims = 0;
    uint32_t    claim_address = 0;
    uint32_t    claim_length = 0;
    int         patches = 0;
    uint32_t    patch_offset = 0;
    uint32_t    patch_length = 0;
    uint32_t    patch_rva = 0;
    uint8_t     patch_bytes[4] = {};
    char        line[176] = {};
    uint32_t    level = 0;

    explicit Loader(const Build& b = kSteam) : build(b), store_flag(b.flag), load_flag(b.flag) {
        for (int i = 0; i < 7; ++i) {
            windows[i].rva = b.rvas[i];
            windows[i].length = 0x80;
        }
    }
    static const CivmlWindow* window(void* c, const char* name) {
        Loader* l = static_cast<Loader*>(c);
        for (int i = 0; i < 7; ++i) {
            if (strcmp(name, l->names[i]) == 0) {
                return i == l->missing ? nullptr : &l->windows[i];
            }
        }
        return nullptr;
    }
    static bool verify(void* c, const CivmlWindow& w, uint32_t* address) {
        Loader* l = static_cast<Loader*>(c);
        if (l->altered >= 0 && w.rva == l->windows[l->altered].rva) {
            return false;
        }
        *address = kExeBase + w.rva;
        return true;
    }
    static uint32_t read32(void* c, uint32_t address) {
        Loader* l = static_cast<Loader*>(c);
        const uint32_t call = kExeBase + l->build.rvas[0] + kCallFieldOffset;
        if (address == call) {
            return kExeBase + l->build.target_rva - (call + 4u);
        }
        if (address == kExeBase + l->build.rvas[2] + kStoreFlagOffset) {
            return l->store_flag;
        }
        if (address == kExeBase + l->build.rvas[3] + kLoadFlagOffset) {
            return l->load_flag;
        }
        return 0xDEADBEEFu;
    }
    static CivmlStatus claim(void* c, uint32_t address, uint32_t length) {
        Loader* l = static_cast<Loader*>(c);
        ++l->claims;
        l->claim_at = ++l->calls;
        l->claim_address = address;
        l->claim_length = length;
        return l->claim_status;
    }
    static CivmlStatus patch(void* c, const CivmlWindow& w, uint32_t offset, const uint8_t* bytes, uint32_t length) {
        Loader* l = static_cast<Loader*>(c);
        ++l->patches;
        l->patch_at = ++l->calls;
        l->patch_rva = w.rva;
        l->patch_offset = offset;
        l->patch_length = length;
        memcpy(l->patch_bytes, bytes, length <= 4 ? length : 4);
        return l->patch_status;
    }
    static void log(void* c, uint32_t level, const char* text) {
        Loader* l = static_cast<Loader*>(c);
        l->level = level;
        strncpy(l->line, text, sizeof l->line - 1);
    }
    Port port() { return Port{this, &window, &verify, &read32, &claim, &patch, &log}; }
};

constexpr uint32_t kStub = 0x10001000u;

void test_sites_resolve() {
    const Build* const builds[] = {&kSteam, &kGog};
    for (const Build* b : builds) {
        Loader      l(*b);
        CivmlWindow kept = {};
        Sites       s = {};
        TK_CHECK(register_patch(l.port(), b->label, kStub, &kept, &s));
        TK_CHECK_EQ(l.claims, 1);
        TK_CHECK_EQ(l.claim_address, b->flag);
        TK_CHECK_EQ(l.claim_length, 1);
        TK_CHECK_EQ(l.patches, 1);
        TK_CHECK(l.claim_at < l.patch_at);
        TK_CHECK_EQ(l.patch_rva, b->rvas[0]);
        TK_CHECK_EQ(l.patch_offset, 0x10);
        TK_CHECK_EQ(l.patch_length, 4);
        uint32_t disp = 0;
        memcpy(&disp, l.patch_bytes, 4);
        TK_CHECK_EQ(static_cast<uint32_t>(kExeBase + b->rvas[0] + 0x14u + disp), kStub);
        TK_CHECK_EQ(s.call_target, kExeBase + b->target_rva);
        TK_CHECK_EQ(s.flag, b->flag);
        TK_CHECK_EQ(s.section_lookup, kExeBase + b->rvas[4]);
        TK_CHECK_EQ(s.key_lookup, kExeBase + b->rvas[5]);
        TK_CHECK_STR(l.line, "armed: windows verified, patch registered");
    }
}

void refused(Loader& l, const char* label, int patches, const char* line) {
    CivmlWindow kept = {};
    Sites       s = {};
    TK_CHECK(!register_patch(l.port(), label, kStub, &kept, &s));
    TK_CHECK_EQ(l.patches, patches);
    TK_CHECK_EQ(l.level, CIVML_LOG_WARN);
    TK_CHECK(strstr(l.line, line) != nullptr);
}

void test_sites_refuse() {
    const char* const other[] = {"gog-00000000", "", nullptr};
    for (const char* label : other) {
        Loader l;
        refused(l, label, 0, "reason=unknown-build");
        TK_CHECK_EQ(l.claims, 0);
    }
    for (int i = 0; i < 7; ++i) {
        Loader altered(kGog);
        altered.altered = i;
        refused(altered, kBuildLabelGog, 0, "reason=window-failed");
        TK_CHECK(strstr(altered.line, altered.names[i]) != nullptr);
        Loader missing;
        missing.missing = i;
        refused(missing, kBuildLabelSteam, 0, "reason=window-missing");
        TK_CHECK_EQ(altered.claims + missing.claims, 0);
    }
    Loader differ;
    differ.load_flag += 1;
    refused(differ, kBuildLabelSteam, 0, "reason=flag-mismatch");
    Loader zero;
    zero.store_flag = 0;
    zero.load_flag = 0;
    refused(zero, kBuildLabelSteam, 0, "reason=flag-mismatch");
    TK_CHECK_EQ(differ.claims + zero.claims, 0);
    const CivmlStatus claims[] = {CIVML_ERR_CONFLICT, CIVML_ERR_ARGUMENT, CIVML_ERR_DISABLED, CIVML_ERR_NOT_PERMITTED};
    for (CivmlStatus status : claims) {
        Loader held;
        held.claim_status = status;
        refused(held, kBuildLabelSteam, 0, "reason=claim-refused status=");
    }
    Loader no_patch;
    no_patch.patch_status = CIVML_ERR_MISMATCH;
    refused(no_patch, kBuildLabelSteam, 1, "reason=patch-refused");
}

}  // namespace

int main() {
    TK_RUN(test_null_pointers);
    TK_RUN(test_byte_not_one);
    TK_RUN(test_absent);
    TK_RUN(test_values);
    TK_RUN(test_the_writes);
    TK_RUN(test_a_refused_probe_does_nothing);
    TK_RUN(test_a_refused_restore_leaves_the_flag_alone);
    TK_RUN(test_a_refused_flag_write);
    TK_RUN(test_sites_resolve);
    TK_RUN(test_sites_refuse);
    return tk_finish();
}
