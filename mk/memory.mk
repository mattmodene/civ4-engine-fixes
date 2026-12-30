# mk/memory.mk
#
# Purpose: the memory-budget gate (CML-005 item 8b; vendor/loader/tools/check-memory.py, a kit file of role `gate`) over this repository's
#          built module DLLs, against tools/memory-budget.txt, and the gate's self-test. `check-memory` fails a DLL over its line, with no
#          line, or a line that names no built DLL. The figure of a DLL is its writable static data plus the `arena_budget_bytes` of its
#          sidecar (none of the three sidecars declares one, so the arena is 0 for each). The gate looks for a sidecar beside the DLL, and
#          the sidecars are committed beside the sources, so check-memory first copies them (the `sidecar` lines of the stage manifest) into
#          $(BUILD)/memory-sidecars/ and names that folder. `selftest-memory` is the kit's own test of the gate over synthetic PE files.
#          Both are part of `make check`. The test build's DLLs (build/test/) are not measured: they are never shipped.
# Authors: Matt Modene (@mattmodene)

MEMORY_BUDGET   := tools/memory-budget.txt
MEMORY_SIDECARS := $(BUILD)/memory-sidecars

.PHONY: check-memory selftest-memory

check-memory: verify-vendor $(DLLS)
	rm -rf $(MEMORY_SIDECARS)
	mkdir -p $(MEMORY_SIDECARS)
	awk '$$1 == "sidecar" { print $$2 }' tools/stage-manifest.txt | while read -r s; do cp "$$s" $(MEMORY_SIDECARS)/; done
	python3 -I -B $(LOADER_PREFIX)tools/check-memory.py --budget $(MEMORY_BUDGET) --sidecar-dir $(MEMORY_SIDECARS) $(DLLS)

selftest-memory: verify-vendor
	python3 -I -B $(LOADER_PREFIX)tests/tools/test_check_memory.py
