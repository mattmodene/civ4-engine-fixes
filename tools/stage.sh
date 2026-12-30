#!/usr/bin/env bash
# tools/stage.sh
#
# Purpose: stage the built module DLLs, their metadata sidecars and their default configuration into a stage directory (HOST-007 item 7),
#          with the marker `stage.ini`, the PDB request list of each module that needs a symbol map (tools/pdb-requests/<name>.txt) and a manifest
#          of every staged file and its SHA-256: `make stage-play` (`--for-play`, the
#          for-play stage, CEF-004 part A item 3) and `make stage-test` (`--test`, the test stage, CEF-006 item 3). It copies only built
#          DLLs and the committed sidecar and default-configuration text of a module, builds the stage in a hidden sibling directory
#          and moves it into place only after every check passed, never touches a game folder and starts no program: it installs nothing.
#          The target is a new or empty directory, or a stage of the same producer and kind, which is refreshed in place and replaced
#          atomically (HOST-007 item 4, CEF-004 part A item 3); any other occupant is refused. The target check, the manifest line
#          checks, the copy, the manifest and the atomic move are the loader's staging library, vendored
#          (vendor/loader/tools/lib-stage.sh and lib-stage-atomic.sh); only the grammar of this manifest is here.
# Authors: Matt Modene (@mattmodene)
#
# Usage: tools/stage.sh (--for-play | --test) --ini-check BIN --stage-check BIN --describe-dir DIR [--out DIR] [--allow-outside] [--manifest FILE]
#   --for-play  the for-play stage (kind=for-play): DLLs from build/, never one that holds the test-build oracle (tools/check-no-oracle.py).
#               Default --out stage/play and --manifest tools/stage-manifest.txt.
#   --test      the test stage (kind=test, CEF-006): DLLs from build/test/ (`make build TEST_BUILD=1`), each of which must hold the oracle
#               marker (tools/check-no-oracle.py --require); sidecars from modules/<id>/test/. Default --out stage/test and --manifest
#               tools/stage-manifest-test.txt. Exactly one of --for-play and --test is given.
#   --ini-check the host command built from tools/ini-check.cpp (the loader's own HOST-004 parser as a command): the merged civ4ml.ini is
#              parsed by it before anything is created.
#   --stage-check  the host command built from the loader's tools/civml-stage-check.cpp (the loader's stage checker), run over the finished stage with the
#              kind's mask, and over an existing target, which is replaced only if it passes under the same mask
#   --describe-dir  the directory of <name>.describe files `make check-sidecars` wrote
#   --out      the staging directory. The path is resolved first (relative parts, `..`, symlinks); one that is, or sits inside, a game
#              folder, a Steam library, a Proton compatdata prefix or a Wine prefix is refused (vendor/loader/tools/lib-stage.sh, which
#              uses lib-safepath.sh), and so is a symbolic link.
#   --allow-outside
#              permit an --out outside the repository (the refusals above still apply). Without it, a
#              destination outside the repository is refused.
#   --manifest the file list
# Exit codes: 0 staged, 1 a required file is missing or the target is refused or a check failed, 2 usage error or a
# manifest line that is not allowed.

set -euo pipefail

usage() { echo "usage: stage.sh (--for-play | --test) --ini-check BIN --stage-check BIN --describe-dir DIR [--out DIR] [--allow-outside] [--manifest FILE]" >&2; exit 2; }

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
out=
manifest=
allow_outside=0
ini_check=
skind=
stage_check=
describe_dir=
while [ $# -gt 0 ]; do
    case $1 in
        --out) [ $# -ge 2 ] || usage; out=$2; shift 2 ;;
        --manifest) [ $# -ge 2 ] || usage; manifest=$2; shift 2 ;;
        --ini-check) [ $# -ge 2 ] || usage; ini_check=$2; shift 2 ;;
        --allow-outside) allow_outside=1; shift ;;
        --for-play) [ -z "$skind" ] || usage; skind=for-play; shift ;;
        --test) [ -z "$skind" ] || usage; skind=test; shift ;;
        --stage-check) [ $# -ge 2 ] || usage; stage_check=$2; shift 2 ;;
        --describe-dir) [ $# -ge 2 ] || usage; describe_dir=$2; shift 2 ;;
        *) usage ;;
    esac
