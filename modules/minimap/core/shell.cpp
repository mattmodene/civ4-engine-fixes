// modules/minimap/core/shell.cpp
//
// Purpose: the lifecycle shell of the minimap module (modules/minimap/core/shell.h). Restricted subset:
//          no library call, no allocation, no global constructor. It reaches the loader only through the
//          HostApi; it contains no hooking code and writes no memory (CEF AGENTS.md, hard constraints).
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/shell.h"

#include "vendor/loader/lib/fixkit/disable.h"
#include "vendor/loader/lib/fixkit/text.h"
#include "modules/minimap/core/build_gates.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

bool empty(const char* s) {
    return s == nullptr || *s == '\0';
}

// Copies `src` into the `capacity` bytes at `dst`, terminated. A null or empty `src`, or one that does not fit
// whole, leaves `dst` empty: a label cut short could name another build, so it is never used cut.
void copy_whole(char* dst, uint32_t capacity, const char* src) {
    dst[0] = '\0';
    if (src == nullptr) {
        return;
    }
    uint32_t n = 0;
    while (src[n] != '\0') {
        if (n + 1 >= capacity) {
            return;
        }
        ++n;
    }
    for (uint32_t i = 0; i < n; ++i) {
        dst[i] = src[i];
    }
    dst[n] = '\0';
}

// Why the globals were not located, in words that say which global: the refusal word names the operand for most of
// the cases, and the rest concern the fill window that carries both.
const char* unlocated_detail(InputRefusal why, const CivmlWindow* window) {
    switch (why) {
        case InputRefusal::TerrainOperandOutsideImage:
            return "the terrain-graphics global's operand does not point into the exe image";
        case InputRefusal::ScaleOperandOutsideImage: return "the scale global's operand does not point into the exe image";
        case InputRefusal::OperandsEqual: return "the scale and terrain-graphics operands name one address";
        case InputRefusal::OperandNotMasked:
            return window != nullptr && !fill_operand_masked(*window, kScaleOperandOffset)
                       ? "the fill window does not mask the scale global's operand"
                       : "the fill window does not mask the terrain-graphics global's operand";
        default: return "neither the scale nor the terrain-graphics global: the fill window could not be read";
    }
}

// The word of a failed HostApi call, for the log: the loader's own log word where there is one.
const char* status_word(CivmlStatus s) {
    switch (s) {
        case CIVML_ERR_PHASE: return "phase";
        case CIVML_ERR_MISMATCH: return "offset-miss";
        case CIVML_ERR_NOT_FOUND: return "not-found";
        case CIVML_ERR_ARGUMENT: return "argument";
        case CIVML_ERR_DISABLED: return "disabled";
        case CIVML_ERR_CONFLICT: return "conflict";
        case CIVML_ERR_NOT_PERMITTED: return "not-permitted";
        case CIVML_ERR_UNSUPPORTED: return "unsupported";
        default: return "failed";
    }
}

void log_line(const CivmlHostApi* api, CivmlModule* self, uint32_t level, const char* text) {
    api->log(self, level, text);
}

}  // namespace

bool parse_bool(const char* text, bool* out) {
    if (text == nullptr || out == nullptr) {
        return false;
    }
    if (same_text(text, "true")) {
        *out = true;
        return true;
    }
    if (same_text(text, "false")) {
        *out = false;
        return true;
    }
    return false;
}

CivmlStatus Shell::disable(const char* reason, const char* detail) {
    if (disabled) {
        return CIVML_OK;
    }
    disabled = true;
    const CivmlStatus status = self_disable(self, api, reason, detail);
    // A module the loader had already disabled needs nothing more. A request it did not take (a core older than
    // the v1.0 table, or a handle it does not know) is returned to the caller, whose entry point returns it: a
    // non-zero return disables the module the loader's own way (CML-004 item 3).
    return status == CIVML_ERR_DISABLED ? CIVML_OK : status;
}

