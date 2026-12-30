# mk/gates.mk
#
# Purpose: the gates over the module DLLs and the sources linked into them, and their negative controls:
#          the import allow-list and the size budget (the loader's vendored tools/check-imports.py and
#          tools/check-size.sh, the loader's import list, and this repository's own tools/size-budget.txt),
#          and the two subset gates the owner added on 2026-12-01 (CEF-001 item 6): the
#          loader's vendored tools/check-no-ctors.py over the objects and archives linked into the DLLs
#          (coding standard rules 14 and 19) and tools/check-no-stl.py over the sources linked into them
#          (rules 5 and 6). The control fixtures are built as DLLs with the vendored dll_rules macro, into
#          build/selftest/, and never join DLLS, so they can never reach `make gates` or a release.
# Authors: Matt Modene (@mattmodene)

IMPORT_ALLOWLIST := vendor/loader/tools/import-allowlist.txt
SIZE_BUDGET      := tools/size-budget.txt
GATE_TOOLS       := vendor/loader/tools

CHECK_NO_CTORS   := $(GATE_TOOLS)/check-no-ctors.py
CHECK_NO_STL     := $(GATE_TOOLS)/check-no-stl.py

.PHONY: check-imports check-size check-exports check-no-ctors check-no-stl gates selftest-gates

# This file is read before mk/modules.mk, when DLLS is still empty, so the DLLs these gates need are added there.
# An empty DLLS is a fault of the build files, never a pass: a gate that reads no DLL proves nothing. selftest-gates runs
# each of these gates with an empty list and requires the refusal.
DLL_GATES := check-imports check-size check-exports check-no-ctors check-no-oracle check-no-automation
need_dlls = @[ -n "$(strip $(DLLS))" ] || { echo "$@: the module DLL list (DLLS) is empty, so nothing would be checked" >&2; exit 2; }

check-imports: verify-vendor
	$(need_dlls)
	@python3 -I -B $(GATE_TOOLS)/check-imports.py --allow $(IMPORT_ALLOWLIST) $(DLLS)

check-size: verify-vendor
	$(need_dlls)
	@bash $(GATE_TOOLS)/check-size.sh $(SIZE_BUDGET) $(DLLS)

# CEF-001 item 2: each module DLL exports the loader's four entry points and nothing else. The check is the
# loader's vendored one (tests/sdk/check_exports.py), which reads the export table with the vendored PE reader.
check-exports: verify-vendor
	$(need_dlls)
	@set -e; for d in $(DLLS); do python3 -I -B vendor/loader/tests/sdk/check_exports.py $$d; done

# Every object and archive linked into a module DLL (dll_rules: NAME_OBJS, NAME_ARCHIVES), the shared
# libraries and the runtime included. The linked DLL cannot be checked: the linker folds the start-up tables into
# .rdata (the loader's coding standard, rule 14). The toolchain's builtins archive (LIB_BUILTINS) is left out on
# purpose, as the loader does: its CPU-model member has its own constructor table, and the gate fails any object
# that would pull that member in (rule 19). The vendored script is given the pinned toolchain's bin directory
# (TC_BIN), so it does not look for the toolchain by its own location.
DLL_LINK_INPUTS = $(sort $(foreach d,$(DLLS),$($(basename $(notdir $(d)))_OBJS) $($(basename $(notdir $(d)))_ARCHIVES)))

# Libraries a module builds ahead of linking them into its DLL (modules/minimap/module.mk: minimap-lightmap).
# The gate reads them too, so a start-up table in code that is not yet linked is found before it is.
PRELINK_ARCHIVES :=

check-no-ctors: verify-vendor $(TC_STAMP)
	$(need_dlls)
	@python3 -I -B $(CHECK_NO_CTORS) --tc-bin $(TC_BIN) $(DLL_LINK_INPUTS) $(PRELINK_ARCHIVES)

# The sources linked into the DLLs: every module and adapter, this repository's shared library (lib/latitude), the kit's
# shared libraries (the fix kit and the signature-table lookup, vendor/loader/lib) and runtime source, the generated
# signature tables and the DLL-shaped fixtures of the gate self-tests. The fixtures that plant a violation on purpose or
# include <stdio.h> on purpose (vendor/loader/tests/gates/) and the hosted native tests (tests/) are not scanned.
NOSTL_SOURCES = $(wildcard modules adapters) lib vendor/loader/lib vendor/loader/support $(SIGTABLE_SRCS)

check-no-stl: verify-vendor $(SIGTABLE_SRCS)
	python3 -I -B $(CHECK_NO_STL) $(NOSTL_SOURCES)

gates: check-imports check-size check-exports check-no-ctors check-no-stl check-no-oracle check-no-automation check-automation-separate check-automation-marker check-automation-no-exit

