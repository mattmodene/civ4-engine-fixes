#!/usr/bin/env bash
# tools/fresh-build.sh
#
# Purpose: whether the built DLLs are what the present source gives. `make` rebuilds by file time, so a source that arrives with an old
#          time leaves an older DLL in place, and a variable of the environment or of the command line can change a compiler or a flag.
#          This builds the same DLLs from nothing, in an empty directory and with no variable but PATH, and compares the bytes. Every
#          stage goal runs it (mk/stage.mk, mk/automation-package.mk). It writes to a folder of its own, `fresh.XXXXXX` under the build
#          directory (under `automation/` for the automation module, the one place its DLL may lie), and removes that; two runs at once
#          (`make -j`, two shells) do not share one.
# Authors: Matt Modene (@mattmodene)
#
# Usage: fresh-build.sh BUILD-DIRECTORY (release | test | automation) LOADER_SRC DLL...
#        BUILD-DIRECTORY and the DLLs under it are those of the build under test (build/test for the test build).
# Exit: 0 every DLL is what the source builds, 1 one is not or the build failed, 2 usage error

set -euo pipefail

[ $# -ge 4 ] && [ -n "$1" ] && [ -d "$1" ] || { echo "usage: fresh-build.sh BUILD-DIRECTORY (release | test | automation) LOADER_SRC DLL..." >&2; exit 2; }
build=$1 kind=$2 loader=$3
shift 3
home=$build
[ "$kind" != automation ] || home=$build/automation
mkdir -p -- "$home"
fresh=$(mktemp -d "$home/fresh.XXXXXX")
trap 'rm -rf -- "$fresh"' EXIT
case $kind in
    release) args=(build) made=$fresh ;;
    test) args=(build TEST_BUILD=1) made=$fresh/test ;;
    automation) args=(-f mk/automation-build.mk automation-dll) made=$fresh ;;
    *) echo "fresh-build: no such build: $kind" >&2; exit 2 ;;
esac

if ! env -i PATH="$PATH" make --no-print-directory "${args[@]}" BUILD="$fresh" LOADER_SRC="$loader" > "$fresh/log.txt" 2>&1; then
    tail -n 20 -- "$fresh/log.txt" >&2
    echo "fresh-build: the source does not build from nothing" >&2
    exit 1
fi
bad=0
for dll in "$@"; do
    if cmp -s -- "$dll" "$made/${dll#"$build"/}"; then
        echo "fresh-build: $dll is what the source builds"
    else
        echo "fresh-build: $dll is not what the source builds: a source file is newer than its time says, or a variable changed the build" >&2
        bad=1
    fi
done
[ $bad = 0 ] || echo "fresh-build: unset the variables of the build (CXX, CC, AR and the like), remove the obj, lib, gen and automation folders under $build, and run the goal again" >&2
exit $bad
