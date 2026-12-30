# modules/minimap/test Index

**Purpose**: The minimap module's test-stage metadata (CEF-006 item 3): what `make stage-test` stages beside the test build. Lists direct children only.
**Last Updated**: 2026-12-13
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[minimap.module.ini](./minimap.module.ini)** - The test sidecar: the release sidecar's descriptor facts with its own title and summary and the hidden test-only option `probe-scan`; named by `tools/stage-manifest-test.txt`, compared with the descriptor by `make check-sidecars TEST_BUILD=1` and `make check-test-stage`
