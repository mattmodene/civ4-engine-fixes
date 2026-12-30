#!/usr/bin/env bash
# tools/lib-stage-atomic.sh
#
# Purpose: make a staging script fail clean. A staging script builds the stage in a hidden sibling directory of its
#          target and moves it into place only after every step and every check passed, so a half-written directory
#          never looks like a usable stage: on any failure (an error under `set -e`, a refusal, an interrupt) the
#          temporary directory is removed and the target is exactly as it was (absent, or the empty directory it was).
#          Sourced, never run. Used by the loader's tools/stage-play.sh and by the staging script of
#          civ4-engine-fixes, which vendors it hash-verified (vendor/loader) beside tools/lib-stage.sh, so a change to either
#          file is a change to its pin there. It is a separate file so that tools/lib-stage.sh, which was vendored first,
#          did not change. The only things this file deletes or moves are the temporary directory it made itself
#          (always named by STAGE_TMP), the empty target it replaces and, when the caller's stage_check_target
#          accepted a stage of the same producer and kind (STAGE_REFRESH=1, HOST-007 item 4), that old stage, which is
#          moved into the holder directory STAGE_OLD, replaced by the new one and deleted.
# Authors: Matt Modene (@mattmodene)
#
# Functions (return 0 to go on, non-zero to stop; each prints its reason to stderr):
#   stage_atomic_begin OUT
#                      OUT has already been accepted by stage_check_target (absent or empty, or a stage to refresh). Creates the
#                      parent of OUT if needed, creates the temporary directory `<parent>/.<name>.tmp.<pid>` (same filesystem, so
#                      the final move is a rename), sets STAGE_FINAL=OUT and STAGE_TMP to it, and installs the cleanup trap
#                      (EXIT, INT, TERM). For a refresh it checks the old stage once more with the caller's checker and records
#                      which stage it is (STAGE_OLD_FP, a digest of its marker and manifest). The caller then writes everything
#                      into "$STAGE_TMP".
#   stage_atomic_commit
#                      moves "$STAGE_TMP" to "$STAGE_FINAL" (replacing an empty directory there) and forgets the
#                      temporary directory. Call it last, after the finished stage passed its check. When
#                      STAGE_REFRESH=1 (set by stage_check_target for a stage of the same producer and kind) and
#                      STAGE_FINAL still holds a directory that is not a link, the refresh is:
#                        1. confirm that the target is still the stage that was checked: not a link, accepted again by the
#                           caller's checker (the array STAGE_REFRESH_CHECKER, as stage_is_of), the same marker and manifest
#                           (their digest, taken at stage_atomic_begin, is STAGE_OLD_FP) and the same producer and kind as the new
#                           stage's own stage.ini; anything else is refused with nothing moved, and the target is left as it is;
#                        2. make a holder directory beside the target with mktemp (`<parent>/.<name>.old.XXXXXX`, a name that
#                           cannot collide with a leftover) and move the target into it as `<holder>/stage`;
#                        3. confirm that what was moved is the checked stage (the same digest); if a swap slipped in between
#                           steps 1 and 2 it is put back and the refresh refused;
#                        4. move the new stage in, then delete the holder.
#                      Up to step 4 the old stage is untouched or intact, and a failure of the last move puts it back. Between the
#                      two renames STAGE_FINAL does not exist (a directory cannot be swapped in one portable step); an exit, INT
#                      or TERM in that moment is undone by the cleanup trap. The holder is deleted only after the new stage is in
#                      place; whenever the old stage cannot be put back (something else took the name of the target meanwhile),
#                      the holder and the old stage in it are LEFT, and the line printed says where. A kill the trap cannot see
#                      (SIGKILL, a power loss) leaves the old stage at `<parent>/.<name>.old.XXXXXX/stage` and no stage at the
#                      target: recover with `mv <parent>/.<name>.old.XXXXXX/stage <parent>/<name>` and remove the empty holder (a
#                      re-run of the staging command also works, because an absent target is simply staged). Without STAGE_REFRESH
#                      a non-empty target is still refused.
#   stage_atomic_cleanup
#                      the trap body: removes "$STAGE_TMP" if it is still set, and puts a stage moved aside back when the target
#                      name is free; the holder is removed only when it is empty, or when the new stage is already in place. An
#                      old stage that cannot be put back stays where it is, and its place is printed. Idempotent.

