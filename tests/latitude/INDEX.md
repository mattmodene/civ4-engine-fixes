# tests/latitude Index

**Purpose**: Native tests (host compiler, ASan and UBSan) of `lib/latitude`. Registered in `mk/latitude.mk`. Lists direct children only.
**Last Updated**: 2026-12-15
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[test_rows.cpp](./test_rows.cpp)** - Row validation (every invalid pair, the partial and failed cases, the boundaries) and the band mapping of both kinds against the independent golden table and hand-worked cases
- **[test_core.cpp](./test_core.cpp)** - The state machine against a scripted bridge: when the cache is cleared and read, the check read, every outcome and its one log line, wrapped maps, the clamp, other start paths, and a lost `init-end` and a lost load `ready` (`note_missed`) cleared to whole grid
- **[test_install.cpp](./test_install.cpp)** - `install` and `announce` through a fake HostApi: the map-watch registration, the capability only while the watch is on (withheld with one WARN line when pending, unavailable or unreadable), the refusals, the loader's map events delivered as the exe's calls produce them, shutdown, the watch check of the lookup (a watch withdrawn after the announcement marks the core dead with one WARN line; a lookup that passes through asks nothing) and a risen `missed` cleared at the lookup and at the next event
- **[fake_bridge.h](./fake_bridge.h)** - The scripted Python bridge the core and install tests share
- **[gen_golden.py](./gen_golden.py)** - The independent oracle: writes `golden.inc` with plain Python integers (`--check` is part of `make test`)
- **[golden.inc](./golden.inc)** - The generated table of expected values (do not edit)
