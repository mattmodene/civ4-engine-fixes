"""config.py and mods.py: where the harness finds things (option, environment, local.ini), the output root's refusals, the
optional Heroic reader's stand-in, and the mod targets."""

from __future__ import annotations

import pathlib

import config
import mods
import pytest


def ini(tmp_path, monkeypatch, text):
    path = tmp_path / "cfg" / "local.ini"
    path.parent.mkdir()
    path.write_text(text)
    monkeypatch.setenv("CIV4_HARNESS_INI", str(path))
    return path


def test_an_option_beats_the_environment_beats_the_file(tmp_path, monkeypatch):
    ini(tmp_path, monkeypatch, "[paths]\nloader_repo = from-file\n")
    monkeypatch.delenv("CIV4ML_REPO", raising=False)
    assert config.loader_repo() == tmp_path / "cfg" / "from-file"      # a relative path is relative to the file
    monkeypatch.setenv("CIV4ML_REPO", str(tmp_path / "env"))
    assert config.loader_repo() == tmp_path / "env"
    assert config.loader_repo(tmp_path / "opt") == tmp_path / "opt"


def test_nothing_is_a_machine_default(tmp_path, monkeypatch):
    for name in ("CIV4ML_REPO", "CIV4DBG_REPO", "CIV4_MOD_ROOT", "CIV4_SAVE_COPY_DIR", "CIV4_HEROIC_MODULE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CIV4_HARNESS_INI", str(tmp_path / "absent.ini"))
    assert config.loader_repo() is None and config.debug_tools() is None and config.mod_root() is None
    assert config.save_copy_dir() is None and config.heroic_module() is None
    assert config.protected_roots() == []
    with pytest.raises(config.ConfigError, match="CIV4ML_REPO"):
        config.need(config.loader_repo(), "loader", "--loader-repo", config.ENV_LOADER, "loader_repo")


def test_the_output_root_defaults_outside_every_repository(tmp_path, monkeypatch):
    monkeypatch.delenv("CIV4_TEST_WORK", raising=False)
    monkeypatch.setenv("CIV4_HARNESS_INI", str(tmp_path / "absent.ini"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert config.work_dir() == tmp_path / "state" / "civ4-test"


def test_an_output_root_inside_a_git_work_tree_is_refused(tmp_path, monkeypatch):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    monkeypatch.setenv("CIV4_TEST_WORK", str(tmp_path / "repo" / "work"))
    with pytest.raises(config.ConfigError, match="inside the git work tree"):
        config.work_dir()
    assert config.work_dir(tmp_path / "elsewhere") == tmp_path / "elsewhere"


def test_the_repository_itself_is_never_the_output_root(monkeypatch):
    monkeypatch.setenv("CIV4_TEST_WORK", str(config.ROOT / "work"))
    with pytest.raises(config.ConfigError):
        config.work_dir()


def test_protected_roots_come_from_the_file(tmp_path, monkeypatch):
    ini(tmp_path, monkeypatch, "[protected]\nroot = /a/mod\n    rel/fork\n")
    assert config.protected_roots() == [pathlib.Path("/a/mod"), tmp_path / "cfg" / "rel" / "fork"]


def test_a_broken_file_is_a_config_error(tmp_path, monkeypatch):
    ini(tmp_path, monkeypatch, "not an ini file\n")
    with pytest.raises(config.ConfigError, match="cannot read"):
        config.read_ini()


def test_without_a_heroic_module_the_reader_stands_in_and_refuses_on_use(monkeypatch, tmp_path):
    monkeypatch.delenv("CIV4_HEROIC_MODULE", raising=False)
    monkeypatch.setenv("CIV4_HARNESS_INI", str(tmp_path / "absent.ini"))
    h = config.load_heroic()
    assert h.AVAILABLE is False and h.DEFAULT_APP_NAME == ""
    with pytest.raises(config.ConfigError, match="not configured"):
        h.resolve(None, "x", None, 20.0)


def test_a_configured_heroic_module_is_loaded_as_heroic(tmp_path, monkeypatch):
    mod = tmp_path / "my_reader.py"
    mod.write_text("DEFAULT_APP_NAME = 'abc'\n")
    monkeypatch.setenv("CIV4_HEROIC_MODULE", str(mod))
    h = config.load_heroic()
    assert h.AVAILABLE is True and h.DEFAULT_APP_NAME == "abc"


def test_the_c2c_mod_target_is_the_default_and_bts_is_the_plain_game(monkeypatch):
    monkeypatch.delenv("CIV4_MOD_TARGET", raising=False)
    p = mods.current()
    assert (p.mod_name, p.identity_type, p.default_map_script, p.new_game_banner) == (
        "Caveman2Cosmos", "C2C_ERA_PREHISTORIC", "C2C_FlexibleSpace", "C2C: Custom Game")
    monkeypatch.setenv("CIV4_MOD_TARGET", "bts")
    assert mods.current().mod_name == "" and mods.current().identity_type == ""
    monkeypatch.setenv("CIV4_MOD_TARGET", "nope")
    with pytest.raises(KeyError, match="known: bts, c2c"):
        mods.current()
