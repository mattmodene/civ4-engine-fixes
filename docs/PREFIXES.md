# Prefix Registry

**Purpose**: civ4-engine-fixes' local document prefixes, used only in `docs/` and below
**Last Updated**: 2026-12-07
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

Every prefix here may be used in this directory and below it, in addition to the universal prefixes of Stele. The columns, the registration process and the rules for local registries are defined in Stele's prefix registry standard (ENG-002); every change to this table is recorded in [PREFIXES-CHANGELOG.md](./PREFIXES-CHANGELOG.md).

This repository registers only its own prefixes. Its records also cite records of the separate civ4-mod-loader repository, whose prefixes (`CML`, `HOST`, `SDK` and `HOOK`) are registered in, and live in, that repository; they are not prefixes of this registry, and a record here never writes one of their identifiers without naming civ4-mod-loader.

| Prefix | Category | Descriptor | Justification | Defined by | Status | Added |
|--------|----------|------------|---------------|------------|--------|-------|
| `CEF` | Scope | Project-wide architecture decisions for civ4-engine-fixes: packaging, module classification and the adapter layout | A scope prefix for decisions that govern the whole repository, so their numbering stays separate from the decisions about single fixes (`FIX`); distinct from the universal `PLATFORM`, `COMPONENT` and `LIB` scopes, which bind more than one component | [CEF decisions index](./architecture/adrs/cef/INDEX.md) | Active | 2026-11-28 |
| `FIX` | Scope | Architecture decisions about individual fixes: what a fix does and how it is delivered | A scope prefix for per-fix decisions, so their numbering stays separate from the project-wide `CEF` decisions; distinct from the universal `PLATFORM`, `COMPONENT` and `LIB` scopes | [FIX decisions index](./architecture/adrs/fix/INDEX.md) | Active | 2026-11-28 |
| `AUT` | Scope | Architecture decisions about the agent-automation module's features: the menu console pump, launching into a named save, and the run lifecycle | A scope prefix for the feature decisions of the agent-automation module (a separate developer package), so their numbering stays separate from the project-wide `CEF` decisions (which hold the module's frame) and from the per-fix `FIX` decisions of released fixes; distinct from the universal `PLATFORM`, `COMPONENT` and `LIB` scopes | [AUT decisions index](./architecture/adrs/aut/INDEX.md) | Active | 2026-12-07 |