done
[ -n "$skind" ] || usage
if [ "$skind" = test ]; then
    tool=stage-test; dll_dir=build/test
    [ -n "$out" ] || out="$root/stage/test"
    [ -n "$manifest" ] || manifest="$root/tools/stage-manifest-test.txt"
else
    tool=stage-play; dll_dir=build
    [ -n "$out" ] || out="$root/stage/play"
    [ -n "$manifest" ] || manifest="$root/tools/stage-manifest.txt"
fi
[ -r "$manifest" ] || { echo "$tool: cannot read $manifest" >&2; exit 2; }
[ -n "$stage_check" ] && [ -x "$stage_check" ] || { echo "$tool: needs --stage-check naming the built tools/stage-check" >&2; exit 2; }
[ -n "$describe_dir" ] && [ -d "$describe_dir" ] || { echo "$tool: needs --describe-dir naming the directory of descriptor files (make check-sidecars)" >&2; exit 2; }
[ -n "$ini_check" ] || { echo "$tool: needs --ini-check" >&2; exit 2; }

# ---- refuse an unsafe target --------------------------------------------------

# The loader's staging library (vendor/loader/tools/lib-stage.sh, which sources its lib-safepath.sh): resolves
# the path (relative parts, `..`, symlinks) and refuses a game folder, a Steam library, a compatdata or Wine
# prefix, a non-empty directory and, unless --allow-outside is given, anything outside the repository.
# shellcheck source=vendor/loader/tools/lib-stage.sh
. "$root/vendor/loader/tools/lib-stage.sh"
# An existing stage of this producer and kind is refreshed in place (HOST-007 item 4): the loader's library accepts it only if the stage
# checker passes it under this kind's mask, and the atomic helper below replaces it. Any other occupant is refused.
STAGE_REFRESH_CHECKER=("$stage_check" --accept "$skind")
stage_check_target "$tool" "$out" "$root" "$allow_outside" civ4-engine-fixes "$skind" || exit 1

# ---- read the manifest and check every required file before creating anything -

