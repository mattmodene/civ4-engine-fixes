#!/usr/bin/env bash
# tools/selftest-stage-test.sh
#
# Purpose: `make selftest-stage-test`: the negative controls of `make stage-test` and `make check-test-stage` (tools/stage.sh --test; CEF-006 items 2, 3
#          and 5). It makes a real test stage from the real test build (build/test/), the real test sidecar and the descriptor `make check-sidecars`
#          read back, requires it to hold exactly the seven files it must (the minimap's and the reset-trace module's), the loader's own stage checker to accept it under the test mask and refuse
#          it under the for-play, developer and content masks, a synthetic kind=content stage to be accepted under the content and all masks and refused as wrong-kind under the others, and `check-test-stage` to accept the test stage; and then plants each fault and requires the refusal:
#            - a manifest that names the release build's DLL, a sidecar outside the test directory or a loader-shaped file (exit 2, nothing created);
#            - a DLL without the oracle marker (the release DLL), a stage with the wrong kind, producer or version, a loader file, a second module,
#              a missing or changed file, the automation marker, a sidecar that differs from its source, a test sidecar whose descriptor fields
#              differ from the release sidecar's: `check-test-stage` fails each, naming it;
#            - an existing test stage of this producer is replaced in place, and every other occupant is refused (tools/lib-selftest-refresh.sh).
#          The whole work is under build/test/stage-test-selftest.<pid>/, removed at the end. Usage: INI_CHECK=cmd STAGE_CHECK=cmd DESCRIBE_DIR=dir
#          selftest-stage-test.sh TEST_DLL [TEST_DLL ...]   (run by make with TEST_BUILD=1, so the commands and the describe directory are the test build's)
# Authors: Matt Modene (@mattmodene)
# Exit codes: 0 every case behaved as expected, 1 a case failed, 2 usage error.

set -u

