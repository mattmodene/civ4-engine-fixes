// modules/automation/core/command.h
//
// Purpose: the module half of the command channel, channel P (CEF-005 items 11 and 12; CDT-002 in civ4-debug-tools). On each due
//          tick on which the menu pump's call reached the console, the module calls AgentRepl's `automationNext()` through the loader's `python_call`, by name only and without the import flag (the
//          pump has just imported the console). AgentRepl answers 0 (nothing to hand over) or a command's integer code, and
//          hands a command over only while its `ENABLE` and `ENABLE_WRITE` both exist and only one a `#@ write` request
//          staged: that check is AgentRepl's own. The module needs no file, no import and no option for it.
//          The module acts on a code only when the kind it read on THAT tick is single player (`kind_allows_commands`,
//          core/session_kind.h; hotseat, network, PBEM and unknown are refused with `gate-kind`) and the vtable checks of
//          core/iface.h pass. An accepted command (a known code, single player) writes its intent BEFORE its first call
//          through the interface (review M1b), so a fault inside the exe's function, or a slot S4 has not yet confirmed
//          that lands on the wrong function, still leaves a line naming the command; the result follows the call:
//            automation: accepted command=<name> seq=<n>        (INFO, before any call)
//            automation: command=<name> seq=<n> result=<word>  (after the call, or alone for a refusal)
//          `seq` is the module's own count of commands handed over in this process (owner, 2026-12-08: AgentRepl's receipt in
//          its status file carries AgentRepl's sequence number; the harness matches the two by order, since channel P is serialised).
//          `result` is `called` (the checks passed and the exe call returned; the module reads no game state to judge the effect, so
//          it says nothing of it, which `quit` and the rest take later or never; the fill commands' guards read the terrain-graphics
//          pointer chain only to refuse a call, core/direct_fill.h), or the refusal: `gate-kind` (with ` kind=<k>`), `interface-not-captured`, `text-unknown`,
//          `slot-out-of-range`, `vtable-outside-image`, `vtable-outside-text`, `interface-null`, `route-removed` for the
//          retired code 3, a fill command's own word (`fill_word`, core/direct_fill.h), or `unknown-code` for a code outside
//          1..8 (`command_known`, with ` code=<n>` added).
//          A REFUSED COMMAND IS CONSUMED (review L5). AgentRepl hands a command over once; in hotseat (where the pump runs,
//          so the console is polled) the module answers it with its one refusal line and it is gone, as CEF-005 item 9 and
//          CDT-002's rule against stale commands want (a command left pending would act later, at a moment nobody chose).
//          So AgentRepl's `auto_taken` receipt means only "handed over". The module's confirmation that it RECEIVED a
//          command, which CEF-005 item 15's quit timer needs, is the `accepted` line for that seq: a refused command never
//          writes one.
//          The commands (CEF-005 item 14; AUT-002 records the load route), each making only the
//          calls it needs (review M1: the game's state, `isGameActive` and `GetWorldBuilderMode`, is read by no command,
//          because no command needs it; CEF-005 item 10 allows a read only for an accepted command):
//            1 `menu`       getInterfaceIFace, then exitingToMainMenu()            return to the main menu
//            2 `quit`       SetDone(true)                     the call the game's own Exit-to-Desktop makes; never any
//                                                             other way to end the process (CEF-005 item 14)
//            3 (retired)    none: code 3 was `load` (CEF-005 item 12; AUT-002 Decision 4). The module consumes it and refuses
//                           it with `route-removed`, before the kind check, with no `accepted` line and no call through
//                           the interface; the code stays reserved and is never reused. A named save is loaded by the
//                           console (AUT-002 Decision 2), not by the module.
//            4 `load-quick` QuickLoad()
//            5 `fill-light`   the exe's debug-menu routine "Rebuild Terrain Light": one direct terrain fill
//            6 `fill-rebuild` the exe's console routine `ReBuildTerrain`: a terrain rebuild, then one direct fill
//                           Both are FIX-001 row 15's triggers (core/direct_fill.h: located by hashed window, not through
//                           the interface; their own guards and refusal words). Each handed-over command makes at most one
//                           call, so one stage is one call.
//            7 `dismiss-popups`  clears the queued popups, closes the full-screen start and advisor screens that are open, and
//                           says what is left. Three steps, in this order, each by a published route (coverage table: AUT-003):
//                           (a) the engine's own `clearQueuedPopups()` on the screen-interface object (core/iface.h, slot 27, the
//                           call the game DLL itself makes when the active player's turn ends), so a popup still waiting in the
//                           queue never appears; (b) one call into the console, AgentRepl's `automationDismissPopups`, through
//                           the same `python_call` as `automationNext` (names only, no import flag), which hides the known
//                           Python screens that are up with `CyGInterfaceScreen(...).hideScreen()` (the Dawn of Man screen, the
//                           tech splash, the advisors) and returns how many it closed; (c) `isPopupUp()` and `isPopupQueued()`
//                           (slots 16 and 17) and the console's `automationScreensLeft` count what is still up. It never
//                           answers a popup: a modal engine popup (a choice such as choose-tech or choose-production, a
//                           confirmation, an event) has no published close call and is reported as left. Result fields, after
//                           `result=called`: ` closed=<n>` (screens hidden), ` cleared=<0|1>` (the queue clear was called) and
//                           ` left=<n>` (popups and screens still up or queued) or ` left=unknown` when a part could not be
//                           read, with ` native=<word>` naming the interface refusal when step (a) or (c) was refused.
//            8 `reveal-map` reveals every plot for the active player's team (AgentRepl's `automationRevealMap`, published
//                           `CyPlot.setRevealed(team, True, False, -1)` over `CyMap`, the call the shipped world-builder code
//                           makes); it returns the number of plots revealed, a negative result is `python-error`. A
//                           test aid: a fogged map gives the minimap compare no terrain to look at. Logs ` count=<n>`.
//                           A failed `python_call` is the pump's word for the status (`console-not-found` for an older console
//                           without the entry, `console-raised`, ...).
//          WHERE THE COMMANDS RUN (review M5). A command runs synchronously inside the loader's tick, after `automationNext`
//          returned. The THREAD is settled by the loader's delivery contract (HOST-002 in civ4-mod-loader, "Delivery
//          contract"): a tick is delivered only on the Python thread (the thread that returned from the
//          game DLL's `DLLPublishToPython`), outside the loader lock, never nested, never while a heartbeat, safe point,
//          phase, load event or bridge call runs; a test build of the loader saw every exe `timeGetTime` call on one thread,
//          the Python thread, in two launches `[observed: run log, cited in HOST-002]`. The POINT IN THE FRAME is not
//          settled: the tick runs inside a `timeGetTime` call made by exe code, and HOST-002 ("Frame boundary, exactly")
//          shows no particular point of a frame. The design offers no safer point to defer to: the tick is the module's only
//          context on the game's thread (phases are lifecycle moments, not per frame), so the commands run there and are
//          not deferred. What supports them there `[source: the published Caveman2Cosmos game-DLL source]`: the game DLL
//          itself calls these same entries (`SetDone(true)`, `exitingToMainMenu()`, `QuickLoad()`) from inside the exe's
//          own calls into it (a popup's button handler, the game's control handler), that is, mid-frame on the game thread,
//          not at a frame boundary. That shows the exe accepts them from its own input dispatch, not from an arbitrary
//          `timeGetTime` call site, which stays `[gap]` until S6 (`menu`) and S11 (`quit`) observe it
//          (modules/automation/INDEX.md, "Live verification items").
//          A failed `python_call` is one line per reason (the pump's words, `automation: channel refused reason=<word>`),
//          and the channel stays quiet until an answer clears it; it never disables the module and never ends the process.
//          No platform header, no allocation: restricted subset; tested natively with fakes.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_AUTOMATION_CORE_COMMAND_H
#define CIV4CEF_AUTOMATION_CORE_COMMAND_H

