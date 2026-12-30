# mk/common.mk
#
# Purpose: what every DLL build shares: the pinned compiler, the restricted-subset
#          flags (CML-003 items 1 and 6), the CRT-free link, and the `add_dll`
#          macro that turns a list of sources into a gated DLL.
# Authors: Matt Modene (@mattmodene)
#
# Run make from the repository root. Later components (shim/, core/, hook/)
# add their DLLs with `$(eval $(call add_dll,NAME,SOURCES,LIBS))` (optional 4th and
# 5th arguments: extra compile flags, extra link inputs) from their own
# mk/*.mk file, included by the top-level Makefile; they get the flags, the
# toolchain fetch and the gates for free.

BUILD  := build
OBJDIR := $(BUILD)/obj

# ---- Where this file's own tree sits, and the pinned toolchain (toolchain.lock, made effective by tools/toolchain.sh)

# This file and the files it names (tools/toolchain.sh, toolchain.lock, support/minicrt.cpp) are found
# under LOADER_PREFIX, which is empty when make runs in the loader's own tree and, for a repository that
# carries the loader's files elsewhere (civ4-engine-fixes: `vendor/loader/`), is that directory WITH a
# trailing slash, set before this file is included. TOOLCHAIN_ARGS is passed to tools/toolchain.sh before
# its command (`--lock FILE` and `--dir DIR`: the lock to honour and where to fetch to; absolute paths keep
# TC_BIN absolute, as it is by default). TOOLCHAIN_ARGS is shell text, pasted into a command line, so a path
# in it that may hold a space is quoted by whoever sets it (civ4-engine-fixes' Makefile single-quotes both).
# Both are make variables with three sources, in this order of strength: the make command line, the including
# Makefile (set before the include), and this default (empty). A variable of the same name in the
# ENVIRONMENT is deliberately NOT a source: a stray exported TOOLCHAIN_ARGS would otherwise change where the
# toolchain comes from without any sign (2026-12-01). `make TOOLCHAIN_ARGS=...` still works.
ifneq ($(filter environment,$(origin LOADER_PREFIX)),)
override LOADER_PREFIX :=
endif
ifneq ($(filter environment,$(origin TOOLCHAIN_ARGS)),)
override TOOLCHAIN_ARGS :=
endif
LOADER_PREFIX  ?=
TOOLCHAIN_ARGS ?=
TOOLCHAIN_SH   := $(LOADER_PREFIX)tools/toolchain.sh
TOOLCHAIN_LOCK := $(LOADER_PREFIX)toolchain.lock

TARGET       := i686-w64-mingw32
TC_BIN       := $(shell bash $(TOOLCHAIN_SH) $(TOOLCHAIN_ARGS) bindir)
TC_STAMP     := $(patsubst %/bin,%/.sha256,$(TC_BIN))

# A caller may point CC/CXX at another compiler (the second-compiler job); the
# default is always the pin, never whatever `cc` is on the path.
ifeq ($(origin CC),default)
CC := $(TC_BIN)/$(TARGET)-clang
endif
ifeq ($(origin CXX),default)
CXX := $(TC_BIN)/$(TARGET)-clang++
CXX_IS_PIN := 1
endif

$(TC_STAMP): $(TOOLCHAIN_LOCK) $(TOOLCHAIN_SH)
	bash $(TOOLCHAIN_SH) $(TOOLCHAIN_ARGS) fetch
	touch $@

# ---- Restricted C++20 subset (no exceptions, no RTTI, no C++ runtime library)

# Language and ABI subset. -ffreestanding stops the compiler recognising library
# functions; the three -fno-* below it remove runtime helpers the -nostdlib link
# no longer provides (static-init guards, atexit registration, unwind tables).
# The kit's own includes are loader-relative (`sdk/civml_sdk.h`, `lib/fixkit/text.h`), so a build that carries the
# loader under LOADER_PREFIX compiles with that directory as an include root too (CML-005 item 1); in the loader's
# own tree the prefix is empty and `-I.` is the root.
LOADER_INC := $(if $(LOADER_PREFIX),-I$(patsubst %/,%,$(LOADER_PREFIX)))

SUBSET_FLAGS := -I. $(LOADER_INC) -std=c++20 -fno-exceptions -fno-rtti \
                -ffreestanding -fno-threadsafe-statics -fno-use-cxa-atexit \
                -fno-unwind-tables -fno-asynchronous-unwind-tables \
                -fno-stack-protector

# The second-compiler job (CC/CXX overridden with gcc) needs the idiom pass that turns
# a loop into a call to memcpy or memset switched off as well, because minicrt.cpp
# defines those very functions (docs/coding-standard.md, "Freestanding hazards"). Evaluated when used,
# after the toolchain has been fetched.
COMPILER_IS_CLANG = $(if $(CXX_IS_PIN),clang,$(findstring clang,$(shell $(CXX) --version 2>/dev/null)))
GCC_ONLY_FLAGS = $(if $(COMPILER_IS_CLANG),,-fno-tree-loop-distribute-patterns)

