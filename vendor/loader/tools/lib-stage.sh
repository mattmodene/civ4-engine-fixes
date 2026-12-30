#!/usr/bin/env bash
# tools/lib-stage.sh
#
# Purpose: the generic half of a staging script: the checks and steps every one of them shares, so that a
#          repository that stages its own manifest of built files (the loader's tools/stage-play.sh for the
#          for-play loader stage, civ4-engine-fixes' tools/stage.sh for its module DLLs) writes only what is
#          its own, which is its manifest grammar: which sources a manifest may name. Sourced, never run.
#          It copies built and committed files into a directory that is new or empty and writes a SHA-256
#          manifest of exactly what it copied; it never touches a game folder, starts no program and
#          installs nothing. The destination rule is tools/lib-safepath.sh (sourced here, from beside this
#          file): the resolved path of a game folder, a Steam library, a Proton compatdata prefix or a Wine
#          prefix is refused, and so is anything outside the repository unless the caller opted in.
# Authors: Matt Modene (@mattmodene)
#
# Functions (return 0 to go on, non-zero to stop; each prints its reason to stderr):
#   stage_check_target TOOL OUT ROOT [ALLOW_OUTSIDE [PRODUCER KIND]]
#                      OUT is acceptable: not a symbolic link (HOST-007 item 6: no `latest` link stands in for the
#                      fixed path), not a game, Steam, Proton or Wine location, inside ROOT unless ALLOW_OUTSIDE=1,
#                      not an existing non-directory, and not a directory that holds anything, so nothing is ever
#                      overwritten or deleted. The one exception (HOST-007 item 4, refresh in place): when PRODUCER
#                      and KIND are given, a directory that holds a stage of that producer and that kind, read from
#                      its stage.ini (see stage_is_of), is acceptable too, and the function sets STAGE_REFRESH=1 so
#                      that stage_atomic_commit (tools/lib-stage-atomic.sh) replaces it; any other occupant is
#                      refused. STAGE_REFRESH is 0 on every other return. Returns 1.
#   stage_is_of        DIR PRODUCER KIND
#                      DIR holds a complete, well-formed stage of that producer and kind, the only thing a refresh may
#                      replace: (1) a regular `stage.ini` (not a link) of at most 1024 bytes with one `[stage]` header and
#                      exactly one `format=1`, one `kind=` and one `producer=` line, each LF-terminated and equal to the
#                      wanted words (stricter than the marker reader on purpose: the staging helper writes the strict
#                      form, and a marker in any other form is not replaced); (2) a regular `MANIFEST.sha256` (not a
#                      link); and (3) the caller's checker, the words of the array STAGE_REFRESH_CHECKER run with DIR
#                      appended, exits 0 (the shared stage checker over the whole tree: manifest, hashes, marker, layout).
#                      With no checker set nothing is replaced (fail closed). Returns 1 on any miss.
#   stage_check_pair   SRC DEST
#                      a manifest line's two paths are acceptable: no `..` component in either, DEST
#                      relative and not empty, SRC not absolute. Returns 2 (a manifest line that is not
#                      allowed, the staging scripts' exit code for it).
#   stage_find_missing ROOT SRC
#                      SRC, relative to ROOT, is a regular file and not a symlink; otherwise prints
#                      `stage: MISSING required file: SRC` and returns 1.
#   stage_copy         ROOT SRC OUT DEST
#                      copy ROOT/SRC to OUT/DEST, creating the directories of DEST under OUT. Only ever
#                      called after stage_check_target accepted OUT, so every write goes to OUT.
#   stage_write_manifest OUT [NAME...]
#                      write OUT/MANIFEST.sha256: the sha256sum of every file under OUT, in byte order,
#                      except MANIFEST.sha256 itself and any file named NAME (a note the caller writes
#                      beside the staged files).

_stage_lib_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=tools/lib-safepath.sh
. "$_stage_lib_dir/lib-safepath.sh"

STAGE_REFRESH=0
STAGE_REFRESH_CHECKER=()

stage_is_of() {
    local dir=${1%/} producer=$2 kind=$3 marker
    marker=$dir/stage.ini
    [ -f "$marker" ] && [ ! -L "$marker" ] || return 1
    [ "$(wc -c < "$marker")" -le 1024 ] || return 1
    [ "$(grep -c '^\[stage\]$' "$marker" || true)" = 1 ] || return 1
    [ "$(grep -c '^format=' "$marker" || true)" = 1 ] && grep -Fxq "format=1" "$marker" || return 1
    [ "$(grep -c '^kind=' "$marker" || true)" = 1 ] && grep -Fxq "kind=$kind" "$marker" || return 1
    [ "$(grep -c '^producer=' "$marker" || true)" = 1 ] && grep -Fxq "producer=$producer" "$marker" || return 1
    [ -f "$dir/MANIFEST.sha256" ] && [ ! -L "$dir/MANIFEST.sha256" ] || return 1
    [ ${#STAGE_REFRESH_CHECKER[@]} -gt 0 ] || return 1
    "${STAGE_REFRESH_CHECKER[@]}" "$dir" > /dev/null 2>&1 || return 1
    return 0
}

stage_check_target() {
    local tool=$1 out=$2 root=$3 allow_outside=${4:-0} producer=${5:-} kind=${6:-}
    STAGE_REFRESH=0
    if [ -L "${out%/}" ]; then
        echo "$tool: refused: $out is a symbolic link (a stage root is never a link)" >&2; return 1
    fi
    safepath_check "$tool" "$out" "$root" "$allow_outside" || return 1
    if [ -e "$out" ] && [ ! -d "$out" ]; then
        echo "$tool: refused: $out exists and is not a directory" >&2; return 1
    fi
    if [ -d "$out" ] && [ -n "$(ls -A "$out")" ]; then
        if [ -n "$producer" ] && [ -n "$kind" ]; then
            if stage_is_of "$out" "$producer" "$kind"; then
                STAGE_REFRESH=1
                return 0
            fi
            echo "$tool: refused: $out is not empty and is not a $kind stage of $producer (only such a stage is refreshed in place; anything else is left alone)" >&2
            return 1
        fi
        echo "$tool: refused: $out is not empty (choose a new directory; this script deletes nothing and overwrites nothing)" >&2
        return 1
    fi
    return 0
}

stage_check_pair() {
    local src=$1 dest=$2
    case "/$src/$dest/" in
        */../*|//*) echo "stage: manifest path not allowed: $src to $dest" >&2; return 2 ;;
    esac
    case $src in /*) echo "stage: manifest source must be relative: $src" >&2; return 2 ;; esac
    case $dest in /*|'') echo "stage: manifest dest must be relative: $dest" >&2; return 2 ;; esac
    return 0
}

stage_find_missing() {
    local root=$1 src=$2
    if [ ! -f "$root/$src" ] || [ -L "$root/$src" ]; then
        echo "stage: MISSING required file: $src" >&2
        return 1
    fi
    return 0
}

stage_copy() {
    local root=$1 src=$2 out=$3 dest=$4
    mkdir -p "$out/$(dirname "$dest")"
    cp -- "$root/$src" "$out/$dest"
}

stage_write_manifest() {
    local out=$1 skip=() n
    shift
    for n in "$@"; do skip+=(! -name "$n"); done
    (cd "$out" && find . -type f ! -name MANIFEST.sha256 ${skip[@]+"${skip[@]}"} -print0 \
        | LC_ALL=C sort -z | xargs -0 sha256sum) > "$out/MANIFEST.sha256"
}
