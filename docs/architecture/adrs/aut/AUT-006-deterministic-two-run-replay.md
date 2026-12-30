# AUT-006: A Deterministic Two-Run Replay: Two Runs From One Save, Compared by Plot, Unit, City and Project-Table Digests

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

Great Projects keeps its records in Python and pushes a derived index into a loader module that changes movement, path validity and plot rules (GP-002 in civ4-great-projects; SDK-005 in civ4-mod-loader). Multiplayer in Civilization IV is lockstep: every machine runs the same rules on the same inputs, and a rule that depends on anything but game state (a timer, a tick, an uninitialised table, a draw of a random number on one side) desynchronises the game. The main safeguard for this design is that its outcome depends only on the save and the commands. The harness can load a named save and run a game unattended (AUT-002, AUT-003, AUT-004) and can record the whole map and compare two dumps (AUT-005). This record adds the comparison of two live runs of the same inputs, which is what shows that property.

## Decision

We will add a **two-run replay** to the harness.

1. **One input, two runs.** From one save and one scripted list of commands (for a first test: end turn N times, with the module on), the harness performs two complete runs in separate run folders (AUT-004: one run folder is one run), each from a clean launch.
2. **What is compared.** The harness reads the state of the loaded save and of each turn through the console and records four digests: one over the plot state (type, terrain, feature, improvement, owner), one over every unit (type, owner, plot, moves, health), one over every city (owner, plot, population, production) and one over the framework's project table, the Great Projects Python project records (pool, progress, state, and from `digest-format` 2 a second line a project; GP-003 in civ4-great-projects). The fourth digest lets the replay see a funding or allocation divergence before it reaches a plot; GP-003's Consequences say a determinism violation "is caught only by the replay check". Each digest is a hash of a canonical text, deterministic in the manner of AUT-005's dump, and the full map dump is kept for the first differing turn. The text format is a contract (see Digest format).
3. **The verdict.** The runs are equal if every per-turn digest matches. The first difference is reported with the turn, which digest (a project-table difference is reported as such, with no plot list) and, from the retained dump, the plots that differ (`mapdiff`, AUT-005). Exit codes follow AUT-005's convention: 0 equal, 1 differs, and a distinct code for an unreadable or incomplete run. No verdict is given unless every module under test was active in both passes (see "When no verdict is given").
4. **A control.** A run is also compared with itself reloaded, and a planted nondeterminism (a stub that perturbs one plot on one run only) must be reported as a difference, so a vacuous pass is impossible (see "Controls").
5. **Scope.** Single player only. A hotseat game is refused: a run never changes anything in a network, PBEM or hotseat game, and the replay plays turns in the game. A network game is deferred to the follow-up multiplayer project (the session gate keeps modules off in network games by default, SDK-002 in civ4-mod-loader). It does not prove lockstep over a network. The first test runs 5 turns.
6. **Cost.** Two full launches per check; a test profile applied through the manager as every harness run (CEF-007); no new install path.

### Digest format (contract)

The format of the digests is a contract: the harness depends on it, and a recorded digest is comparable only under the same version. The harness writes `digest-format` 2 and reads versions 1 and 2.

- **Version line.** Each turn block states `digest-format: <n>` before its digests, and every block of one dump states the same version. A reader refuses a version it does not know, or a dump that states two, as unreadable (the distinct exit code of item 3). Any later change to the canonical text, the hash or the digest set is a change to this record and a new version number, never an edit of an existing version.
- **Canonical text.** One text per digest, in ASCII, lines ending in a line feed, integer fields in decimal separated by a single space. No timestamp, address, dictionary iteration order or other value that is not game state enters it. Plots are ordered by row and then column as in AUT-005 (0 is the southern row), units and cities by owner and then the engine's own id, projects by project id. Fields appear in the order this record lists them.
- **One digest per kind**, so a difference names the kind: `plots`, `units`, `cities`, `projects`.
- **Project-table digest.** Its canonical text is built from the decoded project records, read through the console, not from the encoded string as the framework stores it, so a change of encoding alone does not read as a difference.
- **No module digest.** A module does not publish a digest of its derived table (the table Python pushes into it, SDK-005 in civ4-mod-loader), and the harness digests none. The fourth digest reads the authority, the project records, where a divergence first appears; a derived table that differs while the records are equal is a module defect, and one that matters shows in plots, units or cities. A published digest would also tie the replay to a module's internal layout and need a contract from each module (civ4-engine-extensions). Adding one would be a new format version, made only when a replay finds a divergence the four digests miss or cannot place. A module may keep its own diagnostics, which never enter the verdict.

