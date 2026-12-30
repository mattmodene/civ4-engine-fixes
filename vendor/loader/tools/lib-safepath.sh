#!/usr/bin/env bash
# tools/lib-safepath.sh
#
# Purpose: the one place that decides whether a directory may be written to by the
#          staging script, the log collector and the Wine smoke scripts. Sourced,
#          never run. It refuses a destination that is, or sits inside, a game
#          folder, a Steam library, a Proton compatdata prefix or a Wine prefix,
#          after resolving the path (relative parts, `..`, symlinks), and it
#          refuses anything outside the repository unless the caller says it is
#          meant (an explicit opt-in, never the default).
# Authors: Matt Modene (@mattmodene)
#
# Functions (all return 0 to allow, 1 to refuse, and print the reason to stderr):
#   safepath_resolve PATH            print PATH made absolute, with `..` and every
#                                    symlink in its existing part resolved
#   safepath_check TOOL PATH ROOT [ALLOW_OUTSIDE]
#                                    TOOL names the caller in the message; ROOT is
#                                    the repository root; ALLOW_OUTSIDE=1 permits a
#                                    destination outside ROOT (the deny rules still apply)
#
# What is refused, tested on the resolved path AND on the path as written (made
# absolute but with symlinks left alone), so a link pointing out of a safe-looking
# path and a safe-looking link into a bad one are both caught:
#   - any path component, compared case-insensitively, that is one of: steamapps,
#     compatdata, steam, steamlibrary, .steam, pfx, drive_c, dosdevices, or that
#     matches *.wine*, proton*  (Steam's library and prefix layout; a Wine prefix)
#   - an existing ancestor directory (the path itself included) that holds a file
#     named Civ4BeyondSword.exe (any case), steam_appid.txt, goggame-*.info, or a
#     .egstore directory: the marks of a Steam, GOG or Epic game folder
# A directory that cannot be listed is refused when it is the caller's own or
# writable: its marks cannot be told. Another user's pass-through directory (a
# 0711 home) is asked for the marks by name (not goggame-*.info, a pattern).
# The check only reads names; it never lists a directory's contents beyond those
# fixed names and never writes.

safepath_resolve() {
    # realpath -m: no component has to exist; symlinks in the existing part are followed.
    realpath -m -- "$1"
}

# True when any component of the absolute path $1 is on the deny list.
safepath__bad_component() {
    local path=$1 comp lower
    local -a parts
    IFS=/ read -r -a parts <<< "$path"
    for comp in "${parts[@]}"; do
        [ -n "$comp" ] || continue
        lower=$(printf '%s' "$comp" | tr '[:upper:]' '[:lower:]')
        case $lower in
            steamapps|compatdata|steam|steamlibrary|.steam|pfx|drive_c|dosdevices|*.wine*|proton*)
                printf '%s' "$comp"
                return 0 ;;
        esac
    done
    return 1
}

# Print the first marker found in $1 (an existing directory), if any.
# Returns 0 found, 1 none, 2 the directory cannot be told (see above).
safepath__marker_in() {
    local dir=$1 hit name
    # -ignore_readdir_race: an entry deleted while a busy folder (/tmp) is listed is no failure of the listing.
    if ! hit=$(find "$dir" -ignore_readdir_race -maxdepth 1 \( -iname 'civ4beyondsword.exe' -o -name 'steam_appid.txt' \
               -o -name 'goggame-*.info' -o -name '.egstore' \) -print -quit 2>/dev/null); then
        if [ -O "$dir" ] || [ -w "$dir" ]; then return 2; fi
        for name in Civ4BeyondSword.exe civ4beyondsword.exe steam_appid.txt .egstore; do
            if [ -e "$dir/$name" ]; then printf '%s' "$name"; return 0; fi
        done
        return 1
    fi
    [ -n "$hit" ] || return 1
    printf '%s' "${hit##*/}"
}

safepath_check() {
    local tool=$1 given=$2 root=$3 allow_outside=${4:-0}
    local resolved lexical bad marker d probe found

    resolved=$(safepath_resolve "$given") || { echo "$tool: refused: cannot resolve $given" >&2; return 1; }
    lexical=$(realpath -m -s -- "$given") || { echo "$tool: refused: cannot resolve $given" >&2; return 1; }

    for p in "$resolved" "$lexical"; do
        if bad=$(safepath__bad_component "$p"); then
            echo "$tool: refused: $given is, or is inside, a Steam library, Proton prefix or Wine prefix (path part '$bad')" >&2
            return 1
        fi
    done

    # Game-folder marks on the nearest existing directory and every ancestor above it.
    for probe in "$resolved" "$lexical"; do
        d=$probe
        while [ ! -d "$d" ] && [ "$d" != "/" ]; do d=$(dirname "$d"); done
        while :; do
            found=0
            marker=$(safepath__marker_in "$d") || found=$?
            if [ $found = 0 ]; then
                echo "$tool: refused: $given is inside a game folder ($marker found in $d)" >&2
                return 1
            elif [ $found != 1 ]; then
                echo "$tool: refused: cannot list $d, so cannot tell whether $given is inside a game folder" >&2
                return 1
            fi
            [ "$d" = "/" ] && break
            d=$(dirname "$d")
        done
    done

    if [ "$allow_outside" != "1" ]; then
        local rroot
        rroot=$(safepath_resolve "$root")
        case $resolved/ in
            "$rroot"/*) ;;
            *) echo "$tool: refused: $given is outside the repository; pass the explicit allow-outside option if that is meant" >&2
               return 1 ;;
        esac
    fi
    return 0
}
