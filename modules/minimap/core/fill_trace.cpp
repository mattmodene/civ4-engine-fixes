// modules/minimap/core/fill_trace.cpp
//
// Purpose: see fill_trace.h. Empty unless CIV4CEF_TEST_BUILD is defined. Restricted subset: no library call, no allocation.
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/fill_trace.h"

#ifdef CIV4CEF_TEST_BUILD

#include "vendor/loader/lib/fixkit/text.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

constexpr Word kNa = {WordState::NotApplicable, 0};
constexpr Word kBad = {WordState::Unreadable, 0};

// The word `offset` bytes past `base` (a null base is the caller's to have excluded).
Word read_at(const EngineMemory& mem, uint32_t base, uint32_t offset) {
    uint32_t v = 0;
    if (base > 0xFFFFFFFFu - offset || !read_engine_word(mem, base + offset, &v)) {
        return kBad;
    }
    return {WordState::Value, v};
}

bool is_value(const Word& w) { return w.state == WordState::Value; }

// A pointer step: the next word `offset` past the pointer `p`, or the state the chain ended in.
Word step(const EngineMemory& mem, const Word& p, uint32_t offset) {
    if (p.state == WordState::Unreadable) {
        return kBad;
    }
    if (p.state == WordState::NotApplicable || p.value == 0) {
        return kNa;
    }
    return read_at(mem, p.value, offset);
}

template <uint32_t N>
void put_hex_word(Text<N>* t, const char* key, const Word& w) {
    switch (w.state) {
        case WordState::Value: t->put_hex(key, w.value); return;
        case WordState::Unreadable: t->put(key); t->put("unreadable"); return;
        case WordState::NotApplicable: t->put(key); t->put("n/a"); return;
    }
}

template <uint32_t N>
void put_dec_word(Text<N>* t, const char* key, const Word& w) {
    switch (w.state) {
        case WordState::Value: t->put_u32(key, w.value); return;
        case WordState::Unreadable: t->put(key); t->put("unreadable"); return;
        case WordState::NotApplicable: t->put(key); t->put("n/a"); return;
    }
}

template <uint32_t N>
void emit(const Text<N>& t, char* out, uint32_t capacity) {
    if (out == nullptr || capacity == 0) {
        return;
    }
    uint32_t i = 0;
    for (; i + 1 < capacity && t.buf[i] != '\0'; ++i) {
        out[i] = t.buf[i];
    }
    out[i] = '\0';
}

}  // namespace

TexState read_tex_state(const EngineMemory& mem, uint32_t holder) {
    TexState s = {};
    const Word h = holder == 0 ? kNa : Word{WordState::Value, holder};
    s.tex = step(mem, h, kTraceHolderTexture);
    s.data = step(mem, s.tex, kTraceTextureData);
    s.dev = step(mem, s.data, kTraceDataDevice);
    s.width = step(mem, s.data, kTraceDataWidth);
    s.height = step(mem, s.data, kTraceDataHeight);
    s.flag = step(mem, s.data, kTraceDataFallback);
    if (is_value(s.flag)) {
        s.flag.value &= 0xFFu;  // a byte; the word read holds it in the low byte
    }
    return s;
}

VertexCounts read_vertex_counts(const EngineMemory& mem, uint32_t terrain_global) {
    VertexCounts c = {kBad, kBad};
    if (terrain_global == 0) {
        return c;
    }
    const Word graphics = read_at(mem, terrain_global, 0);
    const Word holder = step(mem, graphics, kTraceGraphicsHolder);
    const Word terrain = step(mem, holder, kTraceHolderTerrain);
    c.a = step(mem, terrain, kTraceVerticesA);
    c.b = step(mem, terrain, kTraceVerticesB);
    return c;
}

const char* trace_caller_label(uint32_t rva) {
    switch (rva) {
        case kTraceRvaRebuildTerrain: return "rebuild-terrain";
        case kTraceRvaRebuildTerrainLight: return "rebuild-terrain-light";
        case kTraceRvaCreate: return "create";
        default: return "none";
    }
}

const char* trace_why_word(TraceWhy w) {
    switch (w) {
        case TraceWhy::None: return "none";
        case TraceWhy::First: return "first";
        case TraceWhy::Rate: return "rate";
        case TraceWhy::Changed: return "device-changed";
        case TraceWhy::AfterGap: return "after-gap";
        case TraceWhy::Create: return "create-end";
    }
    return "unknown";
}

void format_fill_call(const FillCall& c, char* out, uint32_t capacity) {
    Text<240> t;
    t.put("CIV4CEF-TEST-TRACE fill");
    t.put_u32(" n=", c.n);
    t.put_u32(" k=", c.k);
    if (c.rva_ok) {
        t.put_hex(" caller-rva=", c.caller);
        t.put(" label=");
        t.put(trace_caller_label(c.caller));
    } else {
        t.put_hex(" caller-va=", c.caller);
        t.put(" label=outside-image");
    }
    t.put(c.in_create ? " in-create=1" : " in-create=0");
    t.put_hex(" shade=", c.shade);
    t.put_u32(" x0=", c.x0);
    t.put_u32(" x1=", c.x1);
    t.put_u32(" y0=", c.y0);
    t.put_u32(" y1=", c.y1);
    put_dec_word(&t, " A=", c.counts.a);
    put_dec_word(&t, " B=", c.counts.b);
    emit(t, out, capacity);
}

