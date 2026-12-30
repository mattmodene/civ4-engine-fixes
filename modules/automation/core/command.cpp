// modules/automation/core/command.cpp
//
// Purpose: channel P's module half and the command codes 1 to 8 (modules/automation/core/command.h; code 3 is retired and only
//          refused). Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "modules/automation/core/command.h"

#include "vendor/loader/lib/fixkit/text.h"
#include "modules/automation/core/session_kind.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace automation {

const char* command_name(int32_t code) {
    switch (code) {
        case static_cast<int32_t>(Command::Menu): return "menu";
        case static_cast<int32_t>(Command::Quit): return "quit";
        case static_cast<int32_t>(Command::Load): return "load";
        case static_cast<int32_t>(Command::LoadQuick): return "load-quick";
        case static_cast<int32_t>(Command::FillLight): return "fill-light";
        case static_cast<int32_t>(Command::FillRebuild): return "fill-rebuild";
        case static_cast<int32_t>(Command::DismissPopups): return "dismiss-popups";
        case static_cast<int32_t>(Command::RevealMap): return "reveal-map";
        default: return "unknown";
    }
}

void CommandChannel::log_line(uint32_t level, const char* text) {
    if (port_.log != nullptr) {
        port_.log(port_.ctx, level, text);
    }
}

void CommandChannel::tick(bool reached, uint32_t kind) {
    if (!reached || port_.call == nullptr || iface_ == nullptr) {
        return;
    }
    int32_t code = 0;
    ++polls_;
    const CivmlStatus st = port_.call(port_.ctx, kConsoleModule, kNextEntry, kNextCallFlags, &code);
    if (st != CIVML_OK) {
        // An older console without automationNext answers not-found; one line per reason until an answer clears it.
        const Refusal why = refusal_of_status(st);
        if (why != logged_) {
            LogText line;
            line.put("automation: channel refused reason=");
            line.put(reason_word(why));
            line.put_u32(" status=", st);
            log_line(why == Refusal::NotReady || why == Refusal::LoaderLock ? CIVML_LOG_INFO : CIVML_LOG_WARN, line.buf);
            logged_ = why;
        }
        return;
    }
    logged_ = Refusal::None;
    if (code == static_cast<int32_t>(Command::None)) {
        return;   // nothing handed over: no call, no line
    }
    act(code, kind);
}

bool CommandChannel::dismiss(const char** word) {
    dismissed_ = true;
    // (a) the engine's own queue clear: a popup still waiting never appears. It answers no popup.
    const IfaceRefusal clear = iface_->clear_queued_popups();
    cleared_ = clear == IfaceRefusal::None;
    native_word_ = cleared_ ? nullptr : iface_word(clear);
    // (b) the console hides the known Python screens that are up (the Dawn of Man screen, the splash, the advisors)
    int32_t closed = 0;
    const CivmlStatus st = port_.call(port_.ctx, kConsoleModule, kDismissEntry, kNextCallFlags, &closed);
    if (st != CIVML_OK) {
        *word = reason_word(refusal_of_status(st));
        return false;
    }
    if (closed < 0) {
        *word = kPythonErrorWord;
        return false;
    }
    closed_ = closed;
    // (c) what is still up or queued: the engine's popups, then the screens the console knows
    bool up = false;
    bool queued = false;
    const IfaceRefusal a = iface_->popup_up(&up);
    const IfaceRefusal b = iface_->popup_queued(&queued);
    int32_t screens = -1;
    const CivmlStatus st2 = port_.call(port_.ctx, kConsoleModule, kScreensLeftEntry, kNextCallFlags, &screens);
    if (native_word_ == nullptr && a != IfaceRefusal::None) {
        native_word_ = iface_word(a);
    }
    if (native_word_ == nullptr && b != IfaceRefusal::None) {
        native_word_ = iface_word(b);
    }
    const bool known = a == IfaceRefusal::None && b == IfaceRefusal::None && st2 == CIVML_OK && screens >= 0;
    left_ = known ? static_cast<int32_t>(up) + static_cast<int32_t>(queued) + screens : -1;
    *word = iface_word(IfaceRefusal::None);
    return true;
}