# Format, one per line:
#   `file SOURCE DEST`    SOURCE is a built module DLL directly under build/.
#   `config SOURCE DEST`  SOURCE is a module's committed default-configuration text: modules/<id>/<name>.ini or
#                         adapters/<mod>/<id>/<name>.ini. Every config line shares one DEST, and the sources are merged
#                         into that one file (the loader reads one civ4ml.ini, HOST-004 item 1), sections in byte order of
#                         their names. Each source holds exactly one section, named for its file (<name>.ini holds [<name>])
#                         and for a DLL the manifest stages as civ4ml/modules/<name>.dll; no two sources name one section
#                         (compared without regard to case, as the loader does). The merged text must be accepted by the
#                         loader's parser (--ini-check).
# Nothing else can be staged: no game file, no mod file, no raw signature. DEST is a relative path inside the staging directory.
srcs=(); dests=(); file_srcs=(); cfg_srcs=(); cfg_dest=; side_srcs=(); side_dests=()
while read -r kind src dest extra; do
    case ${kind:-} in ''|'#'*) continue ;; esac
    [ -n "${dest:-}" ] && [ -z "${extra:-}" ] || { echo "stage: bad manifest line: $kind $src" >&2; exit 2; }
    case $kind in file|config|sidecar) ;; *) echo "stage: bad kind '$kind' (only 'file', 'config' and 'sidecar')" >&2; exit 2 ;; esac
    if [ "$kind" = sidecar ]; then
        if [ "$skind" = test ]; then
            # a test sidecar sits in the module's own test/ directory (modules/<id>/test/NAME.module.ini): the test-only options it
            # declares are not the release sidecar's (CEF-006 item 3)
            case $src in
                modules/*/test/*.module.ini)
                    rest=${src#modules/}; rest=${rest#*/test/}
                    case $rest in */*) echo "$tool: manifest source not allowed (not directly under a module's test/ directory): $src" >&2; exit 2 ;; esac ;;
                *) echo "$tool: manifest source not allowed (a sidecar line of a test stage names only modules/ID/test/NAME.module.ini): $src" >&2; exit 2 ;;
            esac
        else
            case $src in
                modules/*/*.module.ini)
                    rest=${src#modules/}
                    case ${rest#*/} in */*) echo "$tool: manifest source not allowed (not directly under a module's directory): $src" >&2; exit 2 ;; esac ;;
                adapters/*/*/*.module.ini)
                    rest=${src#adapters/}; rest=${rest#*/}
                    case ${rest#*/} in */*) echo "$tool: manifest source not allowed (not directly under an adapter module's directory): $src" >&2; exit 2 ;; esac ;;
                *) echo "$tool: manifest source not allowed (a sidecar line names only a module's own NAME.module.ini under modules/ or adapters/): $src" >&2; exit 2 ;;
            esac
        fi
        sname=${src##*/}; sname=${sname%.module.ini}
        [ "$dest" = "civ4ml/modules/$sname.module.ini" ] || { echo "$tool: the sidecar $src must be staged as civ4ml/modules/$sname.module.ini, beside its DLL (not $dest)" >&2; exit 2; }
        stage_check_pair "$src" "$dest" || exit 2
        for seen in ${side_dests[@]+"${side_dests[@]}"}; do
            [ "$seen" != "$dest" ] || { echo "$tool: manifest names $dest twice (nothing is overwritten)" >&2; exit 2; }
        done
        side_srcs+=("$src"); side_dests+=("$dest"); srcs+=("$src")
        continue
    fi
    if [ "$kind" = file ]; then
        case $src in
            "$dll_dir"/*.dll)
                case ${src#"$dll_dir"/} in */*) echo "stage: manifest source not allowed (no subdirectory of $dll_dir/): $src" >&2; exit 2 ;; esac ;;
            *) echo "stage: manifest source not allowed (a file line of $tool names only $dll_dir/*.dll; a configuration is a config line): $src" >&2; exit 2 ;;
        esac
    else
        case $src in
            modules/*/*.ini)
                rest=${src#modules/}
                case ${rest#*/} in */*) echo "stage: manifest source not allowed (not directly under a module's directory): $src" >&2; exit 2 ;; esac ;;
            adapters/*/*/*.ini)
                rest=${src#adapters/}; rest=${rest#*/}
                case ${rest#*/} in */*) echo "stage: manifest source not allowed (not directly under an adapter module's directory): $src" >&2; exit 2 ;; esac ;;
            *) echo "stage: manifest source not allowed (a config line names only a module's own .ini under modules/ or adapters/): $src" >&2; exit 2 ;;
        esac
    fi
    stage_check_pair "$src" "$dest" || exit 2
    for seen in ${dests[@]+"${dests[@]}"}; do
        [ "$seen" != "$dest" ] || { echo "stage: manifest names $dest twice (nothing is overwritten)" >&2; exit 2; }
    done
    if [ "$kind" = config ]; then
        [ -z "$cfg_dest" ] || [ "$cfg_dest" = "$dest" ] || { echo "stage: every config line must name one destination ($cfg_dest and $dest)" >&2; exit 2; }
        for seen in ${cfg_srcs[@]+"${cfg_srcs[@]}"}; do
            [ "$seen" != "$src" ] || { echo "stage: manifest names config $src twice" >&2; exit 2; }
        done
        cfg_dest=$dest; cfg_srcs+=("$src")
    else
        dests+=("$dest"); file_srcs+=("$src")
    fi
    srcs+=("$src")
