#!/usr/bin/env bash
# tools/selftest-stage.sh
#
# Purpose: prove the staging script does what its task promises: stage only built files, a module's committed sidecar and its default
#          configuration, with a manifest of exactly what it staged; fail on a missing file; refuse a game, Steam, Proton or Wine
#          location after resolving the path; never overwrite a file it did not write, and replace in place only a stage of its own
#          producer and kind; install nothing and write nothing outside its output; and keep the real manifest in step with the DLLs the
#          build makes. Same shape as the loader's tools/selftest-stage.sh, for this repository's manifest. The tree is a fake copy of the
#          real sources, the stand-in DLLs are fake; the stage checker, the parser and the descriptors are the real ones. The real
#          for-play stage and the faults of a finished stage are `make selftest-stage-play`'s, the test stage's `make selftest-stage-test`'s.
# Authors: Matt Modene (@mattmodene)
#
# Usage: INI_CHECK=<ini-check binary> STAGE_CHECK=<stage-check binary> DESCRIBE_DIR=<dir> tools/selftest-stage.sh BUILT_DLL [BUILT_DLL ...]   (the
#        module DLLs of this build; works under build/stage-selftest.<pid>, removed on exit). INI_CHECK is the loader's parser as a command
#        (tools/ini-check.cpp), STAGE_CHECK its stage checker (the loader's tools/civml-stage-check.cpp), DESCRIBE_DIR the descriptors `make check-sidecars` wrote;
#        `make selftest-stage` builds them. With no DLL given the manifest cases would run zero times, so that fails.
# Exit codes: 0 every case behaved as expected, 1 a case failed, 2 usage error.

set -u

[ $# -ge 1 ] || { echo "usage: selftest-stage.sh BUILT_DLL [BUILT_DLL ...]" >&2; exit 2; }
built=("$@")
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
[ -n "${INI_CHECK:-}" ] && [ -x "$INI_CHECK" ] || { [ -n "${INI_CHECK:-}" ] && [ -x "$root/$INI_CHECK" ]; } || { echo "selftest-stage: INI_CHECK must name the built ini-check command (make selftest-stage builds it)" >&2; exit 2; }
case $INI_CHECK in /*) ini_check=$INI_CHECK ;; *) ini_check="$root/$INI_CHECK" ;; esac
for v in STAGE_CHECK DESCRIBE_DIR; do
    [ -n "${!v:-}" ] || { echo "selftest-stage: $v must be set (make selftest-stage sets it)" >&2; exit 2; }
done
case $STAGE_CHECK in /*) stage_check=$STAGE_CHECK ;; *) stage_check="$root/$STAGE_CHECK" ;; esac
case $DESCRIBE_DIR in /*) describe=$DESCRIBE_DIR ;; *) describe="$root/$DESCRIBE_DIR" ;; esac
[ -x "$stage_check" ] && [ -d "$describe" ] || { echo "selftest-stage: the stage checker and the descriptor directory must exist" >&2; exit 2; }
work="$root/build/stage-selftest.$$"   # one directory per run: two runs at once (two `make check`) never share a fake repo
trap '[ ! -d "$work" ] || find "$work" -depth -delete' EXIT
fail=0
pass() { echo "PASS $*"; }
bad()  { echo "FAIL $*"; fail=1; }
st() {  # the script under test, in for-play mode, over the fake tree, with the real parser, stage checker and descriptors
    bash "$fake/tools/stage.sh" --for-play --ini-check "$ini_check" --stage-check "$stage_check" --describe-dir "$describe" "$@"
}

# The build directory's own scratch: emptied by moving nothing, only by removing what this script made.
[ ! -d "$work" ] || find "$work" -depth -delete
mkdir -p "$work"

# 1. Static: no process start and no outside writes in the staging script and the path guard.
#    Forbidden words: a launcher or the game by name; rm/mv/ln (nothing is deleted or moved);
#    sudo/eval/exec; tee or a redirect to a path that is not "$out".
words='(^|[^[:alnum:]_])(wine[a-z0-9]*|steam[a-z]*|proton|sudo|eval|exec|rm|mv|ln|dd|tee|nohup|setsid)([^[:alnum:]_]|$)'
guard_words='(^|[^[:alnum:]_])(sudo|eval|exec|rm|mv|ln|dd|tee|nohup|setsid)([^[:alnum:]_]|$)'
stage_sh="$root/tools/stage.sh"
lib_sh="$root/vendor/loader/tools/lib-stage.sh"
guard_sh="$root/vendor/loader/tools/lib-safepath.sh"
for f in "$stage_sh" "$lib_sh"; do
    if grep -nEi "$words" "$f" | grep -v '^[0-9]*:[[:space:]]*#' | grep -q .; then
        bad "${f##*/} contains a launcher, delete, move or exec word"
        grep -nEi "$words" "$f" | grep -v '^[0-9]*:[[:space:]]*#' >&2
    else
        pass "${f##*/} has no launcher, delete, move or exec word"
    fi
