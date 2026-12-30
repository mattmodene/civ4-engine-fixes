# mk/sidecars.mk
#
# Purpose: the module-sidecar tooling's make fragment (CML-005 items 8c and 8d; a kit file of role `build`, generalised from civ4-engine-fixes'
#          mk/sidecars.mk, the source of its behaviour). It holds five things:
#            check-sidecars         compare every module's sidecar with the descriptor the loader's own module host reads back
#                                   (tools/sidecar-describe.cpp, one command per module) and with the module's sources and default section
#                                   (tools/check-sidecars.py); defined only when the consumer sets SIDECAR_MANIFEST. A module whose
#                                   sidecar lists `confirmed_builds` also needs `$(BUILD)/sidecars/<name>.confirmed_builds`, its own
#                                   compiled table as `<guid>-<age>` lines. The consumer's rule for that file MUST be a prerequisite of
#                                   check-sidecars and MUST regenerate it from the table the module is compiled from
#                                   (`check-sidecars: $(BUILD)/sidecars/<name>.confirmed_builds`, a rule that depends on the table's
#                                   sources), so that a file left by an earlier build cannot pass against a sidecar that is stale with it
#            check-option-reads     run every module's code through the loader's own module host once per configuration case
#                                   (tools/option-reads.cpp, one command per module, built from the same sources) and require the keys it
#                                   asks option_get for to be exactly its declared options, each read under in-range, out-of-range and
#                                   malformed values of its grammar (tools/check-option-reads.py); defined only when the consumer sets
#                                   OPTION_READS_MANIFEST (a for-play manifest: a module's release sources, never a test build's)
#            selftest-option-reads  that check's self-test over fake recorders (tests/tools/test_check_option_reads.py); runs from kit files alone
#            selftest-sidecars      the check's self-test over a synthetic tree (tests/tools/test_check_sidecars.py); runs from kit files alone
#            test-sidecar-corpus    the kit reader over the sidecar corpus and its findings list (tests/tools/test_sidecar_corpus.py,
#                                   --require: a tree without the corpus fails); part of the loader's `make check`, run by a consumer that
#                                   vendors the corpus
#          The host's sources (core/modhost.cpp and what it needs) are not part of the kit: they are compiled in place from LOADER_SRC, a
#          loader checkout. LOADER_SRC has no default here (a kit file does not assume where a consumer keeps the checkout): the consumer
#          sets it, as for its other loader-hosted targets, and this repository sets it to `.`. The build refuses an unset or missing
#          checkout, and a checkout whose SDK header differs from the one in the kit's tree (the module and the host must be built against
#          one ABI); never a skip. Nothing is read from the checkout when the makefile is parsed: its portable source list is read the
#          first time `sd_module` is used.
#          What a consumer provides, before including this file (after mk/common.mk and mk/native-test-core.mk, whose NATIVE_CXX, NATIVE_CC,
#          NATIVE_WARN and LOADER_PREFIX it uses):
#            LOADER_SRC       the loader checkout the host is compiled from (required once `sd_module` is used)
#            BUILD            the build folder (the descriptors go to $(BUILD)/sidecars)
#            SIDECAR_MANIFEST the stage manifest whose `file`, `sidecar` and `config` lines name the modules (tools/check-sidecars.py)
#            SIDECAR_ARGS     optional extra arguments of the check (--stage DIR, --dest-dir REL, --images-dir REL)
#            SIDECAR_PREP     optional prerequisites of the preparation step (a consumer lists its pin verifier here)
#            OPTION_READS_MANIFEST  optional: the stage manifest whose `sidecar` lines name the modules check-option-reads runs; every module
#                             it names needs an `sd_module` line, built from the sources the module ships with
#            OPTION_READS_ARGS optional extra arguments of that check (--root DIR, --work DIR)
#          and, after the include, one `$(eval $(call sd_module,STEM,SOURCES,EXTRA_FLAGS))` line per module: STEM the module's name (its DLL
#          is STEM.dll, the label handed to the host, which refuses a descriptor name that differs from it), SOURCES the module's own
#          sources (the same set a loader-hosted test links), EXTRA_FLAGS extra compile flags for them.
# Authors: Matt Modene (@mattmodene)

.PHONY: check-sidecars check-option-reads selftest-sidecars selftest-option-reads test-sidecar-corpus sidecars-prep

