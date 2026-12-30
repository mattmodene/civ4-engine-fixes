"""The phases of the latitude session as data: `sitting1(s)` (S1-A..S1-J, runbook steps 1-42) and `sitting2(s)`.

Step ids carry the runbook number (`S1-D.09` is step 9 of phase D). Each `Act` is AGENT (a command or a check the script runs),
OPERATOR (one in-game action, detected from the game where it can be, shown as one `>>> OPERATOR` block) or WATCH (only waits for the game or the launch helper; no block). The label of an act is what `--dry-run` prints,
so a command act's label is the command itself.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable

import latitude_checks as chk
from guided import settings as gset
from guided.prompts import Ask
from guided.runner import AGENT, OPERATOR, WATCH, Act, Step  # Step: also annotated for a re-run (annotate below)


def show(s, argv: list[str]) -> str:
    out = []
    for a in argv:
        a = "civ4-test" if a == s.ct else a
        out.append(f"'{a}'" if " " in a else a)
    return " ".join(out)


def cmd(s, argv: list[str], ok: tuple[int, ...] = (0,), what: str = "", only_if: Callable[[], bool] | None = None) -> Act:
    """A driver command as an act. `only_if` is read from the real state at run time; when it says no, the command is skipped
    and the skip is said (the swap-back of a session that never swapped, so `--restore` is safe in any state)."""
    def run(_c, a=argv) -> str | None:
        if only_if is not None and not only_if():
            return f"skipped (nothing to undo): {what}"
        s.cmd(a, ok, what)
        return None
    return Act(AGENT, show(s, argv), run)


def do(label: str, fn: Callable[[], str | None], kind: str = AGENT, detail: tuple[str, ...] = ()) -> Act:
    return Act(kind, label, lambda _c: fn(), tuple(detail))


def step(sid: str, ph: str, title: str, acts: list[Act], risky: bool = False, reconcile=None) -> Step:
    return Step(sid, ph, title, acts, risky=risky, reconcile=(lambda c: reconcile(c)) if reconcile else None)


# ------------------------------------------------------------------------------------------------ shared bricks

def hash_acts(s) -> list[Act]:
    def check() -> str:
        bad = [k for k, (path, want) in s.p["stage_hashes"].items() if s.file_sha(path) != want]
        if bad:
            from guided.runner import Stop
            raise Stop("staged input(s) differ from the plan's hashes: " + ", ".join(bad),
                       "NEXT: restage as the runbook § 1 says (after `pgrep -x make` prints nothing), update the plan, then --resume")
        return f"{len(s.p['stage_hashes'])} staged files equal the plan's sha256"

    def pair() -> str:
        from guided.runner import Stop
        st = s.status()
        dll, pdb = s.dll_pair()
        f, sh = s.p["fork"], s.p["ship"]
        ok = {(f["dll_sha"], f["pdb_sha"]): "fork", (sh["dll_sha"], sh["pdb_sha"]): "shipped r11687"}
        if (dll, pdb) not in ok:
            raise Stop(f"the installed DLL pair matches neither the fork nor the shipped pair (dll {dll[:12]}, pdb {pdb[:12]})",
                       "NEXT: the operator checks Assets/CvGameCoreDLL.*; nothing is swapped over an unknown pair")
        return f"installed pair is the {ok[(dll, pdb)]} pair; swap outstanding: {st.swap_outstanding}"
    return [do("check the sha256 of every staged file against the plan", check), do("check the installed DLL pair (fork or shipped)", pair)]


def start_status(s) -> list[Act]:
    def f() -> str:
        from guided.runner import Stop
        st = s.status()
        if (st.game_running or st.game_state == "lingering") and not s.game_is_ours():
            raise Stop("a game runs or lingers: the session never starts over a running game", "NEXT: the operator quits it; `civ4-test status` shows when it is gone; --resume")
        return f"game not running; run lock {st.run_lock or '?'}; swap outstanding {st.swap_outstanding}"
    return [do("civ4-test status (no game; run lock and swap read)", f),
            do("AgentRepl ENABLE and ENABLE_WRITE on? If not: `>>> OPERATOR: run civ4-test repl on --write` (the script never creates either file), then re-check",
               s.ensure_switch)]


def clean_start_step(s, sid: str, ph: str) -> Step:
    """The sitting starts on a machine the harness left nothing on: no profile run open but this run's own
    (its profile is applied by the next step, which saves what is applied now and puts it back at the end)."""
    return step(sid, ph, "nothing of an earlier harness run is left (no other profile run)",
                [do("civ4-test status: the run lock free or this run's", lambda: s.require_clean_start())])


def end_run_step(s, sid: str, ph: str, title: str = "end the profile run: put back the profile applied before it (civ4ml-manager removes the test profile's files)") -> Step:
    return step(sid, ph, title, [do("remove the probe map script if this run placed it (its ledger in the run folder)", lambda: s.remove_probe_map()),
                                  cmd(s, s.profile_cli("restore"), what="profile restore", only_if=s.run_started),
                                  do("civ4-test status: no run lock", lambda: s.require_no_run_lock())],
                risky=True, reconcile=s.reconcile_end_run)


def apply_profile_step(s, sid: str, ph: str, title: str, probe_map: bool = False) -> Step:
    acts = [do("place the probe map script in the game's PublicMaps (ledgered; the harness's own placement)", lambda: s.place_probe_map())] if probe_map else []
    return step(sid, ph, title, acts + [do("profile apply (the shipped profile), then profile status --expect-run",
                                           lambda: s.apply_profile_config(s.profile_key("shipped"), s.shipped_specs()))],
                risky=True, reconcile=s.reconcile_apply_profile)


def rewrite_profile_step(s, sid: str, ph: str, title: str, off: list[str] | None = None, ini: str | None = None) -> Step:
    """Change the shipped profile's module set or ini while the mod-DLL swap stays outstanding: the run's test profile is written again
    with the module configured off or the overlay ini's keys, and applied (civ4ml-manager changes what differs; the swap is not touched)."""
    return step(sid, ph, title, [do("profile apply (the shipped profile, rewritten), then profile status --expect-run",
                                    lambda: s.apply_profile_config(s.profile_key("shipped", off or [], ini), s.shipped_specs(off or [], ini)))],
                risky=True, reconcile=s.reconcile_rewrite_profile(off or [], ini))