STAGE_FINAL=""
STAGE_TMP=""
STAGE_OLD=""
STAGE_OLD_FP=""
STAGE_COMMITTED=0

# A digest of a stage's marker and manifest (the manifest lists every other file with its SHA-256, so the pair identifies the stage), or
# nothing and status 1 when either is not a regular file or is a link.
_stage_atomic_fp() {
    local d=$1
    [ -f "$d/stage.ini" ] && [ ! -L "$d/stage.ini" ] && [ -f "$d/MANIFEST.sha256" ] && [ ! -L "$d/MANIFEST.sha256" ] || return 1
    cat -- "$d/stage.ini" "$d/MANIFEST.sha256" | sha256sum | cut -d' ' -f1
}

# The producer and kind lines of a stage's marker, in one line of text, or nothing and status 1.
_stage_atomic_ident() {
    [ -f "$1/stage.ini" ] && [ ! -L "$1/stage.ini" ] || return 1
    grep -E '^(producer|kind)=' -- "$1/stage.ini" | sort | tr '\n' ' '
}

# The target is still a stage the caller's checker accepts: a directory, not a link, and the checker passes it (no checker, no refresh).
_stage_atomic_still_ours() {
    local d=$1
    [ -d "$d" ] && [ ! -L "$d" ] || return 1
    [ ${#STAGE_REFRESH_CHECKER[@]} -gt 0 ] || return 1
    "${STAGE_REFRESH_CHECKER[@]}" "$d" > /dev/null 2>&1
}

stage_atomic_cleanup() {
    if [ -n "${STAGE_TMP:-}" ] && [ -d "$STAGE_TMP" ]; then
        rm -rf -- "$STAGE_TMP"
    fi
    STAGE_TMP=""
    if [ -n "${STAGE_OLD:-}" ] && [ -d "$STAGE_OLD" ]; then
        local old_stage="$STAGE_OLD/stage"
        if [ "${STAGE_COMMITTED:-0}" = 1 ]; then
            rm -rf -- "$STAGE_OLD"   # the new stage is in place: the holder holds only the stage that was replaced
        else
            if [ -d "$old_stage" ] && [ ! -e "$STAGE_FINAL" ]; then
                mv -- "$old_stage" "$STAGE_FINAL" || true
            fi
            if [ -e "$old_stage" ]; then
                echo "stage: the old stage was not put back (something is at $STAGE_FINAL); it is kept at $old_stage" >&2
            else
                rmdir -- "$STAGE_OLD" 2> /dev/null || true   # an empty holder
            fi
        fi
    fi
    STAGE_OLD=""
}

stage_atomic_begin() {
    local out=${1%/} parent name
    parent=$(dirname -- "$out")
    name=$(basename -- "$out")
    mkdir -p -- "$parent" || { echo "stage: cannot create $parent" >&2; return 1; }
    STAGE_FINAL=$out
    STAGE_TMP="$parent/.$name.tmp.$$"
    STAGE_OLD_FP=""
    STAGE_COMMITTED=0
    # Not mktemp: it makes the directory private (0700), and the stage must get the ordinary umask.
    mkdir -- "$STAGE_TMP" || { STAGE_TMP=""; echo "stage: cannot create a temporary directory beside $out" >&2; return 1; }
    trap stage_atomic_cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    if [ "${STAGE_REFRESH:-0}" = 1 ] && [ -d "$STAGE_FINAL" ] && [ -n "$(ls -A "$STAGE_FINAL")" ]; then
        # The stage the caller's check accepted: remember which one it is, so that the commit refuses to replace another.
        if ! _stage_atomic_still_ours "$STAGE_FINAL" || ! STAGE_OLD_FP=$(_stage_atomic_fp "$STAGE_FINAL"); then
            echo "stage: $STAGE_FINAL is no longer a stage of this producer and kind that passes its check; not replaced" >&2
            return 1
        fi
    fi
}

stage_atomic_commit() {
    if [ "${STAGE_REFRESH:-0}" = 1 ] && [ -d "$STAGE_FINAL" ] && [ ! -L "$STAGE_FINAL" ] && [ -n "$(ls -A "$STAGE_FINAL")" ]; then
        local old_stage want_id
        # 1. still the stage that was checked, and of the producer and kind of the new one
        want_id=$(_stage_atomic_ident "$STAGE_TMP") || want_id=""
        if [ -z "$STAGE_OLD_FP" ] || [ -z "$want_id" ] || ! _stage_atomic_still_ours "$STAGE_FINAL" \
           || [ "$(_stage_atomic_fp "$STAGE_FINAL" || true)" != "$STAGE_OLD_FP" ] || [ "$(_stage_atomic_ident "$STAGE_FINAL" || true)" != "$want_id" ]; then
            echo "stage: $STAGE_FINAL is no longer the stage that was checked (or not of the new stage's producer and kind); not replaced, nothing was moved" >&2
            return 1
        fi
        # 2. aside
        STAGE_OLD=$(mktemp -d "$(dirname -- "$STAGE_FINAL")/.$(basename -- "$STAGE_FINAL").old.XXXXXX") \
            || { STAGE_OLD=""; echo "stage: cannot create a holder directory for the old stage beside $STAGE_FINAL; it is untouched" >&2; return 1; }
        old_stage="$STAGE_OLD/stage"
        if ! mv -- "$STAGE_FINAL" "$old_stage"; then
            rmdir -- "$STAGE_OLD" 2> /dev/null || true
            STAGE_OLD=""
            echo "stage: could not move the old stage at $STAGE_FINAL aside; it is untouched" >&2
            return 1
        fi
        # 3. what was moved is the stage that was checked
        if [ "$(_stage_atomic_fp "$old_stage" || true)" != "$STAGE_OLD_FP" ]; then
            if [ ! -e "$STAGE_FINAL" ] && mv -- "$old_stage" "$STAGE_FINAL"; then
                rmdir -- "$STAGE_OLD" 2> /dev/null || true
                echo "stage: $STAGE_FINAL changed while it was being replaced; what was there is back and nothing was replaced" >&2
            else
                echo "stage: $STAGE_FINAL changed while it was being replaced and could not be put back; it is kept at $old_stage" >&2
            fi
            STAGE_OLD=""
            return 1
        fi
        # 4. the new stage in, then the holder out
        if ! mv -- "$STAGE_TMP" "$STAGE_FINAL"; then
            if [ ! -e "$STAGE_FINAL" ] && mv -- "$old_stage" "$STAGE_FINAL"; then
                rmdir -- "$STAGE_OLD" 2> /dev/null || true
                echo "stage: could not move the finished stage to $STAGE_FINAL; the old stage is restored" >&2
            else
                echo "stage: could not move the finished stage to $STAGE_FINAL and could not put the old stage back; it is kept at $old_stage" >&2
            fi
            STAGE_OLD=""
            return 1
        fi
        STAGE_TMP=""
        STAGE_COMMITTED=1
        rm -rf -- "$STAGE_OLD"
        STAGE_OLD=""
        return 0
    fi
    if [ -d "$STAGE_FINAL" ]; then
        rmdir -- "$STAGE_FINAL" || { echo "stage: $STAGE_FINAL is no longer empty; not replaced" >&2; return 1; }
    fi
    mv -- "$STAGE_TMP" "$STAGE_FINAL" || { echo "stage: could not move the finished stage to $STAGE_FINAL" >&2; return 1; }
    STAGE_TMP=""
}
