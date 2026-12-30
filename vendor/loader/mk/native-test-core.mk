# mk/native-test-core.mk
#
# Purpose: the generic half of the native-test infrastructure (CML-003 item 8): build portable code and its
#          tests with the HOST compiler under AddressSanitizer and UndefinedBehaviorSanitizer, run them, and
#          fail on any finding. It names no directory of this repository, so a repository that carries the
#          loader's build files elsewhere (civ4-engine-fixes: vendor/loader/) includes it as it is. What is
#          specific to the loader (the include directories of core/ and hook/, the portable libraries, the
#          Python tool tests, the boundary-header check) is in mk/native-test.mk, which includes this file.
#          It needs mk/common.mk first (BUILD, flags_stamp, obj_rules, lib_rules).
# Authors: Matt Modene (@mattmodene)
#
# Why the host compiler and not the pinned llvm-mingw: sanitizer runtimes exist for the host, not for the
# i686-windows target. The pin still builds the DLLs; this build only proves the portable logic. The
# profile's own constraints stay enforced by the separate import and size gates on the cross build. The
# native build does still use the restricted-subset language flags (no exceptions, no RTTI).
#
# Override the compiler with NATIVE_CC / NATIVE_CXX (default: clang if present, else gcc). Needs the
# compiler's sanitizer runtimes installed.
#
# Set NATIVE_INC (the -I flags of the native compiles) before including this file; the default is the
# repository root alone. Extending:
#   $(eval $(call add_native_test,NAME,SOURCES[,LIBS[,EXTRA_FLAGS]]))
# builds build/native/NAME from its own SOURCES (.cpp or .c, repository-relative) plus the native libraries
# LIBS (add_native_lib, dependants first; none for a test that lists all its sources), compiles those
# SOURCES with EXTRA_FLAGS added, and adds it to `make test`.
# A Wine smoke test of a purpose-built host exe (CML-003 item 8, advisory) is a different kind of target and
# belongs in its own mk file and its own target (suggested name: test-wine); it should not be folded into
# `test`.

NATIVE_BUILD  := $(BUILD)/native
NATIVE_OBJ    := $(NATIVE_BUILD)/obj
NATIVE_LIBDIR := $(NATIVE_BUILD)/lib

ifeq ($(origin NATIVE_CXX),undefined)
NATIVE_CXX := $(if $(shell command -v clang++ 2>/dev/null),clang++,g++)
endif
ifeq ($(origin NATIVE_CC),undefined)
NATIVE_CC := $(if $(shell command -v clang 2>/dev/null),clang,gcc)
endif
ifeq ($(origin NATIVE_AR),undefined)
NATIVE_AR := $(if $(shell command -v llvm-ar 2>/dev/null),llvm-ar,ar)
endif

NATIVE_INC   ?= -I.
NATIVE_SAN   := -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer
NATIVE_WARN  := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Werror
NATIVE_CXXFLAGS := -std=c++20 -fno-exceptions -fno-rtti $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(NATIVE_INC)
NATIVE_CFLAGS   := -std=c11 $(NATIVE_WARN) -g -O1 $(NATIVE_SAN) $(NATIVE_INC)

# A sanitizer report must change the exit status (halt_on_error), leaks included. detect_stack_use_after_return moves
# stack frames to the heap and poisons them on return, so a pointer into a dead frame is reported (a
# pack_stage_check verdict kept a pointer into a local); the compilers of this tree build it in (clang's default mode
# is `runtime`), the cost is memory and speed in the test runs only.
NATIVE_RUN_ENV := ASAN_OPTIONS=halt_on_error=1:detect_leaks=1:abort_on_error=0:detect_stack_use_after_return=1 \
                  UBSAN_OPTIONS=print_stacktrace=1:halt_on_error=1

NATIVE_TESTS :=

# $(call native_archive,NAMES): the archive paths of native libraries, in the order given.
native_archive = $(foreach l,$(1),$(NATIVE_LIBDIR)/libcivml-$(l).a)

# $(eval $(call add_native_lib,NAME,SOURCES[,EXTRA_COMPILE_FLAGS])): the native-flavor library
# build/native/lib/libcivml-NAME.a (host compiler, sanitizers, the subset language flags).
# Built with the same flavor-independent rules as the target libraries (mk/common.mk lib_rules).
define add_native_lib
$(call lib_rules,$(NATIVE_LIBDIR)/libcivml-$(1).a,$(NATIVE_OBJ)/lib-$(1),$(2),$$(NATIVE_CC),$$(NATIVE_CXX),$$(NATIVE_CFLAGS),$$(NATIVE_CXXFLAGS),$(3),,$$(NATIVE_AR))
endef

# $(eval $(call add_native_test,NAME,SOURCES[,LIBS[,EXTRA_FLAGS]]))
define add_native_test
$(1)_NOBJS := $$(patsubst %.c,$$(NATIVE_OBJ)/$(1)/%.o,$$(patsubst %.cpp,$$(NATIVE_OBJ)/$(1)/%.o,$(2)))
$(1)_NLIBS := $$(call native_archive,$(3))
$(call flags_stamp,$$(NATIVE_OBJ)/$(1)/.ldflags,$$(NATIVE_CXX) $$(NATIVE_CXXFLAGS))
$$(NATIVE_BUILD)/$(1): $$($(1)_NOBJS) $$($(1)_NLIBS) $$(NATIVE_OBJ)/$(1)/.ldflags
	@mkdir -p $$(dir $$@)
	$$(NATIVE_CXX) $$(NATIVE_CXXFLAGS) -o $$@ $$($(1)_NOBJS) $$($(1)_NLIBS)
$(call obj_rules,$$(NATIVE_OBJ)/$(1),$$(NATIVE_CC),$$(NATIVE_CXX),$$(NATIVE_CFLAGS),$$(NATIVE_CXXFLAGS),$(4),)
-include $$($(1)_NOBJS:.o=.d)
NATIVE_TESTS += $$(NATIVE_BUILD)/$(1)
test-native: $$(NATIVE_BUILD)/$(1)
endef

# Run every registered test binary, in registration order; stop at the first failure.
test-native:
	@set -e; for t in $(NATIVE_TESTS); do echo "== $$t"; env $(NATIVE_RUN_ENV) $$t; done

test: test-native

.PHONY: test test-native
