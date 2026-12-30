// modules/pak-mapping/core/pak_mapping.h
//
// Purpose: the portable logic of the pak-mapping module (FIX-004; docs/pak-mapping-fix-design.md): the windows it uses and what it takes
//          from each, the resolution of its sites (all or nothing) with the claim of the flag byte and the displacement of the patched
//          call, what is done when the patched call is reached, and that call's log line. No platform header, no engine call: the loader
//          and the two ini lookups come in as function pointers, so all of it is tested natively against fakes. Both writes to game data
//          (the flag byte and the ini object's current group) go through `Engine::write`, the loader's `data_write`; there is no store.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_PAK_MAPPING_H
#define CIV4CEF_PAK_MAPPING_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_sdk.h"

namespace civ4cef::pak_mapping {

// The builds the module runs on.
constexpr const char* kBuildLabelSteam = "steam-53869b61";
constexpr const char* kBuildLabelGog   = "gog-4a0c27e6";

// The window names (the .sighash file stems under signatures/exe-<build label>/).
constexpr const char* kWindowCatalogCall   = "pak-mapping-catalog-call";
constexpr const char* kWindowKeyRead       = "pak-mapping-key-read";
constexpr const char* kWindowFlagStore     = "pak-mapping-flag-store";
constexpr const char* kWindowFlagLoad      = "pak-mapping-flag-load";
constexpr const char* kWindowMapGate       = "pak-mapping-map-gate";   // verified only: the code that reads the flag's effect
constexpr const char* kWindowSectionLookup = "pak-mapping-section-lookup";
constexpr const char* kWindowKeyLookup     = "pak-mapping-key-lookup";

// Offsets the windows pin (design 3.2): the call's displacement field in `catalog-call`, the flag's address in `flag-store` and
// `flag-load`.
constexpr uint32_t kCallFieldOffset = 0x10;
constexpr uint32_t kStoreFlagOffset = 0x3a;
constexpr uint32_t kLoadFlagOffset  = 0x2c;
// The ini data object's member in the application object (pinned by `key-read`) and the object's current group (pinned by
// `section-lookup`).
constexpr uint32_t kDataOffset  = 0x94;
constexpr uint32_t kGroupOffset = 0x14;

// ---- The decision ----

enum class Found : uint8_t { unread, found, absent };

enum class Reason : uint8_t {
    no_object,          // the application object, the data object or the flag address is null
    unexpected_byte,    // the flag byte is not 1
    group_refused,      // the loader refused a write of the current group (the probe or the restore)
    section_absent,
    key_absent,
    ini_keeps_mapping,  // the key's value is 0
    ini_disables,       // the key's value is nonzero: the one case that writes 0 to the flag byte
    write_refused,      // that write was refused
};

// What happened to the ini object's current group.
enum class Group : uint8_t {
    unread,         // no lookup was due
    probe_refused,  // the write of the group's own value was refused: no lookup, no write
    unchanged,      // the lookups left it as it was: no write
    restored,
    refused,        // the restore was refused: the group stays as the lookup left it, the flag is left alone
};

// The engine's two lookups (design 1.1) and the loader's `data_write`. `section` selects the group and reports whether it exists;
// `key` reads the selected group; `write` is the only way either write to game data is made.
struct Engine {
    void* context;
    bool (*section)(void* context, const char* section_name, void* data);
    bool (*key)(void* context, void* data, const char* key_name, int32_t* out);
    CivmlStatus (*write)(void* context, uint32_t address, const void* expected, const void* value, uint32_t length);
};

struct Outcome {
    Reason      reason;
    Group       group;
    int32_t     byte_before;  // -1: not read
    int32_t     byte_after;   // -1: not read
    Found       section;
    Found       key;
    int32_t     value;        // meaningful only when key == found
    bool        stored;       // the flag byte was written
    CivmlStatus status;       // of the refused write; CIVML_OK when none was refused
};

// What the patched call does before it goes on. `app` is the application object the start-up function holds; `flag` is read here and
// written only through `engine.write` at `flag_address`. Before any lookup the current group's own value is written back to it: a
// refusal means a restore could not be made, so nothing is looked up. The flag byte is written only when the group is as it was.
Outcome on_catalog_call(const uint8_t* app, const volatile uint8_t* flag, uint32_t flag_address, const Engine& engine);

// Whether the outcome is a refusal (logged at WARN).
bool is_refusal(const Outcome& outcome);

// `catalog-call: byte-before=<n|none> byte-after=<n|none> section=<..> key=<..> value=<n|none> wrote=<0|nothing> reason=<word>
// group=<word>`, with ` status=<n>` after a refused write.
void format_catalog_call(const Outcome& outcome, char* out, uint32_t capacity);

// ---- Sites ----

struct Sites {
    uint32_t call_field;      // the address of the call's 4-byte displacement
    uint32_t call_target;     // where the unpatched call goes
    uint32_t flag;            // the flag byte's address
    uint32_t section_lookup;
    uint32_t key_lookup;
};

// What the registration needs of the module: its own table, the loader's read-only verification (the window's address on success),
// a 4-byte read of the verified code, the loader's data claim, its patch and its log.
struct Port {
    void* context;
    const CivmlWindow* (*window)(void* context, const char* name);
    bool (*verify)(void* context, const CivmlWindow& window, uint32_t* address);
    uint32_t (*read32)(void* context, uint32_t address);
    CivmlStatus (*claim)(void* context, uint32_t address, uint32_t length);
    CivmlStatus (*patch)(void* context, const CivmlWindow& window, uint32_t offset, const uint8_t* bytes, uint32_t length);
    void (*log)(void* context, uint32_t level, const char* text);
};

// Verifies every window, checks that the two flag addresses agree, claims the flag byte and registers the one patch that points the
// call at `stub`. `sites` is filled before the patch is registered. Any failure logs one WARN line, registers no patch and returns
// false; the claim comes first, so a refused claim leaves no patch.
// `window_storage` keeps the patched window's description: it must live as long as the process.
bool register_patch(const Port& port, const char* build_label, uint32_t stub, CivmlWindow* window_storage, Sites* sites);

}  // namespace civ4cef::pak_mapping

#endif  // CIV4CEF_PAK_MAPPING_H
