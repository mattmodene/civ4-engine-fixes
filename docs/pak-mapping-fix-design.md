# PAK mapping fix: design

**Purpose**: Design of the loader module that makes the ini key `DisablePAKMemoryMapping` take effect, in two stages: a one-off test module that shows whether setting the flag early works, then the permanent fix in the engine fixes.
**Status**: Accepted through FIX-004, 2026-12-28; stage 2 built on 2026-12-28 and run in game on Steam the same day (section 8). Two independent readings agree on the cause ([findings](./pak-mapping-trace-findings.md), phase 3), and a follow-up reading settled the mechanism. The owner approved stage 1's two data writes on 2026-12-28 (section 3). **Stage 1 ran and passed** (section 3.4). The owner decided stage 2's three questions on 2026-12-28 (section 8). The record is [FIX-004](./architecture/adrs/fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md), Accepted.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

Owner, 2026-12-28: "If we're going to just test it quickly a one-off test module is fine. But ultimately this should be part of the engine fixes module."

Addresses are GOG virtual addresses unless marked Steam. They are `[binary]`: `Civ4BeyondSword.exe`, GOG build (PE TimeDateStamp 0x4a0c27e6), and the Steam matches over a retained copy of the decrypted code, read on 2026-12-28 by the phase 3 readers and a follow-up reading under permission entry `civ4`. This design read no byte of any binary.

## 0. Cause, goal

The flag byte (GOG 0xbbcf90, Steam 0xb73440) starts at 1, "mapping on". The start-up function (0x407ef0) loads the ini object (0x408398 to 0x40839f), then calls the file catalog init (0x4084c6 to 0x412f80), which opens and maps every archive, and only then reads `CONFIG` / `DisablePAKMemoryMapping` with default `0` (0x4087c2 to 0x4723f0) and stores `value == 0` into the byte (0x4087ff). The one load (0x685e1b) is taken at each archive open.

Goal: with the key at a nonzero value the archives are not mapped; with 0 or no key the game behaves as before. The fix never forces the flag.

## 1. Mechanism (both stages)

| | (a) Act at the catalog call, with the engine's own lookup | (b) Module reads the ini itself at the safe point |
|---|---|---|
| Follows the ini | Yes: the same loaded object (`ini=` included), section, key, matching and conversion | Only as far as we copy the engine: ini path, `ini=`, sections, duplicate keys, conversion |
| Change to game code | One call displacement (4 bytes) | None |
| Game data written | The flag byte, only when the ini says to; the object's current group, saved and restored | The flag byte |
| Loader support | Existing: `after-code-ready`, `site_verify`, `patch` | New imports and our own ini parser |

**Recommended: (a), a call-site patch at 0x4084c6** (Steam 0x408936). (b) reimplements the engine's reader to save a 4-byte change.

1. The descriptor declares `needs = after-code-ready` (HOST-002 rule 11), so exe `site_verify` answers inside `module_init`.
2. `module_init` verifies every window of section 3.2 and takes the addresses it needs from them.
3. It registers one `patch` of the call's 4-byte displacement, pointing the call at a small stub in the module.
4. The stub saves the eight general registers and EFLAGS, not x87 or SSE state, calls the module's C++ function with the saved `EBP`, restores everything and **jumps** to the original target. `EDI` is an argument of the catalog init, `EBP` is the application object and one stack argument is pushed, so all registers and `ESP` must arrive unchanged.
5. Logic, with `data = *(EBP + 0x94)`, the ini data object the game's own read uses: skip if null or if the flag byte is not 1; save the object's current group; look up section `CONFIG`, then, if found, key `DisablePAKMemoryMapping`; restore the current group; if the key was found with a nonzero value, store 0 in the flag byte. Log what was seen and done.

The game's own read and store then run as before.

**Not the engine's int reader (0x4723f0).** It takes a register argument and engine string objects, and for an absent key it **rewrites the ini file** and reloads the object. The module calls the two lookup primitives the reader itself uses, with plain C strings: no allocation, no file write.

**Why the call site.** At the entry of the catalog init there is no verified way to reach the ini object, and its second caller (in 0x40e220) stays untouched. HOOK-001 item 6 prefers a patch over a detour. **Rejected:** removing the store or changing the initial value (with the byte starting at 1, removing the store leaves mapping always on).

