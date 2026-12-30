"""`civ4-test spike capture` (`harness/capture.py`): the screenshot of the game window through read-only X clients, the fallbacks, the
blank-picture refusal, the PNG reader and writer. Fake X tools only; nothing launches and no real window is read.
"""

from __future__ import annotations

import json
import pathlib
import zlib

import pytest

import capture as s  # noqa: E402
import spike  # noqa: E402


# ------------------------------------------------------------------------------------------------ capture
# FIX-001 "Capture": window capture by `import -window`, `xwd -id` with `xwininfo`, then ffmpeg x11grab; fake commands.

WIN_W, WIN_H = 320, 240  # a window size that passes the geometry criterion
XWININFO_TREE = ('\nxwininfo: Window id: 0x1a4 (the root window) (has no name)\n\n  Root window id: 0x1a4\n'
                 '  Parent window id: 0x0\n     2 children:\n     0x4a00007 "Civ IV: Beyond The Sword": '
                 '("steam_app_8800" "steam_app_8800")  320x240+10+20  +10+20\n'
                 '     0x2000001 "xterm": ("xterm" "XTerm")  10x10+0+0  +0+0\n')
XWININFO_ID = ('\nxwininfo: Window id: 0x4a00007 "Civ IV: Beyond The Sword"\n\n  Absolute upper-left X:  10\n'
               '  Absolute upper-left Y:  20\n  Relative upper-left X:  0\n  Width: 320\n  Height: 240\n'
               '  Depth: 24\n  Map State: IsViewable\n')


def gradient_rows(w=WIN_W, h=WIN_H, flat=False):
    return [b"".join(bytes((0, 0, 0) if flat else ((x * 4) % 256, (y * 5) % 256, 99)) for x in range(w))
            for y in range(h)]


def make_xwd(w=WIN_W, h=WIN_H, flat=False) -> bytes:
    import struct
    head = struct.pack(">25I", 100, 7, 2, 24, w, h, 0, 0, 32, 0, 32, 32, w * 4, 4, 0xFF0000, 0xFF00, 0xFF, 8, 256, 0,
                       w, h, 0, 0, 0)
    body = b"".join(b"".join(bytes((99, 0, 0, 0) if flat else (99, (y * 5) % 256, (x * 4) % 256, 0)) for x in range(w))
                    for y in range(h))
    return head + body


class FakeCapture:
    """Stands in for capture_run: answers xwininfo, writes the file `import`, `xwd` and `ffmpeg` are asked to write."""

    def __init__(self, blank=(), fail=(), tree=XWININFO_TREE, info=XWININFO_ID, nearly_blank=(), locked=False, wm=""):
        self.blank, self.fail, self.tree, self.calls = set(blank), set(fail), tree, []
        self.info, self.nearly_blank, self.locked, self.sessions, self.wm = info, set(nearly_blank), locked, [], wm

    def __call__(self, argv, timeout):
        if argv[0] == "loginctl":   # the session pre-check: read only, kept out of `calls` (the X clients)
            self.sessions.append(argv)
            return 0, "yes\n" if self.locked else "no\n"
        self.calls.append(argv)
        tool = argv[0]
        if tool == "xwininfo":
            return 0, (self.tree if "-root" in argv else self.info)
        if tool == "xprop":   # the window manager's hints for one window (read only)
            return 0, self.wm
        if tool in self.fail:
            return 1, f"{tool}: cannot open"
        flat = tool in self.blank
        if tool in self.nearly_blank:  # one colour and a few stray pixels, as ffmpeg x11grab gave in game
            rows = [bytearray(r) for r in gradient_rows(flat=True)]
            rows[5][9:12] = bytes((255, 255, 255))
            s.write_png(pathlib.Path(argv[-1]), WIN_W, WIN_H, [bytes(r) for r in rows])
            return 0, ""
        if tool == "import":
            s.write_png(pathlib.Path(argv[-1]), WIN_W, WIN_H, gradient_rows(flat=flat))
        elif tool == "xwd":
            pathlib.Path(argv[argv.index("-out") + 1]).write_bytes(make_xwd(flat=flat))
        elif tool == "ffmpeg":
            s.write_png(pathlib.Path(argv[-1]), WIN_W, WIN_H, gradient_rows(flat=flat))
        return 0, ""