def no_loader_step(s, sid: str, ph: str, title: str) -> Step:
    """The stock control: the run's test profile with nothing in it, applied (the loader and the modules leave the game folder)."""
    return step(sid, ph, title, [do("profile apply (nothing), then profile status --expect-run", lambda: s.apply_profile_config("none", []))],
                risky=True, reconcile=lambda _c: "done" if s.profile_in_place("none") else "redo")


LAUNCH_HEADERS = {   # the one-line status header of each launch: which DLL and loader state, and what the launch is for
    "L1": "(fork DLL): reference run", "L2": "(shipped r11687 DLL): adapter run", "L3": "(shipped DLL): cold load, LAN, PBEM",
    "L4": "(shipped DLL, adapter off): no-adapter run", "L5": "(shipped DLL, no loader): stock control",
    "P1": "(shipped DLL, no mod): stock BTS probe", "N1": "(shipped DLL, multiplayer=on): network game",
    "N2": "(shipped DLL, multiplayer=off profile): single player then network", "MT": "(shipped DLL, map-trace profile): map-trace test build",
}


def launch_step(s, sid: str, ph: str, launch: str, no_shim: bool = False, no_mod: bool = False, profile: str = "shipped",
                announce: Ask | None = None, follows: str = "") -> Step:
    """`announce`: the operator's instruction for the step that follows, printed when the game is started (the console answers only
    once a game runs, so the operator would otherwise reach the main menu with no prompt).
    `no_mod` (the unmodded BTS): the game has no AgentRepl console (it is installed only in the C2C mod), so the readiness signal is
    the game process and the loader's log, never the console. `follows`: the step that needs this game; a resumed run launches
    again when this step is done, its game is gone and `follows` is not done."""
    ready = "the game process and the loader log are the readiness signal; stock BTS has no console" if no_mod else "the console is the readiness signal"
    st = step(sid, ph, f"launch {launch} (launch_hold in the background; {ready})",
              [do(f"profile status --expect-run, then python3 -I launch_hold.py --run-dir <run folder> {'--no-mod ' if no_mod else ''}[background]"
                  + ("" if no_mod else "; once the console answers, C2C_CENSUS_RNG_SEED and C2C_CENSUS_OUT are set in the game through it")
                  + ("  (then prints the operator's next instruction before it waits)" if announce else ""),
                  lambda: s.launch(launch, no_shim, no_mod, profile, header=LAUNCH_HEADERS.get(launch, ""), announce=announce,
                                   console=not no_mod))],
              risky=True, reconcile=s.reconcile_launch)
    if follows:
        st.stale = lambda _c: s.launch_lost(follows)
    return st


def collect_step(s, sid: str, ph: str, launch: str, pylog: bool = True, docs_logs: bool = False) -> Step:
    """`docs_logs` (stock BTS: no mod, so no `c2c logs collect`): PythonDbg.log and PythonErr.log are copied from the game's own Logs folder."""
    return step(sid, ph, f"{launch}: wait for the game to end, collect the logs", [
        do("OPERATOR quits to the desktop: Exit Game (detected through `civ4-test status`; the game is never signalled)",
           lambda: s.quit_wait(launch), kind=OPERATOR),
        do("wait for the launch helper to finish (it puts the ini back as its last act)", lambda: s.wait_launcher(launch), kind=WATCH),
        do(f"collect-logs.sh {launch} --out <work>/{launch}/loader; "
           + (f"copy PythonDbg.log and PythonErr.log of the game's Logs folder to <work>/{launch}/pylog" if docs_logs else f"c2c logs collect wpg1s1-{launch}"),
           lambda: s.collect(launch, pylog, docs_logs))])


def ask_new(s, launch: str, text: str, dest: str, kind: str | None = None, reached: str | None = None,
            want: gset.Expected | None = None, required: bool = False, scenario: bool = False) -> list[Act]:
    """The operator starts a new game. With `want`, the game is taken only when its settings are the plan's (a wrong one is told
    and waited past: no census, no save) and what the console cannot read is confirmed by an ack. `required`: a generation with
    no SpaceStrip census is a STOP, not a `[gap]` in a passing step."""
    return [do("OPERATOR: " + text + (" [settings checked through the console]" if want is not None else ""),
               lambda: s.ask_game(launch, text, want, kind, reached, scenario=scenario), kind=OPERATOR,
               detail=tuple(want.lines()) if want is not None else ()),
            do(f"COPY the SpaceStrip census to {launch}/spacestrip-{dest}.json", lambda: s.gen_copy(launch, dest, required))]


# The planned game (runbook § 1): C2C, Custom Game, SpaceStrip, Small, sea level Medium, climate Temperate, 1 human and 3 AI, the
# inner profile of the first accepted game. A plan may override any member in its optional `game_settings` object.
#
# The script name: the installed map script is the stub `C2C_FlexibleSpace.py` over the `cmlpack_flexible_space/` package (before 2026-12-03 `C2C_SpaceStrip/`; the first live
# run's PythonDbg.log: `load_module C2C_FlexibleSpace`, then `[C2C-SpaceStrip] stub Flexible Space found the package`), and the
# game reports the stub's file name. Both names are accepted; the engine's answer for a SpaceStrip game is unproven (see the
# report of 2026-12-03), so a plan can set `game_settings.script` to the one name seen.
MAIN = gset.Expected(script="C2C_FlexibleSpace|C2C_SpaceStrip", world="WORLDSIZE_SMALL", sealevel="SEALEVEL_MEDIUM",
                     climate="CLIMATE_TEMPERATE", humans=1, ai=3,
                     profile_note="the inner profile you used before (you confirm it once; later games are compared with it)",
                     labels=(("script", "C2C_FlexibleSpace (the menu lists the space strip map under this name)"),
                             ("world", "Small"), ("sealevel", "Medium"), ("climate", "Temperate")))
