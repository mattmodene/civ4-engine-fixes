#!/usr/bin/env bash
# tests/pak-mapping/run-stub-test.sh
#
# Purpose: `make test-pak-mapping-wine`: build test_stub_win.cpp with the module's stub.cpp as a 32-bit program and run it under Wine,
#          then build it against broken copies of stub.cpp, each of which it must fail with a failed check or a crash (the positive
#          control). Everything written is under the build folder given: its own Wine prefix and home, the programs, the copies. The
#          environment is empty but for what is named here, so no Steam or Proton variable and no other prefix is reached. A missing
#          Wine is a failure, never a skip.
#          Usage: run-stub-test.sh CXX BUILD_DIR TEST_CPP STUB_CPP [CXXFLAGS ...]      (from the repository root)
# Authors: Matt Modene (@mattmodene)
# Exit codes: 0 the real stub passed and every broken copy failed, 1 otherwise, 2 usage error or no Wine.

set -u

[ $# -ge 4 ] || { echo "usage: run-stub-test.sh CXX BUILD_DIR TEST_CPP STUB_CPP [CXXFLAGS ...]" >&2; exit 2; }
cxx=$1 build=$2 test_cpp=$3 stub_cpp=$4
shift 4
wine=$(command -v wine) && wineserver=$(command -v wineserver) || { echo "run-stub-test: wine is not installed: the test did not run" >&2; exit 2; }
mkdir -p "$build/home" "$build/planted"
out=$(cd "$build" && pwd) || exit 2

under_wine() {
    env -i HOME="$out/home" PATH=/usr/bin:/bin WINEPREFIX="$out/prefix" WINEDEBUG=-all \
        WINEDLLOVERRIDES="winemenubuilder.exe,winedbg.exe,mscoree,mshtml=d" timeout 300 "$@" </dev/null
}
under_wine "$wine" wineboot -i > "$out/wineboot.log" 2>&1 || { echo "run-stub-test: wineboot failed, see $out/wineboot.log" >&2; exit 1; }
under_wine "$wineserver" -w

fail=0
# build NAME SOURCE
build_test() {
    "$cxx" "${flags[@]}" -static -o "$out/$1.exe" "$test_cpp" "$2"
}
flags=("$@")

build_test stub-test "$stub_cpp" || { echo "run-stub-test: the test does not build" >&2; exit 1; }
rc=0
under_wine "$wine" "$out/stub-test.exe" all > "$out/stub-test.out" 2>&1 || rc=$?
cat "$out/stub-test.out"
if [ "$rc" -eq 0 ] && grep -q 'all checks passed' "$out/stub-test.out"; then echo "PASS the real stub and thunks"
else echo "FAIL the real stub and thunks (exit $rc)"; fail=1; fi

# planted NAME PART SED-SCRIPT EXPECT: a copy of stub.cpp with one fault; PART of the test must fail, naming EXPECT unless it crashes.
planted() {
    local name=$1 part=$2 script=$3 expect=$4 rc=0
    local copy="$out/planted/$name.cpp"
    sed -e "$script" "$stub_cpp" > "$copy"
    if cmp -s "$stub_cpp" "$copy"; then echo "FAIL planted $name: the edit changed nothing"; fail=1; return; fi
    if ! build_test "planted/$name" "$copy"; then echo "FAIL planted $name: it does not build"; fail=1; return; fi
    under_wine "$wine" "$out/planted/$name.exe" "$part" > "$out/planted/$name.out" 2>&1 || rc=$?
    if [ "$rc" -eq 0 ] || [ "$rc" -eq 124 ]; then echo "FAIL planted $name: the test did not fail (exit $rc)"; fail=1
    elif grep -q "FAIL: $expect" "$out/planted/$name.out"; then echo "PASS planted $name is caught (exit $rc): $expect"
    else echo "FAIL planted $name: exit $rc without the expected failed check"; cat "$out/planted/$name.out"; fail=1; fi
}

planted register stub 's|^    "    popal\\n"$|    "    popal\\n    incl %ecx\\n"|' 'stub: every general register'
planted flags stub 's|^    "    popfl\\n"$|    "    addl $4, %esp\\n"|' 'stub: the flags arrive'
planted stack stub 's|"    jmpl \*_civ4cef_pakmap_target\\n"|"    calll *_civ4cef_pakmap_target\\n    retl\\n"|' 'stub: the stack pointer'
planted alignment stub '/andl \$-16, %esp/d' 'stub: the call is made with a 16-byte aligned stack'
planted direction stub '0,/^    "    cld\\n"/{/^    "    cld\\n"/d}' 'stub: the call is made with the direction flag clear'
planted thunk-register thunks 's|"    popl %ebx\\n"|"    addl $4, %esp\\n"|g' 'section thunk: the caller'
planted thunk-argument thunks 's|"    movl 24(%esp), %ebx\\n"|"    movl 28(%esp), %ebx\\n"|g' 'section thunk: EBX'
planted thunk-return thunks '/movzbl %al, %eax/d' 'section thunk: returns AL alone'
# The key thunk's own checks: the first two faults above are caught by a section check, which says nothing about these.
planted key-register thunks 's|"    popl %ebx\\n"|"    addl $4, %esp\\n"|g' 'key thunk: the caller'
planted key-stack-argument thunks 's|"    pushl 32(%esp)\\n"|"    pushl 28(%esp)\\n"|' 'key thunk: the out pointer'

under_wine "$wineserver" -w
[ "$fail" -eq 0 ] && echo "run-stub-test: passed, and every planted fault was caught" || echo "run-stub-test: FAILED"
exit "$fail"
