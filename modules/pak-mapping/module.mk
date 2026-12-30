# modules/pak-mapping/module.mk
#
# Purpose: adds the pak-mapping module (FIX-004; docs/pak-mapping-fix-design.md) to the build: its DLL, the native tests of its logic
#          and entry points, the Wine test of its assembly and the positive control of its restore. Included by mk/modules.mk. It links
#          the shared library `fixkit` (the DLL entry point) and the signature lookup with its own table (mk/pak-mapping-sigtable.mk).
# Authors: Matt Modene (@mattmodene)

PAK_MAPPING_CORE := modules/pak-mapping/core/pak_mapping.cpp

$(eval $(call add_target_lib,sigtable-pak-mapping,$(SIGTABLE_SRC_pak_mapping)))
$(eval $(call add_dll,pak-mapping,modules/pak-mapping/module.cpp modules/pak-mapping/stub.cpp $(PAK_MAPPING_CORE),,,,fixkit sigtable sigtable-pak-mapping))

# Native tests (host compiler, ASan and UBSan): the decision, the lines and the site resolution against fakes, and the entry points
# against a fake loader and a fake exe with the real compiled-in table.
$(eval $(call add_native_test,test-pak-mapping,tests/pak-mapping/test_pak_mapping.cpp $(PAK_MAPPING_CORE),,))
$(eval $(call add_native_test,test-pak-mapping-module,tests/pak-mapping/test_module.cpp modules/pak-mapping/module.cpp $(PAK_MAPPING_CORE) vendor/loader/lib/sigtable/sigtable.cpp $(SIGTABLE_SRC_pak_mapping),,))

# The stub and the two thunks, run as 32-bit code under Wine. Not part of `make check` (it needs Wine); a missing Wine is a failure,
# never a skip. The planted variants are the positive control: each breaks one thing in a copy of stub.cpp, and the test must fail.
PAK_WINE_DIR := $(BUILD)/pak-mapping-wine
PAK_STUB_TEST := tests/pak-mapping/test_stub_win.cpp
PAK_WINE_FLAGS := -std=c++20 -fno-exceptions -fno-rtti -O1 -Wall -Wextra -Werror -I.

.PHONY: test-pak-mapping-wine
test-pak-mapping-wine: verify-vendor $(TC_STAMP)
	bash tests/pak-mapping/run-stub-test.sh $(CXX) $(PAK_WINE_DIR) $(PAK_STUB_TEST) modules/pak-mapping/stub.cpp $(PAK_WINE_FLAGS)

# The positive control of the current-group restore: a core without the restoring write must fail the native test.
.PHONY: selftest-pak-mapping
selftest-pak-mapping: verify-vendor
	bash tests/pak-mapping/run-restore-control.sh $(BUILD)/pak-mapping-control $(NATIVE_CXX) $(NATIVE_CXXFLAGS)
