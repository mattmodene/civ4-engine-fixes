# docs/harness Index

**Purpose**: Notes on how the game is launched for unattended tests, with the evidence behind the launch chain. Lists direct children only.
**Last Updated**: 2026-12-13
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[headless-mapgen-launch.md](./headless-mapgen-launch.md)** - The Proton launch chain for Civilization IV with the C2C mod, the failures seen when it was wrong, the researched negative that no argument or ini key starts a fresh map, the manual step and the unattended route, `civ4-test map-census` (one map and its census, the seed check), why `/FXSLOAD` failed and the quoted form that reaches the game (it loaded the save in one live Steam launch with the loader installed, 2026-12-07; a launch without the loader and the GOG build untested), the `/ALTROOT` facts, and the open issues
- **[tickprobe-sessions.md](./tickprobe-sessions.md)** - The loader's tick-source probe test build, variants P and Q (spikes S1 to S3): what each variant is, that no stage a test profile can list exists for it yet, how a probe run sits beside the profile restore and the mod-DLL swap, the log lines to grade, and what S3 proves

## Related

- [Parent: docs](../INDEX.md)
- [harness/](../../harness/INDEX.md) - the agent test harness
