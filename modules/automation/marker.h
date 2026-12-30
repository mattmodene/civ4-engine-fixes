// modules/automation/marker.h
//
// Purpose: the one place that defines the marker string the agent-automation module embeds in its DLL (a string constant
//          the linker keeps, as oracle.cpp's kOracleMarker is). tools/check-no-automation.py fails any default-release DLL
//          (any DLL under build/ outside the module's own build root), any `make stage-play` or `make stage-test` tree and the
//          default bundle archive that holds this string, ASCII or UTF-16LE, and `check-automation-package` requires it,
//          on exactly one DLL, in the developer stage: automation code ships only in the separate developer archive
//          (CEF-005). The gate's needle in tools/check-no-automation.py must equal this string (the self-test
//          `selftest-automation-gate` checks that). C and C++ safe, no includes.
// Authors: Matt Modene (@mattmodene)
#ifndef CIV4CEF_AUTOMATION_MARKER_H
#define CIV4CEF_AUTOMATION_MARKER_H

#define CIV4CEF_AUTOMATION_MARKER "CIV4CEF-TEST-AUTOMATION"

// Retention rule: the linker (--gc-sections) drops an unreferenced string, so the module MUST both define the marker
// as an object (CIV4CEF_AUTOMATION_MARKER_DEFINE, at file scope in one source file) and read it from code an export
// reaches (CIV4CEF_AUTOMATION_MARKER_TOUCH, in module_describe or module_init). `make check-automation-marker`
// (part of `make gates`) fails once modules/automation/module.mk exists and no source uses both; the module's own
// build target must also run `tools/check-no-automation.py --require` on its DLL.
#ifdef __cplusplus
#define CIV4CEF_AUTOMATION_MARKER_DEFINE \
    extern "C" { extern const char civ4cef_automation_marker[]; const char civ4cef_automation_marker[] = CIV4CEF_AUTOMATION_MARKER; }
#define CIV4CEF_AUTOMATION_MARKER_DECLARE extern "C" const char civ4cef_automation_marker[]
#else
#define CIV4CEF_AUTOMATION_MARKER_DEFINE const char civ4cef_automation_marker[] = CIV4CEF_AUTOMATION_MARKER
#define CIV4CEF_AUTOMATION_MARKER_DECLARE extern const char civ4cef_automation_marker[]
#endif
// Reads the first byte through a volatile pointer, so the object is referenced and cannot be dropped.
#define CIV4CEF_AUTOMATION_MARKER_TOUCH() (*(const volatile char*)civ4cef_automation_marker)

#endif
