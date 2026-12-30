# mk/sigtable.mk
#
# Purpose: the compile-in signature tables (CML-005 items 1 and 7; moved from civ4-engine-fixes and generalised).
#          tools/gen-sigtable.py turns the committed `signatures/<image>/*.sighash` files of a set of images into a
#          generated C++ source (build/gen/sigtable_<set>.cpp, never committed) that is built into the target library
#          `sigtable-<set>`; the lookup is the library `sigtable` (lib/sigtable/sigtable.cpp, no data). A module DLL
#          links them by naming `sigtable` and then its set's library in the ARCHIVES argument of add_dll (the
#          lookup first, its data after) and includes lib/sigtable/sigtable.h (symbols `civml_sig_table`,
#          `civml_sig_table_count`, `civml_sig_find`). A change to a .sighash, a new file or a removed file changes
#          the generated source of its set, so the library and every DLL that links that set and no other; a file that
#          does not parse, or breaks a window rule, fails the build with the file and line named. Nothing is read at
#          run time. The kit holds no signature (CML-005 item 6): the consumer's sets, their patterns and exclusions
#          are its own lines.
#          Relocatable like mk/common.mk, which it needs first: the generator and the checker are found under
#          LOADER_PREFIX. A consumer says what it wants of the macro with these variables, set before the calls:
#            SIGTABLE_ORDER_ONLY   order-only prerequisites of every generated source (a vendor-verify target, say)
#            SIGTABLE_GEN_FLAGS    extra generator arguments of every set (`--include-test-windows` for a test
#                                  build); part of each set's stamp, so changing it regenerates the tables
# Authors: Matt Modene (@mattmodene)
#
# Use, once per set (the arguments are space-separated lists; only the first two are required):
#   $(eval $(call sigtable_set,SET,IMAGE_PATTERNS[,EXCLUDED_STEMS[,ONLY_STEMS[,SIGNATURES_DIR]]]))
# defines SIGTABLE_SRC_<SET> (the generated source) and the library `sigtable-<SET>`. IMAGE_PATTERNS are fnmatch
# patterns on the image directory names (`exe-*`, `dll-x-*`); every directory is still read and checked, and a
# pattern that matches no directory is an error. EXCLUDED_STEMS and ONLY_STEMS are fnmatch patterns on the window
# file stems (a module's own windows left out of the shared table, or kept in a table of their own). SIGNATURES_DIR
# defaults to `signatures`.

SIGTABLE_ORDER_ONLY ?=
SIGTABLE_GEN_FLAGS  ?=

# $(call sigtable_set,SET,IMAGE_PATTERNS,EXCLUDED_STEMS,ONLY_STEMS,SIGNATURES_DIR): the generated source, its
# input-list stamp and the data library of one set. The list of input files is a stamp (flags_stamp, mk/common.mk),
# rewritten only when the list, the patterns or the flags change, so a file added or removed regenerates the table
# although no existing file changed.
define sigtable_set
SIGTABLE_SRC_$(1) := $$(BUILD)/gen/sigtable_$(1).cpp
SIGTABLE_SIGS_$(1) := $(if $(5),$(5),signatures)
SIGTABLE_INPUTS_$(1) := $$(sort $$(wildcard $$(addprefix $$(SIGTABLE_SIGS_$(1))/,$$(addsuffix /*.sighash,$(2)))))
$(call flags_stamp,$$(BUILD)/gen/.sigfiles-$(1),$(2) / $(3) / $(4) / $$(SIGTABLE_SIGS_$(1)) / $$(SIGTABLE_INPUTS_$(1)) $$(SIGTABLE_GEN_FLAGS))
$$(SIGTABLE_SRC_$(1)): $$(LOADER_PREFIX)tools/gen-sigtable.py $$(LOADER_PREFIX)tools/hash-signature.py $$(SIGTABLE_INPUTS_$(1)) $$(BUILD)/gen/.sigfiles-$(1) | $$(SIGTABLE_ORDER_ONLY)
	@mkdir -p $$(dir $$@)
	python3 -I -B $$(LOADER_PREFIX)tools/gen-sigtable.py --signatures $$(SIGTABLE_SIGS_$(1)) --out $$@ \
	    --images $$(foreach p,$(2),'$$(p)') $$(SIGTABLE_GEN_FLAGS) \
	    $$(if $(4),--names $$(foreach p,$(4),'$$(p)')) $$(if $(3),--exclude-names $$(foreach p,$(3),'$$(p)'))
$(call add_target_lib,sigtable-$(1),$$(SIGTABLE_SRC_$(1)))
endef

# The lookup, shared by every set's table.
$(eval $(call add_target_lib,sigtable,$(LOADER_PREFIX)lib/sigtable/sigtable.cpp))
