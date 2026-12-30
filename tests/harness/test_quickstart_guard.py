"""guided/quickstart.py after the aborted L1 run of 2026-12-16: the bounded wait (a stale poll never extends it), the early stop on a map script
that fails to import, and the map-script preflight (found / not found / removed by the profile's plan)."""

from __future__ import annotations

import pathlib

import pytest

from guided import quickstart as QS
from guided.runner import Stop


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, d: float) -> None:
        self.t += d


def wait(menu_pattern, *, timeout=600.0, menu_timeout=60.0, failure=lambda: None, started=lambda: None, running=lambda: True):
    """Run await_start with at_menu following `menu_pattern(t)`; returns (clock, said)."""
    clk, said = Clock(), []
    result = QS.await_start(started, lambda: menu_pattern(clk.t), running, now=clk.now, sleep=clk.sleep, poll=3.0, timeout=timeout,
                            menu_timeout=menu_timeout, say=said.append, failure=failure)
    return clk, said, result


def test_a_stale_poll_in_the_middle_does_not_extend_the_menu_bound():
    # the menu is seen at t=12, then every poll between 30 s and 100 s reads stale (not menu), then it reads menu again
    def menu(t):
        return not (30 <= t < 100)
    clk = Clock()
    said: list[str] = []
    with pytest.raises(Stop) as exc:
        QS.await_start(lambda: None, lambda: menu(clk.t) if clk.t >= 12 else False, lambda: True, now=clk.now, sleep=clk.sleep, poll=3.0, timeout=600.0,
                       menu_timeout=60.0, say=said.append)
    assert exc.value.code == QS.EXIT_NOT_HONOURED and "quickstart-not-honoured" in exc.value.message
    assert 12 + 60 <= clk.t <= 12 + 60 + 3.5, clk.t       # measured from the FIRST sighting; the old code ran to the 600 s timeout
    assert len(said) == 1                                    # the "waiting" line is said once, not at every re-sighting
    assert "map script" in exc.value.message and "--cleanup" in exc.value.next_line


def test_the_bound_expiring_is_a_stop_naming_cause_and_recovery():
    with pytest.raises(Stop) as exc:
        wait(lambda t: True)
    assert exc.value.code == 16 and "Can't find map script" in exc.value.message and "NEXT" in exc.value.next_line


def test_a_game_that_starts_before_the_bound_is_returned():
    clk = Clock()
    seen, secs = QS.await_start(lambda: "up" if clk.t >= 20 else None, lambda: True, lambda: True, now=clk.now, sleep=clk.sleep, poll=3.0, timeout=600.0,
                                menu_timeout=60.0, say=lambda m: None)
    assert seen == "up" and 20 <= secs < 24


def test_never_menu_still_ends_at_the_overall_timeout():
    with pytest.raises(Stop) as exc:
        wait(lambda t: False, timeout=90.0)
    assert exc.value.code == 16 and "no started game in 90 s" in exc.value.message


def test_a_failure_cause_from_the_logs_is_an_immediate_stop():
    state = {"bad": False}
    clk = Clock()

    def failure():
        if clk.t >= 6:
            return "the game's log shows the map script X failing to import"
        return None
    with pytest.raises(Stop) as exc:
        QS.await_start(lambda: None, lambda: True, lambda: True, now=clk.now, sleep=clk.sleep, poll=3.0, timeout=600.0, menu_timeout=60.0,
                       say=lambda m: None, failure=failure)
    assert exc.value.code == QS.EXIT_MAP_NOT_FOUND and "failing to import" in exc.value.message and clk.t < 10
    del state


@pytest.mark.parametrize("text", ["ImportError: No module named C2C_X\n", "ERR: Call function getGridSize failed. Can't find module C2C_X\n",
                                  "Failed to load python module C2C_X\n", "load_module C2C_X\nC2C_X\nimport failed\n"])
def test_map_import_failure_reads_the_logs_forms(text):
    assert QS.map_import_failure("C2C_X", "", text) is not None


def test_map_import_failure_ignores_other_modules_and_quiet_logs():
    assert QS.map_import_failure("C2C_X", "No module named C2C_XY\n", "load_module C2C_X\nok loaded\n", None) is None


