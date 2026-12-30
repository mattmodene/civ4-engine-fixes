# docs Index

**Purpose**: Documentation for civ4-engine-fixes beyond the README. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[PREFIXES.md](./PREFIXES.md)** - Local prefix registry (CEF, FIX, AUT)
- **[PREFIXES-CHANGELOG.md](./PREFIXES-CHANGELOG.md)** - Changelog of the local prefix registry
- **[nobytes-gate.md](./nobytes-gate.md)** - The no-bytes gate (CML-002 items 6 and 9): what it scans, its rules, its limits and the negative controls that prove it fails
- **[minimap-engine-findings.md](./minimap-engine-findings.md)** - Spike S12 input: the minimap base texture create and fill functions, texel format, orientation, texture-coordinate derivation, what a replacement must reproduce, and corrections to FIX-001
- **[detour-register-audit.md](./detour-register-audit.md)** - For each function the modules detour or patch: the registers the original leaves alone, whether a caller relies on one the replacement changes (none does), the limits, and when and how to check again
- **[latitude-coverage-c2c.md](./latitude-coverage-c2c.md)** - Spike L3 of FIX-002: every latitude site in the C2C game DLL (shipped r11687 and a local fork build), each site's disposition, the one detour that covers them all, and its hashed window
- **[latitude-stock-bts.md](./latitude-stock-bts.md)** - Spike L4 of FIX-002: the stock Beyond the Sword game DLL's latitude function (GOG and Steam, identical code), its percent-degrees formula kind, its callers, no inlined copies, and its hashed window
- **[latitude-spikes-l1-l2.md](./latitude-spikes-l1-l2.md)** - Spikes L1 and L2 of FIX-002 in game: the exe's map calls for a new map and for a load, what is readable after each, the map-script row functions called from C, and the rule against reaching Python's codec registry before the game's own Python start-up
- **[pak-mapping-trace-plan.md](./pak-mapping-trace-plan.md)** - The black-box-first plan for FIX-003's root-cause trace: phases, observations, the three hypotheses and what each leads to, what is restored after every game run, and the planning checkpoint after the observation phases that decides whether the executable's pak-loading code needs reading (all under the owner's permission entry `civ4`)
- **[pak-mapping-trace-tooling-design.md](./pak-mapping-trace-tooling-design.md)** - Design of the pak mapping trace's two observation tools (the mapping-table snapshot verb and the compatibility-layer log filter), the phase 1 and 2 run protocols and the decision table that turns observations into a verdict; design only
- **[pak-mapping-trace-findings.md](./pak-mapping-trace-findings.md)** - What FIX-003's root-cause trace has found, one section per phase (0 to 3): which files the six mapped archives are, where the flag sits and which ini the game reads and rewrites, that the flag at 1 left all six mapped, the cause found in the executable (the archives are mapped before the key is looked up), and the stage 1 fix test
- **[pak-mapping-trace-phase3-design.md](./pak-mapping-trace-phase3-design.md)** - Design of the trace's phase 3, reading the archive-open caller chain: the questions and what each answer means for FIX-003, which build is read and why that defeats no protection, how a finding is carried to the Steam build, the bounds, the handling of raw material and the checks; design only, to be reviewed before anything is read
- **[pak-mapping-fix-design.md](./pak-mapping-fix-design.md)** - Design of the fix that makes the ini key `DisablePAKMemoryMapping` take effect (2026-12-28; record FIX-004, Accepted; stage 1 passed its live test; stage 2 decided, the loader data-write functions built, the release module run in game on Steam), in two stages: a one-off test module with its task list and live run, then the permanent module in the engine fixes, in outline

## Subdirectories

### [harness/](./harness/INDEX.md)
Background to the agent test harness: how the game is launched unattended under Proton, with the evidence, why a fresh map still needs one manual click, and the loader's tick-source probe variants.

**View details**: See [harness/INDEX.md](./harness/INDEX.md)

### [architecture/](./architecture/INDEX.md)
Architecture decisions (the CEF, FIX and AUT scopes).

**View details**: See [architecture/INDEX.md](./architecture/INDEX.md)

### [graphs/](./graphs/INDEX.md)
The decision-traceability graph: the ADR decisions, their requirements and the components that realise them.

**View details**: See [graphs/INDEX.md](./graphs/INDEX.md)