# The optional World Builder scenario step of L4. The install may have no PrivateMaps folder (the operator's has none): a scenario saved
# in the World Builder is in Saves/WorldBuilder (WBQuickSave.CivBeyondSwordWBSave), started with Custom Scenario.
SCENARIO_ASK = ("OPTIONAL: Exit to Main Menu -> Custom Scenario -> a World Builder map: a .CivBeyondSwordWBSave in Saves/WorldBuilder "
                "(for example WBQuickSave) or in PrivateMaps, wherever your install has it -> Start; `@ACK@ not offered` to skip")
NEW_GAME = "Main Menu -> Custom Game (C2C) -> set exactly the settings below -> Start; do nothing after turn 0 shows"


def want(s, **override) -> gset.Expected:
    """The planned game for this run (the plan's `game_settings` over MAIN), then `override` for a path that differs
    (hotseat has two humans and no AI count)."""
    return dataclasses.replace(gset.from_plan(MAIN, s.p.get("game_settings")), **override)


# The players each kind of game is expected to have, FROM THE PLAN (runbook steps 23, 29 and 30; session plan G1-MP-1, MP-4, MP-7,
# MP-2): single player 1 human and 3 AI (the planned game); hotseat "2 human players" (the AI count is not given); network "host
# alone with 3 AI" in sitting 1 (MP-1) and "host alone" in sitting 2 (MP-2, MP-10; no AI count). PBEM: the plan says only "new
# game, same map settings, turn 0" and names no player count, so none is checked for PBEM (None): the operator block says so and the
# step's evidence records what the game reported. A plan's `game_settings` humans/ai still override the single and network rows.
KIND_PLAYERS: dict[str, tuple[int | None, int | None]] = {
    "single": (1, 3), "hotseat": (2, None), "network": (1, 3), "network-alone": (1, None), "pbem": (None, None)}
PBEM_PLAYERS_NOTE = "not checked: the plan names no player count for PBEM (what the game reports is recorded)"


def want_kind(s, kind: str) -> gset.Expected:
    """The expected game for a kind of game (`KIND_PLAYERS`): the planned map settings with that kind's players."""
    humans, ai = KIND_PLAYERS[kind]
    base = want(s)
    if kind in ("single", "network"):   # the same 1 + 3 as the planned game, so a plan's game_settings humans/ai carry over
        return base
    return dataclasses.replace(base, humans=humans, ai=ai, players_note=PBEM_PLAYERS_NOTE if kind == "pbem" else None)


def ask_for(s, step_id: str, text: str, w: gset.Expected | None = None, not_offered_ok: bool = True) -> Ask:
    return Ask(step_id, text, tuple(w.lines()) if w is not None else (), not_offered_ok)


# ------------------------------------------------------------------------------------------------ sitting 1