void format_tex_state(const char* at, uint32_t n, uint32_t holder, const TexState& s, const TexNote& note, char* out, uint32_t capacity) {
    Text<240> t;
    t.put("CIV4CEF-TEST-TRACE tex at=");
    t.put(at != nullptr ? at : "unknown");
    t.put_u32(note.has_create ? " creates=" : " n=", n);
    t.put(" why=");
    t.put(trace_why_word(note.why));
    t.put_hex(" holder=", holder);
    put_hex_word(&t, " tex=", s.tex);
    put_hex_word(&t, " data=", s.data);
    t.put(" data-set=");
    t.put(s.data.state == WordState::Unreadable ? "unreadable" : s.data.state == WordState::NotApplicable ? "n/a"
                                                                : s.data.value != 0 ? "yes" : "no");
    put_hex_word(&t, " dev=", s.dev);
    put_dec_word(&t, " dev-w=", s.width);
    put_dec_word(&t, " dev-h=", s.height);
    put_hex_word(&t, " flag=", s.flag);
    if (note.changed != 0) {
        t.put(" changed=");
        const char* names[kTraceFieldCount] = {"data", "dev", "w", "h", "flag"};
        bool        first = true;
        for (uint32_t i = 0; i < kTraceFieldCount; ++i) {
            if ((note.changed & (1u << i)) != 0) {
                t.put(first ? "" : ",");
                t.put(names[i]);
                first = false;
            }
        }
    }
    if (note.has_prev) {
        t.put_hex(" prev-dev=", note.prev_dev);
    }
    if (note.has_gap) {
        t.put_u32(" gap-ms=", note.gap_ms);
    }
    if (note.has_create) {
        t.put(note.took ? " took=1" : " took=0");
        t.put_u32(" fills-in-create=", note.fills_in_create);
    }
    emit(t, out, capacity);
}

namespace {

// The compared fields of a reading, in kTraceCh* order.
void fields_of(const TexState& s, Word out[kTraceFieldCount]) {
    out[0] = s.data;
    out[1] = s.dev;
    out[2] = s.width;
    out[3] = s.height;
    out[4] = s.flag;
}

// The bits of the fields that differ from the last reading that had them; records the readings that are values.
uint32_t compare_and_record(FillTrace* t, const TexState& s) {
    Word     f[kTraceFieldCount];
    fields_of(s, f);
    uint32_t mask = 0;
    for (uint32_t i = 0; i < kTraceFieldCount; ++i) {
        if (!is_value(f[i])) {
            continue;
        }
        if (t->known[i] && t->last[i] != f[i].value) {
            mask |= 1u << i;
        }
        t->known[i] = true;
        t->last[i] = f[i].value;
    }
    return mask;
}

}  // namespace

bool trace_caller_rva(uint32_t va, uint32_t base, uint32_t size, uint32_t* out) {
    if (base != 0 && size != 0 && va >= base && va - base < size) {
        *out = va - base;
        return true;
    }
    *out = va;
    return false;
}

FillDecision trace_fill(FillTrace* t, bool in_create, const TexState& s, uint32_t now_ms) {
    FillDecision d = {};
    ++t->fills;
    const uint32_t k = in_create ? ++t->create_fills : ++t->direct_fills;
    d.k = k;
    d.call_line = in_create ? (k <= kTraceCreateFirst || k % 64u == 0u) : (k <= kTraceDirectFirst || k % 16u == 0u);
    const uint32_t prev_dev = t->last[1];
    const bool     had_dev = t->known[1];
    d.note.changed = compare_and_record(t, s);
    if ((d.note.changed & kTraceChDev) != 0 && had_dev) {
        d.note.has_prev = true;
        d.note.prev_dev = prev_dev;
    }
    if (t->tick_known && now_ms - t->last_ms >= kTraceGapMs) {  // unsigned: a wrapped tick still differences correctly
        d.note.has_gap = true;
        d.note.gap_ms = now_ms - t->last_ms;
    }
    if (k == 1) {
        d.note.why = TraceWhy::First;
    } else if (d.note.changed != 0) {
        d.note.why = TraceWhy::Changed;
    } else if (d.note.has_gap) {
        d.note.why = TraceWhy::AfterGap;
    } else if (d.call_line) {
        d.note.why = TraceWhy::Rate;
    }
    t->tick_known = true;
    t->last_ms = now_ms;
    return d;
}

uint32_t trace_create_end(FillTrace* t, const TexState& s) {
    compare_and_record(t, s);
    return ++t->creates;
}

}  // namespace minimap
}  // namespace civ4cef

#endif  // CIV4CEF_TEST_BUILD