def cap_world(monkeypatch, fake, tools=("xwininfo", "xprop", "import", "xwd", "ffmpeg")):
    monkeypatch.setattr(s, "capture_run", fake)
    monkeypatch.setattr(s.shutil, "which", lambda n: f"/usr/bin/{n}" if n in tools else None)
    monkeypatch.setenv("DISPLAY", ":0")


def cap_argv(tmp_path, *extra, name="shot"):
    return ["capture", "--out-dir", str(tmp_path / "cap"), "--name", name, *extra]


def test_capture_with_import_writes_a_png_and_nothing_else(tmp_path, monkeypatch, capsys):
    fake = FakeCapture()
    cap_world(monkeypatch, fake)
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_OK
    assert sorted(p.name for p in (tmp_path / "cap").iterdir()) == ["shot.png"]
    w, h, _bpp, _rows = s.read_png((tmp_path / "cap" / "shot.png").read_bytes())
    assert (w, h) == (WIN_W, WIN_H)
    # found by title, its geometry checked, then looked up again for the capture, then the capture
    assert [c[:2] for c in fake.calls[:3]] == [["xwininfo", "-root"], ["xwininfo", "-id"], ["xwininfo", "-id"]]
    assert ["import", "-window", "0x4a00007"] == fake.calls[3][:3]
    assert not any(c[0] in ("xwd", "ffmpeg") for c in fake.calls)  # the first working method wins


def test_capture_falls_back_to_xwd_when_import_is_blank(tmp_path, monkeypatch, capsys):
    cap_world(monkeypatch, FakeCapture(blank={"import"}))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_OK
    err = capsys.readouterr().err
    assert "import: blank" in err
    w, h, _bpp, rows = s.read_png((tmp_path / "cap" / "shot.png").read_bytes())
    assert (w, h) == (WIN_W, WIN_H) and rows[3][0:3] == bytes((0, 15, 99))  # the xwd's BGRA decoded to RGB
    assert sorted(p.name for p in (tmp_path / "cap").iterdir()) == ["shot.png"]  # no part files left


def test_capture_falls_back_to_ffmpeg_with_the_window_rectangle(tmp_path, monkeypatch):
    fake = FakeCapture(fail={"import", "xwd"})
    cap_world(monkeypatch, fake)
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_OK
    ff = [c for c in fake.calls if c[0] == "ffmpeg"][0]
    assert "x11grab" in ff and "320x240" in ff and ":0+10,20" in ff and ff.count("-frames:v") == 1


def test_capture_a_blank_picture_from_every_method_is_an_error_never_a_pass(tmp_path, monkeypatch, capsys):
    cap_world(monkeypatch, FakeCapture(blank={"import", "xwd", "ffmpeg"}))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    err = capsys.readouterr().err
    assert err.count("blank") == 3 and "never a pass" in err
    assert list((tmp_path / "cap").iterdir()) == []


def test_capture_every_method_failing_or_missing_is_an_error(tmp_path, monkeypatch, capsys):
    cap_world(monkeypatch, FakeCapture(fail={"import", "xwd", "ffmpeg"}))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    cap_world(monkeypatch, FakeCapture(), tools=("xwininfo",))
    assert spike.main(cap_argv(tmp_path, name="two")) == s.EXIT_CAPTURE
    assert "is not installed" in capsys.readouterr().err


def test_capture_without_xwininfo_or_a_window_is_an_error(tmp_path, monkeypatch, capsys):
    cap_world(monkeypatch, FakeCapture(), tools=("import",))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE and "xwininfo is not installed" in capsys.readouterr().err
    cap_world(monkeypatch, FakeCapture(tree='     0x2000001 "xterm": ("xterm" "XTerm")\n'))
    assert spike.main(cap_argv(tmp_path, name="b")) == s.EXIT_CAPTURE and "no window with" in capsys.readouterr().err


def test_capture_several_matching_windows_need_a_window_id(tmp_path, monkeypatch, capsys):
    two = XWININFO_TREE + '     0x4a00009 "Civ IV: Beyond The Sword launcher": ("a" "b")\n'
    fake = FakeCapture(tree=two)
    cap_world(monkeypatch, fake)
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE and "pass --window-id" in capsys.readouterr().err
    assert spike.main(cap_argv(tmp_path, "--window-id", "0x4a00007", name="named")) == s.EXIT_OK