def sitting1(s) -> list[Step]:
    p = s.p
    S: list[Step] = []
    A = "S1-A"
    S.append(step(f"{A}.01", "A", "starting state: game, ledger, swap, console", start_status(s)))
    S.append(step(f"{A}.02", "A", "hash checks (stage, installed DLL pair)", hash_acts(s)))
    S.append(step(f"{A}.03", "A", "c2c logs status; make idle", [
        do("c2c logs status (profile fully applied; the script turns it on if not)", lambda: s.c2c_logs_ready()),
        do("pgrep -x make prints nothing", lambda: s.no_make())]))
    S.append(step("S1-B.05", "B", "SpaceStrip: back up the installed copy, install the plots-per-cell version (agent, owner approved 2026-12-03)", [
        do(f"cp -a {p['spacestrip_dir']} {p['spacestrip_backup']}  (never over an existing backup)", lambda: s.backup_spacestrip()),
        cmd(s, ["python3", "-I", p["install_py"], "install", "--census", "--force", "--mod-dir", p["mod_dir"]], what="SpaceStrip install"),
        cmd(s, ["python3", "-I", p["install_py"], "install", "--census", "--dry-run", "--mod-dir", p["mod_dir"]], what="SpaceStrip install --dry-run (unchanged check)")],
        risky=True, reconcile=lambda c: s.reconcile_spacestrip()))
    S.append(step("S1-C.07", "C", "collect logs of the old shipped profile", [do("collect-logs.sh F --out <work>/00-old-M/loader (exit 1: nothing found, fine); c2c logs collect wpg1s1-00-old",
                                                                                lambda: s.collect("00-old-M"))]))
    S.append(clean_start_step(s, "S1-C.08", "C"))
    S.append(apply_profile_step(s, "S1-D.09", "D", "apply the shipped profile as the run's test profile, fork DLL still in place"))
    S.append(step("S1-D.10", "D", "check the run's profile is in place", [do("civ4-test profile status --expect-run: the shipped profile applied, no drift",
                                                                              lambda: s.shipped_profile_in_place())]))

    # L1
    w_main = want(s)
    S.append(launch_step(s, "S1-E.12", "E", "L1", announce=ask_for(s, "S1-E.13", NEW_GAME, w_main)))
    S.append(step("S1-E.13", "E", "L1: operator starts the game; the script copies the census, takes the oracle census, saves oracle-t0",
                  ask_new(s, "L1", NEW_GAME, "oracle", want=w_main, required=True) + [
                      do("civ4-test spike row-census --out wpg1s1-oracle.json --name oracle-t0 --seed <seed>",
                         lambda: s.census("wpg1s1-oracle.json", "oracle-t0")),
                      do("console save: wpg1-oracle-t0 (write mode)", lambda: s.make_save("wpg1-oracle-t0", "oracle"))]))
    S.append(collect_step(s, "S1-E.15", "E", "L1"))
    S.append(step("S1-E.17", "E", "L1 checks: G1-07 part 2 and the plots-per-cell read-back on the fork", [
        do("evaluate G1-07b and WPM1 from the L1 logs; a FAIL or a [gap] here halts the run before the swap", lambda: s.eval_l1_gate())]))

    # swap
    S.append(step("S1-F.18", "F", "swap the mod DLL to the shipped r11687 (standing approval 2026-12-03, ledgered, backup first)", [
        do("civ4-test status: game not running", lambda: s.require_idle()),
        cmd(s, s.swap_argv(True), what="swap-dll --dry-run"), cmd(s, s.swap_argv(False), what="swap-dll")],
        risky=True, reconcile=s.reconcile_swap))
    S.append(step("S1-F.19", "F", "swap read-back: hashes and ledger; the profile applied again for the shipped DLL's PDB map", [do("sha256 of the installed pair equals the shipped pair; swap outstanding", lambda: s.swap_readback()),
                                                                         do("profile apply again: civ4ml-manager writes the PDB map of the DLL now installed", lambda: s.apply_profile_config(s.profile_key("shipped"), s.shipped_specs())),
                                                                         cmd(s, s.profile_cli("status", "--expect-run"), what="profile status --expect-run")]))

    # L2
    g20 = "Main Menu -> Custom Game (C2C) -> the same settings as L1, the ones below -> Start; leave it at turn 0"
    S.append(launch_step(s, "S1-G.20a", "G", "L2", announce=ask_for(s, "S1-G.20", g20, w_main)))
    S.append(step("S1-G.20", "G", "L2: new game 1, census, saves t0 and t1 (all through the console)",
                  ask_new(s, "L2", g20, "gen1", want=w_main, required=True) + [
                      do("civ4-test spike row-census --out wpg1s1-adapter-t0.json --name adapter-t0 --seed <seed>", lambda: s.census("wpg1s1-adapter-t0.json", "adapter-t0")),
                      do("console save wpg1-adapter-t0; play one turn (setAIAutoPlay 1); console save wpg1-adapter-t1",
                         lambda: (s.make_save("wpg1-adapter-t0", "t0"), s.play_one(), s.make_save("wpg1-adapter-t1", "t1"))[-1])]))
    S.append(step("S1-G.22", "G", "G1-01 parity compare (game idle)", [
        do("row-compare wpg1s1-oracle.json wpg1s1-adapter-t0.json --latitude-only", lambda: s.compare("wpg1s1-oracle.json", "wpg1s1-adapter-t0.json", "rc_parity_lat")),
        do("row-compare wpg1s1-oracle.json wpg1s1-adapter-t0.json (full)", lambda: s.compare("wpg1s1-oracle.json", "wpg1s1-adapter-t0.json", "rc_parity_full", latitude_only=False, keep_output=True)),
        do("row-compare wpg1s1-oracle.json wpg1s1-adapter-t0.json --rows (band ends 0..6 and E-7..E-1, space rows E..H-1)",
           lambda: s.compare_bands("wpg1s1-oracle.json", "wpg1s1-adapter-t0.json", "rc_parity_band"))]))
    w_hot = want_kind(s, "hotseat")
    S.append(step("S1-G.23", "G", "MP-4: hotseat", ask_new(s, "L2", "Exit to Main Menu -> Multiplayer -> Hotseat: 2 human players, the same options -> Start; say nothing after turn 0",
                                                           "hotseat", kind="hotseat", reached="hotseat", want=w_hot)))
    S.append(step("S1-G.24a", "G", "start path: Play Now", ask_new(s, "L2", "Exit to Main Menu -> Play Now (C2C; SpaceStrip if offered, else any script that declares rows); stop at turn 0",
                                                                   "playnow", reached="playnow")))
    S.append(step("S1-G.24b", "G", "start path: Regenerate Map (the script calls regenerateMap itself)", [
        do("CyGame.regenerateMap() through the console with NO in-game budget (`#@ budget none`, write mode) when canRegenerateMap "
           "(single player, turn 0, no scenario); done only when the game shows a new map and PythonErr.log has no new exception", lambda: s.regen()),
        do("COPY the SpaceStrip census to L2/spacestrip-regen.json (required: a regeneration with no census is a STOP)", lambda: s.regen_census())]))
    S.append(collect_step(s, "S1-G.25", "G", "L2"))
    S.append(step("S1-G.26", "G", "L2 checks: G1-01, G1-07a, MP-4, MP-5, MP-6, MP-8, START, WPM1, WPL2, CLASS", [
        do("evaluate the L2 logs and the parity result; a FAIL (or a [gap] the plan does not expect) halts before L3", lambda: s.eval_one(s.eval_l2_all, "L2"))]))

    # L3
    load_t1 = f"Main Menu -> Load Game -> {s.sname('wpg1-adapter-t1')}, then wait"   # the save a re-run of the new game made, if one did
    S.append(launch_step(s, "S1-H.27", "H", "L3", announce=Ask("S1-H.27b", load_t1, (), False)))
    S.append(step("S1-H.27b", "H", "L3: cold load of adapter-t1, verified through the console",
                  [do("OPERATOR: Main Menu -> Load Game -> wpg1-adapter-t1 (first action of the process); then wait", lambda: s.load_save("wpg1-adapter-t1", "t1", "Main Menu -> Load Game -> wpg1-adapter-t1"), kind=OPERATOR),
                   do("civ4-test spike row-census --out wpg1s1-coldload.json --name coldload (no seed)", lambda: s.census("wpg1s1-coldload.json", "coldload", seed=False)),
                   do("row-compare wpg1s1-adapter-t0.json wpg1s1-coldload.json --latitude-only", lambda: s.compare("wpg1s1-adapter-t0.json", "wpg1s1-coldload.json", "rc_coldload"))]))
    S.append(step("S1-H.29", "H", "MP-1 and MP-3: LAN host, save, reload as network", [
        do("OPERATOR: " + "Exit to Main Menu -> Multiplayer -> LAN (or Direct IP): host alone with 3 AI, the same settings -> Start [settings checked through the console]",
           lambda: s.ask_game("L3", "Exit to Main Menu -> Multiplayer -> LAN (or Direct IP): host alone with 3 AI, the same settings -> Start; stop at turn 0",
                              want_kind(s, "network"), "network", "lan"), kind=OPERATOR, detail=tuple(want_kind(s, "network").lines())),
        do("COPY the SpaceStrip census to L3/spacestrip-net.json", lambda: s.gen_copy("L3", "net")),
        do("console save wpg1-net-t0 (a network game: if the game refuses, [gap])", lambda: s.make_save_soft("wpg1-net-t0", "net")),
        do("OPERATOR: " + "Exit to Main Menu -> Multiplayer -> LAN -> Load Game -> wpg1-net-t0",
           lambda: s.load_save_soft("wpg1-net-t0", "net", "Exit to Main Menu -> Multiplayer -> LAN -> Load Game -> wpg1-net-t0"), kind=OPERATOR)]))
    S.append(step("S1-H.30", "H", "MP-7: PBEM", ask_new(s, "L3", "Exit to Main Menu -> Multiplayer -> PBEM -> new game, the same map settings; stop at turn 0", "pbem", kind="pbem", reached="pbem",
                                                         want=want_kind(s, "pbem"))))
    S.append(collect_step(s, "S1-H.30b", "H", "L3"))
    S.append(step("S1-H.31", "H", "L3 checks: G1-02, MP-1, MP-3, MP-7", [do("evaluate the L3 logs; a FAIL (or a [gap] the plan does not expect) halts before L4", lambda: s.eval_one(s.eval_l3_all, "L3"))]))

    # L4, L5
    # the shipped DLL is still swapped in here: the shipped profile is rewritten in place (the run's test profile written again with the
    # adapter off; the manager changes only what differs, and the swap is not touched)
    S.append(rewrite_profile_step(s, "S1-I.32", "I", "rewrite the shipped profile with c2c-latitude configured off (the swap stays outstanding)", off=["c2c-latitude"]))
    S.append(launch_step(s, "S1-I.33a", "I", "L4", announce=Ask("S1-I.33", load_t1, (), False)))
    S.append(step("S1-I.33", "I", "L4: load adapter-t1 without the adapter, play a turn, new game with the adapter disabled", [
        do("OPERATOR: Main Menu -> Load Game -> wpg1-adapter-t1; then wait", lambda: s.load_save("wpg1-adapter-t1", "t1", "Main Menu -> Load Game -> wpg1-adapter-t1"), kind=OPERATOR),
        do("civ4-test spike row-census --out wpg1s1-noadapter-load.json --name noadapter-load (no seed)", lambda: s.census("wpg1s1-noadapter-load.json", "noadapter-load", seed=False)),
        do("play one turn through the console", lambda: s.play_one_flag("l4_played")),
        *ask_new(s, "L4", "Exit to Main Menu -> Custom Game (C2C) -> the same settings, the ones below -> Start; stop at turn 0", "new", want=w_main),
        do("civ4-test spike row-census --out wpg1s1-disabled.json --name disabled --seed <seed>", lambda: s.census("wpg1s1-disabled.json", "disabled")),
        *ask_new(s, "L4", SCENARIO_ASK, "scenario", reached="scenario", scenario=True)]))
    S.append(collect_step(s, "S1-I.34", "I", "L4"))
    g35 = "Main Menu -> Custom Game (C2C) -> the same settings, the ones below -> Start; stop at turn 0"
    S.append(no_loader_step(s, "S1-I.34c", "I", "apply the run's test profile with nothing in it (L5 is the stock control: no loader)"))
    S.append(launch_step(s, "S1-I.35a", "I", "L5", no_shim=True, announce=ask_for(s, "S1-I.35", g35, w_main)))
    S.append(step("S1-I.35", "I", "L5: stock control (no loader), new game, census", ask_new(s, "L5", g35, "stock", want=w_main) + [
        do("civ4-test spike row-census --out wpg1s1-stock.json --name stock --seed <seed>", lambda: s.census("wpg1s1-stock.json", "stock"))]))
    S.append(collect_step(s, "S1-I.35b", "I", "L5", pylog=True))
    S.append(step("S1-I.36", "I", "L4 and L5 checks: G1-03, G1-04, G1-07c", [
        do("row-compare wpg1s1-noadapter-load.json wpg1s1-stock.json --latitude-only", lambda: s.compare("wpg1s1-noadapter-load.json", "wpg1s1-stock.json", "rc_noadapter")),
        do("row-compare wpg1s1-disabled.json wpg1s1-stock.json --latitude-only", lambda: s.compare("wpg1s1-disabled.json", "wpg1s1-stock.json", "rc_disabled")),
        do("evaluate the L4 and L5 logs", lambda: s.eval_one(s.eval_l45_all, "L4/L5"))]))

    # J
    S.extend(end_steps(s, "S1", "J"))
    S.append(step("S1-J.42", "J", "G1-05 and MP-9 are [gap] (no steps); write the verdicts", [do("record the two gaps and write the verdicts file", lambda: s.final_sitting1())]))
    return annotate(S)


