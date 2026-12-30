# mk/fixkit.mk
#
# Purpose: the fix kit's library (CML-005 items 1 and 7; moved from civ4-engine-fixes), `lib/fixkit`: the log-line
#          builder, the all-or-nothing self-disable and the DLL entry point every module DLL names to the linker;
#          its header-only parts (text.h, fmath.h, bytes.h, mod_gate.h, engine_call.h, pe_text.h, window_scan.h) are
#          included where wanted. A module links it by naming `fixkit` in the ARCHIVES argument of add_dll (before
#          `sigtable`, dependants first). The register-convention call shim (lib/fixkit/regcall.cpp) is in the
#          library but pulled into a DLL only by a module that references it.
#          Relocatable like mk/common.mk, which it needs first: the sources are named under LOADER_PREFIX (empty
#          here, `vendor/loader/` in a consumer), and a consumer compiles with its vendor directory as an include
#          root, so the kit's own includes are loader-relative. It names no test: the loader's tests of the kit
#          are in mk/fixkit-test.mk, which a consumer does not vendor.
# Authors: Matt Modene (@mattmodene)

$(eval $(call add_target_lib,fixkit,$(LOADER_PREFIX)lib/fixkit/disable.cpp $(LOADER_PREFIX)lib/fixkit/dllmain.cpp $(LOADER_PREFIX)lib/fixkit/regcall.cpp))
