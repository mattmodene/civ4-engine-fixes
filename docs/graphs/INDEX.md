# Graphs Index

**Purpose**: The hub of civ4-engine-fixes' layered traceability graph. Lists direct children only.
**Last Updated**: 2026-12-20
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Overview

One graph for the whole repository. It holds the ADR decisions (CEF, FIX, AUT), their requirements and the components that realise them. It holds no sprint, task or run data. The repository now holds source and a build, so the graph has an implementation layer: four layers (`impl-cef-build`, `impl-cef-minimap-shell`, `impl-fix-minimap`, `impl-fix-latitude`; owner's decision of 2026-12-01) whose nodes cite the code and its tests by location.

## Graphs

- **[civ4-engine-fixes/](./civ4-engine-fixes/INDEX.md)** - graphId `fcbda3c5-ca18-49ce-96af-b028b9827858`, its requirement, design and implementation layers (`req-cef-sidecar-merge` for CEF-004 added 2026-12-17; the layer list is in the graph itself).

## Gate

The graph's files, `graph.state.json` (the pins) included, are written by the graph-manager server and are never hand-edited. `graph.state.json` is committed; its `sha256` values are digests of repository documents, which the no-bytes gate accepts without allow-list lines (`docs/nobytes-gate.md`). This repository enforces no graph gate: there is no committed check and no CI. The maintainer validates the graph with the graph-manager tools.
