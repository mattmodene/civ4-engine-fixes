#!/usr/bin/env bash
# tools/selftest-stage-play.sh
#
# Purpose: `make selftest-stage-play`: the negative controls of `make stage-play` (tools/stage.sh --for-play; CEF-004 part A item 3, HOST-007
#          items 2 to 9). It makes a real for-play stage from the real build, the real sidecars and the descriptors `make check-sidecars`
#          read back, requires it to hold exactly the twelve files it must (four DLLs, their four sidecars, the default configuration,
#          the marker and the manifest) and the loader's own stage checker and the sidecar check to accept it, and then plants each fault
#          and requires the refusal:
#            - a manifest fault (a DLL with no sidecar line, a sidecar line with no DLL, a sidecar staged away from its DLL, a shim or a
#              loader-set sidecar named in a for-play stage, a configuration at another path): exit 2, nothing created;
#            - a fault found late (a sidecar that disagrees with the descriptor, a stage the loader's checker refuses): exit 1, and the
#              target is exactly as it was, with no temporary directory left (the fail-clean rule, vendor/loader/tools/lib-stage-atomic.sh);
#            - an existing for-play stage of this producer: replaced atomically in place; any other occupant (a stage of another kind or
#              producer, a directory that is not a stage, a stage whose manifest does not match, a link): refused, nothing overwritten;
#            - a finished stage tampered with after the fact (no marker, another kind, an unparseable marker, a session-style folder, a
#              file the manifest does not list, a changed byte, a link), judged by the loader's stage checker: refused each time.
#          The whole work is under build/stage-play-selftest.<pid>/, removed at the end. Fake nothing about the stage itself: the DLLs
#          are the build's. Usage: INI_CHECK=cmd STAGE_CHECK=cmd DESCRIBE_DIR=dir selftest-stage-play.sh BUILT_DLL [BUILT_DLL ...]
# Authors: Matt Modene (@mattmodene)
# Exit codes: 0 every case behaved as expected, 1 a case failed, 2 usage error.

set -u