#include <stdint.h>

#include "modules/automation/core/direct_fill.h"
#include "modules/automation/core/iface.h"
#include "modules/automation/core/pump.h"
#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace automation {

// The console's hand-over entry (AgentRepl.automationNext) and its flags: no import, the pump's call on the same tick
// imported the console.
constexpr const char* kNextEntry = "automationNext";
constexpr uint32_t kNextCallFlags = 0;

// The result word of a retired code (code 3, `load`): the module consumes the code and refuses it, making no call
// (CEF-005 item 12; AUT-002 Decision 4).
constexpr const char* kRouteRemovedWord = "route-removed";

// The command codes AgentRepl hands over (CDT-002). Code 3 was `load`: retired, reserved, never reused; the module refuses it.
enum class Command : int32_t {
    None = 0, Menu = 1, Quit = 2, Load = 3, LoadQuick = 4, FillLight = 5, FillRebuild = 6, DismissPopups = 7, RevealMap = 8
};
// "menu", "quit", "load" (retired), "load-quick", "fill-light", "fill-rebuild", "dismiss-popups", "reveal-map", else "unknown"
const char* command_name(int32_t code);
// True for exactly the eight codes 1..8 (`Command::Menu` .. `Command::RevealMap`); 0 is no command, and every other value,
// negative or past 8, is unknown.
constexpr bool command_known(int32_t code) {
    return code >= static_cast<int32_t>(Command::Menu) && code <= static_cast<int32_t>(Command::RevealMap);
}