// Reads one boolean option into `*out`: absent leaves it (the documented default); present and exactly `true` or
// `false` sets it; anything else (or a read that failed) keeps the default and says so once.
bool Shell::read_bool_option(const char* key, bool* out) {
    char     text[16] = {};
    uint32_t len = 0;
    const CivmlStatus status = api->option_get(self, key, text, sizeof text, &len);
    if (status == CIVML_ERR_NOT_FOUND) {
        return true;  // absent: the documented default
    }
    bool value = false;
    if (status == CIVML_OK && parse_bool(text, &value)) {
        *out = value;
        return true;
    }
    // Present but not exactly `true` or `false`, or too long to be: a presentation fix keeps its documented
    // default and says so, rather than refusing to run over a stray option value.
    LogText line;
    line.put("option ");
    line.put(key);
    line.put(" is not exactly true or false (read status ");
    line.put(status_word(status));
    line.put("); using the default");
    log_line(api, self, CIVML_LOG_WARN, line.c_str());
    return false;
}

void Shell::read_options() {
    config = kDefaultConfig;
    read_bool_option("divider", &config.divider);
    read_bool_option("allow-unconfirmed-build", &config.allow_unconfirmed);
}

void Shell::log(uint32_t level, const char* text) const {
    if (api != nullptr && api->log != nullptr) {
        api->log(self, level, text);
    }
}

// The one reason a mandatory window can be absent from this build's table: the module disables itself whole.
CivmlStatus Shell::no_window(const char* name) {
    LogText detail;
    detail.put("no window ");
    detail.put(name);
    detail.put(" for build ");
    detail.put(build_label);
    return disable("no-signature", detail.c_str());
}

// Registers the mandatory detours, in table order (create, then fill). The loader checks each window against the live
// exe at code-ready, claims the bytes, applies all or none, and reverts them in reverse order (HOOK-001 items 2 and
// 7). A failure here leaves the first registration for the loader to drop with the disable, and places nothing.
CivmlStatus Shell::register_hooks() {
    if (!CIVML_HAS_FIELD(CivmlHostApi, api, detour) || api->detour == nullptr) {
        return disable("no-detour", "the loader's HostApi has no detour primitive");
    }
    // Every mandatory window first: a build missing any registers nothing. A detour belongs to the mandatory group
    // only (an optional entry that the loader failed to patch could not be left out without the whole module).
    for (uint32_t i = 0; i < fn_count; ++i) {
        if (fns[i].group != FnGroup::Mandatory) {
            if (fns[i].replacement != nullptr) {
                return disable("bad-table", "an optional entry is a detour");
            }
            continue;
        }
        fn[i].window = lookup(build_label, fns[i].window);
        if (fn[i].window == nullptr) {
            return no_window(fns[i].window);
        }
    }
    for (uint32_t i = 0; i < fn_count; ++i) {
        if (fns[i].group != FnGroup::Mandatory || fns[i].replacement == nullptr) {
            continue;
        }
        CivmlSite site = {};
        site.struct_size = sizeof site;
        site.image = CIVML_IMAGE_EXE;
        site.kind = CIVML_SITE_WINDOW;
        site.offset = 0u;
        site.window = fn[i].window;
        site.export_name = nullptr;
        const CivmlStatus status = api->detour(self, &site, fns[i].replacement, fns[i].original);
        if (status != CIVML_OK) {
            LogText detail;
            detail.put("detour ");
            detail.put(fns[i].window);
            detail.put(" refused (");
            detail.put(status_word(status));
            detail.put(")");
            return disable("detour-refused", detail.c_str());
        }
    }
    hooks_registered = true;
    return CIVML_OK;
}