# ------------------------------------------------------------------------------------------------ the map script preflight

def folders(tmp_path, *names, folder="PrivateMaps"):
    d = tmp_path / "Mods" / "Caveman2Cosmos" / folder
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / f"{n}.py").write_text("# map\n")
    return d


def test_search_dirs_cover_the_game_folders_the_profile_documents_and_the_mod(tmp_path):
    bts = tmp_path / "game" / "Beyond the Sword"
    dirs = QS.map_search_dirs(bts, tmp_path / "docs", tmp_path / "mod")
    for want in (bts / "PublicMaps", bts / "PrivateMaps", bts.parent / "PublicMaps", bts.parent / "Warlords" / "PublicMaps", tmp_path / "docs" / "PublicMaps",
                 tmp_path / "mod" / "PrivateMaps", tmp_path / "mod" / "PublicMaps"):
        assert want in dirs


def test_a_script_in_a_searched_folder_is_found(tmp_path):
    d = folders(tmp_path, "C2C_Continents")
    assert QS.preflight_map("C2C_Continents", [tmp_path / "nowhere", d]) == d / "C2C_Continents.py"


def test_a_script_in_no_folder_is_refused_before_a_launch_naming_the_folders(tmp_path):
    d = folders(tmp_path, "Other")
    with pytest.raises(Stop) as exc:
        QS.preflight_map("C2C_FlexibleSpace", [d])
    assert exc.value.code == QS.EXIT_MAP_NOT_FOUND and "map-script-not-found" in exc.value.message and str(d) in exc.value.message


def test_a_script_the_plan_removes_is_not_found(tmp_path):
    d = folders(tmp_path, "C2C_FlexibleSpace")
    plan = {"plan": {"actions": [{"kind": "remove", "target": "Mods/Caveman2Cosmos/PrivateMaps/C2C_FlexibleSpace.py"},
                                  {"kind": "remove", "target": "civ4ml/modules/minimap.dll"}]}}
    removed, installed = QS.plan_map_effects(plan)
    assert removed == ["Mods/Caveman2Cosmos/PrivateMaps/C2C_FlexibleSpace.py"] and installed == []
    with pytest.raises(Stop) as exc:
        QS.preflight_map("C2C_FlexibleSpace", [d], removed, installed)
    assert "REMOVES" in exc.value.message and exc.value.code == QS.EXIT_MAP_NOT_FOUND


def test_a_script_the_plan_installs_is_accepted_and_a_removal_of_another_one_changes_nothing(tmp_path):
    d = folders(tmp_path, "C2C_Continents")
    assert QS.preflight_map("C2C_Continents", [d], ["Mods/Caveman2Cosmos/PrivateMaps/Other.py"], []) == d / "C2C_Continents.py"
    got = QS.preflight_map("C2C_Pack", [d], [], ["Mods/Caveman2Cosmos/PrivateMaps/C2C_Pack.py"])
    assert str(got).endswith("C2C_Pack.py")


@pytest.mark.parametrize("bad", ["", "a/b", "C2C_X.py", "a\\b"])
def test_a_map_value_that_is_not_a_bare_module_name_is_refused(tmp_path, bad):
    with pytest.raises(Stop):
        QS.preflight_map(bad, [pathlib.Path(tmp_path)])


def test_the_plan_words_are_the_managers_own():
    plan = {"plan": {"actions": [{"kind": "replace-adopted", "target": "Mods/C/PrivateMaps/A.py"}, {"kind": "remove-compiled", "target": "Mods/C/PrivateMaps/B.pyc"},
                                  {"kind": "install", "target": "Mods/C/PrivateMaps/C.py"}, {"kind": "remove", "target": "Mods/C/PrivateMaps/D.py"},
                                  {"kind": "replace", "target": "Mods/C/PrivateMaps/E.py"}]}}
    removed, installed = QS.plan_map_effects(plan)
    assert removed == ["Mods/C/PrivateMaps/D.py"] and installed == ["Mods/C/PrivateMaps/A.py", "Mods/C/PrivateMaps/C.py"]
