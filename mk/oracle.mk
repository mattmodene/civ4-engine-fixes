# mk/oracle.mk
#
# Purpose: keeps the test-build-only oracle (modules/minimap/core/oracle.h, FIX-001 Recommended Design part 6) out
#          of every release. The oracle is compiled only under CIV4CEF_TEST_BUILD, which `make build` does not set
#          (a test build is `make build TEST_BUILD=1`, which writes build/test/, see modules/minimap/module.mk and CEF-006). `check-no-oracle` (part of
#          `make gates`) fails on any built DLL that holds the oracle's marker or log strings
#          (tools/check-no-oracle.py; its `--require` form, run by `make check-test-stage`, is the opposite and is proved here too); `selftest-oracle-gate` (part of `make check`) builds a deliberately
#          oracle-bearing DLL and a clean one from tests/gates_oracle_fixture.cpp, into build/selftest/ (never DLLS),
#          and proves the gate rejects the first and accepts the second; it also builds the real minimap module as a test
#          build (modules/minimap/module.mk) and requires the gate to reject it, since the hand-made fixture alone cannot
#          show that the gate sees the oracle in the module. The "clean" fixture compiles oracle.cpp without the define,
#          which is an empty file: it proves only that an empty file holds no string. That the release DLL is clean is
#          shown by `check-no-oracle` over the real DLLs in `make gates`, which is the sufficient evidence for it.
#          Why a test build once passed the gate: the oracle had no caller, so --gc-sections dropped its code and its
#          strings from the DLL; the call site in module.cpp (test builds only) is what links it in now.
# Authors: Matt Modene (@mattmodene)

CHECK_NO_ORACLE := tools/check-no-oracle.py
ORACLE_FIXTURE  := tests/gates_oracle_fixture.cpp

$(eval $(call dll_rules,oracle-bearing,$(SELFTEST_DIR),$(ORACLE_FIXTURE) modules/minimap/core/oracle.cpp,-lkernel32,-DCIV4CEF_TEST_BUILD=1))
$(eval $(call dll_rules,oracle-clean,$(SELFTEST_DIR),$(ORACLE_FIXTURE) modules/minimap/core/oracle.cpp,-lkernel32,))

.PHONY: check-no-oracle selftest-oracle-gate

check-no-oracle: verify-vendor
	$(need_dlls)
	@python3 -I -B $(CHECK_NO_ORACLE) $(DLLS)

