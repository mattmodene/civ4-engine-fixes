# AUT-001: The Menu Console Pump: the Loader's Tick Drives AgentRepl's Poll Through a Bounded Python Call, and the Module Reads the Session Kind Itself

**Status**: Accepted
**Date**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

## Context

AgentRepl, the console that the sibling civ4-debug-tools project installs into the game's Python, is polled only by the game DLL's per-turn update event. That event fires only while a game exists, and in Caveman2Cosmos the console is not even imported at the main menu (CEF-005, Context). So an agent could not use the console until a person had loaded or started a game. The agent-automation module (CEF-005) exists in part to close that gap: it drives AgentRepl's existing `poll()` from a loader-delivered tick, so the console answers at the main menu. This is feature 1 of the module, and the one feature built so far.

The loader (civ4-mod-loader) supplies the two pieces the module needs, two host functions of the module ABI (CEF-005 item 25): `tick_register(self, fn, flags)`, a callback on the Python thread at a frame boundary at a bounded rate, never inside a heartbeat and never nested; and `python_call(self, module, function, flags, result)`, one call of a named function of a named game-path module with no arguments, an `int` or `None` result, names checked by grammar, and every refusal of the loader's Python bridge (SDK-003 items 11 and 12 in civ4-mod-loader), with an import flag (`CIVML_PYCALL_IMPORT`) that allows one `__import__` of a module not yet in `sys.modules` (SDK-003 item 14 in civ4-mod-loader). The tick is driven from the `timeGetTime` import slot (HOST-002 in civ4-mod-loader).

AgentRepl gains one additive entry point, `onMenuTick()`, which only makes `poll()` run more often, and an additive `context: menu|game|worldbuilder` status key (CDT-002 in civ4-debug-tools). Its protocol `VERSION` stays 4. `ENABLE` and `ENABLE_WRITE` stay checked by AgentRepl itself on every poll; the module never reads, writes or emulates them for this feature.

This record was held until the first live run, so that it records what was observed and not what was designed. The owner launched the game himself on 2026-12-08 at 14:00Z (a developer-launched game, which is its own go-ahead under CEF-005 item 19), with the module installed and enabled (placed by the test driver of the day). The evidence below comes from that launch's loader log (a complete log that ends in a clean exit) and from AgentRepl's own status file.

### What the live run showed

- **The session gate read `single` at the main menu, so no module enforcement of the refusal for an unknown kind at the menu was needed.** The open question was whether the loader's session gate reads "unknown" at the menu, in which case the module would have had to enforce its own network, PBEM and hotseat refusal there. `[observed: loader log]` the loader logged `core session: kind=single` and, in the same millisecond, `core session: module=automation gate verdict=active kind=single multiplayer=off`. The game was at the menu: `[observed: loader log]` the mod DLL's `CvMap::init` interposition was still waiting (`reason=not-yet-called`) at the end of the session and no map line follows it, and `[observed: AgentRepl status.txt, 2026-12-08]` `context: menu`, `turn: -1`. `[source: civ4-mod-loader core/pybridge_text.cpp]` the loader derives the kind from three pure reads of the game object (network multiplayer, PBEM, hotseat); at the menu all three are false, so the answer is single player. All 287 session-kind reads in the session returned `result=ok`.
- **`PyErr_Restore` against the real `python24.dll` works.** `[observed: loader log]` `python-bridge published`, then `python-bridge ready`, then `python-call fn=AgentRepl.onMenuTick result=ok` 287 times, with no WARN or ERROR line. `[source: civ4-mod-loader support/pyapi.cpp]` the resolver lists `PyErr_Restore` among its required names, so a `python24.dll` without it would have logged `python-bridge failed`. **Caveat:** the running build was `.dirty`. That the commit which made the name required is an ancestor of the running build is `[observed: commit history]`; that the dirty tree kept the line is `[inferred]`, not proven.
- **The pump's rate and lifecycle.** `[observed: loader log]` `tick-started interval_ms=250`, then `menu-pump answered calls=1`; 287 calls over about 72 s, roughly 4.0 Hz. The exit is clean: `lifecycle: exit-hook via=exit shutdown=delivered code=0`, then `ledger: clean-exit marked=1`.
- **A failure mode seen on the launch before it, and its recovery.** `[observed: loader log]` On the earlier launch the installed AgentRepl predated `onMenuTick`: `python-call fn=AgentRepl.onMenuTick result=not-found reason=not-defined`, then `menu-pump refused reason=console-not-found`, retried with back-off on each tick, then a clean exit. The module did not fail and did not end the process. Installing a current AgentRepl fixed it (CEF-005 item 29).
- **Not observed in that run.** The pump while a game is loaded (a second driver beside the game's own update event) has since been observed (Consequences, Negative). WorldBuilder has not been observed live `[gap]`. AgentRepl's poll throttle and its `busy` guard are what make a second driver harmless (CDT-002).

### The gap the live run did expose

The pump trusts only the loader's verdict (the module's `session_gate` read). `[source: civ4-mod-loader core/policy.cpp]` for a module of `state=none`, which the automation module is, the loader's verdict is active in a network, PBEM or unknown session whenever the profile sets `multiplayer=on` (the generated `civ4ml.ini` carries it, CMM-011 in civ4ml-manager), and is always active in hotseat. So a profile's `multiplayer=on` would let the pump drive the console in a network game, which contradicts CEF-005 item 9's refusal in network and PBEM sessions.

