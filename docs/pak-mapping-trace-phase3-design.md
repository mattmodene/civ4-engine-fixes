# Pak Memory-Mapping Trace: Phase 3 Design (Reading the Archive-Open Caller Chain)

**Purpose**: The design of phase 3, form (a), of the [pak mapping trace plan](./pak-mapping-trace-plan.md): the questions a static reading of the executable must answer about why [FIX-003](./architecture/adrs/fix/FIX-003-pak-memory-mapping-lever-deferred.md)'s flag leaves the six archives mapped, which build is read, how the reading is bounded, and what is checked afterwards. Design only: nothing has been read for it, and nothing is read before it is reviewed.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## 1. Basis and limits

**Why phase 3.** The [findings note](./pak-mapping-trace-findings.md), section "Checkpoint", is the authority.

**Permission.** Entry `civ4` of the owner's reverse-engineering permission list: categories `vendor-binary` (the exe) and `vendor-data` (the retained crash dump of 2.3), operations `["*"]`, used here as `inspect` (static disassembly and hash comparison), with no conditions or exclusions. It covers this product only and lapses on a publisher objection. Nothing else is read under it here: no mod DLL, no third-party library, nothing of the Steam client (a frozen deny entry).

**Limits.** No unpacking, stripping or bypassing of any protection; no new memory dump is taken; no debugger and no tracer; no game run; no byte of any binary in a repository. Reading only: nothing is patched. These are the limits of the trace plan, "Status and scope", **except in one point**: the plan says facts from the binary are published only in hashed form, and FIX-003 as then written said the same, while CML-002 item 7 (civ4-mod-loader) also allows addresses and root-cause write-ups in our own words. Until the owner has answered the publish-level question of section 8, written findings and addresses from phase 3 are not committed.

## 2. What is read, and why obtaining it defeats no protection

### 2.1 What the records show

| Build | Form read before | How it was obtained | Record |
|---|---|---|---|
| GOG (PE `TimeDateStamp` `0x4a0c27e6`) | The exe file as installed, as a copy | A file copy. No DRM stub, no packer, no `.bind` section; `.text` is plain on disk | civ4-mod-loader `docs/spike-targets.md`, "The GOG exe"; [minimap findings](./minimap-engine-findings.md), "Method for this section" |
| Steam (PE `TimeDateStamp` `0x53869b61`) | A copy of the decrypted `.text`, inside a crash dump; the file's `.text` is ciphertext | The game wrote it into its own crash dump, through the in-DLL copy route the owner approved. The protected file was never unpacked and nothing was attached | civ4-mod-loader `docs/spike-targets.md`, "The Steam exe"; FIX-003 Context |

FIX-003 Context, as then written, spoke of "decrypted code and data", and said the protected file keeps the original section layout, so that its data addresses line up with the decrypted code. The records name a decrypted copy of `.text` only; that the data was read from the file as it lies on disk, where those sections are not encrypted, is `[inferred]`. Phase 3 does not read the protected file.

### 2.2 The form phase 3 reads

**The GOG exe, from the existing local copy** (outside every repository). It carries no protection, so there is none to defeat: reading it is reading a file as it lies on disk `[binary]`, as recorded, and the owner pointed to this copy for phase 3 (2026-12-28). That the file on disk is that build is confirmed as the first step of the reading (section 4, step 0), against the identity the records already give; it has not been checked for this design.

**The Steam protected file is not read for code, and no new copy of Steam code is made.** Nothing in this design unpacks, dumps or attaches.

The GOG and Steam exes are two links of the same product version with different code addresses; equivalence of their whole code was not tested `[binary]`, civ4-mod-loader `docs/spike-targets.md`. The symptom was observed on the Steam build only; it has never been tried on GOG `[gap]`. So a GOG reading is not by itself a finding about the build that failed (2.3).

If step 0 fails (no copy, another hash, a sign of protection), phase 3 stops and reports, and FIX-003 stays deferred. Nothing else stops the phase (2.3, section 4).

### 2.3 Showing that a finding holds for the Steam build

