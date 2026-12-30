"""`civ4-test spike place-markers` (`harness/markers.py`): FIX-001 "The Deterministic Overlay-Alignment Test", the marker plots, the
snap to land, the marker list, the size plan from the committed vectors, and the driver on a fake game. Nothing here launches the game;
AgentRepl is a fake and no real ENABLE file is ever made.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re

import pytest

import launch as L  # noqa: E402
import markers as s  # noqa: E402
import repl_client  # noqa: E402
import spike  # noqa: E402
from fake_steam import layout  # noqa: E402
from support import ROOT  # noqa: E402

REPL_OK = ("mod dir:         /m\ninstalled:       yes (init.xml hook line: True; AgentRepl.py present: True)\n"
           "exchange dir:    /m/UserSettings/AgentRepl\nexchange safe:   yes\nENABLE:          True\n"
           "ENABLE_WRITE:    True\ngame running:    False\nheartbeat:       none\n")


def saves_dir(tmp_path) -> pathlib.Path:
    return tmp_path / "compatdata/8800" / L.DOCS_REL / "Saves/single"


# ------------------------------------------------------------------------------------------------ place-markers
# FIX-001 "The Deterministic Overlay-Alignment Test": the marker plots, the snap to land, the marker list, and the
# driver on a fake game. Nothing here launches the game; AgentRepl is a fake and no real ENABLE file is ever made.

REPL_NO_WRITE = REPL_OK.replace("ENABLE_WRITE:    True", "ENABLE_WRITE:    False")


_LAYOUTS: dict = {}


REAL_VECTORS = ROOT / s.SIZE_VECTORS_REL


def need_real_vectors():
    """The size-policy vectors are committed in the civ4-engine-fixes checkout; without it these tests cannot run."""
    if not REAL_VECTORS.is_file():
        pytest.skip(f"the engine-fixes size-policy vectors are not in this checkout ({REAL_VECTORS})")


def pm_argv(tmp_path, *extra):
    need_real_vectors()
    if tmp_path not in _LAYOUTS:  # layout() makes the folders once; a test may ask for the arguments twice
        _LAYOUTS[tmp_path] = layout(tmp_path)
    exe, proton, compat, _ini, _mod = _LAYOUTS[tmp_path]
    dbg = tmp_path / "dbg"
    dbg.mkdir(exist_ok=True)
    (dbg / "civ4dbg.py").write_text("")
    vec = tmp_path / "ef" / s.SIZE_VECTORS_REL  # the committed vectors, the one source of the size plan
    if not vec.exists():
        vec.parent.mkdir(parents=True)
        vec.write_text(REAL_VECTORS.read_text())
    return ["place-markers", "--exe", str(exe), "--proton", str(proton), "--compatdata", str(compat),
            "--steam-root", str(tmp_path), "--work-dir", str(tmp_path / "work"), "--debug-tools", str(dbg),
            "--engine-fixes", str(tmp_path / "ef"), "--poll", "0", *extra]


class MarkRepl:
    """A fake game with a W x H map whose land is `land` (a predicate); records every call in order."""

    def __init__(self, tmp_path, grid=(256, 204), land=lambda x, y: True, unit=7, created_ok=True, active=0,
                 mapscript="SizeProbe", present=()):
        self.tmp_path, self.grid, self.land, self.unit = tmp_path, grid, land, unit
        self.created_ok, self.active = created_ok, active
        self.mapscript, self.present = mapscript, set(present)  # `present`: plots that already hold a unit
        self.calls: list[tuple] = []
        self.units: list[tuple[int, int]] = []

    def status(self):
        self.calls.append(("status",))
        return 0, "tok-1"

    def probe(self):
        self.calls.append(("probe",))
        return {"turn": 5, "active": self.active, "autoplay": 0, "grid_w": self.grid[0], "grid_h": self.grid[1]}

    def identify(self):
        self.calls.append(("identify",))
        return {"mapscript": self.mapscript, "mod_era": 3, "buildings": 2875}

    def unit_type(self, name):
        self.calls.append(("unit_type", name))
        return self.unit

    def land_around(self, targets, radius):
        self.calls.append(("land_around", tuple(targets), radius))
        return {(x, y) for tx, ty in targets for x in range(tx - radius, tx + radius + 1)
                for y in range(ty - radius, ty + radius + 1) if self.land(x, y)}

    def reveal(self, plots):
        self.calls.append(("reveal", tuple(plots)))
        return 0, "\n".join(f"revealed {x} {y} 1" for x, y in plots)

    def create_units(self, unit, plots):
        self.calls.append(("create_units", unit, tuple(plots)))
        self.units = list(plots)
        # BEFORE and AFTER: a game that created nothing leaves the count as it was
        return 0, "\n".join(f"unit {x} {y} {(1 if (x, y) in self.present else 0)} "
                            f"{(1 if (x, y) in self.present else 0) + (1 if self.created_ok else 0)}" for x, y in plots)

    def save_game(self, win_path):
        self.calls.append(("save", win_path))
        name = win_path.rsplit("\\", 1)[-1]
        target = saves_dir(self.tmp_path) / name
        if target.exists():
            return 0, "exists"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"baseline" if "baseline" in name else b"markers")
        return 0, "saved"

    def kinds(self):
        return [c[0] for c in self.calls]


def pm_world(tmp_path, monkeypatch, repl=None, repl_text=REPL_OK):
    repl = repl or MarkRepl(tmp_path)
    monkeypatch.setattr(s, "repl_status_text", lambda a: repl_text)
    monkeypatch.setattr(s, "make_repl", lambda a: repl)
    monkeypatch.setattr(s.time, "sleep", lambda x: None)
    return repl


def test_marker_plots_are_the_fix_001_formula():
    assert s.marker_plots(256, 204) == [(2, 2), (253, 51), (128, 201), (192, 153), (51, 102)]
    assert s.marker_plots(128, 400) == [(2, 2), (125, 100), (64, 397), (96, 300), (25, 200)]
    for w, h in ((132, 88), (400, 128), (232, 224)):
        for x, y in s.marker_plots(w, h):
            assert 2 <= x <= w - 3 and 2 <= y <= h - 3  # three plots from every edge: index 2 is the third plot


def test_no_flip_or_transpose_of_the_marker_set_maps_it_onto_itself():
    for w, h in ((132, 88), (256, 204), (400, 128), (232, 224), (128, 400)):
        pts = set(s.marker_plots(w, h))
        assert {(w - 1 - x, y) for x, y in pts} != pts and {(x, h - 1 - y) for x, y in pts} != pts


def test_snap_keeps_a_land_target_and_moves_water_to_the_nearest_land():
    targets = s.marker_plots(256, 204)
    all_land = {(x, y) for x in range(256) for y in range(204)}
    assert s.snap_to_land(targets, all_land, 256, 204) == (targets, [])
    land = all_land - {(2, 2)}
    used, probs = s.snap_to_land(targets, land, 256, 204)
    assert probs == [] and used[0] != (2, 2) and max(abs(used[0][0] - 2), abs(used[0][1] - 2)) == 1
    assert s.snap_to_land(targets, land, 256, 204) == (used, [])  # the same every time


def test_snap_reaches_exactly_three_plots_and_no_further():
    t = [(10, 10)] * 1
    three = {(13, 10)}
    assert s.snap_to_land(t, three, 64, 64)[0] == [(13, 10)]
    four = {(14, 10)}
    used, probs = s.snap_to_land(t, four, 64, 64)
    assert used == [] and "no land within 3 plots of (10, 10)" in probs[0]


def test_snap_refuses_two_markers_on_one_plot():
    used, probs = s.snap_to_land([(10, 10), (12, 10)], {(11, 10)}, 64, 64)
    assert "one plot" in probs[0]


def test_marker_list_is_read_by_the_overlay_tool():
    tool = ROOT / "tools" / "check-overlay-alignment.py"
    if not tool.is_file():
        pytest.skip("tools/check-overlay-alignment.py is missing")
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_overlay_alignment", tool)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    targets = s.marker_plots(232, 224)
    used = [(x + 1, y) for x, y in targets]
    text = s.marker_list_text(232, 224, targets, used, "n-baseline", "n-markers", 8, 1)
    w, h, markers, scale, block = mod.parse_marker_list(text)
    assert (w, h) == (232, 224) and [(m.x, m.y) for m in markers] == used and len(markers) == 5
    assert (scale, block) == (8, 1)  # the list carries the size plan: the tool refuses a list without it


def test_place_markers_stops_with_a_banner_when_write_mode_is_off(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch, repl_text=REPL_NO_WRITE)
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    err = capsys.readouterr().err
    assert rc == s.EXIT_REPL and "civ4-test repl on --write" in err
    assert "never creates ENABLE or ENABLE_WRITE" in err
    assert repl.calls == []
    assert not list(tmp_path.rglob("ENABLE*"))  # the tool made no switch file


def test_place_markers_stops_when_the_console_is_off(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch, repl_text=REPL_OK.replace("ENABLE:          True", "ENABLE:          False"))
    assert spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m")) == s.EXIT_REPL
    assert "switched off" in capsys.readouterr().err and repl.calls == []


@pytest.mark.parametrize("existing", ["m-baseline.CivBeyondSwordSave", "m-markers.CivBeyondSwordSave"])
def test_place_markers_never_overwrites_a_save(tmp_path, monkeypatch, capsys, existing):
    repl = pm_world(tmp_path, monkeypatch)
    pm_argv(tmp_path)  # makes the prefix folders
    (saves_dir(tmp_path) / existing).write_bytes(b"the owner's")
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    assert rc == s.EXIT_REFUSED and "nothing is ever overwritten" in capsys.readouterr().err
    assert (saves_dir(tmp_path) / existing).read_bytes() == b"the owner's" and repl.calls == []


def test_place_markers_never_overwrites_the_marker_list(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch)
    lst = tmp_path / "out" / "m.txt"
    lst.parent.mkdir()
    lst.write_text("mine")
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m", "--markers-out", str(lst)))
    assert rc == s.EXIT_REFUSED and lst.read_text() == "mine" and repl.calls == []


def test_place_markers_refuses_when_no_land_is_within_three_plots(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, land=lambda x, y: not (x < 8 and y < 8)))
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    assert rc == s.EXIT_REFUSED and "m1: no land within 3 plots of (2, 2)" in capsys.readouterr().err
    assert "reveal" not in repl.kinds() and "save" not in repl.kinds() and not list(saves_dir(tmp_path).iterdir())


def test_place_markers_refuses_a_map_of_another_size(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, grid=(132, 88)))
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    assert rc == s.EXIT_REFUSED and "is 132x88 plots, not the requested 256x204" in capsys.readouterr().err
    assert "reveal" not in repl.kinds()


def test_place_markers_refuses_a_game_without_the_unit_type(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, unit=-1))
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    assert rc == s.EXIT_REFUSED and "no unit type UNIT_WORKER" in capsys.readouterr().err
    assert "reveal" not in repl.kinds()


def test_place_markers_takes_no_owner_confirmation_option_and_asks_nothing(tmp_path, monkeypatch):
    """place-markers has no confirmation of its own."""
    repl = pm_world(tmp_path, monkeypatch)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("place-markers asked a question"))
    assert spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m")) == s.EXIT_OK
    assert "create_units" in repl.kinds()
    with pytest.raises(SystemExit):
        spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m2", "--approved" + "-by-owner"))


def test_place_markers_dry_run_contacts_nothing(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch)
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m", "--dry-run"))
    out = capsys.readouterr().out
    assert rc == s.EXIT_OK and "DRY RUN" in out and "(253, 51)" in out and repl.calls == []
    assert not list(saves_dir(tmp_path).iterdir()) and not (tmp_path / "work").exists()


def test_place_markers_happy_path_in_order_with_the_plots_actually_used(tmp_path, monkeypatch, capsys):
    water = {(253, 51), (2, 2)}
    repl = pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, land=lambda x, y: (x, y) not in water))
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    assert rc == s.EXIT_OK, capsys.readouterr()
    kinds = repl.kinds()
    i = kinds.index("reveal")
    assert kinds[i:] == ["reveal", "save", "create_units", "save"]  # reveal, baseline, units, marker save
    saves = [c[1] for c in repl.calls if c[0] == "save"]
    assert saves[0].endswith("m-baseline.CivBeyondSwordSave") and saves[1].endswith("m-markers.CivBeyondSwordSave")
    used = repl.units
    assert len(used) == 5 and (2, 2) not in used and (253, 51) not in used and used[2] == (128, 201)
    assert [c for c in repl.calls if c[0] == "reveal"][0][1] == tuple(used)
    assert [c for c in repl.calls if c[0] == "create_units"][0][1:] == (7, tuple(used))
    text = (tmp_path / "work" / "spike-saves" / "m-markers.txt").read_text()
    assert "grid 256 204" in text
    for n, (x, y) in zip(s.MARKER_PLOT_NAMES, used):
        assert f"marker {n} {x} {y} " in text
    for n in ("m-baseline", "m-markers"):
        rec = json.loads((tmp_path / "work" / "spike-saves" / f"{n}.json").read_text())
        assert rec["plots"] == 256 * 204 and rec["sha256"] == hashlib.sha256(
            (saves_dir(tmp_path) / f"{n}.CivBeyondSwordSave").read_bytes()).hexdigest()
    assert not list(tmp_path.rglob("ENABLE*"))


def test_place_markers_marker_save_is_not_made_when_units_are_not_confirmed(tmp_path, monkeypatch, capsys):
    pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, created_ok=False))
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    err = capsys.readouterr().err
    assert rc == s.EXIT_REPL and "did not confirm a new unit" in err and "do not save it" in err
    assert (saves_dir(tmp_path) / "m-baseline.CivBeyondSwordSave").exists()
    assert not (saves_dir(tmp_path) / "m-markers.CivBeyondSwordSave").exists()
    assert not (tmp_path / "work" / "spike-saves" / "m-markers.txt").exists()


def test_place_markers_a_game_that_says_the_save_exists_stops(tmp_path, monkeypatch, capsys):
    class Existing(MarkRepl):
        def save_game(self, win_path):
            self.calls.append(("save", win_path))
            return 0, "exists"

    repl = pm_world(tmp_path, monkeypatch, Existing(tmp_path))
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    assert rc == s.EXIT_REFUSED and "create_units" not in repl.kinds()


def test_place_markers_never_touches_the_active_player_or_the_turn():
    sent = []

    class P:
        returncode, stdout, stderr = 0, "land 1 1\nunit=3\nrevealed 1 1 1\nunit 1 1 0 1\nmapscript=x\n", ""

    r = repl_client.Repl(pathlib.Path("/x/civ4dbg.py"), pathlib.Path("/x/ex"))
    orig = repl_client.subprocess.run
    repl_client.subprocess.run = lambda argv, **kw: sent.append(argv) or P()
    try:
        r.land_around([(2, 2)], 3)
        r.unit_type("UNIT_WORKER")
        r.reveal([(2, 2)])
        r.create_units(3, [(2, 2)])
        r.identify()
    finally:
        repl_client.subprocess.run = orig
    writes = [a for a in sent if "--write" in a]
    assert len(writes) == 2 and all(a[-2] == "-c" for a in sent)
    for argv in sent:
        code = argv[-1]
        for forbidden in ("setActivePlayer", "setAIAutoPlay", "setGameTurn", "doTurn", "saveGame", "setHasPlayerRevealed"):
            assert forbidden not in code
    attrs = set(re.findall(r"\.(\w+)\(", " ".join(a[-1] for a in sent if "--write" not in a)))
    assert attrs and all(re.match(r"(get|is|plot)", a) or a == "range" for a in attrs)
    with pytest.raises(s.HarnessError):
        r.unit_type("UNIT_WORKER'); import os #")


def test_m1_place_markers_refuses_a_game_that_is_not_the_probe_save(tmp_path, monkeypatch, capsys):
    repl = pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, grid=(132, 88), mapscript="C2C_FlexibleSpace"))
    rc = spike.main(pm_argv(tmp_path, "--map", "132x88", "--name", "m"))
    err = capsys.readouterr().err
    assert rc == s.EXIT_REFUSED and "not a size-probe save" in err and "'C2C_FlexibleSpace'" in err
    assert not any(k in repl.kinds() for k in ("reveal", "create_units", "save"))
    assert not list(saves_dir(tmp_path).iterdir())


def test_the_legacy_probe_map_script_name_is_still_a_size_probe_save(tmp_path, monkeypatch, capsys):
    """Saves made before the probe was renamed store the map script name C2C_SizeProbe: data, accepted as the probe."""
    assert s.PROBE_LEGACY_NAMES == ("C2C_SizeProbe",) and set(s.PROBE_LEGACY_NAMES) <= set(s.PROBE_NAMES)
    for name in s.PROBE_NAMES:
        repl = pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, grid=(132, 88), mapscript=name))
        spike.main(pm_argv(tmp_path, "--map", "132x88", "--name", "m-" + name))
        err = capsys.readouterr().err
        assert "not a size-probe save" not in err, (name, err)
        assert any(k in repl.kinds() for k in ("reveal", "create_units", "save")), name


def test_m2_a_plot_that_already_held_a_unit_does_not_count_as_a_created_one(tmp_path, monkeypatch, capsys):
    # initUnit did nothing anywhere, and the first marker plot already had a unit: the old "at least one" check passed
    pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, created_ok=False, present={(2, 2)}))
    rc = spike.main(pm_argv(tmp_path, "--map", "256x204", "--name", "m"))
    err = capsys.readouterr().err
    assert rc == s.EXIT_REPL and "did not confirm a new unit on (2, 2)" in err
    assert not (saves_dir(tmp_path) / "m-markers.CivBeyondSwordSave").exists()
    # and one new unit on a plot that held one is a pass
    assert s._unit_problem("unit 2 2 1 2", [(2, 2)]) is None
    assert s._unit_problem("unit 2 2 1 1", [(2, 2)]) is not None and s._unit_problem("", [(2, 2)]) is not None


def test_place_markers_writes_the_size_plan_into_the_marker_list(tmp_path, monkeypatch, capsys):
    pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, grid=(232, 224)))
    assert spike.main(pm_argv(tmp_path, "--map", "232x224", "--name", "m")) == s.EXIT_OK
    text = (tmp_path / "work" / "spike-saves" / "m-markers.txt").read_text()
    assert "grid 232 224\nscale 8\nblock 1\n" in text
    pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, grid=(128, 400)))
    assert spike.main(pm_argv(tmp_path, "--map", "128x400", "--name", "n", "--scale", "4", "--block", "1")) == s.EXIT_OK
    assert "grid 128 400\nscale 4\nblock 1\n" in (tmp_path / "work" / "spike-saves" / "n-markers.txt").read_text()
    assert spike.main(pm_argv(tmp_path, "--map", "128x400", "--name", "o", "--scale", "3", "--block", "2")) == s.EXIT_USAGE  # block sampling has a scale of 1


def test_size_plan_reads_the_committed_vectors_and_keeps_no_copy_of_the_policy():
    need_real_vectors()
    ef = REAL_VECTORS.parents[2]
    assert s.size_plan(232, 224, ef) == (8, 1) and s.size_plan(128, 400, ef) == (5, 1)
    assert s.size_plan(132, 88, ef) == (10, 1) and s.size_plan(4096, 100, ef) == (1, 2)
    for w, h in [(232, 208), (232, 300), (232, 400), (128, 204), (256, 204)]:  # the five marker-save sizes
        assert (w, h) in s.size_vectors(ef)


def test_size_plan_errors_for_a_grid_not_in_the_table_and_for_a_bad_table(tmp_path):
    need_real_vectors()
    ef = REAL_VECTORS.parents[2]
    with pytest.raises(s.HarnessError, match="no size-policy vector for 12x12"):
        s.size_plan(12, 12, ef)
    bad = tmp_path / s.SIZE_VECTORS_REL
    bad.parent.mkdir(parents=True)
    bad.write_text("# c\n\n232 224 8 1\n")
    with pytest.raises(s.HarnessError, match="not eight whole numbers"):
        s.size_vectors(tmp_path)
    with pytest.raises(s.HarnessError, match="cannot read the size-policy vectors"):
        s.size_vectors(tmp_path / "none")


@pytest.mark.parametrize("rows, message", [
    ("232 224 8 1 1 1 1 1\n232 224 4 1 1 1 1 1\n", r":3: the grid 232x224 is listed twice"),
    ("232 224 0 1 1 1 1 1\n", r":2: scale 0 and block 1 are out of range"),
    ("232 224 65 1 1 1 1 1\n", r"out of range"),
    ("232 224 1 4097 1 1 1 1\n", r"out of range"),
    ("232 224 2 2 1 1 1 1\n", r"out of range"),
])
def test_size_vectors_reject_a_duplicate_grid_and_out_of_range_values_with_the_line_number(tmp_path, rows, message):
    vec = tmp_path / s.SIZE_VECTORS_REL
    vec.parent.mkdir(parents=True)
    vec.write_text("# header\n" + rows.replace("232 224", "232 224", 1))
    with pytest.raises(s.HarnessError, match=message) as e:
        s.size_vectors(tmp_path)
    assert e.value.code == s.EXIT_IO
    vec.write_text("1 1 1 1 1 1 1 1\n64 64 64 1 1 1 1 1\n9 9 1 4096 1 1 1 1\n")  # the edges are valid
    assert s.size_vectors(tmp_path) == {(1, 1): (1, 1), (64, 64): (64, 1), (9, 9): (1, 4096)}


def test_place_markers_scale_and_block_each_override_only_their_own_value(tmp_path, monkeypatch, capsys):
    pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, grid=(232, 224)))  # the table says scale 8, block 1
    assert spike.main(pm_argv(tmp_path, "--map", "232x224", "--name", "a", "--scale", "4")) == s.EXIT_OK
    assert "scale 4\nblock 1\n" in (tmp_path / "work" / "spike-saves" / "a-markers.txt").read_text()
    # --block alone takes the scale from the table (8): block sampling needs a scale of 1, so this is refused with both values
    assert spike.main(pm_argv(tmp_path, "--map", "232x224", "--name", "b", "--block", "2")) == s.EXIT_USAGE
    assert "(got scale 8, block 2)" in capsys.readouterr().err


def test_place_markers_stops_for_a_grid_not_in_the_table_unless_scale_and_block_are_given(tmp_path, monkeypatch, capsys):
    pm_world(tmp_path, monkeypatch, MarkRepl(tmp_path, grid=(16, 16)))
    assert spike.main(pm_argv(tmp_path, "--map", "16x16", "--name", "a")) == s.EXIT_USAGE
    assert "no size-policy vector for 16x16" in capsys.readouterr().err
    assert spike.main(pm_argv(tmp_path, "--map", "16x16", "--name", "b", "--scale", "10", "--block", "1")) == s.EXIT_OK