**SDK.** It suffices with no loader change: `after-code-ready` (ABI 1.2), `site_verify`, `patch` on an exe window, `log`, `request_disable`. Two points: the one-byte store is a plain data write, not an SDK primitive (HOOK-001 covers code and import slots; this repository's "no module patches memory by itself" is worded more widely, so the owner was asked; stage 2 uses a loader function, section 8); and the stub and the two call thunks are module-authored assembly.

### 1.1 Calling contract of the two lookups

`[binary: GOG exe]`; the Steam functions match under the mask (section 3.2).

| | Section lookup | Key lookup |
|---|---|---|
| Address | GOG 0x693490, Steam 0x693d10 | GOG 0x693510, Steam 0x693d90 |
| `EBX` in | section, `const char*` | `data` |
| `EDI` in | `data` | key, `const char*` |
| Stack | no argument | one argument, `int*` out; **the callee pops it** (`ret 4`) |
| Result | `AL`: found or not | `AL`: found or not |
| Effect | writes `[data+0x14]`, the current group (0 when not found) | when found, `*out` = the entry's value (the `int` at entry + 8); when not found, `*out` untouched; not found when no group is selected |
| Preserves | `EBX`, `EDI`, `ESI`, `EBP` | **not established** |

Both compare names with `_stricmp` and take the first match. Both write to a gated debug log (0x692fd0).

**Not established, and not to be assumed:** which registers the key lookup preserves; the state of `EAX` above `AL`, `ECX`, `EDX` and the flags after either call; any expectation on the direction flag or stack alignment; whether either can raise an exception; whether either writes any field besides the current group (the reading names `[data+0x14]` for the section lookup and no write for the key lookup, but does not state that there is no other). So each thunk saves `EBX`, `ESI`, `EDI` and `EBP` itself, loads the input registers, calls, and returns only `AL` as a `bool`.

**Current group.** The game may have a group selected at the patched call. The function saves `[data+0x14]` before the section lookup and writes it back on every path that called it: found, section absent, key absent. The offset is pinned by the section-lookup hash. No other field is written by the module.

### 1.2 The value, and why the module and the game cannot differ

The module converts nothing. The ini parser stores the C integer conversion of the value text (surrounding whitespace trimmed) in the entry; the key lookup returns that `int`; the game's own read gets it through the same two functions. The game stores `value == 0`; the module stores 0 exactly when the value is nonzero. This holds as long as the loaded ini data is not changed between the two reads; writes to the object inside other functions called in between were not examined.

| Ini text | Lookup | Module | Game's later store |
|---|---|---|---|
| `1` | found, 1 | writes 0 | 0 |
| `0` | found, 0 | nothing | 1 |
| `true` | found, 0 | nothing | 1 |
| `-1` | found, -1 | writes 0 | 0 |
| empty value | found 0, or not found: **whether an empty value makes an entry is not established** | nothing | 1 |
| key absent | not found | nothing | adds the key with `0` to the ini, as stock; 1 |
| section absent | not found | nothing | as stock; 1 |

## 2. Proof that it acts before the first archive opens

**Structural**: the patched instruction *is* the call that leads to every start-up archive open (0x412f80 to 0x414960 to 0x414a10 to 0x68dc00 down to the mapper at 0x688e60). No direct call or tail jump made earlier in the start-up function reaches the open chain `[binary: GOG exe]`; 21 indirect call sites in that range were not followed `[gap]`; in the phase 2 launch no archive was opened before the mod DLL loaded (`[observed: event log]`). If the patch is in place when it executes, the stub runs first; if not, the stub never runs and the game is stock.

**In time, on Steam:**

- The loader's first safe point runs inside a hooked import call from the game's code; core load, module load and, when the probe passes, `code-ready` and the exe patches all complete before that call returns (HOST-002 rules 1, 3 and 11).
- Loader logs of this build from the day of the trace show `safe-point trigger_caller_in_text=1`, the minimap's exe plan applied 6 ms later, then `phase=code-ready probe=caller-in-text`, in one safe point (`[observed: loader log]`).
- Phase 2, one launch: the loader core and module DLLs were loaded before the first open of `CivilizationIV.ini` (960770.370), and the first archive was mapped at 960772.458, on the same game thread (`[observed: event log]`; the DLL-load lines are in the event log, not quoted in its conclusions). That the first ini open is the load at 0x408398 is `[inferred]`.

If the `code-ready` probe fails, delivery is retried later and could come after the call. That is fail-safe: no stub line, and the views are present.

---

## 3. Stage 1: the one-off test module

**Question it answers:** does the flag, set before the first archive opens, remove the views, and does the game then run properly?

It is a test build only, Steam only, with no options. It uses the stage 2 mechanism and reads the ini, so the run also proves the call-site patch, the stub and the engine lookup calls. It is built only under `TEST_BUILD=1`, staged only by `make stage-test` (a `kind=test` stage) and listed only by a `purpose=test` profile (CEF-006), on the pattern of `modules/reset-trace`, and carries the test marker every test-stage DLL must hold. Its descriptor takes `effect` and `state` as that test module does; it gets no CEF-002 entry.

**Stage 1 has none of:** FIX-004, a CEF-002 change, GOG windows, release wiring (for-play manifest, release archive, budgets for a release DLL).

**Data writes: approved by the owner on 2026-12-28, for the `TEST_BUILD` module only.** The test build makes two plain writes to the game's data, by reviewed code, and no other:

- **The flag byte.** Asked: "Do you approve the one-off test module writing that single byte of the running game's memory directly, for the test build only?" Answer: "Approved." One byte, value 0, only when the decision is to write, only at the address the verified windows gave, and only when the byte reads exactly 1 just before.
- **The ini object's current group**, put back after the lookups. Asked: "Do you approve the test module also restoring that ini section marker in the running game's memory, for the test build only?" Answer: "Approved."

This is an exception, for this test module, to the repository's rule that no module patches memory by itself; the rule's text is not changed. **For stage 2 the owner decided on a loader function** (section 8).

### 3.1 Fail-safe

| Condition | Action | `reason` |
|---|---|---|
| Build is not Steam | Register nothing | logged by `module_init` |
| Any window fails | Register nothing | logged by `module_init` |
| The two flag addresses differ | Register nothing | logged by `module_init` |
| Loader refuses the patch at registration | The module stays loaded and idle | `patch-refused` |
| Loader cannot apply the patch | The loader disables the module | the loader's |
| Stub: `EBP` or `data` is null | No write, no lookup | `no-object` |
| Stub: flag byte is not 1 | No write, no lookup | `unexpected-byte` |
| Stub: section `CONFIG` not found | No write; current group restored | `section-absent` |
| Stub: key not found | No write; current group restored; stock behaviour | `key-absent` |
| Stub: value 0 | No write | `ini-keeps-mapping` |
| Stub: value nonzero | Byte set to 0 | `ini-disables` |
| Stub: value nonzero, but the byte no longer reads 1 just before the write | No write; current group restored | `unexpected-byte` |

The C++ function raises nothing and runs inside the start-up function's frame; it keeps the null checks. A fault in it is not fenced by the loader.

**Log lines** (the loader stamps time and sequence):

- `armed`: windows verified, patch registered.
- `catalog-call: byte-before=<n> byte-after=<n> section=<found|absent|unread> key=<found|absent|unread> value=<n|none> wrote=<0|nothing> reason=<word>`, written by the function when it runs, before the stub jumps on.

No `catalog-call` line means the module did not act.

### 3.2 Windows

Committed hashed as `signatures/exe-steam-53869b61/testbuild-pakmap-*.sighash` (CML-002). The RVA is the Steam start minus 0x400000. Masking: relative call and near-jump displacements and any 4-byte value inside the image are wildcarded, **except** the fields named below, which stay unmasked.

| Window | GOG range (end exclusive) | Steam start | Fields left unmasked (GOG / Steam field address: Steam value) | Unmasked / distinct |
|---|---|---|---|---|
| `catalog-call` | 0x4084b7 to 0x408500 | 0x408927 | call displacement, 0x4084c7 / 0x408937: target 0x4135e0 | 45 / at least 26 |
| `key-read` | 0x40874b to 0x4087c7 | 0x408bbb | string-assign calls, 0x408755, 0x40876b, 0x408781, 0x408797 / +0x470: target 0x407a50; reader call, 0x4087c3 / 0x408c33: target 0x472790; the object offset 0x94 | 108 / at least 27 |
| `flag-store` | 0x4087c7 to 0x408828 | 0x408c37 | flag address, 0x408801 / 0x408c71: 0xb73440 | 61 / at least 29 |
| `flag-load` | 0x685df0 to 0x685e41 | 0x6865d0 | flag address, 0x685e1c / 0x6865fc: 0xb73440 | 69 / at least 39 |
| `section-lookup` | 0x693490 to 0x69350e | 0x693d10 | none | 106 / **not recorded** |
| `key-lookup` | 0x693510 to 0x693589 | 0x693d90 | none | 109 / 54 |

Each matched exactly once in the retained Steam copy, with a wrong-value control matching nothing where a field was predicted. All pass CML-002's 32 unmasked bytes. The distinct counts are the first reading's for the same ranges with those fields masked, so unmasking can only raise them; five pass the minimum of 16. For `section-lookup` the developer confirms it with `make check-signatures`, which also has not yet been run for overlap on any of these; a failure is reported, not worked round.

What the module takes from them: the patch site and the original target (`catalog-call`, at window offset 0x10), the object offset 0x94 (pinned by `key-read`, not read), the flag address (`flag-store` at offset 0x3a and `flag-load` at 0x2c, which must agree), and the two functions it calls (the window starts).

**Add no window over the string-assign function** (GOG 0x4075e0): it would overlap the loader's vendored `s2-oracle` windows on both builds. The module does not call it.

### 3.3 Inferred on Steam

A matched window is the same code under its mask; the rest is carried over from the GOG reading `[inferred]`:

- the flag byte's initial value 1;
- `EBP` written once before the call and kept by the callees; the ini load on every path to the call; the start-up function entered once;
- no archive opened earlier, and no other write of the byte (in GOG too, a write through a distant base pointer or a block fill cannot be excluded `[gap]`).

The live test covers these for the launches made: the log line must show `byte-before=1` and `section=found`, and no view may appear.

### 3.4 Result (2026-12-28)

**Passed.** Both launches met section 6: with the key at 1 the module wrote 0 and no archive view appeared from start to quit; with 0 it wrote nothing and the six views were as in phase 1. The game loaded, played five turns, showed its art and quit cleanly. Figures and what was not shown are in the [findings note](./pak-mapping-trace-findings.md), "Stage 1 fix test". The orchestrator recommends **go** for stage 2; the owner decides.

The code review before the run read the two lookups again: the section lookup writes only the current group, the key lookup writes only its out value, and the key lookup preserves more than section 1.1 assumes. The thunks keep saving the registers themselves. The stub does not save x87 or SSE state, which is safe at this call site and must be checked again if the site changes.

## 4. Stage 1 files, and what stage 2 does with them

The code is written where the permanent module will live, so nothing is thrown away if stage 1 succeeds.

| File | In stage 1 | Stage 2 | If stage 1 fails |
|---|---|---|---|
| `modules/pak-mapping/module.cpp`, `core/`, `stub.cpp`, `module.mk`, `README.md`, `INDEX.md` | The module; `module.mk` builds it only under `TEST_BUILD=1` | Kept; the condition and the test marker are removed | Deleted |
| `modules/pak-mapping/pak-mapping.ini` | Default section | Kept | Deleted |
| `modules/pak-mapping/test/pak-mapping.module.ini` | Test sidecar, Steam only | Replaced by `modules/pak-mapping/pak-mapping.module.ini` | Deleted |
| `signatures/exe-steam-53869b61/testbuild-pakmap-*.sighash` | Six windows | Renamed `pak-mapping-*`; the GOG files are added | Deleted, with their `INDEX.md` lines |
| `mk/pak-mapping-sigtable.mk`, its include and the exclusion in `mk/sigtable.mk` | Own table of `testbuild-pakmap-*` | Kept, pointed at the new names, without the test-window flag | Removed |
| `tests/pak-mapping/` | Decision and stub tests, with the make target that runs the stub test | Kept and extended | Deleted |
| Lines in `tools/stage-manifest-test.txt`, `mk/sidecars.mk`, the test stage checks and their self-test | Added | Lines move to `tools/stage-manifest.txt` and the release checks | Removed |

`modules/INDEX.md`, `tests/INDEX.md` and `AGENTS.md` (which lists the test stage's contents) follow each change. The stage output and test profile are run-scoped and go with the run.

## 5. Stage 1 tests and review

- **Decision table** (native, sanitizers, fake lookups over a fake data object): null `EBP` and `data`; byte 0, 1 and another; section absent; key absent; value 1, 0, -1 and 2, and the lookup results of the text cases in section 1.2 (`true` and an empty value as found 0, an empty value also as not found). The text-to-number step is the engine's code and is not testable offline; the live run exercises `1` and `0`.
- **Current group restored** on the found, section-absent and key-absent paths, with the fake section lookup overwriting it (with 0 when not found); untouched on the paths that call no lookup; no other byte of the fake object changes.
- **Sites:** a changed window, mismatched flag addresses and an unknown build register nothing.
- **Stub and thunks** (i686 executable from the pinned toolchain, run under Wine, as the loader's register-call test is). Stub: a fake caller and target show that all general registers, the flags, the stack pointer and its contents and the return address arrive unchanged, that the transfer is a jump and not a call, and that the C++ call is made with an aligned stack. Thunks: fake lookups with exactly the contract of section 1.1 receive the right registers and stack argument, pop it themselves, and clobber everything not established as preserved; the caller's registers and stack stay intact. A deliberately broken stub and thunk each fail. A run that skips because Wine is missing does not count.
- **Code review before any game run**: the stub and thunks, the fail-safe table, the data write, the hashed-only rule.

## 6. Stage 1 live test

**Two launches**, Steam, profile: loader, automation and `pak-mapping` from the test stage (only listed modules load), the save1 copy loaded at launch (`--load-save`). Permission is asked in the session that runs it; before, after and restore as in the [trace tooling design](./pak-mapping-trace-tooling-design.md) sections 3.1, 3.2 and 3.4.

| Launch | ini | Expect |
|---|---|---|
| L1 | 1 | `wrote=0`; no archive view in any sample from start to quit |
| L2 | 0 | `value=0 wrote=nothing`; six views, totals as phase 1 |

Phase 1 is the "ini 1, no module" control, so no third launch.

Steps in each: watch views for the whole session; wait for `context: game`; snapshots at 60 s and 120 s; turns (L1: at least five; L2: the same, so the logs compare); a snapshot after them; quit; collect logs.

| Step or measurement | Needs |
|---|---|
| Launch, save loaded at launch, view watch, snapshots, memory and time figures, log collection, restore | Neither the owner nor write mode |
| Ending turns through the console (one AI-autoplay request per turn, as the harness's `play_one_turn` does) | Write mode (the owner's switch; `civ4-test repl status` shows it) |
| `civ4-test auto quit`, `reveal-map` | Write mode |
| Judging that art is present | The owner, looking at the game or a screenshot |

**Turns.** With write mode on, the runner ends them itself. The automation module has **no command that ends a turn** (its commands are menu, quit, load-quick, fill-light, fill-rebuild, dismiss-popups and reveal-map), and they go through write mode too. So **no version of the turn step works without both the owner and write mode**: without write mode the owner presses End Turn five times and exits the game. If neither is available, the launch still answers whether the views are gone and the save loads, but not whether the game runs properly; record that part as not tested. `reveal-map` (write mode) is a useful addition, since it makes the game draw the whole map's art, but it is not a turn.

Compare: views (six, 1,274,028,032 bytes); `below_4g_accessible_bytes` (2,788,536,320 and 2,788,601,856); `vm_peak_kb` 4,709,912 and `vm_rss_kb` about 2,022,692; start to `context: game` (about 62 s, `[inferred]` from the snapshot time) and to first view, from the run logs; loader and game log errors present in L1 and absent from L2. No memory target; one load-time sample each is indicative only.

**The main unknown.** With the flag early, the archives take a route they have probably never taken: no view and no read buffer. The stream's read, write and seek routines do handle the no-view case (they use ordinary file reads, with 32-bit offsets, and no size limit was seen). Other consumers of a view, the sharing of one stream between threads and the wrapped reader were not read, so code that expects a mapped pointer is still possible. **A crash or missing art during start-up (or later) is a possible result of L1. It counts as "no-go" and is never retried.**

**Success:** L1 as expected, the save loads and plays with art present and no error L2 lacks; L2 as phase 1. Any other outcome is "no-go": restore, record, no retry. The log tells the cases apart: a crash before the `catalog-call` line, or at the call, points at the stub or a lookup call and says nothing about the flag; one after it may be the skip route.

## 7. Stage 1 task list

| # | Task | Owner | Acceptance | Depends on |
|---|---|---|---|---|
| S1-0 | The owner's answer on the data write | owner | Data write allowed | none |
| S1-1 | Steam windows | developer (`civ4`) | Six `.sighash` files as section 3.2, one match each; `make check-signatures` and `check-nobytes` exit 0; no byte committed | S1-0 |
| S1-2 | Module and test-stage wiring | developer | Files of section 4; `make build` output holds no trace of it; `make stage-test`, the test stage checks and their self-test exit 0 (the self-test expects an exact file list) | S1-1 |
| S1-3 | Stub and decision-table tests | tester | Section 5 passes; each planted fault is seen to fail | S1-2 |
| S1-4 | Code review | reviewer | No open finding | S1-3 |
| S1-5 | Live run | orchestrator, owner's permission | Section 6 done, restore verified, result recorded in the findings note: go or no-go | S1-4 |

---

## 8. Stage 2: the permanent fix (outline, for the owner to start)

**The owner's wish:** "ultimately this should be part of the engine fixes module". **Where it goes:** its own module in the engine-fixes for-play bundle, `modules/pak-mapping/`, beside `minimap`. CEF-001 item 1 is one DLL per fix and "nothing is merged into a combined fix DLL". "Part of the engine fixes" means: in `tools/stage-manifest.txt`, the for-play stage and the release bundle civ4ml-manager installs.

- **Promote the test module:** remove the test-build condition and marker, rename the windows; release sidecar, size and memory budgets (section 4).
- **GOG and Steam:** seven windows per build (the six of stage 1 plus `map-gate`, 0x688ddb to 0x688e01, Steam 0x68962b, mapper-call displacement unmasked, 38 unmasked bytes, which pins that the flag still prevents mapping). GOG's lookups are verified on the GOG exe.
- **Extend the `key-lookup` window** past 0x693589 to the end of the function, so that its "key not found" return is inside it (code review), on both builds.
- **A loader-hosted case** (code review): the module under the loader's real host verifies its windows and registers one 4-byte patch on a matching image, none otherwise. Stage 1 had only a fake loader.
- **Fail-safe addition:** WARN `not-reached` if the stub has not run by `python-ready`, which comes after the call (`[observed]` archive order against the Python publish, joined across two logs `[inferred]`). A mod DLL that does not export `DLLPublishToPython` never reaches `python-ready`, so the warning stays silent there. The second catalog init (0x40e220) is not patched and reads the byte as stored; whether a later load can map again is checked in the live verification.
- **Writes:** both go through the loader's data-write functions (decision 1; SDK-001 item 11.8, ABI 1.7, built; HOOK-001 item 9), so `abi_required` rises to 1.7 and the build kit is re-vendored first.
  - **Flag byte**, static exe data: `data_claim(flag, 1)` in `module_init`, at the address the verified windows gave; `data_write(flag, 1, 0)` from the stub. A claim is accepted from `module_init`, a phase handler, a map event handler or a Python service handler, on the loader callback's thread, and refused from a module tick (`CIVML_ERR_PHASE`). A conflicting claim disables the module.
  - **Current group**, a field of a heap object: `data_write` without a claim, the expected value being what the lookup left there; skipped when it already holds the saved value.
  - The loader logs the claim and no write or write refusal, so the module logs a refused claim or write with its status.
- **Tests:** those of section 5, site resolution on synthetic images, and the sidecar, option-read, budget, signature and no-bytes gates, each new line with a planted fault. Offline verification on the local GOG exe and the retained Steam copy.
- **Live verification:** the release module at ini 1 and 0, **beside the minimap and latitude modules** (they were not in the stage 1 profile); check that no `disabled` line names the module, since `armed` is logged at registration. GOG in the running game if the owner wants it, otherwise stated as offline-verified only. (Run on GOG on 2026-12-29: FIX-004 obligations.) A long session and a large map load come from the owner's play.
- **Switch:** the ini key alone; no option.
- **Records:** [FIX-004](./architecture/adrs/fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md) superseding FIX-003; CEF-002 item 5; `README.md`, `CHANGELOG.md`, indexes; the loader's records for the new function.
- **Tasks, in order:** loader design approved; FIX-004 accepted; loader feature built and tested (done), then released; re-vendoring; the minimap moved to the function (change, tests, review, FIX-001 update); signatures for both builds; promote the module; tests; code review; one live run for both modules; records closed. The owner on the minimap (2026-12-28): "Let's also get the minimap module using the loader feature when it's ready." Its live check is a quick smoke test on Steam only, on a large grid (the stage 1 save fits the stock texture, so the minimap writes nothing on it); GOG is covered offline only. (Both modules were later run on GOG, 2026-12-29.)

### Stage 2 result (2026-12-28)

Release module, loader ABI 1.7 (an unreleased build), beside the minimap and latitude modules, Steam, Caveman2Cosmos, two launches (run folder `work/profile-runs/ef22-20261228`) `[observed]`. Both passed: no WARN or ERROR in the loader log, clean exits.

| | Key at 1 | Key at 0 |
|---|---|---|
| Game | A new 168 by 468 game, WorldBuilder, all tiles revealed | A copy of the large late-game save (132 by 160), one turn ended |
| `catalog-call:` | `byte-before=1 byte-after=0 ... wrote=0 reason=ini-disables group=restored` | `byte-before=1 byte-after=1 ... wrote=nothing reason=ini-keeps-mapping group=restored` |
| Archive views | None, in 687 watch samples and three snapshots | Six, 1,274,028,032 bytes |

The flag byte and the minimap's scale global lie in private, file-backed `rwx` pages. **Not shown:** a long session, turn speed under controlled conditions, whether crashes become rarer, the late-game save at key 1 beside the other modules, the minimap's scale put back at shutdown, and GOG in the running game. A large save was not loaded with the key at 1 in this run; stage 1 did that (section 3.4).

### Owner decisions (2026-12-28)

**1. The two game-data writes.** "Is this something you think we'd use more often? If so, let's make it a loader feature now. Otherwise your recommendation is approved." The orchestrator's answer is yes: **the loader gets a data-write function**, and both writes use it. The repository's rule that no module patches memory by itself stays as it is. The design is settled and built in the loader (ABI 1.7): a claim call for static image data and a compare-and-swap write call; the current group, in a heap object, is written without a claim. Approved by the owner (2026-12-28), with the minimap's move: "Approved. For the minimap, we can just do a quick smoke test in Steam once we switch it over." So the minimap is not re-run live on GOG; that change is covered there offline only. (It was later run there too, 2026-12-29.) Not taken: keeping the plain stores and rewording the rule, and a header-only helper.

**2. Default state.** "Off by default. Users can modify their ini themselves, or we can give them a UI to do it later." The orchestrator's reading, told to the owner: the ini key is the switch. The module is in the release bundle and active, so editing the ini is enough; nothing changes while the key is 0 or absent.

**3. Classification (CEF-002).** "We can ignore this. It should be presentation only and I'm not doing any multiplayer testing right now." So `presentation`, `state = none`, with no comparison run. The small gold difference after five turns stays an open observation.

## 9. Settled by the follow-up, and what stays open

Settled: the int reader is not called (section 1); the lookup contract (1.1); `EBP` at the call, the load on every path, one entry (GOG, static); no direct earlier open and no second direct store (GOG); the Steam operands and matches (3.2); the unmapped route is implemented; `python-ready` comes after the call.

Open, none of it blocking stage 1: the items marked not established in 1.1 and 1.2; the 21 indirect call sites and a distant-pointer write `[gap]`; the Steam items of 3.3; the unread consumers of a mapped view, stream sharing and the wrapped reader; the unmapped stream routines seek with a 32-bit file offset, so they cannot address an archive of 4 GiB or more `[binary: GOG exe]`; any integrity check of the changed call in the engine, which was not looked for `[gap]`. No committed exe window of this repository or the loader overlaps the patch site or the planned windows.