def test_capture_refuses_a_locked_session_before_any_window_is_read(tmp_path, monkeypatch, capsys):
    fake = FakeCapture(locked=True)
    cap_world(monkeypatch, fake)
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    assert "display not available: session locked" in capsys.readouterr().err
    assert fake.calls == [] and fake.sessions and fake.sessions[0][:2] == ["loginctl", "show-session"]
    assert not (tmp_path / "cap").exists()


UNMAPPED = XWININFO_ID.replace("IsViewable", "IsUnMapped")
ICONIC = "WM_STATE(WM_STATE):\n\t\twindow state: Iconic\n\t\ticon window: 0x0\n_NET_WM_STATE(ATOM) = _NET_WM_STATE_HIDDEN\n"
NORMAL = "WM_STATE(WM_STATE):\n\t\twindow state: Normal\n\t\ticon window: 0x0\n_NET_WM_STATE(ATOM) = \n"


def test_capture_refuses_a_minimised_window_as_display_not_available(tmp_path, monkeypatch, capsys):
    """Run s5-20261215: only a window the window manager says is minimised is refused as such."""
    cap_world(monkeypatch, FakeCapture(info=UNMAPPED, wm=ICONIC))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    err = capsys.readouterr().err
    assert "display not available: window minimised" in err and "IsUnMapped" in err
    assert not (tmp_path / "cap").exists()


@pytest.mark.parametrize("hints", ["", NORMAL])
def test_capture_a_window_that_is_only_not_drawn_is_tried_not_called_unmapped(tmp_path, monkeypatch, capsys, hints):
    """Run s5-20261215: the window was only covered by the terminal and xwininfo said IsUnMapped; that is not a minimised window. The capture goes
    on, says the window is not drawn (covered, another workspace) and keeps the picture it gets."""
    fake = FakeCapture(info=UNMAPPED, wm=hints)
    cap_world(monkeypatch, fake)
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_OK
    out = capsys.readouterr()
    assert "not drawn" in out.err and "covered" in out.err and "unmapped" not in out.err.replace("IsUnMapped", "")
    assert (tmp_path / "cap" / "shot.png").exists()


def test_capture_a_not_drawn_window_that_no_method_can_read_says_so_and_exits_9(tmp_path, monkeypatch, capsys):
    cap_world(monkeypatch, FakeCapture(info=UNMAPPED, fail={"import", "xwd", "ffmpeg"}))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    err = capsys.readouterr().err
    assert "window is not drawn" in err and "raise the window" in err


def test_a_viewable_window_asks_the_window_manager_nothing(tmp_path, monkeypatch):
    fake = FakeCapture()
    cap_world(monkeypatch, fake)
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_OK
    assert not any(c[0] == "xprop" for c in fake.calls)


def test_the_display_check_of_a_run_that_needs_a_picture_refuses_a_not_drawn_window_by_its_own_name(monkeypatch):
    """device-reset and the other callers of `display_check` keep refusing (a mode change must not start unless the compare can be captured),
    but say `not drawn`, not `unmapped`, and not `minimised`."""
    import argparse
    cap_world(monkeypatch, FakeCapture(info=UNMAPPED, wm=NORMAL))
    args = argparse.Namespace(capture_timeout=5, window_id="0x4a00007", window_title="Civ IV", expect_size=None)
    with pytest.raises(s.HarnessError) as ei:
        s.display_check(args)
    assert ei.value.code == 9 and "window not drawn" in str(ei.value) and "minimised" not in str(ei.value).replace("not minimised", "")


def test_the_session_check_treats_a_missing_or_failing_loginctl_as_not_locked(monkeypatch):
    monkeypatch.setattr(s, "capture_run", lambda argv, timeout: (127, "loginctl: not found"))
    assert s.session_locked(5) is False
    monkeypatch.setattr(s, "capture_run", lambda argv, timeout: (0, "yes\n"))
    assert s.session_locked(5) is True