# ------------------------------------------------------------------------------------------------ what a re-run needs to know
# `--rerun STEP ...`, `--rerun-launch L3 [--only STEP ...]` and `--revalidate STEP ...` (guided/rerun.py) work from these tables:
# each step declares the steps it needs (machine state: the launch, the swap, the install, the preflight), the launch it belongs to,
# the checks its evidence decides, and the artifacts of earlier steps it reads. `needs` are run again with it (a risky one is
# reconciled with the real state first, so one already in place is not repeated); `inputs` are only verified, never rebuilt.
PRE = ("S1-A.01", "S1-A.02", "S1-A.03")
NEEDS: dict[str, tuple[str, ...]] = {
    "S1-A.02": ("S1-A.01",), "S1-D.09": PRE, "S1-D.10": ("S1-D.09",),
    "S1-E.12": ("S1-D.10",), "S1-E.13": ("S1-E.12",), "S1-E.15": ("S1-E.12",), "S1-E.17": ("S1-E.15",),
    "S1-F.18": ("S1-D.10",), "S1-F.19": ("S1-F.18",),
    "S1-G.20a": ("S1-F.19",), "S1-G.20": ("S1-G.20a",), "S1-G.22": ("S1-G.20",), "S1-G.23": ("S1-G.20a",), "S1-G.24a": ("S1-G.20a",),
    "S1-G.24b": ("S1-G.20a",), "S1-G.25": ("S1-G.20a",), "S1-G.26": ("S1-G.25",),
    "S1-H.27": ("S1-F.19",), "S1-H.27b": ("S1-H.27",), "S1-H.29": ("S1-H.27",), "S1-H.30": ("S1-H.27",), "S1-H.30b": ("S1-H.27",),
    "S1-H.31": ("S1-H.30b",),
    "S1-I.32": ("S1-F.19",), "S1-I.33a": ("S1-I.32",), "S1-I.33": ("S1-I.33a",), "S1-I.34": ("S1-I.33a",),
    "S1-I.35a": ("S1-F.19",), "S1-I.35": ("S1-I.35a",), "S1-I.35b": ("S1-I.35a",),
}
LAUNCH_STEPS: dict[str, tuple[str, ...]] = {
    "L1": ("S1-E.12", "S1-E.13", "S1-E.15", "S1-E.17"),
    "L2": ("S1-G.20a", "S1-G.20", "S1-G.22", "S1-G.23", "S1-G.24a", "S1-G.24b", "S1-G.25", "S1-G.26"),
    "L3": ("S1-H.27", "S1-H.27b", "S1-H.29", "S1-H.30", "S1-H.30b", "S1-H.31"),
    "L4": ("S1-I.32", "S1-I.33a", "S1-I.33", "S1-I.34"),
    "L5": ("S1-I.35a", "S1-I.35", "S1-I.35b"),
}
LAUNCH_OF = {sid: name for name, ids in LAUNCH_STEPS.items() for sid in ids}
ROLE = {"S1-E.12": "launch", "S1-G.20a": "launch", "S1-H.27": "launch", "S1-I.33a": "launch", "S1-I.35a": "launch",
        "S1-E.15": "collect", "S1-G.25": "collect", "S1-H.30b": "collect", "S1-I.34": "collect", "S1-I.35b": "collect",
        "S1-E.17": "check", "S1-G.26": "check", "S1-H.31": "check", "S1-I.36": "check"}
