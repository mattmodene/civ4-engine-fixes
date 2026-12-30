# mk/harness.mk
#
# Purpose: the tests of the agent test driver in harness/ (owner decision D3, 2026-12-02). pytest is a development
#          dependency of this repository, needed only here: `make check` fails with a clear message when it is
#          missing. Part of `make test`, so of `make check`. The tests that run a real script of a sibling checkout
#          (civ4-mod-loader, civ4-debug-tools) need CIV4ML_REPO and CIV4DBG_REPO set to those checkouts and skip
#          without them; the tests of the Heroic reader skip unless CIV4_HEROIC_MODULE names one. The tests write
#          only into pytest's temporary folders, never into the game or a repository. Those folders are removed as the
#          tests pass; the folder of a failed test is kept, and pytest removes old ones by its own default count (its folder is shared by every
#          project of the user, so no smaller count is set here). They are made in the system's temporary
#          folder; set PYTEST_DEBUG_TEMPROOT to an existing folder to have them elsewhere (another disk, more space).
# Authors: Matt Modene (@mattmodene)

.PHONY: test-harness check-manager-contract selftest-manager-contract

test-harness:
	@python3 -c 'import pytest' 2>/dev/null || { echo "make test-harness: pytest is a development dependency of this repository (pip install pytest, or the distribution package); it is missing" >&2; exit 1; }
	python3 -I -B -m pytest -q -p no:cacheprovider -o tmp_path_retention_policy=failed tests/harness

test: test-harness

# The harness's copy of civ4ml-manager's client-contract fixtures (CMM-011 Appendix A.7, CEF-007) must equal the manager's own:
# CIV4ML_MANAGER_REPO names the checkout (default: the sibling ../civ4ml-manager); a missing checkout fails, never a skip.
check-manager-contract:
	python3 -I -B tools/check-manager-contract.py

selftest-manager-contract:
	python3 -I -B tools/check-manager-contract.py --selftest