def test_capture_refuses_a_folder_inside_a_repository(tmp_path, monkeypatch, capsys):
    fake = FakeCapture()
    cap_world(monkeypatch, fake)
    repo = tmp_path / "repo"
    (repo / (".gi" + "t")).mkdir(parents=True)
    rc = spike.main(["capture", "--out-dir", str(repo / "pics"), "--name", "x"])
    assert rc == s.EXIT_REFUSED and "inside a repository" in capsys.readouterr().err
    assert not (repo / "pics").exists() and fake.calls == []


def test_capture_allows_the_output_root():
    import config

    assert s.outside_every_repo(config.work_dir() / "pics") is None


def test_capture_never_overwrites_a_picture(tmp_path, monkeypatch, capsys):
    cap_world(monkeypatch, FakeCapture())
    out = tmp_path / "cap"
    out.mkdir()
    (out / "shot.png").write_bytes(b"the owner's")
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_REFUSED
    assert (out / "shot.png").read_bytes() == b"the owner's"


def test_capture_calibrate_records_which_method_worked_and_the_geometry(tmp_path, monkeypatch, capsys):
    fake = FakeCapture(blank={"import"})
    cap_world(monkeypatch, fake)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert spike.main(cap_argv(tmp_path, "--calibrate", name="cal")) == s.EXIT_OK
    out = tmp_path / "cap"
    assert sorted(p.name for p in out.iterdir()) == ["cal-calibration.json", "cal-ffmpeg.png", "cal-xwd.png"]
    rec = json.loads((out / "cal-calibration.json").read_text())
    assert rec["geometry"] == {"x": 10, "y": 20, "width": WIN_W, "height": WIN_H} and rec["window_id"] == "0x4a00007"
    assert rec["first_working"] == "xwd" and rec["methods"]["import"]["ok"] is False
    assert rec["methods"]["xwd"]["ok"] is True and rec["methods"]["xwd"]["matches_window_size"] is True
    assert rec["session"] == {"XDG_SESSION_TYPE": "wayland", "wayland_display_set": True, "display_set": True}
    assert len([c for c in fake.calls if c[0] in ("import", "xwd", "ffmpeg")]) == 3  # every method was tried


def test_capture_calibrate_with_no_working_method_is_an_error_but_records_it(tmp_path, monkeypatch):
    cap_world(monkeypatch, FakeCapture(blank={"import", "xwd", "ffmpeg"}))
    assert spike.main(cap_argv(tmp_path, "--calibrate", name="cal")) == s.EXIT_CAPTURE
    rec = json.loads((tmp_path / "cap" / "cal-calibration.json").read_text())
    assert rec["first_working"] is None and not any(m["ok"] for m in rec["methods"].values())


def test_capture_only_ever_runs_read_only_x_clients(tmp_path, monkeypatch):
    fake = FakeCapture(fail={"import", "xwd"})
    cap_world(monkeypatch, fake)
    spike.main(cap_argv(tmp_path, "--calibrate", name="c"))
    assert {c[0] for c in fake.calls} <= {"xwininfo", "xprop", "import", "xwd", "ffmpeg"}
    assert not any(x in " ".join(" ".join(c) for c in fake.calls) for x in ("xdotool", "xte", "xset", "kill", "wine"))