// The console functions the two Python commands call (names only): each returns a count, or a negative number for a failure.
constexpr const char* kDismissEntry = "automationDismissPopups";
constexpr const char* kScreensLeftEntry = "automationScreensLeft";   // dismiss-popups: how many known screens are still up, -1 unknown
constexpr const char* kRevealEntry = "automationRevealMap";
constexpr const char* kPythonErrorWord = "python-error";

// What the channel needs from the loader (the pump's port shape: `call` is `python_call`, `log` is `log`).
struct ChannelPort {
    void* ctx;
    CivmlStatus (*call)(void* ctx, const char* module, const char* function, uint32_t flags, int32_t* result);
    void (*log)(void* ctx, uint32_t level, const char* text);
};

class CommandChannel {
public:
    constexpr CommandChannel()
        : port_{nullptr, nullptr, nullptr}, iface_(nullptr), fill_(nullptr), polls_(0), handed_(0), done_(0), refused_(0),
          logged_(Refusal::None), count_(0), has_count_(false), dismissed_(false), closed_(0), cleared_(false), left_(-1),
          native_word_(nullptr) {}

    // Binds the port, the held interface and the direct-fill commands, and forgets every earlier state. `fill` may be null:
    // the fill commands then refuse with `text-unknown` and call nothing.
    void attach(const ChannelPort& port, const ExeInterface* iface, DirectFill* fill) {
        *this = CommandChannel();
        port_ = port;
        iface_ = iface;
        fill_ = fill;
    }

    // One tick, after the pump's: `reached` is whether the pump's call reached the console on this tick and `kind` the
    // session kind the pump read on this tick. Polls the console only when `reached`.
    void tick(bool reached, uint32_t kind);

    uint32_t polls() const { return polls_; }      // automationNext calls made
    uint32_t handed() const { return handed_; }    // non-zero codes handed over (the `seq` of the last one)
    uint32_t done() const { return done_; }        // commands carried out
    uint32_t refused() const { return refused_; }  // commands refused

private:
    void act(int32_t code, uint32_t kind);
    // The command's own calls; the code is known and live. True: called; `*word` is the result word either way.
    bool call(int32_t code, const char** word);
    void log_line(uint32_t level, const char* text);

    ChannelPort         port_;
    const ExeInterface* iface_;
    DirectFill*         fill_;
    uint32_t            polls_;
    uint32_t            handed_;
    uint32_t            done_;
    uint32_t            refused_;
    Refusal             logged_;          // the reason of the last channel refusal line (one line per reason until an answer)
    int32_t             count_;           // the count the last Python command returned (`count=<n>` on its result line)
    bool                has_count_;       // count_ belongs to the command being logged
    // `dismiss-popups`: what its three steps found (the result line's `closed=`, `cleared=`, `left=` and `native=`)
    bool                dismissed_;       // the fields below belong to the command being logged
    int32_t             closed_;          // screens the console hid
    bool                cleared_;         // clearQueuedPopups was called
    int32_t             left_;            // popups queued or up plus screens up after the steps; -1: a part could not be read
    const char*         native_word_;     // the first interface refusal word of the native steps, or null
    bool dismiss(const char** word);      // command 7: the three steps; false with the console's word when its call failed
};

}  // namespace automation
}  // namespace civ4cef

#endif  // CIV4CEF_AUTOMATION_CORE_COMMAND_H
