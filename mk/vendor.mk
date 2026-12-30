# mk/vendor.mk
#
# Purpose: the build-time check of the files vendored from the loader (CEF-001 items 3 and 6; the build kit, CML-005), its
#          positive control, and the compile check of the vendored SDK headers.
# Authors: Matt Modene (@mattmodene)

.PHONY: verify-vendor selftest-vendor check-sdk-headers

# Recomputes the SHA-256 of every vendored file against vendor/loader/pins.txt, with the kit's own pin verifier (vendored,
# CML-005 item 3: role `pin-tool`); fails on a mismatch, a missing file, a vendored file the record does not name, a symlink,
# a `kit` line the stated kit version does not list and a kit file of that version with no line.
verify-vendor:
	python3 -I -B vendor/loader/tools/check-vendor.py

# The positive control of the wiring (tests/tools/test_vendor_wiring.py): the verifier's own fault-by-fault tests are the
# loader's (CML-005 item 7). Plants a changed file of each kind, a missing file, a stray file, a dropped record line and a
# wrong kit version in a copy and requires the real Makefile to stop on each (`make verify-vendor`, `make build`,
# `make check-nobytes`, `make check-signatures`, `make test` and `make toolchain-verify` run on the copy), and the unaltered
# copy to pass.
selftest-vendor:
	python3 -I -B tests/tools/test_vendor_wiring.py

# The SDK headers (CEF-001 item 3) as the module build sees them: C11 and C++20 with the restricted flags
# of the vendored mk/common.mk (CFLAGS_RESTRICTED, CXXFLAGS_RESTRICTED: warnings are errors), for i686, so
# the layout assertions inside them are live. -I. is among those flags: the vendored path is the one a
# module includes.
SDK_HEADERS := vendor/loader/sdk/civml_sdk.h vendor/loader/sdk/civml_thiscall.h vendor/loader/sdk/civml_hotpath.h vendor/loader/sdk/civml_field.h

check-sdk-headers: verify-vendor $(TC_STAMP) $(SDK_HEADERS)
	@set -e; for h in $(SDK_HEADERS); do \
	  echo "== $$h as C11 and C++20, i686, module build flags"; \
	  $(CC) -x c $(CFLAGS_RESTRICTED) -fsyntax-only $$h; \
	  $(CXX) -x c++ $(CXXFLAGS_RESTRICTED) -fsyntax-only $$h; \
	done
