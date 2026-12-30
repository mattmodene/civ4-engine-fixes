# mk/nobytes.mk
#
# Purpose: the repository-wide no-bytes gate (CML-002 items 6 and 9) and its negative controls. The gate
#          is the loader's file, vendored (CEF-001 item 6); it is verified before it
#          runs. `check-nobytes` scans the committed file set; `selftest-nobytes` proves it fails on every
#          forbidden kind. Both run in `make check`.
# Authors: Matt Modene (@mattmodene)

.PHONY: check-nobytes selftest-nobytes nobytes-rules-hash

# Rules: vendor/loader/tools/check-nobytes.py, documented in docs/nobytes-gate.md. The allow-list stays
# here, in tools/nobytes-digests.txt. The vendored gate is checked against its recorded SHA-256 first.
check-nobytes: verify-vendor
	python3 -I -B vendor/loader/tools/check-nobytes.py

# Plants one file of each forbidden kind in a throwaway git repository and requires the gate to reject it
# (exit 1, the expected kind), and to accept the clean controls.
selftest-nobytes: verify-vendor
	python3 -I -B tests/tools/test_check_nobytes.py

# The rule-set id and the id of the tool's own body; civ4-mod-loader must print the same two values.
nobytes-rules-hash:
	@echo "rules $$(python3 -I -B vendor/loader/tools/check-nobytes.py --rules-hash)"
	@echo "body  $$(python3 -I -B vendor/loader/tools/check-nobytes.py --body-hash)"
