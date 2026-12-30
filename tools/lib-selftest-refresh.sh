#!/usr/bin/env bash
# tools/lib-selftest-refresh.sh
#
# Purpose: the in-place refresh cases every stage target of this repository must pass (HOST-007 item 4, CEF-004 part A item 3): a target that
#          holds a stage of the same producer and kind is replaced atomically by the new stage, and every other occupant is refused and left
#          exactly as it was. Sourced by tools/selftest-stage-play.sh, tools/selftest-stage-test.sh and tools/selftest-stage-automation-refresh.sh,
#          each of which passes its own real staging command, so `make stage-play`, `make stage-test` and `make stage-automation` are each
#          covered with their real inputs. The caller defines `pass` and `bad` (one line each) and the variable `stage_check`.
# Authors: Matt Modene (@mattmodene)
#
# refresh_cases LABEL KIND STAGER WORK PAYLOAD
#   LABEL    a word for the messages (play, test, automation)
#   KIND     the stage kind the command writes (for-play, test, developer)
#   STAGER   the name of a shell function: `STAGER OUT` runs the real staging command into OUT, exit status as the command's
#   WORK     a scratch directory the caller owns (it is not emptied here)
#   PAYLOAD  a file of the stage (relative to its root) the cases change to make an older stage: any file the manifest lists

_refresh_digest() {  # a digest of every file name and content under $1
    (cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
}
_refresh_rehash() {  # the manifest of $1 as stage_write_manifest writes it
    (cd "$1" && find . -type f ! -name MANIFEST.sha256 -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) > "$1/MANIFEST.sha256"
}
_refresh_temps() {  # hidden temporary or moved-aside directories the atomic helper may have left in $1
    find "$1" -maxdepth 1 \( -name '.*.tmp.*' -o -name '.*.old.*' \) | grep -c . || true
}

refresh_cases() {
    local label=$1 kind=$2 stager=$3 work=$4 payload=$5
    local d="$work/refresh-$label" fresh="$work/refresh-$label-fresh"
    if ! "$stager" "$fresh" > "$work/refresh-$label-1.txt" 2>&1; then
        bad "$label: the stage to refresh with could not be made"; cat "$work/refresh-$label-1.txt"; return
    fi
    cp -R "$fresh" "$d"
    local want
    want=$(_refresh_digest "$fresh")

    # 1. an older stage of the same producer and kind is replaced: the old change is gone, the new stage is what a fresh one is
    printf '# an older stage\n' >> "$d/$payload"
    _refresh_rehash "$d"
    if ! "$stage_check" --accept "$kind" "$d" > /dev/null 2>&1; then
        bad "$label: the planted older stage is not a valid $kind stage (the case is wrong)"; return
    fi
    if "$stager" "$d" > "$work/refresh-$label-2.txt" 2>&1 && grep -q 'refreshed in place' "$work/refresh-$label-2.txt" \
       && [ "$(_refresh_digest "$d")" = "$want" ] && [ "$(_refresh_temps "$work")" = 0 ]; then
        pass "$label: an older stage of the same producer and kind is replaced in place by the new one (byte for byte what a fresh stage is), no temporary directory left"
    else
        bad "$label: the in-place refresh did not give the fresh stage"; cat "$work/refresh-$label-2.txt"
    fi

    # 2. an existing empty directory and an absent target still work (the first stage above was an absent target)
    mkdir "$work/refresh-$label-empty"
    if "$stager" "$work/refresh-$label-empty" > "$work/refresh-$label-3.txt" 2>&1 && [ "$(_refresh_digest "$work/refresh-$label-empty")" = "$want" ]; then
        pass "$label: an existing empty directory is staged into"
    else
        bad "$label: an empty directory was refused"; cat "$work/refresh-$label-3.txt"
    fi

    # 3. every other occupant is refused and left exactly as it was
    local refused=0
    refuse_occupant() {  # refuse_occupant DESCRIPTION DIR: DIR is the target, already built
        local what=$1 dir=$2 before rc=0
        before=$(_refresh_digest "$dir")
        "$stager" "$dir" > "$work/refresh-$label-occ.txt" 2>&1 || rc=$?
        if [ "$rc" -eq 1 ] && [ "$(_refresh_digest "$dir")" = "$before" ] && [ "$(_refresh_temps "$work")" = 0 ]; then
            pass "$label: $what is refused (exit 1) and left exactly as it was"
        else
            bad "$label: $what: exit $rc, unchanged=$([ "$(_refresh_digest "$dir")" = "$before" ] && echo yes || echo no)"; cat "$work/refresh-$label-occ.txt"
        fi
    }
    local other
    for other in for-play developer test; do
        [ "$other" != "$kind" ] || continue
        local o="$work/refresh-$label-kind-$other"
        cp -R "$fresh" "$o"
        sed -i "s/^kind=.*/kind=$other/" "$o/stage.ini"
        _refresh_rehash "$o"
        refuse_occupant "a kind=$other stage" "$o"
    done
    local o="$work/refresh-$label-producer"
    cp -R "$fresh" "$o"
    sed -i 's/^producer=.*/producer=civ4-mod-loader/' "$o/stage.ini"
    _refresh_rehash "$o"
    refuse_occupant "a stage of another producer" "$o"
    o="$work/refresh-$label-notstage"
    mkdir "$o"; printf 'mine' > "$o/keep.txt"
    refuse_occupant "a directory that is not a stage" "$o"
    o="$work/refresh-$label-broken"
    cp -R "$fresh" "$o"
    printf 'x' >> "$o/$payload"
    refuse_occupant "a stage of the same kind whose manifest does not match" "$o"
    o="$work/refresh-$label-link"
    ln -s "$d" "$o"
    local before_link rc=0
    before_link=$(_refresh_digest "$d")
    "$stager" "$o" > "$work/refresh-$label-occ.txt" 2>&1 || rc=$?
    if [ "$rc" -eq 1 ] && [ -L "$o" ] && [ "$(_refresh_digest "$d")" = "$before_link" ]; then
        pass "$label: a symbolic link to a stage is refused and the stage behind it is untouched"
    else
        bad "$label: a symbolic link target: exit $rc"; cat "$work/refresh-$label-occ.txt"
    fi
}