# The loader's portable library, read from the checkout's own mk/portable.mk (its PORTABLE_SOURCES list), never copied: the
# `PORTABLE_SOURCES :=` assignment up to its first blank line, continuation backslashes and the assignment head dropped.
SD_PORTABLE_LIST = $(shell sed -n '/^PORTABLE_SOURCES[[:space:]]*:=/,/^$$/p' "$(LOADER_SRC)/mk/portable.mk" | sed -e 's/^PORTABLE_SOURCES[[:space:]]*:=//' -e 's/\\$$//')
SD_LOADER_CPP = $(filter %.cpp,$(SD_PORTABLE_LIST))
SD_LOADER_C   = $(filter %.c,$(SD_PORTABLE_LIST))
SD_PIE := -fno-pie -no-pie

SD_DIR := $(BUILD)/sidecars
SD_OBJ := $(SD_DIR)/obj
SD_CXXFLAGS := -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 -fno-pie -MMD -MP \
               -I"$(BUILD)" -I. $(LOADER_INC) -I"$(LOADER_SRC)" -I"$(LOADER_SRC)/core" -I"$(LOADER_SRC)/hook" -I"$(LOADER_SRC)/tests/native"

# The loader's host objects, one per source, flattened (core_modhost.o). The generated version header the host's sessionhdr.cpp includes is
# this tree's own copy in $(BUILD)/, included by name alone and found through `-I"$(BUILD)"`: no other folder's header is read.
SD_LOADER_OBJS = $(addprefix $(SD_OBJ)/,$(subst /,_,$(SD_LOADER_CPP:.cpp=.o)) $(subst /,_,$(SD_LOADER_C:.c=.o)))

sidecars-prep: $(SIDECAR_PREP)
	@test -n "$(LOADER_SRC)" || { echo "check-sidecars: LOADER_SRC is not set; set it to the civ4-mod-loader checkout (its host sources are not in the kit)" >&2; exit 2; }
	@test -f "$(LOADER_SRC)/core/modhost.cpp" || { echo "check-sidecars: the civ4-mod-loader checkout is missing ($(LOADER_SRC)/core/modhost.cpp not found); set LOADER_SRC to it (its host sources are not in the kit)" >&2; exit 2; }
	@cmp -s "$(LOADER_SRC)/sdk/civml_sdk.h" "$(LOADER_PREFIX)sdk/civml_sdk.h" || { echo "check-sidecars: LOADER_SRC's SDK header differs from the kit's; refusing" >&2; exit 2; }
	@bash "$(LOADER_SRC)/tools/gen-loader-version.sh" --out "$(BUILD)/loader-version.h"
	@mkdir -p $(SD_OBJ)

define sd_cpp_rule
$$(SD_OBJ)/$(subst /,_,$(1:.cpp=.o)): $$(LOADER_SRC)/$(1) | sidecars-prep
	$$(NATIVE_CXX) $$(SD_CXXFLAGS) -c $$< -o $$@
endef
define sd_c_rule
$$(SD_OBJ)/$(subst /,_,$(1:.c=.o)): $$(LOADER_SRC)/$(1) | sidecars-prep
	$$(NATIVE_CC) -std=c11 $$(NATIVE_WARN) -g -O1 -fno-pie -MMD -MP -I. -I"$$(LOADER_SRC)" -I"$$(LOADER_SRC)/hook" -c $$< -o $$@