[ $# -ge 1 ] || { echo "usage: selftest-stage-play.sh BUILT_DLL [BUILT_DLL ...]" >&2; exit 2; }
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for v in INI_CHECK STAGE_CHECK DESCRIBE_DIR; do
    [ -n "${!v:-}" ] || { echo "selftest-stage-play: $v must be set (make selftest-stage-play sets it)" >&2; exit 2; }
done
case $INI_CHECK in /*) ini_check=$INI_CHECK ;; *) ini_check="$root/$INI_CHECK" ;; esac
case $STAGE_CHECK in /*) stage_check=$STAGE_CHECK ;; *) stage_check="$root/$STAGE_CHECK" ;; esac
case $DESCRIBE_DIR in /*) describe=$DESCRIBE_DIR ;; *) describe="$root/$DESCRIBE_DIR" ;; esac
[ -x "$ini_check" ] && [ -x "$stage_check" ] && [ -d "$describe" ] || { echo "selftest-stage-play: the commands and the descriptor directory must exist" >&2; exit 2; }
stage_sh="$root/tools/stage.sh"
work="$root/build/stage-play-selftest.$$"
trap '[ ! -d "$work" ] || find "$work" -depth -delete' EXIT
[ ! -d "$work" ] || find "$work" -depth -delete
mkdir -p "$work"
fail=0
pass() { echo "PASS $*"; }
bad()  { echo "FAIL $*"; fail=1; }

play() {  # play OUT [extra stage.sh arguments...]: the real script in for-play mode, over the real build
    local out=$1; shift
    bash "$stage_sh" --for-play --ini-check "$ini_check" --stage-check "$stage_check" --describe-dir "$describe" --out "$out" "$@"
}
leftovers() {  # leftovers PARENT: any hidden temporary directory the atomic helper may have made
    find "$1" -maxdepth 1 -name '.*.tmp.*' | grep -c . || true
}
rehash() {  # rehash DIR: the manifest of DIR as stage_write_manifest writes it
    (cd "$1" && find . -type f ! -name MANIFEST.sha256 -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) > "$1/MANIFEST.sha256"
}

# ---- 1. the real stage ------------------------------------------------------------------------------------------------
good="$work/good"
if play "$good" > "$work/good.txt" 2>&1; then
    n=$(find "$good" -type f | wc -l)
    want=$(printf '%s\n' MANIFEST.sha256 civ4ml/civ4ml.ini civ4ml/modules/bts-latitude.dll civ4ml/modules/bts-latitude.module.ini \
        civ4ml/modules/c2c-latitude.dll civ4ml/modules/c2c-latitude.module.ini civ4ml/modules/minimap.dll civ4ml/modules/minimap.module.ini \
        civ4ml/modules/pak-mapping.dll civ4ml/modules/pak-mapping.module.ini stage.ini tools/pdb-requests/c2c-latitude.txt)
    have=$(cd "$good" && find . -type f | sed 's|^\./||' | LC_ALL=C sort)
    if [ "$have" = "$want" ] && [ "$n" -eq 12 ]; then pass "stage-play writes exactly the twelve files of a modules-only for-play stage"; else bad "stage-play wrote an unexpected file set: $have"; fi
    if cmp -s "$good/tools/pdb-requests/c2c-latitude.txt" "$root/adapters/c2c/latitude/c2c-latitude.pdb-requests.txt" \
       && grep -q '^[0-9a-f]\{64\}  \./tools/pdb-requests/c2c-latitude\.txt$' "$good/MANIFEST.sha256"; then
        pass "the PDB request list of the C2C adapter is staged under tools/ as its source, and the manifest lists it"; else bad "the request list is not staged as its source or is not listed"; fi
    if "$stage_check" --accept for-play "$good" > "$work/sc.txt" 2>&1; then pass "the loader's stage checker accepts it as a for-play stage"; else bad "the stage checker refused the real stage"; cat "$work/sc.txt"; fi
    if python3 -I -B "$root/vendor/loader/tools/check-sidecars.py" --manifest "$root/tools/stage-manifest.txt" --describe-dir "$describe" --root "$root" --stage "$good" > /dev/null; then
        pass "the sidecar check accepts the staged copies"; else bad "the sidecar check refused the real stage"; fi
    expect_ini=$(printf '[stage]\nformat=1\nkind=for-play\nproducer=civ4-engine-fixes\nproducer_version=%s\n' "$(cat "$root/ENGINE_FIXES_VERSION")")
    if [ "$(cat "$good/stage.ini")" = "$expect_ini" ] && grep -q '^[0-9a-f]\{64\}  \./stage\.ini$' "$good/MANIFEST.sha256"; then
        pass "stage.ini is the HOST-007 marker with the version of ENGINE_FIXES_VERSION, and the manifest lists it"; else bad "stage.ini is not the expected marker or is not listed"; fi
    if python3 -I -B "$root/tools/check-no-automation.py" "$good" > /dev/null 2>&1; then pass "no automation marker in the stage"; else bad "check-no-automation refused the stage"; fi
    for d in "$good"/civ4ml/modules/*.dll; do
        cmp -s "$d" "$root/build/$(basename "$d")" || bad "$(basename "$d") is not the built DLL"
    done
    [ "$(leftovers "$work")" = 0 ] && pass "no temporary directory is left beside the stage" || bad "a temporary directory is left beside the stage"
else
    bad "the real stage-play failed"; cat "$work/good.txt"
fi

# ---- 2. manifest faults: exit 2, nothing created ------------------------------------------------------------------------
refuse_manifest() {  # refuse_manifest DESCRIPTION EXPECT_TEXT  (the manifest lines follow on standard input)
    local what=$1 expect=$2 out="$work/m-$RANDOM" rc=0
    cat > "$work/m.txt"
    play "$out" --manifest "$work/m.txt" > "$work/m-out.txt" 2>&1 || rc=$?
    if [ "$rc" -eq 2 ] && [ ! -e "$out" ] && grep -q -- "$expect" "$work/m-out.txt" && [ "$(leftovers "$work")" = 0 ]; then
        pass "$what is refused (exit 2) and nothing is created"
    else
        bad "$what: exit $rc, created=$([ -e "$out" ] && echo yes || echo no), expected text '$expect'"; cat "$work/m-out.txt"
    fi
}
real=$(grep -vE '^[[:space:]]*(#|$)' "$root/tools/stage-manifest.txt")
printf '%s\n' "$real" | grep -v '^sidecar modules/minimap' | refuse_manifest "a DLL with no sidecar line" 'no sidecar line for civ4ml/modules/minimap.module.ini'
printf '%s\n' "$real" | grep -v '^file build/bts-latitude' | refuse_manifest "a sidecar line with no DLL" 'a sidecar line for civ4ml/modules/bts-latitude.module.ini and no DLL'
printf '%s\n' "$real" | sed 's|civ4ml/modules/minimap.module.ini|civ4ml/minimap.module.ini|' | refuse_manifest "a sidecar staged away from its DLL" 'must be staged as civ4ml/modules/minimap.module.ini'
{ printf '%s\n' "$real"; echo 'file build/minimap.dll version.dll'; } | refuse_manifest "a shim-shaped file in a for-play stage" 'a for-play stage holds only civ4ml/modules'
{ printf '%s\n' "$real" | grep -v '^file build/minimap'; echo 'file build/minimap.dll civ4ml/core.dll'; } | refuse_manifest "a loader file in a for-play stage" 'a for-play stage holds only civ4ml/modules'
printf '%s\n' "$real" | sed 's|civ4ml/civ4ml.ini|civ4ml/modules/civ4ml.ini|' | refuse_manifest "the default configuration at another path" 'must be staged as civ4ml/civ4ml.ini'
{ printf '%s\n' "$real"; echo 'sidecar modules/minimap/sub/x.module.ini civ4ml/modules/x.module.ini'; } | refuse_manifest "a sidecar source below a module's directory" 'not directly under'
{ printf '%s\n' "$real"; echo 'sidecar build/minimap.dll civ4ml/modules/minimap.module.ini'; } | refuse_manifest "a DLL as a sidecar source" 'names only a module'
{ printf '%s\n' "$real"; echo 'file build/automation/automation.dll civ4ml/modules/automation.dll'; } | refuse_manifest "the automation module as a file" 'no subdirectory of build/'
{ printf '%s\n' "$real"; echo 'sidecar modules/minimap/minimap.module.ini civ4ml/modules/minimap.module.ini'; } | refuse_manifest "a sidecar named twice" 'names civ4ml/modules/minimap.module.ini twice'

# ---- 3. faults found late: exit 1, the target is as it was ----------------------------------------------------------------
late() {  # late DESCRIPTION EXPECT_TEXT [stage.sh arguments...]: the target does not exist beforehand
    local what=$1 expect=$2 out="$work/late-$RANDOM" rc=0; shift 2
    play "$out" "$@" > "$work/late-out.txt" 2>&1 || rc=$?
    if [ "$rc" -eq 1 ] && [ ! -e "$out" ] && grep -q -- "$expect" "$work/late-out.txt" && [ "$(leftovers "$work")" = 0 ]; then
        pass "$what is refused (exit 1); no stage directory and no temporary directory is left"
    else
        bad "$what: exit $rc, created=$([ -e "$out" ] && echo yes || echo no), temp=$(leftovers "$work"), expected text '$expect'"; cat "$work/late-out.txt"
    fi
}
# a sidecar that disagrees with its descriptor (the descriptor is changed, the sidecar is not)
cp -R "$describe" "$work/describe-bad"
sed -i 's/^version=0.1.0$/version=0.2.0/' "$work/describe-bad/minimap.describe"
rc=0; bad_out="$work/late-sidecar"
bash "$stage_sh" --for-play --ini-check "$ini_check" --stage-check "$stage_check" --describe-dir "$work/describe-bad" --out "$bad_out" > "$work/late-sc.txt" 2>&1 || rc=$?
if [ "$rc" -eq 1 ] && [ ! -e "$bad_out" ] && grep -q 'minimap: version is' "$work/late-sc.txt" && [ "$(leftovers "$work")" = 0 ]; then
    pass "a sidecar that disagrees with its descriptor is refused after the files were written, and the target is exactly as it was (absent)"
else bad "a sidecar that disagrees with the descriptor: exit $rc"; cat "$work/late-sc.txt"; fi
# the same into an existing empty directory: it stays empty
mkdir "$work/empty-target"
rc=0
bash "$stage_sh" --for-play --ini-check "$ini_check" --stage-check "$stage_check" --describe-dir "$work/describe-bad" --out "$work/empty-target" > "$work/late-e.txt" 2>&1 || rc=$?
if [ "$rc" -eq 1 ] && [ -d "$work/empty-target" ] && [ -z "$(ls -A "$work/empty-target")" ] && [ "$(leftovers "$work")" = 0 ]; then
    pass "a refused stage into an existing empty directory leaves it empty"; else bad "an empty target was changed (exit $rc)"; cat "$work/late-e.txt"; fi
# a stage the loader's checker refuses: a stand-in for the checker that always refuses
printf '#!/bin/sh\necho "stage-check: stage refused: planted" >&2\nexit 1\n' > "$work/refusing-check"; chmod +x "$work/refusing-check"
rc=0; out="$work/late-chk"
bash "$stage_sh" --for-play --ini-check "$ini_check" --stage-check "$work/refusing-check" --describe-dir "$describe" --out "$out" > "$work/late-c.txt" 2>&1 || rc=$?
if [ "$rc" -eq 1 ] && [ ! -e "$out" ] && grep -q 'failed the loader' "$work/late-c.txt" && [ "$(leftovers "$work")" = 0 ]; then
    pass "a stage the loader's checker refuses is never moved into place"; else bad "a refused stage was kept (exit $rc)"; cat "$work/late-c.txt"; fi
# an interrupt while the stage is being built: the cleanup trap removes the temporary directory (a slow stand-in for the checker)
printf '#!/bin/sh\nsleep 3\n' > "$work/slow-check"; chmod +x "$work/slow-check"
out="$work/late-int"
bash "$stage_sh" --for-play --ini-check "$ini_check" --stage-check "$work/slow-check" --describe-dir "$describe" --out "$out" > "$work/late-i.txt" 2>&1 &
pid=$!
for _ in $(seq 1 100); do
    [ "$(leftovers "$work")" != 0 ] && break
    sleep 0.1
done
tmp_seen=$(leftovers "$work")
kill -TERM "$pid" 2> /dev/null
wait "$pid" 2> /dev/null
# the stand-in sleeps in a child of the script and bash runs its trap when that child ends; wait for the cleanup before judging
for _ in $(seq 1 150); do
    [ "$(leftovers "$work")" = 0 ] && break
    sleep 0.1
done
if [ "$tmp_seen" != 0 ] && [ "$(leftovers "$work")" = 0 ] && [ ! -e "$out" ]; then
    pass "an interrupt mid-build leaves no stage directory and no temporary directory (a temporary directory existed while building)"
else bad "an interrupted build left a directory (temp seen before: $tmp_seen, after: $(leftovers "$work"), target exists: $([ -e "$out" ] && echo yes || echo no))"; fi

# ---- 3b. the in-place refresh and every other occupant (HOST-007 item 4; tools/lib-selftest-refresh.sh) ----------------------------------
# shellcheck source=tools/lib-selftest-refresh.sh
. "$root/tools/lib-selftest-refresh.sh"
play_stager() { play "$1"; }
refresh_cases play for-play play_stager "$work" civ4ml/civ4ml.ini

# ---- 4. an occupied target ----------------------------------------------------------------------------------------------
mkdir "$work/occupied"; printf 'mine' > "$work/occupied/keep.txt"
rc=0; play "$work/occupied" > "$work/occ.txt" 2>&1 || rc=$?
if [ "$rc" -eq 1 ] && [ "$(cat "$work/occupied/keep.txt")" = mine ] && [ "$(find "$work/occupied" -type f | wc -l)" -eq 1 ]; then
    pass "an occupied target is refused and nothing in it is touched"; else bad "an occupied target was not refused cleanly (exit $rc)"; fi
rc=0; play /usr/local/stage-play-selftest-never > "$work/outside.txt" 2>&1 || rc=$?
if [ "$rc" -eq 1 ] && [ ! -e /usr/local/stage-play-selftest-never ]; then pass "a target outside the repository is refused without --allow-outside"; else bad "an outside target was not refused (exit $rc)"; fi

# ---- 5. a finished stage tampered with, judged by the loader's checker ----------------------------------------------------
if [ -d "$good" ]; then
    tamper() {  # tamper DESCRIPTION EXPECT_REASON COMMAND...: the command edits a copy of the real stage in $t, then the manifest is rewritten unless NOREHASH
        local what=$1 expect=$2 rc=0; shift 2
        t="$work/t-$RANDOM"; cp -R "$good" "$t"
        ( cd "$t" && "$@" ) > /dev/null 2>&1
        [ -n "${NOREHASH:-}" ] || rehash "$t"
        "$stage_check" --accept for-play "$t" > "$work/t-out.txt" 2>&1 || rc=$?
        if [ "$rc" -eq 1 ] && grep -q -- "$expect" "$work/t-out.txt"; then pass "the loader's stage checker refuses $what ($expect)"; else bad "$what: exit $rc, expected $expect"; cat "$work/t-out.txt"; fi
    }
    tamper "a stage with no marker" no-marker rm -f stage.ini
    tamper "a stage of kind developer" wrong-kind sed -i 's/kind=for-play/kind=developer/' stage.ini
    tamper "a stage of kind test" wrong-kind sed -i 's/kind=for-play/kind=test/' stage.ini
    tamper "an unparseable marker" 'syntax-error' sh -c 'printf "not an ini line\n" > stage.ini'
    tamper "a marker with a missing key" missing-key sed -i '/producer_version/d' stage.ini
    tamper "a marker with a version that is not SemVer" bad-producer-version sed -i 's/^producer_version=.*/producer_version=1.0/' stage.ini
    tamper "a session-style folder" mixed-layout sh -c 'mkdir version && printf x > version/version.dll'
    tamper "two shims" second-shim sh -c 'printf x > version.dll && printf y > d3d9.dll'
    NOREHASH=1 tamper "a file the manifest does not list" not-listed sh -c 'printf x > civ4ml/modules/extra.dll'
    NOREHASH=1 tamper "a changed byte in a listed file" hash-mismatch sh -c 'printf x >> civ4ml/modules/minimap.dll'
    NOREHASH=1 tamper "a listed file removed" listed-missing rm -f civ4ml/modules/minimap.module.ini
    NOREHASH=1 tamper "a link" link ln -s minimap.dll civ4ml/modules/alias.dll
    tamper "a path with a backslash" bad-manifest sh -c 'printf x > "civ4ml/modules/a\\b.dll"'
    tamper "a case-colliding pair" case-collision sh -c 'cp civ4ml/modules/minimap.dll civ4ml/modules/MINIMAP.dll'
    # the sidecar check on a tampered staged copy
    t="$work/t-side"; cp -R "$good" "$t"; printf '# changed\n' >> "$t/civ4ml/modules/minimap.module.ini"
    if python3 -I -B "$root/vendor/loader/tools/check-sidecars.py" --manifest "$root/tools/stage-manifest.txt" --describe-dir "$describe" --root "$root" --stage "$t" > "$work/t-sc.txt" 2>&1; then
        bad "the sidecar check accepted a staged sidecar that differs from its source"; else grep -q 'differs from its source' "$work/t-sc.txt" && pass "the sidecar check refuses a staged sidecar that differs from its source" || bad "wrong refusal"; fi
fi

# ---- 6. static: the helper only removes the directory it made, and the stage script has no launcher word ------------------------
atomic="$root/vendor/loader/tools/lib-stage-atomic.sh"
# Every line of the vendored helper that removes or moves anything (rm, rmdir, mv; comments and trailing comments left out) is one of a FIXED list:
# adding any remove or move to the file is a visible edit of this list, reviewed with the re-vendor. (The list is the loader's reviewed
# lib-stage-atomic.sh of the pin in vendor/loader/pins.txt; a re-vendor that changes it changes it here in the same step.)
allowed_atomic_lines=$(cat <<'ALLOWED'
if ! mv -- "$STAGE_FINAL" "$old_stage"; then
if ! mv -- "$STAGE_TMP" "$STAGE_FINAL"; then
if [ ! -e "$STAGE_FINAL" ] && mv -- "$old_stage" "$STAGE_FINAL"; then
if [ ! -e "$STAGE_FINAL" ] && mv -- "$old_stage" "$STAGE_FINAL"; then
mv -- "$STAGE_TMP" "$STAGE_FINAL" || { echo "stage: could not move the finished stage to $STAGE_FINAL" >&2; return 1; }
mv -- "$old_stage" "$STAGE_FINAL" || true
rm -rf -- "$STAGE_OLD"
rm -rf -- "$STAGE_OLD"
rm -rf -- "$STAGE_TMP"
rmdir -- "$STAGE_FINAL" || { echo "stage: $STAGE_FINAL is no longer empty; not replaced" >&2; return 1; }
rmdir -- "$STAGE_OLD" 2> /dev/null || true
rmdir -- "$STAGE_OLD" 2> /dev/null || true
rmdir -- "$STAGE_OLD" 2> /dev/null || true
rmdir -- "$STAGE_OLD" 2> /dev/null || true
ALLOWED
)
atomic_lines_of() {  # the removing or moving lines of FILE, trimmed, trailing comments dropped, sorted (a repeated line counts as often as it appears)
    grep -vE '^[[:space:]]*#' "$1" | grep -E '(^|[^[:alnum:]_])(rm|rmdir|mv)([^[:alnum:]_]|$)' | sed 's/^[[:space:]]*//; s/[[:space:]]*#.*$//' | LC_ALL=C sort || true
}
want_atomic=$(printf '%s\n' "$allowed_atomic_lines" | LC_ALL=C sort)
if [ "$(atomic_lines_of "$atomic")" = "$want_atomic" ]; then
    pass "lib-stage-atomic.sh removes or moves exactly the fourteen lines of the reviewed list (STAGE_TMP, the moved-aside STAGE_OLD, the empty target and the stages it replaces)"
else
    bad "lib-stage-atomic.sh removes or moves something that is not in the reviewed list"; diff <(atomic_lines_of "$atomic") <(printf '%s\n' "$want_atomic") || true
fi
# the check bites: one extra removal of the target, a removal of its parent, a moved target and a deleted line each fail it
for planted in 'rm -rf "$STAGE_FINAL"' 'rm -rf -- "$(dirname -- "$STAGE_FINAL")"' 'mv -- "$STAGE_FINAL" /elsewhere'; do
    { cat "$atomic"; printf '    %s\n' "$planted"; } > "$work/atomic-planted.sh"
    if [ "$(atomic_lines_of "$work/atomic-planted.sh")" = "$want_atomic" ]; then bad "the removal list accepted a planted line: $planted"; else pass "the removal list refuses a planted line: $planted"; fi
done
grep -vF 'rmdir -- "$STAGE_FINAL"' "$atomic" > "$work/atomic-planted.sh"
if [ "$(atomic_lines_of "$work/atomic-planted.sh")" = "$want_atomic" ]; then bad "the removal list accepted a file with one of its lines gone"; else pass "the removal list refuses a file with one of its lines gone"; fi
words='(^|[^[:alnum:]_])(wine[a-z0-9]*|steam[a-z]*|proton|sudo|eval|exec|dd|tee|nohup|setsid)([^[:alnum:]_]|$)'
if grep -nEi "$words" "$stage_sh" | grep -v '^[0-9]*:[[:space:]]*#' | grep -q .; then bad "stage.sh has a launcher or exec word"; else pass "stage.sh has no launcher or exec word"; fi

[ "$fail" -eq 0 ] && echo "selftest-stage-play: every case behaved as expected" || echo "selftest-stage-play: FAILED"
exit "$fail"