selftest-oracle-gate: verify-vendor $(SELFTEST_DIR)/oracle-bearing.dll $(SELFTEST_DIR)/oracle-clean.dll
	@mkdir -p $(SELFTEST_RUN_DIR)
	@python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_DIR)/oracle-clean.dll
	@if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_DIR)/oracle-bearing.dll; then \
	    echo "selftest-oracle-gate: FAILED: the gate accepted an oracle-bearing DLL"; exit 1; \
	else echo "selftest-oracle-gate: the gate rejected the oracle-bearing DLL and accepted the clean one"; fi
	@rc=0; python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_DIR)/minimap-testbuild.dll > /dev/null || rc=$$?; \
	if [ "$$rc" -ne 1 ]; then echo "selftest-oracle-gate: FAILED: the gate did not reject the minimap module built as a test build (exit $$rc)"; exit 1; \
	else echo "selftest-oracle-gate: the gate rejected the real minimap module built with TEST_BUILD (its oracle call site is linked)"; fi
	@for m in 'CIV4CEF-TEST-PROBE' ' probe window=' ' probe edge=' ' probe progress '; do \
	    printf 'MZ\0\0%s\0\0' "$$m" > $(SELFTEST_RUN_DIR)/probe-marker.bin; \
	    if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_RUN_DIR)/probe-marker.bin > /dev/null; then \
	        echo "selftest-oracle-gate: FAILED: the gate accepted a file holding only the probe string '$$m'"; exit 1; fi; \
	done; echo "selftest-oracle-gate: the gate rejected a file holding only a probe string, for each of the four probe strings"
	@for m in ' normal-samples=' ' normal-mismatch=' ' nonflat=' ' h-min='; do \
	    printf 'MZ\0\0%s\0\0' "$$m" > $(SELFTEST_RUN_DIR)/oracle-field.bin; \
	    if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_RUN_DIR)/oracle-field.bin > /dev/null; then \
	        echo "selftest-oracle-gate: FAILED: the gate accepted a file holding only the oracle line field '$$m'"; exit 1; fi; \
	done; echo "selftest-oracle-gate: the gate rejected a file holding only an oracle line field name, for each of the four new fields"
	@printf 'MZ\0\0CIV4CEF-TEST-FILL\0\0' > $(SELFTEST_RUN_DIR)/fill-marker-ascii.bin; \
	printf 'MZ\0\0C\0I\0V\0004\0C\0E\0F\0-\0T\0E\0S\0T\0-\0F\0I\0L\0L\0\0\0' > $(SELFTEST_RUN_DIR)/fill-marker-utf16.bin; \
	for f in fill-marker-ascii fill-marker-utf16; do \
	    if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_RUN_DIR)/$$f.bin > /dev/null; then \
	        echo "selftest-oracle-gate: FAILED: the gate accepted a file holding only the per-fill timing marker ($$f)"; exit 1; fi; \
	done; echo "selftest-oracle-gate: the gate rejected a file holding only the per-fill timing marker, ASCII and UTF-16"
	@printf 'MZ\0\0CIV4CEF-TEST-TRACE\0\0' > $(SELFTEST_RUN_DIR)/trace-marker-ascii.bin; \
	printf 'MZ\0\0C\0I\0V\0004\0C\0E\0F\0-\0T\0E\0S\0T\0-\0T\0R\0A\0C\0E\0\0\0' > $(SELFTEST_RUN_DIR)/trace-marker-utf16.bin; \
	for f in trace-marker-ascii trace-marker-utf16; do \
	    if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_RUN_DIR)/$$f.bin > /dev/null; then \
	        echo "selftest-oracle-gate: FAILED: the gate accepted a file holding only the fill-trace marker ($$f)"; exit 1; fi; \
	done; echo "selftest-oracle-gate: the gate rejected a file holding only the fill-trace marker, ASCII and UTF-16"
	@printf 'MZ\0\0 reset n=\0\0' > $(SELFTEST_RUN_DIR)/reset-field-ascii.bin; \
	printf 'MZ\0\0 \0r\0e\0s\0e\0t\0 \0n\0=\0\0\0' > $(SELFTEST_RUN_DIR)/reset-field-utf16.bin; \
	for f in reset-field-ascii reset-field-utf16; do \
	    if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_RUN_DIR)/$$f.bin > /dev/null; then \
	        echo "selftest-oracle-gate: FAILED: the gate accepted a file holding only the device-reset trace field ' reset n=' ($$f)"; exit 1; fi; \
	done; echo "selftest-oracle-gate: the gate rejected a file holding only the device-reset trace field, ASCII and UTF-16"
	@printf 'MZ\0\0testbuild-\0\0' > $(SELFTEST_RUN_DIR)/testbuild-ascii.bin; \
	printf 'MZ\0\0t\0e\0s\0t\0b\0u\0i\0l\0d\0-\0\0\0' > $(SELFTEST_RUN_DIR)/testbuild-utf16.bin; \
	for f in testbuild-ascii testbuild-utf16; do \
	    if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_RUN_DIR)/$$f.bin > /dev/null; then \
	        echo "selftest-oracle-gate: FAILED: the gate accepted a file holding only the 'testbuild-' needle ($$f)"; exit 1; fi; \
	done; echo "selftest-oracle-gate: the gate rejected a file holding only the testbuild- needle, ASCII and UTF-16"
	@python3 -I -B $(CHECK_NO_ORACLE) --require $(SELFTEST_DIR)/oracle-bearing.dll $(SELFTEST_DIR)/minimap-testbuild.dll > /dev/null || { \
	    echo "selftest-oracle-gate: FAILED: --require refused a DLL that holds the oracle marker (the fixture or the real module built as a test build)"; exit 1; }; \
	for f in $(SELFTEST_DIR)/oracle-clean.dll $(SELFTEST_RUN_DIR)/testbuild-ascii.bin $(SELFTEST_RUN_DIR)/fill-marker-ascii.bin; do \
	    if python3 -I -B $(CHECK_NO_ORACLE) --require $$f > /dev/null; then \
	        echo "selftest-oracle-gate: FAILED: --require accepted $$f, which does not hold the oracle marker"; exit 1; fi; \
	done; echo "selftest-oracle-gate: --require (check-test-stage) accepted the real module built as a test build and refused a clean DLL and files holding only other test strings"
	@rc=0; python3 -I -B $(CHECK_NO_ORACLE) --require $(SELFTEST_DIR)/no-such-file.dll > /dev/null 2>&1 || rc=$$?; \
	if [ "$$rc" -ne 2 ]; then echo "selftest-oracle-gate: FAILED: --require did not refuse an unreadable file with exit 2 (exit $$rc)"; exit 1; fi
	@if python3 -I -B $(CHECK_NO_ORACLE) $(SELFTEST_DIR)/no-such-file.dll >/dev/null 2>&1; then \
	    echo "selftest-oracle-gate: FAILED: the gate accepted a file it cannot read"; exit 1; \
	else echo "selftest-oracle-gate: the gate refused an unreadable file"; fi
	@rm -rf $(SELFTEST_RUN_DIR)
