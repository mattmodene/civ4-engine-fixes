// modules/minimap/core/build_gates.cpp
//
// Purpose: the recorded per-build gates of the minimap module and their evaluation (build_gates.h).
// Authors: Matt Modene (@mattmodene)

#include "modules/minimap/core/build_gates.h"

#include "vendor/loader/lib/fixkit/text.h"

using namespace civml;   // the loader's fix kit (vendor/loader/lib/fixkit/)

namespace civ4cef {
namespace minimap {

namespace {

// The one place the gates are recorded (build_gates.h has the evidence for each line).
constexpr BuildGate kRecorded[] = {
    {"steam-53869b61", {Gate::Lifted, Gate::Lifted, Gate::Lifted, Gate::Lifted}, false},
    {"gog-4a0c27e6", {Gate::Lifted, Gate::Lifted, Gate::Lifted, Gate::Lifted}, false},
};

// The detail the verdict names for each mandatory gate, by index.
constexpr const char* kUnmet[] = {"create unverified-calling-convention", "fill unverified-calling-convention"};
constexpr const char* kUnmetOther = "function unverified-calling-convention";  // a gate with no name of its own yet

}  // namespace

const BuildGate* recorded_gates(uint32_t* count) {
    *count = sizeof kRecorded / sizeof kRecorded[0];
    return kRecorded;
}

GateVerdict evaluate_gates(const BuildGate* table, uint32_t count, const char* label, bool allow_unconfirmed,
                           uint32_t n_fns) {
    if (label == nullptr || label[0] == '\0' || table == nullptr) {
        return {GateOutcome::UnknownBuild, "unknown-build", nullptr};
    }
    for (uint32_t i = 0; i < count; ++i) {
        if (!same_text(table[i].label, label)) {
            continue;
        }
        for (uint32_t f = 0; f < n_fns && f < kGateFns; ++f) {
            if (table[i].fn[f] != Gate::Lifted) {
                return {GateOutcome::GateUnmet, "gate-unmet", (f < 2 ? kUnmet[f] : kUnmetOther)};
            }
        }
        if (table[i].explicit_setting && !allow_unconfirmed) {
            return {GateOutcome::NeedsExplicitSetting, "explicit-setting", nullptr};
        }
        return {GateOutcome::Enabled, "enabled", nullptr};
    }
    return {GateOutcome::UnknownBuild, "unknown-build", nullptr};
}

GateVerdict evaluate_gates(const BuildGate* table, uint32_t count, const char* label, bool allow_unconfirmed) {
    return evaluate_gates(table, count, label, allow_unconfirmed, 2);
}

Gate gate_of(const BuildGate* table, uint32_t count, const char* label, uint32_t index) {
    if (label == nullptr || table == nullptr || index >= kGateFns) {
        return Gate::UnverifiedCallingConvention;
    }
    for (uint32_t i = 0; i < count; ++i) {
        if (same_text(table[i].label, label)) {
            return table[i].fn[index];
        }
    }
    return Gate::UnverifiedCallingConvention;
}

}  // namespace minimap
}  // namespace civ4cef
