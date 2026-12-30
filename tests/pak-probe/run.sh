#!/usr/bin/env bash
# Build the pak log format probe and run it under one Wine or Proton build (docs/pak-mapping-trace-tooling-design.md, section 2.2).
# Everything it writes is under build/pak-probe/: its own Wine prefix and home, the program, and per channel set a trace log.
# The environment is empty but for what is named here, so no Steam or Proton variable and no other prefix is reached.
# Advisory: part of no gate. Usage: tests/pak-probe/run.sh CC WINE-BIN-DIR      (WINE-BIN-DIR holds wine and wineserver)
set -euo pipefail

[ "$#" -eq 2 ] || { echo "usage: $0 CC WINE-BIN-DIR" >&2; exit 2; }
cc="$1"
bin="$(cd "$2" && pwd)"
repo="$(cd "${BASH_SOURCE[0]%/*}/../.." && pwd)"
[ -x "$bin/wine" ] && [ -x "$bin/wineserver" ] || { echo "$0: no wine and wineserver in $bin" >&2; exit 2; }

name="$("$bin/wine" --version | tr -c 'A-Za-z0-9._-' '-' | sed 's/-*$//')"
[ -f "$bin/../../version" ] && name="$(awk '{print $NF}' "$bin/../../version" | tr -cd 'A-Za-z0-9._-')"
out="$repo/build/pak-probe/$name"
mkdir -p "$out/home" "$out/logs"

"$cc" -std=c11 -Wall -Wextra -Werror -O1 -o "$out/pak-probe.exe" "$repo/tests/pak-probe/pak_probe.c"

run() {   # the throwaway prefix and nothing of the caller's environment
    local debug="$1"
    shift
    env -i HOME="$out/home" PATH=/usr/bin:/bin WINEPREFIX="$out/prefix" WINEDEBUG="$debug" \
        WINEDLLOVERRIDES="winemenubuilder.exe,mscoree,mshtml=d" timeout 600 "$bin/$1" "${@:2}"
}

run -all wine wineboot -i > "$out/logs/wineboot.log" 2>&1
run -all wineserver -w

# A name long enough that the FPK's path is longer than any archive path of the game (about 250 characters)
part="a folder with a long name to make the archive path long"
dir="$out/prefix/drive_c/probe"
long="$dir/$part/$part/$part/$part"
mkdir -p "$long"
printf '[CONFIG]\r\ndisablepakmemorymapping = 0\r\n' > "$dir/CivilizationIV.ini"
head -c 65536 /dev/zero > "$long/x.FPK"
win_long="C:\\probe\\$part\\$part\\$part\\$part\\x.FPK"
cp "$out/pak-probe.exe" "$dir/pak-probe.exe"

base="-all,+timestamp,+pid,+tid,+loaddll,+file,+virtual"
for set in "base:$base" "server:$base,+server"; do
    status=0
    run "${set#*:}" wine 'C:\probe\pak-probe.exe' 'C:\probe' "$win_long" \
        > "$out/logs/${set%%:*}.out" 2> "$out/logs/${set%%:*}.log" || status=$?
    run -all wineserver -w
    echo "$name ${set%%:*} ($(echo "${set#*:}")): exit $status, $(wc -l < "$out/logs/${set%%:*}.log") trace lines"
done
echo "build: $name ($("$bin/wine" --version))"
echo "output: $out/logs"
