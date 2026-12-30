#!/usr/bin/env bash
# tests/pak-mapping/run-restore-control.sh
#
# Purpose: `make selftest-pak-mapping`: the positive control of the current-group restore. A copy of the module's core without the
#          write that puts the group back is built into the native test, which must fail; the unchanged core must pass.
#          Usage: run-restore-control.sh BUILD_DIR CXX [CXXFLAGS ...]      (from the repository root)
# Authors: Matt Modene (@mattmodene)
# Exit codes: 0 as expected, 1 otherwise, 2 usage error.

set -u

[ $# -ge 2 ] || { echo "usage: run-restore-control.sh BUILD_DIR CXX [CXXFLAGS ...]" >&2; exit 2; }
build=$1
shift
core=modules/pak-mapping/core/pak_mapping.cpp
test_cpp=tests/pak-mapping/test_pak_mapping.cpp
mkdir -p "$build"
sed -e 's/const CivmlStatus restored = engine\.write(.*);$/const CivmlStatus restored = CIVML_OK;/' "$core" > "$build/no-restore.cpp"
cmp -s "$core" "$build/no-restore.cpp" && { echo "FAIL the edit changed nothing" >&2; exit 1; }
"$@" -o "$build/real" "$test_cpp" "$core" || exit 1
"$@" -o "$build/no-restore" "$test_cpp" "$build/no-restore.cpp" || exit 1
"$build/real" > "$build/real.out" 2>&1 || { cat "$build/real.out"; echo "FAIL the unchanged core does not pass" >&2; exit 1; }
rc=0
"$build/no-restore" > "$build/no-restore.out" 2>&1 || rc=$?
if [ "$rc" -eq 1 ] && grep -q 'FAIL.*data_before' "$build/no-restore.out"; then
    echo "PASS a core without the restore fails the test (exit 1): $(tail -n 1 "$build/no-restore.out")"
else
    cat "$build/no-restore.out"
    echo "FAIL a core without the restore was not caught (exit $rc)" >&2
    exit 1
fi
