# fix001 Index

**Purpose**: The FIX-001 saves session of the agent test harness. Lists direct children only.
**Last Updated**: 2026-12-14
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[saves_plan.py](./saves_plan.py)** - The plan of saves to make: sizes, map script, marker lists, and the command to regenerate them (shape only; no hashes are kept in the repository)
- **[phase_a.py](./phase_a.py)** - Phase A: making the saves, one launch each or all in a group
- **[session_driver.py](./session_driver.py)** - The saves-session driver (phases A, C0, C, B, D and F; phase F is ledger rows 15 and 24 on one save (`F --save NAME [--size WxH]` or `--load-save FILE`), run under a test profile that lists the `kind=test` stage (`make stage-test`: the test build with the fill and texture trace; CEF-006, FIX-001 item 13); after the load every step is an `auto` step that runs `fix001 provoke` (`light`, `rebuild`) and `spike device-reset` (`resolution`, then `antialiasing`, each followed by a provoked fill whose `trace-tex` is read) against the run's own game, judged by their exit codes, with no operator action, no terminal, no cheat code, no Ctrl+D and no alt-tab; the minimap's OFF is its DLL absent (CEF-002), so there is no OFF leg; tests: `tests/harness/fix001/test_session_driver_phase_f.py`; preflight, `--expect-sha`, and `--dry-run`; each invocation is one run in a new run folder, handed to the launcher as `--run-dir`; no approval is an option); its shared machinery (status parsing, the observed game, watching, verdict rows, the run's end through `profile restore`) lives in [../guided/](../guided/INDEX.md)
- **[session_checks.py](./session_checks.py)** - The log checks each phase applies (including `trace-shade`, `trace-direct` and `trace-tex`, the test build's `CIV4CEF-TEST-TRACE` lines for rows 15 and 24, and `trace-reset LOG [--since-byte N] [--until-byte M]`: at least two complete `reset n=.. at=enter|exit` pairs of the test-only reset-trace module in the byte range, unbalanced lines FAIL, none or `reset trace off` NOT EXERCISED)
- **[provoke.py](./provoke.py)** - `civ4-test fix001 provoke --run-dir DIR --what light|rebuild` (owner decision G2): the run's game record and the console gates (write mode, in a game), one `#@ write` request staging `fill-light` or `fill-rebuild`, the module's answer read from the loader log (`automation_log.py`; each result word mapped to an exit code: refused 4, not located 14, no answer 6), then the next direct fill (`in-create=0`; none in `--fill-timeout` is 3), `trace-shade` and `trace-direct` over a snapshot of the log, and the verdict JSON in `<run>/provoke/`. Tests: `tests/harness/fix001/test_provoke.py`
- **[REGENERATE.md](./REGENERATE.md)** - The recipe for the test saves: sizes, map script, marker lists and the regenerate command (no hashes)
