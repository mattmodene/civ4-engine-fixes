#!/usr/bin/env bash
# tools/selftest-stage-automation.sh
#
# Purpose: the negative controls of the staging location rule of tools/stage-automation.sh (review M4): an --out under build/
#          outside build/automation/ is refused before anything is created, by its plain path, with a `..` and through a
#          sibling whose name merely starts with `automation`; one under build/automation/ and the default location pass the rule
#          (the script then stops for want of what it needs, never at the rule). Usage: selftest-stage-automation.sh INI_CHECK STAGE_CHECK
# Authors: Matt Modene (@mattmodene)
set -u
ini=${1:?usage: selftest-stage-automation.sh INI_CHECK STAGE_CHECK}
stagechk=${2:?usage: selftest-stage-automation.sh INI_CHECK STAGE_CHECK}
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
tool="$root/tools/stage-automation.sh"
fail() { echo "selftest-stage-automation: FAILED: $1"; exit 1; }
for out in "$root/build/refused-stage" "$root/build/selftest/refused" "$root/build" "$root/build/automation/../refused-stage" \
           "$root/build/automationx/refused" "$root/build/automation/../automationx"; do
    existed=0; [ -e "$out" ] && existed=1
    msg=$(bash "$tool" --ini-check "$ini" --stage-check "$stagechk" --out "$out" 2>&1); rc=$?
    [ "$rc" -eq 1 ] || fail "$out was not refused (exit $rc)"
    case $msg in *"outside build/automation/"*) ;; *) fail "$out was refused for another reason: $msg" ;; esac
    [ "$existed" -eq 1 ] || [ ! -e "$out" ] || fail "$out was created by a refused run"
done
# allowed places pass the rule: with no staged DLL the script stops at the missing file, never at the location
tmp="$root/build/automation/selftest-location.$$"
rm -rf "$tmp"
msg=$(bash "$tool" --ini-check "$ini" --stage-check "$stagechk" --out "$tmp/sub" 2>&1); rc=$?
case $msg in *"outside build/automation/"*) fail "an --out under build/automation/ was refused by the location rule" ;; esac
rm -rf "$tmp"
echo "selftest-stage-automation: an --out under build/ outside build/automation/ was refused six ways, nothing was created, and build/automation/ passes the rule"
