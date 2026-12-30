#!/usr/bin/env bash
# tools/toolchain.sh
#
# Purpose: make a toolchain lock effective (toolchain.lock, the Windows target;
#          host-toolchain.lock, the host tools). Fetches a pinned component into
#          an ignored directory, verifies its sha256 BEFORE extracting anything,
#          and reports where the verified tools are. A component's url is an
#          https://github.com/ release asset or a file on
#          https://toolchains.bootlin.com/; a Bootlin url is fetched without
#          following redirects, so no other host is reached for it.
# Authors: Matt Modene (@mattmodene)
#
# Usage: tools/toolchain.sh [--lock FILE] [--dir DIR] COMMAND [COMPONENT]
#   fetch    download (if absent), verify, extract (if absent); exit 0 when ready
#   verify   re-hash the cached archive against the lock; no network; exit 1 on mismatch
#   bindir   print the directory holding the compiler driver (no network, no check)
#   field K  print field K of the component's lock block
# COMPONENT defaults to llvm-mingw. --lock defaults to <repo>/toolchain.lock and
# --dir to <repo>/.toolchain; both exist so the gate can be checked against a
# deliberately corrupted lock without touching the committed one.
# Exit codes: 0 ok, 1 verification mismatch, 2 usage or lock error, 3 fetch failure.

set -eu
set -o pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
lock=$root/toolchain.lock
dir=$root/.toolchain

die() { printf 'toolchain: %s\n' "$2" >&2; exit "$1"; }

while [ $# -gt 0 ]; do
    case $1 in
        --lock) [ $# -ge 2 ] || die 2 "--lock needs a file"; lock=$2; shift 2 ;;
        --dir)  [ $# -ge 2 ] || die 2 "--dir needs a directory"; dir=$2; shift 2 ;;
        --)     shift; break ;;
        -*)     die 2 "unknown option $1" ;;
        *)      break ;;
    esac
done
[ $# -ge 1 ] || die 2 "usage: toolchain.sh [--lock FILE] [--dir DIR] fetch|verify|bindir|field [ARG]"
cmd=$1; shift

# field COMPONENT KEY: the value of KEY inside the [COMPONENT] block.
field() {
    awk -v comp="$1" -v key="$2" '
        /^[[:space:]]*(#|$)/ { next }
        /^\[/ { cur = $0; sub(/^\[/, "", cur); sub(/\][[:space:]]*$/, "", cur); next }
        cur == comp {
            i = index($0, "=")
            if (i > 0 && substr($0, 1, i - 1) == key) { print substr($0, i + 1); found = 1; exit }
        }
        END { exit found ? 0 : 1 }
    ' "$lock"
}

[ -r "$lock" ] || die 2 "cannot read lock file $lock"

if [ "$cmd" = field ]; then
    [ $# -ge 1 ] || die 2 "field needs a key"
    key=$1; comp=${2:-llvm-mingw}
    field "$comp" "$key" || die 2 "no field $key in [$comp]"
    exit 0
fi

comp=${1:-llvm-mingw}
need() { field "$comp" "$1" || die 2 "lock has no $1 for [$comp]"; }
url=$(need url); sha=$(need sha256); archive_root=$(need archive_root)
case $sha in
    *[!0-9a-f]*|"") die 2 "sha256 for [$comp] is not 64 lower-case hex digits" ;;
esac
[ ${#sha} -eq 64 ] || die 2 "sha256 for [$comp] is not 64 lower-case hex digits"
# A GitHub release asset is served by redirect; the Bootlin file is served where its url says.
redirects=()
case $url in
    https://github.com/*) redirects=(-L) ;;
    https://toolchains.bootlin.com/*) ;;
    *) die 2 "url for [$comp] must be an https://github.com/ release asset or an https://toolchains.bootlin.com/ file" ;;
esac
case $archive_root in
    */*|""|.|..) die 2 "archive_root for [$comp] must be a single directory name" ;;
esac

archive=$dir/dl/${url##*/}
install=$dir/$archive_root
stamp=$install/.sha256

hash_of() { sha256sum "$1" | awk '{print $1}'; }

check_archive() {
    local got
    got=$(hash_of "$1")
    if [ "$got" != "$sha" ]; then
        printf 'toolchain: SHA256 MISMATCH for [%s]\n  file     %s\n  expected %s\n  actual   %s\n' \
            "$comp" "${1##*/}" "$sha" "$got" >&2
        return 1
    fi
}

case $cmd in
    bindir)
        printf '%s\n' "$install/bin"
        ;;
    verify)
        [ -f "$archive" ] || die 1 "no cached archive at ${archive#"$dir"/}; run fetch"
        check_archive "$archive" || exit 1
        printf 'toolchain: [%s] archive matches %s (%s)\n' "$comp" "${lock##*/}" "$sha"
        ;;
    fetch)
        if [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$sha" ] && [ -d "$install/bin" ]; then
            printf 'toolchain: [%s] already installed and verified\n' "$comp"
            exit 0
        fi
        mkdir -p "$dir/dl"
        if [ ! -f "$archive" ]; then
            part=$(mktemp -p "$dir/dl" "download.XXXXXX")
            printf 'toolchain: downloading %s\n' "$url"
            if ! curl -q --proto '=https' --tlsv1.2 -f ${redirects[@]+"${redirects[@]}"} --retry 3 --silent --show-error -o "$part" "$url"; then
                rm -f "$part"
                die 3 "download failed: $url"
            fi
            if ! check_archive "$part"; then
                rm -f "$part"
                exit 1
            fi
            mv "$part" "$archive"
        else
            check_archive "$archive" || die 1 "cached archive does not match ${lock##*/}; nothing extracted"
        fi
        work=$(mktemp -d -p "$dir" "extract.XXXXXX")
        tar --no-same-owner -xJf "$archive" -C "$work"
        [ -d "$work/$archive_root/bin" ] || { rm -rf "$work"; die 2 "archive has no $archive_root/bin"; }
        rm -rf "$install"
        mv "$work/$archive_root" "$install"
        rm -rf "$work"
        printf '%s\n' "$sha" > "$stamp"
        printf 'toolchain: [%s] installed at %s\n' "$comp" "${install#"$root"/}"
        ;;
    *)
        die 2 "unknown command $cmd"
        ;;
esac
