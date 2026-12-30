# adapters/bts/latitude/module.mk
#
# Purpose: adds the stock Beyond the Sword latitude adapter (FIX-002, CEF-003) to the build: build/bts-latitude.dll, one
#          thin DLL over lib/latitude (mk/latitude.mk), and the native tests of its identity data and of its module
#          (identity gate, the one detour, the replacement, the disable paths). Included by mk/modules.mk. It links the
#          shared libraries in dependants-first order: latitude, fixkit, sigtable. It imports nothing but what those
#          three bring (no system call of its own). Its loader-hosted test is in mk/loader-hosted.mk.
# Authors: Matt Modene (@mattmodene)

BTS_LATITUDE_SRC := adapters/bts/latitude/module.cpp adapters/bts/latitude/builds.cpp

$(eval $(call add_dll,bts-latitude,$(BTS_LATITUDE_SRC),,,,latitude fixkit sigtable sigtable-bts))

# The identity data: GUID text to stored bytes, the identity set the descriptor hands the loader, the offset rule, and
# that no build is in this adapter's set and the C2C adapter's set at once (the cross-test of FIX-002's acceptance).
$(eval $(call add_native_test,test-bts-builds,tests/bts-latitude/test_builds.cpp adapters/bts/latitude/builds.cpp adapters/c2c/latitude/builds.cpp))

# The module itself, against a fake loader: the real compiled-in signature table, the real library.
$(eval $(call add_native_test,test-bts-latitude-module,tests/bts-latitude/test_module.cpp adapters/bts/latitude/module.cpp adapters/bts/latitude/builds.cpp lib/latitude/rows.cpp lib/latitude/core.cpp lib/latitude/host.cpp vendor/loader/lib/fixkit/disable.cpp vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_bts)))
