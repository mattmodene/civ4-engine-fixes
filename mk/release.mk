# mk/release.mk
#
# Purpose: `make release` (CEF-005 items 5, 6 and 30): the two archives of a release, from one commit and one version source
#          (the ENGINE_FIXES_VERSION file), written into RELEASE_OUT (default dist/release, git-ignored) and nothing else. It publishes
#          nothing and installs nothing; a release is made public only by the owner, by hand.
#            civ4-engine-fixes-<ver>.zip                 the fixes bundle: the for-play stage `make stage-play` writes, LICENSE, README.md
#            civ4-engine-fixes-<ver>-dev-automation.zip  the developer package: the developer stage, README-DEV.md, LICENSE
#          The developer stage is written here by `make stage-automation` (into RELEASE_OUT/work/dev-stage) and checked by
#          `check-automation-package`; the bundle stage is written here by `make stage-play` (into RELEASE_OUT/work/bundle-stage,
#          CEF-004 item 3, CEF-005 item 30), so the bundle is built from the stage-play output and no stage is handed in. Both work
#          directories are emptied first, so a second release into one RELEASE_OUT starts clean. The target then runs
#          `check-no-automation` over the bundle archive and tools/release.py's cross-checks over both archives, and fails if either
#          holds the other's stage. A tree with uncommitted changes is refused unless ALLOW_DIRTY=1, because the archives must
#          come from one commit; the commit and the tree's state are written to release-info.txt (not into an archive).
#          `make selftest-release` (part of `make selftest-automation-gate`) plants each fault in a scratch release.
# Authors: Matt Modene (@mattmodene)

.PHONY: release release-check-out selftest-release

# RELEASE_OUT (default dist/release) is defined in mk/automation.mk, whose gate also reads the default bundle archive there.
RELEASE_WORK = $(RELEASE_OUT)/work

# A second release into a RELEASE_OUT that holds the first's files is refused before anything is built (tools/release.py overwrites
# nothing); the work stages in RELEASE_OUT/work are not output and are emptied.
release-check-out:
	python3 -I -B tools/release.py --check-out "$(RELEASE_OUT)"

# A release needs the full gate's build-time checks first (build, gates: check-no-automation among them) and the module's own
# build. Extra variables: ALLOW_OUTSIDE=1 (RELEASE_OUT outside the repository; it reaches the two work-stage sub-makes only when the
# command line gives it, make's own inheritance of command-line variables, so a RELEASE_OUT outside the repository is refused by the
# stage target's path check without it), ALLOW_DIRTY=1. The interim BUNDLE_STAGE input of the
# first build is gone (the bundle is the stage-play output); a command line that still gives one is refused, not ignored.
release: refuse-build-override refuse-test-build release-check-out build gates build-automation check-sidecars
	@if [ -n "$(BUNDLE_STAGE)" ]; then \
	    echo "release: BUNDLE_STAGE is no longer an input: the bundle is built from make stage-play (CEF-005 item 30)" >&2; exit 2; fi
	@if [ -n "$$(git status --porcelain)" ] && [ "$(ALLOW_DIRTY)" != 1 ]; then \
	    echo "release: refused: the tree has uncommitted changes, so the archives would not come from one commit (ALLOW_DIRTY=1 for a trial build)" >&2; exit 1; fi
	@for d in dev-stage bundle-stage; do if [ -d "$(RELEASE_WORK)/$$d" ]; then find "$(RELEASE_WORK)/$$d" -depth -delete; fi; done
	$(MAKE) --no-print-directory stage-play OUT="$(RELEASE_WORK)/bundle-stage"
	$(MAKE) --no-print-directory stage-automation OUT="$(RELEASE_WORK)/dev-stage"
	$(MAKE) --no-print-directory check-automation-package STAGE="$(RELEASE_WORK)/dev-stage"
	python3 -I -B tools/release.py --out "$(RELEASE_OUT)" --bundle-stage "$(RELEASE_WORK)/bundle-stage" --dev-stage "$(RELEASE_WORK)/dev-stage" \
	    --license LICENSE --readme README.md --readme-dev README-DEV.md --commit "$$(git rev-parse HEAD)" \
	    $$([ -n "$$(git status --porcelain)" ] && echo --dirty)
	python3 -I -B $(CHECK_NO_AUTOMATION) "$(RELEASE_OUT)"/civ4-engine-fixes-$$(python3 -I -B tools/release.py --print-version).zip

# The cross-checks and the version source, planted in a scratch directory from the module's real developer stage (written
# here, in a scratch of the running make's own: mk/automation-package.mk) and a synthetic for-play stage.
selftest-release: selftest-automation-package
	@rm -rf $(AUTOMATION_SCRATCH)/release
	bash tools/stage-automation.sh --ini-check $(INI_CHECK) --stage-check $(STAGE_CHECK) --out $(AUTOMATION_SCRATCH)/release/stage > /dev/null
	python3 -I -B tests/tools/test_release.py $(AUTOMATION_SCRATCH)/release/plants $(AUTOMATION_SCRATCH)/release/stage ENGINE_FIXES_VERSION
	@rm -rf $(AUTOMATION_SCRATCH)/release; rmdir --ignore-fail-on-non-empty $(AUTOMATION_SCRATCH)
