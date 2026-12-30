// modules/pak-mapping/stub.h
//
// Purpose: the module's three pieces of assembly (stub.cpp) and the two symbols the stub reaches: the C++ function it calls and the
//          address it jumps on to. Tested as real 32-bit code under Wine (tests/pak-mapping/test_stub_win.cpp, which supplies both).
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_PAK_MAPPING_STUB_H
#define CIV4CEF_PAK_MAPPING_STUB_H

#include <stdint.h>

extern "C" {

// The patched call's new target. Saves every general register and the flags, clears the direction flag, aligns the stack to 16,
// calls civ4cef_pakmap_on_catalog_call with the caller's EBP, restores everything and jumps to civ4cef_pakmap_target. Never
// called from C++.
void civ4cef_pakmap_stub(void);

// The engine's section lookup at `function`: EBX = section name, EDI = data, no stack argument. Returns its AL as 0 or 1.
uint32_t civ4cef_pakmap_section(uint32_t function, const char* section_name, void* data);

// The engine's key lookup at `function`: EBX = data, EDI = key name, `out` on the stack, popped by the callee. Returns its AL as
// 0 or 1. No register is assumed to survive the call: EBX, ESI, EDI and EBP are saved here and reached through ESP alone.
uint32_t civ4cef_pakmap_key(uint32_t function, void* data, const char* key_name, int32_t* out);

// Defined by module.cpp (and by the Wine test).
extern uint32_t civ4cef_pakmap_target;
void            civ4cef_pakmap_on_catalog_call(uint32_t app);

}  // extern "C"

#endif  // CIV4CEF_PAK_MAPPING_STUB_H
