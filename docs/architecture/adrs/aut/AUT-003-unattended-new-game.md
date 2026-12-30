# AUT-003: The Unattended New Game: a `quickstart` Launch with a Run-Scoped Wrapper Map Script, Judged by What the Game Reports

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

CEF-005 (item 20) decided that `civ4-test new-game` starts a single-player game with no operator, with any map script and settings, through the game's own `[CONFIG] quickstart` start-up key used as a black box, and left this record to be written after the first live trial, so that it records which settings the game honours and not a guess. AUT-002 (Decision 8) points here. The module's frame, the run rules and the command channel are CEF-005's; this record does not repeat them. Evidence labels are those of the [CEF index](../cef/INDEX.md#evidence-labels).

The trial was the first unattended test profile run, on 2026-12-14, on the Steam build with Caveman2Cosmos, the loader, the automation module and the test-build minimap installed by the profile the harness applied, as an agent-launched run (CEF-005 item 13). The run folder is `work/profile-runs/wpf-20261214b` of the harness (local, not part of this repository). A second launch of the same route on 2026-12-14 (run folder `work/profile-runs/wpf-20261214c`) made a second save at another size.

### What the trial showed

- **The key starts a game with no operator and no blocking screen.** `[observed: run log]` At 232x224 the console reported `context: menu` 15 s after the launch and `context: game` **30.4 s** after it, with no input between. The second save, at 144x96, reached `menu` at 10 s and `game` at 20 s, and its run was clean.
- **Every setting the harness asked for was honoured**, each read back from the running game and compared with the request `[observed: run log]`:

  | Setting | Requested | Observed |
  |---|---|---|
  | Map script | the harness's size probe, placed directly (the wrapper map script did not run) | the probe script |
  | Grid size | 232x224 (and 144x96 on the second launch) | the same |
  | World size, sea level, climate | Giant, medium, temperate | the same |
  | Game speed, era, handicap | long, prehistoric, noble | the same |
  | Single player | true | true |

- **Three read-backs were not judged**, and the harness reports them as unjudged, never as a failure: the map options (none requested; the game reported two values), the map seed (not observable by design), and the player count (the ini has no key for it; the game reported 14). One read-back, the human-player count, gave no value in this build (`?`).
- **The game was ended and the folder left as found.** The run ended the game through the automation module's `quit` (`clean-exit marked=1` in the loader log); the ini was restored and read back; the size probe was removed from the mod's `PrivateMaps` folder, which held no probe or wrapper file afterwards `[observed: run log]`. The console then saved the game to a run-owned file by its own save call (`spike make-save`).
- **The minimap module took over at 232x224** in that game (`create takes over ... route=direct`), so a new game made this way goes through the same create path as a loaded one `[observed: loader log]`.
- **A launch with no module `quit`.** A later launch of the same save with the minimap unlisted died during the load (the stock crash above 204 rows, CEF-002 in-game pair); the launch helper returned 0 as for a clean end. That was a fault of the helper, fixed the same day: it now exits 18, `game ended without a clean exit`, when the newest loader log since the launch lacks `ledger: clean-exit marked=1`. It is not a fault of the new game route; the run lifecycle record ([AUT-004](./AUT-004-run-lifecycle.md)) states the rule.

## Decision

We will start the unattended new game as follows.

