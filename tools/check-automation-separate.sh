#!/usr/bin/env bash
# tools/check-automation-separate.sh
#
# Purpose: the checks that keep the agent-automation module (modules/automation/) out of the default build
#          and keep its marker in its image. Three modes, both exit 0 (holds), 1 (violated) or 2 (bad usage):
#            layout MAKEFILES INPUTS DLLS
#                MAKEFILES: make's $(MAKEFILE_LIST) (what was really included); INPUTS: the default build's object and
#                archive list (DLL_LINK_INPUTS); DLLS: the default build's DLL names. Fails when any makefile or input
#                lies under modules/automation/, or any DLL name holds "automation". Texts, not the file system, so the
#                self-test can feed it a planted list.
#            manifest FILE
#                FILE is a staging manifest (tools/stage-manifest.txt for `make stage-play`, tools/stage-manifest-test.txt for `make stage-test`)
#                (CEF-004 item 3). Fails when any line outside a comment names a path holding "automation" (any case): the
#                module is staged only by tools/stage-automation.sh (CEF-005 item 5).
#            marker DIR
#                When DIR holds a module.mk (the module exists), a source file under DIR must use both
#                CIV4CEF_AUTOMATION_MARKER_DEFINE and CIV4CEF_AUTOMATION_MARKER_TOUCH (modules/automation/marker.h), so
#                the linker cannot drop the marker. With no module.mk there is nothing to check and it passes.
# Authors: Matt Modene (@mattmodene)
set -u
mode=${1:-}
case $mode in
layout)
    [ $# -eq 4 ] || { echo "usage: $0 layout MAKEFILES INPUTS DLLS" >&2; exit 2; }
    # MAKEFILE_LIST also names the compiler's dependency files (`.d`, included by every object rule). The native tests of the
    # module compile its sources for the host, so their `.d` files name modules/automation/ legitimately; they are not
    # makefiles of the default build, and the default DLLs' own objects are checked in INPUTS below.
    mk_only=
    for f in $2; do
        case $f in *.d) ;; *) mk_only="$mk_only $f" ;; esac
    done
    for what in "$mk_only" "$3"; do
        case " $what " in
        *modules/automation/*)
            echo "check-automation-separate: FAILED: the default build includes or links something under modules/automation/" >&2; exit 1 ;;
        esac
    done
    for d in $4; do
        case ${d##*/} in
        *automation*) echo "check-automation-separate: FAILED: a DLL of the default build is an automation DLL: $d" >&2; exit 1 ;;
        esac
    done
    echo "check-automation-separate: nothing under modules/automation/ is in the default build"
    ;;
manifest)
    [ $# -eq 2 ] || { echo "usage: $0 manifest FILE" >&2; exit 2; }
    [ -f "$2" ] || { echo "check-automation-separate: cannot read $2" >&2; exit 2; }
    if hit=$(sed -e 's/#.*$//' "$2" | grep -in 'automation'); then
        echo "check-automation-separate: FAILED: the staging manifest $2 names an automation path: $hit" >&2; exit 1
    fi
    echo "check-automation-separate: the staging manifest names no automation path"
    ;;
marker)
    [ $# -eq 2 ] || { echo "usage: $0 marker DIR" >&2; exit 2; }
    dir=$2
    if [ ! -f "$dir/module.mk" ]; then echo "check-automation-marker: no module yet ($dir/module.mk absent)"; exit 0; fi
    ok=1
    for sym in CIV4CEF_AUTOMATION_MARKER_DEFINE CIV4CEF_AUTOMATION_MARKER_TOUCH; do
        if ! grep -rqE --include='*.c' --include='*.cpp' --include='*.cc' "$sym" "$dir"; then
            echo "check-automation-marker: FAILED: no source under $dir uses $sym, so the marker may be dropped at link time" >&2; ok=0
        fi
    done
    [ $ok -eq 1 ] || exit 1
    echo "check-automation-marker: the module defines and touches its marker"
    ;;
*) echo "usage: $0 layout|manifest|marker ..." >&2; exit 2 ;;
esac
