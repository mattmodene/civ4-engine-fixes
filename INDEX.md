# civ4-engine-fixes Index

**Purpose**: Project root index for civ4-engine-fixes. Lists direct children only.
**Last Updated**: 2026-12-13
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[README.md](./README.md)** - What the project is, its alpha status, the layout and where to read more
- **[CHANGELOG.md](./CHANGELOG.md)** - Release history (Keep a Changelog, Semantic Versioning)
- **[CONTRIBUTING.md](./CONTRIBUTING.md)** - What is welcome (issues, discussions, validation reports) and why pull requests are not accepted
- **[AGENTS.md](./AGENTS.md)** - Instructions for coding agents working in a fork or local checkout
- **[CLAUDE.md](./CLAUDE.md)** - Claude Code entry point; imports AGENTS.md
- **[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md)** - Contributor Covenant 2.1
- **[SECURITY.md](./SECURITY.md)** - What is injected into the game, what is trusted, the developer package's threat model, and how to report a vulnerability
- **[README-DEV.md](./README-DEV.md)** - The optional developer package (agent automation): not for ordinary play, what it needs, the order of control, how to verify the download; shipped inside the developer archive
- **[ENGINE_FIXES_VERSION](./ENGINE_FIXES_VERSION)** - The one version source: one SemVer line, read by `stage.ini`'s `producer_version`, both release archives' names and the package check (`tools/stagelib.py`)
- **[LICENSE](./LICENSE)** - MIT license
- **[.standards-config.json](./.standards-config.json)** - Stele validator configuration and recorded standards deviations
- **[Makefile](./Makefile)** - The command surface: `make check` is the full gate (vendored-file verification, the build, the import, size, export, constructor and include gates, the native tests, the staging self-test, the signature checks, the compile-in signature table and the no-bytes gate, each with its negative controls)
- **[.gitignore](./.gitignore)** - Ignored paths, including dumps, binaries, PDB maps and raw signatures
- **[.gitattributes](./.gitattributes)** - Line-ending and binary rules

## Subdirectories

### [docs/](./docs/INDEX.md)
Documentation beyond the README, including the architecture decision records.

**View details**: See [docs/INDEX.md](./docs/INDEX.md)

### [harness/](./harness/INDEX.md)
The agent test harness (`harness/civ4-test`): a civ4ml-manager client that applies a test profile for a run (it installs nothing itself), launches the game, collects logs and restores the previous profile; configured by option, environment or the git-ignored `local.ini`.

**View details**: See [harness/INDEX.md](./harness/INDEX.md)

### [mk/](./mk/INDEX.md)
This repository's make fragments, included by the Makefile after the loader's vendored `common.mk`.

**View details**: See [mk/INDEX.md](./mk/INDEX.md)

### [adapters/](./adapters/INDEX.md)
Per-mod adapters (CEF-003): the latitude adapters for Caveman2Cosmos and stock Beyond the Sword.

**View details**: See [adapters/INDEX.md](./adapters/INDEX.md)

### [modules/](./modules/INDEX.md)
The mod-agnostic fix modules, one DLL per fix: today `minimap` (the loadable shell, the texture size policy, the lightmap core and cache, and the reading of the engine inputs).

**View details**: See [modules/INDEX.md](./modules/INDEX.md)

### [lib/](./lib/INDEX.md)
Code shared by the fix modules that is this repository's own (`latitude`). The fix kit and the signature-table lookup are the loader's build kit, vendored under `vendor/loader/lib/`.

**View details**: See [lib/INDEX.md](./lib/INDEX.md)

### [vendor/](./vendor/INDEX.md)
Files vendored from civ4-mod-loader under CEF-001 items 3 and 6, with their pin record: the SDK header, the build-support set, the no-bytes gate and the subset gates.

**View details**: See [vendor/INDEX.md](./vendor/INDEX.md)

### [tools/](./tools/INDEX.md)
This repository's own scripts: the vendored-file check, the signature-check driver, the signature-table generator, the staging script with its manifest and self-test, the size budget and the no-bytes allow-list.

**View details**: See [tools/INDEX.md](./tools/INDEX.md)

### [tests/](./tests/INDEX.md)
Tests of the tools and gates, the gate fixtures, the signature-table test and the native tests of the modules and `lib/`.

**View details**: See [tests/INDEX.md](./tests/INDEX.md)

### [signatures/](./signatures/INDEX.md)
Committed hashed signatures (`*.sighash`) for the fix modules' sites, grouped by image, and the loader's windows for the same images under `loader/`.

**View details**: See [signatures/INDEX.md](./signatures/INDEX.md)

### [.github/](./.github/INDEX.md)
Issue forms and the pull request notice.

**View details**: See [.github/INDEX.md](./.github/INDEX.md)
