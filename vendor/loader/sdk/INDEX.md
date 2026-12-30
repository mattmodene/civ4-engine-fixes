# vendor/loader/sdk Index

**Purpose**: The loader's module SDK headers (CEF-001 item 3; CML-005), byte-identical at the pinned commit. Lists direct children only.
**Last Updated**: 2026-12-18
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[civml_sdk.h](./civml_sdk.h)** - The module ABI: descriptor, phases, window and site types, host info, HostApi and the `CIVML_MODULE_EXPORT` macro. Append-only
- **[civml_thiscall.h](./civml_thiscall.h)** - The `CIVML_THISCALL` macro
- **[civml_hotpath.h](./civml_hotpath.h)** - The hot-path helpers of HOOK-005 (kit role `sdk`); includes `sdk/civml_sdk.h` by its loader-relative path
- **[civml_field.h](./civml_field.h)** - The typed field accessors of the SDK (kit role `sdk`); includes `sdk/civml_sdk.h` by its loader-relative path
