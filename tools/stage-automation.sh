#!/usr/bin/env bash
# tools/stage-automation.sh
#
# Purpose: `make stage-automation` (CEF-005 item 3): write the agent-automation module's developer stage, the module's
#          only stage. It holds exactly: the built DLL, its metadata sidecar, the default configuration (the module's section
#          with `enabled=true` and no other key, CEF-005 item 8; default-configuration input, never installed as a file),
#          `stage.ini` (`kind=developer`, HOST-007 item 9 form, `producer_version` read from ENGINE_FIXES_VERSION) and
#          `MANIFEST.sha256`. It is built in a hidden sibling directory and moved into place only after every check passed
#          (the loader's lib-stage-atomic.sh, vendored), so a failure leaves the target as it was. The target is new, empty or a
#          developer stage of this producer, which is refreshed in place and replaced atomically (HOST-007 item 4, CEF-004 part A
#          item 3); any other occupant is refused. It is never written into a game folder, a Steam library or a Wine prefix (the
#          loader's staging library refuses them), and installs nothing. The developer archive and every profile that lists the module
#          are made from this one stage. `make stage-play` and `make stage-test` never stage the module; this is the only script that
#          does. The DLL must hold the marker, and the sidecar and the configuration must exist; the configuration is checked by the
#          loader's own parser and the finished stage by the loader's own stage checker under the developer mask.
# Authors: Matt Modene (@mattmodene)
#
# Usage: tools/stage-automation.sh --ini-check BIN --stage-check BIN [--out DIR] [--allow-outside]
#   --ini-check   the host command built from tools/ini-check.cpp (the loader's HOST-004 parser as a command); required
#   --stage-check the host command built from the loader's tools/civml-stage-check.cpp (the loader's stage checker); required
#   --out         the staging directory; default stage/automation under the repository (git-ignored)
#   --allow-outside  permit an --out outside the repository (the refusals of the staging library still apply)
# Exit codes: 0 staged, 1 a required file is missing, the DLL lacks the marker, the target is refused or a check failed, 2 usage error.

set -euo pipefail

usage() { echo "usage: stage-automation.sh --ini-check BIN --stage-check BIN [--out DIR] [--allow-outside]" >&2; exit 2; }

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
out="$root/stage/automation"
allow_outside=0
ini_check=
stage_check=
while [ $# -gt 0 ]; do
    case $1 in
        --out) [ $# -ge 2 ] || usage; out=$2; shift 2 ;;
        --ini-check) [ $# -ge 2 ] || usage; ini_check=$2; shift 2 ;;
        --stage-check) [ $# -ge 2 ] || usage; stage_check=$2; shift 2 ;;
        --allow-outside) allow_outside=1; shift ;;
        *) usage ;;
    esac
done
[ -n "$ini_check" ] && [ -x "$ini_check" ] || { echo "stage-automation: --ini-check names no executable" >&2; exit 2; }
[ -n "$stage_check" ] && [ -x "$stage_check" ] || { echo "stage-automation: --stage-check names no executable" >&2; exit 2; }

# A stage under build/ is read by `make check-no-automation` as a default artefact, and the module's marker in it fails the
# next `make check`. The only place under build/ the module may be staged is its own root, build/automation/ (which that gate
# does not read); anywhere else under build/ is refused before anything is created. The path is resolved first (`..` and links).
real_root=$(cd "$root" && pwd -P)
real_out=$(realpath -m -- "$out")
case $real_out in
    "$real_root/build/automation"|"$real_root/build/automation/"*) ;;
    "$real_root/build"|"$real_root/build/"*)
        echo "stage-automation: refused: $out is under build/ outside build/automation/, where the default-release scan (make check-no-automation) would read the module's marker; use stage/automation (the default) or a directory under build/automation/" >&2
        exit 1 ;;
esac

# shellcheck source=vendor/loader/tools/lib-stage.sh
. "$root/vendor/loader/tools/lib-stage.sh"
# An existing developer stage of this producer is refreshed in place (HOST-007 item 4) when the loader's checker passes it under the
# developer mask; any other occupant is refused.
STAGE_REFRESH_CHECKER=("$stage_check" --accept developer)
stage_check_target stage-automation "$out" "$root" "$allow_outside" civ4-engine-fixes developer || exit 1

dll=build/automation/automation.dll
sidecar=modules/automation/automation.module.ini
config=modules/automation/automation.ini
missing=0
for src in "$dll" "$sidecar" "$config"; do
    stage_find_missing "$root" "$src" || missing=1
done
[ $missing -eq 0 ] || { echo "stage-automation: not staged: run make build-automation first" >&2; exit 1; }
python3 -I -B "$root/tools/check-no-automation.py" --require "$root/$dll" >&2 || {
    echo "stage-automation: not staged: the DLL does not hold the marker" >&2; exit 1; }

# producer_version is the repository's one version source, the ENGINE_FIXES_VERSION file (tools/stagelib.py read_version), never hand-typed
version=$(python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import stagelib; print(stagelib.read_version())' "$root/tools") || {
    echo "stage-automation: the version source (ENGINE_FIXES_VERSION) is unreadable or not SemVer" >&2; exit 1; }

cfg_text="# civ4ml.ini: the default configuration of the agent-automation module, enabled=true and no other key. Default-configuration
# input only: it is never installed as a file (CMM-005 item 11 in civ4ml-manager). Written by tools/stage-automation.sh
# from modules/automation/automation.ini; edit that, not this file.

$(cat "$root/$config")"
printf '%s\n' "$cfg_text" | "$ini_check" - > /dev/null || {
    echo "stage-automation: the default configuration is rejected by the loader's parser" >&2; exit 1; }

# shellcheck source=vendor/loader/tools/lib-stage-atomic.sh
. "$root/vendor/loader/tools/lib-stage-atomic.sh"
stage_atomic_begin "$out" || exit 1
final=$out
out=$STAGE_TMP
stage_copy "$root" "$dll" "$out" civ4ml/modules/automation.dll
stage_copy "$root" "$sidecar" "$out" civ4ml/modules/automation.module.ini
mkdir -p "$out/civ4ml"
printf '%s\n' "$cfg_text" > "$out/civ4ml/civ4ml.ini"
printf '[stage]\nformat=1\nkind=developer\nproducer=civ4-engine-fixes\nproducer_version=%s\n' "$version" > "$out/stage.ini"
stage_write_manifest "$out"
"$stage_check" --accept developer "$out" >&2 || { echo "stage-automation: the stage failed the loader's stage checker; nothing staged in $final" >&2; exit 1; }
stage_atomic_commit || exit 1
out=$final

echo "stage-automation: $(find "$out" -type f ! -name MANIFEST.sha256 | wc -l) file(s) staged in $out (a kind=developer stage$([ "${STAGE_REFRESH:-0}" = 1 ] && echo ", refreshed in place")); nothing is installed:"
sed 's/^/  /' "$out/MANIFEST.sha256"