# the steps that settle a launch (collect its logs, evaluate its checks): a re-run of any step of the launch re-runs them too
SETTLE: dict[str, tuple[str, ...]] = {"L1": ("S1-E.15", "S1-E.17"), "L2": ("S1-G.25", "S1-G.26"), "L3": ("S1-H.30b", "S1-H.31"),
                                      "L4": ("S1-I.34", "S1-I.36"), "L5": ("S1-I.35b", "S1-I.36")}
# the checks whose evidence a step decides. A check is evaluated again by a re-run only when ALL the steps listed for it re-run
# (START and MP-8 count every generation path; a parity needs the new game and its compare); any other stays as it was, labelled
# when it was taken with an old build.
SETTLES: dict[str, tuple[str, ...]] = {
    "S1-E.17": ("G1-07b", "WPM1"),
    "S1-G.20": ("G1-01", "G1-07a", "MP-5", "MP-6", "MP-8", "START", "WPL2", "WPM1", "CLASS"),
    "S1-G.22": ("G1-01",), "S1-G.23": ("MP-4", "MP-8", "START"), "S1-G.24a": ("MP-8", "START"), "S1-G.24b": ("START",),
    "S1-H.27b": ("G1-02",), "S1-H.29": ("MP-1", "MP-3"), "S1-H.30": ("MP-7",),
    "S1-I.36": ("G1-03", "G1-04", "G1-07c"),
}
INPUTS: dict[str, tuple[str, ...]] = {
    "S1-G.22": ("wpg1s1-oracle.json", "logs:L1"), "S1-G.26": ("wpg1s1-oracle.json", "logs:L1"),
    "S1-H.27b": ("wpg1-adapter-t1", "wpg1s1-adapter-t0.json"), "S1-I.33": ("wpg1-adapter-t1",),
    "S1-I.36": ("wpg1s1-noadapter-load.json", "wpg1s1-disabled.json", "wpg1s1-stock.json", "logs:L4", "logs:L5"),
}
# every artifact an earlier step makes and a later one reads: (kind, the step that makes it). A census is a file under the
# plan's census_dir, a save a file in the game's Saves folder, logs the collected folder of a launch.
ARTIFACTS: dict[str, tuple[str, str]] = {
    "wpg1s1-oracle.json": ("census", "S1-E.13"), "wpg1s1-adapter-t0.json": ("census", "S1-G.20"),
    "wpg1s1-coldload.json": ("census", "S1-H.27b"), "wpg1s1-noadapter-load.json": ("census", "S1-I.33"),
    "wpg1s1-disabled.json": ("census", "S1-I.33"), "wpg1s1-stock.json": ("census", "S1-I.35"),
    "wpg1-oracle-t0": ("save", "S1-E.13"), "wpg1-adapter-t0": ("save", "S1-G.20"), "wpg1-adapter-t1": ("save", "S1-G.20"),
    "wpg1-net-t0": ("save", "S1-H.29"),
    "logs:L1": ("logs", "S1-E.15"), "logs:L2": ("logs", "S1-G.25"), "logs:L3": ("logs", "S1-H.30b"), "logs:L4": ("logs", "S1-I.34"),
    "logs:L5": ("logs", "S1-I.35b"),
}


def annotate(steps: list[Step]) -> list[Step]:
    """Fill each step's re-run declarations from the tables above."""
    for s in steps:
        s.needs, s.launch, s.role = NEEDS.get(s.id, ()), LAUNCH_OF.get(s.id, ""), ROLE.get(s.id, "")
        s.settles, s.inputs = SETTLES.get(s.id, ()), INPUTS.get(s.id, ())
    return steps


