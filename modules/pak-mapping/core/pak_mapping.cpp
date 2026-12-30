// modules/pak-mapping/core/pak_mapping.cpp
//
// Purpose: see pak_mapping.h. Restricted subset: no allocation, no library call.
// Authors: Matt Modene (@mattmodene)

#include "modules/pak-mapping/core/pak_mapping.h"

#include "vendor/loader/lib/fixkit/text.h"

namespace civ4cef::pak_mapping {

namespace {

const char* found_word(Found f) {
    return f == Found::found ? "found" : (f == Found::absent ? "absent" : "unread");
}

const char* reason_word(Reason r) {
    switch (r) {
        case Reason::no_object: return "no-object";
        case Reason::unexpected_byte: return "unexpected-byte";
        case Reason::group_refused: return "group-refused";
        case Reason::section_absent: return "section-absent";
        case Reason::key_absent: return "key-absent";
        case Reason::ini_keeps_mapping: return "ini-keeps-mapping";
        case Reason::ini_disables: return "ini-disables";
        case Reason::write_refused: return "write-refused";
    }
    return "unknown";
}

const char* group_word(Group g) {
    switch (g) {
        case Group::unread: return "unread";
        case Group::probe_refused: return "probe-refused";
        case Group::unchanged: return "unchanged";
        case Group::restored: return "restored";
        case Group::refused: return "refused";
    }
    return "unknown";
}

uint32_t address_of(const uint8_t* p) {
    return static_cast<uint32_t>(reinterpret_cast<uintptr_t>(p));
}

uint32_t read_group(const uint8_t* data) {
    uint32_t group = 0;
    __builtin_memcpy(&group, data + kGroupOffset, sizeof group);
    return group;
}

// The lookups, with the object's current group kept: the section lookup overwrites it, and the game may have one selected here.
void look_up(uint8_t* data, const Engine& engine, Outcome& o) {
    const uint32_t group_address = address_of(data + kGroupOffset);
    const uint32_t saved = read_group(data);
    const CivmlStatus probe = engine.write(engine.context, group_address, &saved, &saved, sizeof saved);
    if (probe != CIVML_OK) {
        o.group = Group::probe_refused;
        o.status = probe;
        return;
    }
    if (!engine.section(engine.context, "CONFIG", data)) {
        o.section = Found::absent;
        o.reason = Reason::section_absent;
    } else {
        o.section = Found::found;
        int32_t value = 0;
        if (!engine.key(engine.context, data, "DisablePAKMemoryMapping", &value)) {
            o.key = Found::absent;
            o.reason = Reason::key_absent;
        } else {
            o.key = Found::found;
            o.value = value;
            o.reason = value != 0 ? Reason::ini_disables : Reason::ini_keeps_mapping;
        }
    }
    const uint32_t now = read_group(data);
    if (now == saved) {
        o.group = Group::unchanged;
        return;
    }
    const CivmlStatus restored = engine.write(engine.context, group_address, &now, &saved, sizeof saved);
    o.group = restored == CIVML_OK ? Group::restored : Group::refused;
    o.status = restored;
}

void refuse(const Port& port, const char* reason, const char* name_key, const char* name) {
    civml::LogText t;
    t.put("not armed: reason=");
    t.put(reason);
    t.put(name_key);
    t.put(name);
    port.log(port.context, CIVML_LOG_WARN, t.c_str());
}

}  // namespace

Outcome on_catalog_call(const uint8_t* app, const volatile uint8_t* flag, uint32_t flag_address, const Engine& engine) {
    Outcome o = {Reason::no_object, Group::unread, -1, -1, Found::unread, Found::unread, 0, false, CIVML_OK};
    uint8_t* data = nullptr;
    if (flag != nullptr) {
        o.byte_before = *flag;
        if (app != nullptr) {
            __builtin_memcpy(&data, app + kDataOffset, sizeof data);
        }
    }
    if (data != nullptr) {
        if (o.byte_before != 1) {
            o.reason = Reason::unexpected_byte;
        } else {
            look_up(data, engine, o);
            if (o.group == Group::probe_refused || o.group == Group::refused) {
                o.reason = Reason::group_refused;
            } else if (o.reason == Reason::ini_disables) {
                const uint8_t on = 1;
                const uint8_t off = 0;
                const CivmlStatus wrote = engine.write(engine.context, flag_address, &on, &off, sizeof off);
                if (wrote == CIVML_OK) {
                    o.stored = true;
                } else if (wrote == CIVML_ERR_MISMATCH) {
                    o.reason = Reason::unexpected_byte;   // the byte stopped reading 1 during the lookups
                } else {
                    o.reason = Reason::write_refused;
                    o.status = wrote;
                }
            }
        }
    }
    if (flag != nullptr) {
        o.byte_after = *flag;
    }
    return o;
}

bool is_refusal(const Outcome& outcome) {
    return outcome.reason == Reason::no_object || outcome.reason == Reason::unexpected_byte ||
           outcome.reason == Reason::group_refused || outcome.reason == Reason::write_refused;
}

void format_catalog_call(const Outcome& outcome, char* out, uint32_t capacity) {
    civml::LogText t;
    t.put("catalog-call: byte-before=");
    if (outcome.byte_before < 0) {
        t.put("none");
    } else {
        t.put_u32(nullptr, static_cast<uint32_t>(outcome.byte_before));
    }
    t.put(" byte-after=");
    if (outcome.byte_after < 0) {
        t.put("none");
    } else {
        t.put_u32(nullptr, static_cast<uint32_t>(outcome.byte_after));
    }
    t.put(" section=");
    t.put(found_word(outcome.section));
    t.put(" key=");
    t.put(found_word(outcome.key));
    t.put(" value=");
    if (outcome.key != Found::found) {
        t.put("none");
    } else {
        const uint32_t bits = static_cast<uint32_t>(outcome.value);
        if (outcome.value < 0) {
            t.put("-");
        }
        t.put_u32(nullptr, outcome.value < 0 ? 0u - bits : bits);
    }
    t.put(outcome.stored ? " wrote=0" : " wrote=nothing");
    t.put(" reason=");
    t.put(reason_word(outcome.reason));
    t.put(" group=");
    t.put(group_word(outcome.group));
    if (outcome.status != CIVML_OK) {
        t.put_u32(" status=", static_cast<uint32_t>(outcome.status));
    }
    uint32_t i = 0;
    for (; i + 1 < capacity && t.buf[i] != '\0'; ++i) {
        out[i] = t.buf[i];
    }
    if (capacity != 0) {
        out[i] = '\0';
    }
}

bool register_patch(const Port& port, const char* build_label, uint32_t stub, CivmlWindow* window_storage, Sites* sites) {
    if (!civml::same_text(build_label, kBuildLabelSteam) && !civml::same_text(build_label, kBuildLabelGog)) {
        refuse(port, "unknown-build", "", "");
        return false;
    }
    const char* const names[] = {kWindowCatalogCall, kWindowKeyRead,       kWindowFlagStore, kWindowFlagLoad,
                                 kWindowSectionLookup, kWindowKeyLookup, kWindowMapGate};
    constexpr uint32_t kCount = sizeof names / sizeof names[0];
    uint32_t           at[kCount] = {};
    const CivmlWindow* call_window = nullptr;
    for (uint32_t i = 0; i < kCount; ++i) {
        const CivmlWindow* const w = port.window(port.context, names[i]);
        if (w == nullptr) {
            refuse(port, "window-missing", " window=", names[i]);
            return false;
        }
        if (!port.verify(port.context, *w, &at[i]) || at[i] == 0) {
            refuse(port, "window-failed", " window=", names[i]);
            return false;
        }
        if (i == 0) {
            call_window = w;
        }
    }
    const uint32_t flag = port.read32(port.context, at[2] + kStoreFlagOffset);
    if (flag == 0 || port.read32(port.context, at[3] + kLoadFlagOffset) != flag) {
        refuse(port, "flag-mismatch", "", "");
        return false;
    }
    Sites s = {};
    s.call_field = at[0] + kCallFieldOffset;
    // A near call's displacement is relative to the byte after it; the sum wraps modulo 2^32, as the processor's does.
    const uint32_t next = s.call_field + 4u;
    s.call_target = next + port.read32(port.context, s.call_field);
    s.flag = flag;
    s.section_lookup = at[4];
    s.key_lookup = at[5];
    *sites = s;
    const CivmlStatus claimed = port.claim(port.context, flag, 1);
    if (claimed != CIVML_OK) {
        civml::LogText t;
        t.put("not armed: reason=claim-refused");
        t.put_u32(" status=", static_cast<uint32_t>(claimed));
        port.log(port.context, CIVML_LOG_WARN, t.c_str());
        return false;
    }
    const uint32_t displacement = stub - next;
    const uint8_t  bytes[4] = {static_cast<uint8_t>(displacement), static_cast<uint8_t>(displacement >> 8),
                               static_cast<uint8_t>(displacement >> 16), static_cast<uint8_t>(displacement >> 24)};
    *window_storage = *call_window;
    const CivmlStatus status = port.patch(port.context, *window_storage, kCallFieldOffset, bytes, sizeof bytes);
    if (status != CIVML_OK) {
        civml::LogText t;
        t.put("not armed: reason=patch-refused");
        t.put_u32(" status=", static_cast<uint32_t>(status));
        port.log(port.context, CIVML_LOG_WARN, t.c_str());
        return false;
    }
    port.log(port.context, CIVML_LOG_INFO, "armed: windows verified, patch registered");
    return true;
}

}  // namespace civ4cef::pak_mapping
