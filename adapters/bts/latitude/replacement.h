// adapters/bts/latitude/replacement.h
//
// Purpose: the stock latitude adapter's one replacement function and the two values it reads, declared so the native
//          tests can drive the function the way the game's callers would (module.cpp defines them). Not part of any
//          interface another DLL uses. Restricted subset.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_ADAPTERS_BTS_LATITUDE_REPLACEMENT_H
#define CIV4CEF_ADAPTERS_BTS_LATITUDE_REPLACEMENT_H

#include <stdint.h>

#include "vendor/loader/sdk/civml_thiscall.h"

namespace civ4cef {
namespace bts_latitude {

// The matched build's row offset (set by module_init before the detour is placed), and where the loader put the
// original function (the SDK's `original_out`).
extern uint32_t g_row_offset;
extern void*    g_original;

// The plot's latitude function, as the game's callers reach it (a member function: the plot in ECX, no stack
// arguments, whole degrees in EAX). The band's value when the library has one for the plot's row; otherwise the
// original's answer, unchanged.
int32_t CIVML_THISCALL latitude_replacement(void* plot);

}  // namespace bts_latitude
}  // namespace civ4cef

#endif  // CIV4CEF_ADAPTERS_BTS_LATITUDE_REPLACEMENT_H
