// modules/automation/core/session_kind.h
//
// Purpose: the agent-automation module's own reading of the session kind (CEF-005 item 9, AUT-001 Decision item 2): the two
//          predicates every feature of the module asks, in one place. The module reads the kind from the loader's session
//          gate on every tick and never relies on the verdict alone, because for a `state=none` module the loader's verdict
//          is active in a network, PBEM or unknown session when the user has set `multiplayer=on`, and always in hotseat.
//          `multiplayer=on` therefore lifts neither predicate. A refusal by either is logged with the reason word `gate-kind`
//          and the kind.
//            - The console pump runs in single player (the menu reads single player) and in hotseat.
//            - A command (`menu`, `quit`, `load-quick`) acts in single player only: hotseat is refused, as are
//              network, PBEM and unknown (the container rule never relaxes anything in a network, PBEM or hotseat game).
//          Header only, no platform header: restricted subset.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_AUTOMATION_CORE_SESSION_KIND_H
#define CIV4CEF_AUTOMATION_CORE_SESSION_KIND_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef {
namespace automation {

// The reason word of a refusal by kind, shared by the pump's and the commands' log lines.
constexpr const char* kGateKindWord = "gate-kind";

// The console pump: single player or hotseat.
constexpr bool kind_allows_pump(uint32_t kind) {
    return kind == CIVML_SESSION_SINGLE || kind == CIVML_SESSION_HOTSEAT;
}

// A command: single player only.
constexpr bool kind_allows_commands(uint32_t kind) {
    return kind == CIVML_SESSION_SINGLE;
}

}  // namespace automation
}  // namespace civ4cef

#endif  // CIV4CEF_AUTOMATION_CORE_SESSION_KIND_H