def check_steps(steps: list[Step]) -> dict[str, tuple[str, ...]]:
    """check -> the steps that must all run again for a re-run to evaluate it again."""
    out: dict[str, list[str]] = {}
    for s in steps:
        for c in s.settles:
            out.setdefault(c, []).append(s.id)
    return {c: tuple(v) for c, v in out.items()}


def end_steps(s, tag: str, ph: str) -> list[Step]:
    return [
        step(f"{tag}-{ph}.38", ph, "swap back FIRST (`spike uninstall` refuses while a swap is outstanding; the pair is the owner's again before the run ends)", [
            do("civ4-test status: game not running", lambda: s.require_idle()),
            cmd(s, [*s.spike, "swap-dll-back", "--dry-run"], what="swap-dll-back --dry-run", only_if=s.swap_is_outstanding),
            cmd(s, [*s.spike, "swap-dll-back"], what="swap-dll-back", only_if=s.swap_is_outstanding)], risky=True, reconcile=s.reconcile_swap_back),
        step(f"{tag}-{ph}.39", ph, "hash check: the fork pair is back", [do("sha256 of the installed pair equals the fork pair; no swap outstanding", lambda: s.fork_back())]),
        end_run_step(s, f"{tag}-{ph}.40", ph),
        step(f"{tag}-{ph}.41", ph, "end state: fork DLL restored, the profile applied before the run is back", [do("civ4-test status: no run lock, no swap", lambda: s.end_state())]),
    ]


# ------------------------------------------------------------------------------------------------ sitting 2

def sitting2(s) -> list[Step]:
    p = s.p
    S: list[Step] = []
    S.append(step("S2-A.01", "A", "starting state, hashes", start_status(s) + hash_acts(s)))
    S.append(clean_start_step(s, "S2-A.02", "A"))
    S.append(step("S2-B.03", "B", "swap to the shipped DLL (MP-2 and MP-10 need it; the fork disables the adapter)", [
        do("civ4-test status: game not running", lambda: s.require_idle()),
        cmd(s, s.swap_argv(True), what="swap-dll --dry-run"), cmd(s, s.swap_argv(False), what="swap-dll")], risky=True, reconcile=s.reconcile_swap))
    # G1-06 and MP-8b: the stock BTS probe
    S.append(apply_profile_step(s, "S2-C.04", "C", "apply the shipped profile and place the probe map script in the game's PublicMaps (BTS)", probe_map=True))
    w_probe = gset.Expected(script="LatitudeRowsProbe")
    c06 = "Main Menu -> Custom Game -> map LatitudeRowsProbe -> Start; stop at turn 0"
    S.append(launch_step(s, "S2-C.05", "C", "P1", no_mod=True, announce=ask_for(s, "S2-C.06", c06, w_probe), follows="S2-C.06"))
    # Stock BTS has no AgentRepl (it is installed only in the C2C mod): nothing here asks the console. The new game is detected from the
    # loader log and the probe map's own PythonDbg lines, the save from the file, the load from the loader log after the prompt.
    S.append(step("S2-C.06", "C", "P1: probe generation, save by the operator, load by the operator, all read from the logs (no console)", [
        do("OPERATOR: Main Menu -> Custom Game -> map LatitudeRowsProbe (stock BTS) -> Start; stop at turn 0 [read from the loader log and PythonDbg.log]",
           lambda: s.probe_new_game(c06, "probe", tuple(w_probe.lines())), kind=OPERATOR, detail=tuple(w_probe.lines())),
        do("OPERATOR: Game menu -> Save Game -> wpg2-probe-t0 [the file in the saves folder]", lambda: s.probe_save("wpg2-probe-t0"), kind=OPERATOR),
        do("OPERATOR: Exit to Main Menu -> Load Game -> wpg2-probe-t0; then wait [read from the loader log after the prompt]",
           lambda: s.probe_load("wpg2-probe-t0"), kind=OPERATOR)]))
    S.append(collect_step(s, "S2-C.07", "C", "P1", pylog=False, docs_logs=True))
    S.append(step("S2-C.08", "C", "G1-06 and MP-8b from the probe logs", [do("evaluate the probe logs (one launch holds generation and load)", lambda: s.eval_one(
        lambda: chk.eval_bts_probe(s.read_logs("P1"), s.read_logs("P1")), "P1"))]))
    # MP-2
    S.append(rewrite_profile_step(s, "S2-D.09", "D", "rewrite the shipped profile with the multiplayer=on ini (MP-2; the swap stays outstanding)", ini=p["module_ini_mp2"]))
    d11 = "Main Menu -> Multiplayer -> LAN (or Direct IP): host alone, 3 AI, the settings below -> Start; stop at turn 0"
    S.append(launch_step(s, "S2-D.10", "D", "N1", announce=ask_for(s, "S2-D.11", d11, want(s))))
    S.append(step("S2-D.11", "D", "MP-2: network game with multiplayer=on", [
        do("OPERATOR: Main Menu -> Multiplayer -> LAN (or Direct IP): host alone, 3 AI, the settings below -> Start; stop at turn 0 [settings checked through the console]",
           lambda: s.ask_game("N1", d11, want_kind(s, "network"), "network", "lan2"), kind=OPERATOR, detail=tuple(want_kind(s, "network").lines()))]))
    S.append(collect_step(s, "S2-D.12", "D", "N1"))
    S.append(step("S2-D.13", "D", "MP-2 check", [do("evaluate the N1 loader log", lambda: s.eval_one(lambda: [chk.eval_mp2(s.read_logs("N1"))], "N1"))]))
    # MP-10
    S.append(rewrite_profile_step(s, "S2-E.14", "E", "rewrite the shipped profile with the multiplayer=off profile ini (MP-10; the swap stays outstanding)", ini=p["module_ini_mp10"]))
    e16 = "Main Menu -> Custom Game (C2C) -> the settings below -> Start; stop at turn 0"
    S.append(launch_step(s, "S2-E.15", "E", "N2", announce=ask_for(s, "S2-E.16", e16, want(s))))
    S.append(step("S2-E.16", "E", "MP-10: single player, then a network game", [
        do("OPERATOR: new single-player game [settings checked through the console]", lambda: s.ask_game("N2", e16, want(s), "single", None), kind=OPERATOR, detail=tuple(want(s).lines())),
        do("OPERATOR: network game", lambda: s.ask_game("N2", "Exit to Main Menu -> Multiplayer -> LAN: host alone, the settings below -> Start; stop at turn 0; `@ACK@ not offered` to skip",
                                                     want_kind(s, "network-alone"), "network", "lan10"), kind=OPERATOR,
           detail=tuple(want_kind(s, "network-alone").lines()))]))
    S.append(collect_step(s, "S2-E.17", "E", "N2"))
    S.append(step("S2-E.18", "E", "MP-10 check", [do("evaluate the N2 loader log", lambda: s.eval_one(s.eval_mp10_all, "N2"))]))
    S.extend(maptrace_profile_steps(s))
    S.extend(end_steps(s, "S2", "G"))
    S.append(step("S2-G.42", "G", "write the verdicts", [do("write the verdicts file", lambda: s.final_sitting2())]))
    # The apply and the two rewrites are skipped on a resume once done, and a stage may have been rebuilt since: the run's current
    # configuration is applied again (the manager's plan is empty when nothing changed)
    for x in S:
        if x.id in ("S2-C.04", "S2-D.09", "S2-E.14"):
            x.keep_current = lambda _c, dry: s.keep_profile_current(dry)
    return S