done
# The shared guard holds the Steam, Proton and Wine NAMES it refuses; it must still hold no delete, move,
# link or exec word.
if grep -nEi "$guard_words" "$guard_sh" | grep -v '^[0-9]*:[[:space:]]*#' | grep -q .; then
    bad "lib-safepath.sh contains a delete, move, link or exec word"
else
    pass "lib-safepath.sh has no delete, move, link or exec word"
fi
# every redirect target is $out, a file inside the `cd "$out"` subshell, /dev/null or a stream
# shellcheck disable=SC2016
allowed='^([0-9]?>&[12];?|[0-9]?>>? ?"\$out[/"].*|[0-9]?>>? ?/dev/null|> ?SHA256SUMS|> ?MANIFEST\.sha256)$'
for f in "$stage_sh" "$lib_sh"; do
    outside=$(grep -vE '^[[:space:]]*#' "$f" | grep -oE '[0-9]?>>?[[:space:]]*[^[:space:])]+' | grep -vE "$allowed" || true)
    if [ -n "$outside" ]; then
        bad "${f##*/} has a redirect outside \$out: $outside"
    else
        pass "${f##*/} redirects only into \$out"
    fi
done

# 2. A fake tree: the real script, the real path guard and the real manifest and default configuration,
#    with stand-in built files and strays that must never be staged.
fake="$work/repo"
mkdir -p "$fake/build" "$fake/tools" "$fake/vendor/loader/tools" "$fake/modules/other" "$fake/adapters/c2c"
cp "$root/tools/stage.sh" "$fake/tools/stage.sh"
cp "$root/vendor/loader/tools/lib-safepath.sh" "$fake/vendor/loader/tools/lib-safepath.sh"
cp "$root/vendor/loader/tools/lib-stage.sh" "$root/vendor/loader/tools/lib-stage-atomic.sh" "$fake/vendor/loader/tools/"
cp "$root/tools/check-no-oracle.py" "$fake/tools/check-no-oracle.py"
cp "$root/tools/check-no-automation.py" "$root/tools/stagelib.py" "$fake/tools/"
cp "$root/vendor/loader/tools/check-sidecars.py" "$root/vendor/loader/tools/check-pdb-requests.py" "$fake/vendor/loader/tools/"
# the sidecar check reads each module's own sources, module.mk and default section, the libraries it includes and the image directories
cp -R "$root/modules/minimap" "$fake/modules/minimap"
cp -R "$root/adapters/c2c/latitude" "$fake/adapters/c2c/latitude"
cp -R "$root/lib" "$root/signatures" "$fake/"
cp "$root/ENGINE_FIXES_VERSION" "$fake/ENGINE_FIXES_VERSION"   # the marker's version is read from the version source
# The fake tree holds two modules' stand-ins (the minimap and the C2C adapter, listed in the reverse of byte order of
# their section names), so its manifest is those modules' lines of the real manifest; the real manifest is checked
# against every built DLL in step 7 below, and merged whole in step 8.
grep -E 'minimap|c2c-latitude' "$root/tools/stage-manifest.txt" | grep -E '^(file|config|sidecar) ' | LC_ALL=C sort -r > "$fake/tools/stage-manifest.txt"
printf 'built module' > "$fake/build/minimap.dll"
printf 'built adapter' > "$fake/build/c2c-latitude.dll"
printf 'stray dll' > "$fake/build/other.dll"
printf 'stray text' > "$fake/build/notes.txt"
printf '[other]\nenabled=true\n' > "$fake/modules/other/other.ini"
printf 'source' > "$fake/modules/minimap/secret.cpp"

