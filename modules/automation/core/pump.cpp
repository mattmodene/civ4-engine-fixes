// modules/automation/core/pump.cpp
//
// Purpose: the menu pump of the agent-automation module (modules/automation/core/pump.h): the gate read, the named
//          Python call, the refusal handling with its delay. Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "modules/automation/core/pump.h"

#include "vendor/loader/lib/fixkit/text.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace automation {

const char* reason_word(Refusal r) {
    switch (r) {
        case Refusal::None: return "none";
        case Refusal::GateInert: return "gate-inert";
        case Refusal::GateUnknown: return "gate-unknown";
        case Refusal::GateKind: return kGateKindWord;
        case Refusal::GateStatus: return "gate-refused";
        case Refusal::NotReady: return "bridge-not-ready";
        case Refusal::LoaderLock: return "loader-lock";
        case Refusal::Unsupported: return "bridge-unsupported";
        case Refusal::NotPermitted: return "not-permitted";
        case Refusal::NotFound: return "console-not-found";
        case Refusal::PythonError: return "console-raised";
        case Refusal::Other: return "refused";
    }
    return "refused";
}

Refusal refusal_of_status(CivmlStatus st) {
    switch (st) {
        case CIVML_ERR_PHASE: return Refusal::NotReady;
        case CIVML_ERR_LOADER_LOCK: return Refusal::LoaderLock;
        case CIVML_ERR_UNSUPPORTED: return Refusal::Unsupported;
        case CIVML_ERR_NOT_PERMITTED: return Refusal::NotPermitted;
        case CIVML_ERR_NOT_FOUND: return Refusal::NotFound;
        case CIVML_ERR_PYTHON: return Refusal::PythonError;
        default: return Refusal::Other;
    }
}

namespace {

// The bridge not being ready yet is the normal state of the first ticks; every other refusal is worth a warning.
uint32_t level_of(Refusal r) {
    return r == Refusal::NotReady || r == Refusal::LoaderLock ? CIVML_LOG_INFO : CIVML_LOG_WARN;
}

}  // namespace

void MenuPump::log_line(uint32_t level, const char* text) {
    if (port_.log != nullptr) {
        port_.log(port_.ctx, level, text);
    }
}

void MenuPump::refuse(Refusal why, CivmlStatus status, uint32_t now_ms, uint32_t kind, bool with_kind) {
    ++refusals_;
    ++failures_;
    answered_ = false;
    if (why != logged_) {   // one line per reason, until an answer clears it
        LogText line;
        line.put("menu-pump refused reason=");
        line.put(reason_word(why));
        if (with_kind) {   // the session kind the gate read (0 unknown, 1 single, 2 network, 3 hotseat, 4 PBEM): the live run's answer
            line.put_u32(" kind=", kind);
        }
        line.put_u32(" status=", status);
        log_line(level_of(why), line.buf);
        logged_ = why;
    }
    // The first refusal is retried at the next tick; after that the delay doubles from kRetryStartMs to the ceiling.
    delay_ms_ = failures_ <= 1 ? 0u : (delay_ms_ < kRetryStartMs ? kRetryStartMs : delay_ms_ * 2u);
    if (delay_ms_ > kRetryCeilingMs) {
        delay_ms_ = kRetryCeilingMs;
    }
    due_ = now_ms + delay_ms_;
    have_due_ = delay_ms_ != 0u;
}

void MenuPump::tick(uint32_t now_ms) {
    reached_ = false;
    kind_ = CIVML_SESSION_UNKNOWN;
    if (stopped_ || port_.call == nullptr || port_.gate == nullptr) {
        return;
    }
    // Wrap-safe: the clock is a 32-bit millisecond tick, so only the signed difference means "not yet".
    if (have_due_ && static_cast<int32_t>(now_ms - due_) < 0) {
        return;
    }
    // The gate is read on every due tick, never kept: the loader's verdict changes only when this module asks, so a verdict
    // taken at the menu would still say active in a network game started afterwards. Reading it is three boolean reads in
    // the game's Python, at most four times a second; a refusal's delay (below) keeps an inert or unknown game from being
    // asked each tick.
    uint32_t verdict = CIVML_GATE_INERT;
    uint32_t kind = CIVML_SESSION_UNKNOWN;
    ++gate_reads_;
    const CivmlStatus gs = port_.gate(port_.ctx, &verdict, &kind);
    kind_ = gs == CIVML_OK ? kind : CIVML_SESSION_UNKNOWN;
    if (gs == CIVML_ERR_DISABLED) {
        stopped_ = true;
        return;
    }
    if (gs != CIVML_OK) {
        refuse(Refusal::GateStatus, gs, now_ms);
        return;
    }
    if (verdict != CIVML_GATE_ACTIVE) {
        refuse(kind == CIVML_SESSION_UNKNOWN ? Refusal::GateUnknown : Refusal::GateInert, CIVML_OK, now_ms, kind, true);
        return;
    }
    // AUT-001: the loader reports `active` for a network, PBEM or unknown session whenever the user sets `multiplayer=on`
    // (a state=none module), so the verdict alone never lets a call through: only a single-player or hotseat game does.
    if (!kind_allows_pump(kind)) {
        refuse(Refusal::GateKind, CIVML_OK, now_ms, kind, true);
        return;
    }
    int32_t result = 0;
    ++calls_;
    const CivmlStatus st = port_.call(port_.ctx, kConsoleModule, kMenuEntry, kMenuCallFlags, &result);
    if (st == CIVML_OK) {
        ++answers_;
        reached_ = true;
        failures_ = 0;
        delay_ms_ = 0;
        have_due_ = false;
        logged_ = Refusal::None;
        if (!answered_) {   // one line for the first answer after start or after a refusal
            LogText line;
            line.put_u32("menu-pump answered calls=", calls_);
            log_line(CIVML_LOG_INFO, line.buf);
            answered_ = true;
        }
        return;
    }
    if (st == CIVML_ERR_DISABLED) {
        stopped_ = true;
        return;
    }
    refuse(refusal_of_status(st), st, now_ms);
}

}  // namespace automation
}  // namespace civ4cef
