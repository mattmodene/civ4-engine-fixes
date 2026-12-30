# mk/reset-trace-sigtable.mk
#
# Purpose: the reset-trace test module's own compile-in signature table (vendor/loader/lib/sigtable/sigtable.h): the windows of the exe
#          images whose file stem is `testbuild-trace-*` (today the entry of the renderer's `Recreate`), and no other window.
#          the vendored tools/gen-sigtable.py (CML-005) writes it into $(BUILD)/gen/sigtable_reset_trace.cpp (never committed) with the test windows
#          included: a `testbuild-` file is compiled into a table only on request (the generator's --include-test-windows), and
#          only this module's table, linked only into the test build's DLL, asks for it. The minimap's exe table leaves these
#          windows out (mk/sigtable.mk, the exe set's excluded stems). Included by mk/sigtable.mk. It defines no DLL and no archive, so
#          including it changes nothing of the default build. Nothing is read at run time.
# Authors: Matt Modene (@mattmodene)

SIGTABLE_SRC_reset_trace := $(BUILD)/gen/sigtable_reset_trace.cpp
SIGTABLE_INPUTS_reset_trace := $(sort $(wildcard signatures/exe-*/testbuild-trace-*.sighash))
$(eval $(call flags_stamp,$(BUILD)/gen/.sigfiles-reset-trace,exe-* / testbuild-trace-* / $(SIGTABLE_INPUTS_reset_trace)))

$(SIGTABLE_SRC_reset_trace): $(LOADER_PREFIX)tools/gen-sigtable.py $(LOADER_PREFIX)tools/hash-signature.py $(SIGTABLE_INPUTS_reset_trace) $(BUILD)/gen/.sigfiles-reset-trace | verify-vendor
	@mkdir -p $(dir $@)
	python3 -I -B $(LOADER_PREFIX)tools/gen-sigtable.py --signatures signatures --out $@ --images 'exe-*' --include-test-windows --names 'testbuild-trace-*'