1. **The route is a `quickstart` launch.** For one launch, under the ini guard, `civ4-test new-game` sets `[CONFIG] quickstart=1`, `[GAME] gametype=singlePlayer` and the requested keys, with a run-scoped wrapper map script that pins the size and the custom options (CEF-005 item 20 holds the wording). Every key must already exist in the ini the game wrote, and the ini is restored and read back afterwards. This record confirms the route; it does not change it.
2. **The game is detected, and judged, by what the console reports.** The start is `context: game` in a new console session, and each setting is read back and compared with the request. A setting the game reports and the harness requested must equal it; a setting that is not observable or has no ini key is `null` in the result and is neither a pass nor a failure.
3. **A failure stops the run, with no automatic fallback.** No `game` context within the wait, or a menu that persists, is `quickstart-not-honoured` (exit 16); the orchestrator re-evaluates with the owner (CEF-005 item 20). The operator's menu flow stays the `--start operator` fallback of `spike make-save`.
4. **The game ends through the module's `quit`**, with the operator's Exit Game block as the fallback, and the helper's ini and wrapper-script clean-up is checked after the game is gone.
5. **A new game is a real start.** Its map is not reproducible by seed, and a pair that needs the same map twice loads a save made by the first game (AUT-002).
6. **The size of a save is chosen for the leg it serves.** A save for a CEF-002 pair with the minimap DLL absent must be at most 204 rows tall (CEF-002, in-game pair); a save for a takeover is above 204 rows.
7. **The start screen is closed by the module, with the game's published Python API (owner decision 2026-12-14: no popup step may depend on the owner).** The new game raises the Dawn of Man screen at its start (`CvEventManager.onGameStart` queues a Python-screen popup, `showDawnOfMan`), and the run-4 picture shows it over the map. The automation module gets command code 7, `dismiss-popups`, in the pattern of the fill commands (accepted line, then `result=<word>`, kind gate first; CEF-005 item 12). Its call is not an exe interface slot: it is one named call into the console, `AgentRepl.automationDismissPopups`, through the same `python_call` as `automationNext`, which closes the screen with `CyGInterfaceScreen("CvDawnOfMan", CvScreensInterface.DAWN_OF_MAN).hideScreen()` after asking `CyInterface().isScreenUp`. The documentation relied on is the game's shipped, readable Python: `Assets/Python/Screens/CvDawnOfMan.py` (the screen name, `showScreen(POPUPSTATE_QUEUED)`, the Continue button `WIDGET_CLOSE_SCREEN`), `Assets/Python/EntryPoints/CvScreensInterface.py` (`DAWN_OF_MAN`, `dawnOfMan`), `Assets/Python/CvEventManager.py` (`onGameStart`) and the `hideScreen()` calls of the shipped screens (`CvTechSplashScreen.py`, `CvTechChooser.py`); the console's `CyInterface.isScreenUp` is in the api-survey of the running game but in no shipped script, so its argument type is `[gap]` and the function closes the screen anyway when it raises. The function returns the number of screens it closed, or -1; the module logs `closed=<n>` and the rest of decision 10's fields (this decision first built the command for the Dawn of Man screen alone; decision 10 widens it to every popup and screen the published sources let it close). Nothing of the exe is read or disassembled (`civ4` entry of `re-permissions.json` not even needed). `civ4-test new-game` stages it after detection (`--keep-popups` skips it) and `spike device-reset` stages it before its before capture. `compare_captures.popup_problem` stays only as the check afterwards: a popup still up is the outcome `screen-not-ready`. What is and is not covered is decision 10's table.
8. **The test map is made visible by the module too.** Command code 8, `reveal-map`, calls `AgentRepl.automationRevealMap`, which sets every plot revealed for the active team through `CyMap.numPlots`, `CyMap.plotByIndex`, `CyGame.getActiveTeam` and `CyPlot.setRevealed(team, True, False, -1)` (the call the shipped world-builder code makes: `CvWBDesc.py`, `CvWorldBuilderScreen.py`; `PyHelpers.py` for the loop) and returns the plot count, or -1. It changes only what the active team has seen, in memory; nothing is saved. `spike device-reset` stages it before its before capture (`--no-reveal` skips it), so the derived minimap rectangle covers real terrain and the same-view compare has something to compare; a fogged, mostly black map gave run 4 a start-area blob only. What FIX-001 measures: the reveal changes what the minimap draws, not the reset path, the direct-fill callers or the shade word that rows 15 and 24 read, and it is run in the row 24 flow only, after the provoked fills of row 15 (phase F). If a later row needs the fogged map (a stock-versus-module comparison of an unrevealed map), it runs with `--no-reveal`. **Minimap redraw.** Run 5's panel showed mostly background after the reveal. The mod's `CvPlot::setRevealed` sets only the interface bit `MinimapSection_DIRTY_BIT` (Caveman2Cosmos `CvPlot.cpp:9695`), while the mod's own code sets the engine bit `MinimapTexture_DIRTY_BIT` wherever the picture must be rebuilt (`CvMap.cpp:387`, `CvGame.cpp:4421`, `CvPlayer.cpp:1758`). So `automationRevealMap` now, after the loop, asks for a redraw in three guarded steps: `CyMap().updateMinimapColor()` (BTS `CvMainInterface.py:323`; Caveman2Cosmos `CyMapInterface.cpp:95`, `CvMap.cpp:573`), `CyInterface().setDirty(InterfaceDirtyBits.MinimapSection_DIRTY_BIT, True)` (the call form of `CvDomesticAdvisor.py:83`; enum exported at `CyEnumsInterface.cpp:214`) and `CyEngine().setDirty(EngineDirtyBits.MinimapTexture_DIRTY_BIT, True)` (enum at `CyEnumsInterface.cpp:191`; `setDirty` is a `CyEngine` name in the game's api-survey, and the one use in shipped Python is a commented line, `Contrib/EventSigns.py:124`, so that call form is `[inferred]`). A step that raises is skipped and never changes the count. Nothing of the exe is read. If the live minimap still shows background, there is no further published route, and the same-view compare then compares what is drawn (identical before and after) rather than what a full redraw would draw. **Live, run 6 (2026-12-14, Steam, run folder `work/profile-runs/wpf-20261214f`, AgentRepl sha256 beginning d5871cec):** `reveal-map` returned `count=51968` (= 232x224) twice, and the game kept running. The minimap panel shows terrain. Its olive land band matches the map's only land, rows 2 to 57 of 224 by a map dump of the same game, and the rest of the panel is ocean, drawn close to the background colour. So run 5's "mostly background" was ocean, not a missing redraw [observed: capture; observed: map dump]. Whether the three redraw steps changed anything is not observed: their count is returned to nothing that is logged, and the panel was not captured without them in this launch. In the first device-reset route of the launch, the land band changed between the before and after pictures (1526 pixels, up to 36 levels), and it was stable afterwards, through a second `reveal-map`. A late redraw from the first reveal is one of the two explanations FIX-001 row 24 records [inferred]. **Run 7 (2026-12-14, `wpf-20261214g`):** the step count is now logged. Both reveals ran 3 of 3 steps. The minimap region was steady for 13.5 s after the first reveal, before anything changed, and the same land-band change still came with the anti-aliasing reset. So the late-redraw explanation is ruled out, and the change is the reset's own effect (FIX-001 row 24) [observed: audit.log, verdict and captures].
9. **Both are test aids of the developer package.** Neither is in any default artefact (CEF-005 item 5); the Python they call lives in AgentRepl, which a run installs only with that tool's own installer.
10. **`dismiss-popups` closes every popup and screen the published sources allow, and says what it left (owner request 2026-12-14).** It never takes a game decision: no choice popup is answered, and a popup that would need a choice to leave is reported as left. Three steps, in order, in the single-player games the module already allows: (a) the engine's own `clearQueuedPopups()` on the screen-interface object, which drops every popup still waiting in the queue and answers none; (b) the console's `automationDismissPopups`, which hides the known full-screen start and advisor screens that are up; (c) a read of what is left: the engine's `isPopupUp()` and `isPopupQueued()` and the console's `automationScreensLeft`. The result line is `automation: command=dismiss-popups seq=<n> result=called closed=<screens hidden> cleared=<0|1> left=<popups or screens still up or queued, or unknown>`, with ` native=<interface word>` when an engine step was refused. `spike device-reset` re-asks the command while the screen is not ready and ends `screen-not-ready` when `left` is above 0 or the picture heuristic still sees a popup; an unknown `left` does not block. **Sources**, published and not disassembled: the BTS SDK's `CvDLLInterfaceIFaceBase.h` (the BTS install's own copy, and Caveman2Cosmos's identical one) declares `isPopupUp` at line 45, `isPopupQueued` at 46 and `clearQueuedPopups` at 58, which count to slots 16, 17 and 27 of the screen interface; the same count puts `exitingToMainMenu` (line 167) at 115, the slot confirmed by effect for `menu`, and gives the 148 functions the module already uses as the interface's count; `CvPlayer.cpp` calls `clearQueuedPopups()` itself when the active player's turn ends (BTS SDK line 9753, Caveman2Cosmos line 12395), so the call is no decision. The slots stay `[inferred]` until a run shows each by effect. For the Python screens: `Assets/Python/EntryPoints/CvScreensInterface.py` (the screen instances and `HandleInputMap`), `Assets/Python/Screens/CvScreenEnums.py` (the ids) and the hide paths each screen class carries (named in the table). The engine's other popup calls are not used: `getDisplayedButtonPopups` returns a `std::list` of the exe's runtime, which a module with no runtime cannot read, and `popupSetAsCancelled` needs a `CvPopup*` the module does not have.

    **Coverage table**

    | Popup or screen | Covered | How, or why not |
    |---|---|---|
    | Popups still waiting in the queue (any kind) | closed | `clearQueuedPopups()`, the call the game makes at the end of a turn; none is answered |
    | Dawn of Man screen | closed | Python screen `CvDawnOfMan`, `CyGInterfaceScreen("CvDawnOfMan", DAWN_OF_MAN).hideScreen()` |
    | Tech splash screen | closed | `techSplashScreen.getScreen().hideScreen()` (`CvTechSplashScreen.py` line 225) |
    | Domestic advisor | closed | `CyGInterfaceScreen("DomesticAdvisor", DOMESTIC_ADVISOR).hideScreen()` (`CvDomesticAdvisor.py`) |
    | Military advisor, info screen, victory screen, intro movie screen | closed | the instance's own `hideScreen()` (`CvMilitaryAdvisor.py` line 95, `CvInfoScreen.py` 473, `CvVictoryScreen.py` 89, `CvIntroMovieScreen.py` 79) |
    | Espionage advisor, corporation screen | closed | `getScreen().hideScreen()` (`CvEspionageAdvisor.py` line 56, `CvCorporationScreen.py` 88) |
    | Space ship screen | closed | `CyGInterfaceScreen("SpaceShipScreen", SPACE_SHIP_SCREEN).hideScreen()` |
    | Choice popups the engine shows (choose research or production, free colony and the like) | left, reported in `left` | closing one without choosing is not something the published API offers (no close call, and the module never answers); the game re-asks as it normally does |
    | Other modal engine popups already on screen (confirmations, event popups, text popups, diplomacy) | left, reported in `left` | no published close call that takes no `CvPopup*`; `popupSetAsCancelled` needs the pointer, which only `getDisplayedButtonPopups` yields and only as a runtime `std::list` |
    | Tech chooser | left, counted in `left` | it asks the player to choose a research; never hidden |
    | Foreign advisor, finance advisor, religion, civics, replay, hall of fame, top civs, wonder, era and victory movie screens, pedia | left, counted only if listed | no hide path was found in the shipped Python (the foreign advisor is `CvExoticForeignAdvisor`, which has neither `hideScreen` nor `getScreen`); they are not hidden blind |
    | Options screen, world builder screens, main interface | never touched | not popups: the player's own screens |
    | A mod's own popups or screens (Caveman2Cosmos welcome screens and the like) | left | not in the shipped Python; the queue clear covers them only while they are still queued |
    | Network, PBEM and hotseat games | refused | every command is single player only (AUT-001) |

    `[gap]` until a live run: whether `CyInterface.isScreenUp(id)` answers for these ids (when it raises, only the Dawn of Man screen is hidden, and `left` is unknown); whether `hideScreen()` is safe on every listed screen; slots 16, 17 and 27 by effect.

    **Live run, 2026-12-14 (Steam, Caveman2Cosmos, the 232x224 save at its first turn; run folder `work/profile-runs/wpf-20261214e`, automation sha256 beginning 28dff98a).** Five `dismiss-popups` calls, every one `result=called` with no Python error and no fault [observed: loader log; observed: PythonErr.log]:
    - first call, Dawn of Man up: `closed=1 cleared=1 left=1`, and the capture just after still showed the Dawn of Man screen [observed: capture];
    - second call, 9 s later: `closed=1 cleared=1 left=1`, and the next capture showed no popup [observed: capture];
    - third and later calls: `closed=0 cleared=1 left=0` [observed: loader log].
    What this settles: `isScreenUp(id)` answers (`left` was a number every time, never `unknown`); `hideScreen()` closed the Dawn of Man screen without a fault, but the first call's hide did not take effect before the capture and a second call was needed [observed: capture] (whether the first was too early or the hide is deferred is `[inferred]` open); slot 27 (`clearQueuedPopups`) was called five times with no fault (`cleared=1`); slots 16 and 17 answered, and `left` went from 1 to 0 as the screen went [observed: loader log]. Still `[gap]`: slot 27 dropping a queued popup by effect (no popup was seen queued), the split of `left` between the slots and the screen count, and `hideScreen()` on the other listed screens. `reveal-map` answered `count=51968` (every plot of the 232x224 map) in 0.7 s and 0.02 s on a second call [observed: loader log].

    **Repeat.** `dismiss-popups` is asked again while it reports `left` above 0, at most four asks, two seconds apart (`automation_log.repeat_dismiss`; `--dismiss-repeats` and `--dismiss-gap` on `spike device-reset` and on `new-game`), and stops at once on an ask that was refused, did not answer or reports `left` unknown. It is done in the harness and not inside `automationDismissPopups`, because run 5 saw `closed=1 left=1` twice, nine seconds apart, before `closed=0 left=0`: the hide was still not visible some seconds after the call, and a loop inside one Python call cannot wait for a frame; the cause (a frame's delay, or a screen that needs a second hide) is not observed, and the harness's repeat covers both. `new-game` makes the same bounded repeat, so a start screen is not left up for the next step. **Live, run 6 (2026-12-14, Steam, `wpf-20261214f`, through `spike device-reset`):** on the first route the repeat asked three times, 2.75 s apart: `closed=1 cleared=1 left=1`, `closed=1 cleared=1 left=1`, then `closed=0 cleared=1 left=0`. It stopped there, and the screen-ready check passed on its first poll (5.4 s). The second route needed one ask (`closed=0 cleared=1 left=0`) [observed: loader log; observed: verdict]. The Dawn of Man screen again needed a second hide, as in run 5, and the repeat now covers that without a person. `new-game`'s repeat was not run (this run loaded a save).

11. **A test run gets past its popups by itself.** Owner, 2026-12-27: "We may just need a more robust way of dealing with popups. Accepting city founding popups, automatically completing/closing random events (one showed up during the test), etc." Unlike decisions 7 and 10, in a test run a choice may be made automatically. It is never made in a game the owner is playing. `dismiss-popups` itself is unchanged and answers nothing.

    **Where and when.** `harness/popups.py` (`PopupPolicy`), with its in-game half `harness/popup_policy_ingame.py`, sent as a write request through the console; no module or AgentRepl change. It is off by default: a driver builds a policy for its run and calls `prepare` (after the game is up, after every load and before every turn it ends) and `disarm`. Every send is refused unless that run holds the run lock and the game up is proven to be the run's own (`own_game`), so an attached developer's game is refused; in the game a network, hotseat or PBEM game is refused. The policy lasts 1800 s after the last `prepare` and then puts itself back (a BUG `gameUpdate` handler). Loading a save or starting a game ends it at once (BUG `OnLoad` and `GameStart` handlers): the wrapped functions are put back and nothing of the earlier game's options or cities is written into the new one. A run that studies a kind keeps it (`keep=(...)`).

    **Order: prevent, then answer in advance, then the operator.** Each prevention and answer is logged with its kind and choice. An engine popup already on screen cannot be answered: the published Python has no call for it (the exe's popup buttons are not exposed, and `CyMessageControl` has no event send). A run therefore arms before the popup is raised. `name_left` names what stays up.

    | Popup | Raised by | Kind | What the policy does |
    |---|---|---|---|
    | Random event or quest | `CvPlayer::trigger` (DLL), from `CvPlayer::doEvents` | `events` | prevented: `GAMEOPTION_NO_EVENTS`, which `doEvents` reads every turn |
    | City name | `CvEventManager.onCityBuilt` (Python `CyPopup`) | `city_names` | prevented: the naming method is replaced in memory; the city keeps its default name |
    | Keep or raze a captured city | `CvPlayer::acquireCity` (DLL) | `city_capture` | prevented: `GAMEOPTION_NO_CITY_RAZING`, so the city is kept; a liberation gift still asks (operator) |
    | Feats, start text, turn-0 civics, wonder, religion and project movies, tech splash, other Python popups and dialogs | `CyPopupInfo.addPopup`, `CyPopup.launch` | `python_popups` | prevented: not raised |
    | Screens the DLL raises through Python (era movie, space ship, and the others of `CvScreensInterface`) | `CvPlayer`, `CvCity` (DLL) | `screens` | prevented: the show function does nothing |
    | Great Person display | BUG `greatPersonBorn` handler | `great_person` | prevented: the handler is replaced |
    | What to research | `CvPlayer::doResearch`, `CvTeam::setHasTech` (DLL) | `research` | answered in advance: with none queued, the dearest technology that can start now and gives no free technology |
    | What to produce | the game asks for a city with no order | `production` | answered in advance: production automation on for such a city |
    | Diplomacy opened by an AI | `AI_doDiplo` (DLL), shown by `CvDiplomacy` | `diplomacy` | answered: the screen is closed on the next game update with `CyDiplomacy().closeScreen()`, nothing accepted |
    | Disband or keep a city taken without conquest (not a trade) | `CvPlayer::acquireCity` | none | operator; a queued one is dropped by `dismiss-popups`, which keeps the city |
    | Vote, secretary election, religion pick, leader trait, free technology, tribute offered, a save's migration notices at load | DLL | none | operator; a queued one is dropped by `dismiss-popups` |

    The two game options are saved with the game, so a save a run makes carries them, and two runs compared (AUT-006) need the same policy. `disarm` puts back the options, the automation it turned on and every replaced function; a research order stays. Sources: Caveman2Cosmos's `CvPlayer.cpp`, `CvPlayerAI.cpp`, `CvTeam.cpp`, `CvDLLButtonPopup.cpp` and the Python registrations (read at `f2dc2fb7c`), and the installed mod's Python. Tested offline with a fake game (`tests/harness/test_popups.py`). **First run in the game, 2026-12-27** (a `civ4-great-projects` driver run, `m4b-20261227-090502`): all nine kinds armed with no `failed` line, the assignments to `CyPopup` and `CyPopupInfo` included, and the policy ended itself at each load and was ended by the run `[observed: run log]`. Seen acting: the two game options set for events and razing, a technology queued for research, a city's default name kept, a city's production automated, and the Great Person display, an era movie and the technology splash not shown `[observed: run log]`. No other kind of popup, diplomacy among them, was seen being prevented or answered. Still `[gap]`: that the two game options take effect (the log shows only that they were set), that a diplomacy screen closes safely, and that the console runs while a popup is up.

## Consequences

### Positive

- An agent can start a game at any size with a map script and the settings it needs, with no person at the menu; the first launch to `context: game` took 20 to 30 s.
- The route used no read of the exe's Custom Game launch path and no internal call: the key is the game's own, written by the game into its ini.
- The honoured settings are observed, so a later run can compare a read-back with the request and stop on a difference.

### Negative

- Only Steam and Caveman2Cosmos were tried. GOG, stock Beyond the Sword and any other mod's map scripts are `[gap]`, and the wrapper script's behaviour with a map script that reads options we did not pin is unobserved.
- Whether `maprandseed` makes a map repeatable was not tried `[gap]`; until it is, a pair needing the same map must go through a save.
- Three settings cannot be judged (map options, seed, player count), and the human count read-back gives nothing in this build, so those are not guarded.
- The route depends on an ini key the game's own ini carries: a game version that drops it is `quickstart-not-honoured`, with exit 16 as the only stop.
- The fixed cost is the wait for the game to reach the menu and a game, which was 20 to 30 s here, plus a quit.

## Alternatives Considered

### Alternative 1: A template save plus `regenerateMap()`
**Description**: load a stored save and regenerate its map in the running game.
**Pros**: no start-up key; repeatable seed handling already in the console.
**Cons**: `regenerateMap()` keeps the grid and the map script, so a template fixes both and a size or script cannot be chosen unattended.
**Rejection Reason**: it cannot do what the route is for. It stays for repeats inside a running game (AUT-002 Decision 8).

### Alternative 2: Reverse-engineer the Custom Game launch path
**Description**: read the exe's own new-game path and call it.
**Pros**: any setting, with no wrapper script.
**Cons**: the most reverse engineering, a per-build signature and a calling convention to verify.
**Rejection Reason**: not needed now that the start-up key works as a black box (CEF-005 Alternative 5). It stays deferred, only if the owner asks.

### Alternative 3: The operator starts the game at the menu
**Description**: the harness waits for a person to start a game and then reads it.
**Pros**: no start-up key and no wrapper script.
**Cons**: not unattended.
**Rejection Reason**: kept only as the `--start operator` fallback of `spike make-save`.

## Spike and Verification Obligations

- **Met on Steam under Caveman2Cosmos** (2026-12-14): a game reached `context: game` with every requested setting honoured, a clean module quit, the ini restored and the size probe removed `[observed: run log]`.
- **Open:** a repeat of the map under `maprandseed`; GOG; a read-back for the human count and a read-back of the map options that names what the game reports; a run of `new-game` whose result is exit 16, to check the stop (a native test covers the exit word, not a live refusal).
- **Met on Steam** (2026-12-14, through `spike device-reset`; decisions 8 and 10 have the runs): `dismiss-popups` closed the live Dawn of Man screen, its bounded repeat reaching `left=0`; `reveal-map` revealed all 51968 plots in 0.7 s, its three redraw steps ran (`audit.log`) and the minimap panel showed the map's terrain.
- **Observability:** `automationRevealMap` writes `reveal-map plots=N redraw-steps=K of 3 (names of the steps that ran)` to the console's `audit.log`; the module's result line carries only the plot count.
- **Open:** `new-game`'s dismiss repeat in game; the `[gap]`s of decision 10 (queued popups dropped by effect, the other listed screens); the cost of `reveal-map` beyond that map.

## References

- Depends on [CEF-005: The Agent-Automation Module: Absent from the Owner's Play Profile, Released Only as a Separate Developer Package](../cef/CEF-005-agent-automation-module-separate-developer-package.md) (item 20, which holds the decision; items 13 and 26).
- Related to [AUT-002: Loading a Named Save](./AUT-002-loading-a-named-save.md) (Decision 8, which points here; the loading routes a new game's save is reloaded by).
- Related to [AUT-001: The Menu Console Pump](./AUT-001-menu-console-pump-driven-from-the-loader-tick.md) (the `context` key the detection reads).
- Related to [CEF-002: Gamestate and State Classification of Every Module, Against the Loader's Multiplayer Policy](../cef/CEF-002-module-state-classification-and-multiplayer-policy.md) (the 204-row save rule of Decision 6).
- Related to [AUT-004: The Run Lifecycle](./AUT-004-run-lifecycle.md) (the module quit Decision 4 relies on).

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-14 (accepted after the live runs 3 and 5 to 7)
