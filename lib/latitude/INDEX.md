# lib/latitude Index

**Purpose**: The mod-agnostic core of the latitude fix (FIX-002), built as the `latitude` target library (`mk/latitude.mk`) and linked by an adapter naming it in the `ARCHIVES` argument of `add_dll`. Restricted subset; native tests in `tests/latitude/`. The adapter-facing interface is written at the top of `latitude.h`. Lists direct children only.
**Last Updated**: 2026-12-15
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[latitude.h](./latitude.h)** - The interface: the two formula kinds, row validation, band mapping, the `Core` state machine with its injected `Bridge`, and the session-gate verdict (asked at a new map's `init-begin` event and at a load's `ready` event, inert means whole grid) and the loader-facing `install` (registers with the loader's map watch, ABI 1.3), `announce` (at `gamedll-ready`, only while the watch is on), `lookup` (which asks the loader's `map_state` before it applies a band) and `shutdown`. Its head comment is the contract an adapter (C2C, stock BTS) builds on
- **[rows.cpp](./rows.cpp)** - Row validation (`evaluate_rows`) and the band mapping of both kinds (`band_position`, `signed_minutes`, `percent_degrees`); pure
- **[core.cpp](./core.cpp)** - The per-map cache and its state machine (clear at `init-begin` and `reset`, read at `init-end` and at a `ready` of origin `load`, check read at a new map's `ready`), the clearing when the loader's `missed` count rose (`note_missed`), the read through the bridge and its log lines, and the lookup the detour makes
- **[host.cpp](./host.cpp)** - The HostApi bridge, the handler of the loader's map events (the loader interposes the exe's `CvMap::init`, `CvMap::reset` and `CvMap::setupGraphical` once for every watcher; the library interposes nothing), the process-wide core and the capability `latitude-rows/1`, announced only while the watch is on, and the watch check of a lookup that would apply a band (`map_state`: a watch that is not on marks the core dead, a risen `missed` clears it; measured 2026-12-15 natively at `-O2` against the loader's real host, about 5 to 7 ns for `map_state`, a band lookup about 3 ns before and 9 to 13 ns after; not rate-limited, FIX-002 item 4)
