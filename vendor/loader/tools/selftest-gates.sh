#!/usr/bin/env bash
# tools/selftest-gates.sh
#
# Purpose: prove the gates fail when they should. A gate that only ever passes proves nothing, so this
#          runs each gate (tools/check-imports.py, check-size.sh, check-no-ctors.py, check-no-stl.py and,
#          when asked, the export-table check) and the toolchain pin check against input each must reject,
#          and requires the specific failure exit code (1, or 2 where a gate refuses an input it cannot
#          judge), not just non-zero, so a crash or a usage error cannot pass for a rejection. Every control
#          the rejections lean on is accepted first or alongside. It names no file of the repository it
#          sits in: every input, the fixtures included, is an argument, so a repository that carries the
#          loader's tools elsewhere (civ4-engine-fixes: vendor/loader/tools/) runs this script as it is,
#          with its own DLLs, budget and import list.
# Authors: Matt Modene (@mattmodene)
#
# Usage: tools/selftest-gates.sh [--tc-bin DIR] [--exports]
#                                --ctors-bad OBJ --ctors-good OBJ --ctors-cpu OBJ --ctors-unreadable ARCHIVE
#                                --stl-bad SRC --stl-good SRC
#                                ALLOWLIST BUDGET GOOD_DLL BAD_UCRT_DLL BAD_KERNEL32_DLL BUILT_DLL [BUILT_DLL ...]
#        --tc-bin DIR is the pinned toolchain's bin directory (llvm-readobj and llvm-ar, for check-no-ctors);
#        without it the gate locates the toolchain itself, from the script beside it (the loader's layout).
#        The four --ctors-* options are REQUIRED. --ctors-bad, --ctors-good and --ctors-cpu are objects of
#        tests/gates/static_ctor.cpp (STATIC_CTOR_BAD, no macro, STATIC_CTOR_CPU): check-no-ctors.py must
#        reject the first and third (exit 1), accept the second, and refuse a linked DLL (exit 2).
#        --ctors-unreadable is an archive with a member llvm-readobj cannot read (LTO bitcode): the gate must
#        refuse it (exit 2), never pass it.
#        --stl-bad and --stl-good (REQUIRED) are the sources tests/gates/no_stl_bad.cpp (a <vector> include and a
#        std::vector use: check-no-stl.py must reject it, exit 1) and no_stl_good.cpp (allow-listed headers, banned
#        words only in a comment and a string: accepted).
#        --exports (optional) adds the export-table cases (tests/sdk/check_exports.py, beside this script's
#        tools/ directory): the GOOD_DLL fixture, which is not a module, must be rejected, and every BUILT_DLL
#        must be accepted: it exports exactly the module entry points.
#        GOOD_DLL, BAD_UCRT_DLL and BAD_KERNEL32_DLL are the fixture DLLs of tests/gates/placeholder.cpp (no
#        macro, PLACEHOLDER_BAD_UCRT, PLACEHOLDER_BAD_KERNEL32).
#        BUILT_DLL (the whole DLL set of the build) is REQUIRED: with none, the per-DLL cases would run zero times
#        and pass vacuously, so that is a failure (exit 1). Every BUILT_DLL is held to the real budget file: it
#        must pass, a budget one byte under its size must fail, and a budget file without its name must fail.
#        Conversely every line of the budget file must name a BUILT_DLL: a line for a DLL that no longer
#        exists is stale and fails (exit 1).
# Exit codes: 0 every negative case was rejected and every control accepted, 1 a gate accepted bad input or
#        rejected a control (or the checks above), 2 usage error.

set -u
tc_bin=; ctors_bad=; ctors_good=; ctors_cpu=; ctors_unreadable=; stl_bad=; stl_good=; exports_cases=0
while [ $# -gt 0 ]; do
    case $1 in
        --exports) exports_cases=1; shift ;;
        --tc-bin|--ctors-bad|--ctors-good|--ctors-cpu|--ctors-unreadable|--stl-bad|--stl-good)
            [ $# -ge 2 ] || { echo "selftest-gates: $1 needs a value" >&2; exit 2; }
            case $1 in
                --tc-bin) tc_bin=$2 ;;
                --ctors-bad) ctors_bad=$2 ;;
                --ctors-good) ctors_good=$2 ;;
                --ctors-cpu) ctors_cpu=$2 ;;
                --ctors-unreadable) ctors_unreadable=$2 ;;
                --stl-bad) stl_bad=$2 ;;
                --stl-good) stl_good=$2 ;;
            esac
            shift 2 ;;
        *) break ;;
    esac