## Decision

We will run the menu console pump as follows, and we will read the session kind in the module itself.

1. **The pump.** On each due tick, after the session-gate read, the module calls `python_call("AgentRepl", "onMenuTick", CIVML_PYCALL_IMPORT)`. The constants are in `modules/automation/core/pump.h`. It registers its tick only when `session_gate`, `tick_register` and `python_call` are all present, logs one line per refusal reason, and backs off by doubling from 250 ms up to 30 s. The module's sidecar declares `abi_required=1.3` (the map watch of AUT-002 item 5). It calls in every context (menu, game, WorldBuilder); it has no `isGameActive` check, because AgentRepl's own throttle and `busy` guard run each request once, whichever drive serves it. The extra drive is not without effect: a request served by the tick runs inside the loader's own Python call, so a module service call it makes is refused (Consequences, Negative). The module has no option for any of this: the loader's `enabled` is its only switch (CEF-005 item 8).
2. **The module reads the session kind itself, on every tick, and does not rely on the loader's verdict alone.** The pump acts only when the kind is single player or hotseat **and** the verdict is active. Commands (`menu`, `quit` and `load-quick`, CEF-005 item 12) act only when the kind is single player, read on that tick; hotseat is refused for commands, as CEF-005 item 17 and the container rule say ("anything in a network, PBEM or hotseat game"). `multiplayer=on` lifts neither check. A refusal logs a new reason word, `gate-kind`, with the kind. This implements CEF-005 item 9; it is not a new policy, and CEF-005 item 9 states the same rule (owner, 2026-12-08).
3. **Nothing else is added.** No new gate, no new file, no new import. The check is one comparison on a value the module already reads.
4. **The module's target is `both` (exe and mod DLL).** The loader's `interpose` refuses a module without the mod-DLL target, and the command half of the module (CEF-005 item 10) interposes the game DLL's `setDLLIFace`; the pump itself needs no target change. No mod-adapter need is added, so the module is not held and starts at host start (CEF-005 item 36). One helper, `core/session_kind.h`, holds both kind rules: the pump runs in single player and hotseat, commands in single player only, and the refusal word for both is `gate-kind`. The thread is settled (the Python thread only, HOST-002 in civ4-mod-loader, "Delivery contract"), and the commands have run without fault (CEF-005 item 10). The pump has no frame-point question: it runs only Python at a frame boundary through the loader's bridge.

The owner's principle for how much protection this needs (2026-12-08): "From the user's perspective it should 'Just Work'. We don't need to keep this locked down like Fort Knox... A mod manager/loader is only as secure as the game it's running. Not to say have no concerns for security, but this is becoming excessive and cumbersome." The kind check stays because it is what item 8 already promised, it costs one comparison, and a user's own `multiplayer=on` should not silently defeat a refusal the record states.

## Consequences

### Positive

- The console answers at the main menu on the real game (observed), so an attached agent needs no person to load a game first.
- The refusal in network and PBEM games does not depend on a profile's `multiplayer=on` setting.
- The module needs no option, no file and no new import for the pump; the import allow-list stays empty.

