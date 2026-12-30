# pak-probe Index

**Purpose**: The format probe of the pak mapping trace ([design](../../docs/pak-mapping-trace-tooling-design.md) section 2.2): a small program whose compatibility-layer log shows the line forms that `harness/pak_trace.py` (`pak-log`) reads. It is run by hand; no make target builds or runs it. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[pak_probe.c](./pak_probe.c)** - Opens a `CivilizationIV.ini` by full, short and relative path, maps a long-named `x.FPK`, unmaps and closes
- **[run.sh](./run.sh)** - `bash tests/pak-probe/run.sh CC WINE-BIN-DIR`, where `CC` is the pinned 32-bit compiler and `WINE-BIN-DIR` a Proton build's `files/bin`. It uses a throwaway prefix, strips the Steam and Proton variables and writes everything under `build/pak-probe/<build>/` (git-ignored); the logs hold local paths

## Result (2026-12-28, GE-Proton11-11 and GE-Proton11-14, both `wine-11.0 (Staging)`, outside the Steam runtime)

Assumptions A1 to A7 of the design. Channel sets: base `-all,+timestamp,+pid,+tid,+loaddll,+file,+virtual`; server is the base and `+server`.

| # | Result |
|---|---|
| A1 | Holds: `<timestamp>:<pid>:<tid>:trace:<channel>:<function> <arguments>`. Lines of `+server` have another form, `<tid>: <request>( ... )` and `<tid>: <request>() = <status> { ... }`, with no timestamp and no pid |
| A2 | Holds: `NtCreateFile` shows the path in `\??\` form. A relative open is logged with its full path. Wine's short name is not Windows' `civili~<n>.ini` but, here, `CIVI~JKY.INI` |
| A3 | Holds: `virtual_map_section` gives the section handle and size, the `dump_view` line that follows gives the base and end |
| A4 | Fails for the base set (no line makes the section from the file), holds with `+server` (`create_mapping` with `file_handle`) |
| A5 | Holds for the open lines (a 238-character path is whole); the `unix` path of `get_nt_and_unix_names` is cut with `...` and is not used |
| A6 | Not tested (accepted by the design); no torn line was seen |
| A7 | Fails for the base set, holds with `+server` (`unmap_view( base=... )`) |

**Channel set for phase 2: the server set.** It is about three times as long as the base set on the probe (56,000 against 18,000 lines), so the design's volume warning applies with more weight.