done
if [ -z "$ctors_bad" ] || [ -z "$ctors_good" ] || [ -z "$ctors_cpu" ] || [ -z "$ctors_unreadable" ]; then
    echo "selftest-gates: --ctors-bad, --ctors-good, --ctors-cpu and --ctors-unreadable are all required" >&2; exit 2
fi
if [ -z "$stl_bad" ] || [ -z "$stl_good" ]; then
    echo "selftest-gates: --stl-bad and --stl-good are both required" >&2; exit 2
fi
[ $# -ge 5 ] || { echo "usage: selftest-gates.sh [--tc-bin DIR] [--exports] --ctors-bad OBJ --ctors-good OBJ --ctors-cpu OBJ --ctors-unreadable ARCHIVE --stl-bad SRC --stl-good SRC ALLOWLIST BUDGET GOOD_DLL BAD_UCRT_DLL BAD_KERNEL32_DLL BUILT_DLL [BUILT_DLL ...]" >&2; exit 2; }
allow=$1; budget=$2; good=$3; bad_ucrt=$4; bad_k32=$5
shift 5
built=("$@")
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d -p "$(dirname "$good")" "selftest.XXXXXX")
trap 'rm -rf "$work"' EXIT

failures=0
cases=0
# No built DLL named: the per-DLL cases below would not run at all.
if [ "${#built[@]}" -eq 0 ]; then
    echo "FAIL no BUILT_DLL given: the per-DLL budget cases would run zero times and pass vacuously"
    failures=$((failures + 1))
fi
# expect_reject DESCRIPTION EXPECTED_TEXT COMMAND...: the command must exit 1 and print EXPECTED_TEXT.
expect_reject() {
    local what=$1 text=$2 out rc
    shift 2
    cases=$((cases + 1))
    out=$("$@" 2>&1) && rc=0 || rc=$?
    if [ "$rc" -eq 1 ] && printf '%s' "$out" | grep -qF -- "$text"; then
        echo "PASS rejected: $what"
    else
        echo "FAIL not rejected as expected: $what (exit $rc, wanted 1 with '$text')"
        printf '%s\n' "$out" | sed 's/^/     /'
        failures=$((failures + 1))
    fi
}
# expect_refuse DESCRIPTION EXPECTED_TEXT COMMAND...: the command must exit 2 (it could not judge the input)
# and print EXPECTED_TEXT; exit 0 would let an unread input pass for a clean one.
expect_refuse() {
    local what=$1 text=$2 out rc
    shift 2
    cases=$((cases + 1))
    out=$("$@" 2>&1) && rc=0 || rc=$?
    if [ "$rc" -eq 2 ] && printf '%s' "$out" | grep -qF -- "$text"; then
        echo "PASS refused: $what (exit 2)"
    else
        echo "FAIL not refused as expected: $what (exit $rc, wanted 2 with '$text')"
        printf '%s\n' "$out" | sed 's/^/     /'
        failures=$((failures + 1))
    fi
}
# expect_accept DESCRIPTION COMMAND...: the command must exit 0.
expect_accept() {
    local what=$1 out rc
    shift
    cases=$((cases + 1))
    out=$("$@" 2>&1) && rc=0 || rc=$?
    if [ "$rc" -eq 0 ]; then
        echo "PASS accepted: $what"
    else
        echo "FAIL rejected the control: $what (exit $rc)"
        printf '%s\n' "$out" | sed 's/^/     /'
        failures=$((failures + 1))
    fi
}

imports() { python3 -I -B "$here/check-imports.py" --allow "$allow" "$1"; }
size() { bash "$here/check-size.sh" "$@"; }

# The control first: the real gates accept the good fixture, or the rejections below prove nothing.
printf '%s %d\n' "${good##*/}" "$(wc -c < "$good")" > "$work/exact.txt"
expect_accept "the control DLL passes the import gate" imports "$good"
expect_accept "the control DLL passes the size gate at its exact size" size "$work/exact.txt" "$good"

expect_reject "a UCRT import" "api-ms-win-crt-" imports "$bad_ucrt"
expect_reject "a kernel32 import not on the allow-list" "kernel32.dll!GetCurrentProcessorNumber" imports "$bad_k32"

# The export table of a module DLL is exactly the loader's module entry points (CEF-001 item 2): the fixture
# DLL is not a module, so it must be rejected; each real module DLL is the control, below.
if [ "$exports_cases" -eq 1 ]; then
    exports() { python3 -I -B "$here/../tests/sdk/check_exports.py" "$1"; }
    expect_reject "a DLL whose export table is not the module entry points" "expected exactly" exports "$good"