The sources are taken in this order. The third is used only if the first two leave a gap that matters to the outcome.

**1. Records and hashed windows the repository already has.**

- **The pak code has no hashed window for either build** `[gap]`, so no committed file settles the transfer by itself.
- **Precedent:** every exe site the two repositories publish for both builds has the same mask and the same SHA-256 in each, at another address, after some windows were given more wildcards or shortened ([minimap findings](./minimap-engine-findings.md); civ4-mod-loader `docs/spike-targets.md`, "Cross-build result"). That makes the same pak code in both likely `[inferred]`; it does not show it.
- **FIX-003's Steam facts**, from its own earlier reading: the key read with default `"0"`, one flag byte, one reader, the function returning 0 or 8, the whole-file read-only mapper, the gate on the flag word and open mode. Each should have a GOG counterpart of the same shape.
- **A match of new windows** over the retained Steam copy, under entry `civ4`. No new capture; hashes are compared and positions printed, and **nothing is disassembled from that copy**.

**How the window match is run.** For a function a finding rests on, a window of the GOG code is masked and hashed as CML-002 windows are and searched for in the Steam `.text`. The retained copy is held inside a crash dump, not in a PE image, so the loader's probe (`civml-sigprobe --image`, which takes a PE) does not apply. The program is a standard-library Python scanner written for the phase and kept with the raw material: it takes the `.text` range out of the dump in memory, applies the window rule of civ4-mod-loader `docs/sighash-format.md` at every offset, and prints counts and positions only. **Controls first:** a committed window of the loader's (the S3 window) must be found exactly once at its recorded Steam address, and each new window exactly once at its own position in the GOG `.text`. If a control fails, the match is not used.

| Result for one window | Meaning |
|---|---|
| Exactly one match, at the Steam address FIX-003 records where it records one (the recorded address falls at the same place in the window as its GOG counterpart) | **That window** is the same under the mask in both builds |
| Exactly one match, elsewhere than the recorded address | A contradiction: record it |
| No match | No support, and not by itself a contradiction: an unmasked operand can differ (the minimap windows first missed on data addresses). The mask may be widened within the CML-002 minimum, and the widening is reported |
| Two or more matches | The window does not identify the code; lengthen it, or claim nothing from it |

**2. What the phase 2 log shows of the Steam build.** The GOG code must predict it: the open arguments and section protection, the same for the ini and every archive; the ini opened and mapped before the first archive; relative, lower-case archive paths; each archive opened once and mapped whole. Agreement is consistency, not identity: the log records no code and no flag word.

**3. An option, not planned: the phase 1 observation repeated on the GOG copy.** A live run that would need the owner's permission in the session. It would show whether the flag at `1` leaves the views mapped on the build that was read, so that code and behaviour are compared on one build. It would not show that the two builds' code is the same. It is worth asking for only if the GOG code says the views should be skipped, or depends on something the two builds or setups could differ in. It would need: a flag `0` run as well, there being no GOG baseline; a different expected set (see below); a check that Caveman2Cosmos is usable on that install (recorded as absent on 2026-11-29 in civ4-mod-loader `docs/spike-targets.md`, and as tested in game through Heroic in its `docs/platform-support.md`); and a design of its own for the launch route, since the phase 1 and 2 protocols were run on Steam only.

**The GOG base archives differ.** Phase 0 recorded four `Assets*.fpk` files of about 100, 100, 100 and 26 MiB on GOG, in lower case, against one `Art0.FPK` on Steam ([findings](./pak-mapping-trace-findings.md)).

- **For the reading it does not matter in itself:** it is a difference of data, not evidence of different code. It does matter in one place: Q4 must say which string the extension test sees. A test on the path as passed to the open call (lower case on Steam `[observed]`) behaves alike on both; a test on the name as spelled on disk would not, the files being `.fpk` on GOG and `.FPK` on Steam.
- **For option 3 it matters:** "the six" do not exist there, so the result would be read per archive, flag `0` against flag `1`.