endef
# The host's object rules are made the first time a module is declared (the source list comes from a `sed` over the checkout), so a
# makefile that declares none, or a `make help`, reads nothing from LOADER_SRC.
define sd_host_rules
$(foreach f,$(SD_LOADER_CPP),$(eval $(call sd_cpp_rule,$(f))))
$(foreach f,$(SD_LOADER_C),$(eval $(call sd_c_rule,$(f))))
endef
-include $(wildcard $(SD_OBJ)/*.d)

# One command per tool and module, each from its own objects and the host's. $(1) the object folder, $(2) a source, $(3) the name of the
# variable holding the source's extra compile flags. Each source is compiled on its own with -MMD, so its dependency file names every header
# it includes (a single compile-and-link command over several sources keeps only the last source's), and the objects of one command depend
# on a stamp of its flags (flags_stamp, mk/common.mk), so a changed flag rebuilds them.
define sd_obj_rule
$(1)/$(subst /,_,$(2:.cpp=.o)): $(2) $(1)/.flags | sidecars-prep
	@mkdir -p $(1)
	$$(NATIVE_CXX) $$(SD_CXXFLAGS) $$($(3)) -c $(2) -o $$@
endef
sd_objs = $(addprefix $(1)/,$(subst /,_,$(patsubst %.cpp,%.o,$(2))))
# $(1) the object folder, $(2) the tool's source and the module's sources (.cpp), $(3) the flags variable's name, $(4) the command.
define sd_tool
$(if $(filter-out %.cpp,$(2)),$(error sd_module: only .cpp sources are supported: $(filter-out %.cpp,$(2))))
$(call flags_stamp,$(1)/.flags,$$(NATIVE_CXX) $$(SD_CXXFLAGS) $$($(3)) / $$(SD_PIE))
$(foreach s,$(2),$(eval $(call sd_obj_rule,$(1),$(s),$(3))))
$(4): $(call sd_objs,$(1),$(2)) $$(SD_LOADER_OBJS) $(1)/.flags | sidecars-prep
	@mkdir -p $$(dir $$@)
	$$(NATIVE_CXX) $$(SD_CXXFLAGS) $$($(3)) $$(SD_PIE) -o $$@ $(call sd_objs,$(1),$(2)) $$(SD_LOADER_OBJS)
-include $(wildcard $(1)/*.d)
endef

# Two commands per module, each its own sources and the host. $(1) the stem, $(2) the module's sources, $(3) extra compile flags. The objects of
# each command are cached in their own folder under $(SD_OBJ) (sd_tool above), as the host's are. The descriptor is written to
# $(SD_DIR)/$(1).describe; the option recorder is $(SD_DIR)/option-reads-$(1), built with the sanitizers of the native tests (NATIVE_SAN),
# because it runs the module's code under values the module must survive (out-of-range and malformed). Each line also makes its outputs
# prerequisites of check-sidecars and check-option-reads (when the consumer set that target's manifest): a consumer writes its `sd_module`
# lines after including this file, so a prerequisite list read from SD_DESCRIBES or SD_OPTION_READS where those targets are defined below would
# be expanded before any module is declared, and be empty.
define sd_module
$(if $(SD_HOST_RULES),,$(eval SD_HOST_RULES := 1)$(eval $(call sd_host_rules)))
SD_DESCRIBE_FLAGS_$(1) = $(3) -DSD_DLL_FILE=\"$(1).dll\"
SD_RECORDER_FLAGS_$(1) = $$(NATIVE_SAN) $(3) -DOR_DLL_FILE=\"$(1).dll\"
$(call sd_tool,$(SD_OBJ)/describe-$(1),$(LOADER_PREFIX)tools/sidecar-describe.cpp $(2),SD_DESCRIBE_FLAGS_$(1),$(SD_DIR)/describe-$(1))
$$(SD_DIR)/$(1).describe: $$(SD_DIR)/describe-$(1)
	$$< > $$@
SD_DESCRIBES += $$(SD_DIR)/$(1).describe
$(if $(strip $(SIDECAR_MANIFEST)),check-sidecars: $$(SD_DIR)/$(1).describe)
$(call sd_tool,$(SD_OBJ)/option-reads-$(1),$(LOADER_PREFIX)tools/option-reads.cpp $(2),SD_RECORDER_FLAGS_$(1),$(SD_DIR)/option-reads-$(1))
SD_OPTION_READS += $$(SD_DIR)/option-reads-$(1)
$(if $(strip $(OPTION_READS_MANIFEST)),check-option-reads: $$(SD_DIR)/option-reads-$(1))
endef

ifneq ($(strip $(SIDECAR_MANIFEST)),)
check-sidecars:
	python3 -I -B $(LOADER_PREFIX)tools/check-sidecars.py --manifest $(SIDECAR_MANIFEST) --describe-dir $(SD_DIR) $(SIDECAR_ARGS)
endif

ifneq ($(strip $(OPTION_READS_MANIFEST)),)
check-option-reads:
	env $(NATIVE_RUN_ENV) python3 -I -B $(LOADER_PREFIX)tools/check-option-reads.py --manifest $(OPTION_READS_MANIFEST) --bin-dir $(SD_DIR) \
	  --work $(SD_DIR)/option-reads $(OPTION_READS_ARGS)
endif

# The plants live in tests/tools/test_check_option_reads.py: fake recorders (small scripts), one fault at a time; no module and no host.
selftest-option-reads:
	python3 -I -B $(LOADER_PREFIX)tests/tools/test_check_option_reads.py

# The plants live in tests/tools/test_check_sidecars.py: a synthetic tree, one fault at a time; it needs no module and no host.
selftest-sidecars:
	python3 -I -B $(LOADER_PREFIX)tests/tools/test_check_sidecars.py

# The corpus is the loader's (tests/fixtures/sidecar-corpus/, vendored by a consumer as role `extra`); the findings list is the kit's.
test-sidecar-corpus:
	python3 -I -B $(LOADER_PREFIX)tests/tools/test_sidecar_corpus.py --require