tree_digest() {  # a digest of every file and its content under $1, ignoring the directory $2
    (cd "$1" && find . -path "./$2" -prune -o -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
}
before=$(tree_digest "$fake" stage)
if st --out "$work/out-a" --allow-outside > "$work/a.txt" 2>&1; then
    n=$(find "$work/out-a" -type f | wc -l)
    if [ "$n" -eq 8 ] && cmp -s "$fake/build/minimap.dll" "$work/out-a/civ4ml/modules/minimap.dll" \
       && cmp -s "$fake/build/c2c-latitude.dll" "$work/out-a/civ4ml/modules/c2c-latitude.dll" && [ -f "$work/out-a/MANIFEST.sha256" ] \
       && cmp -s "$fake/modules/minimap/minimap.module.ini" "$work/out-a/civ4ml/modules/minimap.module.ini" && [ -f "$work/out-a/stage.ini" ]; then
        pass "stage writes the two DLLs with their two sidecars, one merged civ4ml.ini, the PDB request list of the adapter, stage.ini and MANIFEST.sha256, and nothing else"
    else
        bad "staging has unexpected content ($n files)"; find "$work/out-a" -type f
    fi
    # The manifest lists exactly the staged files, with their SHA-256 as sha256sum computes them.
    expect=$( (cd "$work/out-a" && printf '%s\0' ./civ4ml/civ4ml.ini ./civ4ml/modules/c2c-latitude.dll ./civ4ml/modules/c2c-latitude.module.ini ./civ4ml/modules/minimap.dll ./civ4ml/modules/minimap.module.ini ./stage.ini ./tools/pdb-requests/c2c-latitude.txt | xargs -0 sha256sum) )
    if [ "$(cat "$work/out-a/MANIFEST.sha256")" = "$expect" ] && (cd "$work/out-a" && sha256sum -c --quiet MANIFEST.sha256); then
        pass "MANIFEST.sha256 lists exactly the seven staged files (the merged civ4ml.ini and the marker included) with their SHA-256, and verifies"
    else
        bad "MANIFEST.sha256 is not the exact list of staged files"; cat "$work/out-a/MANIFEST.sha256"
    fi
    # The merge: both sections, once each, in byte order of their names although the manifest lists them the other way
    # round, each source's text whole, and the result accepted by the loader's own parser.
    merged_ini="$work/out-a/civ4ml/civ4ml.ini"
    secs=$(grep -E '^\[' "$merged_ini" | tr '\n' ' ')
    if [ "$secs" = "[c2c-latitude] [minimap] " ] \
       && grep -qF "$(grep -E '^enabled=' "$fake/modules/minimap/minimap.ini")" "$merged_ini" \
       && grep -qF "$(grep -E '^divider=' "$fake/modules/minimap/minimap.ini")" "$merged_ini" \
       && grep -qF "$(grep -E '^enabled=' "$fake/adapters/c2c/latitude/c2c-latitude.ini")" "$merged_ini" \
       && [ "$(sed -n '/^\[minimap\]/,$p' "$fake/modules/minimap/minimap.ini" | wc -l)" -eq "$(sed -n '/^\[minimap\]/,$p' "$merged_ini" | wc -l)" ]; then
        pass "the sections of two modules are merged into one civ4ml.ini, once each, sorted by name, each source whole"
    else
        bad "the merged civ4ml.ini is wrong ($secs)"; cat "$merged_ini"
    fi
    if [ "$("$ini_check" "$merged_ini" | tr '\n' ' ')" = "module c2c-latitude module minimap " ]; then
        pass "the loader's parser accepts the merged civ4ml.ini and sees exactly the two modules"
    else
        bad "the loader's parser does not read the merged civ4ml.ini as two modules"
    fi
    LC_ALL=C sort "$fake/tools/stage-manifest.txt" > "$work/fwd.txt"
    if st --manifest "$work/fwd.txt" --out "$work/out-fwd" --allow-outside > "$work/fwd-out.txt" 2>&1 \
       && cmp -s "$work/out-fwd/civ4ml/civ4ml.ini" "$merged_ini"; then
        pass "the merged civ4ml.ini is the same whichever order the manifest lists the sources in"
    else
        bad "the merged civ4ml.ini depends on the manifest order"; cat "$work/fwd-out.txt"
    fi
    if [ ! -e "$work/out-a/build/other.dll" ] && [ -z "$(find "$work/out-a" -name 'other*' -o -name 'notes*' -o -name '*.cpp')" ]; then
        pass "a stray built DLL, a stray text file and a source file in the tree are not staged"
    else
        bad "a file the manifest does not name was staged"
    fi
else
    bad "staging failed"; cat "$work/a.txt"
fi
if [ "$(tree_digest "$fake" stage)" = "$before" ]; then
    pass "staging changed no file of the tree it read (it installs and modifies nothing)"
else
    bad "staging changed a file outside its output"
fi

# 3. A missing required file: non-zero, the file named, and nothing created.
mv "$fake/build/minimap.dll" "$fake/build/minimap.dll.away"
if st --out "$work/out-missing" --allow-outside > "$work/m.txt" 2>&1; then
    bad "a missing build/minimap.dll did not fail"
elif grep -q 'MISSING required file: build/minimap.dll' "$work/m.txt" && [ ! -e "$work/out-missing" ]; then
    pass "a missing built file exits non-zero, names the file and creates nothing"
else
    bad "missing-file failure was not clean"; cat "$work/m.txt"
fi
mv "$fake/build/minimap.dll.away" "$fake/build/minimap.dll"
# a source that is a symlink is not a built file
mv "$fake/build/minimap.dll" "$fake/build/real.dll.away"
ln -s "$fake/build/real.dll.away" "$fake/build/minimap.dll"
if st --out "$work/out-link" --allow-outside > "$work/l.txt" 2>&1; then
    bad "a symlink as a built file was staged"
elif grep -q 'MISSING required file: build/minimap.dll' "$work/l.txt" && [ ! -e "$work/out-link" ]; then
    pass "a symlink is not a built file: refused, nothing created"
else
    bad "symlink refusal was not clean"; cat "$work/l.txt"
fi
rm -f "$fake/build/minimap.dll"
mv "$fake/build/real.dll.away" "$fake/build/minimap.dll"

# 3b. A DLL that holds the test-build oracle is never staged (M1 of the wiring review): the oracle's marker string in
#     a built DLL makes staging fail with the reason, and nothing is created. The clean DLL stages again after.
mv "$fake/build/minimap.dll" "$fake/build/minimap.dll.clean"
printf 'built module with CIV4CEF-TEST-ORACLE inside' > "$fake/build/minimap.dll"
if st --out "$work/out-oracle" --allow-outside > "$work/or.txt" 2>&1; then
    bad "a DLL holding the oracle was staged"
elif grep -q 'holds the test-build oracle' "$work/or.txt" && [ ! -e "$work/out-oracle" ]; then
    pass "a DLL that holds the test-build oracle is refused by name, and nothing is created"
else
    bad "the oracle refusal was not clean"; cat "$work/or.txt"
fi
# the same marker as UTF-16 text is refused too
printf 'C\0I\0V\0004\0C\0E\0F\0-\0T\0E\0S\0T\0-\0O\0R\0A\0C\0L\0E\0' > "$fake/build/minimap.dll"
if st --out "$work/out-oracle16" --allow-outside > "$work/or16.txt" 2>&1; then
    bad "a DLL holding the oracle marker as UTF-16 was staged"
else
    pass "the oracle marker as UTF-16 text is refused as well"
fi
rm -f "$fake/build/minimap.dll"
mv "$fake/build/minimap.dll.clean" "$fake/build/minimap.dll"

# 3c. A DLL that holds the automation marker is never staged either, as ASCII or UTF-16, and nothing is created.
mv "$fake/build/minimap.dll" "$fake/build/minimap.dll.clean"
printf 'built module with CIV4CEF-TEST-AUTOMATION inside' > "$fake/build/minimap.dll"
if st --out "$work/out-auto" --allow-outside > "$work/au.txt" 2>&1; then
    bad "a DLL holding the automation marker was staged"
elif grep -q 'holds the automation marker' "$work/au.txt" && [ ! -e "$work/out-auto" ]; then
    pass "a DLL that holds the automation marker is refused by name, and nothing is created"
else
    bad "the automation refusal was not clean"; cat "$work/au.txt"
fi
printf 'C\0I\0V\0004\0C\0E\0F\0-\0T\0E\0S\0T\0-\0A\0U\0T\0O\0M\0A\0T\0I\0O\0N\0' > "$fake/build/minimap.dll"
if st --out "$work/out-auto16" --allow-outside > "$work/au16.txt" 2>&1; then
    bad "a DLL holding the automation marker as UTF-16 was staged"
else
    pass "the automation marker as UTF-16 text is refused as well"
fi
rm -f "$fake/build/minimap.dll"
mv "$fake/build/minimap.dll.clean" "$fake/build/minimap.dll"

# 4. Only a built DLL directly under build/ and a module's own .ini may be staged: anything else in a
#    manifest is refused with exit 2 and nothing is created.
refuse_manifest() {  # refuse_manifest DESCRIPTION MANIFEST_LINE...
    local what=$1 rc=0
    shift
    printf '%s\n' "$@" > "$work/evil.txt"
    st --out "$work/out-evil" --allow-outside --manifest "$work/evil.txt" > "$work/e.txt" 2>&1 || rc=$?
    if [ "$rc" -eq 2 ] && [ ! -e "$work/out-evil" ]; then
        pass "a manifest with $what is rejected and creates nothing"
    else
        bad "a manifest with $what was not rejected (exit $rc)"; cat "$work/e.txt"
    fi
}
refuse_manifest "a stray text file under build/" 'file build/notes.txt notes.txt'
refuse_manifest "a source file of a module" 'file modules/minimap/secret.cpp secret.cpp'
refuse_manifest "a DLL in a subdirectory of build/" 'file build/selftest/good.dll good.dll'
refuse_manifest "an .ini deeper than a module's directory" 'config modules/minimap/sub/x.ini civ4ml/civ4ml.ini'
refuse_manifest "an .ini on a file line (a configuration is a config line)" 'file modules/minimap/minimap.ini civ4ml/civ4ml.ini'
refuse_manifest "a DLL on a config line" 'config build/minimap.dll civ4ml/civ4ml.ini'
refuse_manifest "config lines with two destinations" 'config modules/minimap/minimap.ini a.ini' 'config adapters/c2c/latitude/c2c-latitude.ini b.ini'
refuse_manifest "the same config source twice" 'config modules/minimap/minimap.ini civ4ml/civ4ml.ini' 'config modules/minimap/minimap.ini civ4ml/civ4ml.ini'
refuse_manifest "a config destination that a file line also names" 'file build/minimap.dll civ4ml/civ4ml.ini' 'config modules/minimap/minimap.ini civ4ml/civ4ml.ini'
refuse_manifest "a source outside the allowed places" 'file tools/stage.sh stage.sh'
refuse_manifest "a source that climbs out with .." 'file build/../../x.dll x.dll'
refuse_manifest "a game file as the source" 'file /games/Civ4BeyondSword.exe Civ4BeyondSword.exe'
refuse_manifest "a destination that climbs out with .." 'file build/minimap.dll ../minimap.dll'
refuse_manifest "an absolute destination" 'file build/minimap.dll /minimap.dll'
refuse_manifest "an unknown kind" 'glob build/minimap.dll minimap.dll'
refuse_manifest "a line with an extra field" 'file build/minimap.dll minimap.dll extra'
refuse_manifest "the same destination twice" 'file build/minimap.dll x.dll' 'file build/other.dll x.dll'
refuse_manifest "no file at all" '# nothing'

# 4b. The merged configuration: a duplicate section, a section not named for its file or module, two sections in one
#     file, a value the loader's parser rejects, a missing .ini and a missing parser command each fail, with the reason
#     named and nothing created. Exit 1 for a file's content or absence, 2 for a usage fault.
mkdir -p "$fake/adapters/dup/x" "$fake/modules/badname" "$fake/modules/twosec" "$fake/modules/badval"
printf '[minimap]\nenabled=true\n' > "$fake/adapters/dup/x/minimap.ini"
printf '[wrong]\nenabled=true\n' > "$fake/modules/badname/badname.ini"
printf '[twosec]\nenabled=true\n[extra]\nenabled=true\n' > "$fake/modules/twosec/twosec.ini"
printf '[badval]\nenabled=maybe\n' > "$fake/modules/badval/badval.ini"
printf 'built' > "$fake/build/badname.dll"; printf 'built' > "$fake/build/twosec.dll"; printf 'built' > "$fake/build/badval.dll"
refuse_config() {  # refuse_config DESCRIPTION EXPECTED_TEXT EXPECTED_EXIT MANIFEST_LINE...
    local what=$1 text=$2 want=$3 rc=0
    shift 3
    printf '%s\n' "$@" > "$work/cfg.txt"
    st --out "$work/out-cfg" --allow-outside --manifest "$work/cfg.txt" > "$work/c.txt" 2>&1 || rc=$?
    if [ "$rc" -eq "$want" ] && grep -qF "$text" "$work/c.txt" && [ ! -e "$work/out-cfg" ]; then
        pass "$what fails (exit $rc), names the reason and creates nothing"
    else
        bad "$what did not fail cleanly (exit $rc, wanted $want)"; cat "$work/c.txt"
    fi
}
for m in badname twosec badval; do printf '' > "$fake/modules/$m/$m.module.ini"; done   # the sidecars of the fake modules: present, never read (the merge fails first)
base_lines=('file build/minimap.dll civ4ml/modules/minimap.dll' 'sidecar modules/minimap/minimap.module.ini civ4ml/modules/minimap.module.ini' 'config modules/minimap/minimap.ini civ4ml/civ4ml.ini')
refuse_config "a duplicate section" 'duplicate section [minimap]' 1 "${base_lines[@]}" 'config adapters/dup/x/minimap.ini civ4ml/civ4ml.ini'
refuse_config "a section not named for its file" 'its section must be exactly [badname]' 1 "${base_lines[@]}" 'file build/badname.dll civ4ml/modules/badname.dll' 'sidecar modules/badname/badname.module.ini civ4ml/modules/badname.module.ini' 'config modules/badname/badname.ini civ4ml/civ4ml.ini'
refuse_config "two sections in one source" 'exactly one section header, found 2' 1 "${base_lines[@]}" 'file build/twosec.dll civ4ml/modules/twosec.dll' 'sidecar modules/twosec/twosec.module.ini civ4ml/modules/twosec.module.ini' 'config modules/twosec/twosec.ini civ4ml/civ4ml.ini'
refuse_config "a section for a module the manifest does not stage" 'names no module the manifest stages' 1 "${base_lines[@]}" 'config adapters/c2c/latitude/c2c-latitude.ini civ4ml/civ4ml.ini'
refuse_config "a value the loader's parser rejects" 'rejected by the loader'"'"'s parser: ini-check: rejected: reason=bad-module-enabled' 1 "${base_lines[@]}" 'file build/badval.dll civ4ml/modules/badval.dll' 'sidecar modules/badval/badval.module.ini civ4ml/modules/badval.module.ini' 'config modules/badval/badval.ini civ4ml/civ4ml.ini'
refuse_config "a missing .ini" 'MISSING required file: modules/gone/gone.ini' 1 "${base_lines[@]}" 'config modules/gone/gone.ini civ4ml/civ4ml.ini'
rc=0
bash "$fake/tools/stage.sh" --for-play --stage-check "$stage_check" --describe-dir "$describe" --out "$work/out-cfg" --allow-outside > "$work/c.txt" 2>&1 || rc=$?
if [ "$rc" -eq 2 ] && grep -q 'needs --ini-check' "$work/c.txt" && [ ! -e "$work/out-cfg" ]; then
    pass "config lines with no parser command fail (exit 2) and create nothing"
else
    bad "a missing --ini-check was not refused (exit $rc)"; cat "$work/c.txt"
fi

# 5. A target inside a game folder, or a non-empty target, is refused, and a file already there is untouched.
mkdir -p "$work/gamefolder"
printf 'x' > "$work/gamefolder/Civ4BeyondSword.exe"
if st --out "$work/gamefolder/stage" --allow-outside > "$work/g.txt" 2>&1; then
    bad "staging into a game folder was accepted"
else
    pass "staging into a folder holding the game exe is refused"
fi
mkdir -p "$work/occupied"
printf 'not written by stage' > "$work/occupied/minimap.dll"
mkdir -p "$work/occupied/civ4ml/modules"
printf 'owner file' > "$work/occupied/civ4ml/modules/minimap.dll"
if st --out "$work/occupied" --allow-outside > "$work/o.txt" 2>&1; then
    bad "staging into a directory holding a file it did not write was accepted"
elif [ "$(cat "$work/occupied/civ4ml/modules/minimap.dll")" = "owner file" ] && [ ! -e "$work/occupied/MANIFEST.sha256" ]; then
    pass "a directory that already holds files is refused and the file in it is untouched"
else
    bad "refusal of an occupied directory changed it"
fi
# A stage of this producer and kind is refreshed in place (HOST-007 item 4): the second run replaces the first atomically. Another change to
# the sources in between shows in the result, and the refresh leaves no temporary directory. (The other occupants: tools/lib-selftest-refresh.sh.)
printf 'built module, changed' > "$fake/build/minimap.dll"
if st --out "$work/out-a" --allow-outside > "$work/n.txt" 2>&1 && grep -q 'refreshed in place' "$work/n.txt" \
   && cmp -s "$fake/build/minimap.dll" "$work/out-a/civ4ml/modules/minimap.dll" && (cd "$work/out-a" && sha256sum -c --quiet MANIFEST.sha256) \
   && [ "$(find "$work" -maxdepth 1 -name '.*.tmp.*' -o -maxdepth 1 -name '.*.old.*' | grep -c .)" = 0 ]; then
    pass "staging into the stage it staged before replaces it in place (the new DLL is in, the manifest verifies, no temporary directory is left)"
else
    bad "staging into a stage of its own producer and kind was not refreshed"; cat "$work/n.txt"
fi
printf 'built module' > "$fake/build/minimap.dll"
printf 'a file' > "$work/afile"
if st --out "$work/afile" --allow-outside > "$work/f.txt" 2>&1; then
    bad "staging onto a plain file was accepted"
elif [ "$(cat "$work/afile")" = "a file" ]; then
    pass "an output path that is a plain file is refused and left alone"
else
    bad "a plain file was changed"
fi
mkdir -p "$work/empty-ok"
if st --out "$work/empty-ok" --allow-outside > "$work/e2.txt" 2>&1 && [ -f "$work/empty-ok/MANIFEST.sha256" ]; then
    pass "an existing empty directory is accepted"
else
    bad "an empty directory was refused"; cat "$work/e2.txt"
fi

# 6. Every way of naming a Steam, Proton, Wine or game location is refused after the path is resolved,
#    and nothing is created there. Fake trees only.
refuse_stage() {  # refuse_stage DESCRIPTION CWD OUT [EXTRA_ARG] [MUST_NOT_EXIST_DIR]
    local what=$1 cwd=$2 target=$3 extra=${4:-} probe=${5:-}
    local rc=0
    ( cd "$cwd" && st --out "$target" ${extra:+"$extra"} > "$work/r.txt" 2>&1 ) || rc=$?
    if [ "$rc" -ne 1 ] || ! grep -q 'refused' "$work/r.txt"; then
        bad "$what was not refused (exit $rc)"; cat "$work/r.txt"
    elif [ -n "$probe" ] && [ -e "$probe" ]; then
        bad "$what was refused but $probe was created"
    else
        pass "$what is refused and creates nothing"
    fi
}
steam="$work/SteamRoot"
mkdir -p "$steam/steamapps/common/Civ4Game" "$steam/steamapps/compatdata/8800/pfx" "$work/home/.wine/drive_c" "$work/safe"
printf 'x' > "$steam/steamapps/common/Civ4Game/Civ4BeyondSword.exe"
ln -s "$steam/steamapps/common" "$work/link-to-steamapps"
ln -s "$work/gamefolder" "$work/link-to-game"
mkdir -p "$work/gog" "$work/epic/.egstore" "$work/steamgame"
printf 'x' > "$work/gog/goggame-1234.info"
printf 'x' > "$work/steamgame/steam_appid.txt"
refuse_stage "an absolute path in a Steam library" "$work" "$steam/steamapps/common/new" --allow-outside "$steam/steamapps/common/new"
refuse_stage "a compatdata prefix path" "$work" "$steam/steamapps/compatdata/8800/pfx/stage" --allow-outside "$steam/steamapps/compatdata/8800/pfx/stage"
refuse_stage "a RELATIVE path into steamapps" "$steam" "steamapps/common/new" --allow-outside "$steam/steamapps/common/new"
refuse_stage "a relative path with .. into steamapps" "$work/safe" "../SteamRoot/steamapps/common/new" --allow-outside "$steam/steamapps/common/new"
refuse_stage "an absolute path through a symlink into steamapps" "$work" "$work/link-to-steamapps/new" --allow-outside "$steam/steamapps/common/new"
refuse_stage "a path with .. segments that lands in steamapps" "$work" "$work/safe/../SteamRoot/steamapps/new" --allow-outside "$steam/steamapps/new"
refuse_stage "a Wine prefix (.wine/drive_c)" "$work" "$work/home/.wine/drive_c/stage" --allow-outside "$work/home/.wine/drive_c/stage"
refuse_stage "a symlink into a folder holding the game exe" "$work" "$work/link-to-game/stage" --allow-outside "$work/gamefolder/stage"
refuse_stage "a relative path inside the game folder" "$work/gamefolder" "stage2" --allow-outside "$work/gamefolder/stage2"
refuse_stage "a folder with a GOG marker" "$work" "$work/gog/stage" --allow-outside "$work/gog/stage"
refuse_stage "a folder with a Steam appid marker" "$work" "$work/steamgame/stage" --allow-outside "$work/steamgame/stage"
refuse_stage "a folder with an Epic marker" "$work" "$work/epic/stage" --allow-outside "$work/epic/stage"
refuse_stage "a Steam path spelled in other case" "$work" "$work/safe/STEAMAPPS/Common/x" --allow-outside "$work/safe/STEAMAPPS"
refuse_stage "a destination outside the repository, no opt-in" "$work" "$work/safe/plain" "" "$work/safe/plain"
if st --out "$fake/stage/inside" > "$work/in.txt" 2>&1 && [ -f "$fake/stage/inside/MANIFEST.sha256" ]; then
    pass "a destination inside the repository needs no opt-in"
else
    bad "a plain destination inside the repository was refused"; cat "$work/in.txt"
fi

# 6b. Fail clean (vendor/loader/tools/lib-stage-atomic.sh): a failure found after the files were copied leaves no stage directory and
#     no temporary one, and an existing empty target stays empty. The late failure is a stand-in for the loader's parser that accepts
#     the merged text on standard input (the check made before anything is created) and refuses the written file.
cat > "$work/late-ini-check" <<EOS
#!/bin/sh
if [ "\$1" = "-" ]; then exec "$ini_check" -; fi
echo "late-ini-check: refused" >&2
exit 1
EOS
chmod +x "$work/late-ini-check"
tmp_count() { find "$1" -maxdepth 1 -name '.*.tmp.*' | grep -c . || true; }
rc=0; bash "$fake/tools/stage.sh" --for-play --stage-check "$stage_check" --describe-dir "$describe" --ini-check "$work/late-ini-check" --out "$work/late-out" --allow-outside > "$work/late1.txt" 2>&1 || rc=$?
if [ "$rc" -ne 0 ] && [ ! -e "$work/late-out" ] && [ "$(tmp_count "$work")" = 0 ]; then
    pass "a failure after the files were copied leaves no stage directory and no temporary directory"
else
    bad "a late failure left a stage or a temporary directory (exit $rc)"; cat "$work/late1.txt"
fi
mkdir "$work/late-empty"
rc=0; bash "$fake/tools/stage.sh" --for-play --stage-check "$stage_check" --describe-dir "$describe" --ini-check "$work/late-ini-check" --out "$work/late-empty" --allow-outside > "$work/late2.txt" 2>&1 || rc=$?
if [ "$rc" -ne 0 ] && [ -d "$work/late-empty" ] && [ -z "$(ls -A "$work/late-empty")" ] && [ "$(tmp_count "$work")" = 0 ]; then
    pass "a failed stage into an existing empty directory leaves it empty"
else
    bad "a failed stage changed an empty target (exit $rc)"; cat "$work/late2.txt"
fi
# and the successful stage into an existing empty directory takes its place
mkdir "$work/ok-empty"
if st --out "$work/ok-empty" --allow-outside > "$work/ok2.txt" 2>&1 && [ -f "$work/ok-empty/MANIFEST.sha256" ] && [ "$(tmp_count "$work")" = 0 ]; then
    pass "a stage into an existing empty directory is moved into place, with no temporary directory left"
else
    bad "a stage into an existing empty directory failed"; cat "$work/ok2.txt"
fi

# and a failed refresh leaves the stage it was about to replace exactly as it was (the new stage is built beside it and only moved in after every check)
digest_of() { (cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum); }
before_refresh=$(digest_of "$work/out-a")
rc=0; bash "$fake/tools/stage.sh" --for-play --stage-check "$stage_check" --describe-dir "$describe" --ini-check "$work/late-ini-check" --out "$work/out-a" --allow-outside > "$work/late3.txt" 2>&1 || rc=$?
if [ "$rc" -ne 0 ] && [ "$(digest_of "$work/out-a")" = "$before_refresh" ] && [ "$(tmp_count "$work")" = 0 ]; then
    pass "a refresh that fails after the files were copied leaves the old stage exactly as it was, and no temporary directory"
else
    bad "a failed refresh changed the old stage (exit $rc)"; cat "$work/late3.txt"
fi

# 6b. The PDB request list follows the sidecar's `pdb-map` need: it is required with the need, linted, and refused without it.
list="$fake/adapters/c2c/latitude/c2c-latitude.pdb-requests.txt"
fake_side="$fake/adapters/c2c/latitude/c2c-latitude.module.ini"
cp "$list" "$work/list.clean"
refuse_requests() {  # refuse_requests DESCRIPTION EXPECT_TEXT: the planted fault is in the fake tree; exit 1 and nothing created
    local out="$work/req-$RANDOM" rc=0
    st --out "$out" --allow-outside > "$work/req.txt" 2>&1 || rc=$?
    if [ "$rc" -eq 1 ] && [ ! -e "$out" ] && grep -qF -- "$2" "$work/req.txt"; then
        pass "$1 is refused (exit 1) and nothing is created"
    else
        bad "$1: exit $rc, created=$([ -e "$out" ] && echo yes || echo no), expected text '$2'"; cat "$work/req.txt"
    fi
}
rm -f "$list"
refuse_requests "a module that needs a PDB map and has no request list" 'MISSING required file: adapters/c2c/latitude/c2c-latitude.pdb-requests.txt'
printf 'two words\n' > "$list"
refuse_requests "a request list the kit's lint rejects" 'fails the request-list lint'
cp "$work/list.clean" "$list"
cp "$fake_side" "$work/side.clean"
sed -i 's/,pdb-map,/,/' "$fake_side"
refuse_requests "a request list of a module whose sidecar has no pdb-map need" 'has no pdb-map need'
cp "$work/side.clean" "$fake_side"

# 7. The real manifest against the real build: a built DLL with no line, or a line for a DLL the build no
#    longer makes, is a failure (the same two-way check as the size budget).
real_manifest="$root/tools/stage-manifest.txt"
names=" "
for dll in "${built[@]}"; do
    name=${dll##*/}
    names="$names$name "
    if grep -Eq "^file build/$name civ4ml/modules/$name\$" "$real_manifest"; then
        pass "the manifest stages $name as civ4ml/modules/$name"
    else
        bad "the manifest has no line staging build/$name as civ4ml/modules/$name"
    fi
done
while read -r kind src dest; do
    case ${kind:-} in ''|'#'*) continue ;; esac
    case $src in
        build/*.dll)
            case $names in
                *" ${src#build/} "*) ;;
                *) bad "stale manifest line: $src is not a module DLL of this build" ;;
            esac ;;
        modules/*/*.ini|adapters/*/*/*.ini)
            [ -f "$root/$src" ] || bad "the manifest names $src, which does not exist" ;;
    esac
