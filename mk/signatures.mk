# mk/signatures.mk
#
# Purpose: the hashed-signature checks (CML-002 items 2, 3 and 6): this repository's windows, the loader's
#          vendored windows, and the overlap between the two for the same image. Both the checker (the kit's
#          vendor/loader/tools/hash-signature.py) and the tool that arranges the files so that checker applies to them
#          (the kit's vendor/loader/tools/check-signatures.py; CML-005 items 1 and 7) are the loader's, vendored; the
#          format is the loader's docs/sighash-format.md.
# Authors: Matt Modene (@mattmodene)

.PHONY: check-signatures selftest-signatures

# The window rules per file, no overlap within an image (a directory of signatures/), and no overlap
# between a window here and the loader's windows for the same image (signatures/loader/<image>/).
check-signatures: verify-vendor
	python3 -I -B vendor/loader/tools/check-signatures.py

# One negative control per rule on synthetic windows: a window below the minimum, one overlapping another
# of its image, one overlapping a loader window, an image with no loader windows, an unparseable file. The control
# is the kit's vendored fixture (vendor/loader/tests/tools/test_check_signatures.py), which finds the tool by its own
# location and writes beside it; it runs on a scratch copy of the two tools it needs, never inside vendor/.
SIGCHECK_SCRATCH = $(BUILD)/selftest-signatures-kit.$(SELFTEST_RUN)

selftest-signatures: verify-vendor
	rm -rf $(SIGCHECK_SCRATCH)
	mkdir -p $(SIGCHECK_SCRATCH)/tools $(SIGCHECK_SCRATCH)/tests/tools
	cp vendor/loader/tools/check-signatures.py vendor/loader/tools/hash-signature.py $(SIGCHECK_SCRATCH)/tools/
	cp vendor/loader/tests/tools/test_check_signatures.py $(SIGCHECK_SCRATCH)/tests/tools/
	python3 -I -B $(SIGCHECK_SCRATCH)/tests/tools/test_check_signatures.py
	rm -rf $(SIGCHECK_SCRATCH)
