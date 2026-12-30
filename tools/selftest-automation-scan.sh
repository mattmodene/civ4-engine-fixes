#!/usr/bin/env bash
# tools/selftest-automation-scan.sh
#
# Purpose: the regression test of tools/check-no-automation-scan.sh (what `make check-no-automation` scans). A directory whose
#          name holds a space must be scanned as one path, not split into words (once `make check` failed with "cannot read
#          .../Program" after `make test-regcall-wine` left a Wine prefix with `drive_c/Program Files` under build/); and the
#          throwaway Wine prefix (build/wine) is not a release artefact and is not scanned. Everything planted lives in the
#          scratch directory given as the argument.
#          Usage: selftest-automation-scan.sh SCRATCH_DIR
# Authors: Matt Modene (@mattmodene)
set -eu
d=${1:?usage: selftest-automation-scan.sh SCRATCH_DIR}
root=$(pwd)
scan="$root/tools/check-no-automation-scan.sh"
gate="$root/tools/check-no-automation.py"
fail() { echo "selftest-automation-scan: FAILED: $1"; exit 1; }
m=$(sed -n 's/.*CIV4CEF_AUTOMATION_MARKER *"\(.*\)"/\1/p' "$root/modules/automation/marker.h")
[ -n "$m" ] || fail "no marker in the header"
if [ -d "$d" ]; then find "$d" -depth -delete; fi
run() { rc=0; bash "$scan" "$gate" "$@" > "$d/out.txt" 2>&1 || rc=$?; }
# 1. a clean DLL under a spaced directory: accepted (exit 0), no "cannot read"
mkdir -p "$d/b1/Program Files/x" "$d/b1/wine/drive_c/Program Files"
printf 'MZ\0\0clean\0' > "$d/b1/Program Files/x/ok.dll"
run "$d/b1"
[ "$rc" -eq 0 ] || fail "a clean DLL under a directory with a space was not accepted (exit $rc): $(cat "$d/out.txt")"
# 2. a marked DLL under a spaced directory: rejected by the marker (exit 1), not by a path error (exit 2)
mkdir -p "$d/b2/Program Files/x"
printf 'MZ\0\0%s\0\0' "$m" > "$d/b2/Program Files/x/bad.dll"
run "$d/b2"
[ "$rc" -eq 1 ] || fail "a marked DLL under a directory with a space did not give exit 1 (got $rc): $(cat "$d/out.txt")"
# 3. the throwaway Wine prefix is not scanned: a marked DLL there is ignored
mkdir -p "$d/b3/wine/prefix/drive_c/Program Files/Wine"
printf 'MZ\0\0%s\0\0' "$m" > "$d/b3/wine/prefix/drive_c/Program Files/Wine/w.dll"
run "$d/b3"
[ "$rc" -eq 0 ] || fail "a DLL under build/wine was scanned (exit $rc): $(cat "$d/out.txt")"
# 4. a spaced staged tree is scanned too
mkdir -p "$d/b4" "$d/tree with space"
printf 'MZ\0\0%s\0\0' "$m" > "$d/tree with space/m.dll"
run "$d/b4" "$d/tree with space"
[ "$rc" -eq 1 ] || fail "a marked file in a staged tree with a space did not give exit 1 (got $rc): $(cat "$d/out.txt")"
# 5. a name with a newline is kept whole: a marked DLL named with a newline is rejected by the marker (exit 1)
mkdir -p "$d/b5/odd"
printf 'MZ\0\0%s\0\0' "$m" > "$d/b5/odd/a
b.dll"
run "$d/b5"
[ "$rc" -eq 1 ] || fail "a marked DLL whose name holds a newline did not give exit 1 (got $rc): $(cat "$d/out.txt")"
# 6. a failing find is a failing gate, not a silent pass: a missing build directory gives exit 2
run "$d/absent"
[ "$rc" -eq 2 ] || fail "a missing build directory did not give exit 2 (got $rc): $(cat "$d/out.txt")"
echo "selftest-automation-scan: a DLL or tree under a path with a space is scanned whole (accepted clean, rejected marked), a name with a newline is kept whole, a missing build directory fails, and build/wine is not scanned"