# Warnings are errors: the subset is held by the gates, so nothing is tolerated.
WARN_FLAGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Werror

CXXFLAGS_RESTRICTED = $(SUBSET_FLAGS) $(GCC_ONLY_FLAGS) $(WARN_FLAGS) -Os -g0 \
                       -ffunction-sections -fdata-sections

# The same subset for the plain-C hook layer (a .c source in add_dll): freestanding
# C11 with the same warnings.
CFLAGS_RESTRICTED = -I. $(LOADER_INC) -std=c11 -ffreestanding -fno-unwind-tables -fno-asynchronous-unwind-tables \
                     -fno-stack-protector $(GCC_ONLY_FLAGS) $(WARN_FLAGS) -Os -g0 -ffunction-sections -fdata-sections

# ---- CRT-free DLL link

# -nostdlib drops the C runtime, its start-up code and every default library, so
# the entry point is named explicitly. Only the libraries a DLL asks for (its
# LIBS argument, e.g. -lkernel32) are linked. The compiler-rt builtins archive
# is added back: -nostdlib also removes the 64-bit arithmetic helpers the
# compiler emits calls to on 32-bit x86.
DLL_ENTRY   := _DllMain@12
#
# --strip-all drops the COFF symbol and string tables (about 8.7 KB of each shim):
# a shipped DLL needs no symbols, the exports are in the export table, and the size
# budget (tools/size-budget.txt) then measures code and data, not debug names.
LDFLAGS_DLL := -shared -nostdlib -Wl,--entry,$(DLL_ENTRY) -Wl,--gc-sections \
               -Wl,--no-insert-timestamp -Wl,--strip-all
# -rtlib is a clang option; gcc prints "unrecognized option" for it and finds its
# own libgcc.
LIB_BUILTINS = $(shell $(CC) -print-libgcc-file-name $(if $(COMPILER_IS_CLANG),-rtlib=compiler-rt))

# ---- Libraries, add_dll / dll_rules

# The archiver of the pinned toolchain; llvm-ar reads the objects of either compiler.
ifeq ($(origin AR),default)
AR := $(TC_BIN)/llvm-ar
endif

# One portable library per build flavor (docs/build-and-test-notes.md, "Layout"): every
# consumer of a flavor links the same archive, so a source is compiled once per flavor and
# never again for a test, a fuzz target or a DLL. The target flavor (this file) is the
# restricted CRT-free i686 build; the native flavor is in mk/native-test.mk.
LIBDIR := $(BUILD)/lib

# $(call lib_archive,NAMES): the archive paths of target-flavor libraries, in the order given
# (dependants first: a link line reads them left to right).
lib_archive = $(foreach l,$(1),$(LIBDIR)/libcivml-$(l).a)

