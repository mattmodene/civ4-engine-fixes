"""session_checks.py trace-reset (FIX-001 row 24, the test-build reset trace) and the direct-fill helper provoke waits with. The lines
are written in the format of modules/reset-trace/core/reset_trace.h (the test-only reset-trace module) and the minimap's
fill_trace.h; the check reads the marker and fields, not the module id."""

from __future__ import annotations

import session_checks as sc

T = "seq=0000000001 10:00:00 tid=1 INFO core mod: level=info module=reset-trace CIV4CEF-TEST-TRACE "


def lines(*rows: str) -> str:
    return "".join(T + r + "\n" for r in rows)


def test_two_complete_pairs_pass():
    code, why = sc.trace_reset_check(lines("reset n=1 at=enter", "reset n=1 at=exit", "reset n=2 at=enter", "reset n=2 at=exit"))
    assert code == sc.PASS and "2 complete" in why


def test_one_pair_fails_and_unbalanced_lines_fail():
    assert sc.trace_reset_check(lines("reset n=1 at=enter", "reset n=1 at=exit"))[0] == sc.FAIL
    for rows in (("reset n=1 at=enter", "reset n=2 at=enter", "reset n=2 at=exit"), ("reset n=1 at=exit",),
                 ("reset n=1 at=enter", "reset n=1 at=exit", "reset n=2 at=enter", "reset n=2 at=exit", "reset n=3 at=enter")):
        code, why = sc.trace_reset_check(lines(*rows))
        assert code == sc.FAIL and "unbalanced" in why


def test_no_reset_line_or_the_trace_off_is_not_exercised():
    assert sc.trace_reset_check("")[0] == sc.NOT_EXERCISED
    code, why = sc.trace_reset_check(lines("reset trace off reason=window-missing"))
    assert code == sc.NOT_EXERCISED and "window-missing" in why


def test_the_command_line_judges_only_the_byte_range(tmp_path, capsys):
    before = lines("reset n=1 at=enter", "reset n=1 at=exit")
    between = lines("reset n=2 at=enter", "reset n=2 at=exit", "reset n=3 at=enter", "reset n=3 at=exit")
    log = tmp_path / "game.log"
    log.write_text(before + between + lines("reset n=4 at=enter"))
    since, until = len(before.encode()), len((before + between).encode())
    assert sc.main(["trace-reset", str(log), "--since-byte", str(since), "--until-byte", str(until)]) == sc.PASS
    assert sc.main(["trace-reset", str(log)]) == sc.FAIL                     # the whole log holds the open enter n=4


def test_direct_fills_of_command_anchor_on_the_accepted_line_and_seq():
    fill = "x CIV4CEF-TEST-TRACE fill n=%d k=1 caller-rva=0x1 label=none in-create=0 shade=0x00000000\n"
    acc = "m automation: accepted command=%s seq=%d\n"
    res = "m automation: command=%s seq=%d result=called\n"
    text = (fill % 1 + acc % ("fill-light", 1) + fill % 2 + res % ("fill-light", 1) + fill % 3 + acc % ("fill-rebuild", 2) + fill % 4)
    assert [f["n"] for f in sc.direct_fills_of_command(text, "fill-light", 1)] == ["2", "3"]   # before and after the result, not 1 or 4
    assert [f["n"] for f in sc.direct_fills_of_command(text, "fill-rebuild", 2)] == ["4"]
    assert sc.direct_fills_of_command(text, "fill-light", 11) == [] and sc.direct_fills_of_command(text, "fill-light", 9) == []
    assert sc.command_slice("", "fill-light", 1) is None