**Label of the Steam claim.** Sources 1 (without a match) and 2 give `[inferred]`. A match of the first row of the table gives `[binary: Steam 2014]` for the matched window only, not for the whole of its function nor for other functions; masked operands (call targets, data addresses) stay `[inferred]`. A finding that rests on code outside matched windows stays `[inferred]` for Steam.

**Contradictions.** Where the GOG code contradicts a FIX-003 fact, the phase 2 log, or a match's recorded address, the contradiction is recorded, the GOG questions are finished, and the Steam transfer of the findings it touches is labelled `[gap]`. A second reader, another mode or an error in the earlier reading may be the cause, and GOG alone cannot tell these from a build difference. Whatever fix follows verifies its own window on the Steam build before it patches anything (the loader's rule).

## 3. Questions

All are about one chain: the ini read, the flag byte, the open of an archive, the mapping.

| Id | Question | Observation that answers it |
|---|---|---|
| Q1 | **Which writes set the flag byte, what value does each give it, and when does each run?** | Every instruction that stores to the byte, or takes its address. For each: the source of the value, the sense of the conversion from the ini text, the value when the key is not found, and whether the store runs on every start-up or only under a condition |
| Q2 | **Does that read find the user's `1`?** | The key and section strings passed; how names are compared (case included); **which ini object is queried**, the user's `CivilizationIV.ini` or another, such as the loaded mod's ini, which has a `[CONFIG]` section without this key ([findings](./pak-mapping-trace-findings.md), phase 0); **whether that object has loaded its file when it is queried**; how a value of `1` is converted |
| Q3 | **Is the byte set before it is used?** | On the start-up path, from a common caller, the order of the store of Q1 against (a) the first **read** of the byte, and the first computation or caching of the flag word, and (b) the first call that leads to an archive mapping. A static order of calls in one function, or along one unconditional chain; and whether the store is on that path at all |
| Q4 | **Do the archive opens go through the code that reads the byte?** | Every caller of the mapper core, and for the archive chain: whether it reaches that core, whether it calls the function that computes the flag word or uses a cached one, under what test of the path (**the extension test and its case**: the paths reach the open call in lower case, the files are spelled `.FPK`), and what flag word and open mode it passes |
| Q5 | **On the skip path, is nothing mapped?** | At the gate: the exact condition (FIX-003 says "flag bit 8", read here as the value 8 it names, and "open mode 1"), which mode the archive chain passes, and whether any other call on the skip path maps the whole file |
| Q6 | **Is there another whole-file mapper?** | Every call site of `CreateFileMappingA`, `CreateFileMappingW`, `MapViewOfFile` and `MapViewOfFileEx` in the exe, and every place one of them is resolved at run time, sorted into the known mapper core and others, and whether an archive path can reach one of the others |

A static search for references to the byte misses a store made through a base register or by a block write `[gap]`; an answer to Q1 says so.

### What the answers mean

The hypotheses are those of the trace plan. H2 is the read quirk of this key (case, conversion, which object, and when the file is read); "wrong file" was already unsupported for the phase 2 run. "-" means the row says nothing about that hypothesis.