# $(call flags_stamp,FILE,TEXT): a stamp file holding TEXT, rewritten only when TEXT changes. It is
# the make-visible form of "the flags changed": a compile or link flag is not a file, so a change
# of one used to rebuild nothing. FORCE makes the recipe run on every make; because the file is
# rewritten only on a change, its modification time moves only then, so only then do its
# dependants rebuild. TEXT is expanded when the recipe runs, as the command it describes is, and
# must hold no single quote: it is written inside a shell string, where a quote would make the stamp differ
# from the command silently. A flag with one stops the build with an error that says so (the first recipe
# line). Proved by tools/selftest-flags.sh (`make selftest-flags`).
define flags_stamp
$(1): FORCE
	@$$(if $$(findstring ',$(2)),$$(error flags stamp $$@: a compile or link flag contains a single quote, which the stamp cannot hold; write the flag without one))
	@mkdir -p $$(dir $$@)
	@printf '%s\n' '$(2)' | cmp -s - $$@ || printf '%s\n' '$(2)' > $$@
endef

FORCE:
.PHONY: FORCE

# $(call obj_rules,OBJDIR,CC,CXX,CFLAGS,CXXFLAGS,EXTRA,PREREQS): the pattern rules that compile
# a .cpp or .c source (repository-relative) into OBJDIR with the flags given, plus EXTRA.
# The one place the compile command of a flavor is written. Every object depends on
# OBJDIR/.flags, a stamp of the compilers and flags (flags_stamp), so a changed flag rebuilds the
# objects and an unchanged set leaves them alone. The source stays the first prerequisite ($<).
define obj_rules
$(call flags_stamp,$(1)/.flags,$(2) $(4) / $(3) $(5) / $(6))
$(1)/%.o: %.cpp $(1)/.flags $(7)
	@mkdir -p $$(dir $$@)
	$(3) $(5) $(6) -MMD -MP -c -o $$@ $$<
$(1)/%.o: %.c $(1)/.flags $(7)
	@mkdir -p $$(dir $$@)
	$(2) $(4) $(6) -MMD -MP -c -o $$@ $$<
endef

# $(call lib_rules,ARCHIVE,OBJDIR,SOURCES,CC,CXX,CFLAGS,CXXFLAGS,EXTRA,PREREQS,AR): rules to build
# ARCHIVE from SOURCES with the flags given. The archive is removed and made afresh whenever it is
# rebuilt, and it is rebuilt whenever its object list changes: OBJDIR/.members is a stamp
# (flags_stamp) of the archiver and the object list, so a source taken off the list rebuilds the
# archive (an archive depending on its objects alone is not rebuilt then: no object is newer) and
# leaves no stale member. Proved by tools/selftest-flags.sh.
define lib_rules
$(2)_OBJS := $$(patsubst %.c,$(2)/%.o,$$(patsubst %.cpp,$(2)/%.o,$(3)))
$(call flags_stamp,$(2)/.members,$(10) $$($(2)_OBJS))
$(1): $$($(2)_OBJS) $(2)/.members
	@mkdir -p $$(dir $$@)
	@$$(RM) $$@
	$(10) rcsD $$@ $$($(2)_OBJS)
$(call obj_rules,$(2),$(4),$(5),$(6),$(7),$(8),$(9))
-include $$($(2)_OBJS:.o=.d)
endef

# $(eval $(call add_target_lib,NAME,SOURCES[,EXTRA_COMPILE_FLAGS])): the target-flavor library
# build/lib/libcivml-NAME.a, compiled with the restricted flags. A DLL links it by naming NAME
# in the ARCHIVES argument of add_dll.
define add_target_lib
$(call lib_rules,$(LIBDIR)/libcivml-$(1).a,$(OBJDIR)/lib-$(1),$(2),$$(CC),$$(CXX),$$(CFLAGS_RESTRICTED),$$(CXXFLAGS_RESTRICTED),$(3),$$(TC_STAMP),$$(AR))
endef

# The runtime every DLL links: the freestanding memory and string functions the compiler emits
# calls to (support/minicrt.cpp under LOADER_PREFIX). Built once; dll_rules links it into every DLL.
$(eval $(call add_target_lib,rt,$(LOADER_PREFIX)support/minicrt.cpp))

# $(call dll_rules,NAME,OUTDIR,SOURCES,LIBS,EXTRA_CXXFLAGS[,ARCHIVES]): rules to build
# OUTDIR/NAME.dll from SOURCES (.cpp or .c, repository-relative), the archives ARCHIVES (library
# names, dependants first) and the runtime. SOURCES are the DLL's own files (its exports, its
# entry point, whatever differs between DLLs); code shared between DLLs goes in a library.
define dll_rules
$(1)_OBJS := $$(patsubst %.c,$$(OBJDIR)/$(1)/%.o,$$(patsubst %.cpp,$$(OBJDIR)/$(1)/%.o,$(3)))
$(1)_ARCHIVES := $$(call lib_archive,$(6) rt)
$(call flags_stamp,$$(OBJDIR)/$(1)/.ldflags,$$(CXX) $$(LDFLAGS_DLL) $(4) / $$($(1)_ARCHIVES))
$(2)/$(1).dll: $$($(1)_OBJS) $$($(1)_ARCHIVES) $$(OBJDIR)/$(1)/.ldflags $$(TC_STAMP)
	@mkdir -p $$(dir $$@)
	$$(CXX) $$(LDFLAGS_DLL) -o $$@ $$($(1)_OBJS) $$($(1)_ARCHIVES) $$(LIB_BUILTINS) $(4)
$(call obj_rules,$$(OBJDIR)/$(1),$$(CC),$$(CXX),$$(CFLAGS_RESTRICTED),$$(CXXFLAGS_RESTRICTED),$(5),$$(TC_STAMP))
-include $$($(1)_OBJS:.o=.d)
endef

# $(eval $(call add_dll,NAME,SOURCES,LIBS[,EXTRA_COMPILE_FLAGS[,LINK_INPUTS[,ARCHIVES]]])): a
# product DLL. It joins DLLS, so `make build` builds it and `make gates` checks it
# against the import allow-list and the size budget. EXTRA_COMPILE_FLAGS are added
# to every compile of this DLL's own sources (the repository root is already on the include path);
# LINK_INPUTS are extra files passed to the link and rebuilt on when they change
# (a .def export file, for example); ARCHIVES are the libraries it links (add_target_lib).
define add_dll
$(call dll_rules,$(1),$(BUILD),$(2),$(3) $(5),$(4),$(6))
$(BUILD)/$(1).dll: $(5)
DLLS += $(BUILD)/$(1).dll
endef
