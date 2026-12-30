# mk/py24.mk
#
# Purpose: `make check-py24`: the Python 2.4 syntax lint of the scripts the game runs (its embedded Python is 2.4),
#          listed in tools/py24-files.txt. The checker is civ4-debug-tools' tools/check_py24.py, run in place from the
#          sibling checkout and not vendored (CEF-001 vendors from the loader only), or the file CIV4_PY24_CHECK
#          names; a missing checker fails with a message and is never a silent skip. `make selftest-py24` plants a
#          Python 2.4-invalid file and requires the checker to reject it. Both are part of `make check`. Python is run
#          as `python3 -I -B`. The checker is a lint, not a Python 2.4 interpreter; its runtime half runs in the
#          harness tests (tests/harness/py24_calls.py).
# Authors: Matt Modene (@mattmodene)

PY24_CHECK ?= $(if $(CIV4_PY24_CHECK),$(CIV4_PY24_CHECK),../civ4-debug-tools/tools/check_py24.py)
PY24_FILES := $(shell grep -v '^[[:space:]]*[#]' tools/py24-files.txt | sed 's/[[:space:]]*[#].*//' | grep -v '^[[:space:]]*$$')

.PHONY: check-py24 selftest-py24

check-py24:
	@test -f "$(PY24_CHECK)" || { echo "check-py24: the Python 2.4 check is missing ($(PY24_CHECK) not found); check out civ4-debug-tools beside this repository or set CIV4_PY24_CHECK to its tools/check_py24.py" >&2; exit 2; }
	python3 -I -B "$(PY24_CHECK)" $(PY24_FILES)

selftest-py24:
	@test -f "$(PY24_CHECK)" || { echo "selftest-py24: the Python 2.4 check is missing ($(PY24_CHECK) not found); check out civ4-debug-tools beside this repository or set CIV4_PY24_CHECK to its tools/check_py24.py" >&2; exit 2; }
	python3 -I -B tests/tools/test_check_py24.py "$(PY24_CHECK)"

# The names those scripts and the harness's requests use, held to the mod's published source. Not in `make check`: it needs a checkout of the mod.
.PHONY: check-game-api
C2C_REV ?= HEAD
check-game-api:
	@[ -n "$(C2C_REPO)" ] || { echo "check-game-api: name a Caveman2Cosmos checkout: make check-game-api C2C_REPO=dir" >&2; exit 2; }
	python3 -I -B tools/check-game-api.py --c2c "$(C2C_REPO)" --rev "$(C2C_REV)"
