# adapters/c2c/latitude/module.mk
#
# Purpose: adds the Caveman2Cosmos latitude adapter (FIX-002, CEF-003) to the build: build/c2c-latitude.dll, one thin
#          DLL over lib/latitude (mk/latitude.mk), and the native tests of its module and read-build data. Included by mk/modules.mk.
#          It links the shared libraries in dependants-first order: latitude, fixkit, sigtable. It imports nothing but
#          what those three bring (no system call of its own).
# Authors: Matt Modene (@mattmodene)

C2C_LATITUDE_SRC := adapters/c2c/latitude/module.cpp adapters/c2c/latitude/builds.cpp

$(eval $(call add_dll,c2c-latitude,$(C2C_LATITUDE_SRC),,,,latitude fixkit sigtable sigtable-c2c))

# The read-build data (log context only): GUID text to stored bytes and the lookup.
$(eval $(call add_native_test,test-c2c-builds,tests/c2c-latitude/test_builds.cpp adapters/c2c/latitude/builds.cpp))

# The module itself, against a fake loader: the real compiled-in signature table, the real library. The session gate's
# verdict is followed through the detour's replacement (active: the band; inert: every row passes through).
$(eval $(call add_native_test,test-c2c-latitude-module,tests/c2c-latitude/test_module.cpp adapters/c2c/latitude/module.cpp adapters/c2c/latitude/builds.cpp lib/latitude/rows.cpp lib/latitude/core.cpp lib/latitude/host.cpp vendor/loader/lib/fixkit/disable.cpp vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_c2c)))