[ $# -ge 1 ] || { echo "usage: selftest-stage-test.sh TEST_DLL [TEST_DLL ...]" >&2; exit 2; }
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for v in INI_CHECK STAGE_CHECK DESCRIBE_DIR; do
    [ -n "${!v:-}" ] || { echo "selftest-stage-test: $v must be set (make selftest-stage-test sets it)" >&2; exit 2; }
done
case $INI_CHECK in /*) ini_check=$INI_CHECK ;; *) ini_check="$root/$INI_CHECK" ;; esac
case $STAGE_CHECK in /*) stage_check=$STAGE_CHECK ;; *) stage_check="$root/$STAGE_CHECK" ;; esac
case $DESCRIBE_DIR in /*) describe=$DESCRIBE_DIR ;; *) describe="$root/$DESCRIBE_DIR" ;; esac
[ -x "$ini_check" ] && [ -x "$stage_check" ] && [ -d "$describe" ] || { echo "selftest-stage-test: the commands and the descriptor directory must exist" >&2; exit 2; }
release_dll="$root/build/minimap.dll"
[ -f "$release_dll" ] || { echo "selftest-stage-test: the release build build/minimap.dll is missing (make selftest-stage-test builds it)" >&2; exit 2; }
stage_sh="$root/tools/stage.sh"
manifest="$root/tools/stage-manifest-test.txt"
work="$root/build/test/stage-test-selftest.$$"
trap '[ ! -d "$work" ] || find "$work" -depth -delete' EXIT
[ ! -d "$work" ] || find "$work" -depth -delete
mkdir -p "$work"
fail=0
pass() { echo "PASS $*"; }
bad()  { echo "FAIL $*"; fail=1; }

stage_test() {  # stage_test OUT [extra stage.sh arguments...]: the real script in test mode, over the real test build
    local out=$1; shift
    bash "$stage_sh" --test --ini-check "$ini_check" --stage-check "$stage_check" --describe-dir "$describe" --out "$out" "$@"
}
check_test() {  # check_test STAGE: the real check over a stage
    python3 -I -B "$root/tools/check-test-stage.py" "$1" --stage-check "$stage_check" --describe-dir "$describe" --manifest "$manifest"
}
leftovers() { find "$1" -maxdepth 1 \( -name '.*.tmp.*' -o -name '.*.old.*' \) | grep -c . || true; }
rehash() {  # rehash DIR: the manifest of DIR as stage_write_manifest writes it
    (cd "$1" && find . -type f ! -name MANIFEST.sha256 -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) > "$1/MANIFEST.sha256"
}

# ---- 1. the real test stage ---------------------------------------------------------------------------------------------
good="$work/good"
if stage_test "$good" > "$work/good.txt" 2>&1; then
    have=$(cd "$good" && find . -type f | sed 's|^\./||' | LC_ALL=C sort)
    want=$(printf '%s\n' MANIFEST.sha256 civ4ml/civ4ml.ini civ4ml/modules/minimap.dll civ4ml/modules/minimap.module.ini \
        civ4ml/modules/reset-trace.dll civ4ml/modules/reset-trace.module.ini stage.ini)
    if [ "$have" = "$want" ]; then pass "stage-test writes exactly the seven files of a test stage (the minimap's and the reset-trace module's test DLL and test sidecar, the merged default configuration, the marker, the manifest)"
    else bad "stage-test wrote an unexpected file set: $have"; fi
    cmp -s "$good/civ4ml/modules/minimap.dll" "$root/build/test/minimap.dll" && pass "the staged DLL is the test build's (build/test/minimap.dll)" || bad "the staged DLL is not build/test/minimap.dll"
    cmp -s "$good/civ4ml/modules/minimap.module.ini" "$root/modules/minimap/test/minimap.module.ini" && pass "the staged sidecar is the test sidecar (modules/minimap/test/)" || bad "the staged sidecar is not the test sidecar"
    expect_ini=$(printf '[stage]\nformat=1\nkind=test\nproducer=civ4-engine-fixes\nproducer_version=%s\n' "$(cat "$root/ENGINE_FIXES_VERSION")")
    if [ "$(cat "$good/stage.ini")" = "$expect_ini" ] && grep -q '^[0-9a-f]\{64\}  \./stage\.ini$' "$good/MANIFEST.sha256"; then
        pass "stage.ini is the HOST-007 marker with kind=test and the version of ENGINE_FIXES_VERSION, and the manifest lists it"; else bad "stage.ini is not the expected marker or is not listed"; fi
    if "$stage_check" --accept test "$good" > "$work/sc.txt" 2>&1; then pass "the loader's stage checker accepts it under the test mask"; else bad "the stage checker refused the real test stage"; cat "$work/sc.txt"; fi
    if "$stage_check" --accept all "$good" > /dev/null 2>&1; then pass "the loader's stage checker accepts it under the all-kinds mask"; else bad "the all-kinds mask refused the real test stage"; fi
    for mask in for-play developer content; do
        rc=0; "$stage_check" --accept "$mask" "$good" > "$work/sc-$mask.txt" 2>&1 || rc=$?
        if [ "$rc" -eq 1 ] && grep -q wrong-kind "$work/sc-$mask.txt"; then pass "the loader's stage checker refuses it under the $mask mask as wrong-kind"
        else bad "the $mask mask did not refuse the test stage as wrong-kind (exit $rc)"; cat "$work/sc-$mask.txt"; fi
    done
    # The `content` mask word (the loader's kAcceptContent, the fourth stage kind of HOST-007): a small synthetic kind=content stage
    # (one Python file under civ4ml/content/<id>/ and the marker) is accepted under `content` and `all` and refused as wrong-kind under
    # every other mask, so a word that fell back to another mask, or to all kinds, fails here.
    cs="$work/content-stage"
    mkdir -p "$cs/civ4ml/content/canals/Python"
    printf 'x = 1\n' > "$cs/civ4ml/content/canals/Python/canals.py"
    printf '[stage]\nformat=1\nkind=content\nproducer=civ4-engine-fixes\nproducer_version=%s\n' "$(cat "$root/ENGINE_FIXES_VERSION")" > "$cs/stage.ini"
    rehash "$cs"
    for mask in content all; do
        if "$stage_check" --accept "$mask" "$cs" > "$work/sc-cs-$mask.txt" 2>&1 && grep -q 'kind content' "$work/sc-cs-$mask.txt"; then pass "the loader's stage checker accepts a kind=content stage under the $mask mask"
        else bad "the $mask mask did not accept the synthetic content stage"; cat "$work/sc-cs-$mask.txt"; fi
    done
    for mask in for-play developer test; do
        rc=0; "$stage_check" --accept "$mask" "$cs" > "$work/sc-cs-$mask.txt" 2>&1 || rc=$?
        if [ "$rc" -eq 1 ] && grep -q wrong-kind "$work/sc-cs-$mask.txt"; then pass "the loader's stage checker refuses a kind=content stage under the $mask mask as wrong-kind"
        else bad "the $mask mask did not refuse the content stage as wrong-kind (exit $rc)"; cat "$work/sc-cs-$mask.txt"; fi
    done
    # `content-empty` (HOST-007 item 10): a kind=content stage with neither root, only the marker, is refused under the
    # content mask (the reason word, exit 1), so a content stage that carries nothing is never taken for a stage.
    ce="$work/content-empty-stage"
    mkdir -p "$ce"
    printf '[stage]\nformat=1\nkind=content\nproducer=civ4-engine-fixes\nproducer_version=%s\n' "$(cat "$root/ENGINE_FIXES_VERSION")" > "$ce/stage.ini"
    rehash "$ce"
    rc=0; "$stage_check" --accept content "$ce" > "$work/sc-ce.txt" 2>&1 || rc=$?
    if [ "$rc" -eq 1 ] && grep -q content-empty "$work/sc-ce.txt"; then pass "the loader's stage checker refuses a kind=content stage with neither root as content-empty"
    else bad "a kind=content stage with neither root was not refused as content-empty (exit $rc)"; cat "$work/sc-ce.txt"; fi
    rc=0; "$stage_check" --accept nonsense "$cs" > /dev/null 2>&1 || rc=$?
    [ "$rc" -eq 2 ] && pass "an unknown mask word is a usage error (exit 2)" || bad "an unknown mask word gave exit $rc, not 2"
    if check_test "$good" > "$work/ct.txt" 2>&1; then pass "check-test-stage accepts the real test stage"; else bad "check-test-stage refused the real test stage"; cat "$work/ct.txt"; fi
    if python3 -I -B "$root/tools/check-no-oracle.py" --require "$good/civ4ml/modules/minimap.dll" > /dev/null; then pass "the staged DLL holds the oracle marker (check-no-oracle --require)"; else bad "the staged DLL lacks the oracle marker"; fi
    [ "$(leftovers "$work")" = 0 ] && pass "no temporary directory is left beside the stage" || bad "a temporary directory is left beside the stage"
else
    bad "the real stage-test failed"; cat "$work/good.txt"
fi
# the release build and the test build coexist (CEF-006 item 2): two different DLLs at two paths
if [ -f "$root/build/minimap.dll" ] && [ -f "$root/build/test/minimap.dll" ] && ! cmp -s "$root/build/minimap.dll" "$root/build/test/minimap.dll"; then
    pass "build/minimap.dll (release) and build/test/minimap.dll (test) coexist and differ"; else bad "the release and test builds do not coexist"; fi
if python3 -I -B "$root/tools/check-no-oracle.py" --require "$release_dll" > /dev/null; then bad "check-no-oracle --require accepted the release DLL"; else pass "check-no-oracle --require refuses the release DLL (no oracle marker)"; fi
if python3 -I -B "$root/tools/check-no-oracle.py" "$root/build/test/minimap.dll" > /dev/null; then bad "check-no-oracle accepted the test DLL"; else pass "check-no-oracle refuses the test DLL (it is never a release artefact)"; fi

# ---- 2. manifest faults: exit 2, nothing created --------------------------------------------------------------------------
refuse_manifest() {  # refuse_manifest DESCRIPTION EXPECT_TEXT  (the manifest lines follow on standard input)
    local what=$1 expect=$2 out="$work/m-$RANDOM" rc=0
    cat > "$work/m.txt"
    stage_test "$out" --manifest "$work/m.txt" > "$work/m-out.txt" 2>&1 || rc=$?
    if [ "$rc" -eq 2 ] && [ ! -e "$out" ] && grep -q -- "$expect" "$work/m-out.txt" && [ "$(leftovers "$work")" = 0 ]; then
        pass "$what is refused (exit 2) and nothing is created"
    else
        bad "$what: exit $rc, created=$([ -e "$out" ] && echo yes || echo no), expected text '$expect'"; cat "$work/m-out.txt"
    fi
}
real=$(grep -vE '^[[:space:]]*(#|$)' "$manifest")
printf '%s\n' "$real" | sed 's|build/test/minimap.dll|build/minimap.dll|' | refuse_manifest "the release build's DLL" 'names only build/test/'
printf '%s\n' "$real" | sed 's|modules/minimap/test/minimap.module.ini|modules/minimap/minimap.module.ini|' | refuse_manifest "the release sidecar" 'names only modules/ID/test/NAME.module.ini'
printf '%s\n' "$real" | grep -v '^sidecar' | refuse_manifest "a DLL with no sidecar line" 'no sidecar line for civ4ml/modules/minimap.module.ini'
{ printf '%s\n' "$real"; echo 'file build/test/minimap.dll version.dll'; } | refuse_manifest "a shim-shaped file in a test stage" 'holds only civ4ml/modules'
{ printf '%s\n' "$real"; echo 'file build/test/c2c-latitude.dll civ4ml/modules/c2c-latitude.dll'; } | refuse_manifest "a second module with no sidecar" 'no sidecar line for civ4ml/modules/c2c-latitude.module.ini'
{ printf '%s\n' "$real"; echo 'file build/automation/automation.dll civ4ml/modules/automation.dll'; } | refuse_manifest "the automation module as a file" 'names only build/test/'
{ printf '%s\n' "$real"; echo 'sidecar modules/minimap/test/sub/x.module.ini civ4ml/modules/x.module.ini'; } | refuse_manifest "a sidecar below the module's test directory" 'not directly under'

# ---- 3. check-test-stage over tampered copies of the real stage ----------------------------------------------------------
if [ -d "$good" ]; then
    tamper() {  # tamper DESCRIPTION EXPECT_TEXT COMMAND...: the command edits a copy of the real stage in $t, then the manifest is rewritten unless NOREHASH
        local what=$1 expect=$2 rc=0; shift 2
        t="$work/t-$RANDOM"; cp -R "$good" "$t"
        ( cd "$t" && "$@" ) > /dev/null 2>&1
        [ -n "${NOREHASH:-}" ] || rehash "$t"
        check_test "$t" > "$work/t-out.txt" 2>&1 || rc=$?
        if [ "$rc" -eq 1 ] && grep -q -- "$expect" "$work/t-out.txt"; then pass "check-test-stage refuses $what"; else bad "$what: exit $rc, expected '$expect'"; cat "$work/t-out.txt"; fi
    }
    tamper "a release DLL (no oracle marker)" 'does not hold the oracle marker' cp "$release_dll" civ4ml/modules/minimap.dll
    tamper "a stage of kind for-play" 'kind must be test' sed -i 's/kind=test/kind=for-play/' stage.ini
    tamper "a stage of kind developer" 'kind must be test' sed -i 's/kind=test/kind=developer/' stage.ini
    tamper "a stage of another producer" 'producer must be' sed -i 's/^producer=.*/producer=civ4-mod-loader/' stage.ini
    tamper "a producer_version that differs from ENGINE_FIXES_VERSION" 'differs from the version source' sed -i 's/^producer_version=.*/producer_version=9.9.9/' stage.ini
    tamper "no marker" 'stage.ini is missing' rm -f stage.ini
    tamper "a loader file" 'is not part of the test stage' sh -c 'printf x > version.dll'
    tamper "a second module" 'is not part of the test stage' sh -c 'printf MZ > civ4ml/modules/other.dll'
    tamper "a missing sidecar" 'is missing' rm -f civ4ml/modules/minimap.module.ini
    tamper "a missing default configuration" 'is missing' rm -f civ4ml/civ4ml.ini
    tamper "the automation marker in the DLL" 'automation marker' sh -c 'printf CIV4CEF-TEST-AUTOMATION >> civ4ml/modules/minimap.dll'
    tamper "a sidecar that differs from its source" 'differs from its source' sh -c 'printf "# changed\n" >> civ4ml/modules/minimap.module.ini'
    NOREHASH=1 tamper "a changed byte in a listed file" 'does not match' sh -c 'printf x >> civ4ml/modules/minimap.dll'
    NOREHASH=1 tamper "a file the manifest does not list" 'does not list' sh -c 'printf x > civ4ml/extra.ini'
    NOREHASH=1 tamper "a link" 'holds a link' ln -s minimap.dll civ4ml/modules/alias.dll
fi

# ---- 4. the test sidecar differs from the release sidecar only in the test-only options (and its title and summary) ----------
rel="$root/modules/minimap/minimap.module.ini"; tst="$root/modules/minimap/test/minimap.module.ini"
diff <(grep -vE '^[[:space:]]*(#|$)' "$rel") <(grep -vE '^[[:space:]]*(#|$)' "$tst") > "$work/side.diff" || true
removed=$(grep '^<' "$work/side.diff" | grep -vE '^< (title|summary)=' || true)
if [ -z "$removed" ] && grep -q '^> exposure=hidden' "$work/side.diff" && grep -q '^> \[option\.probe-scan\]' "$work/side.diff"; then
    pass "the test sidecar is the release sidecar with another title and summary and the hidden test-only option probe-scan added, and nothing removed"
else bad "the test sidecar differs from the release sidecar in more than the test-only options: $removed"; fi
opts_rel=$(grep '^\[option\.' "$rel" | LC_ALL=C sort); opts_tst=$(grep '^\[option\.' "$tst" | grep -v 'probe-scan' | LC_ALL=C sort)
[ "$opts_rel" = "$opts_tst" ] && pass "every release option is declared by the test sidecar too" || bad "the test sidecar's options are not the release options plus probe-scan"
for k in name version abi_required target_kind effect state needs mod_scope exe_builds capabilities; do
    [ "$(grep "^$k=" "$rel")" = "$(grep "^$k=" "$tst")" ] || bad "the test sidecar's $k differs from the release sidecar's"
done

# ---- 5. the in-place refresh and every other occupant -------------------------------------------------------------------------
# shellcheck source=tools/lib-selftest-refresh.sh
. "$root/tools/lib-selftest-refresh.sh"
test_stager() { stage_test "$1"; }
refresh_cases test test test_stager "$work" civ4ml/civ4ml.ini

# ---- 6. the test stage is not a for-play stage: stage-play's own target check refuses it as an occupant ----------------------------
# (refresh_cases above plants a kind=test stage in a for-play target for the play and automation stagers; here the reverse: a for-play stage in a test target)
fp="$work/for-play-in-test-target"; cp -R "$good" "$fp"; sed -i 's/^kind=.*/kind=for-play/' "$fp/stage.ini"; rehash "$fp"
rc=0; stage_test "$fp" > "$work/fp.txt" 2>&1 || rc=$?
[ "$rc" -eq 1 ] && grep -q 'kind=for-play' "$fp/stage.ini" && pass "a for-play stage in the test target is refused and left as it was" || bad "a for-play stage in the test target: exit $rc"

[ "$fail" -eq 0 ] && echo "selftest-stage-test: every case behaved as expected" || echo "selftest-stage-test: FAILED"
exit "$fail"
