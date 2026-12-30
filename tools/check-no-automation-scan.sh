#!/usr/bin/env bash
# tools/check-no-automation-scan.sh
#
# Purpose: choose what `make check-no-automation` scans and run the gate over it. Usage:
#          check-no-automation-scan.sh GATE BUILD_DIR [TREE_OR_ARCHIVE...]
# Authors: Matt Modene (@mattmodene)
set -eu
gate=${1:?usage: check-no-automation-scan.sh GATE BUILD_DIR [TREE...]}
build=${2:?usage: check-no-automation-scan.sh GATE BUILD_DIR [TREE...]}
shift 2
# Purpose of the scan: the release DLLs under BUILD_DIR and the staged trees. build/automation and build/selftest are the
# module's own and the self-tests' output; build/wine is the throwaway prefix of test-regcall-wine (its drive_c holds Wine's own
# DLLs and a path with a space): none is a release artefact. Paths are NUL-delimited and kept whole, never split on whitespace.
# find runs to a file, not inside a process substitution, so that its failure (an unreadable directory, a missing BUILD_DIR) is
# seen and fails the gate (exit 2, as the gate's own "cannot read"); the excluded trees are pruned, never entered.
[ -d "$build" ] || { echo "check-no-automation: cannot read $build: no such directory" >&2; exit 2; }
list=$(mktemp); trap 'rm -f "$list"' EXIT
find "$build" \( -path "$build/automation" -o -path "$build/selftest" -o -path "$build/wine" \) -prune -o -name '*.dll' -print0 > "$list" \
    || { echo "check-no-automation: find under $build failed" >&2; exit 2; }
LC_ALL=C sort -z -o "$list" "$list" || { echo "check-no-automation: sorting the DLL list failed" >&2; exit 2; }
paths=()
while IFS= read -r -d '' f; do paths+=("$f"); done < "$list"
paths+=("$@")
if [ "${#paths[@]}" -eq 0 ]; then echo "check-no-automation: no release DLL or staged tree to scan; the gate is exercised by selftest-automation-gate"
else python3 -I -B "$gate" "${paths[@]}"; fi