# The fixture DLLs are the loader's (vendor/loader/tests/gates/placeholder.cpp): with no macro it imports only
# what the allow-list names (the control), and each PLACEHOLDER_BAD_* variant carries one import the gate must
# reject. -lucrt links the UCRT import library: the import gate must reject the api-ms-win-crt-* import it brings.
SELFTEST_DIR := $(BUILD)/selftest
# What a self-test writes while it runs goes into a folder of the running make's own (its pid), so two `make check` in one checkout do not
# empty or overwrite each other's. A target removes its folder when it passes and leaves it to be read when it fails
# (tests/tools/test_selftest_folders.py).
SELFTEST_RUN := $(shell echo $$PPID)
SELFTEST_RUN_DIR = $(SELFTEST_DIR)/run.$(SELFTEST_RUN)
PLACEHOLDER  := vendor/loader/tests/gates/placeholder.cpp
$(eval $(call dll_rules,good,$(SELFTEST_DIR),$(PLACEHOLDER),-lkernel32,))
$(eval $(call dll_rules,bad-ucrt,$(SELFTEST_DIR),$(PLACEHOLDER),-lkernel32 -lucrt,-DPLACEHOLDER_BAD_UCRT))
$(eval $(call dll_rules,bad-kernel32,$(SELFTEST_DIR),$(PLACEHOLDER),-lkernel32,-DPLACEHOLDER_BAD_KERNEL32))
SELFTEST_DLLS := $(SELFTEST_DIR)/good.dll $(SELFTEST_DIR)/bad-ucrt.dll $(SELFTEST_DIR)/bad-kernel32.dll

# The fixtures of check-no-ctors are the loader's (vendor/loader/tests/gates/static_ctor.cpp): a global with a
# dynamic constructor, its constant-initialised control, and a __builtin_cpu_supports call. Built as DLLs (never
# in DLLS) so the objects come from the real compile and the planted ones are shown to link; the self-test reads
# the objects.
CTOR_FIXTURE := vendor/loader/tests/gates/static_ctor.cpp
$(eval $(call dll_rules,bad-ctor,$(SELFTEST_DIR),$(CTOR_FIXTURE),-lkernel32,-DSTATIC_CTOR_BAD))
$(eval $(call dll_rules,good-ctor,$(SELFTEST_DIR),$(CTOR_FIXTURE),-lkernel32,))
$(eval $(call dll_rules,bad-cpu,$(SELFTEST_DIR),$(CTOR_FIXTURE),-lkernel32,-DSTATIC_CTOR_CPU))
CTOR_BAD_OBJ  := $(OBJDIR)/bad-ctor/$(CTOR_FIXTURE:.cpp=.o)
CTOR_GOOD_OBJ := $(OBJDIR)/good-ctor/$(CTOR_FIXTURE:.cpp=.o)
CTOR_CPU_OBJ  := $(OBJDIR)/bad-cpu/$(CTOR_FIXTURE:.cpp=.o)
# An archive the gate cannot read whole: the clean control plus the planted constructor compiled to LTO bitcode,
# which llvm-readobj skips with a warning. The gate must refuse it (exit 2), never pass it. The pinned clang is
# named directly: the bitcode member must stay unreadable whatever CXX is.
CTOR_LTO_OBJ     := $(SELFTEST_DIR)/ctor-lto/static_ctor-bad.bc.o
CTOR_LTO_ARCHIVE := $(SELFTEST_DIR)/ctor-lto/unreadable-member.a
$(CTOR_LTO_OBJ): $(CTOR_FIXTURE) $(TC_STAMP)
	@mkdir -p $(dir $@)
	$(TC_BIN)/$(TARGET)-clang++ $(SUBSET_FLAGS) $(WARN_FLAGS) -Os -g0 -DSTATIC_CTOR_BAD -flto -c -o $@ $<
$(CTOR_LTO_ARCHIVE): $(CTOR_GOOD_OBJ) $(CTOR_LTO_OBJ)
	@mkdir -p $(dir $@)
	@$(RM) $@
	$(AR) rcsD $@ $^
CTOR_SELFTEST_INPUTS := $(SELFTEST_DIR)/bad-ctor.dll $(SELFTEST_DIR)/good-ctor.dll $(SELFTEST_DIR)/bad-cpu.dll \
                        $(CTOR_LTO_ARCHIVE)

# The loader's own test of check-no-stl (vendored beside it) runs first: it covers the header and `std::` rules on
# synthetic sources, which the two fixture sources of the shell script do not. The shell script is the loader's too
# (vendor/loader/tools/selftest-gates.sh, parametrised by its arguments); --exports adds the export-table cases.
selftest-gates: verify-vendor $(SELFTEST_DLLS) $(CTOR_SELFTEST_INPUTS)
	python3 -I -B vendor/loader/tests/tools/test_check_no_stl.py
	python3 -I -B tests/tools/test_selftest_folders.py
	bash vendor/loader/tools/selftest-gates.sh --exports --tc-bin $(TC_BIN) --ctors-bad $(CTOR_BAD_OBJ) --ctors-good $(CTOR_GOOD_OBJ) \
	    --ctors-cpu $(CTOR_CPU_OBJ) --ctors-unreadable $(CTOR_LTO_ARCHIVE) \
	    --stl-bad vendor/loader/tests/gates/no_stl_bad.cpp --stl-good vendor/loader/tests/gates/no_stl_good.cpp \
	    $(IMPORT_ALLOWLIST) $(SIZE_BUDGET) $(SELFTEST_DIR)/good.dll \
	    $(SELFTEST_DIR)/bad-ucrt.dll $(SELFTEST_DIR)/bad-kernel32.dll $(DLLS)
	@for g in $(DLL_GATES); do \
	    if out=$$($(MAKE) --no-print-directory $$g DLLS= 2>&1); then echo "selftest-gates: FAILED: $$g passed with an empty DLL list"; exit 1; fi; \
	    case "$$out" in \
	        *"$$g: the module DLL list (DLLS) is empty"*) ;; \
	        *) echo "selftest-gates: FAILED: $$g did not name the empty DLL list: $$out"; exit 1;; \
	    esac; \
	done; echo "selftest-gates: each of $(DLL_GATES) refused an empty DLL list"
