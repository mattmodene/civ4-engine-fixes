# mk/overlay-test.mk
#
# Purpose: the offline tests of the overlay-alignment analysis tool (FIX-001 Verification, "Overlay alignment:
#          the deterministic test"): tools/check-overlay-alignment.py over synthetic pictures made by the test,
#          including a misplaced marker and a missing marker that must fail. Part of `make test`, so of
#          `make check`. Python is run as `python3 -I -B` like the other tool tests; the test writes only
#          into a temporary directory.
# Authors: Matt Modene (@mattmodene)

.PHONY: test-overlay

test-overlay:
	python3 -I -B tests/tools/test_check_overlay_alignment.py

test: test-overlay