| Result | H1 | H2 | H3 | H4 | FIX-003's outcome |
|---|---|---|---|---|---|
| Q2: the read queries another ini, or matches a section or name the user's file does not use | - | **Confirmed** | - | - | **Configuration note** if a spelling, section or file exists that the read does honour (say which; it needs a live confirmation before it is published as working). Otherwise a loader module that sets the byte |
| Q2: the key is found but `1` does not convert to "disabled" | - | **Confirmed** | - | - | **Configuration note** if another value converts, else a loader module or patch |
| Q2: the object is queried before it has loaded the user's file | - | **Confirmed** | - | - | **Loader module or patch**: set the byte after that query and before its first use |
| Q1 or Q4: a function between the byte and the gate inverts or loses the value | - | - | - | - | New cause, recorded as such. **Loader module or patch** at that site |
| Q1: a later store puts the value back to "enabled" | - | - | - | - | New cause. **Loader module or patch** at that store, or a write after it and before the first use |
| Q1/Q3: the store is conditional, or not on the start-up path | - | - | - | - | New cause. **Configuration note** if the condition is a setting, else a loader module that sets the byte before the first use |
| Q3: the byte is read, or the flag word computed or cached, before the store | - | - | **Confirmed** | - | **Loader** earliest safe point: set the byte before that first use (HOST-001, HOST-002 in civ4-mod-loader); whether it then stays is Q1 |
| Q3: the first archive mapping comes before the store | - | - | **Confirmed** | - | As above, before the first archive open |
| Q4: the archive chain reaches the known mapper core but does not compute the flag word, fails its path test, or passes a mode the gate does not cover | **Confirmed**, with the site | - | - | - | **Loader module or patch** at that site |
| Q4/Q6: the archive chain does not reach the known mapper core and maps through other code | - | - | - | **Confirmed** | **Patch at the real site**, or **deferred** with "the lever does not exist there" |
| Q5: the gate is reached with the value 8 and mode 1 and the file is still mapped, there or by another call on the skip path | Against | - | - | - | New cause (the skip does not skip). **Loader module or patch** at that site, or **deferred** |
| Q1 to Q5 show the byte set in time and the mapping skipped; Q6 finds another mapper an archive path can reach | Against | Against, as far as the code shows | Against | **Supported** | **Patch at the real site**, or **deferred** |
| As above; Q6 is answered and finds none | Against | Against, as far as the code shows | Against | Against, as far as the code shows | The code contradicts the observation: **deferred**, undecided; a live observation of the byte would be the next step |
| As above; Q6 is unresolved | Against | Against, as far as the code shows | Against | Open | **Deferred**. An unresolved Q6 never reads as "no other mapper" |
| Any of Q1 to Q6 unresolved and no row above confirmed | Open | Open | Open | Open | **Deferred**, with what was settled recorded |

More than one row may apply; all that apply are recorded, and the outcome takes the earliest cause on the chain. **A confirmed row stands** when another question is unresolved; only the hypotheses no row speaks to stay open. No result here shows that forcing the skip path is safe: FIX-003's obligation (the views gone, a long session and a large map load) stays with whatever follows.

## 4. Starting points, order and stopping rule

**Starting points** (FIX-003 Context; all Steam addresses, to be found again in GOG). The five functions it names or implies:

| Id | Function (our description) | Steam address |
|---|---|---|
| F1 | The config read of the key; it holds the store at `0x408c6f` | about `0x408be0` |
| F2 | The flag function, computing 0 or 8 (**read on 2026-12-28: it passes the value on as open flags, it does not return it**); it loads the byte at `0x6865fb` | `0x6865d0` |
| F3 | The mapper core | `0x6896b0` |
| F4 | The function that holds the gate at `0x68962b` | not recorded |
| F5 | The file-manager code that calls F2 for an `.FPK` path (**read on 2026-12-28: that branch is unreachable**; the live route is the folder's `*.FPK` search loop, [findings](./pak-mapping-trace-findings.md), phase 3) | not recorded |

The data: the flag byte `0xb73440`, with one reader. FIX-003 gives the gate's address without naming its function, and `0x68962b` lies below the mapper core's entry `0x6896b0`: the reading settles which function holds it.

**Order.**

0. **Identity.** The copy's SHA-256 and PE `TimeDateStamp` equal the recorded ones; no `.bind` section; entry point in `.text`; `.text` has the byte entropy of code, not of ciphertext; no import of the Steam client library; the import table is readable (the criteria of the loader's record). Record the hash.
1. **Anchors.** The key string and its references; the references to the mapping imports (Q6).
2. **The byte.** Its stores and reads (Q1), then the read's key, section, ini object and conversion (Q2).
3. **The mapper and the flag function.** The gate (Q5), the flag function and its path test (Q4).
4. **Up from the mapper core.** Callers until the archive chain and the start-up path are reached (Q4).
5. **Order.** The common callers of the store, the first use of the byte and the archive chain (Q3).
6. **Transfer** (2.3, sources 1 and 2).

**Stopping rule.**