The two subsections below fix the forms. Their headings and their `Status of this amendment:` lines are read by `harness/replay_digest.py`, which compares and records nothing unless both are present and accepted (exit 4 otherwise). They are a marker the code depends on, so they keep that wording.

### 2026-12-23: the digest-format 1 forms (hash function, field forms, line grammar, worked vectors)

Status of this amendment: Accepted 2026-12-23, owner decision.

**1. Hash.** SHA-256, 256 bits, written as 64 lowercase hexadecimal digits. It is taken over the bytes of the canonical text exactly as written: ASCII, no normalisation, computed by the harness on the host, never by the game's `hash()`.

**2. Field forms.** Every value is a decimal integer as the game's Python reports it, with no sign except `-` and no leading zeros. An absent value is `-1`. A plot reference is one index, `row * width + column`, row 0 the southern row and column 0 the western one. Fields are separated by one space; every line ends in a line feed.

| Kind | Field | Form |
|---|---|---|
| plot | type | `CyPlot.getPlotType()`: 0 peak, 1 hills, 2 land, 3 ocean |
| plot | terrain | `CyPlot.getTerrainType()`, the terrain's index |
| plot | feature | `CyPlot.getFeatureType()`, `-1` for none |
| plot | improvement | `CyPlot.getImprovementType()`, `-1` for none |
| plot | owner | `CyPlot.getOwner()`, the player's id, `-1` for none |
| unit | type | `CyUnit.getUnitType()`, the unit type's index |
| unit | owner | `CyUnit.getOwner()` |
| unit | plot | the plot index of `getX()` and `getY()` |
| unit | moves | `CyUnit.getMoves()`: movement spent, in the engine's fractional movement points |
| unit | health | `CyUnit.getDamage()`: damage taken, 0 is unhurt (the read-only console refuses `currHitPoints`) |
| city | owner | `CyCity.getOwner()` |
| city | plot | the plot index of `getX()` and `getY()` |
| city | population | `CyCity.getPopulation()` |
| city | production | `CyCity.getProductionProgress()`: production stored towards the first order in the queue; 0 for no order or a process |
| project | pool | the record's pool, a decimal integer |
| project | progress | each path segment's accumulated progress, in path order, joined by commas with no space; `-` for no segments. One field |
| project | state | the record's state code as decoded, a decimal integer |

Records are ordered as the record says: plots by row then column; units and cities by owner, then the engine's own id (`getID()`); projects by project id. The ids order the lines and are not written. Every player that was ever alive is read, barbarians included.

**3. Line grammar.** One dump file holds one run. For the loaded save (before any command) and after each turn it holds six lines, and it closes with `end <number of turns held>`; a dump without that line, or with any other line, is unreadable:

```
digest-format: 1
turn <game turn>
plots <records> <digest>
units <records> <digest>
cities <records> <digest>
projects <records> <digest>
```