CivmlStatus Shell::init(CivmlModule* handle, const CivmlHostApi* host, WindowLookupFn find_window,
                        const FnTable* table) {
    if (host == nullptr || find_window == nullptr) {
        return CIVML_ERR_ARGUMENT;
    }
    // The v1.0 table ends with request_disable; a shorter one is a core older than the fold of 2026-12-01
    // (civml_sdk.h), and a module that cannot be disabled cleanly does not start.
    if (!CIVML_HAS_FIELD(CivmlHostApi, host, request_disable) || host->log == nullptr || host->option_get == nullptr ||
        host->host_info == nullptr || host->site_verify == nullptr || host->request_disable == nullptr) {
        if (CIVML_HAS_FIELD(CivmlHostApi, host, log) && host->log != nullptr) {
            host->log(handle, CIVML_LOG_ERROR, "the loader's HostApi is older than ABI v1.0 (no request_disable); not starting");
        }
        return CIVML_ERR_UNSUPPORTED;
    }
    // The scale global is written through the loader (ABI 1.7). The descriptor asks 1.7, so the loader has refused an
    // older core before init; a table without the two calls is still not called through.
    if (!CIVML_HAS_FIELD(CivmlHostApi, host, data_write) || host->data_claim == nullptr || host->data_write == nullptr) {
        host->log(handle, CIVML_LOG_ERROR, "the loader's HostApi has no data_claim and data_write (ABI 1.7); not starting");
        return CIVML_ERR_UNSUPPORTED;
    }
    self = handle;
    api = host;
    lookup = find_window;
    inited = true;

    read_options();

    CivmlHostInfo info = {};
    info.struct_size = sizeof info;
    const CivmlStatus status = api->host_info(self, &info);
    if (status != CIVML_OK) {
        LogText detail;
        detail.put("host_info status ");
        detail.put(status_word(status));
        return disable("host-info", detail.c_str());
    }
    copy_whole(build_label, kBuildLabelCapacity, info.exe_build_label);  // the pointer is not kept (finding F4)
    image.base = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(info.exe_base));
    image.size = info.exe_image_size;

    LogText line;
    line.put("init build=");
    line.put(empty(build_label) ? "unknown" : build_label);
    line.put(" divider=");
    line.put(config.divider ? "true" : "false");
    log_line(api, self, CIVML_LOG_INFO, line.c_str());
    if (table == nullptr) {
        return CIVML_OK;
    }
    if (table->fns == nullptr || table->count > kMaxFns) {
        return disable("bad-table", "the function table is empty or too long");
    }
    fns = table->fns;
    fn_count = table->count;
    uint32_t gate_limit = 0;  // the mandatory entries' gates, judged in index order: one past the highest
    for (uint32_t i = 0; i < fn_count; ++i) {
        if (fns[i].group == FnGroup::Mandatory && fns[i].gate != kNoGate && fns[i].gate >= gate_limit) {
            gate_limit = fns[i].gate + 1;
        }
    }
    if (table->gates != nullptr) {
        this->gates = table->gates;
        gate_count = table->gate_count;
    } else {
        this->gates = recorded_gates(&gate_count);
    }
    const GateVerdict verdict = evaluate_gates(this->gates, gate_count, build_label, config.allow_unconfirmed, gate_limit);
    if (verdict.outcome != GateOutcome::Enabled) {
        LogText detail;
        if (verdict.outcome == GateOutcome::UnknownBuild) {
            detail.put("the loader does not recognise this exe build (");
            detail.put(empty(build_label) ? "no label" : build_label);
            detail.put("), so no detour is placed");
        } else if (verdict.outcome == GateOutcome::GateUnmet) {
            detail.put(verdict.detail);
            detail.put(" on build ");
            detail.put(build_label);
        } else {
            detail.put("build ");
            detail.put(build_label);
            detail.put(" is enabled only by allow-unconfirmed-build=true");
        }
        return disable(verdict.word, detail.c_str());
    }
    return register_hooks();
}

// The index of a group's "absence logged" flag; the mandatory group has a slot of its own and never sets it (it is all or
// nothing: a miss disables the module).
static uint32_t group_slot(FnGroup g) {
    return g == FnGroup::DirectCreate ? 0u : g == FnGroup::Oracle ? 1u : 2u;
}

// True when an entry of the optional group was found not ready (its WARN was logged, here or at an earlier delivery).
bool Shell::group_failed(FnGroup group) const {
    return group_warned[group_slot(group)];
}

bool Shell::group_ready(FnGroup group) const {
    uint32_t n = 0;
    for (uint32_t i = 0; i < fn_count && fns != nullptr; ++i) {
        if (fns[i].group == group) {
            if (!fn[i].ready) {
                return false;
            }
            ++n;
        }
    }
    return n != 0;
}

// An optional entry that is not available: not ready, and one WARN line the first time for its group, never a disable.
// The rest of the group is then not verified (a group is all or none).
void Shell::note_optional_absent(uint32_t i, const char* why) {
    fn[i].ready = false;
    fn[i].address = 0;
    fn[i].warned = true;
    bool& warned = group_warned[group_slot(fns != nullptr ? fns[i].group : FnGroup::DirectCreate)];
    if (warned) {
        return;
    }
    warned = true;
    LogText line;
    line.put("optional window ");
    line.put(fns != nullptr ? fns[i].window : "?");
    line.put(" not available (");
    line.put(why);
    line.put("); the fallback route is used");
    log_line(api, self, CIVML_LOG_WARN, line.c_str());
}