fi

# A global with a dynamic constructor (rule 14). The linked DLL no longer shows it (the linker folds the table
# into .rdata), so check-no-ctors reads the objects: it must reject the planted one, accept the constant-
# initialised control, reject a __builtin_cpu_supports call (rule 19), and refuse a linked DLL (exit 2) and an
# archive it cannot read whole (exit 2), since either would otherwise look clean.
if [ -n "$tc_bin" ]; then
    noctors() { python3 -I -B "$here/check-no-ctors.py" --tc-bin "$tc_bin" "$@"; }
else
    noctors() { python3 -I -B "$here/check-no-ctors.py" "$@"; }
fi
expect_reject "a global object with a dynamic constructor" "section .ctors" noctors "$ctors_bad"
expect_accept "the constant-initialised control object" noctors "$ctors_good"
expect_reject "a __builtin_cpu_supports call (data a never-run constructor fills)" "rule 19" noctors "$ctors_cpu"
expect_refuse "a linked DLL given to check-no-ctors" "a linked image" noctors "$good"
# The expected text is the refusal's own wording, which no fixture path contains.
expect_refuse "an archive with a member check-no-ctors cannot read (LTO bitcode)" "member(s) but" noctors "$ctors_unreadable"
# A toolchain directory with no tools in it: the gate cannot judge, so it must refuse and never pass.
mkdir -p "$work/no-tools"
expect_refuse "a --tc-bin directory that holds no llvm-readobj" "is not an executable" \
    python3 -I -B "$here/check-no-ctors.py" --tc-bin "$work/no-tools" "$ctors_good"

# A standard container include and use (rules 5 and 6): check-no-stl reads the source and must reject the
# planted one with both findings, and accept the control.
nostl() { python3 -I -B "$here/check-no-stl.py" "$@"; }
expect_reject "a #include <vector> in a shipped source" "#include <vector> is not on the allow-list" nostl "$stl_bad"
expect_reject "a std::vector use in a shipped source" "std::vector is not allowed" nostl "$stl_bad"
expect_accept "the allow-listed control source" nostl "$stl_good"

# A budget one byte under the good fixture, and a budget with no entry for it.
printf '%s %d\n' "${good##*/}" "$(( $(wc -c < "$good") - 1 ))" > "$work/tight.txt"
printf '%s 1000000\n' "unrelated.dll" > "$work/missing.txt"
expect_reject "a DLL one byte over its budget" "exceeds the budget" size "$work/tight.txt" "$good"
expect_reject "a DLL with no budget entry" "no size budget" size "$work/missing.txt" "$good"

# The toolchain pin: a cached archive whose sha256 differs from the lock must be refused and nothing
# extracted (exit 1), whichever of `verify` or `fetch` meets it.
tcdir=$work/tc
mkdir -p "$tcdir/dl"
printf 'not the pinned archive' > "$tcdir/dl/pinned.tar.xz"
cat > "$work/bad.lock" <<LOCK
[llvm-mingw]
url=https://github.com/example/example/releases/download/1/pinned.tar.xz
sha256=0000000000000000000000000000000000000000000000000000000000000000
archive_root=pinned-root
LOCK
tc() { bash "$here/toolchain.sh" --lock "$work/bad.lock" --dir "$tcdir" "$@"; }
# The url rule: an https GitHub release asset or a file on toolchains.bootlin.com, and nothing else. A refused url ends
# before anything is downloaded. The accepted Bootlin url meets the wrong-hash cached archive, so it too reaches no network.
url_case() {  # url_case NAME URL: a lock whose url is URL, over a cached archive named pinned.tar.xz that does not match
    printf '[llvm-mingw]\nurl=%s\nsha256=%064d\narchive_root=pinned-root\n' "$2" 0 > "$work/$1.lock"
}
tcu() { bash "$here/toolchain.sh" --lock "$work/$1.lock" --dir "$tcdir" fetch; }
url_case other-host https://toolchains.example.org/pinned.tar.xz
url_case longer-host https://toolchains.bootlin.com.example.org/pinned.tar.xz
url_case userinfo https://toolchains.bootlin.com@example.org/pinned.tar.xz
url_case plain-http http://toolchains.bootlin.com/pinned.tar.xz
url_case bootlin https://toolchains.bootlin.com/pinned.tar.xz
for name in other-host longer-host userinfo plain-http; do
    cases=$((cases + 1))
    out=$(tcu "$name" 2>&1) && rc=0 || rc=$?
    if [ "$rc" -eq 2 ] && printf '%s' "$out" | grep -qF -- "must be an https://github.com/ release asset"; then
        echo "PASS rejected: a toolchain url that is not allowed ($name)"
    else
        echo "FAIL a toolchain url that is not allowed was not refused: $name (exit $rc)"
        printf '%s\n' "$out" | sed 's/^/     /'
        failures=$((failures + 1))
    fi