done < "$manifest"
[ ${#srcs[@]} -gt 0 ] || { echo "stage: the manifest lists no file" >&2; exit 2; }
if [ -n "$cfg_dest" ]; then
    for seen in ${dests[@]+"${dests[@]}"}; do
        [ "$seen" != "$cfg_dest" ] || { echo "stage: manifest names $cfg_dest twice (nothing is overwritten)" >&2; exit 2; }
    done
    [ -n "$ini_check" ] || { echo "stage: the manifest has config lines and needs --ini-check (the loader's parser as a command)" >&2; exit 2; }
    [ -x "$ini_check" ] || { echo "stage: --ini-check $ini_check is not an executable file" >&2; exit 2; }
fi

# The for-play stage holds only what a player runs (HOST-007 items 1 to 3, 5): modules and their sidecars in civ4ml/modules/, one
# default-configuration input at civ4ml/civ4ml.ini, and the two files written here. Every DLL has its sidecar and every sidecar its DLL
# (CEF-004 part A item 3), by name. These are checks of the manifest alone, made before anything is created.
{
    [ "$cfg_dest" = civ4ml/civ4ml.ini ] || { echo "$tool: the default configuration must be staged as civ4ml/civ4ml.ini (HOST-007 item 2), not '${cfg_dest}'" >&2; exit 2; }
    for d in ${dests[@]+"${dests[@]}"}; do
        case $d in
            civ4ml/modules/*.dll) case ${d#civ4ml/modules/} in */*) echo "$tool: a module DLL is staged directly in civ4ml/modules/, not $d" >&2; exit 2 ;; esac ;;
            *) echo "$tool: a $skind stage holds only civ4ml/modules/NAME.dll beside its sidecar and civ4ml/civ4ml.ini (HOST-007 items 3 and 5), not $d" >&2; exit 2 ;;
        esac
        [[ " ${side_dests[*]-} " == *" civ4ml/modules/$(basename "$d" .dll).module.ini "* ]] || {
            echo "$tool: the manifest stages $d and no sidecar line for civ4ml/modules/$(basename "$d" .dll).module.ini (CEF-004 part A item 3)" >&2; exit 2; }
    done
    for d in ${side_dests[@]+"${side_dests[@]}"}; do
        [[ " ${dests[*]-} " == *" civ4ml/modules/$(basename "$d" .module.ini).dll "* ]] || {
            echo "$tool: the manifest has a sidecar line for $d and no DLL civ4ml/modules/$(basename "$d" .module.ini).dll (CEF-004 part A item 3)" >&2; exit 2; }
    done
    [ ${#side_srcs[@]} -gt 0 ] || { echo "$tool: the manifest names no module" >&2; exit 2; }
}

missing=0
for src in "${srcs[@]}"; do
    stage_find_missing "$root" "$src" || missing=1
done
if [ $missing -ne 0 ]; then
    echo "stage: not staged: build the missing files first (make build)" >&2
    exit 1
fi

# ---- the PDB request lists --------------------------------------------------------------------------------------------
# A module whose sidecar needs a PDB map (`pdb-map`) ships the names it looks up beside that sidecar, as <name>.pdb-requests.txt, staged
# as tools/pdb-requests/<name>.txt: where civ4ml-manager reads it, and under tools/, so never installed (HOST-007 item 2). The list is
# required with the need and refused without it, and it passes the kit's lint before anything is created.
req_srcs=(); req_dests=()
for src in "${side_srcs[@]}"; do
    list=${src%.module.ini}.pdb-requests.txt
    name=${src##*/}; name=${name%.module.ini}
    needs=$(sed -n 's/^needs[[:space:]]*=//p' "$root/$src" | tr -d '[:space:]')
    case ,$needs, in
        *,pdb-map,*)
            [ -f "$root/$list" ] && [ ! -L "$root/$list" ] || { echo "$tool: MISSING required file: $list ($src needs pdb-map)" >&2; exit 1; }
            python3 -I -B "$root/vendor/loader/tools/check-pdb-requests.py" "$root/$list" >&2 || {
                echo "$tool: not staged: $list fails the request-list lint (vendor/loader/tools/check-pdb-requests.py)" >&2; exit 1; }
            stage_check_pair "$list" "tools/pdb-requests/$name.txt" || exit 2
            req_srcs+=("$list"); req_dests+=("tools/pdb-requests/$name.txt") ;;
        *)
            [ ! -e "$root/$list" ] || { echo "$tool: not staged: $list exists, but $src has no pdb-map need" >&2; exit 1; } ;;
    esac
done

# ---- merge the default configuration and check it before creating anything ----------------------------------------
# The merged text is held in a variable and handed to the loader's parser on standard input, so nothing is written, and
# nothing created, until every check has passed. Sections go in byte order of their names, whatever the manifest order.
merged=
if [ ${#cfg_srcs[@]} -gt 0 ]; then
    secnames=()
    keyed=()
    for src in "${cfg_srcs[@]}"; do
        f="$root/$src"
        stem=${src##*/}; stem=${stem%.ini}
        if [ "$(LC_ALL=C tr -d '\000' < "$f" | wc -c)" != "$(wc -c < "$f")" ]; then
            echo "stage: $src holds a NUL byte (the loader reads no such file)" >&2; exit 1
        fi
        hdrs=$(grep -E '^[[:space:]]*\[' "$f" || true)
        nhdr=$(printf '%s' "$hdrs" | grep -c . || true)
        if [ "$nhdr" -ne 1 ]; then
            echo "stage: $src must hold exactly one section header, found $nhdr" >&2; exit 1
        fi
        case $hdrs in
            "[$stem]") ;;
            *) echo "stage: $src: its section must be exactly [$stem] (named for its file and module), found: $hdrs" >&2; exit 1 ;;
        esac
        have_dll=0
        for d in ${dests[@]+"${dests[@]}"}; do [ "$d" = "civ4ml/modules/$stem.dll" ] && have_dll=1; done
        [ $have_dll -eq 1 ] || { echo "stage: $src: section [$stem] names no module the manifest stages (no file line for civ4ml/modules/$stem.dll)" >&2; exit 1; }
        low=$(printf '%s' "$stem" | tr '[:upper:]' '[:lower:]')
        for seen in ${secnames[@]+"${secnames[@]}"}; do
            [ "$seen" != "$low" ] || { echo "stage: duplicate section [$stem] (a second source names it: $src)" >&2; exit 1; }
        done
        secnames+=("$low")
        keyed+=("$stem $src")
    done
    merged="# civ4ml.ini: the default configuration of every module staged beside it, one section for each, in byte order of the
# section names. Written by tools/stage.sh from each module's own .ini; edit those, not this file. A player copies a
# section into their own civ4ml.ini to change it."
    while read -r stem src; do
        merged="$merged

$(cat "$root/$src")"
    done < <(printf '%s\n' "${keyed[@]}" | LC_ALL=C sort)
    names=$(printf '%s\n' "$merged" | "$ini_check" - 2>&1) || {
        echo "stage: the merged civ4ml.ini is rejected by the loader's parser: $names" >&2; exit 1
    }
    nmod=$(printf '%s\n' "$names" | grep -c '^module ' || true)
    [ "$nmod" -eq "${#cfg_srcs[@]}" ] || { echo "stage: the loader's parser found $nmod module section(s), expected ${#cfg_srcs[@]}" >&2; exit 1; }
fi

# ---- the DLLs' own marker scan ---------------------------------------------------------------------------------------
# The for-play stage never holds a DLL with the test-build oracle (modules/minimap/core/oracle.h), and the test stage holds only DLLs
# that do (CEF-006 item 3): the same scan `make check-no-oracle` and `make check-test-stage` run, over exactly the DLLs about to be
# staged, so the claim holds on every route to this script, not only through make. Neither stage holds the automation marker. Nothing is
# created when a scan fails.
dlls=()
for src in "${srcs[@]}"; do
    case $src in "$dll_dir"/*.dll) dlls+=("$root/$src") ;; esac
done
if [ ${#dlls[@]} -gt 0 ]; then
    if [ "$skind" = test ]; then
        python3 -I -B "$root/tools/check-no-oracle.py" --require "${dlls[@]}" >&2 || {
            echo "stage: not staged: a DLL does not hold the test-build oracle marker (tools/check-no-oracle.py --require); build with TEST_BUILD=1" >&2
            exit 1
        }
    else
        python3 -I -B "$root/tools/check-no-oracle.py" "${dlls[@]}" >&2 || {
            echo "stage: not staged: a DLL holds the test-build oracle (tools/check-no-oracle.py); build without TEST_BUILD" >&2
            exit 1
        }
    fi
    python3 -I -B "$root/tools/check-no-automation.py" "${dlls[@]}" >&2 || {
        echo "stage: not staged: a DLL holds the automation marker (tools/check-no-automation.py); the automation module is never staged" >&2
        exit 1
    }
fi

# ---- copy: every write below goes to $out ------------------------------------

# The marker's version is the repository's one version source (ENGINE_FIXES_VERSION, tools/stagelib.py read_version), read before anything
# is created, never hand-typed.
version=$(python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import stagelib; print(stagelib.read_version())' "$root/tools") || {
    echo "$tool: the version source (ENGINE_FIXES_VERSION) is unreadable or not SemVer" >&2; exit 1; }
# The stage is built in a hidden sibling directory, moved to $out only after every step and check passed (the loader's
# tools/lib-stage-atomic.sh, vendored), so a half-written directory never looks like a usable stage. From here `$out` is the temporary
# directory; every failure, interrupt included, removes it and leaves the target as it was (absent, the empty directory it was, or the
# stage it was about to replace).
# shellcheck source=vendor/loader/tools/lib-stage-atomic.sh
. "$root/vendor/loader/tools/lib-stage-atomic.sh"
stage_atomic_begin "$out" || exit 1
final=$out
out=$STAGE_TMP
for i in "${!dests[@]}"; do
    stage_copy "$root" "${file_srcs[$i]}" "$out" "${dests[$i]}"
done
for i in "${!side_dests[@]}"; do
    stage_copy "$root" "${side_srcs[$i]}" "$out" "${side_dests[$i]}"
done
for i in "${!req_dests[@]}"; do
    stage_copy "$root" "${req_srcs[$i]}" "$out" "${req_dests[$i]}"
done
if [ -n "$cfg_dest" ]; then
    mkdir -p "$out/$(dirname "$cfg_dest")"
    printf '%s\n' "$merged" > "$out/$cfg_dest"
    "$ini_check" "$out/$cfg_dest" > /dev/null
fi
# The marker (HOST-007 item 9): listed in MANIFEST.sha256 below, never installed.
printf '[stage]\nformat=1\nkind=%s\nproducer=civ4-engine-fixes\nproducer_version=%s\n' "$skind" "$version" > "$out/stage.ini"

stage_write_manifest "$out"

# The finished stage is judged by the loader's own stage checker under this kind's mask (path, link and manifest rules, marker, layout) and
# by the sidecar check (each staged sidecar equals its source, sits beside its DLL and agrees with the descriptor the loader's module host
# read back); only then does it take its place.
"$stage_check" --accept "$skind" "$out" >&2 || { echo "$tool: the stage failed the loader's stage checker; nothing staged in $final" >&2; exit 1; }
python3 -I -B "$root/vendor/loader/tools/check-sidecars.py" --manifest "$manifest" --describe-dir "$describe_dir" --root "$root" --stage "$out" >&2 || {
    echo "$tool: the stage failed the sidecar check; nothing staged in $final" >&2; exit 1; }
stage_atomic_commit || exit 1
out=$final

echo "$tool: $(find "$out" -type f ! -name MANIFEST.sha256 | wc -l) file(s) staged in $out (a $skind stage, kind=$skind$([ "${STAGE_REFRESH:-0}" = 1 ] && echo ", refreshed in place")); nothing is installed. Files and sha256 (MANIFEST.sha256 holds the same list):"
sed 's/^/  /' "$out/MANIFEST.sha256"