bool CommandChannel::call(int32_t code, const char** word) {
    IfaceRefusal r = IfaceRefusal::None;
    switch (static_cast<Command>(code)) {
        case Command::Menu: r = iface_->exiting_to_main_menu(nullptr); break;
        case Command::Quit: r = iface_->set_done(true); break;
        case Command::LoadQuick: r = iface_->quick_load(); break;
        case Command::FillLight:
        case Command::FillRebuild: {
            const FillRefusal f = fill_ == nullptr ? FillRefusal::TextUnknown
                                                   : fill_->run(code == static_cast<int32_t>(Command::FillLight)
                                                                    ? FillRoutine::Light
                                                                    : FillRoutine::Rebuild);
            *word = fill_word(f);
            return f == FillRefusal::None;
        }
        case Command::DismissPopups: return dismiss(word);
        case Command::RevealMap: {
            // Python commands: one named call into the console, no interface slot. A negative result is the console's own failure.
            int32_t n = 0;
            const CivmlStatus st = port_.call(port_.ctx, kConsoleModule, kRevealEntry, kNextCallFlags, &n);
            if (st != CIVML_OK) {
                *word = reason_word(refusal_of_status(st));
                return false;
            }
            if (n < 0) {
                *word = kPythonErrorWord;
                return false;
            }
            count_ = n;
            has_count_ = true;
            *word = iface_word(IfaceRefusal::None);
            return true;
        }
        case Command::Load:   // retired: act() refuses it before any call, so it never reaches here
        case Command::None: break;
    }
    *word = iface_word(r);
    return r == IfaceRefusal::None;
}

void CommandChannel::act(int32_t code, uint32_t kind) {
    const uint32_t seq = ++handed_;
    const bool known = command_known(code);
    const bool retired = code == static_cast<int32_t>(Command::Load);
    const bool kind_refused = known && !retired && !kind_allows_commands(kind);
    const char* word = nullptr;
    bool ok = false;
    has_count_ = false;
    dismissed_ = false;
    native_word_ = nullptr;
    if (!known) {
        word = "unknown-code";
    } else if (retired) {
        // CEF-005 item 12 and AUT-002 Decision 4: code 3 was `load`, which is retired and never reused. It is consumed and
        // refused before the kind check, with no `accepted` line and no call through the interface.
        word = kRouteRemovedWord;
    } else if (kind_refused) {
        // AUT-001: the kind read on this tick, never the loader's verdict alone; `multiplayer=on` does not lift it.
        word = kGateKindWord;
    } else {
        // Accepted: say so before the first call through the interface (review M1b), so a fault inside it leaves a trace.
        LogText intent;
        intent.put("automation: accepted command=");
        intent.put(command_name(code));
        intent.put_u32(" seq=", seq);
        log_line(CIVML_LOG_INFO, intent.buf);
        ok = call(code, &word);
    }
    if (ok) {
        ++done_;
    } else {
        ++refused_;
    }
    LogText line;
    line.put("automation: command=");
    line.put(command_name(code));
    line.put_u32(" seq=", seq);
    line.put(" result=");
    line.put(word);
    if (ok && has_count_) {
        line.put_u32(" count=", static_cast<uint32_t>(count_));
    }
    if (ok && dismissed_) {
        line.put_u32(" closed=", static_cast<uint32_t>(closed_));
        line.put_u32(" cleared=", cleared_ ? 1u : 0u);
        if (left_ >= 0) {
            line.put_u32(" left=", static_cast<uint32_t>(left_));
        } else {
            line.put(" left=unknown");
        }
        if (native_word_ != nullptr) {
            line.put(" native=");
            line.put(native_word_);
        }
    }
    if (!known) {
        line.put(" code=");
        if (code < 0) {
            line.put("-");
            line.put_u32(nullptr, 0u - static_cast<uint32_t>(code));
        } else {
            line.put_u32(nullptr, static_cast<uint32_t>(code));
        }
    }
    if (kind_refused) {
        line.put_u32(" kind=", kind);
    }
    log_line(ok ? CIVML_LOG_INFO : CIVML_LOG_WARN, line.buf);
}

}  // namespace automation
}  // namespace civ4cef
