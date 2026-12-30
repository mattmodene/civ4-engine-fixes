"""Tests for launch.py: ini edit and guard, /proc helpers, wait loop, the strict-shutdown rule,
Proton and runtime resolution, launch resolution, the game-visible save path.

Standard library + pytest. Nothing here launches the game, signals a real process, or touches the real prefix; every
/proc read and every kill is against a fixture tree or a monkeypatched function.
Run from the repository root: python3 -I -B -m pytest -q -p no:cacheprovider tests/harness
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import launch as L  # noqa: E402
from fake_steam import (  # noqa: E402
    SAMPLE_INI,
    VDF,
    layout,
    library_app,
    libraryfolders,
    mkproc,
    tool,
)

# ------------------------------------------------------------------------------------------ ini edit


def test_edit_ini_game_replaces_only_game_section():
    new, replaced = L.edit_ini_game(SAMPLE_INI, {"Map": "C2C_Tectonics", "WorldSize": "WORLDSIZE_HUGE"})
    assert replaced == {"Map": "C2C_Tectonics", "WorldSize": "WORLDSIZE_HUGE"}
    assert "Map = C2C_Tectonics\n" in new
    assert "WorldSize = WORLDSIZE_HUGE\n" in new
    assert "Map = not-this-one\n" in new
    assert "QuickHandicap = HANDICAP_NOBLE\n" in new
    assert "mod = 0\n" in new


def test_edit_ini_game_missing_key_raises():
    with pytest.raises(L.RunError) as exc:
        L.edit_ini_game(SAMPLE_INI, {"NoSuchKey": "x"})
    assert exc.value.code == L.EXIT_IO


def test_edit_ini_game_preserves_line_count():
    new, _ = L.edit_ini_game(SAMPLE_INI, {"Map": "C2C_Tectonics"})
    assert new.count("\n") == SAMPLE_INI.count("\n")


def test_ini_guard_backs_up_and_restores_repeatedly(tmp_path):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_text(SAMPLE_INI)
    with L.IniGuard(ini, tag="pre-test", log=lambda m: None) as guard:
        assert guard.backup is not None and guard.backup.read_text() == SAMPLE_INI
        ini.write_text("the game rewrote this")
        assert guard.restore()
        assert ini.read_text() == SAMPLE_INI
        ini.write_text("and again")
    assert ini.read_text() == SAMPLE_INI
    assert not list(tmp_path.glob("CivilizationIV.ini.bak-*-pre-test"))  # verified restore: backup removed


def test_ini_guard_restores_after_exception(tmp_path):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_text(SAMPLE_INI)
    with pytest.raises(RuntimeError), L.IniGuard(ini, tag="pre-test", log=lambda m: None):
        ini.write_text("changed")
        raise RuntimeError("boom")
    assert ini.read_text() == SAMPLE_INI


def test_ini_guard_unreadable_ini(tmp_path):
    with pytest.raises(L.RunError) as exc, L.IniGuard(tmp_path / "absent.ini", tag="t", log=lambda m: None):
        pass
    assert exc.value.code == L.EXIT_IO


# ------------------------------------------------------------------------------------- proc helpers

# ------------------------------------------------------------------------------------- shutdown safety

# --------------------------------------------------------------------------------------- wait loop

class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_wait_until_returns_the_reason():
    clock = FakeClock()
    seen = iter([None, None, "ready"])
    assert L.wait_until(lambda: next(seen), 100, None, "x", poll=1, clock=clock, sleep=clock.sleep) == "ready"
    assert clock.t == 2


def test_wait_until_timeout():
    clock = FakeClock()
    with pytest.raises(L.RunError) as exc:
        L.wait_until(lambda: None, 5, None, "the thing", poll=2, clock=clock, sleep=clock.sleep)
    assert exc.value.code == L.EXIT_TIMEOUT and "the thing" in str(exc.value)


class Dead:
    returncode = 3

    def poll(self):
        return 3


def test_wait_until_process_exit():
    clock = FakeClock()
    with pytest.raises(L.RunError) as exc:
        L.wait_until(lambda: None, 100, Dead(), "x", poll=1, clock=clock, sleep=clock.sleep)
    assert exc.value.code == L.EXIT_EXITED


def test_wait_until_last_chance_after_exit():
    clock = FakeClock()
    calls = iter([None, "late"])
    assert L.wait_until(lambda: next(calls), 100, Dead(), "x", poll=1, clock=clock, sleep=clock.sleep) == "late"


def test_stable_file(tmp_path):
    f = tmp_path / "c.json"
    assert L.stable_file(f, sleep=lambda s: None) is False
    f.write_text("")
    assert L.stable_file(f, sleep=lambda s: None) is False
    f.write_text("{}")
    assert L.stable_file(f, sleep=lambda s: None) is True


def test_shq():
    assert L.shq("plain/path-1.exe") == "plain/path-1.exe"
    assert L.shq("has space") == "'has space'"
    assert L.shq("it's") == "'it'\\''s'"


# -------------------------------------------------------------- proton / runtime resolution

def test_parse_compat_tool_name():
    assert L.parse_compat_tool_name(VDF, "8800") == "GE-Proton11-11-x86_64"
    assert L.parse_compat_tool_name(VDF, "1808500") == "proton_11"
    assert L.parse_compat_tool_name(VDF, "999999") is None
    assert L.parse_compat_tool_name("nothing here", "8800") is None


def test_resolve_proton_from_config(tmp_path):
    cfg = tmp_path / "config.vdf"
    cfg.write_text(VDF)
    t = tmp_path / "compatibilitytools.d" / "GE-Proton11-11-x86_64" / "proton"
    t.parent.mkdir(parents=True)
    t.write_text("#!/bin/sh\n")
    assert L.resolve_proton(tmp_path, "8800", cfg) == t


def test_resolve_proton_falls_back_when_no_config(tmp_path):
    t = tmp_path / "compatibilitytools.d" / L.FALLBACK_PROTON_TOOL / "proton"
    t.parent.mkdir(parents=True)
    t.write_text("#!/bin/sh\n")
    assert L.resolve_proton(tmp_path, "8800", tmp_path / "missing.vdf") == t


def test_resolve_proton_none_when_tool_absent(tmp_path):
    cfg = tmp_path / "config.vdf"
    cfg.write_text(VDF)
    assert L.resolve_proton(tmp_path, "8800", cfg) is None


def test_read_require_tool_appid(tmp_path):
    tool(tmp_path / "ge", require="4183110")
    assert L.read_require_tool_appid(tmp_path / "ge") == "4183110"
    tool(tmp_path / "slr")
    assert L.read_require_tool_appid(tmp_path / "slr") is None
    assert L.read_require_tool_appid(tmp_path / "missing") is None


def test_steam_libraries_parses_two_paths(tmp_path):
    steam = tmp_path / "steam"
    lib2 = tmp_path / "lib2"
    libraryfolders(steam, lib2)
    libs = L.steam_libraries(steam)
    assert steam in libs and lib2 in libs


def test_find_app_installdir_across_libraries(tmp_path):
    steam = tmp_path / "steam"
    lib2 = tmp_path / "lib2"
    (steam / "steamapps").mkdir(parents=True)
    rt = library_app(lib2, "4183110", "SteamLinuxRuntime_4")
    assert L.find_app_installdir([steam, lib2], "4183110") == rt
    assert L.find_app_installdir([steam, lib2], "999999") is None


def test_runtime_chain_resolves_required_runtime_in_second_library(tmp_path):
    steam = tmp_path / "steam"
    lib2 = tmp_path / "lib2"
    libraryfolders(steam, lib2)
    proton = tmp_path / "ge" / "proton"
    tool(proton.parent, require="4183110")
    proton.write_text("#!/bin/sh\n")
    rt = library_app(lib2, "4183110", "SteamLinuxRuntime_4")
    tool(rt)
    assert L.runtime_chain(proton, steam) == [rt / "_v2-entry-point"]


def test_runtime_chain_nested_outermost_first(tmp_path):
    steam = tmp_path / "steam"
    libraryfolders(steam)
    proton = tmp_path / "ge" / "proton"
    tool(proton.parent, require="100")
    proton.write_text("#!/bin/sh\n")
    a = library_app(steam, "100", "RuntimeA")
    tool(a, require="200")
    b = library_app(steam, "200", "RuntimeB")
    tool(b)
    assert L.runtime_chain(proton, steam) == [b / "_v2-entry-point", a / "_v2-entry-point"]


def test_runtime_chain_missing_appid_hard_errors(tmp_path):
    steam = tmp_path / "steam"
    libraryfolders(steam)
    proton = tmp_path / "ge" / "proton"
    tool(proton.parent, require="4183110")
    proton.write_text("#!/bin/sh\n")
    with pytest.raises(L.RunError) as exc:
        L.runtime_chain(proton, steam)
    assert exc.value.code == L.EXIT_IO


def test_runtime_chain_cycle_hard_errors(tmp_path):
    steam = tmp_path / "steam"
    libraryfolders(steam)
    proton = tmp_path / "ge" / "proton"
    tool(proton.parent, require="100")
    proton.write_text("#!/bin/sh\n")
    a = library_app(steam, "100", "RuntimeA")
    tool(a, require="100")
    with pytest.raises(L.RunError) as exc:
        L.runtime_chain(proton, steam)
    assert exc.value.code == L.EXIT_IO


def test_runtime_chain_empty_when_no_requirement(tmp_path):
    steam = tmp_path / "steam"
    libraryfolders(steam)
    proton = tmp_path / "ge" / "proton"
    tool(proton.parent)
    proton.write_text("#!/bin/sh\n")
    assert L.runtime_chain(proton, steam) == []


# ------------------------------------------------------------------------------------ resolve_launch

def _ns(**kw):
    p = argparse.ArgumentParser()
    L.add_launch_arguments(p)
    argv = []
    for k, v in kw.items():
        flag = "--" + k.replace("_", "-")
        if v is True:
            argv.append(flag)
        else:
            argv += [flag, str(v)]
    return p.parse_args(argv)


def test_resolve_launch_resolves_everything(tmp_path):
    exe, proton, compat, ini, _mod = layout(tmp_path)
    launch = L.resolve_launch(_ns(exe=exe, proton=proton, compatdata=compat, steam_root=tmp_path))
    assert launch.game_dir == exe.parent
    assert launch.ini == ini
    assert launch.mod_arg == "mod= mods\\Caveman2Cosmos"  # C2C's LaunchC2C.bat form (fix pass 3)
    assert [e.parent.name for e in launch.runtime_entries] == ["SteamLinuxRuntime_4"]
    assert "SteamLinuxRuntime_4" in launch.runtime_note()


def test_resolve_launch_mod_arg_override_and_no_runtime(tmp_path):
    exe, proton, compat, _ini, _mod = layout(tmp_path)
    launch = L.resolve_launch(_ns(exe=exe, proton=proton, compatdata=compat, steam_root=tmp_path,
                                  mod_arg="", no_runtime=True))
    assert launch.mod_arg == "" and launch.runtime_entries == []
    assert "--no-runtime" in launch.runtime_note()


def test_resolve_launch_missing_exe(tmp_path):
    _exe, proton, compat, _ini, _mod = layout(tmp_path)
    with pytest.raises(L.RunError) as exc:
        L.resolve_launch(_ns(exe=tmp_path / "nope.exe", proton=proton, compatdata=compat, steam_root=tmp_path))
    assert exc.value.code == L.EXIT_IO


# ------------------------------------------------------------------------------- game-visible paths

def test_windows_path_for_game_prefix_and_shared_roots(tmp_path):
    compat = tmp_path / "compatdata" / "8800"
    save = compat / "pfx/drive_c/users/steamuser/Documents/My Games/Beyond the Sword/Saves/single/s.CivBeyondSwordSave"
    assert L.windows_path_for_game(save, compat, []) == (
        "C:\\users\\steamuser\\Documents\\My Games\\Beyond the Sword\\Saves\\single\\s.CivBeyondSwordSave")
    shared = tmp_path / "home"
    other = shared / "saves" / "x.CivBeyondSwordSave"
    assert L.windows_path_for_game(other, compat, [shared]) == "Z:" + str(other).replace("/", "\\")
    assert L.windows_path_for_game(tmp_path / "elsewhere" / "y.CivBeyondSwordSave", compat, [shared]) is None


# ====================================================================== fix pass 1 (review findings)

from fake_steam import exe_maps, game_dir  # noqa: E402


def test_m5_resolve_launch_refuses_an_exe_that_is_not_the_game(tmp_path):
    _exe, proton, compat, _ini, _mod = layout(tmp_path)
    other = game_dir(tmp_path) / "notepad.exe"
    other.write_text("MZ")
    with pytest.raises(L.RunError) as exc:
        L.resolve_launch(_ns(exe=other, proton=proton, compatdata=compat, steam_root=tmp_path))
    assert exc.value.code == L.EXIT_USAGE


def test_m5_resolve_launch_refuses_an_exe_outside_app_8800(tmp_path):
    _exe, proton, compat, _ini, _mod = layout(tmp_path)
    stray = tmp_path / "elsewhere" / "Civ4BeyondSword.exe"
    stray.parent.mkdir()
    stray.write_text("MZ")
    with pytest.raises(L.RunError) as exc:
        L.resolve_launch(_ns(exe=stray, proton=proton, compatdata=compat, steam_root=tmp_path))
    assert exc.value.code == L.EXIT_USAGE and "8800" in str(exc.value)


def test_n5_ini_guard_restores_its_own_bytes_and_removes_its_backup(tmp_path):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_text(SAMPLE_INI)
    with L.IniGuard(ini, tag="pre-test", log=lambda m: None) as guard:
        guard.backup.write_text("someone edited the backup")
        ini.write_text("changed")
    assert ini.read_text() == SAMPLE_INI                       # the bytes it read, not the backup file
    assert not list(tmp_path.glob("*.bak-*"))                  # a verified restore removes its own backup


def test_m6_ini_guard_leave_keeps_the_backup_and_does_not_restore(tmp_path):
    ini = tmp_path / "CivilizationIV.ini"
    ini.write_text(SAMPLE_INI)
    with L.IniGuard(ini, tag="pre-test", log=lambda m: None) as guard:
        ini.write_text("the running game owns this now")
        guard.leave()
    assert ini.read_text() == "the running game owns this now"
    assert len(list(tmp_path.glob("*.bak-*-pre-test"))) == 1


def test_edit_ini_sets_a_config_key_case_insensitively():
    text = "[GAME]\r\nMap = X\r\n[CONFIG]\r\nmod = 0\r\nautosaveinterval = 1\r\n"
    new, replaced = L.edit_ini(text, "CONFIG", {"AutoSaveInterval": "0"})
    assert new == "[GAME]\r\nMap = X\r\n[CONFIG]\r\nmod = 0\r\nautosaveinterval = 0\r\n"  # the file's own spelling
    assert replaced == {"autosaveinterval": "0"}
    with pytest.raises(L.RunError):
        L.edit_ini(text, "CONFIG", {"NoSuchKey": "1"})


# ====================================================================== fix pass 3 (the mod argument)

def test_fp3_resolve_launch_defaults_to_c2c_s_form(tmp_path):
    exe, proton, compat, _ini, _mod = layout(tmp_path)
    launch = L.resolve_launch(_ns(exe=exe, proton=proton, compatdata=compat, steam_root=tmp_path))
    assert launch.mod_arg == "mod= mods\\Caveman2Cosmos"
    assert L.mod_argument("Other Mod") == "mod= mods\\Other Mod"


def test_nothing_in_the_harness_or_the_tools_can_signal_or_stop_the_game():
    """Strict shutdown (owner, 2026-12-03), relaxed for one module (owner, 2026-12-08, CEF-005 item 15): where the automation module cannot
    quit, the operator exits the game and a script waits on `civ4-test status`. No module of the harness (the extension-less `civ4-test`
    too) or of `games/Civ4/tools` sends a signal, kills, terminates or stops anything, EXCEPT `hung_quit.py`, the bounded escalation for the
    game a run launched (it has its own tests; `test_no_signal_in_new_tools.py` holds it to be the only one)."""
    import re
    root = pathlib.Path(L.__file__).resolve().parent
    tools = root.parents[1] / "tools"
    pat = re.compile(r"os\.kill|\.kill\(|\.terminate\(|send_signal|pidfd_send_signal|killpg|shutdown_game|\bpkill\b|\bkillall\b|\btaskkill\b|"
                     r"signal\.SIGKILL|raise_signal|os\.system|os\.popen|wineserver\s+-k|wineserver.*--kill|[\"']winedbg|\bxkill\b")
    files = [*root.rglob("*.py"), root / "civ4-test", *tools.glob("*.py")]
    assert len(files) > 20 and (root / "civ4-test").is_file() and tools.is_dir()
    bad = []
    for f in files:
        if f.name.startswith("test_"):    # a test names the banned words to ban them
            continue
        if f.name == "hung_quit.py":      # the one module that may signal; the scan must still see its call, or it is blind
            assert any(pat.search(ln) for ln in f.read_text().splitlines())
            continue
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if pat.search(line) and not line.lstrip().startswith("#"):
                bad.append(f"{f.name}:{n}: {line.strip()[:90]}")
    assert bad == []