### Negative

- The pump runs in every context, including in a game where the game's own update event also polls. `[observed: loader log]` In a live run of 2026-12-23 (local time; 2026-12-24 UTC in the log; Steam build, Caveman2Cosmos) both drives served requests in a loaded game. Of eight calls of a module service made through the console, the two made inside `AgentRepl.onMenuTick` were refused (`service-refused ... reason=nested`, `CIVML_SERVICE_ERR_PHASE`: nothing ran) and the six made outside it were answered. A caller of a module service through the console must therefore be ready to send a refused request again; the two-run replay does so under a bounded rule (AUT-006).
- Hotseat is split: the pump runs there (the console is harmless to poll), while commands are refused. A user who expects commands in hotseat will be refused.
- The kind check carries a native test obligation, met by `tests/automation/test_pump.cpp`: a verdict of active with a network, PBEM or unknown kind refuses and makes no call, and single and hotseat call.
- The pump needs a current AgentRepl; a stale one makes it retry quietly with back-off (`console-not-found`) and log, forever, until AgentRepl is refreshed.
- The `PyErr_Restore` result is inferred, not proven, until a clean-tree build is run.

## Alternatives Considered

### Alternative 1: A Python-only callback that AgentRepl registers itself
**Description**: AgentRepl installs its own hook so that `poll()` runs at the menu with no native help.
**Pros**: No loader function and no module.
**Cons**: Unproven. In Caveman2Cosmos AgentRepl is not even imported at the menu, so there is no place for it to register.
**Rejection Reason**: It cannot start before the import it would need.

### Alternative 2: A Python background thread
**Description**: AgentRepl starts a thread that polls on a timer.
**Pros**: Independent of the game's events.
**Cons**: Unsafe: game objects are not thread-safe, and the loader's Python bridge exists to keep Python calls on one thread.
**Rejection Reason**: The loader's tick runs on the Python thread at a frame boundary, which is the safe form of the same idea.

### Alternative 3: The module calls Python's C API itself
**Description**: The module resolves and calls the Python C API directly to run the console.
**Pros**: No loader change.
**Cons**: It duplicates, outside the loader, the codec and thread control that the loader centralised after a Python call once broke the game (HOST-002 rule 8 in civ4-mod-loader). It is also CEF-005 Alternative 6.
**Rejection Reason**: The bridge is the loader's; the module depends on it (CEF-005 item 25).

### Alternative 4: A native, non-Python command set instead of the console
**Description**: Skip the console; give the module native commands for everything.
**Pros**: No dependence on AgentRepl.
**Cons**: It cannot read game state, which is the console's job. It is kept only as the complement AUT-002 uses for the few acts only native code can do.
**Rejection Reason**: It does not replace the console.

### Alternative 5: Trust the loader's verdict alone
**Description**: Rely on the loader's session mode for the network and PBEM refusal, and enforce nothing in the module.
**Pros**: No module code.
**Cons**: The loader's verdict is active for a `state=none` module under `multiplayer=on`, and the profile's owner sets that.
**Rejection Reason**: It lets a user's setting defeat CEF-005 item 9. Enforcing a module check only if the gate read unknown at the menu would also have been moot, because the gate read `single`.

## References

- Depends on [CEF-005: The Agent-Automation Module: Absent from the Owner's Play Profile, Released Only as a Separate Developer Package](../cef/CEF-005-agent-automation-module-separate-developer-package.md) (items 9, 11, 19, 25; this record implements item 9).
- Depends on the loader's records, cited by identifier: SDK-001, SDK-002 and SDK-003 (items 11, 12 and 14) in civ4-mod-loader; HOST-002 in civ4-mod-loader.
- Related to CDT-002 in civ4-debug-tools (the `onMenuTick` entry point, the `context` key and the two additive command functions).
- Related to [the AUT index](./INDEX.md): AUT-002 (loading a named save) and [AUT-004](./AUT-004-run-lifecycle.md) (the run lifecycle).

## Metadata

- **Owner**: Project maintainer
- **Approved By**: Matt Modene (the maintainer), 2026-12-08 (the session-kind rule and CEF-005 item 9)
