#!/usr/bin/env bash
# tools/selftest-automation-separate.sh
#
# Purpose: the negative controls of tools/check-automation-separate.sh and of the marker header check. Everything
#          planted lives in the one scratch directory given as the argument (the make target passes build/selftest/...);
#          nothing is written into the real tree. Real `make` is run on scratch makefiles that mimic mk/modules.mk
#          (filtered, unfiltered, and filter commented out), so the check is shown to read make's actual include list.
#          Usage: selftest-automation-separate.sh SCRATCH_DIR
# Authors: Matt Modene (@mattmodene)
set -eu
d=${1:?usage: selftest-automation-separate.sh SCRATCH_DIR}
root=$(pwd)
tool="$root/tools/check-automation-separate.sh"
gate="$root/tools/check-no-automation.py"
header="$root/modules/automation/marker.h"
mkdir -p "$d/scratch/modules/automation" "$d/scratch/modules/ok" "$d/hdr" "$d/modsrc"
fail() { echo "selftest-automation-separate: FAILED: $1"; exit 1; }
: > "$d/scratch/modules/automation/module.mk"
: > "$d/scratch/modules/ok/module.mk"
sm="$d/scratch"
tab=$(printf '\t')
body="all:
${tab}@bash $tool layout \"\$(MAKEFILE_LIST)\" \"\" \"\""
printf '%s\n%s\n' '-include $(filter-out $(SM)/modules/automation/%,$(wildcard $(SM)/modules/*/module.mk))' "$body" > "$d/filtered.mk"
printf '%s\n%s\n' '-include $(wildcard $(SM)/modules/*/module.mk)' "$body" > "$d/unfiltered.mk"
printf '%s\n%s\n%s\n' '#-include $(filter-out $(SM)/modules/automation/%,$(wildcard $(SM)/modules/*/module.mk))' '-include $(wildcard $(SM)/modules/*/module.mk)' "$body" > "$d/commented.mk"
make -s -f "$d/filtered.mk" SM="$sm" > /dev/null || fail "layout rejected a build whose filter keeps modules/automation/ out"
for f in unfiltered commented; do
    if make -s -f "$d/$f.mk" SM="$sm" > /dev/null 2>&1; then fail "layout accepted a build that includes modules/automation/module.mk ($f)"; fi
done
bash "$tool" layout "" "build/obj/x/modules/automation/a.o" "" > /dev/null 2>&1 && fail "layout accepted an automation object"
bash "$tool" layout "" "" "minimap.dll automation.dll" > /dev/null 2>&1 && fail "layout accepted an automation DLL name"
bash "$tool" layout "Makefile mk/gates.mk" "build/obj/minimap/a.o" "minimap.dll" > /dev/null || fail "layout rejected a clean build"
# the host-compiled native tests of the module leave dependency files naming its sources: not makefiles of the default build
bash "$tool" layout "Makefile build/native/obj/test-automation-pump/modules/automation/core/pump.d mk/gates.mk" "build/obj/minimap/a.o" "minimap.dll" > /dev/null \
    || fail "layout rejected a dependency file of a native test"
bash "$tool" layout "Makefile build/native/obj/t/modules/automation/core/pump.d modules/automation/module.mk" "" "" > /dev/null 2>&1 \
    && fail "layout accepted a makefile under modules/automation/ beside a dependency file"
# the staging manifest (read by `make stage-play` and `make stage-test`) must name no automation path
printf '# comment about automation is not a path\nfile build/minimap.dll civ4ml/modules/minimap.dll\n' > "$d/manifest-ok.txt"
bash "$tool" manifest "$d/manifest-ok.txt" > /dev/null || fail "manifest check rejected a clean manifest (a comment may say automation)"
for line in 'file build/automation/automation.dll civ4ml/modules/automation.dll' 'file build/minimap.dll civ4ml/modules/Automation.dll' \
            'config modules/automation/automation.ini civ4ml/civ4ml.ini' 'sidecar modules/automation/automation.module.ini civ4ml/modules/automation.module.ini'; do
    printf 'file build/minimap.dll civ4ml/modules/minimap.dll\n%s\n' "$line" > "$d/manifest-bad.txt"
    bash "$tool" manifest "$d/manifest-bad.txt" > /dev/null 2>&1 && fail "manifest check accepted: $line"
done
rc=0; bash "$tool" manifest "$d/absent.txt" > /dev/null 2>&1 || rc=$?
[ "$rc" -eq 2 ] || fail "manifest check did not give exit 2 for an unreadable file"
bash "$tool" manifest "$root/tools/stage-manifest.txt" > /dev/null || fail "the real staging manifest names an automation path"
# the marker retention check: passes with no module, fails for a module that never uses the marker, passes when it does
bash "$tool" marker "$d/modsrc" > /dev/null || fail "marker check failed with no module"
: > "$d/modsrc/module.mk"; printf 'int x;\n' > "$d/modsrc/a.cpp"
bash "$tool" marker "$d/modsrc" > /dev/null 2>&1 && fail "marker check accepted a module that never uses the marker"
printf 'CIV4CEF_AUTOMATION_MARKER_DEFINE;\nint f() { return CIV4CEF_AUTOMATION_MARKER_TOUCH(); }\n' > "$d/modsrc/a.cpp"
bash "$tool" marker "$d/modsrc" > /dev/null || fail "marker check rejected a module that defines and touches the marker"
# --check-header: a mismatched or missing marker is exit 2
printf '#define CIV4CEF_AUTOMATION_MARKER "SOMETHING-ELSE"\n' > "$d/hdr/bad.h"
printf '// no marker\n' > "$d/hdr/none.h"
for h in bad none; do
    rc=0; python3 -I -B "$gate" --check-header "$d/hdr/$h.h" > /dev/null 2>&1 || rc=$?
    [ "$rc" -eq 2 ] || fail "a mismatched header ($h) did not give exit 2 (got $rc)"
done
python3 -I -B "$gate" --check-header "$header" || fail "the real header does not match the gate"
# --require: exit 1 for a file without the marker, 0 with it
printf 'MZ clean' > "$d/req-clean.dll"; printf 'MZ CIV4CEF-TEST-AUTOMATION' > "$d/req-marked.dll"
rc=0; python3 -I -B "$gate" --require "$d/req-clean.dll" > /dev/null || rc=$?
[ "$rc" -eq 1 ] || fail "--require accepted a DLL without the marker"
python3 -I -B "$gate" --require "$d/req-marked.dll" > /dev/null || fail "--require rejected a DLL with the marker"
echo "selftest-automation-separate: layout rejected a planted automation makefile (unfiltered and commented-out filter), object and DLL name and accepted the filtered and clean builds; the marker check rejected a module that drops the marker; a mismatched header gave exit 2; --require works; the manifest check rejected four planted automation lines"
