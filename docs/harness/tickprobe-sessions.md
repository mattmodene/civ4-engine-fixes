# The tick-source probe: variants P and Q

**Purpose**: What the loader's tick-source probe is (the test build of civ4-mod-loader's `tests/tickprobe/`, spikes S1 to S3 of the automation design), what its two variants are, how a probe run relates to the harness and the mod-DLL swap, and what the runs prove.
**Last Updated**: 2026-12-13
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## What they are

Two variants of a test build of the loader's shim and core, plus one release-type no-op module and its config. The harness installs none of it (CEF-007): a variant is a loader configuration that a test profile would have to list, and the loader's `make tickprobe` builds the DLLs only (it stages nothing, and never in `make stage-play`), so no stage a profile can list exists for it today `[gap]`. The runs recorded below (2026-12-07 and 2026-12-08) were made before the harness became a manager client.

| Variant | Files (under the names the game loads) | What the core does |
|---|---|---|
| P | `version/version.dll`, `civ4ml/core.dll`, `civ4ml/modules/civml-smoke.dll`, `civ4ml/civ4ml.ini` | counts the exe's calls of `timeGetTime`, `PeekMessageA` and `PeekMessageW` (per thread, per second, from the exe's `.text` or not) and polls the Python bridge's readiness latch; no Python text runs |
| Q | the same shim and module and ini, the S3 core as `civ4ml/core.dll` | all of that, and at most four times a second from the Python thread imports `AgentRepl` and calls its `onMenuTick()` if it has one, else its `poll()` |

The shim and the core are test builds: they carry the marker `CIVML-TEST-TICKPROBE`, which the loader's `check-no-tickprobe` keeps out of every production DLL and `make tickprobe` requires in each probe DLL. The module and the ini are release-type.

**Why a module (2026-12-08).** The loader publishes the Python bridge only when some module is Running (`core/modhost.cpp`, `arm_python_ready`), and a P or Q with no module never did, so S2 (the readiness latch against the menu) and S3 (the Python call) could not run in the run of 2026-12-07. `civml-smoke.dll` is the loader's own test module, built by `make build` as a test artefact (not a production DLL). The `civ4ml.ini` of the variants (`tests/smoke/session-pq.civ4ml.ini` in the loader: `[loader] enabled=true`, and `[civml-smoke]` with `s4=off`, `s9=off`, `s11=off`) turns all three of its hooks off, so it registers no detour and no interposition, patches nothing, and only logs (`registered ... s4=skipped reason=option-off`, phase lines, a `final` line); it still reaches Running, which is all the loader needs. The stock C2C DLL exports `DLLPublishToPython`, so the interposition arms with the mod-DLL swap put back. The `d3d9` shim is not part of P or Q.

## How a probe run sits beside the rest

A probe run replaces the loader set of a game folder, so it excludes any other profile in that folder. It runs only as a profile run: the harness records what was applied before it (`restore.json`) and `civ4-test profile restore --run-dir DIR` re-applies it at the end, which is also the way back from a run that did not finish. The mod-DLL swap, if one is outstanding, is put back with `spike swap-dll-back` first and is the owner's decision (CEF-007 item 11). Every launch needs the owner present. Back up the Saves before a run that loads a game: a plain copy of the Saves folder plus a `SOURCE-MANIFEST.sha256` listing the SHA-256 of every file, checked with `sha256sum -c` from inside the backup folder (every line must read OK). `WBQuickSave` is rewritten by the game at every load; that is expected.

What a run does, once a stage exists:

1. Variant P (S1 again, and S2): launch, note the clock time of "main menu up", hold the menu untouched at least 60 s, Load Game, a loaded game for at least 60 s, Exit Game by the game's menu (by hand, or through `launch_hold.py` with a block for each step).
2. Variant Q (S3): launch, hold the main menu 60 s, optionally load a game 30 s, quit by the menu. AgentRepl is the installed copy (`poll()` entry; `ENABLE` and `ENABLE_WRITE` untouched, the owner's): nothing may be queued to it during Q.

Fallback for both: if `python-bridge published` never appears in the loader log, do not guess and do not retry with other options. Record the bridge's own `unavailable reason` log line (`phase=python-ready unavailable reason=...`, for example `export-not-found`, `delay-slot-not-found`, `slot-outside-exe` or `plan-refused`) as the result of the run. S2 and S3 cannot be graded without a published bridge, so the run is a finding.

## Log lines (grep `<game folder>/civ4ml/civ4ml-version-*.log`; the harness copies them into the run folder after each launch)

- Always: `tickprobe: slots marker=... timeGetTime=1 PeekMessageA=1 PeekMessageW=0`, `probe-active ... core_export=1`, `first-probed-call ... flavor=counters|s3`, and `module civml-smoke ... registered label=... s4=skipped reason=option-off s9=0 s11=0` (status 0 for the two hooks that were not asked for).
- Bridge published (new with the module): `phase=python-ready interposing path=getprocaddress`, `python-ready interposed`, `python-bridge published ...`; then `python-bridge ready marker=encodings|CvAppInterface` and, right after it, `tickprobe: ready-observed tick_ms=... since_first_probed_call_ms=...`. S2 passes when `ready marker=` is stamped before the operator's "main menu up" time and before any module line that calls Python (on 2026-12-07 with the shipped loader set the latch was seen 22 s after publishing, before the loaded save answered, but never against a menu dwell).
- S1 now with the Python thread known: `tickprobe: report window_ms=~5000 py_tid=N bridge_state=1 bridge_ready=0|1` (`py_tid` was 0 and `bridge_state` 0 for the whole of P on 2026-12-07), `window kind=timeGetTime|PeekMessageA ... py_thread_calls=.. py_thread_hz=..`. `py_tid` must equal the tid that made essentially all the probed calls (the menu tick thread of S1, tid 340 on 2026-12-07) and that logs `python-bridge published`; then `py_thread_hz` is the menu tick rate and the 2026-12-07 `[inferred]` becomes `[log]`.
- S3 (Q only): `tickprobe: s3-first-ok entry=poll imported_by_this_call=1|0 tick_source=<kind> tick_ms=...`; refusals `s3-call result=phase reason=before-game-python` (expected early, logged once per status); `s3-call result=python reason=exception detail=...` is a finding (an ImportError says AgentRepl was not importable yet at the menu); the report line `s3_attempts= s3_ok= s3_refused= s3_failed= s3_no_entry= s3_stopped=`. Also `PythonErr.log` (expect no new line), `status.txt` (one `session:` token before and after BUG loads; no `context: menu` key with the installed copy).

## What S3 proves and does not

The probe never creates or reads `ENABLE` or `ENABLE_WRITE`; AgentRepl reads them itself. With the installed AgentRepl (which has `poll()` and `onGameUpdate()` and no `onMenuTick()`), variant Q takes the `poll()` entry, and no `context: menu` key appears in `status.txt`. It then shows that importing AgentRepl early is harmless and that `poll()` runs at the main menu from the tick. S3 runs against the installed AgentRepl only (owner, 2026-12-07); `ENABLE` and `ENABLE_WRITE` are left as they are. It does not show the `onMenuTick` entry or the `context: menu` key, which is carried to a later check after the owner chooses to reinstall AgentRepl, nor the module-facing contract the loader would offer modules (`tick_register`, `python_call`). With `ENABLE` on, `poll()` answers queued requests at the menu, so nothing may be queued during the run unless that is intended.
