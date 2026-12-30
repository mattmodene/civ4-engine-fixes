#!/usr/bin/env bash
# tools/check-size.sh
#
# Purpose: size budget gate (CML-003 item 6). Fails when a built DLL is larger
#          than its budget, or has no budget at all, so a new DLL cannot ship
#          without someone writing down how big it may be.
# Authors: Matt Modene (@mattmodene)
#
# Usage: tools/check-size.sh BUDGET_FILE DLL [DLL ...]
# Budget file: one `filename max_bytes` pair per line (file name without a
# directory), `#` starts a comment.
# Exit codes: 0 all within budget, 1 over budget or no budget, 2 usage error.

set -eu

[ $# -ge 2 ] || { echo "usage: check-size.sh BUDGET_FILE DLL [DLL ...]" >&2; exit 2; }
budget_file=$1; shift
[ -r "$budget_file" ] || { echo "check-size: cannot read $budget_file" >&2; exit 2; }

status=0
for dll in "$@"; do
    [ -f "$dll" ] || { echo "check-size: no such file: $dll" >&2; exit 2; }
    name=${dll##*/}
    size=$(wc -c < "$dll")
    limit=$(awk -v n="$name" '
        { sub(/#.*/, ""); }
        NF == 0 { next }
        NF != 2 || $2 !~ /^[0-9]+$/ { bad = 1; exit }
        $1 == n { print $2; found = 1; exit }
        END { if (bad) exit 2; exit found ? 0 : 1 }
    ' "$budget_file") && rc=0 || rc=$?
    if [ "$rc" -eq 2 ]; then
        echo "check-size: malformed line in $budget_file (expected: filename max_bytes)" >&2
        exit 2
    fi
    if [ "$rc" -ne 0 ]; then
        echo "FAIL $dll: no size budget for $name in $budget_file"
        status=1
    elif [ "$size" -gt "$limit" ]; then
        echo "FAIL $dll: $size bytes exceeds the budget of $limit"
        status=1
    else
        echo "OK   $dll: $size bytes, budget $limit"
    fi
done
exit "$status"
