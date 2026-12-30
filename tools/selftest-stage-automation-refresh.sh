#!/usr/bin/env bash
# tools/selftest-stage-automation-refresh.sh
#
# Purpose: the in-place refresh of `make stage-automation` (HOST-007 item 4, CEF-004 part A item 3), with the real built DLL and the real stage
#          script: a target that holds a developer stage of this producer is replaced atomically by the new stage; a stage of another kind
#          (for-play, test) or producer, a directory that is not a stage, a stage whose manifest does not match and a symbolic link are
#          refused and left exactly as they were (the cases are tools/lib-selftest-refresh.sh's). The scratch is under build/automation/,
#          the one place under build/ where the module's marker may be (check-no-automation does not read it), and is removed at the end.
#          Usage: selftest-stage-automation-refresh.sh INI_CHECK STAGE_CHECK
# Authors: Matt Modene (@mattmodene)
# Exit codes: 0 every case behaved as expected, 1 a case failed, 2 usage error.

set -u
[ $# -eq 2 ] || { echo "usage: selftest-stage-automation-refresh.sh INI_CHECK STAGE_CHECK" >&2; exit 2; }
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
case $1 in /*) ini_check=$1 ;; *) ini_check="$root/$1" ;; esac
case $2 in /*) stage_check=$2 ;; *) stage_check="$root/$2" ;; esac
[ -x "$ini_check" ] && [ -x "$stage_check" ] || { echo "selftest-stage-automation-refresh: the two commands must exist" >&2; exit 2; }
work="$root/build/automation/refresh-selftest.$$"
trap '[ ! -d "$work" ] || find "$work" -depth -delete' EXIT
mkdir -p "$work"
fail=0
pass() { echo "PASS $*"; }
bad()  { echo "FAIL $*"; fail=1; }
# shellcheck source=tools/lib-selftest-refresh.sh
. "$root/tools/lib-selftest-refresh.sh"

stager() { bash "$root/tools/stage-automation.sh" --ini-check "$ini_check" --stage-check "$stage_check" --out "$1"; }
refresh_cases automation developer stager "$work" civ4ml/civ4ml.ini

[ "$fail" -eq 0 ] && echo "selftest-stage-automation-refresh: every case behaved as expected" || echo "selftest-stage-automation-refresh: FAILED"
exit "$fail"
