# vendor/loader/tests/native Index

**Purpose**: The loader's native test runner, byte-identical to the loader's file at the pinned commit (CEF-001 item 6, amendment 2026-12-01). Lists direct children only.
**Last Updated**: 2026-12-01
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[testkit.h](./testkit.h)** - The smallest runner the native tests need: named test functions, `TK_CHECK`, `TK_CHECK_EQ`, a failure count and an exit status. Deterministic; built with the host compiler under ASan and UBSan (`mk/native-test.mk`)
- **[hotbudget.h](./hotbudget.h)** - The budget test helper of HOOK-005 (kit role `test-kit`; not used here today)