def maptrace_profile_steps(s) -> list[Step]:
    """The map-trace rerun (the loader's docs/spike-runbook.md calls it its Session L): apply the map-trace profile (the loader's
    map-trace test build) as the run's test profile, launch the game through launch_hold (its gate checks that profile is in place, as
    for the shipped profile), generation, save, menu, load, quit; then the loader's own grader. The script saves, plays the turns and
    checks which game is loaded."""
    L = "MT"
    # The order of the runbook is kept: swap back (ledgered, hash-checked), swap to the shipped DLL again (the map-trace run uses it), then
    # the map-trace profile replaces the shipped one in the same run (the manager removes what the map-trace profile does not hold).
    return [
        step("S2-F.18", "F", "swap back before the map-trace profile", [
            do("civ4-test status: game not running", lambda: s.require_idle()),
            cmd(s, [*s.spike, "swap-dll-back", "--dry-run"], what="swap-dll-back --dry-run", only_if=s.swap_is_outstanding),
            cmd(s, [*s.spike, "swap-dll-back"], what="swap-dll-back", only_if=s.swap_is_outstanding)], risky=True, reconcile=s.reconcile_swap_back),
        step("S2-F.19", "F", "hash check: the fork pair is back", [do("sha256 of the installed pair equals the fork pair; no swap outstanding", lambda: s.fork_back())]),
        step("S2-F.20", "F", "the shipped profile stays applied until the map-trace profile replaces it", [do("nothing to remove: the next apply replaces the run's profile", lambda: "the run's profile is replaced by the map-trace profile in S2-F.22")]),
        step("S2-F.21", "F", "swap to the shipped DLL again for the map-trace profile (standing approval 2026-12-03, ledgered, backup first)", [
            do("civ4-test status: game not running", lambda: s.require_idle()),
            cmd(s, s.swap_argv(True), what="swap-dll --dry-run"), cmd(s, s.swap_argv(False), what="swap-dll"),
            do("sha256 of the installed pair equals the shipped pair; swap outstanding", lambda: s.swap_readback())], risky=True, reconcile=s.reconcile_swap),
        step("S2-F.22", "F", "apply the map-trace profile (the map-trace TEST BUILD) as the run's test profile and check it", [
            do("profile apply (the map-trace profile), then profile status --expect-run",
               lambda: s.apply_profile_config(s.profile_key("maptrace"), s.maptrace_specs()))],
            risky=True, reconcile=s.reconcile_apply_maptrace),
        launch_step(s, "S2-F.23", "F", L, profile="maptrace", announce=Ask("S2-F.24", "Main Menu -> Custom Game -> map C2C_FlexibleSpace -> Start; stop at turn 0")),
        step("S2-F.24", "F", "map-trace profile generation: new game, one turn, save", [
            do("OPERATOR: Main Menu -> Custom Game -> map C2C_FlexibleSpace (any script that answers; same settings as before) -> Start; stop at turn 0",
               lambda: s.ask("Main Menu -> Custom Game -> map C2C_FlexibleSpace -> Start; stop at turn 0", s.new_game_detector(L, "single"), None), kind=OPERATOR),
            do("play one turn through the console; console save wpg2-l-t1", lambda: (s.play_one(), s.make_save("wpg2-l-t1", "l1"))[-1])]),
        step("S2-F.25", "F", "map-trace profile load: back to the menu, Load Game, one turn", [
            do("OPERATOR: Exit to Main Menu (detected: no map is loaded)", lambda: s.ask("Game menu -> Exit to Main Menu", s.menu_detector(), None, not_offered_ok=False), kind=OPERATOR),
            do("OPERATOR: Main Menu -> Load Game -> wpg2-l-t1; then wait", lambda: s.load_save("wpg2-l-t1", "l1", "Main Menu -> Load Game -> wpg2-l-t1"), kind=OPERATOR),
            do("play one turn through the console", lambda: s.play_to(3))]),
        collect_step(s, "S2-F.26", "F", L, pylog=True),
        step("S2-F.27", "F", "grade the logs with the loader's grader (tools/grade-spike-logs.py L1 DIR)", [
            do("python3 -I grade-spike-logs.py L1 <work>/MT/loader; PythonErr.log has no codec line", lambda: s.grade_maptrace())]),
    ]