done < "$real_manifest"
# every built DLL has a config line too: its default section is staged, named for the module
for dll in "${built[@]}"; do
    name=${dll##*/}; name=${name%.dll}
    if grep -Eq "^config (modules|adapters)/.*/$name\.ini civ4ml/civ4ml\.ini\$" "$real_manifest"; then
        pass "the manifest merges the default section of $name into civ4ml/civ4ml.ini"
    else
        bad "the manifest has no config line merging $name.ini into civ4ml/civ4ml.ini"
    fi
done

# 8. The real manifest, the real sidecars and the real default sections, staged whole (stand-in DLLs): one civ4ml.ini with one section for
#    every built module, accepted by the loader's parser, and every sidecar agreeing with its descriptor. The sections' contents are not judged here.
real="$work/real"
mkdir -p "$real/build" "$real/tools" "$real/vendor/loader/tools"
cp "$root/tools/stage.sh" "$real/tools/stage.sh"
cp "$root/tools/check-no-oracle.py" "$root/tools/check-no-automation.py" "$root/tools/stagelib.py" "$real/tools/"
cp "$root/vendor/loader/tools/check-sidecars.py" "$root/vendor/loader/tools/check-pdb-requests.py" "$real/vendor/loader/tools/"
cp -R "$root/modules" "$root/adapters" "$root/lib" "$root/signatures" "$real/"
cp "$root/ENGINE_FIXES_VERSION" "$real/ENGINE_FIXES_VERSION"
cp "$root/vendor/loader/tools/lib-safepath.sh" "$root/vendor/loader/tools/lib-stage.sh" "$root/vendor/loader/tools/lib-stage-atomic.sh" "$real/vendor/loader/tools/"
cp "$real_manifest" "$real/tools/stage-manifest.txt"
while read -r kind src dest; do
    case ${kind:-} in
        file) printf 'stand-in' > "$real/$src" ;;
    esac
done < "$real_manifest"
if bash "$real/tools/stage.sh" --for-play --ini-check "$ini_check" --stage-check "$stage_check" --describe-dir "$describe" --out "$work/out-real" --allow-outside > "$work/real.txt" 2>&1; then
    nsec=$(grep -c '^\[' "$work/out-real/civ4ml/civ4ml.ini")
    nmod=$("$ini_check" "$work/out-real/civ4ml/civ4ml.ini" | grep -c '^module ')
    if [ "$nsec" -eq "${#built[@]}" ] && [ "$nmod" -eq "${#built[@]}" ]; then
        pass "the real manifest merges ${#built[@]} default section(s) into one civ4ml.ini the loader's parser reads"
    else
        bad "the real merged civ4ml.ini has $nsec section(s) and the parser reads $nmod module(s), expected ${#built[@]}"
    fi
else
    bad "the real manifest and default sections did not stage"; cat "$work/real.txt"
fi
echo "checked every line of $(basename "$real_manifest") against the ${#built[@]} module DLL(s) of the build"

if [ $fail -eq 0 ]; then echo "selftest-stage: all cases behaved as expected"; exit 0; fi
echo "selftest-stage: FAILED"; exit 1
