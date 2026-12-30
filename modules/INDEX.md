# modules Index

**Purpose**: The mod-agnostic fix modules, one directory and one DLL per fix (CEF-001 item 1). Each directory carries a `module.mk` that `mk/modules.mk` includes. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Subdirectories

### [automation/](./automation/INDEX.md)
The agent-automation module (CEF-005; skeleton and menu pump built): released only as a separate, optional developer package, present only when a developer or test profile lists it. Built only by `make build-automation`, never in the default build, a `make stage-play` or `make stage-test` tree or the fixes bundle.

**View details**: See [automation/INDEX.md](./automation/INDEX.md)

### [reset-trace/](./reset-trace/INDEX.md)
The reset-trace TEST module (FIX-001 row 24): traces the renderer's device reset, built only by the test build and staged only in the `kind=test` stage, with its own exe plan; finds the routine by the GOG table window or, on Steam, by a run-time scan.

**View details**: See [reset-trace/INDEX.md](./reset-trace/INDEX.md)

### [pak-mapping/](./pak-mapping/INDEX.md)
Makes the ini key `DisablePAKMemoryMapping` take effect on the Steam and GOG builds ([FIX-004](../docs/architecture/adrs/fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md)): with the key nonzero, the mapping flag is cleared before the first archive opens.

**View details**: See [pak-mapping/INDEX.md](./pak-mapping/INDEX.md)

### [minimap/](./minimap/INDEX.md)
The minimap fix (FIX-001): the loadable shell, the texture size policy, the lightmap maths and cache, the takeover of the engine's create and fill through the loader's detours (Steam and GOG), and on GOG the module-driven direct texture create.

**View details**: See [minimap/INDEX.md](./minimap/INDEX.md)
