// modules/automation/core/pump.h
//
// Purpose: the portable core of the agent-automation module's menu pump (CEF-005 items 8 and 25): what one loader tick
//          does. The pump reads the loader's session gate on EVERY tick before it calls (the module is `gamestate` and
//          declares the gate, CEF-005 item 9, so the loader refuses its Python calls while the verdict is inert, and the
//          verdict changes only when the module asks: a verdict kept from the menu would let a call through in a network
//          game started later). Only an active verdict goes on, and only for a single-player or hotseat kind
//          (`kind_allows_pump`, core/session_kind.h, the predicate shared with the commands): the loader
//          reports `active` for a network, PBEM or unknown session whenever the user sets `multiplayer=on`, so the module
//          refuses on the kind itself, with the reason word `gate-kind` and the kind in the line, and `multiplayer=on`
//          never lifts it (AUT-001 Decision). It then calls
//          AgentRepl's menu entry, `AgentRepl.onMenuTick`, through the loader's `python_call`, by NAME ONLY (SDK-003
//          item 14: the loader runs fixed text, the module supplies two names and a flag, never program text).
//          A refusal is logged once per reason, never ends the process and is retried with a growing delay. The loader's
//          HostApi is reached only through the small port below, so the logic is tested natively with a fake. No platform
//          header, no allocation, no library call: restricted subset (the loader's coding standard).
//          Nothing here, or anywhere in this module, ends the process (CEF-005 item 14): a clean quit is `SetDone(true)`
//          through the game's own interface (the `quit` command, core/command.h), and `tools/check-automation-no-exit.py` holds the
//          rule over the module's sources.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_AUTOMATION_CORE_PUMP_H
#define CIV4CEF_AUTOMATION_CORE_PUMP_H

#include <stdint.h>

#include "modules/automation/core/session_kind.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace automation {

// The two names the pump hands to `python_call`: the console's module and its menu entry. Both pass the loader's name
// grammar (1 to 64 of A-Z a-z 0-9 _, a letter or `_` first). The flag lets the loader import the module once when it is
// not in `sys.modules` yet (the console is not imported at the main menu in Caveman2Cosmos, CEF-005 Context).
constexpr const char* kConsoleModule = "AgentRepl";
constexpr const char* kMenuEntry = "onMenuTick";
constexpr uint32_t kMenuCallFlags = CIVML_PYCALL_IMPORT;

// What the pump needs from the loader. `ctx` is handed back to every function. Each maps to one HostApi function.
struct PumpPort {
    void* ctx;
    CivmlStatus (*gate)(void* ctx, uint32_t* verdict, uint32_t* kind);
    CivmlStatus (*call)(void* ctx, const char* module, const char* function, uint32_t flags, int32_t* result);
    void (*log)(void* ctx, uint32_t level, const char* text);
};

// Why a tick did not reach the console. The words are the log vocabulary (`reason_word`).
enum class Refusal : uint8_t {
    None = 0,
    GateInert,        // the gate's verdict is inert for a game it could read: a network or PBEM game (the line names the kind)
    GateUnknown,      // the gate's verdict is inert because the game could not answer (kind unknown): the menu's open question
    GateKind,         // the verdict is active but the kind is not single or hotseat (`multiplayer=on` made it so): the module's own refusal, AUT-001
    GateStatus,       // the session_gate call itself failed
    NotReady,         // CIVML_ERR_PHASE: the bridge is not published, or the readiness test has not passed
    LoaderLock,       // CIVML_ERR_LOADER_LOCK
    Unsupported,      // CIVML_ERR_UNSUPPORTED: the bridge is off or failed
    NotPermitted,     // CIVML_ERR_NOT_PERMITTED: the gate went inert for this game
    NotFound,         // CIVML_ERR_NOT_FOUND: no such module (not importable) or no such function
    PythonError,      // CIVML_ERR_PYTHON: the import or the call raised, or the result was not an integer
    Other,            // any other status (an argument error would be a bug of this module)
};
const char* reason_word(Refusal r);
// The refusal a failed `python_call` status stands for (shared with the command channel, core/command.h).
Refusal refusal_of_status(CivmlStatus st);

class MenuPump {
public:
    constexpr MenuPump()
        : port_{nullptr, nullptr, nullptr, nullptr}, due_(0), delay_ms_(0), failures_(0), calls_(0), answers_(0),
          refusals_(0), gate_reads_(0), kind_(CIVML_SESSION_UNKNOWN), have_due_(false), stopped_(false), answered_(false),
          reached_(false), logged_(Refusal::None) {}

    // Binds the port and forgets every earlier state: a pump starts clean each time the module initialises.
    void attach(const PumpPort& port) {
        *this = MenuPump();
        port_ = port;
    }

    // One loader tick. `now_ms` is the exe's 32-bit millisecond clock (wraps after 49.7 days: only differences are used).
    void tick(uint32_t now_ms);

    // True once the loader reported the module disabled: the pump then does nothing, ever.
    bool stopped() const { return stopped_; }
    uint32_t calls() const { return calls_; }         // python_call attempts made
    uint32_t answers() const { return answers_; }     // attempts that reached the console
    uint32_t refusals() const { return refusals_; }   // ticks that were refused (any reason), including a refused gate read
    uint32_t gate_reads() const { return gate_reads_; }   // session_gate calls: one for every tick that was due
    // What the LAST tick did, for the command channel that runs after it on the same tick (core/command.h): whether the pump
    // call reached the console on that tick, and the session kind the gate gave on that tick (UNKNOWN when it read none).
    bool reached_console() const { return reached_; }
    uint32_t kind() const { return kind_; }

private:
    void refuse(Refusal why, CivmlStatus status, uint32_t now_ms, uint32_t kind = CIVML_SESSION_UNKNOWN, bool with_kind = false);
    void log_line(uint32_t level, const char* text);

    PumpPort port_;
    uint32_t due_;          // the next attempt is not before this clock value
    uint32_t delay_ms_;     // the delay set by the last refusal, 0 for the first
    uint32_t failures_;     // consecutive refused ticks
    uint32_t calls_;
    uint32_t answers_;
    uint32_t refusals_;
    uint32_t gate_reads_;
    uint32_t kind_;         // the kind read on the last tick
    bool     have_due_;
    bool     stopped_;
    bool     answered_;     // an answer has been logged since the last refusal
    bool     reached_;      // the last tick's call reached the console
    Refusal  logged_;       // the reason of the last refusal line (one line per reason until an answer)
};

constexpr uint32_t kRetryStartMs = 250;    // the delay after the second refusal in a row (the first is retried at the next tick)
constexpr uint32_t kRetryCeilingMs = 30000;

}  // namespace automation
}  // namespace civ4cef

#endif  // CIV4CEF_AUTOMATION_CORE_PUMP_H
