"""The run lock in the harness run root (`harness/run_lock.py`; CEF-007 item 5) and the shared /proc readers.

One run at a time: `acquire` creates `run.lock` exclusively and never through a link; a lock that is there refuses with `run-active`,
alive or stale (a stale lock is not free: the refusal names `civ4-test profile restore --run-dir`); a lock that is not ours is never
taken over or removed; `release` removes only the run's own lock. Nothing here writes in a game folder, and the tests run on the fake
process table (conftest's `fake_proc`).
"""

from __future__ import annotations

import json
import os
import pathlib

import pytest

import run_lock as rl  # noqa: E402

DISPATCHER = pathlib.Path(__file__).resolve().parents[2] / "harness" / "civ4-test"
RID = "20261213-120000-abcd"


def test_acquire_writes_the_lock_once_and_release_removes_only_its_own(tmp_path):
    fields = rl.acquire(tmp_path, RID, tmp_path / "run")
    lock = rl.lock_path(tmp_path)
    assert json.loads(lock.read_text())["run_id"] == RID and fields["pid"] == os.getpid()
    assert rl.read_lock(tmp_path) == (True, rl.parse_lock(lock.read_bytes()))
    assert rl.release(tmp_path, "20261213-120000-ffff") is False and lock.exists()
    assert rl.release(tmp_path, RID) is True and not lock.exists()
    assert rl.release(tmp_path, RID) is True   # already absent


def test_a_live_lock_refuses_a_second_run(tmp_path):
    rl.acquire(tmp_path, RID, tmp_path / "run")
    with pytest.raises(rl.RunLockError) as exc:
        rl.acquire(tmp_path, "20261213-120001-abcd", tmp_path / "other")
    assert exc.value.word == "run-active" and "wait for it" in str(exc.value)


@pytest.mark.parametrize("field,value", [("boot_id", "another-boot"), ("pid_ns", "pid:[1]")])
def test_a_stale_lock_still_refuses_and_names_the_restore(tmp_path, field, value):
    rl.acquire(tmp_path, RID, tmp_path / "run")
    lock = rl.lock_path(tmp_path)
    d = json.loads(lock.read_text())
    d[field] = value
    lock.write_text(json.dumps(d))
    why = rl.refusal(tmp_path)
    assert why is not None and why.word == "run-active"
    assert f"civ4-test profile restore --run-dir {tmp_path / 'run'}" in str(why) and "not free" in str(why)
    with pytest.raises(rl.RunLockError):
        rl.acquire(tmp_path, "20261213-120001-abcd", tmp_path / "other")
    assert lock.exists()


@pytest.mark.parametrize("field,value", [("pid_start", "1"), ("pid", 2 ** 22 + 7)])
def test_a_run_whose_recording_command_has_exited_is_held_not_stale(tmp_path, field, value):
    """Run s5-20261215: a run is many `civ4-test` commands and the lock records the one that started it (`profile apply`), which exits at
    once. That is the normal state between commands, not a run that did not finish: the status said STALE right after an apply."""
    rl.acquire(tmp_path, RID, tmp_path / "run")
    lock = rl.lock_path(tmp_path)
    d = json.loads(lock.read_text())
    d[field] = value
    lock.write_text(json.dumps(d))
    assert rl.describe(tmp_path).startswith("run lock: held") and "STALE" not in rl.describe(tmp_path)
    why = str(rl.refusal(tmp_path))
    assert "wait for it" in why and "did not finish" not in why and "whose process is gone" not in why
    assert f"civ4-test profile restore --run-dir {tmp_path / 'run'}" in why   # still names how the run ends


@pytest.mark.parametrize("content", [b"", b"not json", b'{"schema": "civ4-run-lock"}', b"#" * (rl.MAX_LOCK_BYTES + 10)])
def test_anything_else_at_the_path_is_never_taken_over_or_removed(tmp_path, content):
    lock = rl.lock_path(tmp_path)
    lock.write_bytes(content)
    assert rl.read_lock(tmp_path) == (True, None)
    why = rl.refusal(tmp_path)
    assert why is not None and "not a readable run lock" in str(why)
    assert rl.release(tmp_path, RID) is False and lock.read_bytes() == content


def test_a_link_at_the_path_is_not_followed(tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("x")
    rl.lock_path(tmp_path).symlink_to(target)
    assert rl.read_lock(tmp_path) == (True, None)
    with pytest.raises(rl.RunLockError):
        rl.acquire(tmp_path, RID, tmp_path / "run")
    assert target.read_text() == "x"


def test_describe_says_none_held_or_stale(tmp_path):
    assert rl.describe(tmp_path).startswith("run lock: none")
    rl.acquire(tmp_path, RID, tmp_path / "run")
    assert rl.describe(tmp_path).startswith("run lock: held")
    lock = rl.lock_path(tmp_path)
    d = json.loads(lock.read_text())
    d["boot_id"] = "another-boot"
    lock.write_text(json.dumps(d))
    assert rl.describe(tmp_path).startswith("run lock: STALE")


def test_pid_start_reads_field_22_even_when_the_command_name_holds_spaces_and_brackets(monkeypatch):
    fake = "123 (a b) (c) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 987654 0 0"
    monkeypatch.setattr(pathlib.Path, "read_text", lambda self, *a, **k: fake)
    assert rl.pid_start(123) == "987654"


def test_a_held_lock_says_whether_the_recorded_command_still_exists_as_information_only(tmp_path):
    rl.acquire(tmp_path, RID, tmp_path / "run")                     # recorded by this very process: it exists
    assert "starting command: still running" in rl.describe(tmp_path) and "STALE" not in rl.describe(tmp_path)
    lock = rl.lock_path(tmp_path)
    d = json.loads(lock.read_text())
    d["pid_start"] = "1"                                             # the pid is another process now, or gone
    lock.write_text(json.dumps(d))
    text = rl.describe(tmp_path)
    assert text.startswith("run lock: held") and "starting command: exited" in text and "STALE" not in text
    assert "starting command: exited" in str(rl.refusal(tmp_path))
