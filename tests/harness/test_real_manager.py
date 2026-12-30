"""The one opt-in test against a REAL civ4ml-manager (CEF-007): the harness's client reads what the real binary prints for the commands of
a profile run that touch no game folder's files: ``status`` of a synthetic install, ``profile new --replace`` of a ``test-`` profile with
no stages, ``profile apply`` of it as a dry run, and ``profile delete``.

SKIPPED BY DEFAULT. It runs only when the environment the suite was started in names the binary in ``CIV4ML_MANAGER_BIN``. The real
manager reads the host's process table (its game-running check), so while a game is running or lingering its dry-run apply is
refused and the test fails: run it with the game down for a clean result (this is a result, not a harm; the test touches only a synthetic
HOME and game folder, and nothing hides the game from the manager's check):

    env CIV4ML_MANAGER_BIN=/path/to/civ4ml-manager \\
        python3 -I -B -m pytest -q -p no:cacheprovider tests/harness/test_real_manager.py

The manager runs with HOME and the XDG folders inside pytest's temporary folder, over a synthetic game folder (it holds
``civ4-test-synthetic``), so neither the owner's profiles nor a real game folder is read or written. Nothing is applied (``--yes`` is
never passed) and nothing is launched.
"""

from __future__ import annotations

import os

import pytest
from support import original_env
from test_profile_run import GAME_REL

import manager as mgr
import profile_run as pr

BIN = original_env("CIV4ML_MANAGER_BIN")

pytestmark = pytest.mark.skipif(not BIN, reason="opt-in: set CIV4ML_MANAGER_BIN to a civ4ml-manager binary (run it with the game "
                                               "down: the manager reads the host's process table and refuses while a game runs)")


@pytest.fixture
def real(tmp_path):
    home = tmp_path / "home-root"
    game = home / GAME_REL.removeprefix("home/")
    game.mkdir(parents=True)
    (game / pr.SYNTHETIC_MARKER).write_text("synthetic\n")
    (game / "Civ4BeyondSword.exe").write_text("placeholder\n")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_DATA_HOME": str(home / ".local" / "share"), "XDG_STATE_HOME": str(home / ".local" / "state"),
           "XDG_CACHE_HOME": str(home / ".cache"), "LANG": "C.UTF-8"}
    return mgr.Manager(BIN, env=env), game


def test_the_real_manager_speaks_format_1_for_the_commands_of_a_profile_run(real):
    client, game = real
    reply, status = client.status("steam", game)
    assert reply.exit == 0 and reply.outcome == "reported" and isinstance(status.drift, list)
    name = "test-harness-real-check"
    made = client.profile_new(name, "test", mgr.ProfileSpec(), replace=True)
    assert made.exit == 0 and made.outcome in ("created", "replaced")
    try:
        plan = client.apply(name, "steam", game)      # a dry run: no --yes, nothing is applied
        assert plan.exit == 0 and plan.outcome in ("dry-run", "nothing")
        if plan.outcome == "dry-run":
            assert mgr.plan_digest(plan).startswith(mgr.DIGEST_PLAN)
    finally:
        gone = client.profile_delete(name)
        assert gone.exit == 0 and gone.outcome == "deleted"
    protected = client.profile_new("none", "test", mgr.ProfileSpec(), replace=True)
    assert protected.exit == 1 and protected.reason == "profile-protected"