- At most **30 functions** read beyond the counterparts of F1 to F5, and at most **10 call levels** above the mapper core. A worklog kept with the raw material lists each function read and which question it served.
- A function is read only to answer one of Q1 to Q6. Consumers of a mapped view, the buffered fallback beyond whether it exists, and the rest of the ini keys are not read.
- An indirect or virtual call is followed only when its target set is found statically (a vtable stored by one known constructor). Otherwise the question is recorded unresolved at that call.
- Stop when each question is answered or unresolved, or when a limit is reached. A limit reached is reported, not extended by the reader. A contradiction is recorded and the reading goes on (2.3); only a failed step 0 stops the phase.

## 5. Tools, raw material, labels, publication

**Tools.** `objdump` or `llvm-objdump` (both installed) and standard-library Python run with `python3 -I`: the reader, the recorded method of the minimap reading, and the scanner of 2.3. No decompiler, no new install, no debugger. The harness and the game are not used. Commands do not spell the executable's name: a script kept with the raw material, or a glob, names the file.

**Raw material** (listings, the worklog, notes with addresses and instructions, raw windows, the scanner) stays in the git-ignored session scratchpad, outside every repository; the task instructions give the folder. It is **kept until the verdict task (EF-09) is closed**, because the second reader and the verdict need it, and deleted then. The copies that are read are not modified. An earlier listing of the exe is not relied on; the listing is made again from the verified copy.

**Labels.** Every finding from a binary carries the procedure's tag, `Binary-derived: <target>, <build identifier>, <date>`, for example `Binary-derived: Civ4BeyondSword.exe, GOG, PE TimeDateStamp 0x4a0c27e6, <date of the reading>`, and the project's short label (`[binary: GOG exe]`, or `[binary: Steam 2014]` with its own tag, stamp `0x53869b61`). Otherwise `[inferred]` or `[gap]`; never `[documented]`. Addresses are given with their build.

**Publication.** The repository may receive only conclusions in our own words and addresses, **once the owner has answered question 1 of section 8**: no disassembly, no decompiled or transcribed code, no byte patterns. A signature, if a later module needs one, is a hashed window under CML-002 (at least 32 unmasked bytes of at least 16 values, no overlap, `make check-signatures`); phase 3 commits none. The entry's `publish` level is `hashed-signatures`, which the permission file's order places **below** `findings`. Until the answer, the phase 3 section of the findings note is written and left uncommitted.

## 6. Checked afterwards

1. The GOG copy's SHA-256 is the one of step 0.
2. A second agent re-derives each answered question from the raw listing, without the first reader's conclusions in front of it where possible, and reports disagreements. An answer it cannot reproduce is recorded unresolved.
3. Each question has an answer or "unresolved", with its evidence label the procedure's tag and the Steam label of 2.3; the table of section 3 is applied and the rows recorded.
4. `make check-nobytes` exits 0; the changed files hold no instruction listing or byte pattern (read them); `git status` shows documents only.
5. The findings go into the findings note as its phase 3 section. FIX-003 is not edited by phase 3.

## 7. Live confirmation

None is part of phase 3, the GOG repeat of 2.3 included. Three results would call for one, and each would be a new owner permission, asked for when it is needed and not assumed here: a configuration note (does the honoured spelling or file remove the views), a contradiction between code and observation (the value of the byte when the archives are mapped), and any module or patch (FIX-003's verification obligation).

## 8. Open question for the owner

1. **Publication:** entry `civ4` sets `publish` to `hashed-signatures`, described in its source line as codifying CML-002, while CML-002 item 7 also allows addresses and root-cause write-ups, earlier findings of that kind are committed, and the trace plan and FIX-003 (as then written) say hashed only. Should the level be `findings`, and the plan's and FIX-003's wording follow? **Answered, 2026-12-28:** the owner set the level to `findings`; written findings and addresses may go in the repository, raw bytes and listings may not. The wording of the plan and FIX-003 is left for the verdict task.

## 9. Related

- [Tooling design](./pak-mapping-trace-tooling-design.md), section 5.7, which leaves phase 3 to this document.
- CML-002, publication of binary-derived material (civ4-mod-loader).