// The code-ready check. A detour the loader placed was verified by the loader against the original bytes at
// commit, immediately before it wrote its jump (SDK-001 "Registration and application"; HOOK-001 item 7), and
// the loader disabled the module there if it did not verify, so the module is not delivered code-ready after
// a miss. The module does NOT hash that window again: site_verify hashes the live bytes, and the first bytes
// of a detoured function now hold the loader's jump, so a window that masks them could never verify (found by
// the loader-hosted suite: the module disabled itself with offset-miss on its own detours). The kept address of a
// detoured entry is the image base plus the window's rva, range-checked inside the exe image. Every other entry
// is verified here with site_verify, whose answer is the address.
CivmlStatus Shell::preflight(const CivmlPhaseInfo* info) {
    if (empty(build_label)) {
        return disable("unknown-build", "the loader does not recognise this exe build, so there are no signature windows for it");
    }
    // Without a table (the lifecycle only) the two mandatory sites are verified, as they were before the table.
    const EngineFn  plain[2] = {{kWindowCreate, FnGroup::Mandatory, 0u, nullptr, nullptr},
                                {kWindowFill, FnGroup::Mandatory, 1u, nullptr, nullptr}};
    const EngineFn* list = fns != nullptr ? fns : plain;
    const uint32_t  n = fns != nullptr ? fn_count : 2u;
    uint32_t        mandatory = 0;
    uint32_t        optional_ready = 0;
    uint32_t        optional_total = 0;
    uint32_t         recorded_count = gate_count;
    const BuildGate* recorded = gates != nullptr ? gates : recorded_gates(&recorded_count);
    for (uint32_t i = 0; i < n; ++i) {
        const EngineFn& e = list[i];
        const bool      optional = e.group != FnGroup::Mandatory;
        if (optional) {
            ++optional_total;
            if (group_failed(e.group)) {
                fn[i].ready = false;  // the group is already out: not verified
                continue;
            }
            if (e.gate != kNoGate && gate_of(recorded, recorded_count, build_label, e.gate) != Gate::Lifted) {
                fn[i].window = nullptr;
                note_optional_absent(i, "gate-unmet");
                continue;
            }
        }
        fn[i].window = lookup(build_label, e.window);
        const CivmlWindow* window = fn[i].window;
        if (window == nullptr) {
            if (optional) {
                note_optional_absent(i, "no-signature");
                continue;
            }
            return no_window(e.window);
        }
        uint32_t address = 0;
        if (e.replacement != nullptr && hooks_registered) {
            // Placed by the loader: its jump is in the window's first bytes, so the window is not hashed again.
            if (window->rva >= image.size || window->length > image.size - window->rva) {
                return disable("verify-failed", "a detoured window lies outside the exe image");
            }
            address = image.base + window->rva;
        } else {
            CivmlSite site = {};
            site.struct_size = sizeof site;
            site.image = CIVML_IMAGE_EXE;
            site.kind = CIVML_SITE_WINDOW;
            site.offset = 0u;
            site.window = window;
            site.export_name = nullptr;
            void*             at = nullptr;
            const CivmlStatus status = api->site_verify(self, &site, &at);
            if (status != CIVML_OK) {
                if (optional) {
                    note_optional_absent(i, status == CIVML_ERR_MISMATCH ? "offset-miss" : "verify-failed");
                    continue;
                }
                LogText detail;
                detail.put("window ");
                detail.put(e.window);
                detail.put(" did not verify (");
                detail.put(status_word(status));
                detail.put(") on build ");
                detail.put(build_label);
                return disable(status == CIVML_ERR_MISMATCH ? "offset-miss" : "verify-failed", detail.c_str());
            }
            address = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(at));
        }
        fn[i].address = address;
        fn[i].ready = true;
        if (!optional) {
            ++mandatory;
        }
    }
    // An optional group is all or none: one entry out takes the entries verified before it out too.
    for (uint32_t i = 0; i < n; ++i) {
        if (list[i].group != FnGroup::Mandatory) {
            if (group_failed(list[i].group)) {
                fn[i].ready = false;
                fn[i].address = 0;
            } else if (fn[i].ready) {
                ++optional_ready;
            }
        }
    }
    code_ready = true;
    LogText line;
    line.put("code-ready build=");
    line.put(build_label);
    line.put_u32(" sites=", mandatory);
    line.put(" verified");
    if (optional_total != 0) {
        line.put_u32(" optional=", optional_ready);
        line.put_u32("/", optional_total);
    }
    if ((info->flags & CIVML_PHASE_F_LATE) != 0u) {
        line.put(" late=1");
    }
    log_line(api, self, CIVML_LOG_INFO, line.c_str());
    return CIVML_OK;
}