done
expect_reject "an allowed toolchains.bootlin.com url over a cached archive with another hash" "SHA256 MISMATCH" tcu bootlin
# The download arguments, read by a stand-in curl that records them and fetches nothing: a Bootlin url is fetched without
# following redirects (no -L, --location or a short-option cluster with L), a GitHub release asset with them.
mkdir -p "$work/fakebin"
printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$@" > "%s"\nexit 22\n' "$work/curl-args.txt" > "$work/fakebin/curl"
chmod +x "$work/fakebin/curl"
curl_case() {  # curl_case NAME URL WANT: WANT is follows or stays
    local follows=stays
    url_case "$1" "$2"
    : > "$work/curl-args.txt"
    PATH="$work/fakebin:$PATH" tcu "$1" > "$work/curl-out.txt" 2>&1 || true
    ! grep -Eq '^(--location(-trusted)?|-[A-Za-z]*L[A-Za-z]*)$' "$work/curl-args.txt" || follows=follows
    cases=$((cases + 1))
    if grep -qxF -- "$2" "$work/curl-args.txt" && [ "$follows" = "$3" ]; then
        echo "PASS the download of $1 $3 on redirects"
    else
        echo "FAIL the download of $1: wanted '$3' on redirects, curl was given:"
        sed 's/^/     /' "$work/curl-args.txt" "$work/curl-out.txt"
        failures=$((failures + 1))
    fi
}
curl_case bootlin-download https://toolchains.bootlin.com/absent.tar.xz stays
curl_case github-download https://github.com/example/example/releases/download/1/absent.tar.xz follows
expect_reject "a cached toolchain archive that does not match the lock (verify)" "SHA256 MISMATCH" tc verify
expect_reject "a cached toolchain archive that does not match the lock (fetch)" "SHA256 MISMATCH" tc fetch
cases=$((cases + 1))
if [ -e "$tcdir/pinned-root" ] || [ -n "$(find "$tcdir" -mindepth 1 -maxdepth 1 ! -name dl)" ]; then
    echo "FAIL a mismatched archive was extracted"
    failures=$((failures + 1))
else
    echo "PASS nothing was extracted from the mismatched archive"
fi

# Every DLL of the build has its own line in the real budget, and each line is tight: the real budget accepts
# the DLL, a budget one byte under its measured size rejects it, and the real budget minus its own line
# rejects it as having none (so a new DLL cannot ship unbudgeted, and no line can be silently loose by 0).
for dll in ${built[@]+"${built[@]}"}; do
    name=${dll##*/}
    expect_accept "$name within the real budget" size "$budget" "$dll"
    if [ "$exports_cases" -eq 1 ]; then
        expect_accept "$name exports exactly the module entry points" exports "$dll"
    fi
    printf '%s %d\n' "$name" "$(( $(wc -c < "$dll") - 1 ))" > "$work/under.txt"
    expect_reject "$name with a budget one byte under its measured size" "exceeds the budget" size "$work/under.txt" "$dll"
    grep -v "^$name " "$budget" > "$work/without.txt"
    expect_reject "$name with no line in the budget file" "no size budget" size "$work/without.txt" "$dll"
done

# No stale line: every budget line names a DLL of the build (a line for a DLL that no longer exists would
# otherwise be ignored for ever). Skipped when no DLL was given: that is already a failure above.
if [ "${#built[@]}" -gt 0 ]; then
    names=" "
    for dll in "${built[@]}"; do names="$names${dll##*/} "; done
    stale=0
    while read -r bname _; do
        case $names in
            *" $bname "*) ;;
            *) echo "FAIL stale budget line: $bname is in $budget but is not a DLL of this build"
               failures=$((failures + 1)); stale=$((stale + 1)) ;;
        esac
    done < <(sed -e 's/#.*//' "$budget" | awk 'NF { print $1, $2 }')
    echo "checked every line of $(basename "$budget") names a built DLL ($stale stale; ${#built[@]} DLL(s) in the build)"
fi

[ "$failures" -eq 0 ] || { echo "selftest-gates: $failures failure(s) in $cases case(s)"; exit 1; }
echo "selftest-gates: all $cases cases behaved as expected"