A kind with no records has the empty canonical text (zero bytes), so its digest is that SHA-256 of nothing and its line is `<kind> 0 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.

**4. Worked vectors** (canonical text, each line ending in a line feed, then its digest):

| Kind | Canonical text (lines) | SHA-256 |
|---|---|---|
| plots | `2 1 -1 -1 -1` / `3 2 -1 -1 -1` | `da257af426d2cdf37b73e91db192da5775f58bbded59c6ae02cc4c519578a689` |
| units | `5 0 7 0 0` / `8 1 12 60 25` | `58a30c67bf5437dc07dc317223a13e6656400ff8f73914840a8bd2e9efb52e9e` |
| cities | `0 7 3 14` | `0e1c10d0f977f362fe746924cd71d8ee1843083db520f86cb717cb2f48ef08b4` |
| projects | `40 12,0 1` | `565c5b819300d823ccbf6e8b2643a2d07aec149106ccfb6d3968fc700d7d8da3` |
| any, empty | (zero bytes) | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |

**5. Version.** These forms belong to version 1. A later change to any of them, to a field list or to an order is a new version.

**Pitfall (the city production field).** The field is read with `getProductionProgress()`. A first form named `CyCity.getProduction()`, which Caveman2Cosmos's Python does not have, so the replay stopped at its first state read.

### 2026-12-27: the digest-format 2 forms, a second line for each project

Status of this amendment: Accepted 2026-12-27, owner decision.

**Built, not yet run in the game:** the harness writes `digest-format` 2 and reads versions 1 and 2.

Version 1 does not hold a canal's mode, direction, holders or contributions, so two runs that differ only in those read as equal. Version 2 adds them as a second line a project (L-D35 in civ4-great-projects). It does not alter version 1.

**1. What changes.** Only the canonical text of the `projects` kind and the version line. The hash, the digest set (four digests), the field forms of the other three kinds, the orders of records and the line grammar of the dump are those of version 1. Each turn block of a version 2 dump begins `digest-format: 2`, and every block of one dump states the same version.

**2. Canonical text of `projects`.** Each project is two lines, the first line and then the second, the projects ordered by project id. No id is written, and nothing separates one project from the next.

- **First line:** `pool progress state`, as in version 1.
- **Second line:** the numbers of the project's type, then the contributions, separated by single spaces.
  - **The numbers** are the integers the framework gives for the project's type, in the framework's order, each a decimal integer in the version 1 form. A canal gives four: `mode direction holderA holderB`. `mode` is 0 one-way, 1 automatic, 2 two-way. `direction` is 0 first segment to last, 1 the reverse. `holderA` and `holderB` are the ids of the players holding the end at the first and at the last segment, `-1` for none. Another type may give another count, none included.
  - **The contributions** are always the last field: `player:production:gold:labour` for each contributor, in ascending player id, joined by commas with no space, or `-` for none. All four are non-negative decimal integers. The last three are work, in hundredths of a hammer, by its source.
- ASCII, each line ending in a line feed. No projects is the empty text, as in version 1.

**3. The dump's count.** The number on the `projects` line of a turn block is the number of projects, not of text lines. `--expect-projects` and the pass line read it as before.

**4. Reading it from the game.** The harness reads `project_lines()` and `project_detail_lines()` of `civgp_c2c_replaytext` in one request. Both are built from the decoded records. If the two do not answer for the same project ids, one line each, or a line is not of the forms above, the run is incomplete (exit 2).

- **A game without the framework** is as before: the project table is the empty set, written in version 2, and projects are said not to be compared.
- **A framework that offers no `project_detail_lines`** makes the run incomplete (exit 2), and the message names the missing function. The harness does not fall back to version 1.

**5. Version 1 recordings.** The reader accepts versions 1 and 2 and refuses any other as unreadable, as it does a dump that states two versions. The harness writes version 2 only. Two version 1 recordings are compared as before. A version 1 and a version 2 recording are not compared, because a digest is comparable only under the same version: `replay compare` prints `replay: no verdict: the two recordings are of different digest formats (A and B)`, writes no difference, and exits 2.

**6. Naming a difference.** A difference is reported as under version 1: the turn, the digest, and the first project (by id) whose text differs. For a version 2 recording the report then names each differing part of that project, one line each, and prints both sides' lines whole.

- **First line:** reported as under version 1 (`pool progress state`).
- **Second line, numbers:** the framework's lines carry no field names, so the harness supplies them from this record. Four numbers are named `mode`, `direction`, `holder of the first end` and `holder of the last end`. Any other count is named by position (`number K of N`). When the two sides have different counts, the report says both counts. The four names are a canal's; the canal is the only project type when this is written.
- **Second line, contributions:** named by player and source, for example `contribution of player 0, gold: 1250 against 1300`. A player on one side only is `absent` on the other.
- A project on one side only is `absent` on the other, as under version 1.

**7. Worked vector** for `projects`, two projects (each line ending in a line feed):

| Canonical text (lines) | Count | SHA-256 |
|---|---|---|
| `40 12,0 1` / `0 0 0 -1 0:52:0:0,1:0:1250:0` / `0 0,0,0 0` / `2 1 1 1 -` | 2 | `89541a1af330fb1f577ec125540bd2a9bf4f564e93d40ed95854165d4b4099ae` |

The version 1 vectors for `plots`, `units`, `cities` and the empty set hold under version 2.

**8. Version numbers.** These forms belong to version 2. A later change to them, to a field list or to an order is a new version. A published derived-table digest, if one were ever added, takes the next free number.

**Consequences of version 2.** A difference in canal control or in a contribution is seen. A version 1 recording cannot be compared with a new one. A framework older than `project_detail_lines` can no longer be replayed with the project table. A new project type, or a change to what a type gives, needs a look at item 6, and a type with four numbers would be given a canal's names unless item 6 is changed with it. The second line does not hold a canal's tier, lock count, built modes or exit relief, so a difference in those alone is still not seen.

**Alternatives for version 2.**

- **A fifth digest for the second lines.** A difference in them would name its own kind, but it changes the digest set and the dump's line grammar for one kind of state.
- **Field names supplied by the framework.** Every type would be named correctly, but it needs a further function in civ4-great-projects.
- **A version 1 recording when the function is missing.** An older framework could still be replayed, but a pass would then not cover what a reader takes it to cover.

### Reading the project table

- The harness reads it at every turn from `project_lines()` (and, for version 2, `project_detail_lines()`) of `civgp_c2c_replaytext` in civ4-great-projects, live, through the framework's own Python. The request is sent in write mode because read-only mode refuses `import`; it changes nothing.
- Without the framework the project table is the empty set, the verdict is given on plots, units and cities, and the pass line says that projects were not compared. A framework that cannot give its table makes the run incomplete (exit 2).
- With `--expect-projects`, on `replay run` and `replay compare`, equal digests are no pass when the last turn holds no project: no verdict file, exit 2.
- A framework that answered in one of the two compared passes and not in the other gives no verdict (exit 2).

### When no verdict is given

Equal digests from passes in which the tested module stood down say nothing about that module.

- **Modules under test.** `--under-test NAME`, repeatable, on `replay run` and `replay compare`, names them by the names the profile's `--module` gives them. The harness does not guess them. A run that names none gives its verdict with the module states beside it, so a control run without a module stays possible; that verdict shows nothing about any module.
- **Active** is the state `active` that the harness's module report reads from the loader log of the launch. `inactive`, `partly` and `unknown` all count as not active. So does a module that faulted, was reverted or had its game-DLL hooks dropped, at any point the log shows, even if it was applied first.
- **Outcome.** When a named module was not `active` in both compared passes there is no EQUAL or DIFFERS line and no first difference, `replay-verdict.json` is not written and the exit code is 2. The module lines are printed, then `replay: no verdict: module NAME was STATE in the first pass, STATE in the second`. The recordings are kept. The planted, planted-project and reload controls follow the same rule (exit 2, not 19). A name that is not a module of the profile is refused before anything starts, with exit 2.
- **A new random seed on reload is refused.** A game whose option takes a new random seed on each load (`GAMEOPTION_COMBAT_NEW_RANDOM_SEED` in Caveman2Cosmos, `GAMEOPTION_NEW_RANDOM_SEED` in the unmodded game) makes two loads of one save differ. The harness reads the option in the loaded game and refuses the run with exit 4 before its first turn.
- **Changed stages.** Each recording keeps the SHA-256 of the `MANIFEST.sha256` of every stage the profile lists, read from the stage folder before the launch and again after the recording. A manifest that differs, within a run or between the two, gives no verdict (exit 2), and a recording without them cannot be compared. The installed copies are not read: the launch installs the stage as it then is.

### A step the loader refused is sent again

A module service call is refused with `CIVML_SERVICE_ERR_PHASE` (-2147483645) when it is made while the loader is itself calling Python, as when the automation module's tick serves the console request (AUT-001). Such a refusal ran nothing and may be retried (SDK-005 in civ4-mod-loader, item 6).

- The harness sends a scripted step again only when the request ended with status 0 and its whole output is exactly one line `answer=<name>:-2147483645`. It sends a step at most 40 times, 0.5 s apart, and sends no later step before this one is answered. A step still refused at the last try makes the run incomplete (exit 2). A failed or timed-out request, any other answer and any further output are never a reason to send a step again.
- The harness sees only what a step writes to standard output. A step that changes anything before its service call must print there that it did, and a step with more than one call must print every answer. A step that does neither could be sent again after it changed the game.
- Each recording names the steps sent again with their number of tries (`repeats.json`), and the replay prints them beside the verdict. They never change the verdict.

### Controls

- **Reload** (item 4) is one launch: after its commands the run loads the same save again inside the running game (a copy the harness places for it, by the console route of AUT-002), replays the commands and compares the two passes.
- **Planted** (item 4) is two launches: after the first turn of the second run, one plot's terrain is changed; the verdict must be a difference in `plots` at that turn.
- **Planted project** (`--control planted-project`) covers the project table, which the plot plant does not. It is two launches: after the first turn of the second run, the first project under construction that still needs work gets up to one hammer of its sponsor's production, through the framework's own Python. The verdict must be a difference in `projects` at that turn, in that project and in no other; anything else means the control did not behave (the planted control's exit code). A game with no such project, or without the framework, leaves the run incomplete (exit 2).

## Verification

- **Offline** `[test]`: the worked vectors, the empty-set text, the distinct exit code, the gate on the two form headings, the project encoder and the module, stage and seed rules.
- **In the running game** `[log]`: two five-turn runs from one save on the release build of `ext-c2c` in a test profile (2026-12-24) had equal plot, unit and city digests on every turn, the run equalled itself reloaded, and the planted difference was reported, with both named modules active in both passes. The project table was compared live under version 1 with the framework present. Version 2 has not run in the game.

## Consequences

### Positive
- A cheap, repeatable proof that the feature depends on state only, before a network test exists.
- Reuses the whole-map dump and diff of AUT-005.

### Negative
- Two launches per check, each 20 to 30 s to a game (AUT-003) plus the turns.
- Only as strong as the digests' coverage; state the digests omit cannot differ visibly.
- Python hash and dictionary orders do not matter for the engine's state but a module that iterates one may; the test is meant to find that.
- Does not detect a difference that appears only between two different machines.
- The digest format is a contract: changing a field, the order or the hash needs a change to this record and a new version, and older recordings stop being comparable.
- The project-table digest ties the replay to the framework's record layout; a change there is a format change here.

## Alternatives Considered

### Alternative 1: Compare against a stored golden dump
**Pros**: One run. **Cons**: A stored image goes stale with every legitimate change. **Rejection Reason**: A live pair has no oracle to maintain.

### Alternative 2: A real two-machine network test only
**Pros**: The true test. **Cons**: Costly to set up and slow to find the first difference. **Rejection Reason**: Kept as a later milestone; this finds most faults cheaper.

### Alternative 3: Reason about determinism by review
**Pros**: No test. **Cons**: Review does not find a stale table or a tick-dependent answer. **Rejection Reason**: The risk is the main safeguard of the design.

## Open Items

### Deferred

- A network step (a real two-machine test): deferred to the follow-up multiplayer project (owner decision, 2026-12-19: multiplayer support and testing are deferred).

## References

- Related to AUT-002, AUT-003, AUT-004 and AUT-005 (this scope), `CEF-005` and `CEF-007` (the harness frame and its use of manager profiles).
- `SDK-002` and `SDK-005 in civ4-mod-loader`; `GP-002 in civ4-great-projects`; `EXT-001 in civ4-engine-extensions`.
- `GP-003 in civ4-great-projects` (the project records and the determinism consequence the fourth digest answers).
- Provenance: design review, 2026-12; owner decisions, 2026-12-15 and 2026-12-19.

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Project maintainer (owner decision, 2026-12-19)
- **Scope prefix**: AUT