def test_read_png_handles_every_filter_type():
    import struct
    import zlib
    w, h = 5, 5
    img = [bytes((x * 30 + y * 7) % 256 for x in range(w)) for y in range(h)]  # 8-bit grey
    raw = b""
    for y in range(h):
        prev = img[y - 1] if y else bytes(w)
        ft = y % 5
        row = bytearray()
        for i in range(w):
            a = img[y][i - 1] if i else 0
            b = prev[i]
            c = prev[i - 1] if i else 0
            pred = (0, a, b, (a + b) >> 1,
                    a if (abs(b - c) <= abs(a - c) and abs(b - c) <= abs(a + b - 2 * c)) else
                    (b if abs(a - c) <= abs(a + b - 2 * c) else c))[ft]
            row.append((img[y][i] - pred) & 255)
        raw += bytes([ft]) + bytes(row)

    def chunk(k, d):
        return struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d) & 0xFFFFFFFF)

    png = (s.PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    got = s.read_png(png)
    assert got[:3] == (w, h, 1) and got[3] == img
    with pytest.raises(s.CaptureProblem):
        s.read_png(b"not a png")


def test_capture_default_window_title_is_the_games_and_stays_configurable(tmp_path, monkeypatch, capsys):
    assert spike.build_parser().parse_args(["capture", "--out-dir", "x", "--name", "y"]).window_title == \
        "Civ IV: Beyond The Sword"
    other = XWININFO_TREE.replace("Civ IV: Beyond The Sword", "Civilization IV")
    cap_world(monkeypatch, FakeCapture(tree=other))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE and "no window with 'Civ IV: Beyond The Sword'" in \
        capsys.readouterr().err
    assert spike.main(cap_argv(tmp_path, "--window-title", "Civilization IV", name="b")) == s.EXIT_OK


def test_capture_the_window_geometry_is_a_second_criterion(tmp_path, monkeypatch, capsys):
    small = XWININFO_ID.replace("Width: 320", "Width: 64").replace("Height: 240", "Height: 48")
    cap_world(monkeypatch, FakeCapture(info=small))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    assert "has the title but not the geometry" in capsys.readouterr().err
    cap_world(monkeypatch, FakeCapture(info=UNMAPPED, wm=ICONIC))
    assert spike.main(cap_argv(tmp_path, name="b")) == s.EXIT_CAPTURE and "minimised" in capsys.readouterr().err
    cap_world(monkeypatch, FakeCapture())
    assert spike.main(cap_argv(tmp_path, "--expect-size", "2048x1152", name="c")) == s.EXIT_CAPTURE
    assert "not the expected 2048x1152" in capsys.readouterr().err
    assert spike.main(cap_argv(tmp_path, "--expect-size", "320x240", name="d")) == s.EXIT_OK
    # a named window is checked too
    cap_world(monkeypatch, FakeCapture(info=small))
    assert spike.main(cap_argv(tmp_path, "--window-id", "0x4a00007", name="e")) == s.EXIT_CAPTURE


def test_capture_an_almost_one_colour_picture_is_blank(tmp_path, monkeypatch, capsys):
    # ffmpeg x11grab returned "ok" with one sampled colour in game (2026-12-01): that path must fail now
    cap_world(monkeypatch, FakeCapture(fail={"import", "xwd"}, nearly_blank={"ffmpeg"}))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    err = capsys.readouterr().err
    assert "ffmpeg: blank: one colour fills" in err and "never a pass" in err
    assert list((tmp_path / "cap").iterdir()) == []
    # the picture of a real game (many colours, none dominant) is not blank
    cap_world(monkeypatch, FakeCapture())
    assert spike.main(cap_argv(tmp_path, name="real")) == s.EXIT_OK


def test_capture_methods_are_tried_in_the_calibrated_order():
    assert s.CAPTURE_METHODS == ("import", "xwd", "ffmpeg")


def test_capture_a_conversion_or_link_oserror_is_a_capture_problem_not_exit_5(tmp_path, monkeypatch, capsys):
    cap_world(monkeypatch, FakeCapture(fail={"import", "ffmpeg"}))
    monkeypatch.setattr(s, "xwd_to_png", lambda a, b: (_ for _ in ()).throw(OSError("disk full")))
    assert spike.main(cap_argv(tmp_path)) == s.EXIT_CAPTURE
    assert "could not convert its dump (disk full)" in capsys.readouterr().err
    monkeypatch.undo()
    cap_world(monkeypatch, FakeCapture())
    monkeypatch.setattr(s.os, "link", lambda a, b: (_ for _ in ()).throw(OSError("no links here")))
    assert spike.main(cap_argv(tmp_path, name="two")) == s.EXIT_CAPTURE and "could not be kept" in capsys.readouterr().err


def test_m4_read_png_refuses_a_short_header_and_a_bomb():
    import struct
    import zlib

    def chunk(k, d):
        return struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d) & 0xFFFFFFFF)

    with pytest.raises(s.CaptureProblem, match="header chunk"):
        s.read_png(s.PNG_SIG + chunk(b"IHDR", b"\0\0") + chunk(b"IDAT", b"x"))
    bomb = (s.PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(50_000_000), 9)) + chunk(b"IEND", b""))
    with pytest.raises(s.CaptureProblem, match="wrong length"):
        s.read_png(bomb)