void Shell::note_d3d_ready() {
    d3d_ready = true;
    d3d_early = false;  // acted on: a second code-ready must not log it again (review finding F5)
    log_line(api, self, CIVML_LOG_INFO, "d3d-ready");
}

CivmlStatus Shell::on_phase(const CivmlPhaseInfo* info) {
    if (!inited || disabled || info == nullptr) {
        return CIVML_OK;
    }
    switch (info->phase) {
        case CIVML_PHASE_CODE_READY: {
            const CivmlStatus status = preflight(info);
            if (status == CIVML_OK && code_ready && d3d_early) {
                note_d3d_ready();  // d3d-ready had come first; now it can be acted on
            }
            return status;
        }
        case CIVML_PHASE_D3D_READY:
            if (!code_ready) {
                d3d_early = true;  // before code-ready the module does nothing: it only remembers
                return CIVML_OK;
            }
            note_d3d_ready();
            return CIVML_OK;
        default:
            // loaded, gamedll-mapped, gamedll-ready, python-ready, shutdown and any phase a later loader
            // adds: nothing to do for this fix
            return CIVML_OK;
    }
}

InputRefusal Shell::locate(const EngineMemory& mem) {
    if (!inited || disabled) {
        return InputRefusal::NoWindow;
    }
    if (!code_ready || !fn[kFnFill].ready || fn[kFnFill].window == nullptr) {
        return InputRefusal::NoWindow;
    }
    if (!globals_located) {
        const InputRefusal why = locate_globals(mem, *fn[kFnFill].window, fn[kFnFill].address, image, &globals);
        globals_located = why == InputRefusal::None;
        return why;
    }
    return InputRefusal::None;
}

CivmlStatus Shell::claim_scale(const EngineMemory& mem) {
    if (!inited || disabled || !code_ready || scale_claimed) {
        return CIVML_OK;
    }
    const InputRefusal why = locate(mem);
    if (why != InputRefusal::None) {
        return disable(input_refusal_word(why), unlocated_detail(why, fn[kFnFill].window));
    }
    const CivmlStatus status =
        api->data_claim(self, reinterpret_cast<void*>(static_cast<uintptr_t>(globals.scale)), sizeof(uint32_t));
    if (status != CIVML_OK) {
        LogText detail;
        detail.put("data_claim of the scale global refused (");
        detail.put(status_word(status));
        detail.put_u32(", status ", status);
        detail.put(")");
        return disable("scale-claim-refused", detail.c_str());
    }
    scale_claimed = true;
    return CIVML_OK;
}

bool Shell::read_inputs(const EngineMemory& mem, EngineInputs* out) {
    if (!inited || disabled || out == nullptr) {
        return false;  // a disabled module logs nothing and the stock path runs
    }
    InputRefusal why = locate(mem);
    EngineInputs fresh = {};
    if (why == InputRefusal::None) {
        why = read_engine_inputs(mem, globals, &fresh);
    }
    if (why != InputRefusal::None) {
        // One line for each distinct reason in a row: an engine whose inputs stay refused refuses on every fill,
        // and the log says it once until the reason changes or a fill succeeds.
        if (!refusal_logged || logged_refusal != why) {
            refusal_logged = true;
            logged_refusal = why;
            LogText line;
            line.put("fill inputs refused: ");
            line.put(input_refusal_word(why));
            line.put("; this fill is not drawn by the module");
            log_line(api, self, CIVML_LOG_ERROR, line.c_str());
        }
        return false;
    }
    refusal_logged = false;
    *out = fresh;
    return true;
}

void Shell::shutdown() {
    disabled = true;
}

}  // namespace minimap
}  // namespace civ4cef
